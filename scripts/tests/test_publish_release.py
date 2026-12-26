"""Release guards stay offline; these tests never publish or read credentials."""
import base64
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('publisher', ROOT / 'scripts/ci/publish-release.py')
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)


class PublicationTests(unittest.TestCase):
    def test_only_complete_trusted_signing_and_bootstrap_can_publish(self):
        record = {'path': '.github/workflows/sign-app.yml', 'head_branch': 'master',
                  'event': 'workflow_dispatch', 'status': 'completed', 'conclusion': 'success',
                  'repository': {'full_name': 'YJBeetle/MacSW'},
                  'head_repository': {'full_name': 'YJBeetle/MacSW'}, 'head_sha': 'a' * 40}
        jobs = [{'name': name, 'conclusion': 'success'} for name in ('sign-and-notarize', 'verify-signed-bootstrap')]
        publisher.validate_signing_run(record, jobs)
        for field, value in [('head_branch', 'feature'), ('event', 'pull_request'),
                             ('path', '.github/workflows/build-app.yml'), ('status', 'in_progress'),
                             ('conclusion', 'failure'), ('head_repository', {'full_name': 'fork/MacSW'})]:
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                publisher.validate_signing_run(dict(record, **{field: value}), jobs)
        for invalid in [jobs[:1], jobs + jobs[:1], [dict(jobs[0]), dict(jobs[1], conclusion='skipped')]]:
            with self.assertRaises(RuntimeError):
                publisher.validate_signing_run(record, invalid)

    def test_publication_only_changes_do_not_waive_app_input_identity(self):
        publisher.validate_release_changes(['.github/workflows/publish-release.yml',
            'scripts/ci/publish-release.py', 'scripts/tests/test_publish_release.py',
            'docs/direct-distribution.md', 'docs/releases/v0.1.8.md'])
        for path in ['scripts/swcli/swcli', 'macos/Bootstrap/Sources/MacSWApp/Main.swift',
                     'scripts/package_app.sh', 'config/versions.env', 'Dependencies/SWCLI',
                     'patches/wine-crossover/0018-shell32-disable-host-menu-builder.patch',
                     '.github/workflows/sign-app.yml', '.github/workflows/build-app.yml']:
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                publisher.validate_release_changes([path])

    def test_artifacts_must_bind_same_run_and_commit_with_service_hash(self):
        item = {'id': 7, 'name': 'candidate', 'expired': False, 'digest': 'sha256:' + 'b' * 64,
                'workflow_run': {'id': 12, 'head_sha': 'a' * 40}}
        self.assertEqual(publisher.select_artifact([item], 'candidate', '12', 'a' * 40), item)
        for changes in [{'expired': True}, {'digest': None}, {'workflow_run': {'id': 13, 'head_sha': 'a' * 40}},
                        {'workflow_run': {'id': 12, 'head_sha': 'c' * 40}}]:
            with self.assertRaises(RuntimeError):
                publisher.select_artifact([dict(item, **changes)], 'candidate', '12', 'a' * 40)
        with self.assertRaises(RuntimeError):
            publisher.select_artifact([item, item], 'candidate', '12', 'a' * 40)

    def test_bad_download_hash_is_rejected_before_any_extraction(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'artifact.zip'
            def download(args, stdout, timeout):
                stdout.write(b'untrusted download')
            with patch.object(publisher, 'run', side_effect=download), self.assertRaises(RuntimeError):
                publisher.fetch_artifact({'id': 7, 'digest': 'sha256:' + 'a' * 64}, path)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_draft_lookup_resumes_existing_release_without_creating_duplicates(self):
        draft = {'id': 12, 'tag_name': 'v0.1.8', 'draft': True}
        other = {'id': 11, 'tag_name': 'v0.1.7', 'draft': False}
        with patch.object(publisher, 'api', return_value=[draft, other]) as request:
            self.assertEqual(publisher.release_for_tag('v0.1.8'), draft)
            request.assert_called_once_with(publisher.ROOT + '/releases?per_page=100')
        with patch.object(publisher, 'api', return_value=[other]):
            self.assertIsNone(publisher.release_for_tag('v0.1.8'))
        with patch.object(publisher, 'api', return_value=[draft, draft]), self.assertRaises(RuntimeError):
            publisher.release_for_tag('v0.1.8')

    def test_service_asset_receipts_require_exact_set_size_and_digest(self):
        expected = {'app.zip': {'sha256': 'a' * 64, 'size': 3}}
        release = {'assets': [{'name': 'app.zip', 'size': 3, 'digest': 'sha256:' + 'a' * 64}]}
        publisher.verify_uploaded(release, expected)
        for changes in [{'size': 4}, {'digest': None}, {'name': 'foreign.zip'}]:
            with self.assertRaises(RuntimeError):
                publisher.verify_uploaded({'assets': [dict(release['assets'][0], **changes)]}, expected)
        with self.assertRaises(RuntimeError):
            publisher.verify_uploaded({'assets': release['assets'] * 2}, expected)

    def test_public_downloads_use_no_authentication_and_verify_bytes(self):
        asset = {'name': 'file', 'browser_download_url': 'https://github.com/YJBeetle/MacSW/releases/download/v1/file'}
        expected = {'file': {'sha256': hashlib.sha256(b'correct').hexdigest()}}
        def urlopen(request, timeout):
            self.assertNotIn('Authorization', request.headers)
            return io.BytesIO(b'correct')
        with patch.object(publisher.urllib.request, 'urlopen', side_effect=urlopen):
            publisher.verify_public({'assets': [asset]}, expected)
        with patch.object(publisher.urllib.request, 'urlopen', return_value=io.BytesIO(b'changed')), self.assertRaises(RuntimeError):
            publisher.verify_public({'assets': [asset]}, expected)

    def test_candidate_rejects_path_traversal_and_unexpected_members(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / 'bad.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                bundle.writestr('../outside', b'no')
            with self.assertRaises(RuntimeError):
                publisher.unpack_candidate(archive, root / 'candidate', '0.1.8')
            self.assertFalse((root / 'candidate').exists())

    def test_feed_binds_url_build_version_length_before_verifying_signature(self):
        update_spec = importlib.util.spec_from_file_location('feed', ROOT / 'scripts/ci/update-feed.py')
        update = importlib.util.module_from_spec(update_spec)
        update_spec.loader.exec_module(update)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / 'MacSW-0.1.8-macOS-signed.zip'
            archive.write_bytes(b'original')
            info = {'CFBundleShortVersionString': '0.1.8', 'CFBundleVersion': '10',
                    'LSMinimumSystemVersion': '13.0', 'SUPublicEDKey': base64.b64encode(b'k' * 32).decode()}
            good = update.create_feed(info, archive.name, 8, base64.b64encode(b's' * 64).decode(), '- 已修复问题')
            (root / 'appcast.xml').write_bytes(good)
            with patch.object(publisher, 'run') as verify:
                publisher.verify_feed(root, archive, info)
                self.assertIn('-pubin', verify.call_args.args[0])
                self.assertIn('-rawin', verify.call_args.args[0])
            for old, new in [(b'length="8"', b'length="9"'), (b'<sparkle:version>10', b'<sparkle:version>9'),
                             (b'/download/v0.1.8/', b'/download/v0.1.7/')]:
                (root / 'appcast.xml').write_bytes(good.replace(old, new))
                with patch.object(publisher, 'run') as verify, self.assertRaises(RuntimeError):
                    publisher.verify_feed(root, archive, info)
                verify.assert_not_called()

    def test_packaging_is_deterministic_and_does_not_change_original_app(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            candidate = root / 'candidate'
            candidate.mkdir()
            app = candidate / 'MacSW-0.1.8-macOS-signed.zip'
            app.write_bytes(b'signed original')
            (candidate / 'appcast.xml').write_bytes(b'feed')
            for name in publisher.JSON_FILES:
                (candidate / name).write_bytes(b'{"public":true}\n')
            sources = {'wine-11.16.tar.xz': b'wine source', 'mono-' + 'a' * 40 + '.tar.gz': b'mono source'}
            build = root / 'build.zip'
            with zipfile.ZipFile(build, 'w') as bundle:
                bundle.writestr('build/app.zip', b'unsigned original')
                for name, data in sources.items():
                    bundle.writestr('dist/' + name, data)
            provenance = {'app_archive': 'build/app.zip', 'app_sha256': hashlib.sha256(b'unsigned original').hexdigest()}
            values = {'WINE_VERSION': '11.16', 'MONO_SOURCE_COMMIT': 'a' * 40,
                      'WINE_SOURCE_SHA256': hashlib.sha256(b'wine source').hexdigest(),
                      'MONO_SOURCE_SHA256': hashlib.sha256(b'mono source').hexdigest()}
            first = publisher.prepare_assets(candidate, app, build, provenance, values, root / 'first')
            second = publisher.prepare_assets(candidate, app, build, provenance, values, root / 'second')
            self.assertEqual(first, second)
            bridge = root / 'bridge'
            publisher.prepare_assets(candidate, app, build, provenance,
                                     dict(values, MACSW_RELEASE_LAYOUT='bridge'), bridge)
            for variant in ('rosetta', 'fex'):
                feed = f'appcast-{variant}.xml'
                self.assertEqual((bridge / feed).read_bytes(), b'feed')
                (candidate / feed).write_text(variant)
            fex = candidate / 'MacSW-0.1.8-fex-macOS-signed.zip'
            fex.write_bytes(b'other signed original')
            split = root / 'split'
            publisher.prepare_assets(candidate, app, build, provenance, values, split, (fex, b'legacy'))
            self.assertEqual((split / fex.name).read_bytes(), fex.read_bytes())
            self.assertEqual((split / 'appcast.xml').read_bytes(), b'legacy')
            self.assertEqual((split / 'appcast-fex.xml').read_bytes(), b'fex')
            self.assertEqual((split / 'appcast-rosetta.xml').read_bytes(), b'rosetta')
            with zipfile.ZipFile(split / 'release-info.zip') as z:
                self.assertIn('fex/notary-result.json', z.namelist())
            self.assertEqual(len(first), 6)
            self.assertEqual(app.read_bytes(), b'signed original')
            self.assertEqual((root / 'first' / app.name).read_bytes(), app.read_bytes())
            self.assertNotIn(app.name + '.sha256', first)
            with zipfile.ZipFile(root / 'first/release-info.zip') as bundle:
                self.assertEqual(bundle.namelist(), list(publisher.JSON_FILES))

    def test_build_number_and_version_cannot_regress(self):
        values = {'APP_VERSION': '0.1.8', 'APP_BUILD': '10'}
        latest = {'tag_name': 'v0.1.7', 'assets': [{'name': 'appcast.xml', 'browser_download_url': 'https://github.com/fixture'}]}
        def feed(build):
            return io.BytesIO(('<rss xmlns:s="http://www.andymatuschak.org/xml-namespaces/sparkle"><channel><item>'
                              '<s:version>' + build + '</s:version></item></channel></rss>').encode())
        with patch.object(publisher.urllib.request, 'urlopen', return_value=feed('9')):
            publisher.ensure_newer_release(latest, values)
        for build in ['10', '11', 'invalid']:
            with patch.object(publisher.urllib.request, 'urlopen', return_value=feed(build)), self.assertRaises(RuntimeError):
                publisher.ensure_newer_release(latest, values)
        with self.assertRaises(RuntimeError):
            publisher.ensure_newer_release(dict(latest, tag_name='v0.1.9'), values)

    def test_local_fork_and_wrong_ref_cannot_start_publication(self):
        valid = {'GITHUB_REPOSITORY': 'YJBeetle/MacSW', 'GITHUB_REF': 'refs/heads/master',
                 'GITHUB_EVENT_NAME': 'workflow_dispatch'}
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / 'output'
            for changes in [{'GITHUB_REPOSITORY': 'fork/MacSW'}, {'GITHUB_REF': 'refs/heads/feature'},
                            {'GITHUB_EVENT_NAME': 'pull_request'}]:
                with patch.dict(publisher.os.environ, dict(valid, **changes), clear=True), \
                        patch.object(publisher, 'api') as request, self.assertRaises(RuntimeError):
                    publisher.publish('12', destination)
                request.assert_not_called()
                self.assertFalse(destination.exists())

    def test_workflow_is_trusted_manual_or_post_signing_without_signing_secrets(self):
        text = (ROOT / '.github/workflows/publish-release.yml').read_text()
        self.assertIn('workflow_run:', text)
        self.assertIn('workflow_dispatch:', text)
        self.assertIn('branches: [master]', text)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", text)
        self.assertIn('persist-credentials: false', text)
        self.assertIn('cancel-in-progress: false', text)
        self.assertNotIn('secrets.', text)
        self.assertNotIn('--clobber', text)


class PreviewPromotionTests(unittest.TestCase):
    def setUp(self):
        self.sha = 'a' * 40
        self.repo = {'full_name': publisher.REPOSITORY}
        self.record = dict(path=publisher.PREVIEW_WORKFLOW, head_branch='master',
                           event='workflow_dispatch', status='completed', conclusion='success',
                           repository=self.repo, head_repository=self.repo, head_sha=self.sha)
        self.enterContext(patch.dict(publisher.os.environ, GITHUB_SHA=self.sha,
                                     GITHUB_EVENT_NAME='workflow_dispatch'))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_split_only_accepts_explicit_verified_pair(self):
        record = dict(self.record, path='.github/workflows/sign-app.yml',
                      display_title=publisher.PREVIEW_TITLE)
        jobs = [dict(name=name, conclusion='success') for name in
                ('verify-source', 'sign-and-notarize', 'verify-signed-bootstrap', 'verify-signed-dual-runtime')]
        jobs.append(dict(name='accept-candidate', conclusion='skipped'))
        jobs[3]['steps'] = [dict(name=name, conclusion='success') for name in publisher.PAIR_STEPS]
        publisher.validate_signing_run(record, jobs, preview=True, split=True)
        for preview, split in [(True, False), (False, True)]:
            with self.assertRaises(RuntimeError):
                publisher.validate_signing_run(record, jobs, preview=preview, split=split)
        permitted = self.enterContext(patch.object(publisher.split_policy, 'core_allowed', return_value=False))
        for step in jobs[3]['steps']:
            step['conclusion'] = 'skipped'
            with self.assertRaises(RuntimeError):
                publisher.validate_signing_run(record, jobs, preview=True, split=True)
            step['conclusion'] = 'success'

        for step in jobs[3]['steps']:
            if step['name'] in publisher.INSTALL_STEPS:
                step['conclusion'] = 'skipped'
        def validate():
            return publisher.validate_signing_run(record, jobs, preview=True, split=True)
        with self.assertRaises(RuntimeError):
            validate()
        permitted.return_value = True
        self.assertEqual(validate(), publisher.split_policy.CORE)
        for step in jobs[3]['steps']:
            with self.subTest(step=step['name']), patch.dict(step, conclusion=(
                    'success' if step['name'] in publisher.INSTALL_STEPS else 'skipped')), self.assertRaises(RuntimeError):
                validate()
        jobs[3]['steps'].pop()
        with self.assertRaises(RuntimeError):
            validate()

    def test_split_plan_rechecks_published_baseline_and_cumulative_diff(self):
        plan = publisher.split_policy
        base = 'b' * 40
        current = dict(APP_VERSION='0.4.1', APP_BUILD='29', MACSW_RELEASE_LAYOUT='split')
        previous = dict(current, APP_VERSION='0.4.0', APP_BUILD='28')
        paths = ['config/versions.env', 'docs/releases/v0.4.1.md',
                 'macos/Bootstrap/Sources/MacSWApp/Features/Settings/WineEngineSection.swift']
        def git(op, *args):
            if op == 'rev-parse':
                self.assertEqual(args[-1], 'refs/tags/v0.4.0^{commit}')
                return base
            if op == 'merge-base':
                self.assertEqual(args, ('--is-ancestor', base, self.sha))
                return ''
            if op == 'diff':
                self.assertEqual(args[-3:], (base, self.sha, '--'))
                return '\n'.join(paths)
            self.assertEqual(op, 'show')
            values = previous if args[0].startswith(base) else current
            return '\n'.join(f'{k}="{v}"' for k, v in values.items())
        policy = publisher.signing.policy
        self.enterContext(patch.object(policy, 'git', side_effect=git))
        self.enterContext(patch.object(policy, 'source_versions', side_effect=lambda sha: current if sha == self.sha else previous))
        def check():
            return plan.core_allowed(self.sha, policy, lambda tag: release)
        def receipt(commit, profiles):
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, 'w') as z:
                for prefix in ('', 'fex/'):
                    z.writestr(prefix + 'provenance.json', json.dumps(dict(
                        source_commit=commit, preview_promotion=dict(verified_profiles=profiles))))
            return stream.getvalue()
        raw = receipt(base, plan.FULL)
        asset = dict(name='release-info.zip', digest='sha256:' + hashlib.sha256(raw).hexdigest(),
                     browser_download_url='https://github.com/YJBeetle/MacSW/releases/download/v0.4.0/release-info.zip')
        release = dict(tag_name='v0.4.0', draft=False, prerelease=False, assets=[asset])
        self.enterContext(patch.object(plan.urllib.request, 'urlopen', side_effect=lambda *a, **kw: io.BytesIO(raw)))
        self.assertTrue(check())
        for change in [dict(APP_VERSION='0.4.0'), dict(APP_VERSION='0.4.3'), dict(WINE_VERSION='new'),
                       dict(MACSW_RELEASE_LAYOUT='bridge')]:
            with patch.dict(current, change):
                self.assertFalse(check())
        for path in ['scripts/sign_app.py', 'Dependencies/SWCLI', 'patches/wine/x.patch', 'unknown']:
            paths.append(path)
            self.assertFalse(check())
            paths.pop()
        with patch.dict(release, draft=True):
            self.assertFalse(check())
        for raw in [receipt(self.sha, plan.FULL), receipt(base, plan.CORE), b'invalid']:
            asset['digest'] = 'sha256:' + hashlib.sha256(raw).hexdigest()
            self.assertFalse(check())

    def test_pair_evidence_requires_both_hashes_and_every_toolbox_check(self):
        data = {'standalone-archives.json': dict(rosetta='ros', fex='fex'),
                'signed-runtime-input.json': dict(source_commit=self.sha, signed_app_sha256='ros',
                                                  rollback='rosetta')}
        for index, name in enumerate(publisher.PAIR_PROFILES):
            stage = dict(name=name, id=f'{index:032x}')
            if name in ('fex-fresh-install', 'fex-repair'):
                stage['installation'] = dict(completed=True, engine='fex',
                                             operation='repair-fex' if name == 'fex-repair' else 'install')
                phase = 'fex-repair' if name == 'fex-repair' else 'fex-install'
                data[f'installs/{phase}/installation-engine.json'] = stage['installation'].copy()
            data[f'signed-{name}/runtime.json'] = dict(coverage=dict(visible='cad-and-toolbox'), signed_stage=stage)
            data[f'signed-{name}/visible/toolbox/toolbox.json'] = dict(signed_stage=stage,
                completed=True, outcome='passed', native_test='passed', cleanup_errors=[], evidence_errors=[],
                sample=dict(sha256_before='a'*64, sha256_after='a'*64))
        def check(ros='ros', profiles=publisher.PAIR_PROFILES):
            path = self.root / 'reports.zip'
            with zipfile.ZipFile(path, 'w') as z:
                for key, value in data.items():
                    z.writestr(key, json.dumps(value))
            publisher.verify_pair(path, self.sha, ros, 'fex', profiles)
        with patch.object(publisher.signing, 'validate_signed_runtime') as verify:
            check()
            self.assertEqual([c.args[1] for c in verify.call_args_list],
                             ['rosetta', 'fex', 'rosetta', 'fex', 'fex'])
            self.assertFalse(verify.call_args_list[2].kwargs.get('rollback'))
            repair = 'signed-fex-repair/'
            fresh = 'signed-fex-fresh-install/'
            for names in [('runtime.json',), ('visible/toolbox/toolbox.json',),
                          ('runtime.json', 'visible/toolbox/toolbox.json')]:
                with patch.dict(data, {repair+n: data[fresh+n] for n in names}), self.assertRaisesRegex(
                        RuntimeError, 'repeated signed evidence'):
                    check()
            stage = data[repair+'runtime.json']['signed_stage']
            with patch.dict(stage, id=data[fresh+'runtime.json']['signed_stage']['id']), self.assertRaisesRegex(
                    RuntimeError, 'repeated signed evidence'):
                check()
            with patch.dict(stage['installation'], operation='install'), self.assertRaisesRegex(
                    RuntimeError, 'installation operation'):
                check()
            with patch.dict(data['installs/fex-repair/installation-engine.json'], operation='install'), self.assertRaisesRegex(
                    RuntimeError, 'installation operation'):
                check()
            with self.assertRaises(RuntimeError):
                check('different')
            data['signed-fex-repair/visible/toolbox/toolbox.json']['sample']['sha256_after'] = 'b'*64
            with self.assertRaises(RuntimeError):
                check()
            del data['signed-fex-fresh-install/runtime.json']
            with self.assertRaisesRegex(RuntimeError, 'fresh-install'):
                check()

            for key in list(data):
                if key.startswith(('signed-fex-fresh-install/', 'signed-fex-repair/')):
                    del data[key]
            check(profiles=publisher.split_policy.CORE)
            del data['signed-rosetta-rollback/runtime.json']
            with self.assertRaisesRegex(RuntimeError, 'rollback'):
                check(profiles=publisher.split_policy.CORE)

    def test_split_pins_original_dual_feed(self):
        base = 'https://github.com/YJBeetle/MacSW/releases/download/v0.3.4/'
        archive = 'MacSW-0.3.4-macOS-signed.zip'
        xml = (f'<rss xmlns:s="{publisher.NAMESPACE[1:-1]}"><channel><item><s:version>27</s:version>'
               f'<s:shortVersionString>0.3.4</s:shortVersionString><enclosure url="{base}{archive}" length="123"/>'
               '</item></channel></rss>').encode()
        digest = hashlib.sha256(xml).hexdigest()
        old = dict(MACSW_RELEASE_LAYOUT='bridge', MACSW_RELEASE_WINE_FEX='true',
                   APP_VERSION='0.3.4', APP_BUILD='27')
        assets = [dict(name=archive, browser_download_url=base + archive, size=123)]
        assets.extend(dict(name=name, browser_download_url=base + name, digest='sha256:' + digest)
                      for name in ('appcast.xml', 'appcast-rosetta.xml', 'appcast-fex.xml'))
        release = dict(draft=False, prerelease=False, tag_name='v0.3.4', assets=assets)
        self.enterContext(patch.object(publisher, 'api', return_value=release))
        self.enterContext(patch.object(publisher, 'run'))
        self.enterContext(patch.object(publisher.signing.policy, 'git', return_value='test'))
        self.enterContext(patch.object(publisher.signing.policy, 'source_versions', return_value=old))
        self.enterContext(patch.object(publisher.urllib.request, 'urlopen', side_effect=lambda *a, **k: io.BytesIO(xml)))
        values = dict(APP_VERSION='0.4.0', APP_BUILD='28', MACSW_BRIDGE_VERSION='0.3.4',
                      MACSW_BRIDGE_FEED_SHA256=digest)
        self.assertEqual(publisher.bridge_feed(values, self.sha), xml)
        for entry in assets:
            for bad in (dict(browser_download_url=base + 'other'), dict(size=124) if entry is assets[0]
                        else dict(digest='sha256:' + '0' * 64)):
                with self.subTest(name=entry['name'], bad=bad), patch.dict(entry, bad), self.assertRaises(RuntimeError):
                    publisher.bridge_feed(values, self.sha)
            for invalid in (assets + [entry], [a for a in assets if a is not entry]):
                with patch.dict(release, assets=invalid), self.assertRaises(RuntimeError):
                    publisher.bridge_feed(values, self.sha)
        for changes in [dict(MACSW_BRIDGE_FEED_SHA256=''), dict(APP_BUILD='27'), dict(MACSW_BRIDGE_VERSION='')]:
            with self.assertRaises(RuntimeError):
                publisher.bridge_feed(dict(values, **changes), self.sha)

    def test_preview_still_requires_explicit_input_and_all_jobs(self):
        record = dict(self.record, path='.github/workflows/sign-app.yml',
                      display_title=publisher.PREVIEW_TITLE)
        jobs = [dict(name=name, conclusion='success') for name in
                ('verify-source', 'sign-and-notarize', 'verify-signed-bootstrap',
                 'verify-signed-dual-runtime', 'accept-candidate')]
        publisher.validate_signing_run(record, jobs, preview=True)
        with self.assertRaises(RuntimeError):
            publisher.validate_signing_run(record, jobs)
        for i in range(len(jobs)):
            bad = copy.deepcopy(jobs)
            bad[i]['conclusion'] = 'skipped'
            with self.assertRaises(RuntimeError):
                publisher.validate_signing_run(record, bad, preview=True)
        with patch.dict(publisher.os.environ, GITHUB_EVENT_NAME='workflow_run'), \
                patch.object(publisher, 'api') as api, self.assertRaises(RuntimeError):
            publisher.publish('42', self.root, preview_check_run_id='123')
        api.assert_not_called()

    def test_only_publication_changes_and_matching_gitlink(self):
        pin = 'c' * 40
        values = {'SWCLI_SOURCE_COMMIT': pin, 'MACSW_RELEASE_WINE_FEX': 'true'}
        link = f'160000 commit {pin}\tDependencies/SWCLI'
        with patch.object(publisher, 'run'), patch.object(publisher.signing.policy, 'git') as git, \
                patch.object(publisher.signing.policy, 'release_profiles',
                             return_value=('visible-release', 'hidden-release')) as profiles:
            git.side_effect = [publisher.PREVIEW_WORKFLOW, link]
            publisher.preview_source(self.sha, values)
            for change in ('scripts/ci/verify-runtime.py', 'config/versions.env',
                           'Dependencies/SWCLI', 'docs/releases/v0.3.0.md', '.github/workflows/sign-app.yml'):
                git.side_effect = [change]
                with self.assertRaisesRegex(RuntimeError, 'Source changed'):
                    publisher.preview_source(self.sha, values)
            git.side_effect = ['', link.replace(pin, 'b' * 40)]
            with self.assertRaisesRegex(RuntimeError, 'pin mismatch'):
                publisher.preview_source(self.sha, values)
            git.side_effect = ['']
            profiles.return_value = ('visible-smoke', 'hidden-full')
            with self.assertRaisesRegex(RuntimeError, 'Unsupported'):
                publisher.preview_source(self.sha, values)

    def test_upstream_swcli_receipt_must_match_the_exact_native_release(self):
        values = dict(SWCLI_VERSION='0.4.0', SWCLI_SOURCE_COMMIT=self.sha)
        proof = dict(repository='YJBeetle/SWCLI', version='0.4.0', tag='v0.4.0', commit=self.sha,
                     prerelease=False, native_verified=True)

        def check(receipt, *, sha=self.sha, valid_digest=True):
            data = json.dumps(receipt).encode()
            asset = dict(name='provenance.json', digest='sha256:' + hashlib.sha256(data).hexdigest())
            release = dict(tag_name='v0.4.0', draft=False, prerelease=False, assets=[asset])
            if not valid_digest:
                asset['digest'] = 'invalid'
            with (patch.object(publisher, 'api', side_effect=[release, dict(sha=sha)]),
                  patch.object(publisher.urllib.request, 'urlopen', return_value=io.BytesIO(data))):
                publisher.verify_swcli_release(values)

        check(proof)
        for changes in [dict(native_verified=False), dict(commit='b'*40), dict(prerelease=True),
                        dict(version='0.3.2'), dict(repository='other/SWCLI')]:
            with self.assertRaises(RuntimeError):
                check(dict(proof, **changes))
        with self.assertRaises(RuntimeError):
            check(proof, sha='b'*40)
        with self.assertRaises(RuntimeError):
            check(proof, valid_digest=False)

    def test_release_requires_one_successful_unit_step_without_log_access(self):
        job = dict(name='Lightweight checks', conclusion='success',
                   steps=[dict(name='Run unit tests', conclusion='success')])
        with patch.object(publisher, 'run', side_effect=AssertionError('unexpected log download')):
            publisher.require_unit_checks([job])
            for jobs in ([], [job, job], [dict(job, conclusion='failure')], [dict(job, steps=[])],
                         [dict(job, steps=job['steps'] * 2)],
                         [dict(job, steps=[dict(job['steps'][0], conclusion='skipped')])],
                         [dict(job, steps=[dict(job['steps'][0], conclusion='failure')])]):
                with self.assertRaisesRegex(RuntimeError, 'unit checks'):
                    publisher.require_unit_checks(jobs)

    def test_hidden_verification_rejects_other_archive_commit_and_skipped_cleanup(self):
        steps = [dict(name=s, conclusion='success') for s in
                 ('Verify original build inputs', 'Hidden SOLIDWORKS release smoke',
                  'Stop isolated runtime test bottle', 'Redact runtime evidence before publication')]
        jobs = [dict(name='preflight', conclusion='success'), dict(name='hidden', conclusion='success', steps=steps)]
        binding = dict(signing_run_id='15', build_run_id='10', source_commit='b' * 40,
                       signed_app_sha256='d' * 64, app_sha256='a' * 64, helpers_digest='sha256:' + 'b' * 64)
        with zipfile.ZipFile(self.root / 'hidden-release-artifact.zip', 'w') as z:
            z.writestr('preview-input.json', json.dumps(binding))
        with patch.object(publisher, 'api', return_value=self.record), \
                patch.object(publisher, 'collection', return_value=jobs), \
                patch.object(publisher.signing, 'runtime_proofs', return_value={'hidden-release': 'proof'}) as proofs:
            self.assertEqual(publisher.verify_hidden('67', binding, self.root), ('proof', binding))
            proofs.assert_called_once_with(jobs, self.root, '67', self.sha, profiles=('hidden-release',))
            resumed = dict(binding, tag_object=binding['source_commit'])
            self.assertEqual(publisher.verify_hidden('67', resumed, self.root), ('proof', binding))
            for changes in (dict(tag_object='c'*40), dict(signing_run_id='16'), dict(signed_app_sha256='c'*64)):
                with self.assertRaisesRegex(RuntimeError, 'another preview'):
                    publisher.verify_hidden('67', dict(resumed, **changes), self.root)
            with zipfile.ZipFile(self.root / 'hidden-release-artifact.zip', 'w') as z:
                z.writestr('preview-input.json', json.dumps(dict(binding, tag_object='a'*40)))
            for current in (binding, resumed):
                with self.assertRaisesRegex(RuntimeError, 'another preview'):
                    publisher.verify_hidden('67', current, self.root)
            with zipfile.ZipFile(self.root / 'hidden-release-artifact.zip', 'w') as z:
                z.writestr('preview-input.json', json.dumps(binding))
            for key in binding:
                with self.assertRaisesRegex(RuntimeError, 'another preview'):
                    publisher.verify_hidden('67', dict(binding, **{key: 'changed'}), self.root)
            for step in steps:
                step['conclusion'] = 'skipped'
                with self.assertRaisesRegex(RuntimeError, 'hidden check'):
                    publisher.verify_hidden('67', binding, self.root)
                step['conclusion'] = 'success'
            for key in ('head_sha', 'event', 'head_branch', 'conclusion', 'path'):
                with patch.dict(self.record, {key: 'wrong'}), self.assertRaises(RuntimeError):
                    publisher.verify_hidden('67', binding, self.root)

    def test_supplement_cannot_publish_or_resign(self):
        text = (ROOT / publisher.PREVIEW_WORKFLOW).read_text()
        self.assertNotIn('contents: write', text)
        self.assertNotIn('notarytool', text)
        self.assertNotIn('make archive', text)
        self.assertIn('needs: preflight', text)
        self.assertIn('--prepare-preview', text)
        self.assertIn('--profile hidden-release --renderer software', text)
        self.assertIn('steps.redact-runtime.outcome == \'success\'', text)
        self.assertIn('original signing input', text)

    def test_split_binding_requires_same_source_and_hidden_recheck(self):
        self.check_preflight(split=True)

    def test_preview_preflight_only_reads_and_never_creates_a_tag(self):
        self.check_preflight(split=False)

    def test_preview_accepts_matching_annotated_tag(self):
        self.check_preflight(False, existing=dict(object=dict(type='tag', sha='b'*40)))

    def test_preview_accepts_matching_lightweight_tag(self):
        self.check_preflight(False, existing=dict(object=dict(type='commit', sha=self.sha)))

    def test_preview_rejects_conflicting_release_or_commit(self):
        with self.assertRaisesRegex(RuntimeError, 'Version already exists'):
            self.check_preflight(False, releases=[dict(tag_name='v0.3.0', draft=True)])

    def test_preview_rejects_wrong_tag_commit(self):
        with self.assertRaisesRegex(RuntimeError, 'Preview tag'):
            self.check_preflight(False, existing=dict(object=dict(type='commit', sha='b'*40)))

    def test_replaced_annotation_even_on_same_commit_is_rejected(self):
        with patch.object(publisher, 'api', side_effect=[
                dict(object=dict(type='tag', sha='c'*40)), dict(object=dict(type='commit', sha=self.sha))]):
            with self.assertRaisesRegex(RuntimeError, 'changed'):
                publisher.check_preview_tag('v0.3.0', self.sha, 'b'*40)

    def check_preflight(self, split, existing=None, releases=None):
        record = dict(self.record, path='.github/workflows/sign-app.yml', run_attempt=1,
                      display_title=publisher.PREVIEW_TITLE)
        build = dict(self.record, path='.github/workflows/build-app.yml', run_attempt=1)
        rows = [dict(name=name, conclusion='success') for name in
                ('verify-source', 'sign-and-notarize', 'verify-signed-bootstrap',
                 'verify-signed-dual-runtime', 'accept-candidate')]
        metadata = {'APP_VERSION': '0.3.0', 'APP_BUILD': '24'}
        original = dict(id=12, name='MacSW-macOS-App', expired=False, digest='sha256:' + 'd'*64,
                        workflow_run=dict(id=10, head_sha=self.sha))
        helpers = dict(original, name='MacSW-CI-Helpers', id=13)
        preview = dict(original, name=publisher.PREVIEW_ARTIFACT, id=16,
                       workflow_run=dict(id=15, head_sha=self.sha))
        proof = dict(source_commit=self.sha, build_run_id='10', app_sha256='b'*64,
                     app_archive='build/archive/MacSW-0.3.0-macOS.zip', artifact_id=12,
                     artifact_digest=original['digest'], signed_runtime={}, runtime_verification={'required': True, 'result': 'visible-smoke-passed'})
        output = self.root/'outputs'
        archive = self.root/'archive'
        archive.write_bytes(b'unchanged')
        artifacts = [preview]
        if split:
            metadata.update(MACSW_RELEASE_LAYOUT='split', MACSW_RELEASE_WINE_FEX='true')
            rows[-1]['conclusion'] = 'skipped'
            rows[-2]['steps'] = [dict(name=x, conclusion='success') for x in publisher.PAIR_STEPS]
            preview['name'] = 'MacSW-Developer-ID-candidate-preview'
            artifacts.extend([dict(preview, id=17, name='MacSW-standalone-fex-preview'),
                              dict(preview, id=18, name='MacSW-signed-dual-runtime-evidence')])
            proof['runtime_verification']['result'] = 'pending-signed-cad'
            self.enterContext(patch.object(publisher, 'verify_pair'))
            self.enterContext(patch.object(publisher, 'bridge_feed', return_value=b'bridge'))

        def read(route, *, optional=False):
            # No body or method parameter: every mutating call fails the test.
            return {'actions/runs/15': record, 'actions/runs/10': build,
                    'git/ref/tags/v0.3.0': existing,
                    'git/tags/' + 'b'*40: dict(object=dict(type='commit', sha=self.sha)),
                    'releases?per_page=100': releases or []}[route.removeprefix(publisher.ROOT+'/')]
        def collection(route, key):
            if key == 'jobs':
                checks = dict(name='Lightweight checks', conclusion='success',
                              steps=[dict(name='Run unit tests', conclusion='success')])
                if split and '/10/' in route:
                    return [checks, dict(name='Build & package', conclusion='success', steps=[
                        dict(name='Defer CAD to signed dual-runtime preview', conclusion='success')])]
                return rows if '/15/' in route else [checks,
                    dict(name='Build & package', conclusion='success'),
                    dict(name='SOLIDWORKS installation & runtime (visible-smoke)', conclusion='success',
                         steps=[dict(name='Lightweight visible SOLIDWORKS smoke', conclusion='success')])]
            return artifacts if '/15/' in route else [original, helpers]
        self.enterContext(patch.dict(publisher.os.environ, GITHUB_OUTPUT=str(output),
                                   GITHUB_REPOSITORY=publisher.REPOSITORY, GITHUB_REF='refs/heads/master'))
        for name, value in [('api', read), ('collection', collection)]:
            self.enterContext(patch.object(publisher, name, value))
        for name, result in [('fetch_artifact', None), ('candidate_source', (self.sha, None)),
                             ('unpack_candidate', archive), ('preview_source', None),
                             ('validate_candidate', (proof, 'id')), ('validate_dual_runtime', None),
                             ('verify_preview_evidence', None), ('verify_swcli_release', None)]:
            self.enterContext(patch.object(publisher, name, return_value=result))
        self.enterContext(patch.object(publisher.signing.policy, 'source_versions', return_value=metadata))
        self.enterContext(patch.object(publisher.signing.policy, 'git', return_value='test'))
        if split:
            publisher.validate_candidate.side_effect = [(proof, 'id'), (proof, 'other')] * 2
        publisher.publish('15', self.root/'preflight', prepare_preview=True)
        binding = json.loads(output.read_text().removeprefix('binding='))
        if split:
            self.assertEqual(binding['fex_id'], 17)
            self.assertEqual(binding['evidence_id'], 18)
            self.assertEqual(binding['bridge_sha256'], hashlib.sha256(b'bridge').hexdigest())
        self.assertEqual(binding.get('tag_object'), existing['object']['sha'] if existing else None)
        self.assertEqual(binding['build_run_id'], '10')
        self.assertEqual(binding['signing_run_id'], '15')
        self.assertEqual(binding['signed_app_sha256'], hashlib.sha256(b'unchanged').hexdigest())
        with patch.object(publisher, 'verify_hidden', side_effect=RuntimeError('missing report')), \
                self.assertRaisesRegex(RuntimeError, 'missing report'):
            publisher.publish('15', self.root/'blocked', preview_check_run_id='50')
        self.assertEqual(archive.read_bytes(), b'unchanged')

    def test_moved_preview_tag_stops_publication(self):
        for kind, target in [('tag', self.sha), ('commit', 'b'*40)]:
            with patch.object(publisher, 'api', return_value={'object': dict(type=kind, sha=target)}), \
                    self.assertRaisesRegex(RuntimeError, 'Preview tag'):
                publisher.check_preview_tag('v0.3.0', self.sha)
