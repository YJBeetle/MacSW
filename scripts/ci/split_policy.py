"""Select additional FEX installation checks. Always run CAD against both current packages."""
import hashlib
import http.client
import io
import json
import re
import subprocess
import urllib.request
import zipfile

CORE = ('rosetta', 'fex', 'rosetta-rollback')
FULL = CORE + ('fex-fresh-install', 'fex-repair')


def low_risk(paths, old, new):
    # Compare the entire versions file, including unparsed shell assignments.
    def runtime_config(text):
        return re.sub(r'^APP_(VERSION|BUILD)="[0-9.]+"$', '', text, flags=re.M)
    return (runtime_config(old) == runtime_config(new) and
            all(path in ('config/versions.env', 'README.md', 'README.cn.md') or
                path.startswith('docs/') or
                path == 'macos/Bootstrap/Sources/MacSWApp/Features/Settings/WineEngineSection.swift'
                for path in paths))


def full_receipt(release, tag, commit):
    if release['draft'] or release['prerelease'] or release['tag_name'] != tag:
        return False
    asset, = [a for a in release['assets'] if a['name'] == 'release-info.zip']
    url = f'https://github.com/YJBeetle/MacSW/releases/download/{tag}/release-info.zip'
    if asset['browser_download_url'] != url:
        return False
    with urllib.request.urlopen(url, timeout=30) as response:
        raw = response.read(8 * 1024 * 1024)
    if asset['digest'] != 'sha256:' + hashlib.sha256(raw).hexdigest():
        return False
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        for name in ('provenance.json', 'fex/provenance.json'):
            if bundle.namelist().count(name) != 1 or bundle.getinfo(name).file_size > 1024 * 1024:
                return False
            proof = json.loads(bundle.read(name))
            if (proof['source_commit'] != commit or
                    proof['preview_promotion']['verified_profiles'] != list(FULL)):
                return False
    return True


def core_allowed(sha, policy, release_for_tag):
    """Every third patch is a full baseline. Compare cumulatively to that baseline."""
    try:
        if not re.fullmatch('[a-f0-9]{40}', sha):
            return False
        values = policy.source_versions(sha)
        if values.get('MACSW_RELEASE_LAYOUT') != 'split':
            return False
        major, minor, patch = map(int, values['APP_VERSION'].split('.'))
        if patch <= 0 or patch % 3 == 0:
            return False
        tag = f'v{major}.{minor}.{patch - patch % 3}'
        git = policy.git
        base = git('rev-parse', '--verify', 'refs/tags/' + tag + '^{commit}')
        old = policy.source_versions(base)
        if (old.get('MACSW_RELEASE_LAYOUT') != 'split' or old['APP_VERSION'] != tag[1:]
                or int(old['APP_BUILD']) >= int(values['APP_BUILD'])):
            return False
        git('merge-base', '--is-ancestor', base, sha)
        paths = git('diff', '--no-renames', '--name-only', base, sha, '--').splitlines()
        config = ':config/versions.env'
        return (low_risk(paths, git('show', base + config), git('show', sha + config))
                and full_receipt(release_for_tag(tag), tag, base))
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, http.client.HTTPException,
            subprocess.SubprocessError, zipfile.BadZipFile):
        return False
