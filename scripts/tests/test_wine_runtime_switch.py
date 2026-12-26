import contextlib
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.tests.test_wine_runtime_upgrade import RUNTIME


class WineRuntimeSwitchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="macsw-wine-switch-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.prefix = self.directory / "bottle"
        self.system32 = self.prefix / "drive_c/windows/system32"
        self.system32.mkdir(parents=True)
        drives = self.prefix / "dosdevices"
        drives.mkdir()
        (drives / "c:").symlink_to(self.prefix / "drive_c")
        self.external = self.directory / "original-user-data"
        self.external.write_text("host document")
        (self.prefix / "drive_c/external").symlink_to(self.external)
        self.document = self.prefix / "drive_c/important.CAD"
        self.document.write_text("existing document")
        for hive in ("system.reg", "user.reg", "userdef.reg"):
            (self.prefix / hive).write_text("WINE REGISTRY Version 2\n")
        # A previously customized Wow64 value must survive a round trip.
        self.original_wow64 = {"amd64": None, "x86": '@="original-wow64.dll"'}
        RUNTIME.wow64_registry(self.prefix / "system.reg", self.original_wow64)

        self.contents = self.directory / "MacSW.app/Contents"
        (self.contents / "Resources").mkdir(parents=True)
        self.values = {"WineVersion": "11.23", "MonoVersion": "11.3.0",
                       "FEXVersion": "11.23", "FEXMonoVersion": "11.3.0"}
        for key in RUNTIME.FEX_IDENTITY_KEYS:
            self.values.setdefault(key, "c" * 64 if key.endswith("SHA256") else "fixture")
        for flavor, modules in (("rosetta", RUNTIME.MODULES), ("fex", RUNTIME.FEX_MODULES)):
            for key, relative in modules.items():
                path = RUNTIME.runtime_root(self.contents, flavor) / relative.format(**self.values)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(key.encode())
                self.values[key] = RUNTIME.file_digest(path)
        self.write_manifest(self.values)
        RUNTIME.baseline(self.contents, self.prefix)
        self.state = RUNTIME.state_root(self.prefix)
        self.pending = self.state / "pending.json"
        self.receipt = self.state / "receipt.json"
        self.initial_receipt = RUNTIME.read_json(self.receipt)
        self.initial_inode = self.prefix.stat().st_ino

    def test_fex_msi_and_repair_refresh_all_engines(self):
        root = self.prefix / "drive_c/windows/mono/mono-2.0"
        arm = root / "bin/libmono-2.0-arm64.dll"
        arm.parent.mkdir(parents=True)
        arm.write_bytes(b"native")
        for key, (_, relative) in RUNTIME.FEX_MONO_OVERLAYS.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"unpatched")
        with self.assertRaisesRegex(RuntimeError, "Mono"):
            RUNTIME.sync_fex_mono(self.contents, self.prefix, self.values, verify_only=True)
        RUNTIME.sync_fex_mono(self.contents, self.prefix, self.values)
        RUNTIME.sync_fex_mono(self.contents, self.prefix, self.values, verify_only=True)
        self.assertEqual(arm.read_bytes(), b"FEXMonoDLLSHA256")
        for key, (_, relative) in RUNTIME.FEX_MONO_OVERLAYS.items():
            self.assertEqual((root / relative).read_bytes(), key.encode())
        target.unlink()
        target.symlink_to(self.external)
        with self.assertRaisesRegex(RuntimeError, "容器外"):
            RUNTIME.sync_fex_mono(self.contents, self.prefix, self.values)
        self.assertEqual(self.external.read_text(), "host document")

    def test_pending_fex_install_blocks_launch_and_existing_prefix_is_preserved(self):
        fresh = self.directory / "fresh"
        with (patch.object(RUNTIME, "check_switch_host"),
              patch.object(RUNTIME, "verify_switch_app")):
            with self.assertRaisesRegex(RuntimeError, "空白容器"):
                RUNTIME.begin_fex_install(self.contents, self.prefix)
            self.assertEqual(self.document.read_text(), "existing document")
            RUNTIME.begin_fex_install(self.contents, fresh)
        self.assertEqual(RUNTIME.status(self.contents, fresh), "installing-fex")
        self.assertEqual(RUNTIME.selected_runtime(fresh), "fex")
        with self.assertRaisesRegex(RuntimeError, "未启动"):
            RUNTIME.require_ready(self.contents, fresh)

    def test_repair_retry_rebinds_moved_or_updated_app_only_after_checks(self):
        with self.switch_fixtures():
            RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            RUNTIME.begin_fex_install(self.contents, self.prefix)
            original = RUNTIME.read_json(self.receipt)
            moved = self.directory / "Moved.app" / "Contents"
            self.contents.parent.rename(moved.parent)
            for changed in (False, True):
                if changed:
                    (moved / "Resources/BuildManifest.plist").write_bytes(
                        plistlib.dumps(dict(self.values, FEXVersion="11.24")))
                self.assertEqual(RUNTIME.status(moved, self.prefix), "resume-fex")
                with self.assertRaises(RuntimeError):
                    RUNTIME.prepare_fex_install(moved, self.prefix)
                with self.assertRaises(RuntimeError):
                    RUNTIME.finish_fex_install(moved, self.prefix)
                for guard in ("require_idle", "verify_switch_app"):
                    prior = self.receipt.read_bytes()
                    with patch.object(RUNTIME, guard, side_effect=RuntimeError("blocked")):
                        with self.assertRaisesRegex(RuntimeError, "blocked"):
                            RUNTIME.begin_fex_install(moved, self.prefix)
                    self.assertEqual(self.receipt.read_bytes(), prior)
                RUNTIME.begin_fex_install(moved, self.prefix)
                self.assertEqual(RUNTIME.status(moved, self.prefix), "installing-fex")
                with self.assertRaises(RuntimeError):
                    RUNTIME.require_ready(moved, self.prefix)
                self.assertEqual(RUNTIME.read_json(self.receipt), dict(
                    original, active_app=str(moved.parent), identity=RUNTIME.identity(moved, "fex")))
                self.assertEqual(self.document.read_text(), "existing document")
            (self.prefix / RUNTIME.PREFIX_MARKER).write_text("foreign")
            self.assertEqual(RUNTIME.status(moved, self.prefix), "invalid")
            with self.assertRaises(RuntimeError):
                RUNTIME.begin_fex_install(moved, self.prefix)

    def test_missing_fex_bottle_requires_explicit_reset(self):
        with self.switch_fixtures():
            RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            shutil.rmtree(self.prefix)
            self.assertEqual(RUNTIME.status(self.contents, self.prefix), "interrupted-clean")
            with self.assertRaises(RuntimeError):
                RUNTIME.require_ready(self.contents, self.prefix)
            with self.assertRaises(RuntimeError):
                RUNTIME.begin_fex_install(self.contents, self.prefix)
            self.assertFalse(self.prefix.exists())
            RUNTIME.reset_after_removal(self.prefix)
            RUNTIME.reset_after_removal(self.prefix)
            RUNTIME.begin_fex_install(self.contents, self.prefix)
            self.assertEqual(RUNTIME.status(self.contents, self.prefix), "installing-fex")
            shutil.rmtree(self.prefix)
            self.assertEqual(RUNTIME.status(self.contents, self.prefix), "interrupted-clean")
            RUNTIME.write_json(self.pending, {"runtime_switch": {}})
            self.assertEqual(RUNTIME.status(self.contents, self.prefix), "recovery")
            with self.assertRaises(RuntimeError):
                RUNTIME.reset_after_removal(self.prefix)
            self.assertTrue(self.receipt.exists())

    def test_fex_only_payload_reads_shared_managed_files_without_rosetta(self):
        shared = self.contents / "Resources/ManagedCOM"
        shared.mkdir()
        for key, name in RUNTIME.MANAGED_COM_FILES.items():
            shutil.copyfile(RUNTIME.managed_com_file(self.contents, self.values, key), shared / name)
        (self.contents / "Info.plist").write_bytes(plistlib.dumps({"MacSWWineVariant": "fex"}))
        shutil.rmtree(RUNTIME.runtime_root(self.contents, "rosetta"))
        RUNTIME.verify_app(self.contents, RUNTIME.identity(self.contents, "fex"))
        self.assertEqual(RUNTIME.status(self.contents, self.prefix), "requires-fex-migration")
        with self.assertRaises(RuntimeError):
            RUNTIME.require_ready(self.contents, self.prefix)
        (self.prefix / RUNTIME.PREFIX_MARKER).write_text("foreign")
        self.assertEqual(RUNTIME.status(self.contents, self.prefix), "invalid")
        self.receipt.unlink()
        self.assertEqual(RUNTIME.status(self.contents, self.prefix), "invalid")
        with self.assertRaisesRegex(RuntimeError, "仅包含 FEX"):
            RUNTIME.switch_runtime_locked(self.contents, self.prefix, "rosetta")
        (shared / "regasm-x64.exe").write_text("changed")
        with self.assertRaisesRegex(RuntimeError, "MonoRegAsmX64SHA256"):
            RUNTIME.verify_app(self.contents, RUNTIME.identity(self.contents, "fex"))

    def write_manifest(self, values):
        (self.contents / "Resources/BuildManifest.plist").write_bytes(plistlib.dumps(values))

    @staticmethod
    def simulate_exchange(left, right):
        temporary = right.parent / "test-swap"
        os.rename(left, temporary)
        os.rename(right, left)
        os.rename(temporary, right)

    @contextlib.contextmanager
    def switch_fixtures(self, *, probe_error=None):
        stack = contextlib.ExitStack()
        with stack:
            for helper in ("check_switch_host", "require_idle", "verify_switch_app", "stop", "finish_fex_trial"):
                stack.enter_context(patch.object(RUNTIME, helper))
            stack.enter_context(patch.object(RUNTIME.os, "sync"))
            stack.enter_context(patch.object(RUNTIME, "darwin_clone",
                                             side_effect=lambda src, dest: shutil.copytree(src, dest, symlinks=True)))
            stack.enter_context(patch.object(RUNTIME, "exchange_prefix", side_effect=self.simulate_exchange))
            stack.enter_context(patch.object(RUNTIME, "boot", side_effect=self.boot))
            probe = stack.enter_context(patch.object(RUNTIME, "probe_switch", side_effect=probe_error))
            yield probe

    def boot(self, _, candidate, log, *, runtime, workspace):
        self.assertEqual(candidate.parent, workspace)
        self.assertEqual(candidate.resolve(), candidate)
        self.assertNotEqual(candidate, self.prefix)
        self.assertEqual((candidate / "drive_c/important.CAD").read_text(), "existing document")
        self.assertEqual(os.readlink(candidate / "dosdevices/c:"), "../drive_c")
        (candidate / "user.reg").write_text(runtime)
        if runtime == "fex":
            for key, target in RUNTIME.fex_builtin_targets(candidate):
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(key.encode())

    def assert_clean(self):
        self.assertFalse(self.pending.exists())
        self.assertEqual(list(self.state.glob("switch-*")), [])
        self.assertEqual(self.document.read_text(), "existing document")
        self.assertEqual(self.external.read_text(), "host document")

    def test_fex_stages_verified_wineboot_before_cold_registry_query(self):
        from scripts import wine_fex
        key = "FEXWinebootARM64SHA256"
        self.assertEqual(wine_fex.MODULES[key], RUNTIME.FEX_MODULES[key])
        self.assertEqual(wine_fex.PE_MACHINES[wine_fex.MODULES[key]], 0xaa64)
        old = self.system32 / "wineboot.exe"
        old.write_bytes(b"old builtin")
        (self.system32.parent / "syswow64").mkdir()
        builtins = []
        for key_name, relative in RUNTIME.FEX_PE_MODULES.items():
            arm = "ARM64" in key_name
            folder = self.system32 if arm else self.system32.parent / "syswow64"
            builtins.append((folder / Path(relative).name, key_name, 0xaa64 if arm else 0x014c))
        builtins.append((self.system32.parent / "explorer.exe", "FEXExplorerARM64SHA256", 0xaa64))
        for path, module, machine in builtins:
            self.assertEqual(wine_fex.MODULES[module], RUNTIME.FEX_MODULES[module])
            self.assertEqual(wine_fex.PE_MACHINES[wine_fex.MODULES[module]], machine)
            path.write_bytes(b"old builtin")
        class QueryReached(Exception):
            pass

        def run(contents, prefix, args, log, **kw):
            if args[1] == "-u":
                self.assertEqual(Path(args[0]), RUNTIME.runtime_root(contents, "fex") / RUNTIME.FEX_MODULES[key])
                return
            self.assertEqual(RUNTIME.file_digest(old), self.values[key])
            for path, module, _ in builtins:
                self.assertEqual(RUNTIME.file_digest(path), self.values[module])
            raise QueryReached()

        with (patch.object(RUNTIME, "verify_seal"), patch.object(RUNTIME, "verify_app"),
              patch.object(RUNTIME, "stop"), patch.object(RUNTIME, "run", side_effect=run),
              self.assertRaises(QueryReached)):
            RUNTIME.boot(self.contents, self.prefix, self.directory / "log",
                         runtime="fex", workspace=self.directory)

    def test_repair_preserves_identity_and_rollback_in_standalone_fex(self):
        shared = self.contents / "Resources/ManagedCOM"
        shared.mkdir()
        for key, name in RUNTIME.MANAGED_COM_FILES.items():
            shutil.copyfile(RUNTIME.managed_com_file(self.contents, self.values, key), shared / name)
        (self.contents / "Info.plist").write_bytes(plistlib.dumps({"MacSWWineVariant": "fex"}))
        shutil.rmtree(RUNTIME.runtime_root(self.contents, "rosetta"))
        with self.switch_fixtures():
            RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            record = RUNTIME.read_json(self.receipt)
            self.assertEqual(record["rosetta_wow64"], self.original_wow64)
            alias = self.directory / "support-link"
            alias.symlink_to(self.prefix.parent, target_is_directory=True)
            for path in (alias / self.prefix.name, self.prefix):
                RUNTIME.begin_fex_install(self.contents, path)
                self.assertEqual(RUNTIME.status(self.contents, self.prefix), "installing-fex")
                self.assertEqual(RUNTIME.read_json(self.receipt), dict(record, installation_pending=True))
                self.assert_clean()

    def test_switch_round_trip_without_fex_in_rollback_app(self):
        with self.switch_fixtures() as probe:
            RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(RUNTIME.selected_runtime(self.prefix), "fex")
            self.assertEqual(RUNTIME.status(self.contents, self.prefix), "ready")
            self.assertEqual(RUNTIME.read_json(self.receipt)["format"], 3)
            self.assertEqual(RUNTIME.wow64_registry(self.prefix / "system.reg"), RUNTIME.fex_registry_entries())
            self.assertTrue((self.system32 / "libarm64ecfex.dll").exists())
            self.assert_clean()

            self.write_manifest({key: value for key, value in self.values.items() if not key.startswith("FEX")})
            shutil.rmtree(RUNTIME.runtime_root(self.contents, "fex"))
            self.assertEqual(RUNTIME.status(self.contents, self.prefix), "upgrade")
            RUNTIME.switch_runtime(self.contents, self.prefix, "rosetta")
            self.assertEqual(probe.call_count, 2)
        self.assertEqual(RUNTIME.selected_runtime(self.prefix), "rosetta")
        self.assertEqual(RUNTIME.status(self.contents, self.prefix), "ready")
        self.assertEqual(RUNTIME.read_json(self.receipt), self.initial_receipt)
        self.assertEqual(RUNTIME.wow64_registry(self.prefix / "system.reg"), self.original_wow64)
        self.assertFalse((self.system32 / "libarm64ecfex.dll").exists())
        self.assert_clean()

    def test_wineboot_replacing_file_panel_aborts_before_swap(self):
        def overwrite(contents, candidate, *args):
            (candidate / "drive_c/windows/system32/comdlg32.dll").write_bytes(b"old builtin")

        with self.switch_fixtures(probe_error=overwrite), self.assertRaisesRegex(RuntimeError, "comdlg32"):
            RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
        self.assertEqual(self.prefix.stat().st_ino, self.initial_inode)
        self.assertEqual(RUNTIME.read_json(self.receipt), self.initial_receipt)
        self.assert_clean()

    def test_probe_failure_retains_original_bottle_and_receipt(self):
        with self.switch_fixtures(probe_error=RuntimeError("inject probe failure")):
            with self.assertRaisesRegex(RuntimeError, "inject probe failure"):
                RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
        self.assertEqual(self.prefix.stat().st_ino, self.initial_inode)
        self.assertEqual(RUNTIME.read_json(self.receipt), self.initial_receipt)
        self.assertEqual((self.prefix / "user.reg").read_text(), "WINE REGISTRY Version 2\n")
        self.assert_clean()

    def test_launch_is_blocked_by_unfinished_transaction(self):
        with self.switch_fixtures(probe_error=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            self.assertEqual(RUNTIME.status(self.contents, self.prefix), "recovery")
            with patch.object(RUNTIME.subprocess, "Popen") as spawn:
                with self.assertRaisesRegex(RuntimeError, "未启动新版 Wine"):
                    RUNTIME.launch(self.contents, self.prefix, ["must-not-launch"])
                spawn.assert_not_called()
            RUNTIME.recover(self.contents, self.prefix)
        self.assertEqual(self.prefix.stat().st_ino, self.initial_inode)
        self.assert_equal_initial_receipt()

    def assert_equal_initial_receipt(self):
        self.assertEqual(RUNTIME.read_json(self.receipt), self.initial_receipt)
        self.assert_clean()

    def test_crash_between_swap_and_receipt_restores_original_inode(self):
        publish = RUNTIME.write_json

        def interrupt(path, value):
            if path == self.receipt:
                raise KeyboardInterrupt
            publish(path, value)

        with self.switch_fixtures():
            with patch.object(RUNTIME, "write_json", side_effect=interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            self.assertNotEqual(self.prefix.stat().st_ino, self.initial_inode)
            self.assertEqual(RUNTIME.status(self.contents, self.prefix), "recovery")
            RUNTIME.recover(self.contents, self.prefix)
        self.assertEqual(self.prefix.stat().st_ino, self.initial_inode)
        self.assert_equal_initial_receipt()

    def test_crash_after_receipt_keeps_new_bottle_and_finishes_cleanup(self):
        with self.switch_fixtures():
            with patch.object(RUNTIME, "remove_workspace", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            committed_inode = self.prefix.stat().st_ino
            self.assertNotEqual(committed_inode, self.initial_inode)
            self.assertEqual(RUNTIME.status(self.contents, self.prefix), "recovery")
            RUNTIME.recover(self.contents, self.prefix)
        self.assertEqual(self.prefix.stat().st_ino, committed_inode)
        self.assertEqual(RUNTIME.selected_runtime(self.prefix), "fex")
        self.assert_clean()

    def test_recovery_preserves_an_unexpected_directory(self):
        unrelated = self.directory / "unrelated"
        unrelated.mkdir()
        marker = unrelated / "file"
        marker.write_text("keep")
        with self.switch_fixtures(probe_error=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            workspace = next(self.state.glob("switch-*"))
            candidate = workspace / "candidate"
            candidate.rename(workspace / "previous-candidate")
            candidate.symlink_to(unrelated, target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, "不安全"):
                RUNTIME.recover(self.contents, self.prefix)
        self.assertEqual(marker.read_text(), "keep")
        self.assertTrue(self.pending.exists())

    def test_active_session_refuses_before_creating_transaction(self):
        with self.switch_fixtures() as probe:
            with patch.object(RUNTIME, "require_idle", side_effect=RuntimeError("会话活跃")):
                with self.assertRaisesRegex(RuntimeError, "会话活跃"):
                    RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            probe.assert_not_called()
        self.assert_equal_initial_receipt()

    def test_external_system_directory_is_rejected_before_boot(self):
        self.system32.rmdir()
        self.system32.symlink_to(self.directory, target_is_directory=True)
        with self.switch_fixtures() as probe:
            with self.assertRaisesRegex(RuntimeError, "目录指向外部"):
                RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            probe.assert_not_called()
        self.assert_equal_initial_receipt()

    def test_fex_launch_rejects_stale_rosetta_path(self):
        with self.switch_fixtures():
            RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
        with patch.object(RUNTIME.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(RuntimeError, "启动目标"):
                RUNTIME.launch(self.contents, self.prefix, [str(RUNTIME.loader_path(self.contents, "rosetta"))])
            spawn.assert_not_called()

    def test_reset_clears_only_receipt_after_explicit_bottle_removal(self):
        evidence = self.state / "migration.log"
        evidence.write_text("keep")
        with self.assertRaisesRegex(RuntimeError, "容器已删除后"):
            RUNTIME.reset_after_removal(self.prefix)
        self.assertTrue(self.receipt.exists())
        shutil.rmtree(self.prefix)
        RUNTIME.reset_after_removal(self.prefix)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(evidence.read_text(), "keep")

    def test_reset_refuses_pending_recovery_even_if_bottle_is_absent(self):
        shutil.rmtree(self.prefix)
        RUNTIME.write_json(self.pending, {"runtime_switch": {}})
        with self.assertRaisesRegex(RuntimeError, "待恢复"):
            RUNTIME.reset_after_removal(self.prefix)
        self.assertTrue(self.receipt.exists())
        self.assertTrue(self.pending.exists())

    def test_reset_requires_exclusive_lock(self):
        shutil.rmtree(self.prefix)
        with RUNTIME.launch_lock(self.prefix):
            with self.assertRaisesRegex(RuntimeError, "正在执行"):
                RUNTIME.reset_after_removal(self.prefix)
        self.assertTrue(self.receipt.exists())

    def test_fex_trial_waits_without_killing_and_requires_idle(self):
        log = self.state / "migration.log"
        with patch.object(RUNTIME, "verify_seal"), patch.object(RUNTIME, "run") as run, \
                patch.object(RUNTIME, "require_idle") as idle:
            RUNTIME.finish_fex_trial(self.contents, self.prefix, self.state, log)
            run.assert_called_once_with(self.contents, self.prefix, ["-w"], log,
                                        server=True, runtime="fex", workspace=self.state, timeout=30)
            idle.assert_called_once_with(self.prefix)

    def test_fex_drain_timeout_prevents_exchange_and_cleans_up(self):
        with self.switch_fixtures(), patch.object(RUNTIME, "finish_fex_trial",
                side_effect=RuntimeError("未正常退出")), patch.object(RUNTIME, "stop") as cleanup:
            with self.assertRaisesRegex(RuntimeError, "未正常退出"):
                RUNTIME.switch_runtime(self.contents, self.prefix, "fex")
            cleanup.assert_called_once()
            self.assertNotEqual(cleanup.call_args.args[1], self.prefix)
        self.assertEqual(self.prefix.stat().st_ino, self.initial_inode)
        self.assertEqual(RUNTIME.read_json(self.receipt), self.initial_receipt)
        self.assert_clean()

    def test_fex_network_requires_real_transfer_and_successful_exit(self):
        trial = self.state / "trial"
        trial.mkdir()
        log = self.state / "migration.log"
        def run(contents, candidate, args, output, **kwargs):
            stop.assert_called_once_with(contents, candidate, trial, log)
            if output == log:
                self.assertEqual(args, [r"C:\windows\system32\reg.exe", "query",
                                        r"HKCR\SldWorks.Application\CLSID"])
                self.assertEqual(kwargs, dict(runtime="fex", workspace=trial, timeout=30))
                return
            self.assertEqual(args[1:4], ["-I", "-B", "-c"])
            self.assertEqual(kwargs, dict(runtime="fex", workspace=trial, timeout=23))
            output.write_bytes(subprocess.check_output([sys.executable, *args[1:]], timeout=10))
        with patch.object(RUNTIME, "finish_fex_trial") as stop, patch.object(RUNTIME, "run", side_effect=run):
            with patch.object(RUNTIME, "time") as clock:
                clock.monotonic.side_effect = [10, 17]
                RUNTIME.probe_fex_network(self.contents, self.prefix, trial, log)
        output = trial / "network-probe.log"
        with patch.object(RUNTIME, "finish_fex_trial"), patch.object(RUNTIME, "run") as launch:
            launch.side_effect = subprocess.TimeoutExpired(["private"], 30)
            with self.assertRaisesRegex(RuntimeError, "TimeoutExpired"):
                RUNTIME.probe_fex_network(self.contents, self.prefix, trial, log)
            launch.assert_called_once()
            launch.reset_mock()
            launch.side_effect = [None, subprocess.TimeoutExpired(["private"], 23)]
            with self.assertRaisesRegex(RuntimeError, "TimeoutExpired.*start"):
                RUNTIME.probe_fex_network(self.contents, self.prefix, trial, log)
            launch.side_effect = lambda *a, **kw: output.write_bytes(b"python\r\nprivate\n")
            with self.assertRaisesRegex(RuntimeError, "missing marker.*python") as error:
                RUNTIME.probe_fex_network(self.contents, self.prefix, trial, log)
            self.assertNotIn("private", str(error.exception))

    def test_cold_fex_start_cannot_extend_network_deadline(self):
        with patch.object(RUNTIME, "finish_fex_trial"), patch.object(RUNTIME, "run") as launch, patch.object(RUNTIME, "time") as clock:
            clock.monotonic.side_effect = [10, 40]
            with self.assertRaisesRegex(RuntimeError, "原生会话启动超时"):
                RUNTIME.probe_fex_network(self.contents, self.prefix, self.state, self.state / "migration.log")
            launch.assert_called_once()

    def test_fex_mono_is_parked_and_restored_only_for_its_owner(self):
        local = self.prefix / "drive_c/windows/mono/mono-2.0"
        arm = local / "bin/libmono-2.0-arm64.dll"
        arm.parent.mkdir(parents=True)
        arm.write_bytes(b"FEXMonoDLLSHA256")
        fex = {"format": 3, "runtime": "fex", "identity": self.values}
        ros = self.initial_receipt
        RUNTIME.switch_local_mono(self.prefix, fex, ros)
        self.assertFalse(local.exists())
        held = self.prefix / "drive_c/MacSW/FEXMono/bin/libmono-2.0-arm64.dll"
        self.assertEqual(held.read_bytes(), b"FEXMonoDLLSHA256")
        held.write_bytes(b"changed")
        with self.assertRaisesRegex(RuntimeError, "校验失败"):
            RUNTIME.switch_local_mono(self.prefix, ros, fex)
        held.write_bytes(b"FEXMonoDLLSHA256")
        RUNTIME.switch_local_mono(self.prefix, ros, fex)
        self.assertEqual(arm.read_bytes(), b"FEXMonoDLLSHA256")

    def test_parked_mono_uses_prior_receipt_when_the_engine_changed(self):
        held = self.prefix / "drive_c/MacSW/FEXMono/bin/libmono-2.0-arm64.dll"
        held.parent.mkdir(parents=True)
        held.write_bytes(b"previous verified engine")
        old = dict(self.initial_receipt, parked_fex_mono=RUNTIME.file_digest(held))
        fex = {"format": 3, "runtime": "fex", "identity": self.values}
        RUNTIME.switch_local_mono(self.prefix, old, fex)
        self.assertFalse(held.exists())

    def test_rosetta_vc_requires_verified_cache_only_for_incompatible_modules(self):
        header = bytearray(64)
        header[:2] = b"MZ"
        struct.pack_into("<I", header, 60, len(header))
        for name in RUNTIME.VC_X64:
            (self.system32 / (name + ".dll")).write_bytes(header + b"PE\0\0" + struct.pack("<H", 0x8664))
        args = self.contents, self.prefix, self.state, self.state / "test.log"
        RUNTIME.ensure_rosetta_vc(*args)
        target = self.system32 / "vcruntime140.dll"
        arm = header + b"PE\0\0" + struct.pack("<H", 0xaa64)
        target.write_bytes(arm)
        installer = self.prefix / "drive_c/MacSW/VC_redist.x64.exe"
        installer.parent.mkdir(exist_ok=True)
        installer.write_bytes(b"wrong bundle")
        with self.assertRaisesRegex(RuntimeError, "vcruntime140.dll"):
            RUNTIME.ensure_rosetta_vc(*args)
        self.assertEqual(target.read_bytes(), arm)

    def test_probe_checks_x64_pe_and_a_matching_fex_trace(self):
        probe = RUNTIME.runtime_root(self.contents, "fex") / "probe-x64.exe"
        header = bytearray(64)
        header[:2] = b"MZ"
        struct.pack_into("<I", header, 60, len(header))
        probe.write_bytes(header + b"PE\0\0" + struct.pack("<H", 0x8664))
        target = {"format": 3, "runtime": "fex"}
        log = self.state / "migration.log"
        trial = self.state / "trial"
        trial.mkdir()
        program_output = b"Reported architecture: 9\r\nMacSW Windows x64 probe passed\r\n"

        def run(*arguments, **_):
            arguments[3].write_bytes(program_output + b'0024:trace:loaddll:build_module Loaded L"libarm64ecfex.dll"\n')

        with patch.object(RUNTIME, "run", side_effect=run), patch.object(RUNTIME, "probe_fex_network") as network:
            RUNTIME.probe_switch(self.contents, self.prefix, target, trial, log)
            network.assert_called_once_with(self.contents, self.prefix, trial, log)
            program_output = program_output.replace(b": 9", b": 90")
            with self.assertRaisesRegex(RuntimeError, "未证实"):
                RUNTIME.probe_switch(self.contents, self.prefix, target, trial, log)
        with patch.object(RUNTIME, "run", side_effect=AssertionError("ARM64 probe must not run")):
            probe.write_bytes(header + b"PE\0\0" + struct.pack("<H", 0xaa64))
            with self.assertRaisesRegex(RuntimeError, "PE 架构"):
                RUNTIME.probe_switch(self.contents, self.prefix, target, trial, log)

    @unittest.skipUnless(sys.platform == "darwin", "requires Darwin APFS APIs")
    def test_apfs_clone_and_exchange_preserve_independent_contents(self):
        clone = self.directory / "clone"
        alias = self.document.with_name("alias.CAD")
        os.link(self.document, alias)
        try:
            RUNTIME.darwin_clone(self.prefix, clone)
        except RuntimeError as error:
            self.skipTest(str(error))
        (clone / "drive_c/important.CAD").write_text("clone edits")
        self.assertEqual(self.document.read_text(), "existing document")
        self.assertTrue((clone / "drive_c/external").is_symlink())
        self.assertTrue((clone / "drive_c/important.CAD").samefile(clone / "drive_c/alias.CAD"))
        self.assertFalse((clone / "drive_c/important.CAD").samefile(self.document))
        RUNTIME.exchange_prefix(self.prefix, clone)
        self.assertEqual(self.document.read_text(), "clone edits")
        self.assertEqual((clone / "drive_c/important.CAD").read_text(), "existing document")


if __name__ == "__main__":
    unittest.main()
