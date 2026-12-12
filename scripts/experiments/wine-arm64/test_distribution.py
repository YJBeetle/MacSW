"""No Keychain or Apple service access is needed."""
import datetime
from pathlib import Path
import plistlib
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import distribution as dist
import lab


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.team = "A123456789"
        self.profile = {
            "Platform": ["OSX"], "ProvisionsAllDevices": True,
            "ExpirationDate": datetime.datetime.max,
            "Entitlements": {dist.TEAM: self.team, dist.APP: self.team + "." + lab.LOADER_ID,
                             lab.CAPABILITY: True, "unrelated": True},
        }

    def test_exact_loader_only(self):
        self.assertEqual(dist.loader_entitlements(self.profile, self.team), {
            dist.TEAM: self.team, dist.APP: self.team + "." + lab.LOADER_ID,
            lab.CAPABILITY: True, dist.FOREIGN_LIBS: True,
            "com.apple.security.cs.allow-unsigned-executable-memory": True,
        })
        for rights in dist.sign_app.ENTITLEMENTS.values():
            self.assertNotIn(dist.FOREIGN_LIBS, rights)
            self.assertNotIn(lab.CAPABILITY, rights)

    def test_wrong_profile(self):
        for delta in ({"ProvisionedDevices": ["dev"]}, {"ProvisionsAllDevices": False},
                      {"ExpirationDate": datetime.datetime.min}, {"Platform": ["iOS"]}):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                dist.loader_entitlements({**self.profile, **delta}, self.team)
        for key, val in ((dist.TEAM, "BADTEAM123"), (dist.APP, self.team + ".*"),
                         (lab.CAPABILITY, False), ("com.apple.security.get-task-allow", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                rights = {**self.profile["Entitlements"], key: val}
                dist.loader_entitlements({**self.profile, "Entitlements": rights}, self.team)

    def test_identity_selection(self):
        profile = {"DeveloperCertificates": [b"test"]}
        fingerprint = dist.hashlib.sha1(b"test").hexdigest().upper()
        with patch.object(lab, "run") as run:
            run.return_value.stdout = fingerprint + ' "Apple Development: Test"'
            with self.assertRaises(ValueError):
                dist.identity_for(profile, fingerprint)
            run.return_value.stdout = fingerprint + ' "Developer ID Application: Test"'
            self.assertEqual(dist.identity_for(profile, None), fingerprint)
            with self.assertRaises(ValueError):
                dist.identity_for(profile, "F" * 40)


class InventoryTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.app = Path(root.name) / lab.APP_NAME
        for path in dist.EXECUTABLES:
            self.binary(path, 2)
        for name in ("ntdll.so", "winemac.so", "win32u.so"):
            self.binary(dist.UNIX / name, 8)
        for bundle, ident, name in ((self.app, dist.APP_ID, "MacSWWineARM64Lab"),
                                    (self.app / dist.LOADER, lab.LOADER_ID, "wine")):
            (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps(
                {"CFBundleIdentifier": ident, "CFBundleExecutable": name}))

    def binary(self, path, kind, cpu=0x0100000C):
        target = self.app / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(struct.pack("<IIII", 0xFEEDFACF, cpu, 0, kind))

    def test_known_and_unknown(self):
        self.assertEqual(len(dist.inventory(self.app)), 3)
        self.binary(dist.UNIX / "extra.so", 2)
        with self.assertRaises(ValueError):
            dist.inventory(self.app)

    def test_missing_library(self):
        (self.app / dist.UNIX / "ntdll.so").unlink()
        with self.assertRaises(ValueError):
            dist.inventory(self.app)

    def test_archive_does_not_include_clone_or_other_files(self):
        plist = self.app / "Contents/Info.plist"
        info = plistlib.loads(plist.read_bytes())
        info.update(CFBundleVersion="1", CFBundleShortVersionString="11.23")
        plist.write_bytes(plistlib.dumps(info))
        with patch.object(dist, "process") as verify, patch.object(dist.lab, "run") as copy, \
                patch.object(dist.tempfile, "mkdtemp", return_value=str(self.app.parent / "out")):
            dist.archive(self.app, "A123456789")
        verify.assert_called_once_with(self.app, "A123456789")
        work = self.app.parent / "out"
        target = work / "Lab.xcarchive/Products/Applications" / self.app.name
        copy.assert_called_once_with("/bin/cp", "-cRP", self.app, target)
        for mode in ("export", "upload"):
            config = plistlib.loads((work / (mode + ".plist")).read_bytes())
            self.assertEqual(config["method"], "developer-id")
            self.assertEqual(config["destination"], mode)
        metadata = plistlib.loads((work / "Lab.xcarchive/Info.plist").read_bytes())
        self.assertEqual(metadata["ApplicationProperties"]["CFBundleIdentifier"], dist.APP_ID)

    def test_external_link(self):
        (self.app / "escape").symlink_to("..")
        with self.assertRaises(ValueError):
            dist.inventory(self.app)

    def test_wrong_architecture(self):
        self.binary(dist.WINE / "bin/wine", 2, 0x01000007)
        with self.assertRaises(ValueError):
            dist.inventory(self.app)

    def test_wrong_bundle(self):
        (self.app / dist.LOADER / "Contents/Info.plist").write_bytes(plistlib.dumps({}))
        with self.assertRaises(ValueError):
            dist.inventory(self.app)
