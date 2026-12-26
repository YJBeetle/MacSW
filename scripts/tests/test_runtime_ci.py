"""Offline adapter checks; CAD semantics are owned exclusively by SWCLI."""

import importlib.util
import base64
import contextlib
import io
import json
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

PROJECT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("macsw_runtime_ci", PROJECT / "scripts/ci/verify-runtime.py")
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)
redact_spec = importlib.util.spec_from_file_location("macsw_redact", PROJECT / "scripts/ci/redact-evidence.py")
privacy = importlib.util.module_from_spec(redact_spec)
redact_spec.loader.exec_module(privacy)
mount_spec = importlib.util.spec_from_file_location("macsw_mount", PROJECT / "scripts/ci/mount-install.py")
media = importlib.util.module_from_spec(mount_spec)
mount_spec.loader.exec_module(media)
cache_spec = importlib.util.spec_from_file_location("macsw_base_cache", PROJECT / "scripts/ci/bottle-cache.py")
base_cache = importlib.util.module_from_spec(cache_spec)
cache_spec.loader.exec_module(base_cache)
restore_spec = importlib.util.spec_from_file_location("macsw_cache_diagnostic", PROJECT / "scripts/ci/restore-base.py")
restore_cache = importlib.util.module_from_spec(restore_spec)
restore_spec.loader.exec_module(restore_cache)
sync_spec = importlib.util.spec_from_file_location("macsw_runtime_sync", PROJECT / "scripts/swcli/swcli_runtime.py")
runtime_sync = importlib.util.module_from_spec(sync_spec)
sync_spec.loader.exec_module(runtime_sync)


class SignedArchitectureTests(unittest.TestCase):
    def test_mapped_modules_must_belong_to_the_signed_app_and_isolated_prefix(self):
        app = Path("/tmp/MacSW.app")
        prefix = Path("/tmp/MacSW-runtime/app-support/bottle")
        sw = prefix / "drive_c/Program Files/SOLIDWORKS Corp/SOLIDWORKS/SLDWORKS.exe"
        for architecture, runtime, unix in (
                ("rosetta", "Frameworks/wine", "x86_64-unix"),
                ("fex", "Resources/WineFEX", "aarch64-unix")):
            with self.subTest(architecture=architecture):
                library = app / "Contents" / runtime / "lib/wine" / unix
                modules = [library / "winemac.so", library / "win32u.so"]
                translator = library.parent / "aarch64-windows/libarm64ecfex.dll"
                if architecture == "fex":
                    modules.append(translator)
                output = "\n".join("n" + str(path.resolve()) for path in [sw, *modules])
                self.assertEqual(ci.signed_runtime_modules(output, app, prefix, architecture),
                                 sorted(path.name for path in modules))
                for path in [sw, *modules]:
                    with self.assertRaises(RuntimeError):
                        ci.signed_runtime_modules(output.replace(str(path.resolve()), "/wrong/" + path.name),
                                                  app, prefix, architecture)
                if architecture == "rosetta":
                    with self.assertRaises(RuntimeError):
                        ci.signed_runtime_modules(output + "\nn" + str(translator.resolve()), app, prefix, architecture)


    def test_fex_accepts_only_a_matching_staged_translator(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app, prefix = root / "MacSW.app", root / "prefix"
            wine = app / "Contents/Resources/WineFEX/lib/wine"
            bundled = wine / "aarch64-windows/libarm64ecfex.dll"
            staged = prefix / "drive_c/windows/system32/libarm64ecfex.dll"
            for path in (bundled, staged):
                path.parent.mkdir(parents=True)
                path.write_bytes(b"translator")
            paths = [
                wine / "aarch64-unix/winemac.so",
                wine / "aarch64-unix/win32u.so",
                prefix / "drive_c/SLDWORKS.exe",
                staged,
            ]
            listing = "\n".join("n" + str(path.resolve()) for path in paths)
            self.assertIn("libarm64ecfex.dll", ci.signed_runtime_modules(listing, app, prefix, "fex"))
            staged.write_bytes(b"different translator")
            with self.assertRaisesRegex(RuntimeError, "libarm64ecfex.dll"):
                ci.signed_runtime_modules(listing, app, prefix, "fex")


class RuntimeWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = (PROJECT / ".github/workflows/build-app.yml").read_text()
        self.checks = self.workflow.split("\n  checks:\n", 1)[1].split("\n  build:\n", 1)[0]
        self.build, self.runtime = self.workflow.split("\n  build:\n", 1)[1].split("\n  runtime-test:\n", 1)

    def test_host_default_and_explicit_full_only(self):
        selection = self.checks.split("MACSW_SWCLI_TESTS: ", 1)[1].splitlines()[0]
        self.assertEqual(selection, "${{ github.event_name == 'workflow_dispatch' && inputs.full_swcli_tests && 'full' || 'host' }}")
        bootstrap = (PROJECT / "scripts/test_bootstrap.sh").read_text()
        common, modes = bootstrap.split('case "${MACSW_SWCLI_TESTS:-host}" in')
        for command in ("scripts/test_swcli_launcher.sh", "scripts/tests", "swift test"):
            self.assertIn(command, common)
        full, host = modes.split("host)", 1)
        self.assertIn("scripts/ci/test-swcli-full.sh", full)
        for name in ("test_installed_command", "test_secure_transport", "test_daemon_manager",
                     "test_background_runtime", "test_host_processes", "test_runtime_state",
                     "test_daemon.DaemonProtocolTests.test_worker_termination_does_not_kill_attached_user_instance"):
            self.assertIn(name, host)
        for module in ("test_cli", "test_mcp", "test_daemon", "test_protocol", "test_runtime_sets", "test_export_validation"):
            self.assertNotIn(module, host.split())

    def test_full_swcli_ignores_parent_push_and_preserves_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner = root / "scripts/ci/run-portable-tests.py"
            runner.parent.mkdir(parents=True)
            runner.write_text(
                "import os, sys\n"
                "assert 'GITHUB_EVENT_NAME' not in os.environ\n"
                "assert os.environ['PYTHONPATH'] == os.path.join(os.getcwd(), 'src')\n"
                "print('detail from runner', file=sys.stderr)\n"
                "print('Ran 3 tests in 1.0s\\nOK (skipped=1)\\nRan 2 tests in 2.0s\\nOK')\n"
                "sys.exit(int(os.environ['RUNNER_RESULT']))\n")
            for code in (0, 9):
                result = subprocess.run(
                    ["bash", PROJECT / "scripts/ci/test-swcli-full.sh"], cwd=root,
                    env=dict(os.environ, GITHUB_REF="refs/heads/master", GITHUB_EVENT_NAME="push",
                             RUNNER_RESULT=str(code), TMPDIR=directory), capture_output=True, text=True)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(list(root.glob("macsw-swcli-tests.*")), [])
                if code:
                    self.assertIn("detail from runner", result.stderr)
                else:
                    self.assertNotIn("detail from runner", result.stdout + result.stderr)
                    self.assertEqual(result.stdout.splitlines(),
                                     ["Ran 3 tests in 1.0s", "OK (skipped=1)", "Ran 2 tests in 2.0s", "OK"])

    def test_official_actions_use_node24_versions_and_keep_archive_layout(self):
        actions = {
            "actions/checkout@v7": 5,
            "actions/cache@v6": 1,
            "actions/cache/restore@v6": 1,
            "actions/cache/save@v6": 1,
            "actions/upload-artifact@v7": 9,
            "actions/download-artifact@v8": 3,
        }
        for action, count in actions.items():
            self.assertEqual(self.workflow.count("uses: " + action + "\n"), count)
        uploads = self.workflow.split("uses: actions/upload-artifact@v7\n")[1:]
        for upload in uploads:
            step = upload.split("- name:", 1)[0]
            self.assertIn("archive: true", step)
        self.assertNotIn("ACTIONS_ALLOW_USE_UNSECURE_NODE_VERSION", self.workflow)

    def test_build_and_runtime_have_independent_results_and_concurrency(self):
        self.assertIn("run: make test", self.checks)
        self.assertNotIn("run: make test", self.build)
        self.assertIn("needs: [checks, tag-policy, rosetta-modules]", self.build)
        self.assertIn("make archive", self.build)
        self.assertNotIn("make ci", self.build)
        self.assertIn("needs: [build, tag-policy]", self.runtime)
        self.assertIn("group: macsw-build-${{ github.ref }}-${{ inputs.runtime_profile || 'visible-smoke' }}", self.build)
        self.assertIn("group: macsw-solidworks-runtime-${{ matrix.profile }}", self.runtime)
        self.assertIn("cancel-in-progress: false", self.runtime)
        summary_ids = {"summarize-" + kind for kind in ("checks", "build", "runtime")}
        summary_ids.update("upload-" + kind + "-summary" for kind in ("checks", "build", "runtime"))
        non_gating_ids = set()
        for step in self.workflow.split("      - name: ")[1:]:
            if "continue-on-error:" in step:
                identifier = next(line.removeprefix("        id: ") for line in step.splitlines()
                                  if line.startswith("        id: "))
                non_gating_ids.add(identifier)
                self.assertIn(identifier, summary_ids)
                self.assertIn("        if: always()", step)
                self.assertIn("        continue-on-error: true", step)
        self.assertEqual(non_gating_ids, summary_ids)
        self.assertNotIn("swift build", self.runtime)
        self.assertNotIn("make archive", self.runtime)

    def test_dual_build_requires_same_run_rosetta_modules(self):
        modules = self.workflow.split("\n  rosetta-modules:\n")[1].split("\n  checks:")[0]
        for item in ("runs-on: macos-26", "make winemac", "--show-sdk-version", "inputs.include_wine_fex",
                     "needs.tag-policy.outputs.wine_fex", 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"'):
            self.assertIn(item, modules)
        self.assertNotIn("secrets.", modules)
        self.assertIn("needs.rosetta-modules.result == 'success'", self.build)
        self.assertIn("needs.rosetta-modules.outputs.sha256", self.build)
        self.assertEqual(self.workflow.count("name: MacSW-Rosetta-modules-${{ github.sha }}"), 2)
        self.assertLess(self.build.index('= "$EXPECTED"'), self.build.index('tar -xzf "$archive"'))
        self.assertLess(self.build.index("make archive"), self.build.index('shasum -a 256 -c "$RUNNER_TEMP/rosetta-ntdll.sha256"'))

    def test_master_push_runs_checks_without_packaging(self):
        self.assertIn("github.event_name == 'push'", self.checks)
        self.assertIn("run: make test", self.checks)
        self.assertIn("./Dependencies/SWCLI[mcp]", self.checks)
        for heavy in ("make archive", "make app", "secrets.", "install-rosetta", "fetch_dependencies.sh"):
            self.assertNotIn(heavy, self.checks)
        build_guard = self.build.split("    steps:", 1)[0]
        self.assertIn("github.event_name == 'workflow_dispatch'", build_guard)
        self.assertIn("github.event_name == 'push'", build_guard)
        self.assertIn("needs: [checks, tag-policy, rosetta-modules]", build_guard)
        self.assertIn("inputs.verify_solidworks", build_guard)
        self.assertNotIn("secrets.", build_guard)

    def test_wine_push_scope(self):
        self.assertIn("needs.checks.outputs.wine_changed == 'true'", self.workflow)
        self.assertIn('python3 scripts/wine_patches.py fex apply', self.workflow)
        self.assertIn("github.event.before", self.checks)
        self.assertIn("      - '!**/*.md'", self.workflow)
        with tempfile.TemporaryDirectory() as tmp:
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=tmp, text=True).strip()

            def commit():
                git("add", "-A")
                git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "--no-gpg-sign", "-qm", "fixture")
                return git("rev-parse", "HEAD")

            def changed(before):
                return subprocess.check_output(
                    ["bash", PROJECT / "scripts/ci/wine-push-check.sh", before, git("rev-parse", "HEAD")],
                    cwd=tmp, text=True).strip()

            git("init", "-q")
            config = Path(tmp, "config/versions.env")
            config.parent.mkdir()
            config.write_text("APP_BUILD=1\nWINE_VERSION=1\n")
            base = commit()
            config.write_text("APP_BUILD=2\nWINE_VERSION=1\n")
            version = commit()
            self.assertEqual(changed(base), "wine_changed=false")
            config.write_text("APP_BUILD=2\nWINE_VERSION=2\n")
            commit()
            self.assertEqual(changed(version), "wine_changed=true")
            patch_file = Path(tmp, "patches/wine-crossover/example.patch")
            patch_file.parent.mkdir(parents=True)
            patch_file.touch()
            patched = commit()
            patch_file.unlink()
            commit()
            Path(tmp, "README.md").touch()
            commit()
            self.assertEqual(changed(patched), "wine_changed=true")
            self.assertEqual(changed("0" * 40), "wine_changed=true")

    def test_private_secrets_are_only_in_master_runtime_job(self):
        self.assertNotIn("secrets.RCLONE_CONFIG_B64", self.build)
        self.assertNotIn("secrets.SW_SERIAL_SOLIDWORKS", self.build)
        guard = self.runtime.split("    steps:", 1)[0]
        self.assertIn("github.repository == 'YJBeetle/MacSW'", guard)
        self.assertIn("github.ref == 'refs/heads/master'", guard)
        self.assertIn("startsWith(github.ref, 'refs/tags/v')", guard)
        self.assertIn("needs.tag-policy.result == 'success'", guard)
        self.assertIn("github.event_name == 'workflow_dispatch' && (inputs.verify_solidworks || inputs.include_wine_fex)", guard)
        master_push = "github.ref == 'refs/heads/master' && (github.event_name == 'push' ||"
        for job in (self.build, self.runtime):
            condition = job.split("    if: >-", 1)[1].split("    runs-on:", 1)[0].split("    strategy:", 1)[0]
            self.assertNotIn(master_push, condition)
            self.assertEqual(condition.count("github.event_name == 'push'"), 1)
            self.assertIn("github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')", condition)
        self.assertNotIn("pull_request", self.workflow)
        self.assertIn("contents: read", guard)
        self.assertNotIn("contents: write", guard)
        self.assertNotIn("Publish Release Assets", self.build)
        self.assertNotIn("softprops/action-gh-release", self.workflow)
        self.assertNotIn("contents: write", self.workflow)
        self.assertIn('tags: ["v*"]', self.workflow)
        policy = self.workflow.split("  tag-policy:", 1)[1].split("  checks:", 1)[0]
        self.assertIn("ref: master", policy)
        self.assertIn("fetch-depth: 0", policy)
        self.assertNotIn("secrets.", policy)
        self.assertNotIn("Publish Release Assets", self.runtime)

    def test_download_assets_cache_uses_dependency_identity_not_swcli_source_pin(self):
        load = self.build.split("- name: Load build configuration", 1)[1].split("- name:", 1)[0]
        self.assertIn("scripts/ci/cache-identity.py assets", load)
        source_hash = next(line for line in load.splitlines() if "MACSW_ASSETS_HASH:" in line)
        self.assertIn("config/swcli-wheels.tsv", source_hash)
        self.assertIn("scripts/fetch_dependencies.sh", source_hash)
        self.assertIn("patches/wine-crossover/**", source_hash)
        self.assertNotIn("config/versions.env", source_hash)
        step = self.build.split("- name: Cache pinned Wine runtime and 7zz", 1)[1].split("- name:", 1)[0]
        self.assertIn("macsw-runtime-assets-v2-", step)
        self.assertIn("steps.build-config.outputs.runtime_cache_identity", step)
        self.assertNotIn("config/versions.env", step)
        self.assertNotIn("Dependencies/SWCLI", step)

    def test_runtime_downloads_and_verifies_same_run_archives_before_unpacking(self):
        for name in ("MacSW-macOS-App", "MacSW-CI-Helpers"):
            self.assertIn("name: " + name, self.build)
            self.assertIn("name: " + name, self.runtime)
        downloads = self.runtime.split("- name: Download this run's MacSW App artifact", 1)[1].split(
            "- name: Prepare private runtime test bundle", 1)[0]
        self.assertEqual(downloads.count("uses: actions/download-artifact@v8"), 2)
        for override in ("run-id:", "github-token:", "repository:"):
            self.assertNotIn(override, downloads)
        for output in ("app_archive", "app_sha256", "helpers_sha256"):
            self.assertIn("needs.build.outputs." + output, self.runtime)
        self.assertIn('archive="$RUNNER_TEMP/MacSW-build-artifacts/$MACSW_APP_ARCHIVE"', self.runtime)
        for archive in ("archive", "helpers"):
            self.assertLess(self.runtime.index('shasum -a 256 "$' + archive + '"'),
                            self.runtime.index('ditto -x -k "$archive"'))
        self.assertIn('tar -czf build/ci/MacSW-CI-Helpers.tar.gz -C "$binary_dir" MacSWCI MacSWCIRuntime', self.build)
        self.assertIn("scripts/diagnostics/check_bitmap_opengl.c -lopengl32 -lgdi32", self.build)
        self.assertIn("scripts/diagnostics/check_cgl_renderer.c -framework OpenGL", self.build)
        for architecture in ("arm64", "x86_64"):
            self.assertIn("check_cgl_" + architecture, self.build)
        self.assertIn('codesign --verify --verbose=2 "$probe"', self.runtime)
        self.assertIn('check_bitmap_opengl.exe', self.runtime)
        self.assertIn('tar -xzf "$helpers"', self.runtime)
        self.assertIn('test -x "$RUNNER_TEMP/MacSW-runtime/MacSW.app/Contents/MacOS/MacSWCI"', self.runtime)

    def test_official_cache_and_always_cleanup_stay_in_runtime_job(self):
        snapshot = self.runtime.index("- name: Save only verified official base")
        fixtures = self.runtime.index("- name: Prepare temporary licensing and runtime fixtures")
        gates = self.runtime.index("- name: Lightweight visible SOLIDWORKS smoke")
        self.assertLess(snapshot, fixtures)
        self.assertLess(fixtures, gates)
        self.assertIn("TAR_OPTIONS: --same-permissions", self.runtime)
        self.assertNotIn("macsw-installed-base-v3-", self.build)
        self.assertEqual(self.runtime.count("key: macsw-installed-base-v3-"), 2)
        self.assertNotIn("restore-keys:", self.runtime)
        identity = self.runtime.split("- name: Resolve installed base cache identity", 1)[1].split("- name:", 1)[0]
        self.assertIn("scripts/ci/cache-identity.py installed-base", identity)
        self.assertIn("secrets.RCLONE_CONFIG_B64", identity)
        self.assertEqual(self.runtime.count("env.MACSW_BASE_CONTEXT != ''"), 3)
        self.assertNotIn("'config/versions.env'", identity)
        for step in ("Stop isolated runtime test bottle", "Redact runtime evidence before publication",
                     "Upload sanitized runtime and installer evidence (no license files)"):
            section = self.runtime.split("- name: " + step, 1)[1].split("- name:", 1)[0]
            self.assertIn("if: always()", section)
        upload = self.runtime.split("- name: Upload sanitized runtime", 1)[1]
        self.assertIn("steps.redact-runtime.outcome == 'success'", upload)

    def test_default_smoke_and_manual_hidden_diagnostics_are_disjoint(self):
        step = self.runtime.split("- name: Lightweight visible SOLIDWORKS smoke", 1)[1].split("- name:", 1)[0]
        diagnostic = self.runtime.split("- name: Hidden SOLIDWORKS verification", 1)[1].split("- name:", 1)[0]
        self.assertIn("matrix.profile == 'visible-smoke'", step)
        self.assertIn("--profile visible-smoke", step)
        self.assertIn("timeout-minutes: 30", step)
        self.assertIn("matrix.profile == 'hidden-full'", diagnostic)
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.diagnostic_test_set || 'all'", diagnostic)
        self.assertIn("--profile hidden-full", diagnostic)
        self.assertIn("diagnostic_args+=(--diagnostic-visible)", diagnostic)
        self.assertIn("Visible comparison requires a selected diagnostic set", diagnostic)
        self.assertIn("timeout-minutes: 330", diagnostic)
        self.assertNotIn("runtime_suite", self.workflow)
        self.assertNotIn("visible+hidden", self.workflow)
        self.assertIn("options: [visible-smoke, visible-release, release-candidate, hidden-release, hidden-full]", self.workflow)
        self.assertIn("default: visible-smoke", self.workflow)
        for selected in (step, diagnostic):
            self.assertIn("--renderer '${{ inputs.runtime_renderer || 'auto' }}'", selected)
        self.assertLess(ci.VISIBLE_TIMEOUT_SECONDS + ci.STARTUP_TIMEOUT_SECONDS + 30 + 120, 30 * 60)
        self.assertLess(ci.SETS_TIMEOUT_SECONDS["full"], 330 * 60)
        self.assertIn("matrix:", self.runtime)
        self.assertIn('["visible-release","hidden-release"]', self.runtime)
        smoke = self.runtime.split("- name: Hidden SOLIDWORKS release smoke", 1)[1].split("- name: Hidden SOLIDWORKS verification", 1)[0]
        self.assertIn("matrix.profile == 'hidden-release'", smoke)
        self.assertIn("--profile hidden-release --renderer software", smoke)
        self.assertIn('MacSW-runtime/evidence/${{ matrix.profile }}', step)
        self.assertIn('MacSW-runtime/evidence/${{ matrix.profile }}', diagnostic)
        self.assertNotIn("SIGNING_", self.runtime)
        self.assertIn("name: MacSW-SOLIDWORKS-runtime-evidence-${{ matrix.profile }}\n", self.runtime)
        self.assertIn("timeout-minutes: 360", self.runtime.split("steps:", 1)[0])


class RuntimeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name).resolve()
        self.environment = patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "RUNNER_TEMP": str(self.directory),
                                                  "SW_SERIAL_SOLIDWORKS": "private", "RCLONE_CONFIG_B64": "private"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.root = self.directory / "MacSW-runtime"
        self.app = self.root / "MacSW.app"
        self.app.mkdir(parents=True)
        (self.root / "app-support/bottle/dosdevices").mkdir(parents=True)

    def gate(self, suite="full", profile=None):
        return ci.RuntimeGate(self.app, self.root / "evidence", suite=suite, profile=profile)

    def test_installed_base_gb_template_is_explicit_and_ambiguity_fails(self):
        prefix = self.root / "app-support/bottle"
        script = PROJECT / "Dependencies/SWCLI/scripts/ci/verify-runtime-sets.py"
        with patch.dict(os.environ, {"SWCLI_DRAWING_TEMPLATE": ""}):
            with self.assertRaisesRegex(RuntimeError, "missing or ambiguous"):
                ci.installed_drawing_template(script, prefix)
            template = prefix / "drive_c/Program Files/SOLIDWORKS/data/templates/gb.drwdot"
            template.parent.mkdir(parents=True)
            template.write_bytes(b"official base template")
            self.assertEqual(ci.installed_drawing_template(script, prefix), template.resolve())
            other = prefix / "drive_c/Program Files/OtherSW/data/templates/gb.drwdot"
            other.parent.mkdir(parents=True)
            other.write_bytes(b"another base template")
            with self.assertRaisesRegex(RuntimeError, "missing or ambiguous"):
                ci.installed_drawing_template(script, prefix)
            with patch.dict(os.environ, {"SWCLI_DRAWING_TEMPLATE": str(other)}):
                self.assertEqual(ci.installed_drawing_template(script, prefix), other.resolve())

    def test_log_snapshot_is_bounded_and_preserves_inherited_write_offset(self):
        native_pread = os.pread
        with tempfile.TemporaryFile() as log:
            log.write(b"initial")
            log.flush()
            def append_during_read(fd, size, offset):
                os.write(fd, b" later")
                return native_pread(fd, size, offset)
            with patch.object(ci.os, "pread", side_effect=append_during_read):
                self.assertEqual(ci.snapshot_output(log), "initial")
            self.assertEqual(log.tell(), len(b"initial later"))
            self.assertEqual(native_pread(log.fileno(), 100, 0), b"initial later")

    def test_command_uses_regular_files_and_records_real_exit_and_text(self):
        gate = self.gate()
        def spawn(arguments, **kwargs):
            for name in ("stdout", "stderr"):
                self.assertTrue(stat.S_ISREG(os.fstat(kwargs[name].fileno()).st_mode))
            self.assertNotIn("capture_output", kwargs)
            self.assertEqual(kwargs["env"], gate.env)
            kwargs["stdout"].write("结果\r\n".encode())
            kwargs["stdout"].flush()
            kwargs["stderr"].write(b"diagnostic\xff\r")
            kwargs["stderr"].flush()
            return SimpleNamespace(pid=123, wait=lambda timeout: 0)
        with patch.object(ci.subprocess, "Popen", side_effect=spawn):
            self.assertEqual(gate.command([Path("probe"), "argument"], timeout=60), "结果\n")
        entry = gate.record["commands"][0]
        self.assertTrue(entry["completed"])
        self.assertEqual(entry["unix_pid"], 123)
        self.assertEqual(entry["exit_code"], 0)
        self.assertEqual(entry["stderr"], "diagnostic\ufffd\n")
        self.assertNotIn("running_at_timeout", entry)
        self.assertLessEqual(entry["started_utc_time"], entry["finished_utc_time"])
        self.assertEqual(json.loads(gate.record_path.read_text())["commands"][0], entry)

    def test_shared_progress_has_observation_times_and_does_not_move_writer_offset(self):
        evidence = self.directory / "progress.log"
        with tempfile.TemporaryFile() as output, contextlib.redirect_stdout(io.StringIO()) as printed:
            observer = ci.SharedGateProgress(output, evidence, "visible.modeling", 10)
            output.write(b'Modeling gate: document.create\n{"secret":"private"}\n')
            output.flush()
            position = output.tell()
            with patch.object(ci.time, "monotonic", return_value=12.5):
                observer.capture()
            self.assertEqual(output.tell(), position)
            output.write(b"Modeling gate: sketch.")
            output.flush()
            observer.capture()  # A partial line is not yet progress.
            output.write(b"rectangle\nModeling gate: /private/token\n")
            output.flush()
            with patch.object(ci.time, "monotonic", return_value=18):
                observer.capture()
            records = [json.loads(line) for line in evidence.read_text().splitlines()]
            self.assertEqual([record["stage"] for record in records], ["document.create", "sketch.rectangle"])
            self.assertEqual(records[0]["elapsed_seconds"], 2.5)
            self.assertIsNone(records[0]["since_previous_progress_seconds"])
            self.assertEqual(records[1]["since_previous_progress_seconds"], 5.5)
            self.assertTrue(records[0]["observed_utc_time"].endswith("+00:00"))
            self.assertEqual(records[1]["timing_basis"], "stdout-observed")
            self.assertNotIn("private", printed.getvalue())

    def test_shared_progress_rejects_overlong_lines_and_keeps_all_gate_prefixes(self):
        evidence = self.directory / "progress.log"
        with tempfile.TemporaryFile() as output, contextlib.redirect_stdout(io.StringIO()):
            observer = ci.SharedGateProgress(output, evidence, "hidden.driving", time.monotonic())
            output.write(b"private" * 12000)
            output.flush()
            observer.capture()
            output.write(b"\nDriving-dimension gate: front starting\nToolbox gate: gb.configured\n")
            output.flush()
            observer.stop()
            records = [json.loads(line) for line in evidence.read_text().splitlines()]
            self.assertEqual([record["stage"] for record in records], ["front starting", "gb.configured"])

    def test_shared_progress_diagnostic_io_failure_does_not_change_command_result(self):
        gate = self.gate()
        def spawn(arguments, **kwargs):
            kwargs["stdout"].write(b"Modeling gate: document.create\n")
            kwargs["stdout"].flush()
            return SimpleNamespace(pid=123, wait=lambda timeout: 0)
        with patch.object(ci.subprocess, "Popen", side_effect=spawn), \
                patch.object(ci.SharedGateProgress, "capture", side_effect=OSError("unavailable")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(gate.command(["verify-modeling.py"]), "Modeling gate: document.create\n")
        self.assertTrue(gate.record["commands"][0]["completed"])

    def test_shared_progress_does_not_hide_failure_or_change_deadline(self):
        gate = self.gate()
        def spawn(arguments, **kwargs):
            kwargs["stdout"].write(b"Modeling gate: sketch.rectangle\n")
            kwargs["stdout"].flush()
            def wait(timeout):
                self.assertEqual(timeout, 60)
                return 7
            return SimpleNamespace(pid=123, wait=wait)
        with patch.object(ci.subprocess, "Popen", side_effect=spawn), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            with self.assertRaisesRegex(RuntimeError, "Command failed"):
                gate.command(["verify-modeling.py"], timeout=60)
        records = [json.loads(line) for line in printed.getvalue().splitlines()]
        self.assertEqual(records[0]["event"], "macsw.shared-step-progress")
        self.assertEqual(records[-1]["event"], "macsw.shared-command-end")
        self.assertEqual(records[-1]["exit_code"], 7)

    def test_command_returns_without_waiting_for_descendant_log_handles(self):
        gate = self.gate()
        release = self.directory / "release"
        ready = self.directory / "ready"
        done = self.directory / "done"
        child = ("from pathlib import Path; import sys,time; "
                 "release,ready,done=map(Path,sys.argv[1:]); ready.touch(); "
                 "deadline=time.monotonic()+30\n"
                 "while not release.exists() and time.monotonic()<deadline: time.sleep(0.02)\n"
                 "done.touch()\n")
        parent = ("from pathlib import Path; import subprocess,sys,time; "
                  "subprocess.Popen([sys.executable,'-c',sys.argv[1],*sys.argv[2:]]); "
                  "ready=Path(sys.argv[3]); deadline=time.monotonic()+10\n"
                  "while not ready.exists() and time.monotonic()<deadline: time.sleep(0.02)\n"
                  "assert ready.exists(); print('parent done'); print('diagnostic',file=sys.stderr)\n")
        try:
            output = gate.command([sys.executable, "-c", parent, child, release, ready, done], timeout=5)
            self.assertEqual(output, "parent done\n")
            self.assertTrue(ready.exists())
            self.assertFalse(done.exists())  # The descendant still holds both log descriptors.
            self.assertEqual(gate.record["commands"][0]["exit_code"], 0)
            self.assertEqual(gate.record["commands"][0]["stderr"], "diagnostic\n")
        finally:
            release.touch()
            deadline = time.monotonic() + 5
            while ready.exists() and not done.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
        self.assertTrue(done.exists())

    def test_command_success_output_cannot_hide_nonzero_exit(self):
        gate = self.gate()
        with self.assertRaisesRegex(RuntimeError, "Command failed"):
            gate.command([sys.executable, "-c", "print('{\"success\":true}'); raise SystemExit(7)"])
        entry = gate.record["commands"][0]
        self.assertTrue(entry["completed"])
        self.assertEqual(entry["exit_code"], 7)
        self.assertIn('"success":true', entry["stdout"])

    def test_command_real_timeout_remains_failure_and_keeps_partial_logs(self):
        gate = self.gate()
        script = "import sys,time; print('partial',flush=True); print('diagnostic',file=sys.stderr,flush=True); time.sleep(30)"
        with self.assertRaises(subprocess.TimeoutExpired):
            gate.command([sys.executable, "-c", script], timeout=1)
        entry = gate.record["commands"][0]
        self.assertFalse(entry["completed"])
        self.assertTrue(entry["running_at_timeout"])
        self.assertNotEqual(entry["exit_code"], 0)
        self.assertEqual(entry["stdout"], "partial\n")
        self.assertEqual(entry["stderr"], "diagnostic\n")
        with self.assertRaises(ProcessLookupError):
            os.kill(entry["unix_pid"], 0)

    def test_command_exit_racing_with_timeout_is_not_reclassified_as_success(self):
        gate = self.gate()
        with patch.object(ci.subprocess, "Popen") as spawn:
            process = spawn.return_value
            process.pid = 123
            process.returncode = 0
            process.poll.return_value = 0
            process.wait.side_effect = subprocess.TimeoutExpired(["probe"], 60)
            with self.assertRaises(subprocess.TimeoutExpired):
                gate.command(["probe"], timeout=60)
            process.kill.assert_not_called()
        entry = gate.record["commands"][0]
        self.assertFalse(entry["completed"])
        self.assertFalse(entry["running_at_timeout"])
        self.assertEqual(entry["exit_code"], 0)
        self.assertEqual(entry["error"], "Outer command deadline exceeded")

    def test_command_termination_timeout_is_reported_without_hiding_original_failure(self):
        gate = self.gate()
        original = subprocess.TimeoutExpired(["probe"], 60)
        with patch.object(ci.subprocess, "Popen") as spawn:
            process = spawn.return_value
            process.pid = 123
            process.returncode = None
            process.poll.return_value = None
            process.wait.side_effect = [original, subprocess.TimeoutExpired(["probe"], 5)]
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                gate.command(["probe"], timeout=60)
            self.assertIs(caught.exception, original)
            process.kill.assert_called_once_with()
        entry = gate.record["commands"][0]
        self.assertFalse(entry["completed"])
        self.assertTrue(entry["running_at_timeout"])
        self.assertIsNone(entry["exit_code"])
        self.assertEqual(entry["cleanup_error"], "Command did not exit after termination")

    def test_process_metrics_keep_only_numeric_fields_of_known_wine_processes(self):
        output = "\n".join([
            r"42 75.5 12:34.50 4096 Rs C:\Program Files\SOLIDWORKS\sldworks.exe",
            r"43 0.0 0:00.10 1024 S C:\MacSW\Python311\python.exe",
            "44 1.5 1:02:03 512 S " + str(self.app / "Contents/Frameworks/wine/bin/wineserver"),
            "45 0.0 0:00 100 S /usr/bin/python3",
            r"46 0.0 0:00 100 S C:\private\unknown.exe",
            r"47 0.0 0:00 100 S C:\MacSW\Python311\python.exe --token private",
        ])
        result = ci.wine_process_metrics(output, self.app)
        self.assertEqual([row["unix_pid"] for row in result], [42, 43, 44])
        self.assertEqual(result[0], {"name": "sldworks.exe", "unix_pid": 42, "cpu_percent": 75.5,
                                     "cpu_seconds": 754.5, "resident_kib": 4096, "state": "Rs"})
        self.assertEqual(result[2]["cpu_seconds"], 3723)
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("command", json.dumps(result))
        self.assertNotIn(str(self.app), json.dumps(result))

    def test_process_metrics_reject_nonfinite_or_malformed_numbers(self):
        output = "\n".join(
            prefix + r" C:\MacSW\Python311\python.exe" for prefix in [
                "bad 0 0:00 100 S", "0 0 0:00 100 S", "1 nan 0:00 100 S", "1 inf 0:00 100 S",
                "1 0 nan 100 S", "1 0 0:00 -1 S", "1 -1 0:00 100 S", "1 0 0:00 100 secret123",
                "1 0 0:00:00:00 100 S", "1 0 1e308:00:00 100 S",
            ])
        self.assertEqual(ci.wine_process_metrics(output, self.app), [])

    def test_process_metrics_recognize_wineserver_through_resource_alias(self):
        runtime = self.app / "Contents/Resources/Wine"
        server = runtime / "bin/wineserver"
        server.parent.mkdir(parents=True)
        server.write_bytes(b"fixture")
        alias = self.app / "Contents/Frameworks/wine"
        alias.parent.mkdir(parents=True)
        alias.symlink_to("../Resources/Wine")
        commands = [str(alias / "bin/wineserver"), str(server.resolve()),
                    str(self.root / "unrelated/Contents/Resources/Wine/bin/wineserver")]
        output = "\n".join(str(i) + " 1.5 0:01 512 S " + command for i, command in enumerate(commands, 41))
        result = ci.wine_process_metrics(output, self.app)
        self.assertEqual([row["unix_pid"] for row in result], [41, 42])
        self.assertEqual([row["name"] for row in result], ["wineserver", "wineserver"])
        self.assertNotIn(str(self.app), json.dumps(result))

    def test_host_metrics_capture_without_com_or_forwarded_secrets(self):
        gate = self.gate()
        gate.record["phase"] = "visible.modeling"
        metrics = ci.HostMetrics(gate, "visible")
        with patch.object(ci.os, "getloadavg", return_value=(1, 2, 3)), \
                patch.object(ci.shutil, "disk_usage", return_value=SimpleNamespace(free=12345)), \
                patch.object(ci.subprocess, "run", return_value=SimpleNamespace(
                    returncode=0, stdout=r"42 1 0:00 100 S C:\MacSW\Python311\python.exe", stderr="private")) as run:
            metrics.capture()
            metrics.capture()
        self.assertEqual(run.call_args_list[0].args[0], ["/bin/ps", "-axo", "pid=,pcpu=,time=,rss=,stat=,comm="])
        self.assertEqual(run.call_args_list[0].kwargs["timeout"], 5)
        self.assertEqual(run.call_args.kwargs["env"], {"LC_ALL": "C", "LANG": "C"})
        text = (gate.evidence / "visible-host-metrics.log").read_text()
        records = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["phase"], "visible.modeling")
        self.assertEqual(records[0]["free_disk_bytes"], 12345)
        self.assertEqual(records[0]["load_average"], [1, 2, 3])
        self.assertNotIn("private", text)

    def test_host_metrics_tool_failure_is_a_diagnostic_gap_not_a_gate_failure(self):
        gate = self.gate()
        metrics = ci.HostMetrics(gate, "visible")
        with patch.object(ci.subprocess, "run", side_effect=OSError("private command line")):
            metrics.capture()
        record = json.loads((gate.evidence / "visible-host-metrics.log").read_text())
        self.assertEqual(record["diagnostic_error"], "OSError")
        self.assertNotIn("private", json.dumps(record))
        self.assertFalse(gate.record["completed"])

    def test_progress_is_minute_bounded_numeric_observation_not_health(self):
        gate = self.gate()
        gate.record["phase"] = "hidden.driving"
        metrics = ci.HostMetrics(gate, "hidden")
        metrics.started_at = 0
        output = io.StringIO()
        with patch.object(ci.time, "monotonic", side_effect=[0, 59, 60, 119, 120]), \
                patch.object(ci.subprocess, "run", return_value=SimpleNamespace(
                    returncode=0, stdout=r"42 75.5 0:00 100 S C:\SW\sldworks.exe", stderr="private")), \
                patch.object(metrics, "sample_stalled_host", return_value=None), \
                contextlib.redirect_stdout(output):
            for _ in range(5):
                metrics.capture()
        records = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([row["elapsed_seconds"] for row in records], [0, 60, 120])
        self.assertTrue(all(row == {"event": "macsw.runtime-progress", "phase": "hidden.driving",
                                   "elapsed_seconds": row["elapsed_seconds"],
                                   "observed_sw_processes": 1, "sw_cpu_percent": 75.5}
                            for row in records))
        self.assertNotIn("private", output.getvalue())
        self.assertFalse(gate.record["completed"])

    def stall_metrics(self):
        gate = self.gate()
        gate.record["hosts"] = [{"mode": "visible", "host": {"owned_by_daemon": True}}]
        # Constructor and observations must share a synthetic clock. Mixing
        # runner uptime with the small timestamps below makes periodic sampling
        # depend on how recently the machine booted.
        with patch.object(ci.time, "monotonic", return_value=0):
            metrics = ci.HostMetrics(gate, "visible")
        event = {"event": "swcli.native-call", "worker_pid": 32, "request_id": "request-1",
                 "sequence": 78, "phase": "begin", "call": "FirstFeature", "stage": "read",
                 "operation": "feature.extrude", "monotonic_seconds": 999999}
        path = gate.evidence / "visible-daemon.log"
        path.write_text("Wine diagnostics\n" + json.dumps(event) + "\n")
        return gate, metrics, event, path, [{"name": "sldworks.exe", "unix_pid": 42}]

    def test_native_stall_samples_one_owned_host_after_unchanged_boundary(self):
        gate, metrics, event, path, targets = self.stall_metrics()
        with patch.object(ci.time, "monotonic", side_effect=[10, 39, 40, 41]), \
                patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertIsNone(metrics.sample_stalled_host(targets))
            self.assertIsNone(metrics.sample_stalled_host(targets))
            result = metrics.sample_stalled_host(targets)
            self.assertIsNone(metrics.sample_stalled_host(targets))
        self.assertEqual(result["call"], "FirstFeature")
        self.assertEqual(result["request_id"], "request-1")
        run.assert_called_once_with(
            ["/usr/bin/sample", "42", "2", "10", "-file", str(gate.evidence / "visible-native-sample-001.log")],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=30, env={"LC_ALL": "C", "LANG": "C"})
        self.assertFalse(gate.record["completed"])

    def test_native_stall_end_or_new_call_resets_observation_without_sampling(self):
        _, metrics, event, path, targets = self.stall_metrics()
        # Stay before the periodic deadline: this case tests boundary resets,
        # not the independently covered sampling of progressing requests.
        with patch.object(ci.time, "monotonic", side_effect=[10, 20, 30, 50]), \
                patch.object(ci.subprocess, "run") as run:
            self.assertIsNone(metrics.sample_stalled_host(targets))
            event["phase"] = "end"
            path.write_text(json.dumps(event) + "\n")
            self.assertIsNone(metrics.sample_stalled_host(targets))
            event.update(phase="begin", sequence=79)
            path.write_text(json.dumps(event) + "\n")
            self.assertIsNone(metrics.sample_stalled_host(targets))
            self.assertIsNone(metrics.sample_stalled_host(targets))
        run.assert_not_called()

    def test_native_samples_repeat_at_minute_intervals_without_overwriting_and_are_capped(self):
        gate, metrics, _, _, targets = self.stall_metrics()
        with patch.object(ci.time, "monotonic", side_effect=[10, 40, 99, 100, 160]), \
                patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertIsNone(metrics.sample_stalled_host(targets))
            first = metrics.sample_stalled_host(targets)
            self.assertIsNone(metrics.sample_stalled_host(targets))
            second = metrics.sample_stalled_host(targets)
            third = metrics.sample_stalled_host(targets)
            metrics.sample_state["count"] = ci.NATIVE_SAMPLE_LIMIT_PER_MODE
            self.assertIsNone(metrics.sample_stalled_host(targets))
        self.assertEqual(run.call_count, 3)
        self.assertEqual([row["evidence"] for row in (first, second, third)],
                         [f"visible-native-sample-{n:03}.log" for n in (1, 2, 3)])
        self.assertTrue(all(row["reason"] == "stalled" for row in (first, second, third)))
        self.assertFalse(gate.record["completed"])

    def test_native_sample_keeps_boundary_when_wine_noise_pushes_it_out_of_tail(self):
        _, metrics, event, path, targets = self.stall_metrics()
        with patch.object(ci.time, "monotonic", side_effect=[10, 40, 100]), \
                patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertIsNone(metrics.sample_stalled_host(targets))
            with path.open("a") as stream:
                stream.write("Wine diagnostic noise\n" * 10000)
            result = metrics.sample_stalled_host(targets)
            self.assertEqual(result["boundary_source"], "cached-observation")
            self.assertEqual(result["request_id"], event["request_id"])
            event.update(stage="operation", phase="end")
            with path.open("a") as stream:
                stream.write(json.dumps(event) + "\n")
            self.assertIsNone(metrics.sample_stalled_host(targets))
        run.assert_called_once()

    def test_native_sample_drops_cached_boundary_on_log_truncation_or_replacement(self):
        gate, _, event, path, targets = self.stall_metrics()
        for replace in (False, True):
            with self.subTest(replace=replace):
                path.write_text(json.dumps(event) + "\n")
                with patch.object(ci.time, "monotonic", return_value=10), \
                        patch.object(ci.subprocess, "run") as run:
                    metrics = ci.HostMetrics(gate, "visible")
                    self.assertIsNone(metrics.sample_stalled_host(targets))
                    if replace:
                        replacement = path.with_suffix(".replacement")
                        replacement.write_text("Wine diagnostics\n" * 10000)
                        replacement.replace(path)
                    else:
                        path.write_text("Wine diagnostics\n")
                    self.assertIsNone(metrics.sample_stalled_host(targets))
                    self.assertIsNone(metrics.last_native_payload)
                run.assert_not_called()

    def test_native_periodic_samples_capture_progressing_calls_but_not_idle_ends(self):
        _, metrics, event, path, targets = self.stall_metrics()
        metrics.started_at = 0
        with patch.object(ci.time, "monotonic", side_effect=[10, 70, 130, 191]), \
                patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertIsNone(metrics.sample_stalled_host(targets))
            event.update(sequence=100, phase="end")
            path.write_text(json.dumps(event) + "\n")
            first = metrics.sample_stalled_host(targets)
            event.update(sequence=300)
            path.write_text(json.dumps(event) + "\n")
            second = metrics.sample_stalled_host(targets)
            self.assertIsNone(metrics.sample_stalled_host(targets))
        self.assertEqual(run.call_count, 2)
        self.assertEqual([first["reason"], second["reason"]], ["periodic", "periodic"])
        self.assertEqual(second["boundary_phase"], "end")

    def test_native_sample_rate_and_numbering_survive_shared_gate_transitions(self):
        gate, metrics, _, _, targets = self.stall_metrics()
        metrics.started_at = 0
        with patch.object(ci.time, "monotonic", return_value=60), \
                patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0)):
            first = metrics.sample_stalled_host(targets)
        successor = ci.HostMetrics(gate, "visible")
        with patch.object(ci.time, "monotonic", side_effect=[119, 120]), \
                patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertIsNone(successor.sample_stalled_host(targets))
            second = successor.sample_stalled_host(targets)
        run.assert_called_once()
        self.assertEqual(first["sample_index"], 1)
        self.assertEqual(second["sample_index"], 2)

    def test_native_completed_operation_is_not_sampled_even_when_periodic_is_due(self):
        _, metrics, event, path, targets = self.stall_metrics()
        metrics.started_at = 0
        event.update(phase="end", stage="operation")
        path.write_text(json.dumps(event) + "\n")
        with patch.object(ci.time, "monotonic", return_value=100), \
                patch.object(ci.subprocess, "run") as run:
            self.assertIsNone(metrics.sample_stalled_host(targets))
        run.assert_not_called()

    def test_system_memory_metrics_keep_only_numeric_allowlisted_fields(self):
        outputs = [
            'Mach Virtual Memory Statistics: (page size of 16384 bytes)\n'
            'Pages free: 12.\nPages occupied by compressor: 34.\n'
            'Swapins: 5.\nSwapouts: 6.\nPrivate text: secret\n',
            'total = 1024.00M used = 256.00M free = 768.00M (encrypted) secret',
            'System-wide memory free percentage: 42%\nsecret',
        ]
        with patch.object(ci.subprocess, "run", side_effect=[
                SimpleNamespace(returncode=0, stdout=text) for text in outputs]) as run:
            result = ci.system_memory_metrics()
        self.assertEqual(result, {
            "vm_stat": {"page_size_bytes": 16384, "counters": {
                "pages_free": 12, "pages_occupied_by_compressor": 34, "swapins": 5, "swapouts": 6}},
            "swap": {"total_bytes": 1024 * 1024 ** 2, "used_bytes": 256 * 1024 ** 2,
                     "free_bytes": 768 * 1024 ** 2}, "available_percent": 42})
        self.assertEqual(run.call_args_list[-1].args[0], ["/usr/bin/memory_pressure", "-Q"])
        for call in run.call_args_list:
            self.assertEqual(call.kwargs["timeout"], 2)
            self.assertEqual(call.kwargs["env"], {"LC_ALL": "C", "LANG": "C"})
        self.assertNotIn("secret", json.dumps(result))

    def test_system_memory_failures_are_independent_sanitized_diagnostic_gaps(self):
        for response in (OSError("secret"), subprocess.TimeoutExpired("secret", 2),
                         SimpleNamespace(returncode=1, stdout="secret"),
                         SimpleNamespace(returncode=0, stdout="secret")):
            with self.subTest(response=type(response).__name__):
                kwargs = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response}
                with patch.object(ci.subprocess, "run", **kwargs) as run:
                    result = ci.system_memory_metrics()
                self.assertEqual(set(result["diagnostic_errors"]), {"vm_stat", "swap", "pressure"})
                self.assertEqual(run.call_count, 3)
                self.assertNotIn("secret", json.dumps(result))

    def test_system_memory_capture_is_minute_bounded_and_does_not_decide_success(self):
        gate = self.gate()
        metrics = ci.HostMetrics(gate, "visible")
        metrics.started_at = 0
        with patch.object(ci.time, "monotonic", side_effect=[0, 59, 60, 119, 120]), \
                patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="")), \
                patch.object(ci, "system_memory_metrics", return_value={"available_percent": 42}) as memory, \
                patch.object(metrics, "sample_stalled_host", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()):
            for _ in range(5):
                metrics.capture()
        self.assertEqual(memory.call_count, 3)
        records = [json.loads(line) for line in (gate.evidence / "visible-host-metrics.log").read_text().splitlines()]
        self.assertEqual([row["elapsed_seconds"] for row in records if "system_memory" in row], [0, 60, 120])
        self.assertFalse(gate.record["completed"])

    def test_native_stall_never_samples_shared_ambiguous_missing_or_stopped_hosts(self):
        gate, metrics, event, path, targets = self.stall_metrics()
        metrics.last_native_event = (32, "request-1", 78, "begin")
        metrics.last_native_change = 0
        with patch.object(ci.time, "monotonic", return_value=100), \
                patch.object(ci.subprocess, "run") as run:
            gate.record["hosts"][0]["host"]["owned_by_daemon"] = False
            self.assertIsNone(metrics.sample_stalled_host(targets))
            gate.record["hosts"][0]["host"]["owned_by_daemon"] = True
            for processes in ([], targets * 2):
                self.assertIsNone(metrics.sample_stalled_host(processes))
            metrics.stopped.set()
            self.assertIsNone(metrics.sample_stalled_host(targets))
        run.assert_not_called()

    def test_native_stall_tool_failure_is_rate_limited_and_keeps_private_text_out(self):
        _, metrics, event, path, targets = self.stall_metrics()
        with patch.object(ci.time, "monotonic", side_effect=[10, 40, 41]), \
                patch.object(ci.subprocess, "run", side_effect=OSError("private native text")) as run:
            self.assertIsNone(metrics.sample_stalled_host(targets))
            result = metrics.sample_stalled_host(targets)
            self.assertIsNone(metrics.sample_stalled_host(targets))
        self.assertEqual(result["diagnostic_error"], "OSError")
        self.assertEqual(result["request_id"], "request-1")
        self.assertEqual(result["unix_pid"], 42)
        self.assertEqual(result["call"], "FirstFeature")
        self.assertFalse(result["evidence_present"])
        self.assertNotIn("private", json.dumps(result))
        run.assert_called_once()

    def test_native_stall_timeout_retains_boundary_and_partial_report(self):
        gate, metrics, event, path, targets = self.stall_metrics()
        output = gate.evidence / "visible-native-sample-001.log"
        def sample(*args, **kwargs):
            output.write_text("partial sample report\n")
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"], stderr="private error")
        with patch.object(ci.time, "monotonic", side_effect=[10, 40, 41]), \
                patch.object(ci.subprocess, "run", side_effect=sample) as run:
            self.assertIsNone(metrics.sample_stalled_host(targets))
            result = metrics.sample_stalled_host(targets)
            self.assertIsNone(metrics.sample_stalled_host(targets))
        self.assertEqual(result["diagnostic_error"], "TimeoutExpired")
        self.assertEqual(result["request_id"], "request-1")
        self.assertEqual(result["sequence"], 78)
        self.assertEqual(result["tool_timeout_seconds"], 30)
        self.assertTrue(result["evidence_present"])
        self.assertNotIn("private", json.dumps(result))
        run.assert_called_once()

    def test_native_stall_tolerates_missing_malformed_and_no_native_boundary(self):
        _, metrics, event, path, targets = self.stall_metrics()
        with patch.object(ci.subprocess, "run") as run:
            for text in ("", "Wine diagnostics only\n", '{"event": "swcli.native-call", broken\n'):
                path.write_text(text)
                self.assertIsNone(metrics.sample_stalled_host(targets))
            path.unlink()
            self.assertIsNone(metrics.sample_stalled_host(targets))
        run.assert_not_called()

    def test_metrics_context_stops_sampler_and_preserves_original_gate_error(self):
        metrics = ci.HostMetrics(self.gate(), "visible")
        with patch.object(metrics.thread, "start") as start, patch.object(metrics.thread, "join") as join:
            with self.assertRaisesRegex(RuntimeError, "original gate error"):
                with metrics:
                    raise RuntimeError("original gate error")
        start.assert_called_once_with()
        join.assert_called_once_with(timeout=62)
        self.assertTrue(metrics.stopped.is_set())

    def test_metrics_thread_creation_failure_does_not_block_shared_gate(self):
        metrics = ci.HostMetrics(self.gate(), "visible")
        with patch.object(metrics.thread, "start", side_effect=RuntimeError("no thread")), \
                patch.object(metrics.thread, "join") as join:
            with metrics:
                pass
        join.assert_not_called()

    def test_runtime_captures_wine_com_diagnostics_without_credentials(self):
        gate = self.gate()
        self.assertEqual(gate.env["WINEDEBUG"], "-all,err+ole,warn+ole,+seh,+loaddll,+timestamp,+wgl")
        self.assertNotIn("+opengl", gate.env["WINEDEBUG"])
        self.assertEqual(gate.env["SWCLI_TRACE_NATIVE_CALLS"], "1")
        # One COM activation, bounded below swclid's 300-second startup budget.
        self.assertEqual(gate.env["WINE_SOLIDWORKS_STARTUP_TIMEOUT"], "240")
        self.assertNotIn("SW_SERIAL_SOLIDWORKS", gate.env)
        self.assertNotIn("RCLONE_CONFIG_B64", gate.env)

    def test_non_ci_and_user_app_are_rejected(self):
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "false"}):
            with self.assertRaisesRegex(RuntimeError, "runner required"):
                self.gate()
        with self.assertRaisesRegex(RuntimeError, "isolated CI"):
            ci.RuntimeGate(Path("/Applications/MacSW.app"), self.root / "evidence")

    def test_workflow_profile_paths_are_accepted_and_keep_separate_receipts(self):
        for profile in ("visible-smoke", "hidden-full"):
            with self.subTest(profile=profile):
                evidence = self.root / "evidence" / profile
                gate = ci.RuntimeGate(self.app, evidence, profile=profile)
                self.assertEqual(gate.evidence, evidence)
                self.assertEqual(gate.record_path, evidence / "runtime.json")
                self.assertEqual(gate.record["profile"], profile)
                gate.record_path.write_text("previous evidence")
                with self.assertRaisesRegex(RuntimeError, "overwrite previous evidence"):
                    ci.RuntimeGate(self.app, evidence, profile=profile)
                # Each workflow matrix job owns a separate bottle. Reset only
                # this fixture's mapping before checking the second profile.
                (self.root / "app-support/bottle/dosdevices/m:").unlink()

    def test_profile_evidence_rejects_unselected_paths_and_symlink_escape(self):
        for relative in ("evidence/hidden-full", "evidence/other", "evidence/visible-smoke/nested",
                         "evidence/../private", "outside"):
            with self.subTest(relative=relative):
                evidence = self.root / relative
                with self.assertRaisesRegex(RuntimeError, "isolated CI"):
                    ci.RuntimeGate(self.app, evidence, profile="visible-smoke")
                self.assertFalse(evidence.exists())
        outside = self.directory / "outside-evidence"
        outside.mkdir()
        evidence = self.root / "evidence" / "visible-smoke"
        evidence.parent.mkdir()
        evidence.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, "isolated CI"):
            ci.RuntimeGate(self.app, evidence, profile="visible-smoke")
        self.assertEqual(list(outside.iterdir()), [])

    def test_acquisition_evidence_does_not_claim_host_readiness(self):
        gate = self.gate()
        event = {"action": "daemon.startup", "ok": True, "phase": "host-acquired",
                 "host": {"owned_by_daemon": True, "process_id": 472}}
        (gate.evidence / "visible-daemon.log").write_text(
            "Wine diagnostic\n{invalid\n" + json.dumps(event) + "\n"
            + json.dumps({"action": "daemon.serve", "ok": False}) + "\n")
        gate.collect_startup_evidence()
        self.assertEqual(gate.record["host_acquisitions"], [{"mode": "visible", "host": event["host"]}])
        self.assertEqual(gate.record["hosts"], [])
        self.assertFalse(gate.record["completed"])

    def test_loopback_control_runs_on_ephemeral_local_port(self):
        result = subprocess.run([sys.executable, "-I", "-B", "-c", ci.LOOPBACK_CONTROL],
                                timeout=10, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.splitlines(), ["python", "socket-imported", "created", "bound",
                                                      "listening", "connected", "accepted", "received"])

    def test_signed_fex_repair_preserves_prior_model_outputs(self):
        outputs = []
        with patch.dict(os.environ, {"MACSW_CI_APP": str(self.app), "MACSW_STANDALONE_PREVIEW": "true"}):
            for phase in ("signed-fex", "signed-fex-fresh-install", "signed-fex-repair"):
                gate = ci.RuntimeGate(self.app, self.root / "evidence" / phase,
                                      profile="visible-release", architecture="fex")
                try:
                    output = gate.prefix / "drive_c/MacSW/CI" / phase / "visible/release-model"
                    with patch.object(ci, "HostMetrics", side_effect=RuntimeError("model directory ready")):
                        with self.assertRaisesRegex(RuntimeError, "model directory ready"):
                            gate.check_release_model("visible", {})
                        marker = output / "modeling.json"
                        marker.write_text(phase)
                        outputs.append(marker)
                        with self.assertRaises(FileExistsError):
                            gate.check_release_model("visible", {})
                finally:
                    gate.mapping.unlink()
        self.assertEqual([path.read_text() for path in outputs],
                         ["signed-fex", "signed-fex-fresh-install", "signed-fex-repair"])

    def test_failed_fex_preparation_preserves_original_failure_and_limits_evidence(self):
        with patch.dict(os.environ, {"MACSW_CI_APP": str(self.app)}):
            gate = ci.RuntimeGate(self.app, self.root / "evidence/signed-fex",
                                  profile="visible-release", architecture="fex")
        def run(args, **opts):
            if args[0] == "/bin/ps":
                return SimpleNamespace(stdout="21 0.1 0:01 64 S C:\\private\\lmgrd.exe\n"
                                              "22 0.1 0:01 64 S C:\\other.exe private\n")
            self.assertEqual(args[:5], [str(self.app / "Contents/Resources/WineFEX/bin/wine"),
                                        r"C:\MacSW\Python311\python.exe", "-I", "-B", "-c"])
            self.assertNotIn("SW_SERIAL_SOLIDWORKS", opts["env"])
            self.assertNotIn("WINELOADER", opts["env"])
            self.assertEqual(opts["env"]["WINEDEBUG"], "-all,+loaddll")
            os.write(opts["stderr"].fileno(), b'0024:trace:loaddll:build_module Loaded L"C:\\\\private\\\\Python311.DLL"\n'
                                               b'0024:trace:loaddll:build_module Loaded L"private.dll"\n'
                                               b'ignored ws2_32.dll\n')
            os.write(opts["stdout"].fileno(), b"python\r\nprivate\nbound\r\n")
            raise subprocess.TimeoutExpired(args, 30)
        with patch.object(ci, "verify_swcli_deployment", return_value={"verified": True}), \
                patch.object(gate, "command", side_effect=["", RuntimeError("original")]) as command, \
                patch.object(ci.subprocess, "run", side_effect=run):
            with self.assertRaisesRegex(RuntimeError, "original"):
                gate.prepare("visible")
        self.assertEqual(command.call_count, 2)
        self.assertFalse(gate.record["completed"])
        info = gate.record["fex_prepare_diagnostics"]
        self.assertEqual([p["name"] for p in info["processes"]], ["lmgrd.exe"])
        self.assertNotIn("private", json.dumps(info))
        self.assertNotIn("x64_loader", info)
        self.assertEqual(info["x64_loopback"], {"error": "TimeoutExpired", "stages": ["python", "bound"],
                                                "modules": ["python311.dll"]})

    def test_no_python_marker_checks_minimal_signed_loader_without_service_retry(self):
        with patch.dict(os.environ, {"MACSW_CI_APP": str(self.app)}):
            gate = ci.RuntimeGate(self.app, self.root / "evidence/signed-fex",
                                  profile="visible-release", architecture="fex")
        def run(args, **opts):
            if args[0] == "/bin/ps":
                return SimpleNamespace(stdout="")
            self.assertEqual(opts["timeout"], 30)
            if args[1].endswith("python.exe"):
                os.write(opts["stderr"].fileno(), b'0024:trace:loaddll:build_module Loaded L"libarm64ecfex.dll"\n')
                raise subprocess.TimeoutExpired(args, 30)
            self.assertEqual(args[1:], [str(self.app / "Contents/Resources/WineFEX/probe-x64.exe")])
            os.write(opts["stdout"].fileno(), b"Reported architecture: 9\r\nMacSW Windows x64 probe passed\r\n")
            return SimpleNamespace(returncode=0)
        with patch.object(ci.subprocess, "run", side_effect=run) as spawn:
            gate.diagnose_fex_prepare()
        self.assertEqual(spawn.call_count, 3)
        info = gate.record["fex_prepare_diagnostics"]
        self.assertEqual(info["x64_loopback"], {"error": "TimeoutExpired", "stages": [],
                                                "modules": ["libarm64ecfex.dll"]})
        self.assertEqual(info["x64_loader"]["stages"], ["Reported architecture: 9", "MacSW Windows x64 probe passed"])
        self.assertEqual(info["x64_loader"]["exit_code"], 0)
        self.assertFalse(gate.record["completed"])

    def test_no_fex_control_on_ordinary_prepare_failure(self):
        gate = self.gate()
        with patch.object(ci, "verify_swcli_deployment", return_value={"verified": True}), \
                patch.object(gate, "command", side_effect=["", RuntimeError("original")]), \
                patch.object(gate, "diagnose_fex_prepare") as probe:
            with self.assertRaisesRegex(RuntimeError, "original"):
                gate.prepare("visible")
            probe.assert_not_called()

    def test_runtime_preparation_precedes_one_daemon_activation(self):
        gate = self.gate()
        host = {"platform": "macos-wine", "owned_by_daemon": True,
                "shared_interactive": False, "visible": True, "process_id": 472}
        with patch.object(gate, "command") as command, patch.object(gate, "host", return_value=host), \
                patch.object(ci, "verify_swcli_deployment", return_value={"verified": True, "files": 3, "sha256": "a" * 64}) as deployment, \
                patch.object(ci.subprocess, "Popen") as spawn:
            spawn.return_value.poll.return_value = None
            self.assertEqual(gate.start("visible"), host)
        self.addCleanup(gate.log.close)
        self.assertEqual([entry.args[0] for entry in command.call_args_list], [
            [gate.runtime_helper, "prepare", "visible"], [gate.helper, "prepare"],
            [gate.runtime_helper, "inspect", "visible"]])
        self.assertEqual(spawn.call_count, 1)
        deployment.assert_called_once_with(gate.app, gate.prefix)
        self.assertEqual(gate.record["swcli_deployments"][0]["mode"], "visible")
        self.assertNotIn("--attach-existing", spawn.call_args.args[0])
        arguments = spawn.call_args.args[0]
        self.assertEqual(arguments[arguments.index("--startup-timeout") + 1], "300")
        self.assertEqual(spawn.call_args.kwargs["env"]["SWCLI_TRACE_NATIVE_CALLS"], "1")
        self.assertIs(spawn.call_args.kwargs["stdout"], gate.log)
        self.assertEqual(spawn.call_args.kwargs["stderr"], ci.subprocess.STDOUT)

    def test_host_helper_reuses_core_and_is_not_a_public_or_cached_payload(self):
        helper = (PROJECT / "macos/Bootstrap/Sources/MacSWCIRuntime/MacSWCIRuntime.swift").read_text()
        package = (PROJECT / "scripts/package_app.sh").read_text()
        workflow = (PROJECT / ".github/workflows/build-app.yml").read_text()
        self.assertIn("SolidWorksResourceMonitorService()", helper)
        self.assertIn("PrerequisiteService.prepareSWCLI(bundleURL: BuildInfo.bundleURL, prefix: paths.bottle)", helper)
        self.assertIn("monitor.setDisabled(true, paths: paths)", helper)
        self.assertIn("wine.windowsPath(for: mono, prefix: paths.bottle)", helper)
        self.assertIn('env["GITHUB_ACTIONS"] == "true"', helper)
        self.assertIn("BuildInfo.bundleURL.resolvingSymlinksInPath()", helper)
        self.assertNotIn("AppPaths.live", helper)
        self.assertNotIn('"Z:"', helper)
        self.assertIn("WineService.vcLibraries", helper)
        self.assertNotIn("MacSWCIRuntime", package)
        installer_hash = next(line for line in workflow.splitlines() if "MACSW_INSTALLER_HASH:" in line)
        self.assertNotIn("Sources/MacSWCIRuntime", installer_hash)
        self.assertIn("--product MacSWCIRuntime", workflow)

    def test_stale_runtime_fails_before_license_preparation_or_host_start(self):
        gate = self.gate()
        with patch.object(gate, "command") as command, \
                patch.object(ci, "verify_swcli_deployment", side_effect=RuntimeError("stale runtime")), \
                patch.object(ci.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(RuntimeError, "stale runtime"):
                gate.start("visible")
        command.assert_called_once_with([gate.runtime_helper, "prepare", "visible"])
        spawn.assert_not_called()
        self.assertEqual(gate.record["swcli_deployments"], [])

    def deploy_public_runtime(self):
        gate = self.gate()
        resources = gate.app / "Contents/Resources/SWCLI"
        source = resources / "runtime/Python311"
        destination = gate.prefix / "drive_c/MacSW/Python311"
        for name in ("python.exe", "pythonw.exe", "Lib/site-packages/swcli/__main__.py"):
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        manifest = runtime_sync.build_manifest(source, "0.1.0a8.dev0", "a" * 40)
        (resources / "runtime-manifest.json").write_text(json.dumps(manifest))
        self.assertTrue(runtime_sync.synchronize(gate.app / "Contents", gate.prefix, in_use=lambda: False))
        return gate, source, destination, manifest

    def test_real_runtime_synchronization_receipt_passes_ci_verification(self):
        gate, source, destination, manifest = self.deploy_public_runtime()
        self.assertEqual(json.loads((destination / runtime_sync.MARKER).read_text()), manifest)
        self.assertTrue(runtime_sync.current(destination, manifest))
        self.assertFalse(runtime_sync.synchronize(gate.app / "Contents", gate.prefix,
                                                 in_use=lambda: self.fail("current deployment must not probe Wine")))
        proof = ci.verify_swcli_deployment(gate.app, gate.prefix)
        self.assertTrue(proof["receipt_verified"])
        self.assertEqual(proof["version"], manifest["version"])
        self.assertEqual(proof["source_commit"], manifest["source_commit"])
        self.assertEqual(ci.runtime_inventory(destination).keys() - ci.runtime_inventory(source).keys(),
                         {runtime_sync.MARKER})

    def test_runtime_inventory_requires_exact_current_app_payload(self):
        gate, source, destination, manifest = self.deploy_public_runtime()
        proof = ci.verify_swcli_deployment(gate.app, gate.prefix)
        self.assertTrue(proof["verified"])
        self.assertEqual(proof["files"], 3)
        self.assertEqual(len(proof["sha256"]), 64)
        installed = destination / "Lib/site-packages/swcli/__main__.py"
        installed.write_bytes(b"older daemon")
        with self.assertRaisesRegex(RuntimeError, "differs"):
            ci.verify_swcli_deployment(gate.app, gate.prefix)
        installed.unlink()
        installed.symlink_to(source / "Lib/site-packages/swcli/__main__.py")
        with self.assertRaisesRegex(RuntimeError, "symlink"):
            ci.verify_swcli_deployment(gate.app, gate.prefix)
        installed.unlink()
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            ci.verify_swcli_deployment(gate.app, gate.prefix)

    def test_runtime_receipt_missing_malformed_or_changed_is_rejected(self):
        gate, source, destination, manifest = self.deploy_public_runtime()
        receipt = destination / runtime_sync.MARKER
        for value in ("{", "[]", json.dumps(dict(manifest, version="another-version")),
                      json.dumps(dict(manifest, format=True)),
                      json.dumps(dict(manifest, format=1.0)),
                      json.dumps(dict(manifest, source_commit="b" * 40)),
                      json.dumps(dict(manifest, files={})),
                      json.dumps(dict(manifest, unknown=True))):
            with self.subTest(value=value):
                receipt.write_text(value)
                with self.assertRaisesRegex(RuntimeError, "receipt"):
                    ci.verify_swcli_deployment(gate.app, gate.prefix)
        receipt.unlink()
        with self.assertRaisesRegex(RuntimeError, "receipt"):
            ci.verify_swcli_deployment(gate.app, gate.prefix)
        receipt.symlink_to(gate.app / "Contents/Resources/SWCLI/runtime-manifest.json")
        with self.assertRaisesRegex(RuntimeError, "symlink"):
            ci.verify_swcli_deployment(gate.app, gate.prefix)

    def test_migration_import_keeps_deployed_runtime_exact(self):
        from scripts.swcli.wine_runtime import windows_python_probe

        gate, _, destination, manifest = self.deploy_public_runtime()
        # Simulate embedded Python ignoring PYTHONDONTWRITEBYTECODE. Import a
        # fixture from the deployed tree, then apply the real second-pass check.
        module = destination / "Lib/site-packages/swcli/__main__.py"
        script = ("import importlib.util as u; "
                  f"s = u.spec_from_file_location('probe', {str(module)!r}); "
                  "s.loader.get_code('probe')")
        for isolated in (False, True):
            with self.subTest(isolated=isolated):
                probe = windows_python_probe(script, isolated=isolated)
                flags = [] if isolated else ["-I"]
                subprocess.run([sys.executable, *flags, *probe[1:]],
                               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, check=True)
                self.assertTrue(runtime_sync.current(destination, manifest))
                self.assertTrue(ci.verify_swcli_deployment(gate.app, gate.prefix)["verified"])

    def test_runtime_receipt_does_not_hide_unknown_files_or_bytecode(self):
        gate, source, destination, manifest = self.deploy_public_runtime()
        for name in ("obsolete.py", ".unexpected-runtime.json",
                     "Lib/site-packages/swcli/__pycache__/__main__.cpython-311.pyc"):
            with self.subTest(name=name):
                path = destination / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"unexpected")
                expected = f"differs.*extra=1, extra_pyc={int(name.endswith('.pyc'))}, missing=0, changed=0"
                with self.assertRaisesRegex(RuntimeError, expected):
                    ci.verify_swcli_deployment(gate.app, gate.prefix)
                path.unlink()

    def test_runtime_app_manifest_binds_payload_before_receipt_check(self):
        gate, source, destination, manifest = self.deploy_public_runtime()
        (source / "python.exe").write_bytes(b"unexpected source")
        (destination / "python.exe").write_bytes(b"unexpected source")
        with self.assertRaisesRegex(RuntimeError, "manifest"):
            ci.verify_swcli_deployment(gate.app, gate.prefix)

    def test_runtime_app_manifest_missing_malformed_or_invalid_contract_is_rejected(self):
        gate, source, destination, manifest = self.deploy_public_runtime()
        record = gate.app / "Contents/Resources/SWCLI/runtime-manifest.json"
        for value in ("{", "[]", json.dumps(dict(manifest, format=True)),
                      json.dumps(dict(manifest, format=1.0)),
                      json.dumps(dict(manifest, version=False)),
                      json.dumps(dict(manifest, source_commit="")),
                      json.dumps(dict(manifest, files=[])),
                      json.dumps(dict(manifest, unknown=True))):
            with self.subTest(value=value):
                record.write_text(value)
                (destination / runtime_sync.MARKER).write_text(value)
                with self.assertRaisesRegex(RuntimeError, "manifest"):
                    ci.verify_swcli_deployment(gate.app, gate.prefix)
        record.unlink()
        with self.assertRaisesRegex(RuntimeError, "manifest"):
            ci.verify_swcli_deployment(gate.app, gate.prefix)

    def test_runtime_receipt_failure_prevents_license_preparation_or_host_start(self):
        gate, source, destination, manifest = self.deploy_public_runtime()
        (destination / runtime_sync.MARKER).unlink()
        with patch.object(gate, "command") as command, patch.object(ci.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(RuntimeError, "receipt"):
                gate.start("visible")
        command.assert_called_once_with([gate.runtime_helper, "prepare", "visible"])
        spawn.assert_not_called()
        self.assertEqual(gate.record["swcli_deployments"], [])

    def test_real_mapping_and_secrets_not_forwarded(self):
        gate = self.gate()
        self.assertNotIn("SW_SERIAL_SOLIDWORKS", gate.env)
        self.assertNotIn("RCLONE_CONFIG_B64", gate.env)
        self.assertEqual((gate.prefix / "dosdevices/m:").resolve(), self.root)
        self.assertTrue(Path(gate.env["TMPDIR"]).is_relative_to(gate.prefix / "drive_c"))
        with patch.object(gate, "command", return_value="Q:\\real\\models\n") as command:
            self.assertEqual(gate.windows_path(self.root / "models"), "Q:\\real\\models")
            command.assert_called_once_with([gate.path_helper, self.root / "models"])

    def install_modeling_samples(self, prefix, year="2027"):
        paths = (prefix / "drive_c/users/Public/Documents/SOLIDWORKS" /
                 ("SOLIDWORKS " + year) / "samples/learn/Paper Airplane.SLDPRT",
                 prefix / "drive_c/Program Files/SOLIDWORKS/sldBenchmarking/Macro/Mold/bezel moldbase.sldasm")
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"installed native sample")
        return paths

    def test_modeling_samples_are_unique_nonempty_installed_files_without_year_pin(self):
        gate = self.gate()
        paths = self.install_modeling_samples(gate.prefix)
        self.assertEqual(ci.modeling_samples(gate.prefix), paths)
        paths[1].write_bytes(b"")
        with self.assertRaisesRegex(RuntimeError, "missing or ambiguous"):
            ci.modeling_samples(gate.prefix)

    def test_modeling_samples_reject_multiple_installed_versions(self):
        gate = self.gate()
        self.install_modeling_samples(gate.prefix)
        self.install_modeling_samples(gate.prefix, "2028")
        with self.assertRaisesRegex(RuntimeError, "missing or ambiguous"):
            ci.modeling_samples(gate.prefix)

    def test_modeling_samples_reject_symlink_outside_bottle(self):
        gate = self.gate()
        paths = self.install_modeling_samples(gate.prefix)
        outside = self.directory / "outside.SLDASM"
        outside.write_bytes(b"outside native sample")
        paths[1].unlink()
        paths[1].symlink_to(outside)
        with self.assertRaisesRegex(RuntimeError, "missing or ambiguous"):
            ci.modeling_samples(gate.prefix)

    def test_missing_modeling_samples_prevent_host_start(self):
        gate = self.gate()
        with patch.object(ci, "shared_gates"), patch.object(gate, "start") as start, \
                patch.object(gate, "verify_bitmap_driver") as bitmap:
            with self.assertRaisesRegex(RuntimeError, "missing or ambiguous"):
                gate.run_continuous()
        start.assert_not_called()
        bitmap.assert_not_called()

    def test_full_modeling_driving_toolbox_uses_two_modes(self):
        self.assert_shared_sequence("full")

    def test_hidden_diagnostics_prepare_once_and_run_full_only_hidden(self):
        self.assert_hidden_plan()

    def test_focused_drawing_diagnostic_has_no_full_acceptance_claim(self):
        self.assert_hidden_plan(diagnostic_set="drawing-save")

    def test_copy_first_probe_is_not_misrepresented_as_default_roundtrip_coverage(self):
        self.assert_hidden_plan(diagnostic_set="drawing-copy-first")

    def test_copy_reopen_probe_is_not_misrepresented_as_save_reopen_coverage(self):
        self.assert_hidden_plan(diagnostic_set="drawing-copy-reopen")

    def test_no_inspect_control_cannot_claim_structure_or_full_acceptance(self):
        self.assert_hidden_plan(diagnostic_set="drawing-reopen-no-inspect")

    def test_direct_native_control_uses_private_prefix_and_shared_script_not_daemon(self):
        self.assert_native_control()

    def test_direct_native_failure_preserves_receipt_and_never_claims_completion(self):
        self.assert_native_control(failed=True)

    def test_direct_native_forged_full_acceptance_receipt_is_rejected(self):
        self.assert_native_control(forged=True)

    def assert_native_control(self, failed=False, forged=False):
        gate = ci.RuntimeGate(self.app, self.root / "evidence", profile="hidden-full",
                              diagnostic_set="drawing-native-reopen")
        gates = self.directory / "Dependencies/SWCLI/scripts/ci"
        gates.mkdir(parents=True)
        script = gates / ci.NATIVE_DRAWING_GATE
        script.write_text("# pinned shared native control\n")
        assembly = gate.prefix / "drive_c/Program Files/SOLIDWORKS/Mold/bezel moldbase.sldasm"
        assembly.parent.mkdir(parents=True)
        drawing = assembly.with_suffix(".slddrw")
        drawing.write_bytes(b"official")
        gate.windows_path = lambda path: "WIN:" + str(path)
        gate.verify_bitmap_driver = Mock()
        gate.prepare = Mock()
        def command(arguments, **kwargs):
            self.assertEqual(kwargs["timeout"], 1800)
            self.assertIn("launch", arguments)
            self.assertIn("--prefix", arguments)
            self.assertEqual(arguments[arguments.index("--prefix") + 1], gate.prefix)
            self.assertEqual(arguments[arguments.index(r"C:\MacSW\Python311\python.exe") + 1], "-B")
            self.assertIn("WIN:" + str(gate.cwd / ci.NATIVE_DRAWING_GATE), arguments)
            self.assertNotIn(gate.cli, arguments)
            self.assertNotIn("daemon", arguments)
            self.assertEqual(arguments[arguments.index("--request-timeout") + 1], "600")
            self.assertIn("--timeout-backtrace", arguments)
            utilities = (PROJECT / "scripts/swcli/swcli-daemon-utils").read_text()
            self.assertIn('WINEDLLOVERRIDES="' + gate.env["WINEDLLOVERRIDES"] + '"', utilities)
            self.assertEqual((gate.cwd / ci.NATIVE_DRAWING_GATE).read_bytes(), script.read_bytes())
            proof = {"completed": True, "success": not failed, "diagnostic_case": "drawing-native-reopen",
                     "coverage_scope": "direct-native-control", "full_acceptance_eligible": forged,
                     "cleanup_errors": []}
            (gate.cwd / "hidden/native-control/native-com.json").write_text(json.dumps(proof))
            if failed:
                raise RuntimeError("first native failure")
        gate.command = Mock(side_effect=command)
        with patch.object(ci, "PROJECT", self.directory), patch.object(ci, "modeling_samples", return_value=(None, assembly)), patch.object(ci, "HostMetrics"), patch.object(gate, "run_sets", side_effect=AssertionError("No daemon coordinator")):
            if failed or forged:
                with self.assertRaisesRegex(RuntimeError, "first native failure" if failed else "receipt did not pass"):
                    gate.run()
                self.assertFalse(gate.record["completed"])
            else:
                gate.run()
                self.assertTrue(gate.record["completed"])
        gate.command.assert_called_once()
        gate.prepare.assert_called_once_with("hidden")
        self.assertEqual(gate.record["coverage"], {"hidden": "direct-native-control"})
        self.assertFalse(gate.record["full_acceptance_eligible"])
        self.assertNotIn("functional_sets", gate.record)
        self.assertTrue((gate.evidence / "hidden/native-control/native-com.json").is_file())

    def test_focused_visible_drawing_comparison_keeps_shared_assertions_and_no_full_claim(self):
        self.assert_hidden_plan(diagnostic_set="drawing-save", diagnostic_visible=True)

    def test_visible_comparison_cannot_change_default_full_plan(self):
        with self.assertRaisesRegex(ValueError, "requires a selected"):
            ci.RuntimeGate(self.app, self.root / "evidence", profile="hidden-full",
                           diagnostic_visible=True)

    def test_full_acceptance_refuses_a_selected_set_receipt(self):
        self.assert_hidden_plan(forged=True)

    def test_visible_profile_cannot_select_a_diagnostic_set(self):
        with self.assertRaisesRegex(ValueError, "requires hidden-full"):
            ci.RuntimeGate(self.app, self.root / "evidence", diagnostic_set="drawing-save")

    def assert_hidden_plan(self, diagnostic_set=None, forged=False, diagnostic_visible=False):
        gate = ci.RuntimeGate(self.app, self.root / "evidence", profile="hidden-full",
                              diagnostic_set=diagnostic_set, diagnostic_visible=diagnostic_visible)
        expected_mode = "visible" if diagnostic_visible else "hidden"
        self.install_modeling_samples(gate.prefix)
        _, assembly = ci.modeling_samples(gate.prefix)
        assembly.with_suffix(".slddrw").write_bytes(b"drawing fixture")
        gate.cli.parent.mkdir(parents=True)
        gate.cli.touch(mode=0o755)
        shared_spec = importlib.util.spec_from_file_location("shared_runtime_sets", ci.shared_sets_gate())
        shared_runner = importlib.util.module_from_spec(shared_spec)
        shared_spec.loader.exec_module(shared_runner)

        def command(args, **kwargs):
            self.assertEqual(Path(args[1]).name, ci.SETS_GATE)
            self.assertIn("--fixture-work-dir", args)
            # Exercise the pinned parser without starting its native host.
            with patch.object(shared_runner, "Runner") as runner:
                shared_runner.main([os.fspath(arg) for arg in args[2:]])
            runner.return_value.run.assert_called_once_with()
            self.assertEqual(args[args.index("--set-timeout") + 1], str(ci.SET_TIMEOUT_SECONDS["full"]))
            self.assertEqual(args[args.index("--request-timeout") + 1], str(ci.REQUEST_TIMEOUT_SECONDS))
            self.assertGreater(kwargs["timeout"], ci.SET_TIMEOUT_SECONDS["full"])
            self.assertLessEqual(kwargs["timeout"], ci.SETS_TIMEOUT_SECONDS["full"])
            self.assertEqual(args[args.index("--drawing-template") + 1], "Q:\\mapped")
            mode = args[args.index("--mode") + 1]
            self.assertEqual(mode, expected_mode)
            output = Path(args[args.index("--output-dir") + 1])
            plan = ci.shared_plan("full", diagnostic_set)
            if diagnostic_set:
                self.assertEqual(args[args.index("--diagnostic-set") + 1], diagnostic_set)
            else:
                self.assertNotIn("--diagnostic-set", args)
            proof = {"completed": True, "success": True, "suite": "full", "mode": mode,
                "diagnostic_set": diagnostic_set or ("drawing-save" if forged else None),
                "coverage_scope": "selected-set" if diagnostic_set or forged else "full-plan",
                "session_policy": "fresh-per-test-set", "expected_sets": [item.name for item in plan],
                "sets": [{"name": item.name, "success": True, "cleanup_errors": [], "server_exit_code": 0,
                          "host": {"process_id": 100 + index},
                          "steps": [{"script": step.script} for step in item.steps]}
                         for index, item in enumerate(plan)]}
            (output / "runtime-sets.json").write_text(json.dumps(proof))
        with patch.object(ci, "installed_drawing_template", return_value=Path("template.drwdot")), \
                patch.object(gate, "verify_bitmap_driver"), patch.object(gate, "prepare") as prepare, \
                patch.object(ci, "HostMetrics"), patch.object(gate, "command", side_effect=command) as calls, \
                patch.object(gate, "windows_path", return_value="Q:\\mapped"), \
                patch.object(gate, "capture_sw_window"), patch.object(gate, "collect_startup_evidence"), \
                patch.object(gate, "collect_evidence") as collect:
            if forged:
                with self.assertRaisesRegex(RuntimeError, "coverage did not pass"):
                    gate.run()
                return
            gate.run()
        prepare.assert_called_once_with(expected_mode)
        self.assertEqual(calls.call_count, 1)
        self.assertEqual([call.args for call in collect.call_args_list], [(expected_mode,)])
        self.assertTrue(gate.record["completed"])
        self.assertEqual(set(gate.record["functional_sets"]), {expected_mode})
        self.assertEqual(gate.record["diagnostic_visible"], diagnostic_visible)
        self.assertEqual(gate.record["profile"], "hidden-full")
        self.assertEqual(gate.record["session_policy"], "fresh-per-test-set")
        self.assertEqual(gate.record["full_acceptance_eligible"], diagnostic_set is None)
        self.assertEqual(gate.record["budgets_seconds"]["test_set"], ci.SET_TIMEOUT_SECONDS["full"])

    def test_signed_toolbox_requires_native_open_and_unchanged_sample(self):
        gate = ci.RuntimeGate(self.app, self.root / "evidence", profile="visible-release")
        gate.record["coverage"] = {"visible": "release"}
        proof = {"completed": True, "outcome": "passed", "native_test": "passed",
                 "cleanup_errors": [], "evidence_errors": [],
                 "sample": {"sha256_before": "a", "sha256_after": "a"}}
        with patch.object(gate, "command") as command, patch.object(gate, "same_host") as same, \
                patch.object(ci, "runtime_record", return_value=proof):
            gate.check_signed_toolbox({"process_id": 1})
            self.assertEqual(same.call_count, 2)
            self.assertIn("--require-toolbox", command.call_args.args[0])
            self.assertNotIn("--inventory-only", command.call_args.args[0])
            for key, value in (("native_test", "not-run"), ("outcome", "skipped"),
                               ("sample", {"sha256_before": "a", "sha256_after": "b"})):
                with patch.dict(proof, {key: value}), self.assertRaises(RuntimeError):
                    gate.check_signed_toolbox({"process_id": 1})

    def test_signed_toolbox_rejects_cold_install_receipt_for_repair(self):
        gate = ci.RuntimeGate(self.app, self.root / "evidence", profile="visible-release")
        gate.record["coverage"] = {"visible": "release"}
        gate.evidence = self.root / "evidence/signed-fex-repair"
        path = gate.evidence.parent / "installation-engine.json"
        output = gate.cwd / "visible/toolbox/toolbox.json"

        def command(*args, **kwargs):
            output.write_text(json.dumps(dict(completed=True, outcome="passed", native_test="passed",
                cleanup_errors=[], evidence_errors=[], sample=dict(sha256_before="a", sha256_after="a"))))

        with patch.object(gate, "command", side_effect=command), patch.object(gate, "same_host"):
            path.write_text(json.dumps(dict(completed=True, engine="fex", operation="install")))
            with self.assertRaisesRegex(RuntimeError, "receipt"):
                gate.check_signed_toolbox({"process_id": 1})
            self.assertNotIn("signed_stage", gate.record)
            receipt = dict(completed=True, engine="fex", operation="repair-fex")
            path.write_text(json.dumps(receipt))
            gate.check_signed_toolbox({"process_id": 1})
            stage = gate.record["signed_stage"]
            self.assertEqual(stage["name"], "fex-repair")
            self.assertEqual(stage["installation"], receipt)
            self.assertEqual(json.loads(output.read_text())["signed_stage"], stage)

    def test_visible_release_models_before_smoke_stops_same_daemon(self):
        gate = ci.RuntimeGate(self.app, self.root / "evidence", profile="visible-release")
        self.install_modeling_samples(gate.prefix)
        host = {"process_id": 123, "platform": "macos-wine", "visible": True,
                "owned_by_daemon": True, "shared_interactive": False}
        scripts = []

        def command(args, **kwargs):
            scripts.append(Path(args[1]).name)
            output = Path(args[args.index("--output-dir") + 1])
            proof = {"host": host, "host_after": host, "state": "completed", "success": True,
                     "request_timeout_seconds": ci.REQUEST_TIMEOUT_SECONDS, "cleanup_errors": []}
            if scripts[-1] == ci.RELEASE_MODEL_GATE:
                (output / "modeling.json").write_text(json.dumps(proof))
            else:
                (output / "visible.json").write_text(json.dumps(dict(proof, profile="visible-open")))

        with patch.object(gate, "verify_bitmap_driver"), patch.object(gate, "start", return_value=host) as start, \
                patch.object(ci, "HostMetrics"), patch.object(gate, "command", side_effect=command), \
                patch.object(gate, "windows_path", return_value="Q:\\part"), patch.object(gate, "host", return_value=host), \
                patch.object(gate, "capture_sw_window"), patch.object(gate, "collect_evidence"), \
                patch.object(gate, "finish_visible_daemon") as finish:
            gate.run()
        start.assert_called_once_with("visible")
        finish.assert_called_once_with()
        self.assertEqual(scripts, [ci.RELEASE_MODEL_GATE, ci.VISIBLE_GATE])
        self.assertEqual(gate.record["session_policy"], "single-visible-release")
        self.assertEqual(gate.record["release_model"]["host"], gate.record["visible_smoke"]["host"])
        self.assertTrue(gate.record["completed"])

    def test_visible_smoke_is_the_default_and_needs_only_a_part(self):
        gate = ci.RuntimeGate(self.app, self.root / "evidence")
        part, assembly = self.install_modeling_samples(gate.prefix)
        assembly.unlink()  # Neither assembly nor drawing is required for smoke.
        host = {"process_id": 123, "platform": "macos-wine", "visible": True,
                "owned_by_daemon": True, "shared_interactive": False}
        def command(args, **kwargs):
            self.assertEqual(Path(args[1]).name, ci.VISIBLE_GATE)
            self.assertEqual(kwargs["timeout"], ci.VISIBLE_TIMEOUT_SECONDS)
            self.assertEqual(args[args.index("--request-timeout") + 1], str(ci.REQUEST_TIMEOUT_SECONDS))
            self.assertEqual(args[args.index("--sample-part") + 1], "Q:\\part")
            self.assertNotIn("--suite", args)
            self.assertNotIn("--sample-assembly", args)
            output = Path(args[args.index("--output-dir") + 1])
            (output / "visible.json").write_text(json.dumps({
                "state": "completed", "success": True, "profile": "visible-open",
                "request_timeout_seconds": ci.REQUEST_TIMEOUT_SECONDS,
                "cleanup_errors": [], "host": host, "host_after": host}))
        with patch.object(gate, "verify_bitmap_driver"), patch.object(gate, "start", return_value=host) as start, \
                patch.object(ci, "HostMetrics"), patch.object(gate, "command", side_effect=command) as calls, \
                patch.object(gate, "windows_path", return_value="Q:\\part") as mapping, \
                patch.object(gate, "capture_sw_window"), patch.object(gate, "collect_evidence") as collect, \
                patch.object(gate, "finish_visible_daemon") as finish:
            gate.run()
        self.assertEqual(gate.modes, ("visible",))
        start.assert_called_once_with("visible")
        mapping.assert_called_once_with(part)
        finish.assert_called_once_with()
        collect.assert_called_once_with("visible")
        self.assertEqual(calls.call_count, 1)
        self.assertTrue(gate.record["completed"])
        self.assertEqual(gate.record["coverage"], {"visible": "read-only-open-inspect-close"})
        self.assertIsNone(gate.record["suite"])
        self.assertEqual(gate.record["budgets_seconds"]["request"], 600)
        self.assertEqual(gate.record["budgets_seconds"]["visible_smoke"], 900)
        self.assertEqual(gate.record["budgets_seconds"]["shared_gates"], {})
        self.assertNotIn("functional_sets", gate.record)

    def test_visible_smoke_rejects_incomplete_or_changed_host_evidence(self):
        host = {"process_id": 123, "platform": "macos-wine", "visible": True,
                "owned_by_daemon": True, "shared_interactive": False}
        good = {"state": "completed", "success": True, "profile": "visible-open",
                "request_timeout_seconds": ci.REQUEST_TIMEOUT_SECONDS,
                "cleanup_errors": [], "host": host, "host_after": host}
        cases = [{"success": False}, {"state": "running"}, {"profile": "other"},
                 {"cleanup_errors": ["failure"]}, {"host": None},
                 {"request_timeout_seconds": None}, {"request_timeout_seconds": 120},
                 *[{"host_after": dict(host, **change)} for change in (
                     {"process_id": 124}, {"visible": False}, {"owned_by_daemon": False},
                     {"shared_interactive": True}, {"platform": "windows"})]]
        for changes in cases:
            with self.subTest(changes=changes):
                gate = self.gate(profile="visible-smoke")
                self.install_modeling_samples(gate.prefix)
                def command(args, **kwargs):
                    output = Path(args[args.index("--output-dir") + 1])
                    (output / "visible.json").write_text(json.dumps(dict(good, **changes)))
                with patch.object(gate, "verify_bitmap_driver"), patch.object(gate, "start", return_value=host), \
                        patch.object(ci, "HostMetrics"), patch.object(gate, "command", side_effect=command), \
                        patch.object(gate, "windows_path", return_value="Q:\\part"), \
                        patch.object(gate, "capture_sw_window") as capture, \
                        patch.object(gate, "collect_evidence") as collect, \
                        patch.object(gate, "finish_visible_daemon") as finish:
                    with self.assertRaisesRegex(RuntimeError, "visible smoke evidence did not pass"):
                        gate.run()
                finish.assert_not_called()
                collect.assert_called_once_with("visible")
                self.assertIn(unittest.mock.call("visible", "failure"), capture.call_args_list)
                self.assertFalse(gate.record["completed"])
                gate.record_path.unlink()
                (gate.prefix / "dosdevices/m:").unlink()

    def test_visible_exit_requires_normal_daemon_and_absent_sw(self):
        gate = self.gate(profile="visible-smoke")
        daemon = unittest.mock.Mock(returncode=0)
        daemon.wait.return_value = 0
        gate.foreground = daemon
        with patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="10 unrelated")):
            gate.finish_visible_daemon()
        daemon.wait.assert_called_once_with(timeout=90)
        self.assertNotIn("daemon_exit_samples", gate.record)
        self.assertEqual(gate.record["server_exit_code"], 0)
        self.assertTrue(gate.record["host_process_exited"])
        self.assertIsNone(gate.foreground)

    def test_exit_sample_collects_only_known_processes_without_changing_deadline(self):
        gate = self.gate(profile="visible-smoke")
        gate.record["phase"] = "visible.visible-smoke"
        gate.foreground = Mock(pid=101)
        timeout = subprocess.TimeoutExpired(["swcli"], 90)
        gate.foreground.wait.side_effect = timeout
        rows = (r"101 1 S /private/launcher" "\n"
                r"102 101 S C:\MacSW\Python311\python.exe" "\n"
                r"103 1 R C:\MacSW\Python311\python.exe" "\n"
                r"104 1 S C:\Program Files\SOLIDWORKS\SLDWORKS.exe" "\n"
                r"105 1 R C:\unrelated\python.exe" "\n"
                r"106 1 S /private/other/python3" "\n")
        def run(command, **kwargs):
            if command[0] == "/bin/ps":
                return SimpleNamespace(stdout=rows)
            if command[1] == "103":
                raise ProcessLookupError("private text")
            Path(command[-1]).write_text("stack")
            return SimpleNamespace(returncode=0)

        def fire(seconds, callback, args):
            self.assertEqual(seconds, 12)
            timer = Mock()
            timer.start.side_effect = lambda: callback(*args)
            return timer

        with patch.object(ci.threading, "Timer", side_effect=fire), patch.object(ci.subprocess, "run", side_effect=run):
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                gate.finish_visible_daemon()
        self.assertIs(caught.exception, timeout)
        gate.foreground.wait.assert_called_once_with(timeout=90)
        report = gate.record["daemon_exit_samples"]["visible"]
        self.assertEqual([p["unix_pid"] for p in report["processes"]], [101, 102, 103, 104])
        self.assertEqual(report["processes"][2]["diagnostic_error"], "ProcessLookupError")
        self.assertEqual(sum(p["evidence_present"] for p in report["processes"]), 3)
        self.assertNotIn("private", json.dumps(report))

    def test_exit_snapshot_failure_does_not_hide_launcher_failure(self):
        gate = self.gate()
        gate.foreground = Mock(pid=123)
        gate.foreground.wait.return_value = 7
        with patch.object(ci.subprocess, "run", side_effect=OSError("private text")):
            gate.sample_daemon_exit(123, "hidden")
            with self.assertRaisesRegex(RuntimeError, "did not exit normally"):
                gate.finish_visible_daemon()
        self.assertEqual(gate.record["daemon_exit_samples"]["hidden"]["diagnostic_error"], "OSError")

    def test_visible_exit_rejects_abnormal_daemon_or_surviving_sw(self):
        gate = self.gate(profile="visible-smoke")
        daemon = unittest.mock.Mock(returncode=1)
        daemon.wait.return_value = 1
        gate.foreground = daemon
        with self.assertRaisesRegex(RuntimeError, "did not exit normally"):
            gate.finish_visible_daemon()
        daemon.wait.return_value = 0
        daemon.returncode = 0
        output = "123 C:\\Program Files\\SOLIDWORKS\\SLDWORKS.exe\n"
        with patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=output)), \
                patch.object(ci.time, "monotonic", side_effect=[0, 31]):
            with self.assertRaisesRegex(RuntimeError, "survived daemon shutdown"):
                gate.finish_visible_daemon()
        self.assertNotIn("host_process_exited", gate.record)

    def test_exit_checks_signed_pid_even_after_rename_and_unsigned_unix_paths(self):
        gate = self.gate(profile="visible-smoke")
        for pid, output in ((123, "123 wine"), (None, "456 /app/Program Files/SLDWORKS.exe")):
            with self.subTest(pid=pid):
                gate.record["runtime_identity"] = {"unix_pid": pid}
                gate.foreground = unittest.mock.Mock(returncode=0)
                gate.foreground.wait.return_value = 0
                with patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=output)), \
                        patch.object(ci.time, "monotonic", side_effect=[0, 31]):
                    with self.assertRaisesRegex(RuntimeError, "survived daemon shutdown"):
                        gate.wait_for_visible_exit()
                self.assertNotIn("host_process_exited", gate.record)

    def test_profile_sensitive_preflight_checks_only_visible_by_default(self):
        with patch.object(sys, "argv", ["verify-runtime.py", "--check-shared-gates"]), \
                patch.object(ci, "shared_visible_gate") as visible, \
                patch.object(ci, "shared_sets_gate") as sets, patch.object(ci, "shared_gates") as cad:
            ci.main()
        visible.assert_called_once_with()
        sets.assert_not_called()
        cad.assert_not_called()

    def test_isolated_sets_reject_truncated_success_and_collect_failure(self):
        gate = self.gate("core")
        self.install_modeling_samples(gate.prefix)
        _, assembly = ci.modeling_samples(gate.prefix)
        assembly.with_suffix(".slddrw").write_bytes(b"drawing fixture")
        def command(args, **kwargs):
            output = Path(args[args.index("--output-dir") + 1])
            (output / "runtime-sets.json").write_text(json.dumps({"completed": True, "success": True,
                "suite": "core", "mode": "visible", "session_policy": "fresh-per-test-set",
                "expected_sets": [], "sets": []}))
        with patch.object(gate, "verify_bitmap_driver"), patch.object(gate, "prepare"), \
                patch.object(ci, "HostMetrics"), patch.object(gate, "command", side_effect=command) as calls, \
                patch.object(gate, "windows_path", return_value="Q:\\mapped"), \
                patch.object(gate, "capture_sw_window") as capture, patch.object(gate, "collect_evidence") as collect:
            with self.assertRaisesRegex(RuntimeError, "coverage did not pass"):
                gate.run()
        collect.assert_called_once_with("visible")
        capture.assert_called_once_with("visible", "failure")
        self.assertEqual(calls.call_count, 1)
        self.assertFalse(gate.record["completed"])

    def test_observer_uses_only_active_set_and_finished_host_only_for_failure(self):
        gate = self.gate("core")
        gate.record["phase"] = "visible.test-sets"
        gate.record["hosts"] = [{"mode": "visible", "host": {"process_id": 999}}]
        path = gate.cwd / "visible/runtime-sets/runtime-sets.json"
        path.parent.mkdir(parents=True)
        proof = {"active_set": "exports", "sets": [{"name": "exports", "host": {"process_id": 42}}]}
        path.write_text(json.dumps(proof))
        self.assertEqual(gate.observed_host("visible")["host"]["process_id"], 42)
        proof["active_set"] = None
        path.write_text(json.dumps(proof))
        self.assertIsNone(gate.observed_host("visible"))
        self.assertEqual(gate.observed_host("visible", allow_finished=True)["test_set"], "exports")

    def test_core_modeling_driving_toolbox_uses_one_mode(self):
        self.assert_shared_sequence("core")

    def test_matrix_full_mode_selection_preserves_coverage_and_budget(self):
        for mode in ("visible", "hidden"):
            with self.subTest(mode=mode):
                gate = ci.RuntimeGate(self.app, self.root / "evidence", suite="full", mode=mode, profile=None)
                self.assertEqual(gate.modes, (mode,))
                self.assertEqual(gate.record["coverage"], {mode: "full"})
                self.assertEqual(gate.timeouts["driving"], 12600)
                gate.record_path.unlink()
                (gate.prefix / "dosdevices/m:").unlink()
        with self.assertRaises(ValueError):
            ci.RuntimeGate(self.app, self.root / "evidence", suite="core", mode="hidden", profile=None)
        with self.assertRaises(ValueError):
            ci.RuntimeGate(self.app, self.root / "evidence", mode="other")

    def test_desktop_capture_is_cad_only_and_survives_host_exit(self):
        gate = self.gate("core")
        gate.record["hosts"] = [{"mode": "visible", "host": {
            "process_id": 42, "owned_by_daemon": True, "shared_interactive": False}}]
        gate.record["phase"] = "visible.prepare"
        with patch.object(ci.subprocess, "run") as run:
            gate.capture_sw_window("visible", "start")
        run.assert_not_called()
        gate.record["phase"] = "visible.driving"
        image = gate.evidence / "screenshots/visible-driving-failure.png"
        receipt = {"success": True, "source": "github-hosted-desktop", "file": image.name, "display_id": 1}
        with patch.object(ci.subprocess, "run", side_effect=[
                SimpleNamespace(returncode=0, stdout=""),
                SimpleNamespace(returncode=0, stdout=json.dumps(receipt))]) as run:
            gate.capture_sw_window("visible", "failure")
        self.assertIn("desktop", run.call_args_list[1].args[0])
        record = gate.record["screenshots"][-1]
        self.assertTrue(record["success"])
        self.assertFalse(record["host_present"])
        self.assertEqual(record["host_windows_pid"], 42)
        self.assertEqual(json.loads(image.with_suffix(".json").read_text()), record)

    def test_screenshot_tool_failure_is_diagnostic_and_count_is_bounded(self):
        gate = self.gate("core")
        gate.record["hosts"] = [{"mode": "visible", "host": {
            "process_id": 42, "owned_by_daemon": True, "shared_interactive": False}}]
        gate.record["phase"] = "visible.modeling"
        with patch.object(ci.subprocess, "run", side_effect=OSError("tool failure")):
            gate.capture_sw_window("visible", "start")
        self.assertFalse(gate.record["screenshots"][-1]["success"])
        self.assertEqual(gate.record["screenshots"][-1]["diagnostic_error"], "OSError")
        gate.record["screenshots"] = [{"mode": "visible"}] * ci.SCREENSHOT_LIMIT_PER_MODE
        with patch.object(ci.subprocess, "run") as run:
            gate.capture_sw_window("visible", "failure")
        run.assert_not_called()
        self.assertEqual(len(gate.record["screenshots"]), ci.SCREENSHOT_LIMIT_PER_MODE)

    def assert_shared_sequence(self, suite):
        gate = self.gate(suite)
        modes = ("visible", "hidden") if suite == "full" else ("visible",)
        self.install_modeling_samples(gate.prefix)
        scripts = [Path(name) for name in ci.SHARED_GATES]
        events = []
        host = {"process_id": 42}
        def command(args, **kwargs):
            events.append(args[1].name)
            self.assertIn("--cli-command", args)
            self.assertIn("--endpoint", args)
            self.assertEqual(args[args.index("--cli-command") + 1], gate.cli)
            self.assertEqual(args[args.index("--endpoint") + 1], gate.env["SWCLI_ENDPOINT"])
            self.assertEqual(args[args.index("--request-timeout") + 1], "600")
            output = args[args.index("--output-dir") + 1]
            self.assertTrue(output.is_relative_to(gate.prefix / "drive_c"))
            if args[1].name == "verify-toolbox.py":
                self.assertEqual(kwargs["timeout"], 600)
                self.assertEqual(args[args.index("--wine-prefix") + 1], gate.prefix)
                self.assertIn("--require-toolbox", args)
                for option in ("--host-output-dir", "--data-dir", "--host-data-dir", "--inventory-only", "--after-modeling"):
                    self.assertNotIn(option, args)
            else:
                self.assertIn("--host-output-dir", args)
                self.assertEqual(args[args.index("--host-output-dir") + 1], "Q:\\models")
                self.assertNotIn("--wine-prefix", args)
                self.assertNotIn("--require-toolbox", args)
                self.assertEqual(args[args.index("--suite") + 1], suite)
            if args[1].name == "verify-driving-dimensions.py":
                self.assertEqual(kwargs["timeout"], gate.timeouts["driving"])
                self.assertIn("--after-modeling", args)
                self.assertEqual(args[args.index("--after-modeling") + 1],
                                 output.parent / "modeling/modeling.json")
            elif args[1].name == "verify-modeling.py":
                self.assertNotIn("--after-modeling", args)
                self.assertEqual(kwargs["timeout"], 5400)
                for option in ("--sample-part", "--sample-assembly"):
                    self.assertEqual(args[args.index(option) + 1], "Q:\\models")
            else:
                self.assertNotIn("--sample-part", args)
                self.assertNotIn("--sample-assembly", args)
        with patch.object(ci, "shared_gates", return_value=scripts), \
                patch.object(gate, "verify_bitmap_driver", side_effect=lambda: events.append("bitmap-driver")), \
                patch.object(ci, "HostMetrics") as metrics, \
                patch.object(gate, "start", side_effect=lambda mode: events.append("start:" + mode) or host), \
                patch.object(gate, "same_host", side_effect=lambda expected: self.assertEqual(expected, host)) as same_host, \
                patch.object(gate, "command", side_effect=command), \
                patch.object(gate, "windows_path", return_value="Q:\\models") as windows_path, \
                patch.object(gate, "collect_evidence") as collect_evidence, \
                patch.object(gate, "stop", side_effect=lambda: events.append("stop")):
            gate.run_continuous()
        self.assertEqual([call.args for call in metrics.call_args_list],
                         [(gate, mode) for mode in modes for _ in range(3)])
        expected_events = ["bitmap-driver"]
        for mode in modes:
            expected_events += ["start:" + mode, *ci.SHARED_GATES, "stop"]
        self.assertEqual(events, expected_events)
        self.assertEqual(same_host.call_count, 6 * len(modes))
        self.assertEqual(windows_path.call_count, 4 * len(modes))
        self.assertEqual([call.args for call in collect_evidence.call_args_list], [(mode,) for mode in modes])
        self.assertTrue(gate.record["completed"])
        self.assertEqual(gate.record["suite"], suite)
        self.assertEqual(gate.record["coverage"], {mode: suite for mode in modes})
        self.assertEqual(gate.record["budgets_seconds"], {
            "request": 600, "startup": 300, "startup_outer": 330,
            "shared_gates": gate.timeouts, "native_sample_tool": 30,
            "native_sample_interval": 60, "native_sample_limit_per_mode": 140,
            "system_metrics_tool": 2, "screenshot_tool": 20,
            "screenshot_interval": 300, "screenshot_limit_per_mode": 64})

    def test_full_hidden_failure_is_required_and_never_retried(self):
        gate = self.gate("full")
        self.install_modeling_samples(gate.prefix)
        failure = RuntimeError("original hidden failure")
        def command(args, **kwargs):
            if gate.record["phase"] == "hidden.modeling":
                raise failure
        with patch.object(ci, "shared_gates", return_value=[Path(name) for name in ci.SHARED_GATES]), \
                patch.object(gate, "verify_bitmap_driver"), patch.object(ci, "HostMetrics"), \
                patch.object(gate, "start", return_value={"process_id": 42}) as start, \
                patch.object(gate, "same_host"), patch.object(gate, "command", side_effect=command) as commands, \
                patch.object(gate, "windows_path", return_value="Q:\\models"), \
                patch.object(gate, "collect_evidence") as collect, patch.object(gate, "stop") as stop:
            with self.assertRaises(RuntimeError) as caught:
                gate.run_continuous()
        self.assertIs(caught.exception, failure)
        self.assertEqual([call.args for call in start.call_args_list], [("visible",), ("hidden",)])
        self.assertEqual([call.args for call in collect.call_args_list], [("visible",), ("hidden",)])
        self.assertEqual(commands.call_count, 4)
        stop.assert_called_once_with()
        self.assertFalse(gate.record["completed"])

    def test_toolbox_failure_keeps_original_error_and_evidence_without_next_mode(self):
        gate = self.gate()
        self.install_modeling_samples(gate.prefix)
        scripts = [Path(name) for name in ci.SHARED_GATES]
        failure = RuntimeError("original Toolbox failure")
        def command(args, **kwargs):
            if args[1].name == "verify-toolbox.py":
                raise failure
        with patch.object(ci, "shared_gates", return_value=scripts), \
                patch.object(gate, "verify_bitmap_driver"), \
                patch.object(ci, "HostMetrics"), \
                patch.object(gate, "start", return_value={"process_id": 42}) as start, \
                patch.object(gate, "same_host"), \
                patch.object(gate, "command", side_effect=command) as call, \
                patch.object(gate, "windows_path", return_value="Q:\\models"), \
                patch.object(gate, "collect_evidence") as collect_evidence, \
                patch.object(gate, "stop") as stop:
            with self.assertRaises(RuntimeError) as caught:
                gate.run_continuous()
        self.assertIs(caught.exception, failure)
        start.assert_called_once_with("visible")
        collect_evidence.assert_called_once_with("visible")
        stop.assert_not_called()
        self.assertEqual([item.args[0][1].name for item in call.call_args_list], list(ci.SHARED_GATES))
        self.assertFalse(gate.record["completed"])
        self.assertEqual(gate.record["phase"], "visible.toolbox")

    def test_shared_evidence_includes_toolbox_json_but_not_cad_files(self):
        gate = self.gate()
        for name, filename in (("modeling", "modeling.json"), ("driving", "driving-dimensions.json"),
                               ("toolbox", "toolbox.json")):
            directory = gate.cwd / "visible" / name
            directory.mkdir(parents=True)
            (directory / filename).write_text('{"success": true}')
            (directory / "model.SLDPRT").write_bytes(b"private CAD")
        gate.collect_evidence("visible")
        actual = {item.relative_to(gate.evidence).as_posix()
                  for item in (gate.evidence / "visible").rglob("*") if item.is_file()}
        self.assertEqual(actual, {"visible/modeling/modeling.json", "visible/driving/driving-dimensions.json",
                                  "visible/toolbox/toolbox.json"})

    def test_native_bitmap_driver_requires_all_eight_actual_pixel_cases(self):
        records = [{"bpp": bpp, "width": width, "top_down": top_down, "success": True,
                    "stage": "complete", "red_pixels": width * 8, "gl_error": 0,
                    "depth": 24, "stencil": 8}
                   for bpp in (24, 32) for width in (7, 8) for top_down in (False, True)]
        gate = self.gate()
        probe = gate.app / "Contents/MacOS/check_bitmap_opengl.exe"
        with self.assertRaisesRegex(RuntimeError, "native bitmap probe is missing"):
            gate.verify_bitmap_driver()
        probe.parent.mkdir(parents=True)
        probe.touch()
        def check(items, success):
            with patch.object(gate, "windows_path", return_value="M:\\MacSW.app\\Contents\\MacOS\\check_bitmap_opengl.exe"), \
                    patch.object(gate, "inspect_cgl_renderers") as inspect, \
                    patch.object(gate, "command", return_value='\n'.join(map(json.dumps, items))) as command:
                if success:
                    gate.verify_bitmap_driver()
                    self.assertEqual(gate.record["bitmap_driver"], records)
                    self.assertEqual(command.call_args.kwargs["timeout"], 60)
                else:
                    with self.assertRaisesRegex(RuntimeError, "verification failed"):
                        gate.verify_bitmap_driver()
                inspect.assert_called_once_with()
        check(records, True)
        check(records[:-1], False)
        check(records + [records[0]], False)
        check(records[:-1] + [records[0]], False)
        for field, value in (("success", False), ("gl_error", 1), ("red_pixels", 0),
                             ("depth", 0), ("stencil", 0), ("stage", "create-context")):
            failed = [dict(row) for row in records]
            failed[0][field] = value
            check(failed, False)

    def test_explicit_software_renderer_requires_real_driver_selection(self):
        gate = ci.RuntimeGate(self.app, self.root / "evidence", renderer="software")
        self.assertEqual(gate.env["MACSW_OPENGL_RENDERER"], "software")
        self.assertEqual(gate.record["renderer_request"], "software")
        probe = gate.app / "Contents/MacOS/check_bitmap_opengl.exe"
        probe.parent.mkdir(parents=True)
        probe.touch()
        records = [{"bpp": bpp, "width": width, "top_down": top_down, "success": True,
                    "stage": "complete", "red_pixels": width * 8, "gl_error": 0,
                    "depth": 24, "stencil": 8, "renderer": "Apple Software Renderer"}
                   for bpp in (24, 32) for width in (7, 8) for top_down in (False, True)]
        with patch.object(gate, "windows_path", return_value="M:\\probe.exe"), \
                patch.object(gate, "inspect_cgl_renderers"), \
                patch.object(gate, "command", return_value='\n'.join(map(json.dumps, records))):
            gate.verify_bitmap_driver()
        records[0]["renderer"] = "Apple M2 Max"
        with patch.object(gate, "windows_path", return_value="M:\\probe.exe"), \
                patch.object(gate, "inspect_cgl_renderers"), \
                patch.object(gate, "command", return_value='\n'.join(map(json.dumps, records))):
            with self.assertRaisesRegex(RuntimeError, "did not produce Apple Software Renderer"):
                gate.verify_bitmap_driver()

    def test_cgl_observations_preserve_unavailable_modes_and_both_architectures(self):
        gate = self.gate()
        records = [{"kind": "context", "stage": "choose-pixel-format", "cgl_error": 10002}]
        for architecture in ("arm64", "x86_64"):
            probe = gate.app / "Contents/MacOS" / ("check_cgl_" + architecture)
            probe.parent.mkdir(parents=True, exist_ok=True)
            probe.touch()
        with patch.object(gate, "command", return_value=json.dumps(records[0])) as command:
            gate.inspect_cgl_renderers()
        self.assertEqual(gate.record["cgl_renderers"], {arch: records for arch in ("arm64", "x86_64")})
        self.assertEqual(command.call_count, 2)
        self.assertEqual(command.call_args.kwargs["timeout"], 30)
        self.assertNotIn("bitmap_driver", gate.record)
        self.assertFalse(gate.record["completed"])

    def test_host_change_aborts_before_next_gate(self):
        gate = self.gate()
        with patch.object(gate, "host", return_value={"process_id": 43}):
            with self.assertRaisesRegex(RuntimeError, "changed between shared gates"):
                gate.same_host({"process_id": 42})

    def test_missing_shared_gate_is_not_silently_skipped(self):
        with patch.object(ci, "PROJECT", self.directory):
            with self.assertRaisesRegex(RuntimeError, "verify-modeling.py"):
                ci.shared_gates()

    def test_missing_toolbox_gate_is_not_silently_skipped(self):
        directory = self.directory / "Dependencies/SWCLI/scripts/ci"
        directory.mkdir(parents=True)
        for name in ("verify-modeling.py", "verify-driving-dimensions.py"):
            (directory / name).touch()
        with patch.object(ci, "PROJECT", self.directory):
            with self.assertRaisesRegex(RuntimeError, "verify-toolbox.py"):
                ci.shared_gates()
        (directory / "verify-toolbox.py").touch()
        with patch.object(ci, "PROJECT", self.directory):
            self.assertEqual(ci.shared_gates(), [directory / name for name in ci.SHARED_GATES])

    def test_remote_mount_is_limited_to_iso_parent(self):
        self.assertEqual(media.media_location("Share/Software/SW/media.iso"),
                         ("gdrive:Share/Software/SW", "media.iso"))
        for invalid in ("/media.iso", "../media.iso", "gdrive:media.iso", "media.exe"):
            with self.assertRaisesRegex(RuntimeError, "relative ISO"):
                media.media_location(invalid)

    def test_read_only_nfs_mount_provides_local_hdiutil_locks(self):
        command = media.mount_command("private.conf", "gdrive:media", "mount", "files.txt", "cache")
        self.assertIn("nfsmount", command)
        self.assertIn("--read-only", command)
        self.assertEqual(command[command.index("--option") + 1], "ro,locallocks,intr")
        self.assertEqual(command[command.index("--files-from-raw") + 1], "files.txt")

    def test_prerequisite_evidence_contains_codes_not_private_log_text(self):
        logs = self.root / "app-support/logs"
        logs.mkdir()
        (logs / "vcredist-x64.log").write_bytes(
            "Error 0x80070656: private serial and credentials\nApply complete, result: 0x80070656".encode("utf-16"))
        (logs / "vcredist-private.log").symlink_to(logs / "vcredist-x64.log")
        (self.root / "evidence").mkdir(exist_ok=True)
        media.prerequisite_diagnostics(self.root, self.root / "evidence")
        output = (self.root / "evidence/prerequisite-diagnostics.json").read_text()
        record = json.loads(output)
        self.assertTrue(record["vc_log_created"])
        self.assertEqual(len(record["logs"]), 1)
        self.assertEqual(record["logs"]["0"]["codes"], ["0x80070656"])
        self.assertNotIn("private", output)
        self.assertNotIn("serial", output)
        self.assertNotIn("credentials", output)

    def test_installation_log_collection_is_whitelisted_and_decodes_utf16(self):
        logs = self.root / "app-support/logs"
        logs.mkdir()
        (logs / "install_msi.log").write_text("MSI failure: fake serial")
        mapping = {"exit_code": 0, "stdout": "/tmp/SWData\n", "stderr": "Wine diagnostic\n"}
        (logs / "toolbox-path.log").write_text(json.dumps(mapping))
        (logs / "toolbox-install.log").write_text("Official Toolbox updater output")
        (logs / "vcredist-x64_000_vcRuntimeMinimum_x64.log").write_bytes("Error 0x80070656".encode("utf-16"))
        (logs / "rclone.log").write_text("credential")
        (logs / "license.dat").write_text("private license")
        (logs / "language-wine.log").symlink_to(logs / "rclone.log")
        media.collect_installation_logs(self.root, self.root / "evidence")
        evidence = self.root / "evidence/installer-logs"
        self.assertEqual({path.name for path in evidence.iterdir()},
                         {"install_msi.log", "vc-installer-0.log", "toolbox-path.log", "toolbox-install.log"})
        self.assertEqual(json.loads((evidence / "toolbox-path.log").read_text()), mapping)
        self.assertEqual((evidence / "toolbox-install.log").read_text(), "Official Toolbox updater output")
        self.assertEqual((evidence / "vc-installer-0.log").read_text(), "Error 0x80070656")
        self.assertEqual(privacy.redact((evidence / "install_msi.log").read_text(),
                                       privacy.sensitive_values({"SW_SERIAL_SOLIDWORKS": "fake serial"})),
                         "MSI failure: [REDACTED]")

    def test_installation_evidence_is_separate_and_cleanup_ignores_completed_phase(self):
        logs = self.root / "app-support/logs"
        logs.mkdir()
        (self.root / "private").mkdir(exist_ok=True)
        for engine, operation, phase in (("rosetta", "install", "rosetta-install"),
                                         ("fex", "install", "fex-install"),
                                         ("fex", "repair-fex", "fex-repair")):
            evidence = media.begin_install_evidence(self.root, engine, operation)
            self.assertEqual(evidence, self.root / "evidence/installs" / phase)
            self.assertFalse((logs / "install_msi.log").exists())
            self.assertFalse((self.root / "evidence/installation.json").exists())
            if operation == "install":
                (logs / "install_msi.log").write_text(engine)
                (self.root / "evidence/installation.json").write_text(engine)
            media.collect_pending_installation(self.root)
        (logs / "install_msi.log").write_text("unrelated")
        media.collect_pending_installation(self.root)
        self.assertFalse((evidence / "installer-logs/install_msi.log").exists())
        for engine in ("rosetta", "fex"):
            folder = self.root / "evidence/installs" / (engine + "-install")
            self.assertEqual((folder / "installer-logs/install_msi.log").read_text(), engine)
            self.assertEqual((folder / "installation.json").read_text(), engine)

    def test_media_cleanup_detaches_only_this_ci_image(self):
        mountpoint = self.root / "media-mount"
        mountpoint.mkdir()
        images = {"images": [
            {"image-path": str(mountpoint / "media.iso"),
             "system-entities": [{"dev-entry": "/dev/disk7"}, {"dev-entry": "/dev/disk7s1"}]},
            {"image-path": "/Volumes/unrelated/media.iso", "system-entities": [{"dev-entry": "/dev/disk8"}]}]}
        with patch.object(media, "mounted", return_value=False), \
                patch.object(media.subprocess, "run", return_value=SimpleNamespace(stdout=plistlib.dumps(images))) as run:
            media.stop_mount(self.root)
            calls = [call.args[0] for call in run.call_args_list]
        self.assertIn(["/usr/bin/hdiutil", "detach", "/dev/disk7", "-force"], calls)
        self.assertNotIn(["/usr/bin/hdiutil", "detach", "/dev/disk8", "-force"], calls)
        self.assertFalse(mountpoint.exists())

    def test_media_cleanup_never_recursively_deletes_live_mount(self):
        mountpoint = self.root / "media-mount"
        mountpoint.mkdir()
        sentinel = mountpoint / "remote-sentinel"
        sentinel.write_text("must survive")
        with patch.object(media, "mounted", return_value=True), \
                patch.object(media.subprocess, "run", return_value=SimpleNamespace(stdout=plistlib.dumps({}))), \
                patch.object(media.os, "kill"):
            # A still-mounted/nonempty directory must never be recursively erased.
            media.stop_mount(self.root)
        self.assertTrue(sentinel.exists())

    def test_cleanup_removes_only_private_products(self):
        for name in ("private", "app-support", "evidence"):
            (self.root / name).mkdir(exist_ok=True)
            (self.root / name / "sentinel").write_text("fixture")
        unrelated = self.directory / "unrelated"
        unrelated.mkdir()
        with self.assertRaisesRegex(RuntimeError, "outside"):
            ci.remove_private_inputs(unrelated)
        ci.remove_private_inputs(self.root)
        self.assertTrue((self.root / "evidence/sentinel").exists())
        self.assertTrue(unrelated.exists())
        for name in ("private", "app-support", "MacSW.app"):
            self.assertFalse((self.root / name).exists())

    def test_timeout_output_can_be_bytes_or_text(self):
        self.assertEqual(ci.text_output(b"partial"), "partial")
        self.assertEqual(ci.text_output("partial"), "partial")
        self.assertEqual(ci.text_output(None), "")

    def test_failed_process_cleanup_still_erases_private_inputs(self):
        helper = self.app / "Contents/MacOS/MacSWCI"
        helper.parent.mkdir(parents=True)
        helper.write_text("fixture")
        with patch.object(ci.subprocess, "run", return_value=SimpleNamespace(returncode=1)):
            with self.assertRaisesRegex(RuntimeError, "cleanup exited"):
                ci.cleanup_runtime(self.root)
        self.assertFalse(self.app.exists())
        self.assertFalse((self.root / "app-support").exists())

    def test_publication_redacts_test_serial_and_drive_tokens(self):
        serial = "ABCD-EFGH-IJKL-MNOP-QRST-UVWX"
        configuration = '[gdrive]\ntype = drive\ntoken = {"access_token":"private-access-token","refresh_token":"private-refresh-token"}\n'
        values = privacy.sensitive_values({"SW_SERIAL_SOLIDWORKS": serial,
                                          "RCLONE_CONFIG_B64": base64.b64encode(configuration.encode()).decode()})
        for value in ("private-access-token", "private-refresh-token"):
            self.assertEqual(privacy.redact(value, values), "[REDACTED]")
        for value in (serial, serial.replace("-", ""), serial.replace("-", " ")):
            self.assertEqual(privacy.redact(value, values), "[REDACTED]")
            self.assertEqual(privacy.redact("SOLIDWORKSSERIALNUMBER=" + value, values),
                             "SOLIDWORKSSERIALNUMBER=[REDACTED]")
        self.assertEqual(privacy.redact("SIMULATIONSERIALNUMBER=unexpected", values),
                         "SIMULATIONSERIALNUMBER=[REDACTED]")

    def official_base(self):
        serial = "ABCD-EFGH-IJKL-MNOP-QRST-UVWX"
        os.environ["SW_SERIAL_SOLIDWORKS"] = serial
        evidence = self.root / "evidence"
        evidence.mkdir()
        (evidence / "setup.json").write_text(json.dumps({"completed": True, "fixture_ready": False}))
        bottle = self.root / "app-support/bottle"
        program = bottle / "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe"
        program.parent.mkdir(parents=True)
        program.write_bytes(b"official test binary")
        (bottle / "dosdevices/c:").symlink_to("../drive_c")
        (bottle / "dosdevices/z:").symlink_to("/")
        (bottle / "system.reg").write_text('"Serial Number"="' + serial.replace("-", "") + '"\n')
        (bottle / "install.log").write_text(serial)
        temporary = bottle / "drive_c/windows/temp"
        temporary.mkdir(parents=True)
        (temporary / "private-msi.tmp").write_text(serial)
        return bottle, serial

    def test_complete_base_cache_retains_fake_serial_but_removes_logs_and_per_run_mappings(self):
        bottle, serial = self.official_base()
        base_cache.export_snapshot("context")
        snapshot = self.root / "base-cache/bottle"
        self.assertEqual((snapshot / "system.reg").read_bytes(), (bottle / "system.reg").read_bytes())
        self.assertIn(serial.replace("-", ""), (bottle / "system.reg").read_text())
        self.assertFalse((snapshot / "install.log").exists())
        self.assertFalse((snapshot / "drive_c/windows/temp").exists())
        self.assertTrue((snapshot / "dosdevices/c:").is_symlink())
        self.assertFalse((snapshot / "dosdevices/z:").is_symlink())
        shutil.rmtree(bottle)
        base_cache.restore_snapshot("context")
        self.assertTrue((bottle / "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe").is_file())
        self.assertIn(serial.replace("-", ""), (bottle / "system.reg").read_text())
        self.assertEqual(json.loads((self.root / "evidence/cache.json").read_text())["source"],
                         "installed-base-cache")

    def test_private_fixtures_and_license_files_block_cache_publication(self):
        bottle, serial = self.official_base()
        (self.root / "evidence/setup.json").write_text(json.dumps({"completed": True, "fixture_ready": True}))
        with self.assertRaisesRegex(RuntimeError, "before fixture injection"):
            base_cache.export_snapshot("context")
        (self.root / "evidence/setup.json").write_text(json.dumps({"completed": True, "fixture_ready": False}))
        (bottle / "license.dat").write_bytes(b"private license")
        with self.assertRaisesRegex(RuntimeError, "License/configuration"):
            base_cache.export_snapshot("context")
        self.assertFalse((self.root / "base-cache").exists())

    def test_base_cache_excludes_independently_deployed_swcli_without_changing_live_bottle(self):
        bottle, _ = self.official_base()
        runtime = bottle / "drive_c/MacSW/Python311"
        runtime.mkdir(parents=True)
        (runtime / "python.exe").write_bytes(b"old deployment")
        base_cache.export_snapshot("context")
        snapshot = self.root / "base-cache/bottle"
        self.assertFalse((snapshot / "drive_c/MacSW/Python311").exists())
        self.assertEqual((runtime / "python.exe").read_bytes(), b"old deployment")
        manifest = json.loads((self.root / "base-cache/manifest.json").read_text())
        self.assertEqual(manifest["format"], 3)
        self.assertFalse(any("macsw/python311" in name.lower() for name in manifest["files"]))
        # A cache cannot reintroduce a stale deployment, even if its manifest
        # claims those bytes are intact. Both directories and symlinks fail.
        injected = snapshot / "drive_c/MacSW/Python311"
        injected.mkdir()
        with self.assertRaisesRegex(RuntimeError, "SWCLI deployment"):
            base_cache.inventory(snapshot)
        injected.rmdir()
        injected.symlink_to(runtime, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, "SWCLI deployment"):
            base_cache.inventory(snapshot)

    def test_base_cache_integrity_and_context_are_checked_before_restore(self):
        bottle, serial = self.official_base()
        base_cache.export_snapshot("context")
        shutil.rmtree(bottle)
        with self.assertRaisesRegex(RuntimeError, "context mismatch"):
            base_cache.restore_snapshot("different-context")
        snapshot = self.root / "base-cache/bottle/system.reg"
        snapshot.write_text("tampered")
        with self.assertRaisesRegex(RuntimeError, "integrity"):
            base_cache.restore_snapshot("context")
        self.assertFalse(bottle.exists())

    def test_restore_diagnostic_preserves_fail_closed_validation_and_hides_paths(self):
        bottle, _ = self.official_base()
        base_cache.export_snapshot("context")
        shutil.rmtree(bottle)
        (self.root / "base-cache/bottle/system.reg").write_text("tampered private contents")
        with self.assertRaisesRegex(RuntimeError, "integrity"):
            restore_cache.restore("context")
        evidence = (self.root / "evidence/cache-restore-failure.json").read_text()
        result = json.loads(evidence)
        self.assertEqual(result["error_category"], "inventory-mismatch")
        self.assertEqual(result["inventory_difference"]["changed_fields"], {"sha256": 1})
        self.assertNotIn("system.reg", evidence)
        self.assertNotIn("tampered", evidence)
        self.assertNotIn(str(self.root), evidence)
        self.assertFalse(bottle.exists())

    def test_cache_extraction_preserves_modes_without_relaxing_integrity(self):
        workflow = (PROJECT / ".github/workflows/build-app.yml").read_text()
        restore_step = workflow.split("- name: Restore official installed bottle cache", 1)[1].split("- name:", 1)[0]
        self.assertIn("TAR_OPTIONS: --same-permissions", restore_step)
        tar = shutil.which("gtar")
        if tar is None:
            self.skipTest("GNU tar required for Actions cache extraction regression")
        bottle, _ = self.official_base()
        (bottle / "system.reg").chmod(0o666)
        base_cache.export_snapshot("context")
        shutil.rmtree(bottle)
        snapshot = self.root / "base-cache"
        archive = self.directory / "official-base.tar"
        subprocess.run([tar, "-cf", str(archive), "-C", str(self.root), "base-cache"], check=True)
        extract = ["bash", "-c", 'umask 022; exec "$@"', "cache-extract", tar,
                   "-xf", str(archive), "-C", str(self.root)]
        environment = dict(os.environ)
        environment.pop("TAR_OPTIONS", None)
        shutil.rmtree(snapshot)
        subprocess.run(extract, env=environment, check=True)
        self.assertEqual((snapshot / "bottle/system.reg").stat().st_mode & 0o777, 0o644)
        with self.assertRaisesRegex(RuntimeError, "integrity"):
            restore_cache.restore("context")
        self.assertFalse(bottle.exists())
        shutil.rmtree(snapshot)
        environment["TAR_OPTIONS"] = "--same-permissions"
        subprocess.run(extract, env=environment, check=True)
        restore_cache.restore("context")
        self.assertEqual((bottle / "system.reg").stat().st_mode & 0o777, 0o666)

    def test_restore_diagnostic_reports_copy_errno_without_error_text(self):
        bottle, _ = self.official_base()
        base_cache.export_snapshot("context")
        shutil.rmtree(bottle)
        error = shutil.Error([("private/source", "private/destination", "[Errno 28] private error text")])
        with patch.object(restore_cache.cache.shutil, "copytree", side_effect=error):
            with self.assertRaises(shutil.Error):
                restore_cache.restore("context")
        evidence = (self.root / "evidence/cache-restore-failure.json").read_text()
        result = json.loads(evidence)
        self.assertEqual(result["error_category"], "copy-error")
        self.assertEqual(result["copy_errnos"], {"28": 1})
        self.assertEqual(result["inventory_difference"]["changed_files"], 0)
        self.assertNotIn("private", evidence)

    def test_restore_diagnostic_does_not_turn_failure_into_success(self):
        bottle, _ = self.official_base()
        base_cache.export_snapshot("context")
        shutil.rmtree(bottle)
        restore_cache.restore("context")
        self.assertTrue(bottle.exists())
        self.assertFalse((self.root / "evidence/cache-restore-failure.json").exists())

    def test_authorized_fake_serial_does_not_rewrite_hex_hives_or_binary_data(self):
        bottle, serial = self.official_base()
        text = "prefix\0" + serial.replace("-", "").lower() + "\0suffix\0\0"
        payload = ",".join(format(byte, "02x") for byte in text.encode("utf-16le"))
        hive = bottle / "user.reg"
        # Include a continuation exactly as Wine/.reg multi-string text may use.
        payload = payload[:90] + "\\\n  " + payload[90:]
        hive.write_text('"Serials"=hex(7):' + payload + "\n")
        binary = bottle / "installer-state.bin"
        binary.write_bytes(text.encode("utf-16le"))
        base_cache.export_snapshot("context")
        self.assertEqual((self.root / "base-cache/bottle/user.reg").read_bytes(), hive.read_bytes())
        self.assertEqual((self.root / "base-cache/bottle/installer-state.bin").read_bytes(), binary.read_bytes())


class ReleaseRendererTests(unittest.TestCase):
    def test_only_matching_owned_process_counts(self):
        software = "2.300:0284:0288:trace:wgl:init_gl_info GL renderer  : Apple Software Renderer"
        hardware = "2.301:0284:0288:trace:wgl:init_gl_info GL renderer  : Apple M2"
        self.assertEqual(ci.software_renderer_for_host([software], 0x284),
                         {"process_id": 0x284, "name": "Apple Software Renderer"})
        for lines, pid in (([software], 0x288), ([hardware], 0x284),
                           ([software, hardware], 0x284), ([], 0x284)):
            with self.subTest(lines=lines, pid=pid), self.assertRaises(RuntimeError):
                ci.software_renderer_for_host(lines, pid)


if __name__ == "__main__":
    unittest.main()
