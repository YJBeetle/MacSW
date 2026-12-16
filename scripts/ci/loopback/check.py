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
    return {"lsof": result.returncode, "wine_server": "cwineserver" in fields,
            "loopback": f"n{HOST}:{port}" in fields, "wildcard": f"n*:{port}" in fields,
            "family": [s[1:] for s in fields if s in ("tIPv4", "tIPv6")]}


def host_connect(output, proc, record):
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        match = re.search(rb"^listening ([0-9]+)\r?\n", output.read_bytes(), re.M)
        if match:
            port = int(match[1])
            record["self_connect"] = True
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
        arg = "listen"
        if mode == "wine-to-mac":
            server.bind((HOST, 0))
            server.listen(1)
            arg = str(server.getsockname()[1])
            record["port"] = int(arg)
            server.settimeout(0.2)
        proc = sp.Popen([loader, rf"C:\loopback-ci\{arch}.exe", arg], env=env, cwd=work,
                        stdin=sp.DEVNULL, stdout=stdout, stderr=sp.DEVNULL)
        try:
            if mode == "mac-to-wine":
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
            for mode in ("mac-to-wine", "wine-to-mac"):
                row = dict(engine=engine, bits=bits, mode=mode)
                start = time.monotonic()
                try:
                    exchange(loader, env, work, arch, mode, row)
                except (OSError, sp.TimeoutExpired) as exc:
                    row["error"] = type(exc).__name__
                row["seconds"] = round(time.monotonic() - start, 3)
                row["passed"] = bool(passed(row))
                print(json.dumps(row), flush=True)
                with report.open("a") as f:
                    print(json.dumps(row), file=f)
                ok &= row["passed"]
    finally:
        sp.run([env["WINESERVER"], "-w"], env=env, timeout=60, check=True)
        wine.require_server_idle(prefix)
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
            initialize(contents, prefix, engine)
            ok &= probe(contents, prefix, engine, binaries, report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(*(Path(s).resolve() for s in sys.argv[1:])))
