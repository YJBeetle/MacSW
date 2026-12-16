"""Passive timeline on isolated macOS CI runners. Never collect argv or socket addresses."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROLES = {"wineserver", "macsw", "macswci", "macswciruntime", "wine", "wineboot.exe",
         "services.exe", "lmgrd.exe", "sw_d.exe", "sldworks.exe", "python.exe",
         "reg.exe", "winepath.exe", "winedbg.exe", "werfault.exe"}


def processes(text):
    result = {}
    for line in text.splitlines():
        fields = line.split(None, 3)
        if len(fields) != 4 or not all(x.isdecimal() for x in fields[:2]):
            continue
        pid, ppid, state, path = fields
        path = path.replace("\\", "/")
        name = path.rsplit("/", 1)[-1].lower()
        if name not in ROLES:
            continue
        item = dict(role=name, parent=int(ppid), state=state[0] if state[0] in 'RSDITUXZ' else '?')
        if name == "wineserver":
            item["runtime"] = ("fex" if "/Resources/WineFEX/" in path else
                               "rosetta" if "/Frameworks/wine/" in path or "/Resources/Wine/" in path
                               else "unknown")
        result[int(pid)] = item
    return result


def listeners(text):
    rows = []
    pid = family = None
    for field in text.splitlines():
        if field.startswith("p") and field[1:].isdecimal():
            pid, family = int(field[1:]), None
        elif field in ("tIPv4", "tIPv6"):
            family = field[1:]
        elif pid and family and field.startswith("n"):
            host, sep, port = field[1:].rpartition(":")
            if sep and port.isdecimal() and 0 < int(port) <= 65535:
                scope = {"*": "any", "127.0.0.1": "loopback4", "[::1]": "loopback6"}.get(host, "other")
                rows.append(dict(pid=pid, family=family, scope=scope, port=int(port)))
    return sorted(rows, key=lambda r: (r["pid"], r["port"], r["family"], r["scope"]))


def service_protocols(text):
    # Darwin lsof can label both a dual-stack socket and an IPv6-only socket IPv6.
    # Keep only the kernel protocol labels for the expected listening port.
    labels = set()
    for line in text.splitlines():
        fields = line.split()
        if (len(fields) >= 6 and fields[0] in ("tcp4", "tcp6", "tcp46")
                and fields[3].endswith(".25734") and fields[5] == "LISTEN"):
            labels.add(fields[0])
    return sorted(labels)


def sample_listeners(procs):
    # Restrict the query to Wine-owned listeners and the expected service port,
    # including a conflicting owner outside Wine. Never connect to any socket.
    wine_pids = [str(pid) for pid, item in procs.items() if item["role"] == "wineserver"]
    sockets = []
    for flags in (["-iTCP:25734"], ["-a", "-p", ",".join(wine_pids), "-iTCP"] if wine_pids else []):
        if not flags:
            continue
        result = subprocess.run(["/usr/sbin/lsof", "-nP", *flags, "-sTCP:LISTEN", "-Fptn"],
                                text=True, errors="replace", capture_output=True, timeout=2)
        if result.returncode not in (0, 1) or (result.returncode == 1 and result.stderr):
            raise RuntimeError("socket snapshot incomplete")
        for item in listeners(result.stdout):
            if item not in sockets:
                sockets.append(item)
    return sockets


def sample():
    ps = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,stat=,comm="],
                        text=True, errors="replace", capture_output=True, check=True, timeout=2)
    procs = processes(ps.stdout)
    state = {"processes": procs}
    try:
        state["listeners"] = sample_listeners(procs)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        state["listeners_unavailable"] = type(exc).__name__
    try:
        tcp = subprocess.run(["/usr/sbin/netstat", "-an", "-p", "tcp"],
                             text=True, errors="replace", capture_output=True, check=True, timeout=2)
        state["service_protocols"] = service_protocols(tcp.stdout)
    except (OSError, subprocess.SubprocessError) as exc:
        state["protocols_unavailable"] = type(exc).__name__
    return state


def run(destination, phase, command):
    start = time.monotonic()
    previous = None
    last = -10.0

    def emit(event, **fields):
        record = dict(phase=phase, event=event, epoch_ms=time.time_ns() // 1_000_000,
                      elapsed_ms=round(1000 * (time.monotonic() - start)), **fields)
        try:
            fd = os.open(destination, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            with os.fdopen(fd, "a") as out:
                print(json.dumps(record, separators=(",", ":")), file=out)
        except OSError as exc:
            print("Timeline write unavailable:", type(exc).__name__, file=sys.stderr)

    def observe(event):
        nonlocal previous, last
        now = time.monotonic()
        try:
            state = sample()
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            state = {"unavailable": type(exc).__name__}
        if event != "sample" or state != previous or now - last >= 10:
            emit(event, sample_ms=round(1000 * (time.monotonic() - now)), **state)
            previous, last = state, now

    observe("before")
    child = subprocess.Popen(command)
    emit("start", pid=child.pid)
    while child.poll() is None:
        observe("sample")
        try:
            fast = time.monotonic() - start < 120
            child.wait(timeout=0.5 if fast else 3)
        except subprocess.TimeoutExpired:
            pass
    emit("exit", status=child.returncode)
    observe("after")
    return child.returncode


if __name__ == "__main__":
    sys.exit(run(Path(sys.argv[1]), sys.argv[2], sys.argv[3:]))
