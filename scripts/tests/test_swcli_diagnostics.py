"""Exercise the native MacSW diagnostic without touching the user's bottle."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "scripts/swcli"))
sys.path.insert(0, str(PROJECT / "Dependencies/SWCLI/src"))
import swcli_update as update
import wine_runtime as wine
from swcli.daemon import client


class MacSWDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.contents = root / "Test App.app/Contents"
        self.prefix = root / "Test bottle"
        self.state = wine.state_root(self.prefix)
        self.state.mkdir()
        (self.contents / "Resources").mkdir(parents=True)
        self.manifest = dict(AppVersion="0.4.0", AppBuild="28", SWCLIVersion="0.5.0",
                             WineVersion="11.23", MonoVersion="11.3.0",
                             **dict.fromkeys(wine.MODULES, "0" * 64))
        (self.contents / "Resources/BuildManifest.plist").write_bytes(plistlib.dumps(self.manifest))

    def inspect(self, response):
        argv = ["swcli_update.py", str(self.contents), str(self.prefix), "client", "macsw", "status", "--json"]
        output = io.StringIO()
        with patch.object(sys, "argv", argv), patch.dict(os.environ, {"SWCLI_ENDPOINT": "localhost:11111"}), \
                patch.object(client, "call_daemon") as call, redirect_stdout(output), \
                patch.object(update, "run_client") as run, patch("subprocess.Popen") as spawn:
            if isinstance(response, Exception):
                call.side_effect = response
            else:
                call.return_value = response
            self.assertEqual(update.main(), 0)
            run.assert_not_called()
            spawn.assert_not_called()
            call.assert_called_once_with("daemon.capabilities", {}, endpoint="localhost:11111",
                                         connect_timeout_seconds=2, timeout_seconds=3)
        self.assertNotIn("secret-sentinel", output.getvalue())
        return json.loads(output.getvalue())["result"]

    def test_fresh_and_offline_no_files_created_or_service_started(self):
        refused = ConnectionRefusedError("secret-sentinel")
        refused._swcli_transport_phase = "connect"
        result = self.inspect(refused)
        self.assertEqual(result["container"]["state"], "fresh")
        self.assertEqual(result["daemon"]["state"], "stopped")
        self.assertEqual(result["daemon"]["endpoint"], "localhost:11111")
        self.assertFalse(self.prefix.exists())
        self.assertEqual(list(self.state.iterdir()), [])
        for error in (TimeoutError("secret-sentinel"), ConnectionRefusedError("secret-sentinel"), ValueError("secret-sentinel")):
            self.assertEqual(self.inspect(error)["daemon"]["state"], "unknown")

    def test_upgrade_in_progress_recovery_and_ready(self):
        (self.prefix / "drive_c").mkdir(parents=True)
        (self.prefix / wine.PREFIX_MARKER).write_text("sample")
        record = {"format": 3, "runtime": "fex", "prefix_id": "sample", "identity": {}}
        wine.write_json(self.state / "receipt.json", record)
        starting = {"success": False, "error": {"code": "Starting", "message": "secret-sentinel"}}
        result = self.inspect(starting)
        self.assertEqual(result["container"]["runtime"], "fex")
        self.assertEqual(result["container"]["state"], "upgrade")
        self.assertEqual(result["daemon"]["state"], "starting")
        self.assertFalse((self.prefix / "drive_c/MacSW").exists())
        with wine.launch_lock(self.prefix, exclusive=True):
            self.assertEqual(self.inspect(starting)["container"]["state"], "maintenance")
            wine.write_json(self.state / "pending.json", {"runtime_switch": {}})
            self.assertEqual(self.inspect(starting)["container"]["state"], "upgrading")
        self.assertEqual(self.inspect(starting)["container"]["state"], "recovery")
        (self.state / "pending.json").unlink()
        record = {"format": 2, "prefix_id": "sample", "identity": wine.identity(self.contents)}
        wine.write_json(self.state / "receipt.json", record)
        health = {"server_version": "0.5.0", "host": {"revision": "33.5.0", "path": "secret-sentinel"},
                  "worker_alive": True, "host_connected": True, "recovery_required": False,
                  "operations": ["a", "b"], "workspace": "secret-sentinel"}
        ready = {"success": True, "result": health}
        result = self.inspect(ready)
        self.assertEqual(result["app_version"], "0.4.0")
        self.assertEqual(result["container"]["state"], "ready")
        self.assertEqual(result["container"]["runtime"], "rosetta")
        self.assertEqual(result["container"]["client_version"], "0.5.0")
        self.assertEqual(result["daemon"], dict(endpoint="localhost:11111", state="ready",
                         server_version="0.5.0", host_revision="33.5.0", worker_alive=True,
                         host_connected=True, recovery_required=False, operation_count=2))
        health["worker_alive"] = False
        self.assertEqual(self.inspect(ready)["daemon"]["state"], "degraded")

    def test_invalid_endpoint_and_busy_update(self):
        with patch.dict(os.environ, {"SWCLI_ENDPOINT": "secret-sentinel@localhost:1234"}), \
                patch.object(client, "call_daemon") as call:
            self.assertIsNone(update.daemon_diagnostics()["endpoint"])
            call.assert_not_called()
        (self.prefix / "drive_c").mkdir(parents=True)
        with update.runtime_lock(self.prefix, exclusive=True):
            state = self.inspect(TimeoutError())["container"]
            self.assertEqual(state["client_state"], "busy")
            self.assertIsNone(state["client_version"])
