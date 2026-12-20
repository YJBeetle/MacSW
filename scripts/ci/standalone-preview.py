"""Check two notarized archives, then swap complete Apps inside one isolated CI root."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import distribution_channel as channels
import sign_app


def validate(directory, variant):
    archive, = directory.glob('MacSW-*-macOS-signed.zip')
    with zipfile.ZipFile(archive) as bundle:
        info = plistlib.loads(bundle.read('MacSW.app/Contents/Info.plist'))
    channels.check_feed(info)
    if channels.channel(info) != variant or archive.name != channels.archive(info):
        raise RuntimeError("Unexpected standalone runtime")
    digest = sign_app.digest(archive)
    if (directory / (archive.name + '.sha256')).read_text().split() != [digest, archive.name]:
        raise RuntimeError("Standalone ZIP digest mismatch")
    item = ET.parse(directory / channels.feed(info)).find('channel/item')
    enclosure = item.find('enclosure')
    version = info['CFBundleShortVersionString']
    if (enclosure.get('url') != channels.BASE.replace('latest/download/', f'download/v{version}/') + archive.name
            or enclosure.get('length') != str(archive.stat().st_size)
            or item.findtext('{*}version') != info['CFBundleVersion']
            or item.findtext('{*}minimumSystemVersion') != info['LSMinimumSystemVersion']):
        raise RuntimeError("Standalone Sparkle feed mismatch")
    return archive, digest, info, enclosure.attrib['{http://www.andymatuschak.org/xml-namespaces/sparkle}edSignature']


def run(*args):
    subprocess.run(args, check=True)


def prepare(temp, root, app, team):
    if subprocess.check_output(['uname', '-m']).strip() != b'arm64' or (
            subprocess.check_output(['sw_vers', '-productVersion']).split(b'.')[0] != b'27'):
        raise RuntimeError("Standalone migration requires Apple silicon and macOS 27")
    result = {}
    for variant, folder in [('rosetta', 'macsw-signed-runtime-input'), ('fex', 'macsw-fex-input')]:
        archive, digest, info, signature = validate(temp / folder, variant)
        public = info['SUPublicEDKey']
        if public != (Path(__file__).resolve().parents[2] / 'config/sparkle-public-key.txt').read_text().strip():
            raise RuntimeError("Unexpected Sparkle public key")
        run('swift', Path(__file__).with_name('verify-update.swift'), archive, public, signature)
        if variant == 'rosetta':
            original = info
            target = app
        else:
            for key in ('CFBundleIdentifier', 'CFBundleVersion', 'CFBundleShortVersionString'):
                if original[key] != info[key]:
                    raise RuntimeError("Unmatched standalone release pair")
            slot = root / 'fex'
            slot.mkdir()
            run('ditto', '-x', '-k', archive, slot)
            target = slot / 'MacSW.app'
        if plistlib.loads((target / 'Contents/Info.plist').read_bytes()) != info:
            raise RuntimeError("Extracted App metadata mismatch")
        sign_app.verify(target, team)
        run('xcrun', 'stapler', 'validate', target)
        result[variant] = digest
    (root / 'rosetta').mkdir()
    (root / 'evidence').mkdir(exist_ok=True)
    (root / 'evidence/standalone-archives.json').write_text(json.dumps(result))


def swap(root, app, variant, team):
    current = 'rosetta' if variant == 'fex' else 'fex'
    incoming = root / variant / 'MacSW.app'
    parked = root / current / 'MacSW.app'
    if parked.exists() or parked.is_symlink():
        raise RuntimeError('Refusing to replace an occupied standby slot')
    for path, expected in [(app, current), (incoming, variant)]:
        if path.resolve() != path or channels.channel(plistlib.loads(
                (path / 'Contents/Info.plist').read_bytes())) != expected:
            raise RuntimeError('Unexpected active or standby App')
        sign_app.verify(path, team)
    prefix = root / 'app-support/bottle'
    sign_app.wine_runtime.require_idle(prefix)
    sample, = prefix.glob('drive_c/users/Public/Documents/SOLIDWORKS/SOLIDWORKS */samples/learn/Paper Airplane.SLDPRT')
    proof = root / 'evidence/standalone-sample.sha256'
    digest = sign_app.digest(sample)
    if proof.exists() and proof.read_text() != digest:
        raise RuntimeError('Migration changed the sample part')
    proof.write_text(digest)
    app.rename(parked)
    try:
        incoming.rename(app)
    except OSError:
        parked.rename(app)
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'rosetta', 'fex'])
    action = parser.parse_args().action
    temp = Path(os.environ['RUNNER_TEMP']).resolve()
    root = temp / 'MacSW-runtime'
    app = root / 'MacSW.app'
    if (os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('MACSW_STANDALONE_PREVIEW') != 'true'
            or os.environ['MACSW_CI_APP'] != str(app) or app.resolve() != app):
        raise RuntimeError('Standalone previews require the isolated CI App')
    team = os.environ['SIGNING_TEAM_ID']
    if action == 'prepare':
        prepare(temp, root, app, team)
    else:
        swap(root, app, action, team)
