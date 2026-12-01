"""Prepare and sign a MacSW compatibility catalog for an existing SWCLI release."""
import argparse
import base64
from email import policy
from email.parser import BytesParser
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name, parse_wheel_filename

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/swcli"))
import swcli_update as update

REPOSITORY = "YJBeetle/SWCLI"


def github(path):
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{REPOSITORY}/{path}"]))


def configuration():
    names = ("APP_BUILD", "SWCLI_VERSION", "SWCLI_PYTHON_VERSION", "SWCLI_NATIVE_PYTHON_VERSION",
             "SWCLI_PYWIN32_VERSION", "SWCLI_PYWIN32_WHEEL_SHA256")
    lines = (ROOT / "config/versions.env").read_text().splitlines()
    result = dict(line.split("=", 1) for line in lines if line.split("=", 1)[0] in names)
    return {name: result[name].strip('"') for name in names}


def verify_dependencies(wheel, version, config, lock):
    """Check wheel metadata against the exact sealed dependencies on both hosts."""
    with ZipFile(io.BytesIO(wheel)) as archive:
        prefix = f"swcli-{version}.dist-info/"
        headers = BytesParser(policy=policy.default).parsebytes(archive.read(prefix + "METADATA"))
        wheel_info = BytesParser(policy=policy.default).parsebytes(archive.read(prefix + "WHEEL"))
    if (headers["Name"] != "swcli" or headers["Version"] != version
            or wheel_info["Root-Is-Purelib"] != "true" or wheel_info.get_all("Tag") != ["py3-none-any"]):
        raise ValueError("Unexpected SWCLI wheel metadata")

    pins = {"windows": {"pywin32": config["SWCLI_PYWIN32_VERSION"]}, "native": {}}
    for line in lock.decode().splitlines():
        if not line or line.startswith("#"):
            continue
        platform, filename, *_ = line.split()
        name, pin, _, _ = parse_wheel_filename(filename)
        for target in pins if platform == "common" else (platform,):
            pins[target][name] = str(pin)
    for target, installed in pins.items():
        is_windows = target == "windows"
        python = config["SWCLI_PYTHON_VERSION" if is_windows else "SWCLI_NATIVE_PYTHON_VERSION"]
        environment = dict(default_environment(), python_version=".".join(python.split(".")[:2]),
                           python_full_version=python, implementation_version=python,
                           sys_platform="win32" if is_windows else "darwin",
                           os_name="nt" if is_windows else "posix",
                           platform_system="Windows" if is_windows else "Darwin",
                           platform_machine="AMD64" if is_windows else "arm64")
        if python not in SpecifierSet(headers.get("Requires-Python", "")):
            raise ValueError(f"{target} requires a newer bundled Python")
        extras = ("",) if is_windows else ("", "mcp")
        for entry in headers.get_all("Requires-Dist", []):
            request = Requirement(entry)
            if request.marker and not any(request.marker.evaluate(dict(environment, extra=extra)) for extra in extras):
                continue
            pin = installed.get(canonicalize_name(request.name))
            if request.url or request.extras or not pin or pin not in request.specifier:
                raise ValueError(f"{target} bundled dependencies do not satisfy {request}")


def prepare(version):
    selected = update.stable_version(version)
    config = configuration()
    bundled = update.stable_version(config["SWCLI_VERSION"])
    if selected <= bundled or selected[:2] != bundled[:2]:
        raise ValueError("Independent updates must target a newer version in the bundled SWCLI series")
    tag = "v" + version
    release = github(f"releases/tags/{tag}")
    if release["tag_name"] != tag or release["draft"] or release["prerelease"]:
        raise ValueError("Expected a public stable SWCLI release")
    assets = {asset["name"]: asset for asset in release["assets"]}
    wheel_name = f"swcli-{version}-py3-none-any.whl"
    wheel = update.download(update.WHEEL_URL.format(version=version), update.MAX_WHEEL)
    digest = hashlib.sha256(wheel).hexdigest()
    provenance = json.loads(update.download(
        f"https://github.com/{REPOSITORY}/releases/download/{tag}/provenance.json", update.MAX_CATALOG))
    commit = github(f"commits/{tag}")["sha"]
    if (provenance["repository"] != REPOSITORY or provenance["tag"] != tag
            or provenance["version"] != version or provenance["commit"] != commit
            or provenance["native_verified"] is not True or provenance["prerelease"]
            or provenance["packages"][wheel_name] != digest or assets[wheel_name]["digest"] != f"sha256:{digest}"):
        raise ValueError("SWCLI release provenance, tag, native receipt or wheel digest mismatch")
    lock = (ROOT / "config/swcli-wheels.tsv").read_bytes()
    verify_dependencies(wheel, version, config, lock)
    return {
        "format": 1, "version": version, "commit": commit, "min_build": int(config["APP_BUILD"]),
        "dependency_sha256": hashlib.sha256(lock).hexdigest(),
        "pywin32_sha256": config["SWCLI_PYWIN32_WHEEL_SHA256"], "wheel_sha256": digest,
        "files": update.file_hashes(update.unpack_wheel(wheel)),
    }


def sign(payload, output, previous=None):
    public_text = (ROOT / "config/sparkle-public-key.txt").read_text().strip()
    public = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_text, validate=True))
    if previous:
        outer = json.loads(previous.read_bytes())
        old = base64.b64decode(outer["payload"], validate=True)
        public.verify(base64.b64decode(outer["signature"], validate=True), old)
        if update.stable_version(json.loads(old)["version"]) >= update.stable_version(json.loads(payload.read_bytes())["version"]):
            if old == payload.read_bytes():
                output.write_bytes(previous.read_bytes())
                return
            raise ValueError("Refusing to publish an older or different catalog for the same release")
    spec = importlib.util.spec_from_file_location("update_feed", ROOT / "scripts/ci/update-feed.py")
    spark = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(spark)
    signature = spark.sign_update(payload, public_text, os.environ["SPARKLE_PRIVATE_KEY"].strip())
    data = payload.read_bytes()
    public.verify(base64.b64decode(signature, validate=True), data)
    output.write_text(json.dumps({"payload": base64.b64encode(data).decode(), "signature": signature}) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    tasks = parser.add_subparsers(dest="action", required=True)
    prepare_parser = tasks.add_parser("prepare")
    prepare_parser.add_argument("version")
    prepare_parser.add_argument("payload", type=Path)
    sign_parser = tasks.add_parser("sign")
    sign_parser.add_argument("payload", type=Path)
    sign_parser.add_argument("output", type=Path)
    sign_parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        args.payload.write_text(json.dumps(prepare(args.version), sort_keys=True, separators=(",", ":")) + "\n")
    else:
        sign(args.payload, args.output, args.previous)
