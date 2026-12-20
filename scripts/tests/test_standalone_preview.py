"""Isolated distribution must never silently fall back to another Wine engine."""
import base64
import importlib.util
from pathlib import Path
import plistlib
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts/ci' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


preview = load('standalone-preview')
feed = load('update-feed')
channel = preview.channels


class StandaloneTests(unittest.TestCase):
    def test_archive_and_channel_must_match(self):
        for engine, other in [('fex', 'rosetta'), ('rosetta', 'fex')]:
            with self.subTest(engine=engine), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                info = dict(CFBundleShortVersionString='0.3.3', CFBundleVersion='5',
                            LSMinimumSystemVersion='27.0' if engine == 'fex' else '15.0',
                            MacSWWineVariant=engine, SUFeedURL=channel.BASE + f'appcast-{engine}.xml')
                archive = root / f'MacSW-0.3.3-{engine}-macOS-signed.zip'
                with zipfile.ZipFile(archive, 'w') as z:
                    z.writestr('MacSW.app/Contents/Info.plist', plistlib.dumps(info))
                digest = preview.sign_app.digest(archive)
                (root / (archive.name + '.sha256')).write_text(digest + '  ' + archive.name)
                signature = base64.b64encode(bytes(64)).decode()
                data = feed.create_feed(info, archive.name, archive.stat().st_size, signature, 'Notes')
                xml = root / channel.feed(info)
                xml.write_bytes(data)
                self.assertEqual(preview.validate(root, engine)[1], digest)
                with self.assertRaises(RuntimeError):
                    preview.validate(root, other)
                with self.assertRaises(ValueError):
                    channel.check_feed(dict(info, SUFeedURL=channel.BASE + 'appcast.xml'))
                with self.assertRaises(ValueError):
                    feed.create_feed(info, archive.name.replace(engine, other), 1, signature, 'Notes')
                xml.write_bytes(data.replace(archive.name.encode(), b'wrong.zip'))
                with self.assertRaises(RuntimeError):
                    preview.validate(root, engine)

    def test_guarded_preview_only(self):
        workflow = (ROOT / '.github/workflows/sign-app.yml').read_text()
        self.assertIn('!inputs.standalone_preview &&', workflow.split('  accept-candidate:')[1])
        self.assertIn('test "$(sw_vers -productVersion | cut -d. -f1)" = 27', workflow)
        self.assertIn('inputs.preview_only && !inputs.dock_preview_only && !inputs.recover_tag && !inputs.skip_runtime_check', workflow)
        self.assertIn('MACSW_CI_REPAIR_FEX', workflow)
        swaps = [line.split()[-1] for line in workflow.splitlines() if 'standalone-preview.py ' in line]
        self.assertEqual(swaps, ['prepare', 'fex', 'rosetta', 'fex'])
