"""Inventory and sign a disposable MacSW distribution bundle, inside out.

No credentials are exported here. Inventory is read-only; sign is deliberately
explicit and must target a distribution staging copy, never the running App.
"""
import argparse
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
sys.path.insert(0, str(PROJECT / "scripts/swcli"))
import wine_runtime
import distribution_channel as channel
import wine_fex
import swcli_runtime

# Each new executable requires review, rather than inheriting Wine exceptions.
WINE_ROOT = "Contents/Resources/Wine"
WINE_ALIAS = "Contents/Frameworks/wine"
SPARKLE_ROOT = "Contents/Frameworks/Sparkle.framework"
SPARKLE_VERSION = SPARKLE_ROOT + "/Versions/B"
FILE_PANEL_BUNDLE = "Contents/Helpers/MacSWFilePanel.app"
FILE_PANEL_EXECUTABLE = FILE_PANEL_BUNDLE + "/Contents/MacOS/MacSWFilePanel"
QUICKLOOK_TARGETS = {
    f"Contents/PlugIns/{name}.appex/Contents/MacOS/{name}": f"Contents/PlugIns/{name}.appex"
    for name in ("MacSWQuickLook", "MacSWThumbnail")
}
SPARKLE_TARGETS = {
    SPARKLE_VERSION + "/Sparkle": SPARKLE_ROOT,
    SPARKLE_VERSION + "/Autoupdate": SPARKLE_VERSION + "/Autoupdate",
    SPARKLE_VERSION + "/Updater.app/Contents/MacOS/Updater": SPARKLE_VERSION + "/Updater.app",
    SPARKLE_VERSION + "/XPCServices/Installer.xpc/Contents/MacOS/Installer": SPARKLE_VERSION + "/XPCServices/Installer.xpc",
    SPARKLE_VERSION + "/XPCServices/Downloader.xpc/Contents/MacOS/Downloader": SPARKLE_VERSION + "/XPCServices/Downloader.xpc",
}
SPARKLE_BUNDLES = {SPARKLE_ROOT, *(target for target in SPARKLE_TARGETS.values()
                                 if target.endswith((".app", ".xpc")))}
GSTREAMER_ROOT = WINE_ROOT + "/lib/GStreamer.framework"
GSTREAMER_VERSION = GSTREAMER_ROOT + "/Versions/1.0"
GSTREAMER_TOOLS = (
    "gst-validate-1.0", "gst-inspect-1.0", "gst-typefind-1.0", "gst-play-1.0",
    "gdk-pixbuf-query-loaders", "gsettings", "glib-compile-schemas", "gdk-pixbuf-csource",
    "gst-validate-media-check-1.0", "gst-validate-rtsp-server-1.0", "gst-validate-transcoding-1.0",
    "gst-discoverer-1.0", "gio-querymodules", "gst-device-monitor-1.0", "ges-launch-1.0",
    "json-glib-format", "gdbus", "json-glib-validate", "gst-launch-1.0",
)
GSTREAMER_BUNDLES = {GSTREAMER_ROOT}
GSTREAMER_EXECUTABLES = {GSTREAMER_VERSION + "/bin/" + name for name in GSTREAMER_TOOLS} | {
    GSTREAMER_VERSION + "/libexec/gstreamer-1.0/gst-plugin-scanner"}
EXECUTABLES = {
    FILE_PANEL_EXECUTABLE: "default",
    **dict.fromkeys(QUICKLOOK_TARGETS, "quicklook"),
    "Contents/MacOS/MacSW": "app",
    "Contents/MacOS/7zz": "default",
    WINE_ROOT + "/bin/wine": "wine",
    WINE_ROOT + "/bin/wineserver": "default",
    WINE_ROOT + "/lib/wine/x86_64-unix/MacSW": "wine",
    "Contents/Resources/SWCLI/runtime/PythonNative/bin/python3.11": "default",
}
FEX_LOADER = wine_fex.ROOT + "/" + wine_fex.LOADER
FEX_EXECUTABLES = {wine_fex.ROOT + "/" + name: policy for name, policy in wine_fex.EXECUTABLES.items()}
LIBRARY_ROOTS = (WINE_ROOT + "/lib/",
                 "Contents/Resources/SWCLI/runtime/PythonNative/lib/")
ENTITLEMENTS = {
    "default": {},
    "quicklook": {"com.apple.security.app-sandbox": True},
    "app": {"com.apple.security.automation.apple-events": True},
    # PE code / Mono JIT memory is not signed Mach-O and does not use MAP_JIT.
    # Keep library validation enabled: all native dependencies share one Team.
    "wine": {"com.apple.security.cs.allow-unsigned-executable-memory": True},
}
SIGNED_MODULES = ("WineMacModuleSHA256", "WineInputModuleSHA256",
                  "WineNtdllModuleSHA256", "WineLoaderSHA256")
THIN = {b"\xce\xfa\xed\xfe": "<", b"\xcf\xfa\xed\xfe": "<",
        b"\xfe\xed\xfa\xce": ">", b"\xfe\xed\xfa\xcf": ">"}
FAT = {b"\xca\xfe\xba\xbe": (">", False), b"\xbe\xba\xfe\xca": ("<", False),
       b"\xca\xfe\xba\xbf": (">", True), b"\xbf\xba\xfe\xca": ("<", True)}


def macho_type(path):
    """Read headers, not filename extensions (Wine .so files are Mach-O)."""
    with path.open("rb") as stream:
        header = stream.read(16)
        magic = header[:4]
        if magic in THIN:
            if len(header) != 16:
                raise RuntimeError("Truncated Mach-O: " + str(path))
            return struct.unpack(THIN[magic] + "I", header[12:16])[0]
        if magic not in FAT:
            return None
        endian, wide = FAT[magic]
        if len(header) < 8:
            raise RuntimeError("Truncated universal header")
        count = struct.unpack(endian + "I", header[4:8])[0]
        if not 1 <= count <= 16:
            raise RuntimeError("Invalid universal architecture count")
        size = 32 if wide else 20
        stream.seek(8)
        table = stream.read(size * count)
        if len(table) != size * count:
            raise RuntimeError("Truncated universal architecture table")
        kinds = set()
        total = path.stat().st_size
        for index in range(count):
            record = table[index * size:(index + 1) * size]
            offset, length = struct.unpack(endian + ("QQ" if wide else "II"),
                                           record[8:24] if wide else record[8:16])
            if offset < 8 + size * count or length < 16 or offset + length > total:
                raise RuntimeError("Invalid universal slice bounds")
            stream.seek(offset)
            thin = stream.read(16)
            if thin[:4] not in THIN:
                raise RuntimeError("Non Mach-O universal slice")
            kinds.add(struct.unpack(THIN[thin[:4]] + "I", thin[12:16])[0])
        if len(kinds) != 1:
            raise RuntimeError("Universal slices have different file types")
        return kinds.pop()


def inventory(app):
    if app.is_symlink() or app.suffix != ".app" or not app.is_dir():
        raise RuntimeError("Expected a real .app staging directory")
    app = app.resolve()
    # rglob deliberately does not recurse through directory symlinks. Walk the
    # real resource tree and sign each Mach-O there, not the compatibility alias.
    fex_only = wine_runtime.is_fex_only(app / "Contents")
    if fex_only:
        if any((app / path).exists() or (app / path).is_symlink() for path in (WINE_ROOT, WINE_ALIAS)):
            raise RuntimeError("FEX-only distribution contains Rosetta Wine")
    elif ((app / WINE_ROOT).is_symlink() or not (app / WINE_ROOT).is_dir()
            or not (app / WINE_ALIAS).is_symlink()
            or os.readlink(app / WINE_ALIAS) != "../Resources/Wine"):
        raise RuntimeError("Wine must be stored in Resources with its reviewed compatibility alias")
    has_fex = wine_fex.bundled(app)
    if fex_only and not has_fex:
        raise RuntimeError("FEX-only distribution is missing its runtime")
    if has_fex and ((app / wine_fex.ROOT).is_symlink() or not (app / wine_fex.ROOT).is_dir()):
        raise RuntimeError("FEX runtime must be a real Resources directory")
    nested_bundles = SPARKLE_BUNDLES | GSTREAMER_BUNDLES | {FILE_PANEL_BUNDLE, *QUICKLOOK_TARGETS.values()}
    if has_fex:
        nested_bundles.add(FEX_LOADER)
    result = []
    for path in sorted(app.rglob("*")):
        relative = path.relative_to(app).as_posix()
        is_fex = relative.startswith(wine_fex.ROOT + "/")
        if path.is_symlink():
            if is_fex and not path.resolve().is_relative_to(app / wine_fex.ROOT):
                raise RuntimeError("Link leaves the standalone FEX runtime: " + relative)
            if os.path.isabs(os.readlink(path)) or not path.resolve().is_relative_to(app) or not path.exists():
                raise RuntimeError("External, absolute or broken bundle link: " + relative)
            continue
        if path.is_dir():
            if (path.suffix in (".app", ".framework", ".xpc", ".bundle", ".appex")
                    and relative not in nested_bundles):
                raise RuntimeError("Nested code bundle needs an explicit signing policy: " + relative)
            if relative.startswith("Contents/Frameworks/") and not relative.startswith(SPARKLE_ROOT) and "." in path.name:
                raise RuntimeError("Dotted data directory in native code location: " + relative)
            continue
        if not path.is_file() or (is_fex and path.stat().st_nlink != 1):
            raise RuntimeError("Unexpected bundle file: " + relative)
        kind = macho_type(path)
        if kind is None:
            if relative.startswith("Contents/MacOS/"):
                raise RuntimeError("Non-Mach-O file in native code directory; move it to Resources: " + relative)
            continue  # Scripts in Resources and other data are sealed by the outer App.
        if fex_only and not is_fex:
            arches = subprocess.check_output(["/usr/bin/lipo", "-archs", path], text=True).split()
            if "arm64" not in arches:
                raise RuntimeError("FEX-only distribution requires ARM64 host code: " + relative)
        if is_fex:
            if not wine_fex.native_arm64(path):
                raise RuntimeError("Expected thin ARM64 FEX code: " + relative)
            if kind == 2 and relative in FEX_EXECUTABLES:
                policy = FEX_EXECUTABLES[relative]
                item = {"path": relative, "type": kind, "policy": policy}
                if policy == "fex-loader":
                    item["target"] = FEX_LOADER
            elif (kind in (6, 8) and path.parent == app / wine_fex.ROOT / wine_fex.UNIX
                  and (path.suffix in (".so", ".dylib") or path.name.endswith("-libfreeaptx.dylib.0.2.2"))):
                item = {"path": relative, "type": kind, "policy": "default"}
            else:
                raise RuntimeError("Unreviewed native FEX code: " + relative)
            result.append(item)
            continue
        if relative == GSTREAMER_VERSION + "/GStreamer" and kind == 6:
            result.append({"path": relative, "target": GSTREAMER_ROOT, "type": kind, "policy": "default"})
            continue
        if relative in SPARKLE_TARGETS and kind == (6 if relative.endswith("/Sparkle") else 2):
            result.append({"path": relative, "target": SPARKLE_TARGETS[relative], "type": kind, "policy": "default"})
            continue
        if relative == FILE_PANEL_EXECUTABLE and kind == 2:
            result.append({"path": relative, "target": FILE_PANEL_BUNDLE, "type": kind, "policy": "default"})
            continue
        if relative in QUICKLOOK_TARGETS and kind == 2:
            result.append({"path": relative, "target": QUICKLOOK_TARGETS[relative], "type": kind, "policy": "quicklook"})
            continue
        if kind == 2 and relative in GSTREAMER_EXECUTABLES:
            policy = "default"
        elif kind == 2 and relative in EXECUTABLES:
            policy = EXECUTABLES[relative]
        elif kind in (6, 8) and any(relative.startswith(root) for root in LIBRARY_ROOTS):
            policy = "default"
        else:
            raise RuntimeError("Unreviewed native code: " + relative)
        result.append({"path": relative, "type": kind, "policy": policy})
    found = {item["path"] for item in result}
    required = {name for name in EXECUTABLES if not (fex_only and name.startswith(WINE_ROOT + "/"))}
    if not required.issubset(found):
        raise RuntimeError("Required native executables are missing: " + ", ".join(sorted(required - found)))
    if has_fex:
        required = set(FEX_EXECUTABLES) | {wine_fex.ROOT + "/" + name for name in wine_fex.SIGNED_MODULES.values()}
        if not required.issubset(found):
            raise RuntimeError("Incomplete FEX native inventory: " + ", ".join(sorted(required - found)))
        wine_fex.verify_dependencies(app, result)
    if (app / SPARKLE_ROOT).exists() and not set(SPARKLE_TARGETS).issubset(found):
        raise RuntimeError("Incomplete Sparkle framework or helper inventory")
    if (app / GSTREAMER_ROOT).exists():
        expected = GSTREAMER_EXECUTABLES | {GSTREAMER_VERSION + "/GStreamer"}
        if not expected.issubset(found):
            raise RuntimeError("Incomplete GStreamer framework or helper inventory")
    # All libraries/bundles first; standalone executables last. The App's main
    # executable is signed as part of the final outer bundle, not separately.
    return sorted(result, key=lambda item: (
        3 if item.get("target") in (SPARKLE_ROOT, GSTREAMER_ROOT) else 2 if "target" in item else int(item["type"] == 2), item["path"]))


def digest(path):
    return swcli_runtime.file_hash(path)


def verify_payload(app):
    contents = app / "Contents"
    fex_only = wine_runtime.is_fex_only(contents)
    wine_runtime.verify_app(contents, wine_runtime.identity(contents, "fex" if fex_only else "rosetta"))
    manifest = plistlib.loads((contents / "Resources/BuildManifest.plist").read_bytes())
    glu = contents / "Resources/managed/glu32.dll"
    if "MesaGLUDLLSHA256" in manifest or glu.exists() or glu.is_symlink():
        source = contents / "Resources/licenses/MesaGLU/glu-9.0.3.tar.xz"
        if (glu.is_symlink() or wine_runtime.pe_machine(glu) != 0x8664
                or digest(glu) != manifest.get("MesaGLUDLLSHA256")
                or source.is_symlink()
                or digest(source) != "bd43fe12f374b1192eb15fe20e45ff456b9bc26ab57f0eee919f96ca0f8a330f"):
            raise RuntimeError("Mesa GLU payload or corresponding source does not match the build manifest")
    swcli_runtime.read_manifest(contents / "Resources/SWCLI")
    wine_fex.verify_payload(app)
    if (app / SPARKLE_ROOT).exists():
        import base64
        info = plistlib.loads((contents / "Info.plist").read_bytes())
        try:
            channel.check_feed(info)
            if channel.channel(info) == "rosetta" and wine_fex.bundled(app):
                raise ValueError("Unexpected second runtime")
        except ValueError as error:
            raise RuntimeError("Invalid distribution update channel") from error
        try:
            key = base64.b64decode(info.get("SUPublicEDKey", ""), validate=True)
        except ValueError:
            key = b''
        if len(key) != 32:
            raise RuntimeError("Distribution requires the reviewed Sparkle feed and a valid EdDSA public key")
        if info.get('SUAllowsAutomaticUpdates') is not False:
            raise RuntimeError("Unattended update installation is not allowed for the Wine runtime")


def refresh_signed_hashes(app):
    path = app / "Contents/Resources/BuildManifest.plist"
    values = plistlib.loads(path.read_bytes())
    for key in (() if wine_runtime.is_fex_only(app / "Contents") else SIGNED_MODULES):
        if key not in values:
            raise RuntimeError("Missing signed module identity: " + key)
        relative = wine_runtime.MODULES[key].format(**values)
        values[key] = digest(app / WINE_ALIAS / relative)
    # Everything else, including PE/Mono/source digests, remains unchanged.
    path.write_bytes(plistlib.dumps(values, sort_keys=False))
    wine_fex.refresh_signed_hashes(app)


def stage_single_runtime(app, variant):
    if variant not in ("rosetta", "fex"):
        raise ValueError("Expected a single Wine runtime")
    inventory(app)
    contents = app / "Contents"
    if not wine_fex.bundled(app) or wine_runtime.is_fex_only(contents):
        raise RuntimeError("Single-runtime staging requires an unmodified dual-runtime bundle")
    if (contents / "_CodeSignature").exists() or (app / wine_fex.ROOT / wine_fex.PROFILE).exists():
        raise RuntimeError("Single-runtime staging requires an unsigned bundle")
    verify_payload(app)
    if variant == "rosetta":
        shutil.rmtree(app / wine_fex.ROOT)
        path = wine_fex.manifest_for(app)
        manifest = plistlib.loads(path.read_bytes())
        path.write_bytes(plistlib.dumps({k: v for k, v in manifest.items() if not k.startswith("FEX")}))
    else:
        values = wine_runtime.identity(contents)
        shared = contents / "Resources/ManagedCOM"
        shared.mkdir()
        for key, name in wine_runtime.MANAGED_COM_FILES.items():
            shutil.copyfile(wine_runtime.managed_com_file(contents, values, key), shared / name)
        (app / WINE_ALIAS).unlink()
        shutil.rmtree(app / WINE_ROOT)
    info_path = contents / "Info.plist"
    info = plistlib.loads(info_path.read_bytes())
    info["MacSWWineVariant"] = variant
    if variant == "fex":
        info["LSMinimumSystemVersion"] = "27.0"
    info["SUFeedURL"] = channel.BASE + channel.feed(info)
    info["SUEnableAutomaticChecks"] = False
    info["SUAllowsAutomaticUpdates"] = False
    info_path.write_bytes(plistlib.dumps(info))
    inventory(app)
    verify_payload(app)


def codesign_context(arguments):
    """Public bundle-relative target only, never argv or a credential path."""
    args = list(map(str, arguments))
    if not args or args[0] != "/usr/bin/codesign":
        return {"stage": "command", "target": "<unknown>"}
    stage = ("sign" if "--sign" in args else "verify" if "--verify" in args
             else "entitlements" if "--entitlements" in args else "details")
    target = Path(args[-1])
    if "Contents" in target.parts:
        relative = Path(*target.parts[target.parts.index("Contents"):]).as_posix()
        label = relative if re.fullmatch(r"[A-Za-z0-9._+ /-]{1,512}", relative) else "<bundle-code>"
    else:
        label = "<outer-app>" if target.suffix == ".app" else "<code-target>"
    return {"stage": stage, "target": label}


def codesign_errors(stderr):
    # Output fixed classifications, not raw messages which could contain
    # credential-looking data. Unrecognized errors remain explicit gaps.
    text = (stderr.decode(errors="replace") if isinstance(stderr, bytes) else (stderr or "")).lower()
    patterns = {
        "identity-not-found": ("no identity found",),
        "keychain-item-not-found": ("specified item could not be found in the keychain",),
        "identity-not-usable": ("this identity cannot be used for signing code",),
        "keychain-internal-error": ("errsecinternalcomponent",),
        "keychain-interaction-denied": ("user interaction is not allowed",),
        "certificate-chain-untrusted": ("unable to build chain to self-signed root", "cssmerr_tp_not_trusted"),
        "certificate-expired": ("cssmerr_tp_cert_expired", "certificate has expired"),
        "timestamp-unavailable": ("timestamp service is not available",),
        "bundle-extended-attributes": ("resource fork, finder information, or similar detritus not allowed",),
        "bundle-format": ("bundle format unrecognized",),
        "unsigned-code": ("code object is not signed at all",),
        "signature-invalid": ("invalid signature", "code or signature modified"),
    }
    return [label for label, messages in patterns.items() if any(message in text for message in messages)] or ["unclassified"]


def command(arguments):
    context = codesign_context(arguments)
    try:
        result = subprocess.run(list(map(str, arguments)), capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"event": "macsw.codesign-failure", **context,
                          "exception_type": type(error).__name__}), flush=True)
        raise RuntimeError("Distribution command failed during " + context["stage"]
                           + ": " + type(error).__name__) from None
    if result.returncode:
        print(json.dumps({"event": "macsw.codesign-failure", **context,
                          "exit_code": result.returncode,
                          "errors": codesign_errors(getattr(result, "stderr", b""))}), flush=True)
        raise RuntimeError("Distribution command failed during " + context["stage"]
                           + " (exit " + str(result.returncode) + ")")
    return result.stdout + result.stderr


def validate_details(details, team):
    text = details.decode(errors="replace")
    if ("TeamIdentifier=" + team + "\n" not in text
            or not re.search(r"^Authority=Developer ID Application:", text, re.M)
            or not re.search(r"^Timestamp=.+$", text, re.M)
            or not re.search(r"^CodeDirectory .*flags=.*\bruntime\b", text, re.M)):
        raise RuntimeError("Developer ID / Team / timestamp / hardened runtime check failed")


def verify_signature(path, policy, team, *, outer=False, expected=None):
    command(["/usr/bin/codesign", "--verify", "--strict", *(["--deep"] if outer else []), path])
    validate_details(command(["/usr/bin/codesign", "-dvvv", path]), team)
    output = command(["/usr/bin/codesign", "-d", "--entitlements", ":-", path])
    start = output.find(b"<?xml")
    end = output.find(b"</plist>", start)
    actual = plistlib.loads(output[start:end + 8]) if start >= 0 and end >= 0 else {}
    expected = ENTITLEMENTS[policy] if expected is None else expected
    if actual != expected:
        raise RuntimeError("Unexpected entitlements: " + str(path))


def verify(app, team):
    entries = inventory(app)
    verify_payload(app)
    for item in entries:
        policy = item["policy"]
        target = app / item.get("target", item["path"])
        if policy == "fex-loader":
            rights, fingerprints = wine_fex.distribution_profile(app / wine_fex.ROOT / wine_fex.PROFILE, team)
            requirement = " or ".join(f'certificate leaf = H"{value}"' for value in sorted(fingerprints))
            command(["/usr/bin/codesign", "--verify", "-R=" + requirement, target])
            verify_signature(target, policy, team, expected={**ENTITLEMENTS["wine"], **rights})
        elif policy != "app":
            verify_signature(target, policy, team)
    verify_signature(app, "app", team, outer=True)
    return entries


def sign(app, identity, team, keychain, entitlement_dir, *, identity_sha1=None, fex_profile=None):
    if not re.fullmatch(r"[A-Z0-9]{10}", team):
        raise RuntimeError("Invalid Developer Team ID")
    if not identity.startswith("Developer ID Application:"):
        raise RuntimeError("Direct Distribution requires a Developer ID Application identity")
    if identity_sha1 is not None and not re.fullmatch(r"[A-Fa-f0-9]{40}", identity_sha1):
        raise RuntimeError("Invalid resolved signing certificate fingerprint")
    entries = inventory(app)
    verify_payload(app)  # Verify pre-signing provenance before changing hashes.
    for policy, expected in ENTITLEMENTS.items():
        if plistlib.loads((entitlement_dir / (policy + ".plist")).read_bytes()) != expected:
            raise RuntimeError("Signing policy plist differs from reviewed entitlements")
    with tempfile.TemporaryDirectory(prefix="macsw-signing-") as temporary:
        fex_entitlements = None
        if wine_fex.bundled(app):
            embedded = app / wine_fex.ROOT / wine_fex.PROFILE
            if fex_profile is None or embedded.exists() or embedded.is_symlink():
                raise RuntimeError("FEX signing requires a separate Developer ID loader profile")
            rights, fingerprints = wine_fex.distribution_profile(fex_profile, team)
            if identity_sha1 is None or identity_sha1.lower() not in fingerprints:
                raise RuntimeError("The selected Developer ID identity does not match the FEX profile")
            fex_entitlements = Path(temporary) / "fex-loader.plist"
            fex_entitlements.write_bytes(plistlib.dumps({**ENTITLEMENTS["wine"], **rights}))
            shutil.copyfile(fex_profile, embedded)
        sign_entries(app, entries, identity_sha1 or identity, team, keychain, entitlement_dir, fex_entitlements)
    return entries


def sign_entries(app, entries, identity, team, keychain, entitlement_dir, fex_entitlements):
    def sign_one(target, policy):
        print(json.dumps({"event": "macsw.signing-target", "policy": policy,
                          "target": target.relative_to(app).as_posix() if target != app else "<outer-app>"}), flush=True)
        entitlements = fex_entitlements if policy == "fex-loader" else entitlement_dir / (policy + ".plist")
        der = ["--generate-entitlement-der"] if policy == "fex-loader" else []
        command(["/usr/bin/codesign", "--force", "--sign", identity, "--keychain", keychain,
                 "--options", "runtime", "--timestamp", *der, "--entitlements", entitlements, target])
        print("signed " + str(target.relative_to(app)) if target != app else "signed outer App", flush=True)
    for item in entries:
        if item["policy"] != "app":
            sign_one(app / item.get("target", item["path"]), item["policy"])
    refresh_signed_hashes(app)
    verify_payload(app)
    sign_one(app, "app")
    verify(app, team)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("inventory", "check-payload", "stage-fex-only", "stage-rosetta-only", "sign", "verify"))
    parser.add_argument("--app", required=True, type=Path)
    parser.add_argument("--team")
    parser.add_argument("--identity")
    parser.add_argument("--keychain", type=Path)
    parser.add_argument("--identity-sha1")
    parser.add_argument("--fex-profile", type=Path)
    args = parser.parse_args()
    if args.operation == "inventory":
        print(json.dumps(inventory(args.app), indent=2))
    elif args.operation == "check-payload":
        inventory(args.app)
        verify_payload(args.app)
    elif args.operation in ("stage-fex-only", "stage-rosetta-only"):
        stage_single_runtime(args.app, args.operation.split("-")[1])
    elif not args.team:
        parser.error("--team is required")
    elif args.operation == "verify":
        verify(args.app, args.team)
    elif not args.identity or not args.keychain:
        parser.error("sign requires --identity and --keychain")
    else:
        sign(args.app, args.identity, args.team, args.keychain, PROJECT / "resources/signing",
             identity_sha1=args.identity_sha1, fex_profile=args.fex_profile)


if __name__ == "__main__":
    main()
