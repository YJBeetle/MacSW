"""Best-effort Toolbox progress for a single isolated MacSWCI installation.

Keep raw sample, process names, open paths and updater text out of evidence.
Only the MacSWCI child and its directly launched updater are eligible.
"""
import json
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import time


# Reuse the migration observer's allowlist (no arbitrary symbols or addresses).
stacks = runpy.run_path(str(Path(__file__).with_name("watch-fex-switch.py")))["stacks"]
TOOLS_ENV = {"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
SAMPLE_SECONDS = (180, 360, 900)


def command(*args, timeout=2):
    return subprocess.run(args, env=TOOLS_ENV, capture_output=True, text=True, errors="replace",
                          timeout=timeout, check=True).stdout


def sample(pid, private):
    with tempfile.TemporaryDirectory(dir=private) as directory:
        report = Path(directory) / "stack"
        command("/usr/bin/sample", str(pid), "2", "10", "-file", str(report), timeout=8)
        return stacks(report.read_text(errors="replace"))


def signature(path):
    if path.is_symlink() or not path.is_file():
        return None
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def update_summary(path, baseline):
    """The updater writes a separate UpdateLog.txt even with empty stdout."""
    current = signature(path)
    if current is None or current == baseline:
        return {"fresh": False}
    with path.open("rb") as stream:
        stream.seek(max(0, current[2] - 65536))
        tail = stream.read(65536).decode(errors="replace")
    # Never publish the text following a marker (it may include a private path).
    markers = re.findall(r"(?im): (Starting update|Toolbox update folder|Toolbox folder|"
                         r"Installation Media Location|Database|Run from IM|Error|Failed|Completed)"
                         r"(?=:|\s|$)", tail)
    return {"fresh": True, "bytes": current[2], "markers": [item.lower() for item in markers[-12:]]}


class ToolboxDiagnostics:
    def __init__(self, root, engine, operation):
        self.root = root
        self.data = root / "app-support/bottle/drive_c/SWData"
        self.state = root / "evidence/installation.json"
        self.log = self.data / "updates/UpdateLog.txt"
        self.output = root / "evidence" / f"toolbox-{engine}-{operation}.log"
        # Rosetta, cold FEX and repair all share this evidence directory.
        self.previous = signature(self.state)
        self.old_log = signature(self.log) if self.log.resolve() == self.log else None
        self.start = None
        self.next_check = 0
        self.samples = 0
        self.file_ids = {}

    def process(self, helper):
        # comm only, no arguments or environment. Require a matching parent AND
        # the exact log handle inherited from WineService.runCancellable.
        rows = command("/bin/ps", "-axww", "-o", "pid=,ppid=,%cpu=,rss=,comm=")
        for row in rows.splitlines():
            fields = row.split(None, 4)
            if len(fields) != 5 or fields[1] != str(helper.pid) or not fields[0].isdecimal():
                continue
            name = fields[4].replace("\\", "/").rsplit("/", 1)[-1].lower()
            if name not in ("wine", "wine64", "macsw", "sldtoolboxupdater.exe"):
                continue
            pid = int(fields[0])
            files = command("/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), "-Fn")
            names = {s[1:] for s in files.splitlines() if s.startswith("n/")}
            if str(self.root / "app-support/logs/toolbox-install.log") not in names:
                continue
            # Opaque IDs show whether the active model changes between polls.
            parts = sorted(path for path in names if path.startswith(str(self.data / "browser") + "/")
                           and path.lower().endswith(".sldprt"))
            ids = [self.file_ids.setdefault(path, len(self.file_ids) + 1) for path in parts[:16]]
            return {"pid": pid, "cpu_percent": float(fields[2]), "rss_kib": int(fields[3]),
                    "part_ids": ids, "unique_parts_seen": len(self.file_ids),
                    "database_open": str(self.data / "lang/english/swbrowser.sldedb") in names}
        return None

    def tick(self, helper, deadline):
        now = time.monotonic()
        if now < self.next_check or deadline - now < 20:
            return
        self.next_check = now + 15
        record = {}
        try:
            if self.output.parent.is_symlink() or self.output.is_symlink():
                return
            current = signature(self.state)
            if not current or current == self.previous:
                return
            state = json.loads(self.state.read_text()).get("state", "")
            if not state.startswith("installing(") or not state.endswith(".toolbox)"):
                return
            if self.start is None:
                self.start = now
            elapsed = int(now - self.start)
            record["elapsed_seconds"] = elapsed
            if self.log.resolve() == self.log:
                record["update_log"] = update_summary(self.log, self.old_log)
            index = self.data / "browser/ToolboxFiles.index"
            if index.resolve() == index:
                record["index_bytes"] = index.stat().st_size if index.is_file() else None
            try:
                updater = self.process(helper)
            except (OSError, subprocess.SubprocessError) as exc:
                record["process_unavailable"] = type(exc).__name__
                updater = None
            record["updater"] = updater
            if (self.samples < len(SAMPLE_SECONDS) and elapsed >= SAMPLE_SECONDS[self.samples]
                    and helper.poll() is None):
                self.samples += 1
                # If blocked before launch, sample the helper we spawned instead.
                record["sample_target"] = "updater" if updater else "installer"
                record["threads"] = sample(updater["pid"] if updater else helper.pid, self.root / "private")
        except Exception as exc:
            record["unavailable"] = type(exc).__name__
        with self.output.open("a", encoding="utf-8") as stream:
            print(json.dumps(record, allow_nan=False), file=stream)
