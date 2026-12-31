"""Publish original signed, notarized and bootstrap-verified CI assets.

Tagged candidates bind both native profiles and their own immutable source
version; later master progress does not relabel them. Manual signing keeps the
original release-only source-drift guard. Never rebuild, re-sign or clobber.
"""
import argparse
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

PROJECT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('signing_input', PROJECT / 'scripts/ci/signing-input.py')
signing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(signing)
import distribution_channel as channels
from ci import preview_recovery, split_policy
REPOSITORY = signing.REPOSITORY
ROOT = f'repos/{REPOSITORY}'
NAMESPACE = '{http://www.andymatuschak.org/xml-namespaces/sparkle}'
RELEASE_ONLY = {'.github/workflows/publish-release.yml', 'scripts/ci/publish-release.py',
                'scripts/tests/test_publish_release.py', 'docs/direct-distribution.md'}
PREVIEW_WORKFLOW = '.github/workflows/verify-preview.yml'
PREVIEW_TITLE = 'MacSW distribution verification preview'
PREVIEW_ARTIFACT = 'MacSW-verified-distribution-preview'
JSON_FILES = ('provenance.json', 'signing-inventory.json', 'notary-result.json', 'notary-log.json')


def run(args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def api(route, *, body=None, optional=False, method=None):
    args = ['gh', 'api', route]
    data = None
    if body is not None:
        args += ['--method', method or 'POST', '--input', '-']
        data = json.dumps(body).encode()
    result = subprocess.run(args, input=data, capture_output=True, timeout=90)
    if optional and result.returncode and b'(HTTP 404)' in result.stderr:
        return None
    if result.returncode:
        raise RuntimeError(f'GitHub request failed: {route}')
    return json.loads(result.stdout)


def collection(route, key):
    result = api(route + '?per_page=100')
    if result['total_count'] != len(result[key]):
        raise RuntimeError(f'Unexpected pagination: {route}')
    return result[key]


def digest(path):
    with path.open('rb') as stream:
        return stream_digest(stream)


def stream_digest(stream):
    value = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        value.update(chunk)
    return value.hexdigest()


def select_artifact(items, name, run_id, sha):
    matches = [item for item in items if item['name'] == name]
    if len(matches) != 1:
        raise RuntimeError(f'Exactly one {name} artifact is required')
    item = matches[0]
    if (item.get('expired') is not False or
            not re.fullmatch(r'sha256:[0-9a-f]{64}', item.get('digest') or '') or
            item.get('workflow_run', {}).get('id') != int(run_id) or
            item.get('workflow_run', {}).get('head_sha') != sha):
        raise RuntimeError('Untrusted, expired or unbound artifact')
    return item


def fetch_artifact(item, path):
    with path.open('xb') as output:
        run(['gh', 'api', f"{ROOT}/actions/artifacts/{item['id']}/zip"], stdout=output, timeout=900)
    if 'sha256:' + digest(path) != item['digest']:
        raise RuntimeError('Artifact service digest mismatch; nothing extracted')


def validate_signing_run(record, jobs, *, preview=False, split=False):
    core = False
    if split:
        if not preview or [j['conclusion'] for j in jobs if j['name'] == 'accept-candidate'] != ['skipped']:
            raise RuntimeError('A standalone pair requires manual preview verification')
        # The ordinary accept job only attests one ZIP. Verify the pair separately.
        jobs = [j for j in jobs if j['name'] != 'accept-candidate']
        if {j['name'] for j in jobs} != {'verify-source', 'sign-and-notarize',
                                          'verify-signed-bootstrap', 'verify-signed-dual-runtime'}:
            raise RuntimeError('Incomplete standalone signing jobs')
        dual, = [j for j in jobs if j['name'] == 'verify-signed-dual-runtime']
        core = any(x['name'] in INSTALL_STEPS and x['conclusion'] == 'skipped' for x in dual['steps'])
        if core and not split_policy.core_allowed(record['head_sha'], signing.policy, release_for_tag):
            raise RuntimeError('Full FEX installation checks required')
        for step in PAIR_STEPS:
            expected = 'skipped' if core and step in INSTALL_STEPS else 'success'
            if [x['conclusion'] for x in dual['steps'] if x['name'] == step] != [expected]:
                raise RuntimeError('Incomplete standalone check: ' + step)
    if preview:
        if (record.get('display_title') != PREVIEW_TITLE or record.get('event') != 'workflow_dispatch'
                or len(jobs) != (4 if split else 5) or any(j.get('conclusion') != 'success' for j in jobs)):
            raise RuntimeError('Incomplete signing preview jobs')
    elif record.get('display_title') == PREVIEW_TITLE:
        raise RuntimeError('Verification preview runs cannot publish a release')
    dual_jobs = [j for j in jobs if j.get('name') == 'verify-signed-dual-runtime']
    legacy_jobs = [j for j in jobs if j.get('name') != 'verify-signed-dual-runtime']
    if (record.get('path') != '.github/workflows/sign-app.yml' or
            record.get('head_branch') != 'master' or record.get('event') not in ('workflow_dispatch', 'workflow_run') or
            record.get('status') != 'completed' or record.get('conclusion') != 'success' or
            record.get('repository', {}).get('full_name') != REPOSITORY or
            record.get('head_repository', {}).get('full_name') != REPOSITORY or
            not re.fullmatch(r'[0-9a-f]{40}', record.get('head_sha', '')) or
            len(legacy_jobs) not in (2, 3, 4) or len({j['name'] for j in jobs}) != len(jobs)
            or {j['name'] for j in legacy_jobs} not in
                ({'sign-and-notarize', 'verify-signed-bootstrap'},
                 {'verify-source', 'sign-and-notarize', 'verify-signed-bootstrap'},
                 {'verify-source', 'sign-and-notarize', 'verify-signed-bootstrap', 'accept-candidate'})
            or (record.get('event') == 'workflow_run' and len(legacy_jobs) < 3) or
            any(j['conclusion'] != 'success' for j in legacy_jobs) or
            any(j['conclusion'] not in ('success', 'skipped') for j in dual_jobs)):
        raise RuntimeError('Both trusted signing and macOS 15 bootstrap jobs must pass')
    return split_policy.CORE if core else PAIR_PROFILES


def validate_dual_runtime(jobs, provenance, archive, values, *, preview=False):
    bundled = signing.app_has_fex(archive)
    tag = provenance.get('release_tag')
    if signing.policy.release_wine_fex(values) != bundled:
        raise RuntimeError('Signed Wine FEX payload differs from immutable tag configuration')
    if not bundled:
        if 'wine_fex' in provenance or 'signed_runtime' in provenance:
            raise RuntimeError('Unexpected dual-runtime evidence for a Rosetta-only archive')
        return
    if not tag and not preview:
        raise RuntimeError('Wine FEX distribution requires a validated version tag')
    matches = [j for j in jobs if j['name'] == 'verify-signed-dual-runtime' and j['conclusion'] == 'success']
    required = {'Verify signed Rosetta CAD runtime', 'Switch to FEX and verify signed CAD runtime',
                'Verify rollback and signed archive integrity', 'Clean up signed runtime bottle'}
    steps = [s['name'] for j in matches for s in j.get('steps', [])
             if s['name'] in required and s['conclusion'] == 'success']
    proof = provenance.get('signed_runtime', {})
    reports = proof.get('reports', {})
    exports = [item.get('exports', {}) for item in reports.values()]
    if (len(steps) != len(required) or set(steps) != required or provenance.get('wine_fex') is not True
            or proof.get('source_commit') != provenance['source_commit'] or proof.get('signed_app_sha256') != digest(archive)
            or proof.get('rollback') != 'rosetta' or set(reports) != {'rosetta', 'fex'}
            or not re.fullmatch(r'[0-9a-f]{64}', str(proof.get('rollback_runtime_sha256', '')))
            or any(not re.fullmatch(r'[0-9a-f]{64}', str(item.get('runtime_sha256', ''))) for item in reports.values())
            or any(set(formats) != {'STEP', 'STL'} for formats in exports)
            or any(not isinstance(item, dict) or type(item.get('size_bytes')) is not int or item['size_bytes'] <= 0
                   or not re.fullmatch(r'[0-9a-f]{64}', str(item.get('sha256', '')))
                   for formats in exports for item in formats.values())):
        raise RuntimeError('Publication requires successful Rosetta and FEX receipts for this signed ZIP')


def validate_release_changes(paths):
    for path in paths:
        if path not in RELEASE_ONLY and not (path.startswith('docs/releases/') and path.endswith('.md')):
            raise RuntimeError(f'Payload changed after signing: {path}; rebuild and sign first')


def publisher_matches(sha):
    current = os.environ['GITHUB_SHA']
    run(['git', 'merge-base', '--is-ancestor', sha, current])
    changed = subprocess.check_output(['git', 'diff', '--name-only', sha, current], text=True).splitlines()
    validate_release_changes(changed)


def versions():
    return dict(re.findall(r'^([A-Z0-9_]+)="([^"\n]+)"$',
                          (PROJECT / 'config/versions.env').read_text(), re.M))


def unpack_candidate(path, destination, version, variant='standard'):
    info = dict(CFBundleShortVersionString=version, MacSWWineVariant=variant, LSMinimumSystemVersion='27.0')
    archive = channels.archive(info)
    expected = {archive, archive + '.sha256', channels.feed(info), *JSON_FILES}
    with zipfile.ZipFile(path) as bundle:
        if len(bundle.namelist()) != len(expected) or set(bundle.namelist()) != expected:
            raise RuntimeError('Unexpected signing candidate members')
        destination.mkdir()
        for name in sorted(expected):
            with bundle.open(name) as source, (destination / name).open('xb') as target:
                shutil.copyfileobj(source, target)
    return destination / archive


def verify_feed(candidate, archive, info):
    tree = ET.fromstring((candidate / channels.feed(info)).read_bytes())
    items = tree.findall('./channel/item')
    if len(items) != 1:
        raise RuntimeError('Expected one stable update item')
    item = items[0]
    enclosure = item.find('enclosure')
    version = info['CFBundleShortVersionString']
    expected = {'url': f'https://github.com/{REPOSITORY}/releases/download/v{version}/{archive.name}',
                'length': str(archive.stat().st_size), 'type': 'application/octet-stream'}
    if (any(enclosure.get(k) != v for k, v in expected.items()) or
            item.findtext(NAMESPACE + 'version') != info['CFBundleVersion'] or
            item.findtext(NAMESPACE + 'shortVersionString') != version or
            item.findtext(NAMESPACE + 'minimumSystemVersion') != info['LSMinimumSystemVersion']):
        raise RuntimeError('Update feed does not bind this final archive and version')
    key = base64.b64decode(info['SUPublicEDKey'], validate=True)
    signature = base64.b64decode(enclosure.get(NAMESPACE + 'edSignature', ''), validate=True)
    if len(key) != 32 or len(signature) != 64:
        raise RuntimeError('Invalid Ed25519 public metadata')
    # RFC 8410 SubjectPublicKeyInfo, Ed25519 OID 1.3.101.112. Only public data.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / 'public.der').write_bytes(bytes.fromhex('302a300506032b6570032100') + key)
        (root / 'signature').write_bytes(signature)
        run(['openssl', 'pkeyutl', '-verify', '-pubin', '-keyform', 'DER', '-rawin',
             '-inkey', root / 'public.der', '-in', archive, '-sigfile', root / 'signature'], timeout=120)


def validate_candidate(candidate, archive, values, sha, *, source_public_key=None, variant='standard'):
    version = values['APP_VERSION']
    if (candidate / (archive.name + '.sha256')).read_text().split() != [digest(archive), archive.name]:
        raise RuntimeError('Final archive checksum mismatch')
    result = json.loads((candidate / 'notary-result.json').read_text())
    log = json.loads((candidate / 'notary-log.json').read_text())
    if result.get('status') != 'Accepted' or log.get('status') != 'Accepted' or result.get('id') != log.get('jobId') or log.get('issues'):
        raise RuntimeError('Apple notarization was not accepted')
    signing.validate_app_zip(archive)
    with zipfile.ZipFile(archive) as bundle:
        info = plistlib.loads(bundle.read('MacSW.app/Contents/Info.plist'))
        manifest = plistlib.loads(bundle.read('MacSW.app/Contents/Resources/BuildManifest.plist'))
        if (info['CFBundleShortVersionString'] != version or info['CFBundleVersion'] != values['APP_BUILD'] or
                manifest['SWCLIVersion'] != values['SWCLI_VERSION'] or
                manifest['SWCLISourceCommit'] != values['SWCLI_SOURCE_COMMIT'] or
                info['SUPublicEDKey'] != (source_public_key if source_public_key is not None else
                                           (PROJECT / 'config/sparkle-public-key.txt').read_text().strip()) or
                channels.channel(info) != variant or archive.name != channels.archive(info) or
                info['SUFeedURL'] != channels.BASE + channels.feed(info)):
            raise RuntimeError('Candidate identity differs from the reviewed source')
        if variant != 'standard':
            root = 'MacSW.app/Contents/Resources/'
            if (signing.app_has_fex(archive) != (variant == 'fex') or
                    ((root + 'Wine/bin/wine') in bundle.namelist()) != (variant == 'rosetta') or
                    (variant == 'fex' and root + 'WineFEX/bin/wine' not in bundle.namelist())):
                raise RuntimeError('Unexpected standalone Wine payload')
    provenance = json.loads((candidate / 'provenance.json').read_text())
    tag_release = provenance.get('release_tag')
    runtime_result = (signing.runtime_result(signing.policy.release_profiles(values, sha)) if tag_release else 'visible-smoke-passed')
    if not tag_release and provenance.get('wine_fex') and provenance.get('signed_runtime') and (
            provenance.get('runtime_verification', {}).get('result') == 'signed-dual-cad-passed'):
        runtime_result = 'signed-dual-cad-passed'
    if variant != 'standard':
        if tag_release or provenance.get('wine_fex') is not True:
            raise RuntimeError('Standalone input must originate from a dual preview')
        runtime_result = 'pending-signed-cad'
    if (provenance.get('repository') != REPOSITORY or provenance.get('source_commit') != sha or
            (tag_release and tag_release != 'v' + version) or
            provenance.get('runtime_verification') != {'required': True, 'result': runtime_result}):
        raise RuntimeError('Candidate did not pass the required visible smoke at this source')
    verify_feed(candidate, archive, info)
    return provenance, result['id']


def prepare_assets(candidate, archive, build_zip, provenance, values, destination, pair=None):
    destination.mkdir()
    if pair:
        fex, bridge = pair
        paths = (archive, candidate / 'appcast-rosetta.xml', fex, fex.parent / 'appcast-fex.xml')
        (destination / 'appcast.xml').write_bytes(bridge)
    else:
        paths = (archive, candidate / 'appcast.xml')
        if values.get('MACSW_RELEASE_LAYOUT') == 'bridge':
            for engine in ('rosetta', 'fex'):
                shutil.copyfile(candidate / 'appcast.xml', destination / f'appcast-{engine}.xml')
    for path in paths:
        shutil.copyfile(path, destination / path.name)
    sources = {'wine-' + values['WINE_VERSION'] + '.tar.xz': values['WINE_SOURCE_SHA256'],
               'mono-' + values['MONO_SOURCE_COMMIT'] + '.tar.gz': values['MONO_SOURCE_SHA256']}
    with zipfile.ZipFile(build_zip) as bundle:
        with bundle.open(provenance['app_archive']) as stream:
            if stream_digest(stream) != provenance['app_sha256']:
                raise RuntimeError('Original unsigned build does not match signing provenance')
        for name, sha in sources.items():
            with bundle.open('dist/' + name) as source, (destination / name).open('xb') as target:
                shutil.copyfileobj(source, target)
            if digest(destination / name) != sha:
                raise RuntimeError('Source archive checksum mismatch')
    # Fixed metadata and stored entries make retries byte-for-byte deterministic.
    with zipfile.ZipFile(destination / 'release-info.zip', 'w') as bundle:
        entries = {name: candidate / name for name in JSON_FILES}
        if pair:
            entries.update({'fex/' + name: fex.parent / name for name in JSON_FILES})
        for name, source in entries.items():
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            bundle.writestr(entry, source.read_bytes())
    checksums = ''.join(f'{digest(p)}  {p.name}\n' for p in sorted(destination.iterdir()))
    (destination / 'SHA256SUMS').write_text(checksums)
    return {p.name: {'sha256': digest(p), 'size': p.stat().st_size} for p in destination.iterdir()}


def release_for_tag(tag):
    # GitHub's /releases/tags/{tag} lookup only returns published releases.
    # The authenticated list also contains drafts, including a resumable upload.
    matches = [release for release in api(f'{ROOT}/releases?per_page=100')
               if release['tag_name'] == tag]
    if len(matches) > 1:
        raise RuntimeError('Multiple releases use the requested tag')
    return matches[0] if matches else None


def verify_uploaded(release, expected):
    assets = release['assets']
    if len(assets) != len(expected) or {a['name'] for a in assets} != set(expected):
        raise RuntimeError('Release asset set differs from the verified files')
    for asset in assets:
        value = expected[asset['name']]
        if asset['size'] != value['size'] or asset.get('digest') != 'sha256:' + value['sha256']:
            raise RuntimeError(f"Uploaded asset digest mismatch: {asset['name']}")


def verify_public(release, expected):
    for asset in release['assets']:
        request = urllib.request.Request(asset['browser_download_url'], headers={'User-Agent': 'MacSW-release-verifier'})
        with urllib.request.urlopen(request, timeout=180) as response:
            actual = stream_digest(response)
        if actual != expected[asset['name']]['sha256']:
            raise RuntimeError(f"Anonymous public download mismatch: {asset['name']}")


def ensure_newer_release(latest, values):
    if latest is None or latest['tag_name'] == 'v' + values['APP_VERSION']:
        return
    previous = latest['tag_name'].removeprefix('v')
    if (not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', previous) or
            tuple(map(int, previous.split('.'))) >= tuple(map(int, values['APP_VERSION'].split('.')))):
        raise RuntimeError('Refusing to publish an older version as latest')
    names = {asset['name'] for asset in latest['assets']}
    if any(name.endswith('-fex-macOS-signed.zip') for name in names) and values.get('MACSW_RELEASE_LAYOUT') != 'split':
        raise RuntimeError('Cannot collapse standalone update channels')
    channels_present = {'appcast-rosetta.xml', 'appcast-fex.xml'}
    for name in sorted(channels_present if names & channels_present else {'appcast.xml'}):
        check_previous_build(latest, values, name)


def check_previous_build(latest, values, name):
    feeds = [asset for asset in latest['assets'] if asset['name'] == name]
    if len(feeds) != 1:
        raise RuntimeError('Previous update feed is missing; cannot verify build ordering')
    request = urllib.request.Request(feeds[0]['browser_download_url'], headers={'User-Agent': 'MacSW-release-verifier'})
    with urllib.request.urlopen(request, timeout=60) as response:
        tree = ET.fromstring(response.read(1024 * 1024))
    builds = tree.findall('./channel/item/' + NAMESPACE + 'version')
    if (len(builds) != 1 or not re.fullmatch(r'[1-9][0-9]*', builds[0].text or '') or
            int(builds[0].text) >= int(values['APP_BUILD'])):
        raise RuntimeError('New Sparkle build number must increase')


def candidate_source(record, candidate_zip):
    # workflow_run's head SHA is default-branch workflow code. The signed payload
    # source is carried in the hash-bound candidate and checked again below.
    with zipfile.ZipFile(candidate_zip) as bundle:
        if bundle.namelist().count('provenance.json') != 1:
            raise RuntimeError('Missing or duplicate signing source provenance')
        source = json.loads(bundle.read('provenance.json'))
    sha, release_tag = source.get('source_commit', ''), source.get('release_tag')
    if not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise RuntimeError('Invalid signed source SHA')
    if record['event'] == 'workflow_run' or source.get('recovered_tag') is True:
        if not release_tag:
            raise RuntimeError('Automatic signing must bind a verified version tag')
        signing.policy.validate_tag(release_tag, sha)
    elif sha != record["head_sha"] or release_tag:
        raise RuntimeError('Manual signing source differs from its exact master run')
    return sha, release_tag


def publication_source(sha, release_tag):
    if release_tag:
        signing.policy.validate_tag(release_tag, sha)
        values = signing.policy.source_versions(sha)
        public_key = signing.policy.git("show", sha + ":config/sparkle-public-key.txt").strip()
        # Full acceptance is long-running; later master payload changes do not
        # relabel an already verified immutable tagged candidate.
        try:
            notes = signing.policy.git("show", sha + ":docs/releases/" + release_tag + ".md")
        except subprocess.CalledProcessError:
            notes = None
        return values, public_key, notes
    publisher_matches(sha)
    return versions(), None, None


def validate_tag_target(ref, sha):
    target = ref['object']
    for _ in range(8):
        if target.get('type') == 'commit':
            break
        if target.get('type') != 'tag' or not re.fullmatch('[0-9a-f]{40}', target.get('sha', '')):
            raise RuntimeError('Preview tag does not identify a commit')
        target = api(f"{ROOT}/git/tags/{target['sha']}")['object']
    if target.get('type') != 'commit' or target.get('sha') != sha:
        raise RuntimeError('Preview tag does not resolve to the signed source')


def check_preview_tag(tag, sha, expected=None):
    ref = api(f'{ROOT}/git/ref/tags/{tag}')
    validate_tag_target(ref, sha)
    if expected is not None and ref['object']['sha'] != expected:
        raise RuntimeError('Preview tag changed after verification')


def preview_source(sha, values):
    # Require an ancestor of this reviewed master. Only the publisher and
    # supplemental workflow may differ, never the payload or its test scripts.
    current = os.environ['GITHUB_SHA']
    run(['git', 'merge-base', '--is-ancestor', sha, current])
    run(['git', 'merge-base', '--is-ancestor', sha, 'refs/remotes/origin/master'])
    changed = signing.policy.git('diff', '--no-renames', '--name-only', sha, current).splitlines()
    if set(changed) - RELEASE_ONLY - {PREVIEW_WORKFLOW}:
        raise RuntimeError('Source changed outside preview publication files')
    if (not signing.policy.release_wine_fex(values)
            or signing.policy.release_profiles(values, sha) != ('visible-release', 'hidden-release')):
        raise RuntimeError('Unsupported preview policy; use the regular tag workflow')
    pin = values['SWCLI_SOURCE_COMMIT']
    if (not re.fullmatch(r'[0-9a-f]{40}', pin) or
            signing.policy.git('ls-tree', sha, 'Dependencies/SWCLI') !=
            f'160000 commit {pin}\tDependencies/SWCLI'):
        raise RuntimeError('Preview SWCLI source pin mismatch')


def verify_swcli_release(values):
    """Reuse the upstream native release receipt for the exact SWCLI gitlink."""
    version = values['SWCLI_VERSION']
    pin = values['SWCLI_SOURCE_COMMIT']
    if not re.fullmatch(r'[0-9]+[.][0-9]+[.][0-9]+', version) or not re.fullmatch('[0-9a-f]{40}', pin):
        raise RuntimeError('Expected a pinned stable SWCLI version')
    tag = 'v' + version
    repo = 'YJBeetle/SWCLI'
    release = api(f'repos/{repo}/releases/tags/{tag}')
    assets = [asset for asset in release['assets'] if asset['name'] == 'provenance.json']
    if (release['tag_name'] != tag or release['draft'] or release['prerelease'] or len(assets) != 1
            or api(f'repos/{repo}/commits/{tag}')['sha'] != pin):
        raise RuntimeError('SWCLI release does not match the pinned source')
    url = f'https://github.com/{repo}/releases/download/{tag}/provenance.json'
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(1024 * 1024)
    if assets[0].get('digest') != 'sha256:' + hashlib.sha256(data).hexdigest():
        raise RuntimeError('SWCLI release receipt digest mismatch')
    proof = json.loads(data)
    if (proof.get('repository') != repo or proof.get('tag') != tag or proof.get('version') != version
            or proof.get('commit') != pin or proof.get('prerelease') is not False
            or proof.get('native_verified') is not True):
        raise RuntimeError('Missing matching SWCLI native verification')


def require_unit_checks(jobs):
    # Both supported modes include host checks. The pinned workflow rejects
    # unknown modes. Job step results remain available after logs expire.
    checks = [j for j in jobs if j['name'] == 'Lightweight checks']
    if (len(checks) != 1 or checks[0]['conclusion'] != 'success' or
            [s['conclusion'] for s in checks[0].get('steps', []) if s['name'] == 'Run unit tests'] != ['success']):
        raise RuntimeError('Missing successful unit checks')


def verify_preview_evidence(output, signing_id, sha, proof):
    # Recheck the raw reports, including cleanup, rather than treating a green
    # signing job or the preview artifact name as a substitute for CAD proof.
    item = select_artifact(collection(f'{ROOT}/actions/runs/{signing_id}/artifacts', 'artifacts'),
                           'MacSW-signed-dual-runtime-evidence', signing_id, sha)
    path = output / 'signed-reports.zip'
    fetch_artifact(item, path)
    with zipfile.ZipFile(path) as bundle:
        for arch in ('rosetta', 'fex', 'rosetta-rollback'):
            name = f'signed-{arch}/runtime.json'
            if bundle.namelist().count(name) != 1:
                raise RuntimeError('Missing or duplicate signed runtime evidence')
            raw = bundle.read(name)
            rollback = arch == 'rosetta-rollback'
            report = json.loads(raw)
            signing.validate_signed_runtime(report, 'rosetta' if rollback else arch, rollback=rollback)
            expected = proof['rollback_runtime_sha256'] if rollback else proof['reports'][arch]['runtime_sha256']
            if (hashlib.sha256(raw).hexdigest() != expected or
                    (not rollback and report['release_model']['release_exports'] != proof['reports'][arch]['exports'])):
                raise RuntimeError('Signed runtime evidence differs from verified preview')


def verify_hidden(check_id, binding, output):
    current = os.environ['GITHUB_SHA']
    record = api(f'{ROOT}/actions/runs/{check_id}')
    if (record.get('path') != PREVIEW_WORKFLOW or record.get('event') != 'workflow_dispatch'
            or record.get('head_sha') != current or record.get('head_branch') != 'master'
            or record.get('repository', {}).get('full_name') != REPOSITORY
            or record.get('head_repository', {}).get('full_name') != REPOSITORY
            or record.get('status') != 'completed' or record.get('conclusion') != 'success'):
        raise RuntimeError('Expected successful preview verification on this master revision')
    jobs = collection(f'{ROOT}/actions/runs/{check_id}/jobs', 'jobs')
    if (sorted(j['name'] for j in jobs) != ['hidden', 'preflight']
            or any(j['conclusion'] != 'success' for j in jobs)):
        raise RuntimeError('Incomplete preview acceptance jobs')
    hidden = next(j for j in jobs if j['name'] == 'hidden')
    for name in ('Verify original build inputs', signing.RELEASE_STEPS['hidden-release'],
                 'Stop isolated runtime test bottle', 'Redact runtime evidence before publication'):
        if [step['conclusion'] for step in hidden['steps'] if step['name'] == name] != ['success']:
            raise RuntimeError('Missing or incomplete hidden check: ' + name)
    artifacts = collection(f'{ROOT}/actions/runs/{check_id}/artifacts', 'artifacts')
    reports = signing.runtime_proofs(artifacts, output, check_id, current, profiles=('hidden-release',))
    with zipfile.ZipFile(output / 'hidden-release-artifact.zip') as bundle:
        name = 'preview-input.json'
        if bundle.namelist().count(name) != 1:
            raise RuntimeError('Missing or duplicate preview input')
        verified = json.loads(bundle.read(name))
        # A previous publication attempt can have created the lightweight tag
        # after preflight. Preserve the exact original binding in release-info.zip.
        if verified != binding and not (
                isinstance(verified, dict) and 'tag_object' not in verified
                and binding.get('tag_object') == binding['source_commit']
                and dict(verified, tag_object=binding['source_commit']) == binding):
            raise RuntimeError('Hidden check belongs to another preview or original build')
    return reports['hidden-release'], verified


CORE_STEPS = (
    'Verify standalone signatures and Sparkle feeds',
    'Check signed FEX Mono engines and concurrent barriers before CAD installation',
    'Verify signed Rosetta CAD runtime', 'Switch to FEX and verify signed CAD runtime',
    'Verify rollback and signed archive integrity',
    'Clean up signed runtime bottle', 'Redact signed runtime evidence',
)
INSTALL_STEPS = (
    'Install SOLIDWORKS in a blank FEX prefix using the signed candidate',
    'Verify signed CAD runtime after FEX first installation',
    'Reinstall FEX in place after cold installation',
    'Verify signed FEX CAD after preserving reinstall',
)
PAIR_STEPS = CORE_STEPS + INSTALL_STEPS
PAIR_PROFILES = split_policy.FULL


def verify_pair(path, sha, rosetta, fex, profiles=PAIR_PROFILES):
    with zipfile.ZipFile(path) as bundle:
        def read(name):
            if bundle.namelist().count(name) != 1:
                raise RuntimeError('Missing or duplicate standalone evidence: ' + name)
            return json.loads(bundle.read(name))

        if (read('standalone-archives.json') != dict(rosetta=rosetta, fex=fex) or
                read('signed-runtime-input.json') != dict(source_commit=sha, signed_app_sha256=rosetta,
                                                         rollback='rosetta')):
            raise RuntimeError('Standalone evidence refers to another build or archive')
        stage_ids = set()
        for profile in profiles:
            root = 'signed-' + profile
            report = read(root + '/runtime.json')
            proof = read(root + '/visible/toolbox/toolbox.json')
            stage = report.get('signed_stage') or {}
            nonce = stage.get('id')
            if (stage.get('name') != profile or not isinstance(nonce, str)
                    or not re.fullmatch('[0-9a-f]{32}', nonce) or nonce in stage_ids
                    or proof.get('signed_stage') != stage):
                raise RuntimeError('Mismatched or repeated signed evidence for ' + profile)
            stage_ids.add(nonce)
            operation = {'fex-fresh-install': 'install', 'fex-repair': 'repair-fex'}.get(profile)
            if operation:
                phase = 'fex-install' if operation == 'install' else 'fex-repair'
                receipt = read(f'installs/{phase}/installation-engine.json')
                if (receipt.get('completed') is not True or receipt.get('engine') != 'fex'
                        or receipt.get('operation') != operation or stage.get('installation') != receipt):
                    raise RuntimeError('Wrong FEX installation operation for ' + profile)
            sample = proof.get('sample') or {}
            coverage = report.get('coverage', {}).get('visible', '')
            if (not coverage.endswith('-and-toolbox') or proof.get('completed') is not True
                    or proof.get('outcome') != 'passed' or proof.get('native_test') != 'passed'
                    or proof.get('cleanup_errors') != [] or proof.get('evidence_errors') != []
                    or not re.fullmatch('[0-9a-f]{64}', sample.get('sha256_before') or '')
                    or sample['sha256_before'] != sample.get('sha256_after')):
                raise RuntimeError('Incomplete Toolbox evidence for ' + profile)
            report['coverage']['visible'] = coverage.removesuffix('-and-toolbox')
            # Standalone rollback must pass the same modeling and export checks.
            signing.validate_signed_runtime(report, profile.split('-')[0])


def bridge_feed(values, sha):
    # Pin the last dual release in the reviewed split source. Never redirect
    # legacy clients directly to an architecture they cannot select.
    version = values.get('MACSW_BRIDGE_VERSION', '')
    if (not re.fullmatch(r'[0-9]+[.][0-9]+[.][0-9]+', version)
            or tuple(map(int, version.split('.'))) >= tuple(map(int, values['APP_VERSION'].split('.')))):
        raise RuntimeError('Pin a previous dual bridge version')
    tag = 'v' + version
    commit = signing.policy.git('rev-parse', '--verify', 'refs/tags/' + tag + '^{commit}').strip()
    run(['git', 'merge-base', '--is-ancestor', commit, sha])
    old = signing.policy.source_versions(commit)
    release = api(f'{ROOT}/releases/tags/{tag}')
    if (old.get('MACSW_RELEASE_LAYOUT') != 'bridge' or not signing.policy.release_wine_fex(old)
            or old['APP_VERSION'] != version or int(old['APP_BUILD']) >= int(values['APP_BUILD'])
            or release['draft'] or release['prerelease'] or release['tag_name'] != tag
            or signing.policy.git('show', commit + ':config/sparkle-public-key.txt') !=
               signing.policy.git('show', sha + ':config/sparkle-public-key.txt')):
        raise RuntimeError('Invalid bridge release')
    base = f'https://github.com/{REPOSITORY}/releases/download/{tag}/'

    def asset(name):
        matches = [a for a in release['assets'] if a['name'] == name]
        if len(matches) != 1 or matches[0].get('browser_download_url') != base + name:
            raise RuntimeError(f'Invalid bridge asset: {name}')
        return matches[0]

    archive = f'MacSW-{version}-macOS-signed.zip'
    package = asset(archive)
    # The bridge published identical bytes on all three channels. Check
    # GitHub's asset digests before carrying the old feed into a split release.
    pin = values.get('MACSW_BRIDGE_FEED_SHA256', '')
    for name in ('appcast.xml', 'appcast-rosetta.xml', 'appcast-fex.xml'):
        if asset(name).get('digest') != 'sha256:' + pin:
            raise RuntimeError(f'Bridge feed changed: {name}')
    with urllib.request.urlopen(base + 'appcast.xml', timeout=60) as response:
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024 or hashlib.sha256(data).hexdigest() != pin:
        raise RuntimeError('Bridge feed changed')
    item, = ET.fromstring(data).findall('./channel/item')
    if (item.findtext(NAMESPACE + 'version') != old['APP_BUILD'] or
            item.findtext(NAMESPACE + 'shortVersionString') != version or
            len(item.findall('enclosure')) != 1 or
            item.find('enclosure').get('url') != base + archive or
            not isinstance(package.get('size'), int) or package['size'] <= 0 or
            item.find('enclosure').get('length') != str(package['size'])):
        raise RuntimeError('Bridge feed points to another release')
    return data


def check_preview_attempt(build, record, split):
    if split and record.get('run_attempt', 0) > 1:
        signing.require_original_preview_build(build)
        if preview_recovery.verify(record):
            raise RuntimeError('Standalone recovery still has missing checks')
    else:
        signing.require_promotable_preview(build, record.get('run_attempt'))


def publish(signing_run_id, output, *, prepare_preview=False, preview_check_run_id=''):
    preview = prepare_preview or bool(preview_check_run_id)
    if preview and (os.environ.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'
                    or (prepare_preview and preview_check_run_id)
                    or (not prepare_preview and not re.fullmatch(r'[1-9][0-9]*', preview_check_run_id))):
        raise RuntimeError('Preview promotion requires explicit manual verification')

    if (os.environ.get('GITHUB_REPOSITORY') != REPOSITORY or
            os.environ.get('GITHUB_REF') != 'refs/heads/master' or
            os.environ.get('GITHUB_EVENT_NAME') not in ('workflow_dispatch', 'workflow_run') or
            not re.fullmatch(r'[1-9][0-9]*', signing_run_id)):
        raise RuntimeError('Publication is restricted to trusted master CI')
    output.mkdir(parents=True, exist_ok=False)
    record = api(f'{ROOT}/actions/runs/{signing_run_id}')
    jobs = collection(f'{ROOT}/actions/runs/{signing_run_id}/jobs', 'jobs')
    split = preview and any(j['name'] == 'accept-candidate' and j['conclusion'] == 'skipped' for j in jobs)
    pair_profiles = validate_signing_run(record, jobs, preview=preview, split=split)
    signing_sha = record['head_sha']
    artifact = select_artifact(collection(f'{ROOT}/actions/runs/{signing_run_id}/artifacts', 'artifacts'),
                               'MacSW-Developer-ID-candidate-preview' if split else PREVIEW_ARTIFACT if preview else 'MacSW-Developer-ID-candidate', signing_run_id, signing_sha)
    candidate_zip = output / 'candidate-artifact.zip'
    fetch_artifact(artifact, candidate_zip)
    sha, release_tag = candidate_source(record, candidate_zip)
    if preview:
        if release_tag or sha != signing_sha:
            raise RuntimeError('Preview must originate from the exact master signing commit')
        values = signing.policy.source_versions(sha)
        preview_source(sha, values)
        source_public_key = signing.policy.git('show', sha + ':config/sparkle-public-key.txt').strip()
        source_notes = signing.policy.git('show', sha + ':docs/releases/v' + values['APP_VERSION'] + '.md')
    else:
        values, source_public_key, source_notes = publication_source(sha, release_tag)
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', values['APP_VERSION']) or not re.fullmatch(r'[1-9][0-9]*', values['APP_BUILD']):
        raise RuntimeError('Invalid stable version/build')
    tag = 'v' + values['APP_VERSION']
    candidate = output / 'candidate'
    layout = values.get('MACSW_RELEASE_LAYOUT', 'standard')
    if layout not in ('standard', 'bridge', 'split') or split != (layout == 'split') or (
            layout != 'standard' and not signing.policy.release_wine_fex(values)):
        raise RuntimeError('Signing mode does not match the immutable release layout')
    pair = None
    variant = 'rosetta' if split else 'standard'
    archive = unpack_candidate(candidate_zip, candidate, values['APP_VERSION'], variant)
    provenance, notary_id = validate_candidate(candidate, archive, values, sha, source_public_key=source_public_key, variant=variant)
    if split:
        artifacts = collection(f'{ROOT}/actions/runs/{signing_run_id}/artifacts', 'artifacts')
        second = select_artifact(artifacts, 'MacSW-standalone-fex-preview', signing_run_id, sha)
        fex_zip = output / 'fex-artifact.zip'
        fetch_artifact(second, fex_zip)
        fex = unpack_candidate(fex_zip, output / 'fex', values['APP_VERSION'], 'fex')
        other, fex_notary = validate_candidate(fex.parent, fex, values, sha,
                                               source_public_key=source_public_key, variant='fex')
        if other != provenance or fex_notary == notary_id:
            raise RuntimeError('Standalone archives need one build and two notarizations')
        evidence = select_artifact(artifacts, 'MacSW-signed-dual-runtime-evidence', signing_run_id, sha)
        reports = output / 'pair-reports.zip'
        fetch_artifact(evidence, reports)
        verify_pair(reports, sha, digest(archive), digest(fex), pair_profiles)
        pair = (fex, bridge_feed(values, sha))
    else:
        validate_dual_runtime(jobs, provenance, archive, values, preview=preview)
    build_id = str(provenance['build_run_id'])
    if not re.fullmatch(r'[1-9][0-9]*', build_id):
        raise RuntimeError('Invalid provenance build ID')
    build = api(f'{ROOT}/actions/runs/{build_id}')
    signing.validate_run(build, sha, release_tag=release_tag)
    if release_tag and build.get("event") != "push":
        raise RuntimeError("Expected an original tag push")
    profiles = signing.policy.release_profiles(values, sha) if release_tag else ()
    build_jobs = collection(f'{ROOT}/actions/runs/{build_id}/jobs', 'jobs')
    require_unit_checks(build_jobs)
    verify_swcli_release(values)
    deferred = split or provenance['runtime_verification']['result'] == 'signed-dual-cad-passed'
    if deferred != signing.deferred_preview(build_jobs) or (deferred and build.get('event') != 'workflow_dispatch'):
        raise RuntimeError('Signed CAD evidence does not match original build mode')
    signing.validate_jobs(build_jobs, release_tag=release_tag, profiles=profiles,
                          signed_preview=preview and deferred)
    if release_tag:
        actual_profiles = signing.runtime_proofs(
            collection(f'{ROOT}/actions/runs/{build_id}/artifacts', 'artifacts'), output, build_id, sha,
            plan=signing.source_runtime_plan(sha) if "hidden-full" in profiles else None,
            profiles=profiles)
        if provenance.get('runtime_profiles') != actual_profiles:
            raise RuntimeError('Runtime profile proofs differ from signing provenance')
    original = select_artifact(collection(f'{ROOT}/actions/runs/{build_id}/artifacts', 'artifacts'),
                               'MacSW-macOS-App', build_id, sha)
    if original['id'] != provenance['artifact_id'] or original['digest'] != provenance['artifact_digest']:
        raise RuntimeError('Signing provenance refers to another build artifact')
    if preview:
        check_preview_attempt(build, record, split)
        if (provenance['app_archive'] != f"build/archive/MacSW-{values['APP_VERSION']}-macOS.zip"
                or not re.fullmatch('[0-9a-f]{64}', provenance['app_sha256'])):
            raise RuntimeError('Unexpected preview build input')
        helpers = select_artifact(collection(f'{ROOT}/actions/runs/{build_id}/artifacts', 'artifacts'),
                                  'MacSW-CI-Helpers', build_id, sha)
        if not split:
            verify_preview_evidence(output, signing_run_id, sha, provenance['signed_runtime'])
        binding = dict(source_commit=sha, build_run_id=build_id, signing_run_id=signing_run_id,
                       app_sha256=provenance['app_sha256'], signed_app_sha256=digest(archive),
                       app_archive=provenance['app_archive'], original_id=original['id'],
                       original_digest=original['digest'], helpers_id=helpers['id'],
                       helpers_digest=helpers['digest'], preview_id=artifact['id'], preview_digest=artifact['digest'])
        if split:
            binding.update(fex_id=second['id'], fex_digest=second['digest'], signed_fex_sha256=digest(fex),
                           fex_notary_id=fex_notary, evidence_id=evidence['id'], evidence_digest=evidence['digest'],
                           bridge_sha256=hashlib.sha256(pair[1]).hexdigest())
        # Bind the original tag object as well as the peeled source commit.
        ref = api(f'{ROOT}/git/ref/tags/{tag}', optional=True)
        if ref is not None:
            validate_tag_target(ref, sha)
            binding['tag_object'] = ref['object']['sha']
        if prepare_preview:
            if release_for_tag(tag):
                raise RuntimeError('Version already exists; do not race an existing release')
            with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
                print('binding=' + json.dumps(binding, separators=(',', ':')), file=out)
            return
        hidden, verified = verify_hidden(preview_check_run_id, binding, output)
        promotion = dict(verified, check_run_id=preview_check_run_id, hidden_release=hidden)
        # Add a separate attestation. Do not relabel the dispatch as a tag build.
        if split:
            provenance['runtime_verification']['result'] = 'signed-standalone-pair-passed'
            promotion['verified_profiles'] = list(pair_profiles)
            (fex.parent / 'provenance.json').write_text(json.dumps(dict(provenance, preview_promotion=promotion), indent=2) + '\n')
        provenance['preview_promotion'] = promotion
        (candidate / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
    build_zip = output / 'build-artifact.zip'
    fetch_artifact(original, build_zip)
    assets = output / 'assets'
    expected = prepare_assets(candidate, archive, build_zip, provenance, values, assets, pair)
    notes = PROJECT / f'docs/releases/{tag}.md'
    body = (source_notes if release_tag or preview else notes.read_text() if notes.exists() else None) or f'MacSW {values["APP_VERSION"]} · build {values["APP_BUILD"]}\n\nSource: {sha}\nSWCLI: {values["SWCLI_VERSION"]}\n\nDeveloper ID signed and notarized. See SHA256SUMS and release-info.zip.'
    if api(f'{ROOT}/git/ref/heads/master')['object']['sha'] != os.environ['GITHUB_SHA']:
        raise RuntimeError('Master advanced during publication; use its current reviewed workflow')
    ensure_newer_release(api(f'{ROOT}/releases/latest', optional=True), values)
    existing_tag = api(f'{ROOT}/git/ref/tags/{tag}', optional=True)
    if preview and (existing_tag or {}).get('object', {}).get('sha') != binding.get('tag_object'):
        raise RuntimeError('Preview tag changed during publication')
    if existing_tag is None:
        if preview and release_for_tag(tag):
            raise RuntimeError('Conflicting release without tag')
        if release_tag:
            raise RuntimeError('Verified version tag disappeared; refusing to recreate it')
        api(f'{ROOT}/git/refs', body={'ref': 'refs/tags/' + tag, 'sha': sha})
    else:
        validate_tag_target(existing_tag, sha)
    if preview:
        check_preview_tag(tag, sha, binding.get('tag_object', sha))
    release = release_for_tag(tag)
    if preview and release and release.get('target_commitish') != sha:
        raise RuntimeError('Release target does not match preview source')
    if release is None:
        latest = api(f'{ROOT}/releases/latest', optional=True)
        if latest and tuple(map(int, latest['tag_name'].removeprefix('v').split('.'))) >= tuple(map(int, values['APP_VERSION'].split('.'))):
            raise RuntimeError('Refusing to publish an older version as latest')
        release = api(f'{ROOT}/releases', body={'tag_name': tag, 'target_commitish': sha,
                    'name': 'MacSW ' + values['APP_VERSION'], 'body': body, 'draft': True,
                    'prerelease': False, 'make_latest': 'false'})
    if release['tag_name'] != tag or release['prerelease']:
        raise RuntimeError('Unexpected release identity or prerelease state')
    if release['draft']:
        for item in release['assets']:
            value = expected.get(item['name'])
            if value is None or item['size'] != value['size'] or item.get('digest') != 'sha256:' + value['sha256']:
                raise RuntimeError('Existing draft contains unexpected assets; refusing to overwrite')
        names = {a['name'] for a in release['assets']}
        missing = [assets / name for name in sorted(expected) if name not in names]
        if missing:
            run(['gh', 'release', 'upload', tag, '--repo', REPOSITORY, *missing], timeout=900)
        release = api(f"{ROOT}/releases/{release['id']}")
        verify_uploaded(release, expected)
        if preview:
            check_preview_tag(tag, sha, binding.get('tag_object', sha))
        release = api(f"{ROOT}/releases/{release['id']}", body={'draft': False, 'make_latest': 'false'}, method='PATCH')
    verify_uploaded(release, expected)
    verify_public(release, expected)
    latest = api(f'{ROOT}/releases/latest', optional=True)
    if latest and tuple(map(int, latest['tag_name'].removeprefix('v').split('.'))) > tuple(map(int, values['APP_VERSION'].split('.'))):
        raise RuntimeError('A newer Release is already latest; refusing to downgrade')
    if preview:
        check_preview_tag(tag, sha, binding.get('tag_object', sha))
    api(f"{ROOT}/releases/{release['id']}", body={'make_latest': 'true'}, method='PATCH')
    if api(f'{ROOT}/releases/latest')['tag_name'] != tag:
        raise RuntimeError('Latest release did not update')
    receipt = {'tag': tag, 'source_commit': sha, 'publisher_commit': os.environ['GITHUB_SHA'],
               'build_run_id': build_id, 'signing_run_id': signing_run_id, 'notary_id': notary_id,
               'assets': expected, 'anonymous_downloads_verified': True, 'latest': True,
               'url': release['html_url']}
    if preview:
        receipt['preview_promotion'] = promotion
    (output / 'public-verified.json').write_text(json.dumps(receipt, indent=2) + '\n')
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a') as stream:
            stream.write(f"Published [{tag}]({release['html_url']}); {len(expected)} assets and anonymous download hashes verified.\n")
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--signing-run-id', required=True)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--prepare-preview', action='store_true')
    parser.add_argument('--preview-check-run-id', default='')
    args = parser.parse_args()
    publish(args.signing_run_id, args.output, prepare_preview=args.prepare_preview,
            preview_check_run_id=args.preview_check_run_id)
