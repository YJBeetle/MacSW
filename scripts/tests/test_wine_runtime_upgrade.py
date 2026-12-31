import hashlib
import json
import os
import sys
import importlib.util
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("wine_runtime", PROJECT / "scripts/swcli/wine_runtime.py")
RUNTIME = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RUNTIME)


class WineUpgradeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="macsw-wine-upgrade-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.prefix = self.root / "bottle"
        (self.prefix / "drive_c").mkdir(parents=True)
        (self.prefix / "user.reg").write_text("old preferences")
        self.state = RUNTIME.state_root(self.prefix)
        self.state.mkdir()
        self.contents = self.app("old")
        self.new = self.app("new")

    def app(self, name):
        contents = self.root / (name + ".app") / "Contents"
        (contents / "Resources").mkdir(parents=True)
        values = {"WineVersion": "11.16", "MonoVersion": "11.3.0",
                  "WineTestPatchSHA256": name, "SWCLISourceCommit": name}
        self.add_modules(contents, values, RUNTIME.MODULES)
        return contents

    def add_modules(self, contents, values, modules):
        for key, relative in modules.items():
            module = contents / "Frameworks/wine" / relative.format(**values)
            module.parent.mkdir(parents=True, exist_ok=True)
            module.write_bytes(b"fixture-module")
            values[key] = hashlib.sha256(module.read_bytes()).hexdigest()
        self.manifest(contents, values)

    def manifest(self, contents, values):
        with (contents / "Resources/BuildManifest.plist").open("wb") as stream:
            plistlib.dump(values, stream)

    def test_user32_mismatch_blocks_upgrade(self):
        values = RUNTIME.identity(self.new)
        module = self.new / "Frameworks/wine/lib/wine/x86_64-windows/user32.dll"
        module.write_bytes(b"unexpected user32")
        with self.assertRaisesRegex(RuntimeError, "WineUser32ModuleSHA256"):
            RUNTIME.verify_app(self.new, values)

    def baseline(self):
        with patch.object(RUNTIME, "run", side_effect=AssertionError("must not run Wine")):
            RUNTIME.baseline(self.contents, self.prefix)
        self.old = RUNTIME.read_json(self.state / "receipt.json")

    def assert_no_backups(self):
        self.assertFalse((self.state / "apps").exists())
        self.assertFalse((self.state / "backups").exists())

    def test_daemon_launcher_preserves_preflight_json(self):
        self.baseline()
        resources = self.new / "Resources/SWCLI"
        tools = resources / "bin"
        tools.mkdir(parents=True)
        for name in ("swcli-daemon-utils", "wine_runtime.py", "swcli_runtime.py", "swcli_update.py"):
            shutil.copy2(PROJECT / "scripts/swcli" / name, tools / name)
        python = resources / "runtime/PythonNative/bin/python3"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        (tools / "swcli-path").symlink_to("/usr/bin/false")
        env = dict(os.environ, MACSW_WINEPREFIX=str(self.prefix))
        env.pop("MACSW_SWCLI_LOCKED", None)

        def check(state, engine, action="start"):
            result = subprocess.run([tools / "swcli-daemon-utils", action, "--visible", "--json"],
                                    env=env, capture_output=True, text=True, timeout=15)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(result.stdout, result.stderr)
            data = json.loads(result.stdout)
            self.assertIs(data["success"], False)
            self.assertEqual(data["error"]["code"], "MacSWRuntimeNotReady")
            self.assertIn(data["error"]["message"], result.stderr)
            self.assertEqual(data["runtime_state"], state)
            self.assertEqual(data["runtime"], engine)
            self.assertIn("维护", data["maintenance"])
            self.assertIs(data["outcome_unknown"], False)
            self.assertIs(data["launch_attempted"], False)

        check("upgrade", "rosetta")
        with RUNTIME.launch_lock(self.prefix, exclusive=True):
            check("maintenance", None)
            (self.state / "pending.json").write_text("{}")
            check("upgrading", None)
            (self.state / "pending.json").unlink()
        RUNTIME.write_json(self.state / "receipt.json", dict(self.old, format=3, runtime="fex"))
        check("upgrade", "fex", "restart")
        (self.state / "pending.json").write_text("{}")
        check("recovery", "fex")
        (self.state / "pending.json").unlink()
        RUNTIME.write_json(self.state / "receipt.json", self.old)
        ready = subprocess.run([sys.executable, tools / "wine_runtime.py", "daemon-preflight",
                                "--contents", self.contents, "--prefix", self.prefix],
                               capture_output=True, text=True, check=True)
        self.assertEqual(ready.stdout.strip(), "rosetta")

    def test_baseline_only_records_metadata(self):
        self.baseline()
        self.assertEqual(RUNTIME.status(self.contents, self.prefix), "ready")
        self.assertEqual(self.old["format"], 2)
        self.assertNotIn("app", self.old)
        self.assert_no_backups()

    def test_patch_change_requires_upgrade_and_blocks_launch(self):
        self.baseline()
        self.assertEqual(RUNTIME.status(self.new, self.prefix), "upgrade")
        with self.assertRaisesRegex(RuntimeError, "未启动新版 Wine"):
            RUNTIME.require_ready(self.new, self.prefix)

    def test_identity_ignores_swcli_commit(self):
        self.assertNotIn("SWCLISourceCommit", RUNTIME.identity(self.contents))

    def test_native_panel_modules_require_a_complete_group_and_replace_old_builtins(self):
        values = RUNTIME.identity(self.new)
        values["WineNativeFilePanelPatchSHA256"] = "b" * 64
        self.manifest(self.new, values)
        with self.assertRaisesRegex(RuntimeError, "原生文件面板"):
            RUNTIME.identity(self.new)
        self.add_modules(self.new, values, RUNTIME.FILE_PANEL_MODULES)
        for directory in ("system32", "syswow64"):
            target = self.prefix / "drive_c/windows" / directory / "comdlg32.dll"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"old builtin")
        with patch.object(RUNTIME, "run"):
            RUNTIME.boot(self.new, self.prefix, self.state / "panel.log")
        for directory in ("system32", "syswow64"):
            self.assertEqual((self.prefix / "drive_c/windows" / directory / "comdlg32.dll").read_bytes(), b"fixture-module")

    def test_tools_disable_host_menu_builder_instead_of_inheriting_overrides(self):
        with patch.dict("os.environ", {"WINEDLLOVERRIDES": "winemenubuilder.exe=n,b;concrt140=b"}):
            env = RUNTIME.environment(self.new, self.prefix)
        self.assertEqual(env["WINEDLLOVERRIDES"], "winemenubuilder.exe=d")

    def test_panel_environment_uses_only_the_current_bundled_helper(self):
        helper = self.new / "Helpers/MacSWFilePanel.app/Contents/MacOS/MacSWFilePanel"
        with patch.dict("os.environ", {"MACSW_NATIVE_FILE_PANEL": "/untrusted/helper"}):
            self.assertNotIn("MACSW_NATIVE_FILE_PANEL", RUNTIME.environment(self.new, self.prefix))
            helper.parent.mkdir(parents=True)
            helper.write_bytes(b"fixture")
            helper.chmod(0o755)
            self.assertEqual(RUNTIME.environment(self.new, self.prefix)["MACSW_NATIVE_FILE_PANEL"], str(helper))

    def test_resource_alias_preserves_identity_and_hash_checks(self):
        values = RUNTIME.identity(self.new)
        alias = self.new / "Frameworks/wine"
        resource = self.new / "Resources/Wine"
        alias.rename(resource)
        alias.symlink_to("../Resources/Wine")
        RUNTIME.verify_app(self.new, values)
        (resource / RUNTIME.MODULES["WineLoaderSHA256"]).write_bytes(b"corrupt")
        with self.assertRaisesRegex(RuntimeError, "WineLoaderSHA256"):
            RUNTIME.verify_app(self.new, values)

    def test_finder_modules_replace_same_version_builtins_after_wineboot_stops(self):
        values = RUNTIME.identity(self.new)
        values["WineNativeFileManagerPatchSHA256"] = "a" * 64
        self.add_modules(self.new, values, RUNTIME.FILE_MANAGER_MODULES)
        calls = []
        def run(contents, prefix, arguments, log, **kwargs):
            calls.append((arguments, kwargs.get("server", False)))
            if "query" in arguments:
                for directory in ("system32", "syswow64"):
                    for name in ("shell32.dll", "explorer.exe"):
                        self.assertEqual((prefix / "drive_c/windows" / directory / name).read_bytes(), b"fixture-module")
        with patch.object(RUNTIME, "run", side_effect=run):
            RUNTIME.boot(self.new, self.prefix, self.state / "test.log")
        self.assertEqual(calls[:3], [([r"C:\windows\system32\wineboot.exe", "-u"], False),
                                     (["-k"], True), (["-w"], True)])
        self.assertEqual((self.prefix / "drive_c/windows/explorer.exe").read_bytes(), b"fixture-module")

    def test_finder_deployment_rejects_an_external_windows_directory(self):
        values = RUNTIME.identity(self.new)
        values["WineNativeFileManagerPatchSHA256"] = "a" * 64
        self.add_modules(self.new, values, RUNTIME.FILE_MANAGER_MODULES)
        external = self.root / "external"
        external.mkdir()
        (self.prefix / "drive_c/windows").symlink_to(external)
        with self.assertRaisesRegex(RuntimeError, "指向容器外部"):
            RUNTIME.deploy_file_manager(self.new, self.prefix)
        self.assertEqual(list(external.iterdir()), [])

    def test_extensions_validate_every_module_and_reject_partial_groups(self):
        for modules, extra, label in (
            (RUNTIME.MSXML_MODULES, {"WineMSXMLSchemaPatchSHA256": "1" * 64}, "MSXML"),
            (RUNTIME.WBEMPROX_MODULES, {"WineWbemproxPatchSHA256": "1" * 64}, "WMI"),
            (RUNTIME.WBEMPROX_MODULES, {"WineWbemproxPatchSHA256": "1" * 64,
                                        "WineWbemproxIPPatchSHA256": "2" * 64}, "WMI"),
            (RUNTIME.TOOLBOX_MODULES, {}, "Toolbox"),
            (RUNTIME.FILE_MANAGER_MODULES, {"WineNativeFileManagerPatchSHA256": "2" * 64}, "Finder"),
        ):
            original = RUNTIME.identity(self.new)
            values = {**original, **extra}
            self.add_modules(self.new, values, modules)
            RUNTIME.verify_app(self.new, values)
            for key, relative in modules.items():
                with self.subTest(key=key):
                    module = self.new / "Frameworks/wine" / relative.format(**values)
                    saved = module.read_bytes()
                    module.write_bytes(b"corrupt")
                    with self.assertRaisesRegex(RuntimeError, key):
                        RUNTIME.verify_app(self.new, values)
                    module.write_bytes(saved)
            for key in [*modules, *extra]:
                partial = {**original, key: "1" * 64}
                self.manifest(self.new, partial)
                with self.assertRaisesRegex(RuntimeError, label):
                    RUNTIME.identity(self.new)
                with self.assertRaisesRegex(RuntimeError, label):
                    RUNTIME.verify_app(self.new, partial)
            self.manifest(self.new, original)

    def test_baseline_cannot_bypass_version_change(self):
        self.baseline()
        with self.assertRaisesRegex(RuntimeError, "绕过"):
            RUNTIME.baseline(self.new, self.prefix)

    def test_stock_aero_is_enabled_only_on_first_themed_upgrade(self):
        self.baseline()
        key = "WineStatusPanePatchSHA256"
        values = dict(RUNTIME.identity(self.new), **{key: "new"})
        self.manifest(self.new, values)
        stock = (r"[Software\\Microsoft\\Windows\\CurrentVersion\\ThemeManager] 123" "\n"
                 r'"DllName"="C:\\windows\\resources\\themes\\aero\\aero.msstyles"' "\n"
                 '"ColorName"="Blue"\n"ThemeActive"="0"\n')
        for other in (stock.replace("aero", "other"), stock.replace("Blue", "Custom"),
                      stock.replace('"0"', '"1"'), stock.replace("ThemeManager", "Other"), ""):
            (self.prefix / "user.reg").write_text(other)
            self.assertFalse(RUNTIME.needs_aero_upgrade(self.prefix, {}, values))
        (self.prefix / "user.reg").write_text(stock)
        with patch.object(RUNTIME, "stop"), patch.object(RUNTIME, "boot"), patch.object(RUNTIME, "run") as run:
            RUNTIME.migrate(self.new, self.prefix)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[2][3:], ["/v", "ThemeActive", "/t", "REG_SZ", "/d", "1", "/f"])
            self.manifest(self.new, dict(values, WineTestPatchSHA256="later"))
            RUNTIME.migrate(self.new, self.prefix)
            run.assert_called_once()

    def test_success_uses_only_current_app_and_no_backup(self):
        self.baseline()
        with patch.object(RUNTIME, "stop") as stop, patch.object(RUNTIME, "boot") as boot:
            RUNTIME.migrate(self.new, self.prefix)
        self.assertEqual([call.args[0] for call in stop.call_args_list], [self.new, self.new])
        boot.assert_called_once_with(self.new, self.prefix, self.state / "migration.log")
        self.assertEqual(RUNTIME.status(self.new, self.prefix), "ready")
        self.assert_no_backups()
        self.assertNotIn("app", RUNTIME.read_json(self.state / "receipt.json"))

    def test_legacy_receipt_never_reads_old_archive_or_deletes_old_backups(self):
        self.baseline()
        RUNTIME.write_json(self.state / "receipt.json", {
            **self.old, "format": 1, "app": "/nonexistent/damaged/MacSW.app"})
        old_backup = self.state / "backups/keep-existing.txt"
        old_backup.parent.mkdir()
        old_backup.write_text("existing backup")
        with patch.object(RUNTIME, "stop") as stop, patch.object(RUNTIME, "boot"):
            RUNTIME.migrate(self.new, self.prefix)
        self.assertTrue(all(call.args[0] == self.new for call in stop.call_args_list))
        self.assertEqual(old_backup.read_text(), "existing backup")
        self.assertEqual(RUNTIME.read_json(self.state / "receipt.json")["format"], 2)

    def fail_boot(self):
        def boot(contents, prefix, log):
            (prefix / "user.reg").write_text("partially updated")
            raise RuntimeError("injected boot failure")
        with patch.object(RUNTIME, "stop"), patch.object(RUNTIME, "boot", side_effect=boot):
            with self.assertRaisesRegex(RuntimeError, "未备份且未自动回退"):
                RUNTIME.migrate(self.new, self.prefix)

    def test_failure_blocks_launch_without_claiming_rollback(self):
        self.baseline()
        self.fail_boot()
        self.assertEqual(RUNTIME.status(self.new, self.prefix), "recovery")
        self.assertEqual((self.prefix / "user.reg").read_text(), "partially updated")
        self.assertEqual(RUNTIME.read_json(self.state / "receipt.json"), self.old)
        self.assert_no_backups()
        with self.assertRaises(RuntimeError):
            RUNTIME.require_ready(self.new, self.prefix)

    def test_stale_mono_forces_upgrade_and_survives_retry(self):
        self.baseline()
        arm = RUNTIME.local_arm_mono(self.prefix)
        arm.parent.mkdir(parents=True)
        arm.write_bytes(b"legacy")
        self.assertEqual(RUNTIME.status(self.contents, self.prefix), "upgrade")
        with self.assertRaises(RuntimeError):
            RUNTIME.require_ready(self.contents, self.prefix)
        with patch.object(RUNTIME, "LEGACY_MONO_ARM64", RUNTIME.file_digest(arm)):
            self.fail_boot()
        self.assertFalse(arm.exists())
        parked = self.prefix / "drive_c/MacSW/FEXMono/bin" / arm.name
        self.assertEqual(parked.read_bytes(), b"legacy")
        with patch.object(RUNTIME, "stop"), patch.object(RUNTIME, "boot"):
            RUNTIME.migrate(self.new, self.prefix, retry=True)
        self.assertEqual(RUNTIME.status(self.new, self.prefix), "ready")
        self.assertEqual(parked.read_bytes(), b"legacy")

    def test_unknown_conflicting_or_linked_mono_is_not_moved(self):
        self.baseline()
        arm = RUNTIME.local_arm_mono(self.prefix)
        arm.parent.mkdir(parents=True)
        arm.write_bytes(b"unknown")
        parked = self.prefix / "drive_c/MacSW/FEXMono"
        with patch.object(RUNTIME, "stop"), patch.object(RUNTIME, "boot") as boot:
            with self.assertRaisesRegex(RuntimeError, "校验失败"):
                RUNTIME.migrate(self.new, self.prefix)
            self.assertFalse(parked.exists())
            parked.mkdir(parents=True)
            with patch.object(RUNTIME, "LEGACY_MONO_ARM64", RUNTIME.file_digest(arm)):
                with self.assertRaisesRegex(RuntimeError, "冲突"):
                    RUNTIME.migrate(self.new, self.prefix, retry=True)
                self.assertEqual(arm.read_bytes(), b"unknown")
                parked.rmdir()
                arm.rename(self.root / "outside")
                arm.symlink_to(self.root / "outside")
                with self.assertRaisesRegex(RuntimeError, "校验失败"):
                    RUNTIME.migrate(self.new, self.prefix, retry=True)
                self.assertTrue(arm.is_symlink())
                self.assertFalse(parked.exists())
            boot.assert_not_called()

    def test_explicit_retry_finishes_without_backup(self):
        self.baseline()
        self.fail_boot()
        with patch.object(RUNTIME, "stop"), patch.object(RUNTIME, "boot"):
            RUNTIME.migrate(self.new, self.prefix, retry=True)
        self.assertEqual(RUNTIME.status(self.new, self.prefix), "ready")
        self.assertFalse((self.state / "pending.json").exists())
        self.assert_no_backups()

    def test_retry_rejects_other_version_prefix_or_path(self):
        self.baseline()
        for field, value in (("identity", {}), ("prefix_id", "other"), ("active_app", "/other.app")):
            pending = {"format": 2, "mode": "in-place", "prefix_id": self.old["prefix_id"],
                       "identity": RUNTIME.identity(self.new), "active_app": str(self.new.parent.resolve())}
            pending[field] = value
            RUNTIME.write_json(self.state / "pending.json", pending)
            with patch.object(RUNTIME, "stop") as stop:
                with self.assertRaises(RuntimeError):
                    RUNTIME.migrate(self.new, self.prefix, retry=True)
                stop.assert_not_called()
            (self.state / "pending.json").unlink()

    def test_legacy_pending_is_preserved_and_not_executed(self):
        self.baseline()
        pending = {"format": 1, "backup": "/untrusted/path"}
        RUNTIME.write_json(self.state / "pending.json", pending)
        with patch.object(RUNTIME, "stop") as stop:
            with self.assertRaisesRegex(RuntimeError, "旧版"):
                RUNTIME.migrate(self.new, self.prefix, retry=True)
            stop.assert_not_called()
        self.assertEqual(RUNTIME.read_json(self.state / "pending.json"), pending)

    def test_stop_failure_leaves_receipt_and_container_untouched(self):
        self.baseline()
        with patch.object(RUNTIME, "stop", side_effect=RuntimeError("won't stop")), patch.object(RUNTIME, "boot") as boot:
            with self.assertRaisesRegex(RuntimeError, "won't stop"):
                RUNTIME.migrate(self.new, self.prefix)
            boot.assert_not_called()
        self.assertFalse((self.state / "pending.json").exists())
        self.assertEqual(RUNTIME.read_json(self.state / "receipt.json"), self.old)

    def test_corrupt_current_app_refused_before_stop(self):
        self.baseline()
        (self.new / "Frameworks/wine" / RUNTIME.MODULES["WineLoaderSHA256"]).write_text("corrupt")
        with patch.object(RUNTIME, "stop") as stop:
            with self.assertRaisesRegex(RuntimeError, "校验失败"):
                RUNTIME.migrate(self.new, self.prefix)
            stop.assert_not_called()

    def test_shutdown_uses_current_server_without_boot(self):
        self.baseline()
        with patch.object(RUNTIME, "stop") as stop, patch.object(RUNTIME, "boot") as boot:
            RUNTIME.shutdown(self.new, self.prefix)
        self.assertEqual(stop.call_args.args[0], self.new)
        boot.assert_not_called()

    def test_boot_rebinds_regasm_and_checks_current_dependencies(self):
        with patch.object(RUNTIME, "run") as run:
            RUNTIME.boot(self.new, self.prefix, self.state / "migration.log")
        for directory in ("Framework", "Framework64"):
            target = self.prefix / f"drive_c/windows/Microsoft.NET/{directory}/v4.0.30319/regasm.exe"
            self.assertEqual(target.read_bytes(), b"fixture-module")
        self.assertEqual(run.call_args_list[0].args[2], [r"C:\windows\system32\wineboot.exe", "-u"])
        self.assertTrue(all(call.args[0] == self.new for call in run.call_args_list))

    def test_stop_runs_only_current_server_k_and_w_for_selected_prefix(self):
        responses = [subprocess.CalledProcessError(1, "no server"), subprocess.CompletedProcess([], 0)]
        with patch.object(RUNTIME.subprocess, "run", side_effect=responses) as run:
            RUNTIME.stop(self.new, self.prefix, self.state / "migration.log")
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            [str(self.new / "Frameworks/wine/bin/wineserver"), "-k"],
            [str(self.new / "Frameworks/wine/bin/wineserver"), "-w"]])
        for call in run.call_args_list:
            self.assertEqual(call.kwargs["env"]["WINEPREFIX"], str(self.prefix))

    def test_stop_wait_failure_is_not_treated_as_success(self):
        responses = [subprocess.CompletedProcess([], 0), subprocess.CalledProcessError(2, "wait")]
        with patch.object(RUNTIME.subprocess, "run", side_effect=responses):
            with self.assertRaises(subprocess.CalledProcessError):
                RUNTIME.stop(self.new, self.prefix, self.state / "migration.log")

    def test_matching_identity_upgrade_is_noop(self):
        self.baseline()
        with patch.object(RUNTIME, "stop") as stop:
            RUNTIME.migrate(self.contents, self.prefix)
            stop.assert_not_called()

    def test_relocated_app_requires_rebinding(self):
        self.baseline()
        moved = self.root / "moved.app/Contents"
        shutil.copytree(self.contents, moved)
        self.assertEqual(RUNTIME.status(moved, self.prefix), "upgrade")
        with self.assertRaisesRegex(RuntimeError, "绕过"):
            RUNTIME.baseline(moved, self.prefix)

    def test_replaced_prefix_requires_baseline(self):
        self.baseline()
        (self.prefix / ".macsw-wine-prefix-id").unlink()
        self.assertEqual(RUNTIME.status(self.contents, self.prefix), "baseline")

    def test_launch_cannot_race_migration(self):
        self.baseline()
        with RUNTIME.launch_lock(self.prefix, exclusive=True):
            with patch.object(RUNTIME.subprocess, "Popen") as spawn:
                with self.assertRaisesRegex(RuntimeError, "正在执行"):
                    RUNTIME.launch(self.contents, self.prefix, ["must-not-launch"])
                spawn.assert_not_called()

    def test_unmanaged_prefix_untouched(self):
        foreign = self.root / "foreign-bottle"
        (foreign / "drive_c").mkdir(parents=True)
        self.assertEqual(RUNTIME.status(self.contents, foreign), "unmanaged")
        self.assertFalse(RUNTIME.state_root(foreign).exists())

    def test_pending_blocks_launch_and_baseline(self):
        self.baseline()
        RUNTIME.write_json(self.state / "pending.json", {"incomplete": True})
        self.assertEqual(RUNTIME.status(self.contents, self.prefix), "recovery")
        with self.assertRaises(RuntimeError):
            RUNTIME.require_ready(self.contents, self.prefix)
        with self.assertRaises(RuntimeError):
            RUNTIME.baseline(self.contents, self.prefix)

    def test_symlink_prefix_rejected(self):
        link = self.root / "link"
        link.symlink_to(self.prefix)
        with self.assertRaisesRegex(RuntimeError, "不安全"):
            RUNTIME.baseline(self.contents, link)


if __name__ == "__main__":
    unittest.main()
