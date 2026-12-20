"""Secret-free version tag trust policy shared by build, signing and publisher."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

PROJECT = Path(__file__).resolve().parents[2]
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+\Z")


def git(*args):
    return subprocess.check_output(["git", "-C", str(PROJECT), *args], text=True).strip()


def source_versions(sha):
    data = git("show", sha + ":config/versions.env")
    return dict(re.findall(r'^([A-Z0-9_]+)="([^"\n]+)"$', data, re.M))


def release_wine_fex(values):
    value = values.get("MACSW_RELEASE_WINE_FEX", "false")
    if value not in ("true", "false"):
        raise RuntimeError("Unexpected immutable Wine FEX release configuration")
    return value == "true"


def validate_tag(tag, sha):
    if not TAG.fullmatch(tag) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RuntimeError("Expected a version tag and exact commit SHA")
    target = git("rev-parse", "--verify", "refs/tags/" + tag + "^{commit}")
    if target != sha:
        raise RuntimeError("Version tag moved from the verified source")
    subprocess.run(["git", "-C", str(PROJECT), "merge-base", "--is-ancestor", sha,
                    "refs/remotes/origin/master"], check=True, capture_output=True)
    if "v" + source_versions(sha).get("APP_VERSION", "") != tag:
        raise RuntimeError("Version tag differs from APP_VERSION")
    return {"source_sha": sha, "release_tag": tag}


def needs_hidden(paths, previous, current):
    keys = set(previous) | set(current)
    if any(previous.get(key) != current.get(key) for key in keys
           if key.startswith(("WINE_", "SWCLI_", "MONO_", "STDOLE_"))):
        return True
    return any(path.startswith(("Dependencies/SWCLI", "patches/", "native/", "scripts/swcli/",
                                "scripts/build_wine", "scripts/wine_patches.py", "scripts/wine_fex.py",
                                "scripts/experiments/wine-arm64/build-runtime.sh", "scripts/package_", "scripts/ci/verify-runtime.py",
                                "scripts/ci/verify-release-model.py", "macos/Bootstrap/Sources/MacSWCore/",
                                "macos/Bootstrap/Sources/MacSWCIRuntime/"))
               or re.search(r"renderer|opengl|swclidaemon", path, re.I) for path in paths)


def release_profiles(values, sha):
    policy = values.get("MACSW_TAG_RUNTIME_PROFILE", "hidden-full")
    if policy in ("hidden-full", "hidden-release"):
        return ("visible-smoke", policy)
    if policy != "desktop-auto":
        raise RuntimeError("Unexpected immutable tag runtime profile")
    both = ("visible-release", "hidden-release")
    if values.get("MACSW_RELEASE_LAYOUT") == "split":
        return both
    # Ignore the current tag. Without a trustworthy previous version, test both.
    try:
        tag = git("describe", "--tags", "--first-parent", "--abbrev=0",
                  "--match", "v[0-9]*", sha + "^")
        if not TAG.fullmatch(tag):
            return both
        base = git("rev-parse", "--verify", "refs/tags/" + tag + "^{commit}")
        previous = source_versions(base)
        if tag != "v" + previous.get("APP_VERSION", ""):
            return both
        paths = git("diff", "--no-renames", "--name-only", "-z", base, sha, "--").split("\0")
    except (subprocess.CalledProcessError, UnicodeDecodeError):
        return both
    return both if needs_hidden(paths, previous, values) else ("visible-release",)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    if (os.environ.get("GITHUB_REPOSITORY") != "YJBeetle/MacSW"
            or os.environ.get("GITHUB_EVENT_NAME") != "push"
            or not os.environ.get("GITHUB_REF", "").startswith("refs/tags/")):
        raise RuntimeError("Tag policy is restricted to upstream version-tag pushes")
    sha = os.environ["GITHUB_SHA"]
    print(json.dumps(validate_tag(os.environ["GITHUB_REF"][10:], sha)))
    if source_versions(sha).get("MACSW_RELEASE_LAYOUT") == "split":
        raise RuntimeError("Use manual standalone preview promotion for split releases")
    profiles = release_profiles(source_versions(sha), sha)
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print("profiles=" + json.dumps(profiles), file=output)
        print("wine_fex=" + str(release_wine_fex(source_versions(sha))).lower(), file=output)


if __name__ == "__main__":
    main()
