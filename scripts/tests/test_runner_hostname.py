"""Offline coverage for temporary CI hostname selection and restoration."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
runner = runpy.run_path(str(ROOT / "scripts/ci/runner_hostname.py"))
alias = runner["local_alias"]
scope = runner["local_runner_name"]


class RunnerNameTests(unittest.TestCase):
    def test_short_name_must_be_a_complete_existing_alias(self):
        self.assertEqual(alias("Ci-01.local", "127.0.0.1 localhost CI-01 # test"), "Ci-01")
        for name in ("-x.local", "a.b.local", "a.test", "a", "a.local.", "a\n.local", "a"*64+".local"):
            self.assertIsNone(alias(name, "127.0.0.1 " + name.split(".")[0]))
        for hosts in ("127.0.0.1 ci.local", "127.0.0.1 ci2 # ci", "# ci", "ci", "invalid ci", "0.0.0.0 ci"):
            self.assertIsNone(alias("ci.local", hosts))

    def test_only_wraps_signed_fex_verification(self):
        workflow = (ROOT / ".github/workflows/sign-app.yml").read_text()
        helper = "scripts/ci/runner_hostname.py"
        self.assertEqual(workflow.count(helper), 3)
        step = workflow.split("Switch to FEX and verify signed CAD runtime", 1)[1].split("      - name:", 1)[0]
        wrapped = step.split(helper, 1)[1]
        self.assertIn("runtime-timeline.py", wrapped)
        self.assertIn("--profile visible-release --architecture fex", wrapped)
        cold = workflow.split("Verify signed CAD runtime after FEX first installation", 1)[1].split("      - name:", 1)[0]
        cold_wrapped = cold.split(helper, 1)[1]
        self.assertIn('MacSWCI" fixtures', cold_wrapped)
        self.assertIn("--profile visible-release --architecture fex", cold_wrapped)
        self.assertIn("signed-fex-fresh-install", cold_wrapped)
        repair = workflow.split("Verify signed FEX CAD after preserving reinstall", 1)[1].split("      - name:", 1)[0]
        self.assertIn("if: inputs.standalone_preview", repair)
        repair_wrapped = repair.split(helper, 1)[1]
        self.assertIn("--profile visible-release --architecture fex", repair_wrapped)
        self.assertIn("signed-fex-repair", repair_wrapped)


    def test_non_hosted_machines_are_untouched(self):
        for osname, env in (("darwin", {}), ("darwin", {"GITHUB_ACTIONS":"true", "RUNNER_ENVIRONMENT":"self-hosted"}),
                            ("linux", {"GITHUB_ACTIONS":"true", "RUNNER_ENVIRONMENT":"github-hosted"})):
            with patch("sys.platform", osname), patch.dict("os.environ", env, clear=True), patch("subprocess.run") as run:
                with scope():
                    pass
                run.assert_not_called()

    def test_restores_after_success_or_failure(self):
        for fail in (True, False):
            names = ["ci.local"]
            def change(argv, **kwargs):
                self.assertEqual(argv[:-1], ["sudo", "-n", "/bin/hostname"])
                names.append(argv[-1])
            with patch("sys.platform", "darwin"), patch.dict("os.environ", GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted"), \
                    patch("socket.gethostname", side_effect=lambda: names[-1]), \
                    patch.object(Path, "read_text", return_value="127.0.0.1 ci"), patch("subprocess.run", side_effect=change):
                try:
                    with scope():
                        self.assertEqual(names[-1], "ci")
                        if fail:
                            raise ValueError("test failure")
                except ValueError:
                    self.assertTrue(fail)
                else:
                    self.assertFalse(fail)
                self.assertEqual(names, ["ci.local","ci","ci.local"])


if __name__ == "__main__":
    unittest.main()
