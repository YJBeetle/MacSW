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

    def test_require_full_swcli_not_daily_or_ambiguous(self):
        job = dict(name='Lightweight checks', id=12, conclusion='success',
                   steps=[dict(name='Run unit tests', conclusion='success')])
        with patch.object(publisher.subprocess, 'check_output', return_value=b''), \
                patch.object(publisher, 'run') as call:
            for modes in (['full'], ['host'], [], ['full', 'host']):
                def write_log(args, stdout, timeout):
                    for mode in modes:
                        stdout.write(f'2026-12-16T07:09:32Z   MACSW_SWCLI_TESTS: {mode}\n'.encode())
                call.side_effect = write_log
                if modes == ['full']:
                    publisher.require_full_checks([job])
                else:
                    with self.assertRaises(RuntimeError):
                        publisher.require_full_checks([job])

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
            self.assertEqual(publisher.verify_hidden('67', binding, self.root), 'proof')
            proofs.assert_called_once_with(jobs, self.root, '67', self.sha, profiles=('hidden-release',))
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

    def test_preview_preflight_only_reads_and_never_creates_a_tag(self):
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
        def read(route, *, optional=False):
            # No body or method parameter: every mutating call fails the test.
            return {'actions/runs/15': record, 'actions/runs/10': build,
                    'git/ref/tags/v0.3.0': None, 'releases?per_page=100': []}[route.removeprefix(publisher.ROOT+'/')]
        def collection(route, key):
            if key == 'jobs':
                return rows if '/15/' in route else [
                    dict(name='Build & package', conclusion='success'),
                    dict(name='SOLIDWORKS installation & runtime (visible-smoke)', conclusion='success',
                         steps=[dict(name='Lightweight visible SOLIDWORKS smoke', conclusion='success')])]
            return [preview] if '/15/' in route else [original, helpers]
        self.enterContext(patch.dict(publisher.os.environ, GITHUB_OUTPUT=str(output),
                                   GITHUB_REPOSITORY=publisher.REPOSITORY, GITHUB_REF='refs/heads/master'))
        for name, value in [('api', read), ('collection', collection)]:
            self.enterContext(patch.object(publisher, name, value))
        for name, result in [('fetch_artifact', None), ('candidate_source', (self.sha, None)),
                             ('unpack_candidate', archive), ('preview_source', None),
                             ('validate_candidate', (proof, 'id')), ('validate_dual_runtime', None),
                             ('verify_preview_evidence', None), ('require_full_checks', None)]:
            self.enterContext(patch.object(publisher, name, return_value=result))
        self.enterContext(patch.object(publisher.signing.policy, 'source_versions', return_value=metadata))
        self.enterContext(patch.object(publisher.signing.policy, 'git', return_value='test'))
        publisher.publish('15', self.root/'preflight', prepare_preview=True)
        binding = json.loads(output.read_text().removeprefix('binding='))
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
