"""Observe the signed migration externally. Never publish raw sample output."""
from collections import Counter
from pathlib import Path
import json
import re
import subprocess
import sys
import tempfile
import time

CLIENTS = {"macsw", "wine", "wine64", "wineboot.exe", "reg.exe", "python.exe", "wineserver"}
SERVICES = {"wineboot.exe", "services.exe", "winedevice.exe", "rpcss.exe", "wineserver"}
MODULES = set("""ntdll.so winemac.so win32u.so wine wineserver AppKit CoreGraphics
CoreFoundation OpenGL Metal libGL.dylib AppleMetalOpenGLRenderer
AppleSoftwareRenderer libsystem_kernel.dylib libsystem_pthread.dylib
libsystem_info.dylib libdispatch.dylib dyld ws2_32.so""".split())
SYMBOLS = set("""init_startup_info start_main_thread server_wait server_select
wait_select_reply NtWaitForMultipleObjects NtWaitForSingleObject
wine_server_call __wine_server_call server_call_unlocked read write poll select
kevent connect recvfrom sendto getaddrinfo getnameinfo mach_msg2_trap
__psynch_cvwait __ulock_wait semaphore_wait_trap __macdrv_start_cocoa_app_block_invoke
CFRunLoopRun dispatch_sync CGLCreateContext CGLChoosePixelFormat""".split())


def stacks(text):
    graph = text.partition("Call graph:")[2].split("Total number in stack", 1)[0]
    counts = Counter()
    for thread in re.split(r"(?m)^\s*\d+ Thread_\d+.*$", graph)[1:]:
        chain = []
        for symbol, module in re.findall(r"(?m)^[ +!:|]*\d+ +(\S+) +\(in ([^)]+)\)", thread):
            frame = symbol if symbol in SYMBOLS else module if module in MODULES else "?"
            if not chain or frame != chain[-1]:
                chain.append(frame)
        if chain:
            counts[" > ".join(chain[-12:])] += 1
    return counts.most_common(24)


def snapshot():
    # comm only, never argv or environment.
    out = subprocess.check_output(["/bin/ps", "-axo", "pid=,ppid=,comm="],
                                  timeout=2, text=True, errors="replace")
    for row in out.splitlines():
        parts = row.split(None, 2)
        if len(parts) == 3:
            yield int(parts[0]), int(parts[1]), parts[2].replace("\\", "/").split("/")[-1].lower()


def capture(pid):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "stack"
        result = subprocess.run(["/usr/bin/sample", str(pid), "1", "10", "-file", str(path)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
        if result.returncode or not path.is_file():
            return {"unavailable": result.returncode}
        return {"threads": stacks(path.read_text(errors="replace"))}


def try_capture(pid):
    try:
        return capture(pid)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"sample_error": type(exc).__name__}


def observe(child, contents, emit):
    start = time.monotonic()
    seen = {}
    while child.poll() is None:
        try:
            rows = list(snapshot())
        except (OSError, subprocess.SubprocessError) as exc:
            emit({"ps_error": type(exc).__name__})
            time.sleep(0.5)
            continue
        now = time.monotonic()
        for pid, parent, name in rows:
            if parent != child.pid or name not in CLIENTS:
                continue
            if pid not in seen:
                seen[pid] = [now, 0]
                emit({"at": round(now - start, 1), "client": name, "pid": pid})
            since, count = seen[pid]
            if count >= 2 or now - since < (8, 19)[count]:
                continue
            seen[pid][1] += 1
            emit({"client": name, "pid": pid, "elapsed": round(now - since, 1), **try_capture(pid)})
            # Detached services are not children. Match the exact signed FEX
            # runtime before observing them, even on a shared host.
            services = Counter()
            for other, _, role in rows:
                if role not in SERVICES or other == pid:
                    continue
                try:
                    maps = subprocess.run(["/usr/sbin/lsof", "-nP", "-a", "-p", str(other),
                                           "-d", "txt", "-Fn"], capture_output=True, timeout=2)
                except (OSError, subprocess.SubprocessError) as exc:
                    # Bound the entire failed scan, not one timeout per service.
                    emit({"pid": pid, "lsof_error": type(exc).__name__})
                    break
                root = str(contents / "Resources/WineFEX").encode() + b"/"
                if any(line.startswith(b"n" + root) for line in maps.stdout.splitlines()):
                    services[role] += 1
                    if role == "wineboot.exe" and services[role] == 1:
                        emit({"parent_client": pid, "service": role, "pid": other, **try_capture(other)})
            else:
                emit({"pid": pid, "fex_services": services})
        time.sleep(0.5)


def main(command, evidence, contents):
    child = subprocess.Popen(command)
    try:
        with evidence.open("x") as stream:
            observe(child, contents, lambda event: print(json.dumps(event), file=stream, flush=True))
    except Exception as exc:
        # A diagnostic failure must never replace the signed command's status.
        print("FEX observer unavailable:", type(exc).__name__, flush=True)
    return child.wait()


if __name__ == "__main__":
    app = Path(sys.argv[1])
    sys.exit(main(sys.argv[2:], app.parent.parent / "evidence/fex-switch.log", app))
