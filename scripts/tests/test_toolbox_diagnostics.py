"""Offline Toolbox observer tests; no network, Wine process or real bottle needed."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

CI = Path(__file__).resolve().parents[2] / "scripts/ci"


def load(name):
    spec = importlib.util.spec_from_file_location(name, CI / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


diag = load("toolbox_diagnostics")
mount = load("mount-install")


class ToolboxDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "MacSW-runtime"
        (self.root / "private").mkdir(parents=True)
        self.state = self.root / "evidence/installation.json"
        self.state.parent.mkdir()
        self.active = '{"state":"installing(MacSWCore.InstallationStep.toolbox)"}'
        self.helper = Mock(pid=42)
        self.helper.poll.return_value = None
        self.observer = diag.ToolboxDiagnostics(self.root, "fex", "repair-fex")

    def events(self):
        return [json.loads(row) for row in self.observer.output.read_text().splitlines()]

    def test_only_current_install_observed(self):
        self.state.write_text(self.active)
        self.observer.log.parent.mkdir(parents=True)
        self.observer.log.write_text("12:00: Failed: previous")
        watch = diag.ToolboxDiagnostics(self.root, "fex", "repair-fex")
        with patch.object(diag.time, "monotonic", side_effect=[0, 16, 32, 33, 49]), \
                patch.object(watch, "process", return_value=None) as proc:
            watch.tick(self.helper, 7000)  # stale previous install
            self.state.write_text('{"state":"installing(MacSWCore.InstallationStep.language)"}')
            watch.tick(self.helper, 7000)
            self.state.write_text(self.active + "\n")
            watch.tick(self.helper, 7000)
            watch.tick(self.helper, 7000)  # throttled
            watch.tick(self.helper, 50)    # preserve time budget
        proc.assert_called_once()
        self.assertEqual(self.events()[0]["update_log"], {"fresh": False})

    def test_scoped_progress_and_private_sample(self):
        self.state.write_text(self.active)
        watch = self.observer
        watch.log.parent.mkdir(parents=True)
        watch.log.write_text("12:00: Database: private\n12:01: Error: private\n")
        index = watch.data / "browser/ToolboxFiles.index"
        index.parent.mkdir()
        index.write_bytes(b"private")
        counter = []
        seen = []

        def run(args, **kwargs):
            self.assertNotIn("SW_SERIAL_SOLIDWORKS", kwargs["env"])
            if args[0] == "/bin/ps":
                self.assertNotIn("command=", args[-1])
                return Mock(stdout="110 7 33 4 sldtoolboxupdater.exe\n"
                                   "111 42 12 100 wine\n112 42 84.1 200 /private/sldtoolboxupdater.exe")
            if args[0].endswith("/lsof"):
                self.assertNotIn("110", args)
                if "111" in args:
                    return Mock(stdout="n/other/app-support/logs/toolbox-install.log")
                counter.append(1)
                return Mock(stdout=f"n{self.root}/app-support/logs/toolbox-install.log\n"
                                   f"n{index.parent}/private{len(counter)}.SLDPRT\n")
            self.assertEqual(args[0:2], ("/usr/bin/sample", "112"))
            report = Path(args[-1])
            seen.append(report)
            report.write_text("private\nCall graph:\n    92 Thread_5 private\n"
                              "   92 private  (in private.dll)\n   92 read  (in libsystem_kernel.dylib)\n")
            return Mock(stdout="private")

        with patch.object(diag.time, "monotonic", side_effect=[0, 179, 200, 360, 900, 1200]), \
                patch.object(diag.subprocess, "run", side_effect=run):
            for _ in range(6):
                watch.tick(self.helper, 6900)
        self.assertEqual(len(seen), 3)
        self.assertTrue(all(not path.exists() for path in seen))
        self.assertNotIn("private", watch.output.read_text())
        events = self.events()
        self.assertNotIn("threads", events[1])
        self.assertEqual(events[2]["threads"], [["? > read", 1]])
        self.assertEqual(events[2]["updater"]["cpu_percent"], 84.1)
        self.assertEqual(events[2]["updater"]["part_ids"], [3])
        self.assertEqual(events[2]["update_log"]["markers"], ["database", "error"])
        self.assertEqual(events[2]["index_bytes"], 7)

    def test_failed_tools_never_publish_error_payload(self):
        self.state.write_text(self.active)
        with patch.object(diag.time, "monotonic", side_effect=[0, 181]), \
                patch.object(diag, "command", side_effect=subprocess.TimeoutExpired("private", 2)):
            self.observer.tick(self.helper, 6900)
            self.observer.tick(self.helper, 6900)
        self.assertNotIn("private", self.observer.output.read_text())
        self.assertEqual(self.events()[-1]["sample_target"], "installer")
        self.assertEqual(self.events()[-1]["unavailable"], "TimeoutExpired")

    def test_observer_failure_does_not_swallow_installer_exit(self):
        server = Mock(pid=20)
        server.poll.return_value = None
        self.helper.poll.side_effect = [None, 7, 7]
        self.helper.returncode = 7
        observer = Mock()
        observer.tick.side_effect = OSError("private")
        with patch.dict(os.environ, GITHUB_ACTIONS="true", RUNNER_TEMP=str(self.root.parent),
                        MACSW_MEDIA_PATH="dir/installer.iso", RCLONE_CONFIG_B64="Zg=="), \
                patch.object(mount, "mounted", return_value=True), patch.object(mount, "stop_mount") as stop, \
                patch.object(mount.runpy, "run_path", return_value={"ToolboxDiagnostics": Mock(return_value=observer)}), \
                patch.object(mount.subprocess, "Popen", side_effect=[server, self.helper]), \
                patch.object(mount.subprocess, "run"), patch.object(mount.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "MacSWCore installation failed"):
                mount.install()
        observer.tick.assert_called_once()
        stop.assert_called_once()
        self.assertFalse(json.loads((self.root / "evidence/installs/rosetta-install/media.json").read_text())["completed"])
