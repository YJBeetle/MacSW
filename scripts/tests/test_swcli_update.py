import base64
import hashlib
import io
import json
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "scripts/swcli"))
import swcli_update as update
import swcli_runtime as runtime


class SWCLIUpdateTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.contents = Path(root.name) / "MacSW.app/Contents"
        resources = update.resources(self.contents)
        resources.mkdir(parents=True)
        self.prefix = Path(root.name) / "bottle"
        (self.prefix / "drive_c").mkdir(parents=True)
        self.key = Ed25519PrivateKey.generate()
        (self.contents / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleVersion": "14",
            "SUPublicEDKey": base64.b64encode(self.key.public_key().public_bytes_raw()).decode(),
        }))
        (self.contents / "Resources/BuildManifest.plist").write_bytes(plistlib.dumps({
            "SWCLIVersion": "0.2.2", "SWCLIPyWin32WheelSHA256": "f" * 64,
        }))
        profile = resources / "wheels.tsv"
        profile.write_text("pinned dependencies")
        bundled = resources / "runtime/Python311"
        for name in (*runtime.REQUIRED, update.WINDOWS_PACKAGE + "__init__.py"):
            path = bundled / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"# bundled {name}\n")
        (resources / "runtime-manifest.json").write_text(json.dumps(runtime.build_manifest(bundled, "0.2.2", "bundled")))
        self.target = update.target(self.prefix)
        self.files = {"__init__.py": b'__version__ = "0.2.8"\n', "__main__.py": b"# updated\n", "schemas/new.json": b"{}"}
        archive = io.BytesIO()
        with ZipFile(archive, "w") as wheel:
            for name, data in self.files.items():
                wheel.writestr("swcli/" + name, data)
        self.wheel = archive.getvalue()
        self.catalog = {"format": 1, "version": "0.2.8", "commit": "1"*40, "min_build": 14,
                        "dependency_sha256": runtime.file_hash(profile), "pywin32_sha256": "f"*64,
                        "wheel_sha256": hashlib.sha256(self.wheel).hexdigest(), "files": update.file_hashes(self.files)}
        runtime.synchronize(self.contents, self.prefix, in_use=lambda: False)

    def envelope(self):
        payload = json.dumps(self.catalog).encode()
        return json.dumps({"payload": base64.b64encode(payload).decode(),
                           "signature": base64.b64encode(self.key.sign(payload)).decode()}).encode()

    def attempt_install(self, wheel=None, busy=False):
        with patch.object(update, "download", side_effect=[self.envelope(), wheel if wheel is not None else self.wheel]):
            with patch.object(runtime, "backend_in_use", return_value=busy):
                update.switch(self.contents, self.prefix, expected="0.2.8")

    def test_signed_update_survives_backend_sync_and_rolls_back_together(self):
        self.attempt_install()
        self.assertEqual(update.active(self.contents, self.prefix)["version"], "0.2.8")
        self.assertEqual((self.target / update.WINDOWS_PACKAGE / "schemas/new.json").read_bytes(), b"{}")
        self.assertFalse(runtime.synchronize(self.contents, self.prefix, in_use=lambda: self.fail("same backend")))
        old_argv = sys.argv
        try:
            with patch.dict(sys.modules):
                update.run_client(self.contents, self.prefix, ["probe", "import swcli; assert swcli.__version__ == '0.2.8'"])
        finally:
            sys.argv = old_argv
        with patch.object(runtime, "backend_in_use", return_value=False):
            update.switch(self.contents, self.prefix, restore=True)
        self.assertIsNone(update.active(self.contents, self.prefix))
        self.assertEqual(update.status(self.contents, self.prefix)["installed"], "0.2.2")
        self.assertFalse((self.target / update.WINDOWS_PACKAGE / "schemas/new.json").exists())

    def test_status_before_upgrade_respects_migration_lock(self):
        import wine_runtime
        args = ["swcli_update.py", str(self.contents), str(self.prefix), "status"]
        with patch.object(sys, "argv", args), patch("sys.stdout", new_callable=io.StringIO) as out:
            with patch.object(wine_runtime, "require_ready", side_effect=AssertionError):
                self.assertEqual(update.main(), 0)
            self.assertEqual(json.loads(out.getvalue())["installed"], "0.2.2")
            with wine_runtime.launch_lock(self.prefix, exclusive=True):
                with self.assertRaisesRegex(RuntimeError, "升级或启动"):
                    update.main()

    def test_wrong_signature_incompatible_build_and_tampered_wheel(self):
        outer = json.loads(self.envelope())
        outer["signature"] = base64.b64encode(b"\0" * 64).decode()
        with self.assertRaisesRegex(RuntimeError, "签名"):
            update.verify_catalog(self.contents, json.dumps(outer))
        self.catalog["min_build"] = 15
        self.assertIsNone(update.verify_catalog(self.contents, self.envelope()))
        self.catalog["min_build"] = 14
        with self.assertRaisesRegex(RuntimeError, "wheel 校验失败"):
            self.attempt_install(self.wheel + b"tampered")
        self.assertIsNone(update.active(self.contents, self.prefix))

    def test_delegate_reports_busy_before_start(self):
        argv = ["swcli_update.py", str(self.contents), str(self.prefix), "delegate", "start", "--json"]
        with update.runtime_lock(self.prefix, exclusive=True), patch.object(sys, "argv", argv), \
                patch.object(sys, "stdout", new_callable=io.StringIO) as output, \
                patch("subprocess.run") as launch:
            self.assertEqual(update.main(), 1)
        launch.assert_not_called()
        response = json.loads(output.getvalue())
        self.assertEqual(response["stage"], "lock")
        self.assertIs(response["launch_attempted"], False)
        self.assertIs(response["outcome_unknown"], False)

    def test_running_command_and_backend_block_install(self):
        with update.runtime_lock(self.prefix):
            with self.assertRaisesRegex(RuntimeError, "MCP"):
                self.attempt_install()
        with self.assertRaisesRegex(RuntimeError, "daemon stop"):
            self.attempt_install(busy=True)
        self.assertIsNone(update.active(self.contents, self.prefix))

    def test_modified_installed_code_or_bytecode_fails_closed(self):
        self.attempt_install()
        module = self.target / update.WINDOWS_PACKAGE / "__init__.py"
        module.with_suffix(".pyc").touch()
        with self.assertRaisesRegex(RuntimeError, "包校验失败"):
            update.active(self.contents, self.prefix)
        self.assertTrue(update.status(self.contents, self.prefix)["restorable"])
        with patch.object(runtime, "backend_in_use", return_value=False):
            update.switch(self.contents, self.prefix, restore=True)
        self.assertIsNone(update.active(self.contents, self.prefix))

    def test_updated_runtime_is_recovered_after_interrupted_swap(self):
        self.attempt_install()
        previous = self.target.with_name(".Python311.previous")
        previous.rename(previous.with_name("bundled-test-copy"))
        self.target.rename(previous)
        self.assertFalse(runtime.synchronize(self.contents, self.prefix, in_use=lambda: self.fail("recover only")))
        self.assertEqual(update.active(self.contents, self.prefix)["version"], "0.2.8")
