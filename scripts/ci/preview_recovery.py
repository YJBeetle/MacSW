"""Recover unallocated checks of a single signed standalone preview."""
import argparse
import base64
import json
import os
import re
import subprocess

REPO = "YJBeetle/MacSW"
ROOT = "repos/" + REPO
SOURCE = "verify-source"
SIGN = "sign-and-notarize"
BOOT = "verify-signed-bootstrap"
CAD = "verify-signed-dual-runtime"
ACCEPT = "accept-candidate"
CHECKS = {BOOT, CAD}
PAIR = ("MacSW-Developer-ID-candidate-preview", "MacSW-standalone-fex-preview")
GUARD = "Verify standalone recovery history"


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", path], timeout=60))


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def completed_step(job, name):
    return [s["conclusion"] for s in job.get("steps", []) if s["name"] == name] == ["success"]


def unallocated(job):
    if (job["conclusion"] != "cancelled" or job.get("runner_id") not in (None, 0)
            or job.get("steps") or job.get("runner_name")):
        return False
    annotations = api(f"{ROOT}/check-runs/{job['id']}/annotations")
    return any(a["annotation_level"] == "failure" and
               "not acquired by Runner of type hosted" in a["message"] for a in annotations)


def validate_history(record, history, artifacts, *, starting=None):
    """Check every completed attempt, including GitHub's copies of prior successes."""
    sha, run_id, attempt = record["head_sha"], record["id"], record["run_attempt"]
    require(record["repository"]["full_name"] == record["head_repository"]["full_name"] == REPO
            and record["head_branch"] == "master" and record["event"] == "workflow_dispatch"
            and record["path"] == ".github/workflows/sign-app.yml"
            and record["display_title"] == "MacSW distribution verification preview"
            and re.fullmatch("[0-9a-f]{40}", sha), "Untrusted signing preview")
    last = attempt - int(starting is not None)
    require(last >= 1, "No prior signing attempt")
    groups = {i: {} for i in range(1, last + 1)}
    for job in history:
        number, name = job["run_attempt"], job["name"]
        if starting and number == attempt:
            continue
        require(number in groups and name not in groups[number] and job["run_id"] == run_id
                and job["head_sha"] == sha and job["status"] == "completed",
                "Invalid or duplicate job history")
        groups[number][name] = job

    successes = {}
    for number, jobs in groups.items():
        require(set(jobs) == CHECKS | {SOURCE, SIGN, ACCEPT}
                and jobs[ACCEPT]["conclusion"] == "skipped", "Incomplete standalone preview")
        missing = []
        for name in (SOURCE, SIGN, BOOT, CAD):
            job = jobs[name]
            if name in successes:
                # Carried-forward jobs have fresh IDs but original execution metadata.
                require(all(job[k] == successes[name][k] for k in
                            ("started_at", "completed_at", "runner_id", "steps", "conclusion")),
                        "Successful job executed again: " + name)
            elif job["conclusion"] == "success":
                if number > 1:
                    require(completed_step(job, GUARD), "Missing recovery check")
                successes[name] = job
            elif name in CHECKS and unallocated(job):
                missing.append(job)
            else:
                raise RuntimeError("Cannot reuse failed or interrupted job: " + name)
        require(missing or number == last, "Attempt after a complete preview")
    require(completed_step(successes[SOURCE], "Require a full non-publishing standalone preview")
            and completed_step(successes[SIGN], "Preserve notarized FEX-only preview"),
            "Missing first-attempt standalone signing")
    required = {name: SIGN for name in PAIR}
    if CAD in successes:
        required["MacSW-signed-dual-runtime-evidence"] = CAD
    for name, producer in required.items():
        matches = [a for a in artifacts if a["name"] == name]
        require(len(matches) == 1, "Missing or duplicate signed artifact: " + name)
        item = matches[0]
        require(item["expired"] is False and item["workflow_run"]["id"] == run_id
                and item["workflow_run"]["head_sha"] == sha
                and re.fullmatch("sha256:[0-9a-f]{64}", item["digest"])
                and successes[producer]["started_at"] <= item["created_at"] <= successes[producer]["completed_at"],
                "Artifact does not match the original successful job: " + name)
    if starting:
        require(starting in {j["name"] for j in missing}, "Job was not missing")
    return missing


def verify(record, *, starting=None):
    root = f"{ROOT}/actions/runs/{record['id']}"
    jobs = api(root + "/jobs?filter=all&per_page=100")
    artifacts = api(root + "/artifacts?per_page=100")
    require(len(jobs["jobs"]) == jobs["total_count"]
            and len(artifacts["artifacts"]) == artifacts["total_count"], "Incomplete GitHub history")
    return validate_history(record, jobs["jobs"], artifacts["artifacts"], starting=starting)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", type=int)
    parser.add_argument("--apply", action="store_true", help="request the recovery once")
    parser.add_argument("--starting", choices=sorted(CHECKS), help=argparse.SUPPRESS)
    args = parser.parse_args()
    path = f"{ROOT}/actions/runs/{args.run_id}"
    record = api(path)
    require(record["id"] == args.run_id, "Run ID mismatch")
    if args.starting:
        require(not args.apply and record["run_attempt"] == int(os.environ["GITHUB_RUN_ATTEMPT"])
                and record["head_sha"] == os.environ["GITHUB_SHA"], "Wrong recovery attempt")
        verify(record, starting=args.starting)
        return
    require(record["status"] == "completed" and record["conclusion"] in ("failure", "cancelled"),
            "Expected a failed preview")
    missing = verify(record)
    require(missing, "No capacity failure to recover")
    print("Unallocated:", ", ".join(j["name"] for j in missing))
    route = (f"{ROOT}/actions/jobs/{missing[0]['id']}/rerun" if len(missing) == 1
             else path + "/rerun-failed-jobs")
    print("Recovery plan:", route)
    if args.apply:
        workflow = api(f"{ROOT}/contents/.github/workflows/sign-app.yml?ref={record['head_sha']}")
        require(base64.b64decode(workflow["content"]).decode().count("name: " + GUARD) == 2,
                "Original workflow does not support recovery")
        require(api(f"{ROOT}/commits/master")["sha"] == record["head_sha"],
                "Master changed; do not recover an old preview")
        current = api(path)
        require(current["run_attempt"] == record["run_attempt"] and current["status"] == "completed",
                "Attempt changed")
        subprocess.run(["gh", "api", "--method", "POST", route], check=True, timeout=60)


if __name__ == "__main__":
    main()
