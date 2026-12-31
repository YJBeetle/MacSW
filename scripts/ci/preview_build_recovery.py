"""Replace an unallocated standalone preview build. Never rerun a build in place."""
import argparse
import re
import subprocess
from pathlib import Path

import preview_recovery as recovery

REPO, ROOT = recovery.REPO, recovery.ROOT
require = recovery.require
TITLE = "MacSW standalone preview build v1"
WORKFLOW = ".github/workflows/build-app.yml"
CHECK = "Lightweight checks"
SKIPPED = {"Validate version tag before private runtime", "Build & package",
           "Build Rosetta Wine modules with SDK 26",
           "SOLIDWORKS installation & runtime (${{ matrix.profile }})"}


def validate(record, jobs):
    require(record["repository"]["full_name"] == record["head_repository"]["full_name"] == REPO
            and record["path"] == WORKFLOW and record["head_branch"] == "master"
            and record["event"] == "workflow_dispatch" and record["run_attempt"] == 1
            and record["status"] == "completed" and record["conclusion"] == "failure"
            and re.fullmatch("[0-9a-f]{40}", record["head_sha"]), "Not a failed first master dispatch")
    require(len(jobs) == len(SKIPPED) + 1 and {j["name"] for j in jobs} == SKIPPED | {CHECK},
            "Unexpected build jobs")
    for j in jobs:
        require(j["run_id"] == record["id"] and j["head_sha"] == record["head_sha"]
                and j["run_attempt"] == 1 and j["status"] == "completed"
                and j["steps"] == [] and not j["runner_id"] and not j["runner_name"],
                "Job executed or history is incomplete")
        if j["name"] == CHECK:
            require(recovery.unallocated(j), "No explicit hosted runner capacity failure")
        else:
            require(j["conclusion"] == "skipped", "Downstream job was not skipped")


def current(record):
    sha = record["head_sha"]
    for workflow in ("build-app.yml", "sign-app.yml"):
        response = recovery.api(f"{ROOT}/actions/workflows/{workflow}/runs?"
                                f"branch=master&event=workflow_dispatch&head_sha={sha}&per_page=100")
        runs = response["workflow_runs"]
        require(len(runs) == response["total_count"], "Incomplete workflow history")
        if workflow == "sign-app.yml":
            require(not runs, "Signing already requested")
        else:
            require(any(r["id"] == record["id"] and r["run_attempt"] == 1
                        and r["conclusion"] == "failure" for r in runs), "Build changed")
            require(all(r["run_number"] <= record["run_number"] and r["status"] == "completed"
                        and r["conclusion"] != "success" for r in runs), "Other build available or pending")
    require(recovery.api(f"{ROOT}/commits/master")["sha"] == sha, "Master moved")


def recover(run_id, apply=False):
    path = f"{ROOT}/actions/runs/{run_id}"
    record = recovery.api(path)
    require(record["id"] == run_id, "Run ID mismatch")
    response = recovery.api(path + "/jobs?filter=all&per_page=100")
    require(len(response["jobs"]) == response["total_count"], "Incomplete job history")
    validate(record, response["jobs"])
    print("Hosted runner not allocated before the first step:", run_id)
    if record["display_title"] != TITLE:
        require(not apply, "Cannot infer original build inputs")
        print("Diagnostic only: unmarked build, no automatic replacement")
        return
    current(record)
    print("Plan: fresh standalone preview build for", record["head_sha"])
    if not apply:
        return
    # Serialize local workers. Keep the claim even if gh times out after POST.
    git_dir = Path(subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True).strip())
    claim = git_dir / f"macsw-preview-replacement-{run_id}"
    with claim.open("x") as output:
        output.write(record["head_sha"] + "\n")
    subprocess.run(["gh", "workflow", "run", "build-app.yml", "-R", REPO, "--ref", "master",
                    "-f", "include_wine_fex=true", "-f", "signed_preview_build=true",
                    "-f", "verify_solidworks=false", "-f", "force_fresh_install=false",
                    "-f", "runtime_stage=full", "-f", "runtime_profile=visible-smoke"],
                   check=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", type=int)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    recover(args.run_id, args.apply)
