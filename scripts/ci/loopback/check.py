"""Standalone, non-release CI comparison using the signed dual-runtime app."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "swcli"))
import wine_runtime as wine

HOST = "127.0.0.1"


def listener(port):
    # Inspect only this probe's socket. Wine can delegate ownership to wineserver.
    result = sp.run(["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpcnt"],
                    capture_output=True, text=True, timeout=5)
    fields = result.stdout.splitlines()
    owners = [int(fields[i-1][1:]) for i, value in enumerate(fields)
              if i and value == "cwineserver" and re.fullmatch(r"p\d+", fields[i-1])]
    return {"lsof": result.returncode, "wine_server": "cwineserver" in fields, "owners": owners,
            "loopback": f"n{HOST}:{port}" in fields, "wildcard": f"n*:{port}" in fields,
            "family": [s[1:] for s in fields if s in ("tIPv4", "tIPv6")]}


def host_connect(output, proc, record):
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        match = re.search(rb"^listening ([0-9]+)\r?\n", output.read_bytes(), re.M)
        if match:
            port = int(match[1])
            record["self_connect"] = True
            if record["mode"] == "rebind":
                if port != 25734:
                    raise ValueError("unexpected probe port")
                # Allow a passive timeline snapshot before closing this test socket.
                time.sleep(1.5)
            record["port"] = port
            try:
                record.update(listener(port))
            except sp.TimeoutExpired:
                record["lsof"] = "timeout"
            nc = sp.run(["/usr/bin/nc", "-z", "-w", "1", HOST, str(port)],
                        capture_output=True, timeout=4)
            record["nc"] = nc.returncode
            return
        if proc.poll() is not None:
            return
        time.sleep(0.05)


def exchange(loader, env, work, arch, mode, record):
    output = work / "progress.txt"
    with socket.socket() as server, output.open("wb") as stdout:
        arg = "rebind" if mode == "rebind" else "listen"
        if mode == "wine-to-mac":
            server.bind((HOST, 0))
            server.listen(1)
            arg = str(server.getsockname()[1])
            record["port"] = int(arg)
            server.settimeout(0.2)
        proc = sp.Popen([loader, rf"C:\loopback-ci\{arch}.exe", arg], env=env, cwd=work,
                        stdin=sp.DEVNULL, stdout=stdout, stderr=sp.DEVNULL)
        try:
            if mode in ("mac-to-wine", "rebind"):
                host_connect(output, proc, record)
            else:
                deadline = time.monotonic() + 55
                while time.monotonic() < deadline:
                    try:
                        peer, _ = server.accept()
                    except socket.timeout:
                        if proc.poll() is not None:
                            break
                        continue
                    with peer:
                        peer.settimeout(4)
                        with peer.makefile("rb") as stream:
                            record["received"] = stream.read(5) == b"macsw"
                    break
            proc.wait(timeout=18)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            record["exit"] = proc.returncode
            lines = output.read_text(errors="replace").splitlines()
            record["stages"] = [s for s in lines if re.fullmatch(
                r"bits (32|64)|failed [a-z-]+ \d+|listening \d+|accept-timeout|accepted|sent", s)]


def passed(row):
    if row.get("error") or row.get("exit") != 0 or f"bits {row['bits']}" not in row["stages"]:
        return False
    if row["mode"] == "wine-to-mac":
        return row.get("received") and "sent" in row["stages"]
    return (row.get("self_connect") and row.get("lsof") == 0 and row.get("loopback")
            and row.get("nc") == 0 and "accepted" in row["stages"])


def save(report, row):
    row.setdefault("epoch_ms", time.time_ns() // 1_000_000)
    print(json.dumps(row), flush=True)
    with report.open("a") as f:
        print(json.dumps(row), file=f)


def dual_passed(row):
    only = row["mode"] == "only"
    times = row["observed_ms"]
    return (not row.get("error") and row.get("exit") == 0 and row.get("done")
            and row.get("widths") == [row["bits"]] * (2 if row["mode"] == "parent" else 1)
            and row.get("v6only") == int(only) and row.get("lsof") == 0
            and row.get("wildcard") and "IPv6" in row.get("family", [])
            and row.get("nc6") == 0 and "accepted-v6" in times
            and (row.get("nc4") == 1 and "accepted-v4" not in times if only
                 else row.get("nc4") == 0 and "accepted-v4" in times)
            and all(k in times for k in ("entry", "winsock", "bind", "listen", "launcher-exit"))
            and (row["mode"] != "parent" or "spawn" in times)
            and (row["phase"] == "cold" or row.get("same_server"))
            and times["listen"] < 90000)


def dual(loader, env, work, arch, row):
    output = work / "progress.txt"
    start = time.monotonic()
    observed = row["observed_ms"] = {}
    def ms():
        return round((time.monotonic() - start) * 1000)

    with output.open("wb") as stdout:
        proc = sp.Popen([loader, rf"C:\loopback-ci\{arch}.exe", row["mode"]],
                        env=env, cwd=work, stdin=sp.DEVNULL, stdout=stdout, stderr=sp.DEVNULL)
    observed["exec"] = ms()
    try:
        # Keep watching past launcher exit and the real 90 s deadline for evidence only.
        while ms() < 105000:
            if proc.poll() is not None:
                observed.setdefault("launcher-exit", ms())
            text = output.read_text(errors="replace")
            lines = text.splitlines()
            ticks = {}
            for line in lines:
                if match := re.fullmatch(r"time ([a-z0-9-]+) (\d+)", line):
                    observed.setdefault(match[1], ms())
                    ticks[match[1]] = int(match[2])
                if re.fullmatch(r"failed [a-z0-9-]+ \d+|accept-timeout", line):
                    row["error"] = line
            if "entry" in ticks:
                row["guest_ms"] = {name: t - ticks["entry"] for name, t in ticks.items()}
            row["widths"] = [int(s.split()[1]) for s in lines if s in ("bits 32", "bits 64")]
            row["done"] = "done" in lines
            if row.get("error") or (row["done"] and proc.returncode is not None):
                break
            if proc.returncode is not None and (proc.returncode or row["mode"] != "parent"):
                if not row["done"]:
                    row["error"] = "incomplete"
                break
            ready = re.search(r"^ready (\d+)\r?\n", text, re.M)
            if ready and "port" not in row:
                port = row["port"] = int(ready[1])
                row["v6only"] = next((int(s[-1]) for s in lines if s in ("v6only 0", "v6only 1")), None)
                for family, host in [("4", HOST), ("6", "::1")]:
                    # Probe IPv4 first, before lsof can hide an early connection failure.
                    if family == "6":
                        try:
                            row.update(listener(port))
                        except sp.TimeoutExpired:
                            row["lsof"] = "timeout"
                    observed["nc" + family] = ms()
                    row["nc" + family] = sp.run(
                        ["/usr/bin/nc", "-z", "-w", "1", host, str(port)],
                        capture_output=True, timeout=4).returncode
                observed["checked"] = ms()
            time.sleep(0.02)
        else:
            row["error"] = "timeout"
    finally:
        if proc.poll() is None:
            try:
                proc.wait(timeout=2)
            except sp.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        row["exit"] = proc.returncode
        row["seconds"] = round(time.monotonic() - start, 3)


def idle(env, prefix):
    sp.run([env["WINESERVER"], "-w"], env=env, timeout=60, check=True)
    wine.require_server_idle(prefix)


def dual_matrix(loader, env, prefix, work, arch, engine, bits, report):
    ok = True
    for kind in ("dual", "parent"):
        idle(env, prefix)
        owner = None
        for phase, mode in [("cold", kind), ("warm", kind), ("control", "only")]:
            if phase == "control" and kind == "parent":
                continue
            row = dict(engine=engine, bits=bits, mode=mode, phase=phase)
            try:
                dual(loader, env, work, arch, row)
            except (OSError, sp.TimeoutExpired) as exc:
                row["error"] = type(exc).__name__
            if phase == "cold":
                owner = row.get("owners")
            else:
                row["same_server"] = bool(owner and owner == row.get("owners"))
            row["passed"] = bool(dual_passed(row))
            save(report, row)
            ok &= row["passed"]
    return ok


def probe(contents, prefix, engine, binaries, report):
    env = wine.environment(contents, prefix, engine)
    env["WINE_MONO_AOT"] = "interp"
    loader = wine.loader_path(contents, engine)
    wine.require_server_idle(prefix)
    work = prefix / "drive_c/loopback-ci"
    work.mkdir()
    ok = True
    try:
        for arch, bits, machine in [("i686", 32, 0x14c), ("x86_64", 64, 0x8664)]:
            exe = binaries / (arch + ".exe")
            if wine.pe_machine(exe) != machine:
                raise ValueError("Unexpected PE architecture")
            shutil.copy2(exe, work / exe.name)
            ok &= dual_matrix(loader, env, prefix, work, arch, engine, bits, report)
            modes = ["mac-to-wine", "wine-to-mac"]
            if os.environ.get("MACSW_ISOLATED_PORT_TEST") == "1" and os.environ.get("GITHUB_ACTIONS") == "true":
                modes.append("rebind")
            for mode in modes:
                row = dict(engine=engine, bits=bits, mode=mode)
                start = time.monotonic()
                try:
                    exchange(loader, env, work, arch, mode, row)
                except (OSError, sp.TimeoutExpired) as exc:
                    row["error"] = type(exc).__name__
                row["seconds"] = round(time.monotonic() - start, 3)
                row["passed"] = bool(passed(row))
                save(report, row)
                ok &= row["passed"]
    finally:
        idle(env, prefix)
        shutil.rmtree(work)
    return ok


def initialize(contents, prefix, engine):
    if engine == "fex":
        wine.require_server_idle(prefix)
        wine.stage_runtime(contents, prefix, {"format": 2}, {"format": 3, "runtime": "fex"})
    root = wine.runtime_root(contents, engine)
    arch = "aarch64-windows" if engine == "fex" else "x86_64-windows"
    env = wine.environment(contents, prefix, engine)
    env["WINEDLLOVERRIDES"] += ";mshtml,mscoree="
    sp.run([wine.loader_path(contents, engine), root / "lib/wine" / arch / "wineboot.exe", "-u"],
           env=env, stdin=sp.DEVNULL, timeout=180, check=True)
    sp.run([env["WINESERVER"], "-w"], env=env, timeout=90, check=True)
    wine.require_server_idle(prefix)
    system = prefix / "drive_c/windows"
    if wine.pe_machine(system / "system32/ntdll.dll") != (0xaa64 if engine == "fex" else 0x8664):
        raise ValueError("Wrong Wine prefix architecture")
    if engine == "fex":
        for key, folder in [("FEXWinebootARM64SHA256", "system32"),
                            ("FEXDnsapiARM64SHA256", "system32"), ("FEXDnsapiX86SHA256", "syswow64")]:
            mod = root / wine.FEX_MODULES[key]
            wine.stage_file(mod, system / folder / mod.name)


def main(contents, binaries, report):
    ok = True
    with tempfile.TemporaryDirectory(prefix="loopback-") as tmp:
        root = Path(tmp).resolve()
        (root / "home").mkdir()
        os.environ.update(HOME=str(root / "home"), USERPROFILE=str(root / "home"), TMPDIR=str(root))
        prefix = root / "bottle"
        for engine in ("rosetta", "fex"):
            print("Initializing", engine, flush=True)
            start = time.monotonic()
            initialize(contents, prefix, engine)
            save(report, dict(engine=engine, phase="initialize", epoch_ms=time.time_ns() // 1_000_000, seconds=round(time.monotonic() - start, 3)))
            ok &= probe(contents, prefix, engine, binaries, report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(*(Path(s).resolve() for s in sys.argv[1:])))
