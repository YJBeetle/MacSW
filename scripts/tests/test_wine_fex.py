"""Bundled FEX build identity and signing guards without release credentials."""
import datetime
import hashlib
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "scripts"))
import sign_app
import wine_fex


class FEXPackagingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = Path(temporary.name) / "MacSW.app"
        self.runtime = self.app / wine_fex.ROOT
        self.manifest = wine_fex.manifest_for(self.app)

    def test_fex_stages_verified_guest_mono_from_the_dual_bundle(self):
        values = {"MonoVersion": wine_fex.MONO_VERSION}
        for key, (shared, _) in wine_fex.FEX_MONO_OVERLAYS.items():
            relative = wine_fex.MODULES[key]
            src = self.put(self.app / "Contents/Resources/Wine" / relative, shared.encode())
            self.put(self.runtime / relative, b"stock")
            values[shared] = wine_fex.digest(src)
        wine_fex.stage_guest_mono(self.app, values)
        for key, (shared, _) in wine_fex.FEX_MONO_OVERLAYS.items():
            self.assertEqual(wine_fex.digest(self.runtime / wine_fex.MODULES[key]), values[shared])
        src.write_bytes(b"stale")
        with self.assertRaisesRegex(RuntimeError, "shared Mono"):
            wine_fex.stage_guest_mono(self.app, values)

    def test_nested_packaging_applies_git_and_unified_patches_in_order(self):
        root = self.app.parent / "checkout"
        source = root / "build/app/.package/test/source"
        patches = root / "patches/wine-crossover"
        source.mkdir(parents=True)
        patches.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / "scripts").mkdir()
        (root / "scripts/wine_patches.py").write_bytes((PROJECT / "scripts/wine_patches.py").read_bytes())
        (patches / "series.tsv").write_text("both\t0023.patch\tuser32\nfex\t0025.patch\tuser32\n")
        target = source / "dlls/user32/file"
        target.parent.mkdir(parents=True)
        target.write_text("original\n")
        (patches / "0023.patch").write_text(
            "diff --git a/dlls/user32/file b/dlls/user32/file\n--- a/dlls/user32/file\n+++ b/dlls/user32/file\n@@ -1 +1 @@\n-original\n+first\n")
        (patches / "0025.patch").write_text(
            "--- a/dlls/user32/file\n+++ b/dlls/user32/file\n@@ -1 +1 @@\n-first\n+second\n")
        script = (PROJECT / "scripts/experiments/wine-arm64/build-runtime.sh").read_text()
        patch_stage = script.split('tar -xf "$archive"', 1)[1].split("\n", 1)[1].split('cd "$work/build"', 1)[0]
        subprocess.run(["/bin/bash", "-euc", 'root="$1"; work="$2"\n' + patch_stage,
                        "patch-stage", str(root), str(source.parent)], check=True)
        self.assertEqual(target.read_text(), "second\n")
        self.assertFalse((root / "dlls/user32/file").exists())

    def put(self, path, contents):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        return path

    def mach(self, kind, cpu=0x0100000c):
        return struct.pack("<8I", 0xfeedfacf, cpu, 0, kind, 0, 0, 0, 0)

    def test_inventory_accepts_only_reviewed_arm64_entry_points(self):
        for relative in sign_app.EXECUTABLES:
            self.put(self.app / relative, self.mach(2))
        (self.app / sign_app.WINE_ALIAS).parent.mkdir()
        (self.app / sign_app.WINE_ALIAS).symlink_to("../Resources/Wine")
        for relative in wine_fex.SIGNED_MODULES.values():
            self.put(self.runtime / relative, self.mach(2 if relative in wine_fex.EXECUTABLES else 6))

        with patch.object(wine_fex, "verify_dependencies") as dependencies:
            entries = sign_app.inventory(self.app)
            dependencies.assert_called_once()
        loader = next(item for item in entries if item["policy"] == "fex-loader")
        self.assertEqual(loader["target"], f"{wine_fex.ROOT}/{wine_fex.LOADER}")
        self.assertEqual(len([item for item in entries if item["policy"] == "fex-loader"]), 1)
        self.put(self.runtime / "bin/wine", self.mach(2, cpu=0x01000007))
        with self.assertRaisesRegex(RuntimeError, "thin ARM64"):
            sign_app.inventory(self.app)
        self.put(self.runtime / "bin/wine", self.mach(2))
        self.put(self.runtime / "bin/unknown", self.mach(2))
        with self.assertRaisesRegex(RuntimeError, "Unreviewed native FEX"):
            sign_app.inventory(self.app)

    def test_manifest_requires_matching_tree_and_pe_modules(self):
        self.put(self.manifest, plistlib.dumps({"WineVersion": "11.23", "FEXVersion": "11.23"}))
        with self.assertRaisesRegex(RuntimeError, "no bundled runtime"):
            wine_fex.verify_payload(self.app)

        source = self.app / wine_fex.SOURCE_NOTICE
        license_file = self.app / wine_fex.LICENSE
        self.put(source, b"source")
        self.put(license_file, b"license")
        self.put(self.runtime / wine_fex.LOADER / "Contents/Info.plist", plistlib.dumps({
            "CFBundleIdentifier": "org.winehq.wine", "CFBundleExecutable": "wine",
            "CFBundleName": "Wine", "LSUIElement": "1"}))
        icon = self.put(self.app / "Contents/Resources" / wine_fex.LOADER_ICON, b"MacSW icon")
        wine_fex.brand_loader(self.runtime, icon)
        info = wine_fex.runtime_info(self.runtime)
        self.assertEqual(info, {
            "CFBundleIdentifier": wine_fex.LOADER_ID, "CFBundleExecutable": "wine",
            "CFBundleName": "MacSW", "CFBundleDisplayName": "MacSW", "LSUIElement": "1",
            "CFBundleIconFile": wine_fex.LOADER_ICON,
        })
        modules = {}
        for key, relative in wine_fex.MODULES.items():
            data = b"test payload"
            if relative in wine_fex.PE_MACHINES:
                machine = wine_fex.PE_MACHINES[relative]
                data = b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\0\0" + struct.pack("<H", machine)
            path = self.put(self.runtime / relative, data)
            path.chmod(0o755)
            modules[key] = wine_fex.digest(path)
        msi = self.put(self.runtime / wine_fex.MONO / wine_fex.MONO_MSI, b"MSI")
        with patch.object(wine_fex, "FEX_LICENSE_SHA256", wine_fex.digest(license_file)), \
                patch.object(wine_fex, "MONO_MSI_SHA256", wine_fex.digest(msi)):
            self.put(self.manifest, plistlib.dumps(
                {"WineVersion": "11.23", **wine_fex.IDENTITY, **modules,
                 **{shared: modules[k] for k, (shared, _) in wine_fex.FEX_MONO_OVERLAYS.items()},
                 "FEXPatchSHA256": wine_fex.patch_digest()}))
            wine_fex.verify_payload(self.app)
            loader = self.runtime / wine_fex.LOADER_BIN
            loader.write_bytes(b"signed")
            with self.assertRaisesRegex(RuntimeError, "identity mismatch"):
                wine_fex.verify_payload(self.app)
            wine_fex.refresh_signed_hashes(self.app)
            wine_fex.verify_payload(self.app)
            self.put(self.runtime / wine_fex.PE / "libarm64ecfex.dll", b"invalid")
            wine_fex.refresh_signed_hashes(self.app)
            with self.assertRaisesRegex(RuntimeError, "identity mismatch"):
                wine_fex.verify_payload(self.app)

    def test_dependencies_reject_host_and_escape_paths(self):
        path = self.put(self.runtime / "bin/wine", self.mach(2))
        entries = [{"path": path.relative_to(self.app).as_posix()}]
        for dep in ("/opt/homebrew/lib/libfreetype.dylib", "@loader_path/../../Wine/lib/x.dylib"):
            output = f"{path.resolve()}:\n\t{dep} (compatibility version 1)\n"
            with self.subTest(dep=dep), patch.object(wine_fex.subprocess, "run",
                                                      return_value=SimpleNamespace(stdout=output)):
                with self.assertRaisesRegex(RuntimeError, "FEX native dependency"):
                    wine_fex.verify_dependencies(self.app, entries)


    def test_dependencies_reject_external_runpaths(self):
        path = self.put(self.runtime / "bin/wine", self.mach(2))
        entries = [{"path": path.relative_to(self.app).as_posix()}]
        listing = f"{path.resolve()}:\n\t/usr/lib/libSystem.B.dylib (compatibility version 1)\n"
        commands = "Load command 1\n          cmd LC_RPATH\n      cmdsize 40\n         path /opt/homebrew/lib (offset 12)\n"
        with patch.object(wine_fex.subprocess, "run", side_effect=[
            SimpleNamespace(stdout=listing), SimpleNamespace(stdout=commands),
        ]):
            with self.assertRaisesRegex(RuntimeError, "Unreviewed dyld"):
                wine_fex.verify_dependencies(self.app, entries)


class FEXProvisioningTests(unittest.TestCase):
    team = "ABCDEFGHIJ"
    certificate = b"fixture only"
    header = (b'SMIME: level=0.2; type=signedData; nsigners=1;\n'
              b'        signer0.id="Mac OS X Provisioning Profile Signing"; signer0.status=GoodSignature;\n')

    def fixture(self, **changes):
        profile = {
            "Platform": ["OSX"],
            "ProvisionsAllDevices": True,
            "ExpirationDate": datetime.datetime(2099, 1, 1),
            "DeveloperCertificates": [self.certificate],
            "Entitlements": {wine_fex.CAPABILITY: True, wine_fex.TEAM: self.team,
                             wine_fex.APP: self.team + "." + wine_fex.LOADER_ID},
        }
        return plistlib.dumps({**profile, **changes})

    def test_requires_apple_cms_signer_and_distribution_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "loader.provisionprofile"
            path.touch()
            for header, xml, accepted in [
                (self.header, self.fixture(), True),
                (self.header.replace(b"GoodSignature", b"DigestMismatch"), self.fixture(), False),
                (self.header.replace(b"Mac OS X Provisioning Profile Signing", b"Some Other Signer"),
                 self.fixture(), False),
                (self.header, self.fixture(ProvisionedDevices=["fixture-device"]), False),
                (self.header, self.fixture(ExpirationDate=datetime.datetime(2005, 1, 1)), False),
            ]:
                with self.subTest(accepted=accepted), patch.object(wine_fex.subprocess, "run",
                        return_value=SimpleNamespace(returncode=0, stdout=header + xml)):
                    if accepted:
                        rights, fingerprints = wine_fex.distribution_profile(path, self.team)
                        self.assertIs(rights[wine_fex.CAPABILITY], True)
                        self.assertEqual(fingerprints, {hashlib.sha1(self.certificate).hexdigest()})
                    else:
                        with self.assertRaises(RuntimeError):
                            wine_fex.distribution_profile(path, self.team)

    def test_wrong_signing_identity_is_rejected_before_signing(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "MacSW.app"
            runtime = app / wine_fex.ROOT
            runtime.mkdir(parents=True)
            with patch.object(sign_app, "inventory"), patch.object(sign_app, "verify_payload"), \
                    patch.object(wine_fex, "distribution_profile", return_value=({}, {"a" * 40})), \
                    patch.object(sign_app, "command") as command:
                with self.assertRaisesRegex(RuntimeError, "does not match"):
                    sign_app.sign(app, "Developer ID Application: Fixture", self.team, Path("keychain"),
                                  PROJECT / "resources/signing", identity_sha1="b" * 40,
                                  fex_profile=Path("fixture"))
                command.assert_not_called()
                self.assertFalse((runtime / wine_fex.PROFILE).exists())


if __name__ == "__main__":
    unittest.main()
