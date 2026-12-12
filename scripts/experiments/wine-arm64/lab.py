#!/usr/bin/env python3
"""Prepare the isolated Wine 11.23/FEX launch and its restricted loader."""
import argparse
import datetime
import hashlib
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

APP_NAME = "MacSW ARM64 Wine Lab.app"
LOADER_ID = "com.yjbeetle.macsw.winearm64lab.loader"
CAPABILITY = "com.apple.developer.cross-architecture-support"
SOURCE = Path(__file__).resolve().parent
ARM64_UNIX = Path("lib/wine/aarch64-unix")
MONO_ARCHIVE = "wine-mono-11.3.0-arm64.tar.xz"
MONO_MSI = "wine-mono-11.3.0-arm64.msi"
MONO_MSI_SHA = "b0c47d374efaf22cbff76cb10488ac2d1627b067e085aef7acec573884120e0f"
MONO_SHA = "227cbeef943c71d9bbcbd9d00ea026decbc4ecfb758346f13d2a34a7fd8ecfcf"
ARCHIVE_SHA = "cac7059ff703add54ebef6ad6718575c75a9e27847b8b280f6a7af0317543073"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def contents_for(root):
    return root / APP_NAME / "Contents"


def clone_bottle(root, source):
    data = root / "data"
    bottle = data / "bottle"
    data.mkdir(exist_ok=True)
    if bottle.exists() or bottle.is_symlink():
        raise ValueError("The lab bottle already exists.")
    hives = ("system.reg", "user.reg", "userdef.reg")
    before = {name: hashlib.sha256((source / name).read_bytes()).digest() for name in hives}
    run("/bin/cp", "-cRP", source, bottle)
    for name in hives:
        original = source / name
        copied = bottle / name
        if (original.samefile(copied)
                or hashlib.sha256(original.read_bytes()).digest() != before[name]
                or hashlib.sha256(copied.read_bytes()).digest() != before[name]):
            raise ValueError("The cloned registry changed during copying. Use a fresh lab directory and retry.")

    shares = data / "shares"
    shares.mkdir()
    (data / "home").mkdir()
    for directory, dirs, files in os.walk(bottle, followlinks=False):
        for name in dirs + files:
            link = Path(directory, name)
            if not link.is_symlink() or link.resolve().is_relative_to(bottle):
                continue
            link.unlink()
            if link.parent != bottle / "dosdevices":
                isolated = shares / link.relative_to(bottle)
                isolated.mkdir(parents=True)
                link.symlink_to(os.path.relpath(isolated, link.parent))
    z_drive = bottle / "dosdevices" / "z:"
    z_drive.unlink(missing_ok=True)
    z_drive.symlink_to(os.path.relpath(shares, z_drive.parent))
    print(bottle)


def verify_archive(archive, expected):
    digest = run("/usr/bin/shasum", "-a", "256", archive, capture_output=True, text=True).stdout.split()[0]
    if digest != expected:
        raise ValueError(f"The archive has an unexpected SHA-256: {archive.name}")


def stage(root):
    archive = root / "downloads/wine-11.23.zip"
    mono_archive = root / "downloads" / MONO_ARCHIVE
    mono_msi = root / "downloads" / MONO_MSI
    contents = contents_for(root)
    if contents.parent.exists() or contents.parent.is_symlink():
        raise ValueError("The lab app already exists. Use a fresh lab directory.")
    verify_archive(archive, ARCHIVE_SHA)
    verify_archive(mono_archive, MONO_SHA)
    verify_archive(mono_msi, MONO_MSI_SHA)
    evidence = root / "evidence"
    evidence.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=root) as work:
        staged_contents = contents_for(Path(work))
        assemble_app(staged_contents, archive, mono_archive, mono_msi, evidence)
        shares = root / "data/shares"
        shares.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE / "check-application.py", shares)
        (evidence / "x64-probe.passed").unlink(missing_ok=True)
        (root / "data/.macsw-arm64-lab").touch()
        staged_contents.parent.rename(contents.parent)
    print(contents.parent)


def assemble_app(contents, archive, mono_archive, mono_msi, evidence):
    macos = contents / "MacOS"
    resources = contents / "Resources"
    resources.mkdir(parents=True, exist_ok=False)
    macos.mkdir()
    work = contents.parent.parent
    run("/usr/bin/ditto", "-x", "-k", archive, work)
    wine = resources / "wine"
    (work / "wine-11.23").rename(wine)
    with (evidence / "build-runtime.log").open("w") as log:
        try:
            run("/bin/bash", SOURCE / "build-runtime.sh", archive.with_suffix(".tar.xz"), wine, work,
                stdout=log, stderr=subprocess.STDOUT)
        except subprocess.CalledProcessError as exc:
            raise ValueError(f"Failed to build the ARM64 Wine modules. See {log.name}") from exc
    mono = wine / "share/wine/mono"
    mono.mkdir(parents=True, exist_ok=True)
    run("/usr/bin/tar", "-xf", mono_archive, "-C", mono)
    shutil.copy2(mono_msi, mono / MONO_MSI)
    for file in ("run", "isolation.sb"):
        shutil.copy2(SOURCE / file, resources)
    run("/usr/bin/xcrun", "clang", "-arch", "arm64", "-fobjc-arc", "-framework", "AppKit",
        "-o", macos / "MacSWWineARM64Lab", SOURCE / "launcher.m")
    compiler = shutil.which("x86_64-w64-mingw32-gcc") or "/opt/homebrew/bin/x86_64-w64-mingw32-gcc"
    run(compiler, "-Os", "-o", resources / "probe-x64.exe", SOURCE / "probe-x64.c")
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "MacSW ARM64 Wine Lab",
        "CFBundleIdentifier": "com.yjbeetle.macsw.winearm64lab",
        "CFBundleExecutable": "MacSWWineARM64Lab",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "11.23",
        "CFBundleVersion": "1",
    }))


def sign_loader(root, profile_path, identity):
    decoded = run("/usr/bin/openssl", "smime", "-verify", "-inform", "DER", "-noverify",
                  "-in", profile_path, capture_output=True).stdout
    profile = plistlib.loads(decoded)
    entitlements = profile["Entitlements"]
    if (entitlements.get(CAPABILITY) is not True
            or not {"OSX", "macOS"}.intersection(profile.get("Platform", []))
            or profile["ExpirationDate"] <= datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)):
        raise ValueError("The profile must be valid for macOS and authorize cross-architecture support.")
    app_id = entitlements.get("com.apple.application-identifier", entitlements.get("application-identifier", ""))
    if app_id.partition(".")[2] != LOADER_ID:
        raise ValueError(f"The profile App ID must match the loader {LOADER_ID}.")
    valid = run("/usr/bin/security", "find-identity", "-v", "-p", "codesigning",
                capture_output=True, text=True).stdout
    local_identities = set(re.findall(r"\b[A-F0-9]{40}\b", valid))
    profile_identities = {hashlib.sha1(cert).hexdigest().upper() for cert in profile["DeveloperCertificates"]}
    matching = local_identities & profile_identities
    if identity:
        identity = identity.upper()
        if identity not in matching:
            raise ValueError("The selected identity must be installed, valid and authorized by the profile.")
    elif len(matching) == 1:
        identity = matching.pop()
    else:
        raise ValueError("Select one matching local signing identity with --identity.")
    loader = contents_for(root) / "Resources/wine" / ARM64_UNIX / "wine.app"
    loader_plist = loader / "Contents/Info.plist"
    plist = plistlib.loads(loader_plist.read_bytes())
    plist["CFBundleIdentifier"] = LOADER_ID
    loader_plist.write_bytes(plistlib.dumps(plist))
    shutil.copy2(profile_path, loader / "Contents/embedded.provisionprofile")
    signing = root / "loader-entitlements.plist"
    signing_keys = (CAPABILITY, "com.apple.application-identifier",
                    "com.apple.developer.team-identifier")
    signing.write_bytes(plistlib.dumps({key: entitlements[key] for key in signing_keys}))
    run("/usr/bin/codesign", "--force", "--sign", identity, "--timestamp=none",
        "--generate-entitlement-der", "--entitlements", signing, loader)
    run("/usr/bin/codesign", "--verify", "--strict", loader)


def prepare_clone(root):
    """Stage only the emulator and registry settings needed for the clone's first ARM64 boot."""
    if not (root / "evidence/x64-probe.passed").is_file():
        raise ValueError("Run the clean x64 probe first.")
    bottle = root / "data/bottle"
    registry = bottle / "system.reg"
    system32 = bottle / "drive_c/windows/system32"
    if bottle.is_symlink() or registry.is_symlink() or system32.resolve() != system32:
        raise ValueError("The cloned registry and system32 must be inside the lab.")
    wine = contents_for(root) / "Resources/wine/lib/wine/aarch64-windows"
    mappings = {b"amd64": b"libarm64ecfex.dll", b"x86": b"libwow64fex.dll"}
    data = registry.read_bytes()
    shutil.copy2(registry, root / "evidence/system.reg.before-arm64")
    for arch, dll in mappings.items():
        key = rb"Software\\Microsoft\\Wow64\\" + arch
        name = b'@="' + dll + b'"'
        section = re.compile(rb"(?m)^(\[" + re.escape(key) + rb"\][^\n]*\n)([^\[]*)")
        match = section.search(data)
        if match:
            body, count = re.subn(rb"(?m)^@=[^\n]*", lambda _: name, match.group(2))
            if not count:
                body = body.rstrip(b"\n") + b"\n" + name + b"\n\n"
            data = data[:match.start(2)] + body + data[match.end(2):]
        else:
            data = data.rstrip(b"\n") + b"\n\n[" + key + b"]\n" + name + b"\n"
        target = system32 / dll.decode("ascii")
        staged = target.with_suffix(".lab-tmp")
        shutil.copy2(wine / target.name, staged)
        staged.replace(target)
    staged_registry = registry.with_suffix(".lab-tmp")
    staged_registry.write_bytes(data)
    staged_registry.replace(registry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("clone", "stage", "sign-loader", "prepare-clone"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--identity", help="SHA-1 of the signing certificate selected by Xcode")
    parser.add_argument("--source-bottle", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if root.parent != Path("/private/tmp") or not root.name.startswith("macsw-wine-11.23-arm64."):
        parser.error("Use the isolated lab directory created in /private/tmp.")
    if args.command == "stage":
        stage(root)
    elif args.command == "prepare-clone":
        prepare_clone(root)
    elif args.command == "clone" and args.source_bottle:
        clone_bottle(root, args.source_bottle.resolve(strict=True))
    elif args.command == "sign-loader" and args.profile:
        sign_loader(root, args.profile, args.identity)
    else:
        parser.error("clone needs --source-bottle, and sign-loader needs --profile.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
