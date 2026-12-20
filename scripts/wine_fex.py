"""Build and verify the optional bundled ARM64 Wine + FEX runtime."""
import argparse
import datetime
import hashlib
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wine_patches
sys.path.insert(0, str(Path(__file__).resolve().parent / "swcli"))
from wine_runtime import FEX_MONO_OVERLAYS, FEX_PE_MODULES

PROJECT = Path(__file__).resolve().parents[1]
EXPERIMENT = PROJECT / "scripts/experiments/wine-arm64"
VERSION = "11.23"
EMULATOR_VERSION = "2611.1"
TOOLCHAIN_VERSION = "20260616"
TOOLCHAIN_DIRECTORY = f"llvm-mingw-{TOOLCHAIN_VERSION}-ucrt-macos-universal"
TOOLCHAIN_ASSET = TOOLCHAIN_DIRECTORY + ".tar.xz"
TOOLCHAIN_SHA256 = "2cab02a2e964bd4aae981150a45985d07c657cfa8d244959eb9e2dcc5eedd7b1"
FEX_LICENSE_FILE = f"FEX-{EMULATOR_VERSION}-LICENSE"
FEX_LICENSE_SHA256 = "f34a779f56b36d22b20e1b990d23e583a6a7ca071331925fa46156441c77a1ee"
MONO_VERSION = "11.3.0"
SOURCE_REVISION = "fa1a946a7289ab26e5c5b05f7f36f80c474c2537"
SOURCE_URL = "https://github.com/fractuscontext/wine-darwin-nix"
RUNTIME_ASSET = f"wine-fex-{VERSION}.zip"
RUNTIME_SHA256 = "cac7059ff703add54ebef6ad6718575c75a9e27847b8b280f6a7af0317543073"
MONO_ASSET = f"wine-mono-{MONO_VERSION}-arm64.tar.xz"
MONO_SHA256 = "227cbeef943c71d9bbcbd9d00ea026decbc4ecfb758346f13d2a34a7fd8ecfcf"
MONO_MSI = f"wine-mono-{MONO_VERSION}-arm64.msi"
MONO_MSI_SHA256 = "b0c47d374efaf22cbff76cb10488ac2d1627b067e085aef7acec573884120e0f"
MONO_URL = f"https://github.com/wine-mono/wine-mono/releases/download/wine-mono-{MONO_VERSION}"
ASSETS = {
    RUNTIME_ASSET: (f"{SOURCE_URL}/releases/download/wine-{VERSION}/wine-{VERSION}.zip", RUNTIME_SHA256),
    MONO_ASSET: (f"{MONO_URL}/{MONO_ASSET}", MONO_SHA256),
    MONO_MSI: (f"{MONO_URL}/{MONO_MSI}", MONO_MSI_SHA256),
    TOOLCHAIN_ASSET: (f"https://github.com/mstorsjo/llvm-mingw/releases/download/{TOOLCHAIN_VERSION}/{TOOLCHAIN_ASSET}",
                      TOOLCHAIN_SHA256),
    FEX_LICENSE_FILE: (f"https://raw.githubusercontent.com/FEX-Emu/FEX/FEX-{EMULATOR_VERSION}/LICENSE",
                       FEX_LICENSE_SHA256),
}

ROOT = "Contents/Resources/WineFEX"
UNIX = "lib/wine/aarch64-unix"
PE = "lib/wine/aarch64-windows"
MONO = "share/wine/mono"
MONO_DLL = f"{MONO}/wine-mono-{MONO_VERSION}/bin/libmono-2.0-arm64.dll"
LOADER = f"{UNIX}/MacSW.app"
LOADER_BIN = f"{LOADER}/Contents/MacOS/wine"
PROFILE = f"{LOADER}/Contents/embedded.provisionprofile"
LOADER_ID = "com.yjbeetle.macsw.winearm64lab.loader"
LOADER_NAME = "MacSW"
LOADER_ICON = "AppIcon.icns"
CAPABILITY = "com.apple.developer.cross-architecture-support"
TEAM = "com.apple.developer.team-identifier"
APP = "com.apple.application-identifier"
FOREIGN_LIBS = "com.apple.security.cs.disable-library-validation"
SOURCE_NOTICE = "Contents/Resources/licenses/WineFEX/SOURCE.txt"
LICENSE = "Contents/Resources/licenses/WineFEX/FEX-MIT.txt"
EXECUTABLES = {"bin/wine": "wine", "bin/wineserver": "default", LOADER_BIN: "fex-loader",
               f"{UNIX}/macsw-resolver": "default"}
MODULES = {
    "FEXLoaderSHA256": LOADER_BIN,
    "FEXWineSHA256": "bin/wine",
    "FEXWineserverSHA256": "bin/wineserver",
    "FEXNtdllSHA256": f"{UNIX}/ntdll.so",
    "FEXWinsockSHA256": f"{UNIX}/ws2_32.so",
    "FEXDnsUnixSHA256": f"{UNIX}/dnsapi.so",
    "FEXLocalResolverSHA256": f"{UNIX}/macsw-resolver",
    "FEXWin32uSHA256": f"{UNIX}/win32u.so",
    "FEXWinemacSHA256": f"{UNIX}/winemac.so",
    "FEXEmulatorAMD64SHA256": f"{PE}/libarm64ecfex.dll",
    "FEXEmulatorX86SHA256": f"{PE}/libwow64fex.dll",
    "FEXProbeX64SHA256": "probe-x64.exe",
    "FEXMonoDLLSHA256": MONO_DLL,
    **{key: f"{MONO}/wine-mono-{MONO_VERSION}/{relative}"
       for key, (_, relative) in FEX_MONO_OVERLAYS.items()},
    **FEX_PE_MODULES,
}
SIGNED_MODULES = {key: relative for key, relative in MODULES.items()
                  if relative in EXECUTABLES or relative.startswith(UNIX + "/")}
IDENTITY = {
    "FEXVersion": VERSION,
    "FEXRuntimeSHA256": RUNTIME_SHA256,
    "FEXRuntimeSourceCommit": SOURCE_REVISION,
    "FEXEmulatorVersion": EMULATOR_VERSION,
    "FEXToolchainSHA256": TOOLCHAIN_SHA256,
    "FEXMonoVersion": MONO_VERSION,
    "FEXMonoRuntimeSHA256": MONO_SHA256,
    "FEXMonoMSISHA256": MONO_MSI_SHA256,
}
PE_MACHINES = {MODULES["FEXEmulatorAMD64SHA256"]: 0x8664, MODULES["FEXEmulatorX86SHA256"]: 0xaa64,
               MODULES["FEXProbeX64SHA256"]: 0x8664, MONO_DLL: 0xaa64,
               **{path: 0xaa64 if "ARM64" in key else 0x014c
                  for key, path in FEX_PE_MODULES.items()}}


def digest(path):
    sha256 = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha256.update(block)
    return sha256.hexdigest()


def require_file(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise RuntimeError(f"Expected a regular bundled FEX file: {path.name}")
    return path


def patch_digest():
    return wine_patches.digest(wine_patches.plan("fex"))


def manifest_for(app):
    return app / "Contents/Resources/BuildManifest.plist"


def bundled(app):
    return (app / ROOT).exists() or (app / ROOT).is_symlink()


def runtime_info(runtime):
    info = require_file(runtime / LOADER / "Contents/Info.plist")
    return plistlib.loads(info.read_bytes())


def brand_loader(runtime, icon):
    loader = runtime / LOADER
    info = runtime_info(runtime)
    info.update(CFBundleIdentifier=LOADER_ID, CFBundleName=LOADER_NAME, CFBundleDisplayName=LOADER_NAME,
                CFBundleIconFile=LOADER_ICON)
    (loader / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    resources = loader / "Contents/Resources"
    resources.mkdir(exist_ok=True)
    shutil.copyfile(icon, resources / LOADER_ICON)


def native_arm64(path):
    with path.open("rb") as stream:
        return stream.read(8) == bytes.fromhex("cffaedfe0c000001")


def pe_machine(path):
    with path.open("rb") as stream:
        if stream.read(2) != b"MZ":
            return None
        stream.seek(60)
        offset = stream.read(4)
        if len(offset) != 4:
            return None
        stream.seek(struct.unpack("<I", offset)[0])
        header = stream.read(6)
        if len(header) == 6 and header.startswith(b"PE\x00\x00"):
            return struct.unpack("<H", header[4:])[0]
    return None


def verify_payload(app):
    app = app.resolve()
    manifest = plistlib.loads(manifest_for(app).read_bytes())
    recorded = {key for key in manifest if key.startswith("FEX")}
    if not bundled(app):
        if recorded:
            raise RuntimeError("FEX build manifest has no bundled runtime")
        return
    expected = {**IDENTITY, "FEXPatchSHA256": patch_digest()}
    if manifest.get("WineVersion") != VERSION or not set(expected | MODULES) <= recorded:
        raise RuntimeError("Incomplete or incompatible FEX build manifest")
    if any(manifest.get(key) != value for key, value in expected.items()):
        raise RuntimeError("Bundled FEX provenance differs from the pinned inputs")

    if any(manifest.get(key) != manifest.get(shared)
           for key, (shared, _) in FEX_MONO_OVERLAYS.items()):
        raise RuntimeError("FEX Mono guest modules differ from shared patch identities")
    runtime = app / ROOT
    if runtime.is_symlink() or runtime.resolve() != runtime or not runtime.is_dir():
        raise RuntimeError("Expected a standalone FEX runtime directory")
    info = runtime_info(runtime)
    if info.get("CFBundleIdentifier") != LOADER_ID or info.get("CFBundleExecutable") != "wine":
        raise RuntimeError("Unexpected FEX loader bundle identity")
    if any(info.get(key) != LOADER_NAME for key in ("CFBundleName", "CFBundleDisplayName")):
        raise RuntimeError("Unexpected FEX loader display name")
    if info.get("CFBundleIconFile") != LOADER_ICON:
        raise RuntimeError("Unexpected FEX loader icon")
    if digest(require_file(runtime / LOADER / "Contents/Resources" / LOADER_ICON)) != digest(
            require_file(app / "Contents/Resources" / LOADER_ICON)):
        raise RuntimeError("FEX loader icon does not match MacSW")
    require_file(app / SOURCE_NOTICE)
    if digest(require_file(app / LICENSE)) != FEX_LICENSE_SHA256:
        raise RuntimeError("Bundled FEX license checksum mismatch")
    for key, relative in MODULES.items():
        path = require_file(runtime / relative)
        if not path.resolve().is_relative_to(runtime) or digest(path) != manifest.get(key):
            raise RuntimeError(f"Bundled FEX module identity mismatch: {relative}")
        if relative in PE_MACHINES and pe_machine(path) != PE_MACHINES[relative]:
            raise RuntimeError(f"Unexpected PE architecture in optional FEX runtime: {relative}")
        if relative in EXECUTABLES and not os.access(path, os.X_OK):
            raise RuntimeError(f"Bundled FEX executable is not executable: {relative}")
    msi = require_file(runtime / MONO / MONO_MSI)
    if digest(msi) != MONO_MSI_SHA256:
        raise RuntimeError("Bundled FEX ARM64 Wine Mono MSI identity mismatch")


def refresh_signed_hashes(app):
    if not bundled(app):
        return
    path = manifest_for(app)
    manifest = plistlib.loads(path.read_bytes())
    for key, relative in SIGNED_MODULES.items():
        manifest[key] = digest(app / ROOT / relative)
    path.write_bytes(plistlib.dumps(manifest, sort_keys=False))


def verify_dependencies(app, entries):
    app = app.resolve()
    paths = [app / item["path"] for item in entries if item["path"].startswith(ROOT + "/")]
    if not paths:
        return
    runtime = (app / ROOT).resolve()
    unix = runtime / UNIX
    known = {path.resolve() for path in paths}
    listing = subprocess.run(["/usr/bin/otool", "-L", *paths], check=True, capture_output=True,
                             text=True, timeout=120).stdout
    current = None
    seen = set()
    for line in listing.splitlines():
        if not line.startswith("\t"):
            current = Path(line.removesuffix(":"))
            if current not in known or current in seen:
                raise RuntimeError("Unexpected FEX dependency inventory")
            seen.add(current)
            continue
        dependency = line.strip().split(" (compatibility version", 1)[0]
        if dependency.startswith(("/System/Library/", "/usr/lib/")):
            continue
        if dependency.startswith("@loader_path/") and current is not None:
            path = current.parent / dependency.removeprefix("@loader_path/")
        elif dependency.startswith("@rpath/"):
            path = unix / dependency.removeprefix("@rpath/")
        else:
            raise RuntimeError(f"External FEX native dependency: {dependency}")
        if path.resolve() not in known:
            raise RuntimeError(f"Missing bundled FEX native dependency: {dependency}")
    if seen != known:
        raise RuntimeError("Incomplete FEX dependency inventory")

    commands = subprocess.run(["/usr/bin/otool", "-l", *paths], check=True, capture_output=True,
                              text=True, timeout=120).stdout
    reviewed_runpaths = {"@loader_path", "@loader_path/", "@loader_path/../lib", "@executable_path/../lib"}
    runpaths = set(re.findall(r"^ +cmd LC_RPATH\n +cmdsize [0-9]+\n +path (.+) \(offset [0-9]+\)$",
                              commands, re.M))
    unknown_runpaths = runpaths - reviewed_runpaths
    if unknown_runpaths or re.search(r"^ +cmd LC_DYLD_ENVIRONMENT$", commands, re.M):
        raise RuntimeError("Unreviewed dyld load commands in the FEX runtime")


def distribution_profile(path, team):
    require_file(path)
    result = subprocess.run(["/usr/bin/security", "cms", "-D", "-h", "0", "-i", path],
                            capture_output=True, timeout=120)
    # security cms can exit with status 0 even when its signer check fails.
    headers, separator, contents = result.stdout.partition(b"<?xml")
    if (result.returncode or not separator or b"type=signedData; nsigners=1;" not in headers
            or not re.search(rb'^\s*signer0\.id="Mac OS(?: X)? Provisioning Profile Signing"; '
                             rb'signer0\.status=GoodSignature;\s*$', headers, re.M)):
        raise RuntimeError("Could not verify the Apple signature on the FEX loader's distribution profile")
    profile = plistlib.loads(separator + contents)
    rights = profile.get("Entitlements", {})
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    if (not {"OSX", "macOS"}.intersection(profile.get("Platform", []))
            or profile.get("ExpirationDate", datetime.datetime.min) <= now
            or profile.get("ProvisionsAllDevices") is not True or profile.get("ProvisionedDevices")
            or rights.get("com.apple.security.get-task-allow") or rights.get("get-task-allow")
            or not re.fullmatch(r"[A-Z0-9]{10}", team)
            or rights.get(TEAM) != team or rights.get(APP) != team + "." + LOADER_ID
            or rights.get(CAPABILITY) is not True):
        raise RuntimeError("Expected a current, team-matched Developer ID cross-architecture loader profile")
    fingerprints = {hashlib.sha1(der).hexdigest() for der in profile.get("DeveloperCertificates", [])}
    if not fingerprints:
        raise RuntimeError("No authorized Developer ID certificate in FEX distribution profile")
    return {FOREIGN_LIBS: True, **{key: rights[key] for key in (TEAM, APP, CAPABILITY)}}, fingerprints


def fetch(dist):
    dist.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in ASSETS.items():
        target = dist / name
        if target.is_file() and digest(require_file(target)) == expected:
            continue
        with tempfile.TemporaryDirectory(dir=dist, prefix=".fex-input-") as work:
            download = Path(work) / name
            subprocess.run(["/usr/bin/curl", "--fail", "--silent", "--show-error", "--location",
                            "--retry", "3", "--proto", "=https", "--proto-redir", "=https",
                            "--output", download, url], check=True)
            if digest(download) != expected:
                raise RuntimeError(f"FEX input archive SHA-256 mismatch: {name}")
            download.replace(target)


def stage_guest_mono(app, manifest):
    if manifest.get("MonoVersion") != MONO_VERSION:
        raise RuntimeError("Wine Mono guest version mismatch")
    source = app / "Contents/Resources/Wine" / MONO / f"wine-mono-{MONO_VERSION}"
    for key, (shared, relative) in FEX_MONO_OVERLAYS.items():
        src = require_file(source / relative)
        if digest(src) != manifest.get(shared):
            raise RuntimeError(f"Invalid shared Mono module: {shared}")
        target = require_file(app / ROOT / MODULES[key])
        shutil.copy2(src, target)
        if digest(target) != manifest[shared]:
            raise RuntimeError(f"Invalid FEX Mono module: {key}")
        manifest[key] = manifest[shared]


def stage(app, dist, work):
    if app.is_symlink() or not app.is_dir():
        raise RuntimeError("Optional FEX packaging requires the staged MacSW.app")
    app = app.resolve()
    dist = dist.resolve()
    work = work.resolve()
    for name, (_, expected) in ASSETS.items():
        if digest(require_file(dist / name)) != expected:
            raise RuntimeError(f"FEX input archive SHA-256 mismatch: {name}")
    if bundled(app):
        raise RuntimeError("The FEX runtime already exists in the staged MacSW.app")
    with tempfile.TemporaryDirectory(dir=work, prefix=".wine-fex-") as directory:
        staging = Path(directory)
        subprocess.run(["/usr/bin/ditto", "-x", "-k", dist / RUNTIME_ASSET, staging], check=True)
        runtime = staging / f"wine-{VERSION}"
        toolchain = staging / "toolchain"
        toolchain.mkdir()
        subprocess.run(["/usr/bin/tar", "-xf", dist / TOOLCHAIN_ASSET, "-C", toolchain,
                        "--strip-components=1"], check=True)
        toolchain_bin = toolchain / "bin"
        environment = {**os.environ, "PATH": str(toolchain_bin) + os.pathsep + os.environ["PATH"]}
        subprocess.run(["/bin/bash", EXPERIMENT / "build-runtime.sh", dist / f"wine-{VERSION}.tar.xz",
                        runtime, staging], check=True, env=environment)
        mono = runtime / MONO
        mono.mkdir(parents=True, exist_ok=True)
        subprocess.run(["/usr/bin/tar", "-xf", dist / MONO_ASSET, "-C", mono], check=True)
        shutil.copy2(dist / MONO_MSI, mono / MONO_MSI)
        subprocess.run(["/bin/bash", EXPERIMENT / "build-mono.sh", dist,
                        require_file(runtime / MONO_DLL), staging], check=True, env=environment)
        subprocess.run([toolchain_bin / "x86_64-w64-mingw32-clang",
                        "-Os", "-o", runtime / "probe-x64.exe", EXPERIMENT / "probe-x64.c"],
                       check=True, env=environment)
        brand_loader(runtime, app / "Contents/Resources" / LOADER_ICON)
        # Provisioning arrives only in the protected signing step. A profile
        # carried by an input archive is outside that trust boundary.
        if (runtime / PROFILE).exists() or (runtime / PROFILE).is_symlink():
            raise RuntimeError("Unexpected embedded profile in the unsigned FEX input")
        (runtime / LOADER / "Contents/_CodeSignature/CodeResources").unlink(missing_ok=True)
        runtime.rename(app / ROOT)
    path = manifest_for(app)
    manifest = plistlib.loads(path.read_bytes())
    stage_guest_mono(app, manifest)
    manifest.update(IDENTITY)
    manifest["FEXPatchSHA256"] = patch_digest()
    manifest.update({key: digest(require_file(app / ROOT / relative)) for key, relative in MODULES.items()})
    path.write_bytes(plistlib.dumps(manifest, sort_keys=False))
    notice = app / SOURCE_NOTICE
    notice.parent.mkdir()
    shutil.copy2(dist / FEX_LICENSE_FILE, app / LICENSE)
    notice.write_text(
        f"ARM64 Wine and FEX build source: {SOURCE_URL}/tree/{SOURCE_REVISION}\n"
        f"Transitive sources and revisions: {SOURCE_URL}/blob/{SOURCE_REVISION}/flake.lock\n"
        f"FEX source: https://github.com/FEX-Emu/FEX/tree/FEX-{EMULATOR_VERSION}\n"
        f"FEX downstream patches: {SOURCE_URL}/blob/{SOURCE_REVISION}/pkgs/fex_2611/default.nix\n"
        f"Upstream Wine source: https://dl.winehq.org/wine/source/11.x/wine-{VERSION}.tar.xz\n"
        "MacSW patched modules: https://github.com/YJBeetle/MacSW/tree/master/patches/wine-crossover\n"
        f"Base Wine Mono archive source: https://github.com/wine-mono/wine-mono/tree/wine-mono-{MONO_VERSION}\n"
        f"Native and guest Mono engines: https://github.com/YJBeetle/mono/tree/{manifest['MonoSourceCommit']}\n"
        f"Mono source archive SHA-256: {manifest['MonoSourceSHA256']}\n"
        + "".join(f"{name}: {url}\nSHA-256: {sha256}\n" for name, (url, sha256) in ASSETS.items()),
        encoding="utf-8",
    )
    verify_payload(app)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operations = parser.add_subparsers(dest="operation", required=True)
    fetch_parser = operations.add_parser("fetch")
    fetch_parser.add_argument("--dist", type=Path, required=True)
    verify_parser = operations.add_parser("verify")
    verify_parser.add_argument("--app", type=Path, required=True)
    stage_parser = operations.add_parser("stage")
    stage_parser.add_argument("--app", type=Path, required=True)
    stage_parser.add_argument("--dist", type=Path, required=True)
    stage_parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    if args.operation == "fetch":
        fetch(args.dist)
    elif args.operation == "verify":
        verify_payload(args.app)
    else:
        stage(args.app, args.dist, args.work)


if __name__ == "__main__":
    main()
