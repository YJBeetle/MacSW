"""Capacity recovery must never convert a failed test into reusable evidence."""
import base64
import copy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('publisher', ROOT / 'scripts/ci/publish-release.py')
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)
r = publisher.preview_recovery
SHA = "b" * 40
CAPACITY = [{"annotation_level": "failure",
             "message": "The job was not acquired by Runner of type hosted even after multiple attempts"}]


def successful(name):
    return dict(name=name, conclusion="success")


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.run = dict(id=10, run_attempt=1, head_sha=SHA, head_branch="master",
                        path=".github/workflows/sign-app.yml", event="workflow_dispatch",
                        display_title=publisher.PREVIEW_TITLE, status="completed", conclusion="failure",
                        repository=dict(full_name=r.REPO), head_repository=dict(full_name=r.REPO))
        self.jobs = [dict(id=i, run_id=10, run_attempt=1, name=name, head_sha=SHA, status="completed",
                          conclusion="success", started_at="2026-12-21T09:00:00Z",
                          completed_at="2026-12-21T09:20:00Z", runner_id=123, steps=[])
                     for i, name in enumerate((r.SOURCE, r.SIGN, r.CAD, r.BOOT, r.ACCEPT), 1)]
        self.jobs[0]["steps"] = [successful("Require a full non-publishing standalone preview")]
        self.jobs[1]["steps"] = [successful("Preserve notarized FEX-only preview")]
        self.jobs[3].update(conclusion="cancelled", runner_id=0)
        self.jobs[4].update(conclusion="skipped")
        self.artifacts = [dict(name=name, workflow_run=dict(id=10, head_sha=SHA), expired=False,
                               digest="sha256:" + "a" * 64, created_at="2026-12-21T09:19:00Z")
                          for name in (*r.PAIR, "MacSW-signed-dual-runtime-evidence")]
        api = patch.object(r, "api", return_value=CAPACITY)
        self.api = api.start()
        self.addCleanup(api.stop)

    def validate(self, **kwargs):
        return r.validate_history(self.run, self.jobs, self.artifacts, **kwargs)

    def recover(self):
        self.run["run_attempt"] += 1
        # GitHub assigns new job IDs to the copies of successful jobs.
        self.jobs.extend(dict(j, run_attempt=self.run["run_attempt"], id=j["id"] + 5)
                         for j in copy.deepcopy(self.jobs[-5:]))
        self.jobs[-2].update(conclusion="success", runner_id=567, steps=[successful(r.GUARD)])

    def test_only_bootstrap_missing_then_passed(self):
        self.assertEqual([j["name"] for j in self.validate()], [r.BOOT])
        self.recover()
        self.validate(starting=r.BOOT)
        with self.assertRaises(RuntimeError):
            self.validate(starting=r.CAD)
        self.assertEqual(self.validate(), [])

    def test_cad_and_both_missing(self):
        self.jobs[2].update(conclusion="cancelled", runner_id=0)
        self.assertEqual(len(self.validate()), 2)
        self.jobs[3].update(conclusion="success", runner_id=22)
        self.assertEqual(self.validate(), [self.jobs[2]])

    def test_repeat_capacity_is_allowed_but_never_a_failed_test(self):
        self.recover()
        self.jobs[-2].update(conclusion="cancelled", runner_id=0, steps=[])
        self.recover()
        self.assertEqual(self.validate(), [])
        self.jobs[8]["conclusion"] = "failure"
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_no_manual_cancel_or_started_job(self):
        for change in (dict(runner_id=1), dict(steps=[successful("Set up job")]),
                       dict(conclusion="failure"), dict(runner_name="hosted")):
            with patch.dict(self.jobs[3], change), self.assertRaises(RuntimeError):
                self.validate()
        self.api.return_value = [{"annotation_level": "notice", "message": "capacity constraints"}]
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_no_resigning_or_second_successful_execution(self):
        self.recover()
        for job in self.jobs[5:8]:
            with patch.dict(job, runner_id=999), self.assertRaises(RuntimeError):
                self.validate()
        self.jobs[-2]["steps"] = []
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_no_wrong_artifacts_or_history(self):
        for change in (dict(expired=True), dict(workflow_run=dict(id=11, head_sha=SHA)),
                       dict(created_at="2026-12-22T00:00:00Z"), dict(digest="")):
            with patch.dict(self.artifacts[0], change), self.assertRaises(RuntimeError):
                self.validate()
        with patch.dict(self.jobs[0], head_sha="a"*40), self.assertRaises(RuntimeError):
            self.validate()
        self.artifacts.append(self.artifacts[0])
        with self.assertRaises(RuntimeError):
            self.validate()
        self.artifacts.pop()
        self.jobs.pop()
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_missing_cad_evidence_blocks_bootstrap_only_recovery(self):
        self.artifacts.pop()
        with self.assertRaisesRegex(RuntimeError, "dual-runtime-evidence"):
            self.validate()

    def test_recovery_runs_before_payload_and_private_fixtures(self):
        workflow = (ROOT / ".github/workflows/sign-app.yml").read_text()
        for name in r.CHECKS:
            section = workflow.split("  " + name + ":\n", 1)[1]
            self.assertLess(section.index(r.GUARD), section.index("actions/download-artifact"))
            self.assertIn('preview_recovery.py "$GITHUB_RUN_ID" --starting "$GITHUB_JOB"', section)
        self.assertEqual(workflow.count("name: " + r.GUARD), 2)

    def test_promotion_still_requires_first_build_and_split_only(self):
        self.recover()
        build = dict(run_attempt=1, event="workflow_dispatch")
        with patch.object(r, "verify", return_value=[]) as verify:
            publisher.check_preview_attempt(build, self.run, True)
            verify.assert_called_once_with(self.run)
            with self.assertRaises(RuntimeError):
                publisher.check_preview_attempt(build, self.run, False)
            with self.assertRaises(RuntimeError):
                publisher.check_preview_attempt(dict(build, run_attempt=2), self.run, True)
            verify.return_value = [self.jobs[3]]
            with self.assertRaises(RuntimeError):
                publisher.check_preview_attempt(build, self.run, True)

    def test_default_no_post_and_apply_targets_only_missing_job(self):
        workflow = (ROOT / ".github/workflows/sign-app.yml").read_bytes()
        def request(path):
            if "/contents/" in path:
                return dict(content=base64.b64encode(workflow))
            if "/jobs?" in path:
                return dict(jobs=self.jobs, total_count=len(self.jobs))
            if "/artifacts?" in path:
                return dict(artifacts=self.artifacts, total_count=len(self.artifacts))
            if "/check-runs/" in path:
                return CAPACITY
            if path.endswith("/master"):
                return dict(sha=SHA)
            return self.run
        self.api.side_effect = request
        with patch.object(r.subprocess, "run") as post, patch("sys.argv", ["recover", "10"]) as args:
            r.main()
            post.assert_not_called()
            args.append("--apply")
            r.main()
            post.assert_called_once()
            self.assertEqual(post.call_args.args[0][-1], r.ROOT + "/actions/jobs/4/rerun")
