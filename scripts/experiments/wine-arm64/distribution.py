"""Developer ID signing for the isolated ARM64 experiment only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime
import hashlib
import os
from pathlib import Path
import plistlib
import re
import shutil
import sys
import tempfile

import lab

sys.path.insert(0, str(lab.SOURCE.parents[1]))
import sign_app

APP_ID = "com.yjbeetle.macsw.winearm64lab"
WINE = Path("Contents/Resources/wine")
UNIX = WINE / lab.ARM64_UNIX
LOADER = UNIX / "wine.app"
PROFILE = LOADER / "Contents/embedded.provisionprofile"
EXECUTABLES = {
    Path("Contents/MacOS/MacSWWineARM64Lab"),
    WINE / "bin/wine", WINE / "bin/wineserver",
    LOADER / "Contents/MacOS/wine",
}
TEAM = "com.apple.developer.team-identifier"
APP = "com.apple.application-identifier"
FOREIGN_LIBS = "com.apple.security.cs.disable-library-validation"


def loader_entitlements(profile, team):
    rights = profile.get("Entitlements", {})
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    if (not {"OSX", "macOS"}.intersection(profile.get("Platform", []))
            or profile.get("ExpirationDate", datetime.datetime.min) <= now
            or profile.get("ProvisionsAllDevices") is not True or profile.get("ProvisionedDevices")
            or rights.get("com.apple.security.get-task-allow") or rights.get("get-task-allow")
            or not re.fullmatch("[A-Z0-9]{10}", team)
            or rights.get(TEAM) != team or rights.get(APP) != team + "." + lab.LOADER_ID
            or rights.get(lab.CAPABILITY) is not True):
        raise ValueError("Expected a current, team-matched Developer ID cross-architecture loader profile")
    # Only the nested Wine loader maps third-party Windows PE images.
    return {**sign_app.ENTITLEMENTS["wine"], FOREIGN_LIBS: True,
            **{key: rights[key] for key in (TEAM, APP, lab.CAPABILITY)}}


def profile_at(path):
    return plistlib.loads(lab.run("/usr/bin/security", "cms", "-D", "-i", path,
                                  capture_output=True).stdout)


def identity_for(profile, selection):
    valid = lab.run("/usr/bin/security", "find-identity", "-v", "-p", "codesigning",
                    capture_output=True, text=True).stdout
    keys = set(re.findall(r'\b([A-F0-9]{40}) "Developer ID Application: ', valid))
    keys &= {hashlib.sha1(der).hexdigest().upper() for der in profile["DeveloperCertificates"]}
    if selection:
        keys &= {selection.upper()}
    if len(keys) != 1:
        raise ValueError("Choose exactly one authorized Developer ID Application identity with --identity")
    return keys.pop()


def inventory(app):
    if app.is_symlink() or not app.is_dir() or app.suffix != ".app":
        raise ValueError("Expected a real lab App bundle")
    app = app.resolve()
    seen, libraries = set(), []
    for path in app.rglob("*"):
        rel = path.relative_to(app)
        if path.is_symlink():
            if os.path.isabs(os.readlink(path)) or not path.resolve(strict=True).is_relative_to(app):
                raise ValueError(f"Unexpected link: {rel}")
            continue
        if path.is_dir():
            if path.suffix in (".app", ".framework", ".bundle", ".xpc", ".appex") and rel != LOADER:
                raise ValueError(f"Unexpected nested bundle: {rel}")
            continue
        if not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError(f"Unexpected file: {rel}")
        kind = sign_app.macho_type(path)
        if kind is None:
            continue
        with path.open("rb") as stream:
            if stream.read(8) != bytes.fromhex("cffaedfe0c000001"):
                raise ValueError(f"Expected a thin ARM64 binary: {rel}")
        if kind == 2 and rel in EXECUTABLES:
            seen.add(rel)
        elif (kind in (6, 8) and rel.parent == UNIX and
              (rel.suffix in (".so", ".dylib") or rel.name.endswith("-libfreeaptx.dylib.0.2.2"))):
            libraries.append(path)
        else:
            raise ValueError(f"Unreviewed native code: {rel}")
    if seen != EXECUTABLES or not {"ntdll.so", "winemac.so", "win32u.so"} <= {p.name for p in libraries}:
        raise ValueError("Incomplete lab runtime")
    for bundle, identifier, executable in ((app, APP_ID, "MacSWWineARM64Lab"),
                                           (app / LOADER, lab.LOADER_ID, "wine")):
        info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
        if info.get("CFBundleIdentifier") != identifier or info.get("CFBundleExecutable") != executable:
            raise ValueError(f"Unexpected bundle identity: {bundle.name}")
    return sorted(libraries)


def verify_loader(bundle, expected, team):
    sign_app.command(["/usr/bin/codesign", "--verify", "--strict", bundle])
    sign_app.validate_details(sign_app.command(["/usr/bin/codesign", "-dvvv", bundle]), team)
    data = lab.run("/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", bundle,
                   capture_output=True).stdout
    if plistlib.loads(data) != expected:
        raise ValueError("Unexpected Wine loader entitlements")


def process(app, team, key=None):
    libraries = inventory(app)
    entitlements = loader_entitlements(profile_at(app / PROFILE), team)
    with tempfile.TemporaryDirectory(prefix="fex-sign-") as work:
        def item(path, policy="default"):
            rights = entitlements if policy == "loader" else sign_app.ENTITLEMENTS[policy]
            if key:
                args = ["/usr/bin/codesign", "--force", "--timestamp", "--options", "runtime", "--sign", key]
                if rights:
                    plist = Path(work) / (policy + ".plist")
                    plist.write_bytes(plistlib.dumps(rights))
                    args += ["--generate-entitlement-der", "--entitlements", plist]
                sign_app.command([*args, path])
            if policy == "loader":
                verify_loader(path, rights, team)
            else:
                sign_app.verify_signature(path, policy, team, outer=(path == app))

        with ThreadPoolExecutor(max_workers=4) as workers:
            for _ in workers.map(item, libraries):
                pass
        item(app / WINE / "bin/wineserver")
        item(app / WINE / "bin/wine", "wine")
        item(app / LOADER, "loader")
        item(app)
    print(f"Verified {len(libraries)} libraries and {len(EXECUTABLES)} executables")


def stage(root, profile, team, selection):
    root = root.resolve(strict=True)
    if (root.parent != Path("/private/tmp") or not root.name.startswith("macsw-wine-11.23-arm64.")
            or not (root / "data/.macsw-arm64-lab").is_file()):
        raise ValueError("Expected the marked ARM64 lab")
    app = root / "FEX Candidate.app"
    if app.exists() or app.is_symlink():
        raise ValueError("Keep the existing candidate intact. Move it before staging a new one.")
    metadata = profile_at(profile)
    loader_entitlements(metadata, team)
    key = identity_for(metadata, selection)
    source = root / lab.APP_NAME
    inventory(source)
    with tempfile.TemporaryDirectory(dir=root, prefix=".distribution-") as work:
        target = Path(work) / app.name
        lab.run("/bin/cp", "-cRP", source, target)
        (target / PROFILE).unlink(missing_ok=True)
        shutil.copyfile(profile, target / PROFILE)
        process(target, team, key)
        target.rename(app)
    print(app)


def archive_metadata(app, team):
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    return {
        "ArchiveVersion": 2,
        "CreationDate": datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None),
        "Name": app.stem, "SchemeName": app.stem,
        "ApplicationProperties": {
            "ApplicationPath": "Applications/" + app.name, "Architectures": ["arm64"],
            "CFBundleIdentifier": APP_ID, "CFBundleVersion": info["CFBundleVersion"],
            "CFBundleShortVersionString": info["CFBundleShortVersionString"],
            "SigningIdentity": "Developer ID Application", "Team": team,
        },
    }


def archive(app, team):
    # Only the signed App belongs in Products. Leave data, logs and credentials out.
    process(app, team)
    work = Path(tempfile.mkdtemp(dir="/private/tmp", prefix="macsw-fex-export."))
    try:
        bundle = work / "Lab.xcarchive"
        applications = bundle / "Products/Applications"
        applications.mkdir(parents=True)
        lab.run("/bin/cp", "-cRP", app, applications / app.name)
        (bundle / "Info.plist").write_bytes(plistlib.dumps(archive_metadata(app, team)))
        for destination in ("export", "upload"):
            options = {"method": "developer-id", "teamID": team, "destination": destination,
                       "signingCertificate": "Developer ID Application", "signingStyle": "automatic",
                       "manageAppVersionAndBuildNumber": False}
            (work / (destination + ".plist")).write_bytes(plistlib.dumps(options))
    except Exception:
        shutil.rmtree(work)
        raise
    print(work)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", required=True)
    sub = parser.add_subparsers(dest="mode", required=True)
    create = sub.add_parser("stage")
    create.add_argument("root", type=Path)
    create.add_argument("--profile", type=Path, required=True)
    create.add_argument("--identity")
    sub.add_parser("verify").add_argument("app", type=Path)
    sub.add_parser("archive").add_argument("app", type=Path)
    args = parser.parse_args()
    if args.mode == "verify":
        process(args.app, args.team)
    elif args.mode == "archive":
        archive(args.app, args.team)
    else:
        stage(args.root, args.profile, args.team, args.identity)
