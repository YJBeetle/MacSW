"""An unstarted candidate can be replaced, never promoted or rerun."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/ci"))
import preview_build_recovery as build


class BuildRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run = dict(repository=dict(full_name=build.REPO), head_repository=dict(full_name=build.REPO),
                        path=build.WORKFLOW, head_branch="master", event="workflow_dispatch", run_attempt=1,
                        status="completed", conclusion="failure", head_sha="a" * 40, id=20,
                        display_title=build.TITLE, run_number=4)
        self.jobs = [dict(id=i, run_id=20, head_sha="a" * 40, run_attempt=1, name=name,
                          status="completed", runner_id=0, runner_name="", steps=[],
                          conclusion="skipped" if i else "cancelled")
                     for i, name in enumerate([build.CHECK, *sorted(build.SKIPPED)])]
        self.runs = [self.run]
        self.sign = []
        self.head = "a" * 40
        self.annotations = [dict(annotation_level="failure",
                                 message="The job was not acquired by Runner of type hosted even after multiple attempts")]
        self.enterContext(patch.object(build.recovery, "api", side_effect=self.api))
        self.enterContext(patch.object(subprocess, "check_output", return_value=self.tmp.name))
        self.post = self.enterContext(patch.object(subprocess, "run"))

    def api(self, path):
        if path.endswith("/runs/20"):
            return self.run
        if "/jobs?" in path:
            return dict(jobs=self.jobs, total_count=5)
        if path.endswith("/annotations"):
            return self.annotations
        if path.endswith("/commits/master"):
            return dict(sha=self.head)
        self.assertIn("head_sha=" + "a" * 40, path)
        rows = self.sign if "sign-app.yml" in path else self.runs
        return dict(workflow_runs=rows, total_count=len(rows))

    def blocked(self):
        with self.assertRaises(RuntimeError):
            build.recover(20, True)
        self.post.assert_not_called()

    def test_workflow_marks_deferred_defaults(self):
        workflow = yaml.safe_load((ROOT / build.WORKFLOW).read_text())
        title = workflow["run-name"]
        self.assertIn(build.TITLE, title)
        inputs = workflow.get("on", workflow.get(True))["workflow_dispatch"]["inputs"]
        for name, spec in inputs.items():
            expected = spec["default"]
            if name in ("include_wine_fex", "signed_preview_build"):
                self.assertIn(" inputs." + name, title)
            elif isinstance(expected, bool):
                self.assertFalse(expected)
                self.assertIn("!inputs." + name, title)
            else:
                self.assertIn(f"inputs.{name} == '{expected}'", title)

    def test_dry_run_and_one_fresh_dispatch(self):
        build.recover(20)
        self.post.assert_not_called()
        build.recover(20, True)
        args = self.post.call_args.args[0]
        self.assertEqual(args[:4], ["gh", "workflow", "run", "build-app.yml"])
        self.assertIn("signed_preview_build=true", args)
        self.assertIn("include_wine_fex=true", args)
        self.assertIn("verify_solidworks=false", args)
        self.post.assert_called_once()

    def test_timeout_does_not_dispatch_twice(self):
        self.post.side_effect = subprocess.TimeoutExpired("gh", 60)
        with self.assertRaises(subprocess.TimeoutExpired):
            build.recover(20, True)
        with self.assertRaises(FileExistsError):
            build.recover(20, True)
        self.post.assert_called_once()

    def test_old_workflow_diagnostic_only(self):
        self.run["display_title"] = "Build & Package MacSW.app"
        build.recover(20)
        self.blocked()

    def test_started_job_or_incomplete_history(self):
        for change in (dict(steps=[{}]), dict(runner_id=7), dict(runner_name="host"),
                       dict(conclusion="failure"), dict(run_attempt=2), dict(run_id=21)):
            with self.subTest(change=change), patch.dict(self.jobs[0], change):
                self.blocked()
        with patch.dict(self.jobs[1], conclusion="success"):
            self.blocked()
        self.jobs.pop()
        self.blocked()

    def test_manual_cancel_or_notice_only(self):
        self.annotations[0]["annotation_level"] = "notice"
        self.blocked()
        self.annotations.clear()
        self.blocked()

    def test_untrusted_or_rerun(self):
        for change in (dict(event="push"), dict(head_branch="other"), dict(run_attempt=2),
                       dict(head_repository=dict(full_name="fork/MacSW")), dict(conclusion="cancelled")):
            with self.subTest(change=change), patch.dict(self.run, change):
                self.blocked()

    def test_changed_master_existing_build_or_signing(self):
        for change in (dict(run_number=5), dict(run_number=3, conclusion="success"),
                       dict(run_number=3, status="queued")):
            self.runs = [self.run, dict(self.run, id=19, **change)]
            self.blocked()
        self.runs = [self.run]
        self.sign = [self.run]
        self.blocked()
        self.sign.clear()
        self.head = "b" * 40
        self.blocked()
