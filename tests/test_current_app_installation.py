"""Independent installation guards, contained in disposable fake App bundles."""
from contextlib import ExitStack, contextmanager, nullcontext
import json
import os
from pathlib import Path
import plistlib
import shutil
import tempfile
import unittest
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'packaging/app/macos'))
import install_app as installer


class CurrentAppInstallationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='app-installation-fixture-',
            dir=ROOT / 'result/acceptance')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.old = self.root / 'Applications/ResearchHelper.app'
        self.stage = self.root / 'staged/ResearchHelper.app'
        self.backup = self.root / 'recovery/ResearchHelper.app'
        self.backup.parent.mkdir()
        self.before = self.make_bundle(self.old, b'old frozen candidate', '0.10.0')
        self.after = self.make_bundle(self.stage, b'new frozen candidate', '0.1.0')

    def make_bundle(self, directory, content, version):
        executable = directory / 'Contents/MacOS/ResearchHelper'
        executable.parent.mkdir(parents=True)
        executable.write_bytes(content)
        info = dict(CFBundleIdentifier='io.researchhelper.app', CFBundleName='ResearchHelper',
            CFBundleExecutable='ResearchHelper', CFBundleShortVersionString=version, CFBundleVersion=version)
        (directory / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))
        return dict(version=version, files=installer.bundle_files(directory))

    def promote(self, before=True, preflight=lambda: None):
        with patch.object(installer, 'signature', self.check_fixture_signature):
            installer.promote(self.stage, self.old, self.after,
                self.before if before else None, self.backup, preflight)

    def check_fixture_signature(self, bundle):
        self.assertTrue((bundle / 'Contents/MacOS/ResearchHelper').is_file())

    def authority(self, manifest=None, name='exact'):
        output = self.root / 'result/build-candidates' / name
        output.mkdir(parents=True)
        app = output / 'app-manifest.json'
        app.write_text(json.dumps(manifest or self.before))
        release = output / 'release-manifest.json'
        release.write_text(json.dumps({'component_manifests': {'app': {
            'path': str(app), 'sha256': installer.digest(app)}}}))
        candidate = output / 'candidate.json'
        candidate.write_text(json.dumps(dict(schema='researchhelper.current-build.v1',
            status='built_local_candidate', platform='macos', manifest_sha256=installer.digest(release))))
        return candidate

    @contextmanager
    def offline_installation(self, faults):
        selected = self.authority(self.after, 'candidate-to-install')
        previous = self.authority(self.before, 'previous-candidate')
        candidate = {'artifacts': {'dmg': {'path': 'fixture.dmg', 'sha256': '0' * 64}}}
        real_manifest = installer.recorded_manifest
        mounted, calls = set(), []

        def hdiutil(args, **kwargs):
            action = args[1]
            calls.append(action)
            if action == 'attach':
                mount = Path(args[args.index('-mountpoint') + 1])
                source = mount / 'ResearchHelper.app'
                shutil.copytree(self.stage, source)
                if 'bad_image' in faults:
                    (source / 'Contents/MacOS/ResearchHelper').write_bytes(b'invalid image')
                mounted.add(mount)
            elif action == 'detach':
                if 'detach' in faults:
                    raise OSError('fixture unmount blocked')
                mounted.remove(Path(args[-1]))
            else:
                self.fail(f'Unexpected subprocess {args}')

        def icon():
            calls.append('icon')
            if 'icon' in faults:
                raise OSError('fixture registration blocked')
            return {'forced_registration': True}

        with ExitStack() as stack:
            overrides = dict(ROOT=self.root, DESTINATION=self.old,
                build_lock=lambda root: nullcontext(), verify_current_build=lambda path, root: candidate,
                recorded_manifest=lambda path: real_manifest(path, self.root), require_closed=lambda: None,
                signature=self.check_fixture_signature, refresh_icon_registration=icon)
            stack.enter_context(patch.multiple(installer, **overrides))
            stack.enter_context(patch('reconcile_delivery.reconcile_downloads'))
            stack.enter_context(patch.object(installer.subprocess, 'run', side_effect=hdiutil))
            stack.enter_context(patch.object(installer.os, 'statvfs', return_value=SimpleNamespace(f_flag=os.ST_RDONLY)))
            stack.enter_context(patch.object(installer.Path, 'is_mount', lambda path: path in mounted))
            yield selected, previous, calls

    def test_followup_errors_keep_verified_install_and_can_retry_without_replacement(self):
        faults = {'icon', 'detach'}
        with self.offline_installation(faults) as (selected, previous, calls):
            result = installer.install(selected, previous_candidate=previous, recovery_root=self.backup.parent)
            receipt = Path(result.pop('receipt'))
            self.assertEqual(json.loads(receipt.read_text()), result)
            self.assertEqual(result['status'], 'installed_verified')
            self.assertEqual(result['installed_files'], len(self.after['files']))
            self.assertEqual(result['icon_registration_error'], 'fixture registration blocked')
            self.assertEqual(result['detach_error'], 'fixture unmount blocked')
            self.assertFalse(result['mount_detached'])
            self.assertEqual(installer.bundle_files(self.old), self.after['files'])
            self.assertEqual(installer.bundle_files(Path(result['recovery'])), self.before['files'])
            faults.clear()
            result = installer.retry_installation_followups(receipt)
            self.assertEqual(result['status'], 'installed_verified')
            self.assertTrue(result['mount_detached'])
            self.assertTrue(result['icon_registration']['forced_registration'])
            self.assertNotIn('detach_error', result)
            self.assertNotIn('icon_registration_error', result)
            installer.retry_installation_followups(receipt)
            self.assertEqual(calls, ['attach', 'icon', 'detach', 'icon', 'detach'])
            self.assertEqual(installer.bundle_files(self.old), self.after['files'])

    def test_failed_install_keeps_primary_error_when_unmount_also_fails(self):
        with self.offline_installation({'bad_image', 'detach'}) as (selected, previous, calls):
            with self.assertRaisesRegex(RuntimeError, 'App文件缺失'):
                installer.install(selected, previous_candidate=previous, recovery_root=self.backup.parent)
        receipt, = (self.root / 'result/maintenance/app-installation').glob('*/receipt.json')
        result = json.loads(receipt.read_text())
        self.assertEqual(result['status'], 'failed')
        self.assertIn('App文件缺失', result['error'])
        self.assertEqual(result['detach_error'], 'fixture unmount blocked')
        self.assertEqual(calls, ['attach', 'detach'])
        self.assertEqual(installer.bundle_files(self.old), self.before['files'])

    def test_followup_retry_will_not_refresh_or_unmount_changed_bundles(self):
        with self.offline_installation({'icon', 'detach'}) as (selected, previous, calls):
            result = installer.install(selected, previous_candidate=previous, recovery_root=self.backup.parent)
            receipt = Path(result['receipt'])
            for bundle in (self.old, Path(result['mount_path']) / 'ResearchHelper.app'):
                with self.subTest(bundle=bundle):
                    change = bundle / 'Contents/added.txt'
                    change.write_text('fixture change')
                    with self.assertRaisesRegex(RuntimeError, 'App文件缺失'):
                        installer.retry_installation_followups(receipt)
                    change.unlink()
            self.assertEqual(calls, ['attach', 'icon', 'detach'])

    def test_exact_promotion_preserves_old_app(self):
        self.promote()
        self.assertEqual(installer.bundle_files(self.old), self.after['files'])
        self.assertEqual(installer.bundle_files(self.backup), self.before['files'])
        self.assertFalse(self.stage.exists())

    def test_stale_bundle_build_number_is_rejected_even_if_file_hashes_match(self):
        path = self.stage / 'Contents/Info.plist'
        info = plistlib.loads(path.read_bytes())
        info['CFBundleVersion'] = self.before['version']
        path.write_bytes(plistlib.dumps(info))
        manifest = dict(self.after, files=installer.bundle_files(self.stage))
        with self.assertRaisesRegex(RuntimeError, 'App身份或版本不匹配'):
            installer.verify_bundle(self.stage, manifest)

    def test_new_installation_requires_unoccupied_destination(self):
        os.replace(self.old, self.root / 'uninstalled-old.app')
        self.promote(before=False)
        self.assertFalse(self.backup.exists())
        self.assertEqual(installer.bundle_files(self.old), self.after['files'])

    def test_unknown_added_file_is_preserved(self):
        note = self.old / 'user-note.txt'
        note.write_text('user content')
        with self.assertRaises(RuntimeError):
            self.promote()
        self.assertEqual(note.read_text(), 'user content')
        self.assertFalse(self.backup.exists())

    def test_edited_existing_app_is_preserved(self):
        executable = self.old / 'Contents/MacOS/ResearchHelper'
        executable.write_bytes(b'user changed binary')
        with self.assertRaises(RuntimeError):
            self.promote()
        self.assertEqual(executable.read_bytes(), b'user changed binary')
        self.assertFalse(self.backup.exists())

    def test_invalid_stage_never_moves_old_app(self):
        (self.stage / 'Contents/Info.plist').unlink()
        with self.assertRaises(RuntimeError):
            self.promote()
        self.assertEqual(installer.bundle_files(self.old), self.before['files'])
        self.assertFalse(self.backup.exists())

    def test_running_process_preflight_prevents_promotion(self):
        def running():
            raise RuntimeError('app still running')
        with self.assertRaises(RuntimeError):
            self.promote(preflight=running)
        self.assertEqual(installer.bundle_files(self.old), self.before['files'])

    def test_destination_appearing_during_first_install_is_retained(self):
        with self.assertRaises(RuntimeError):
            self.promote(before=False)
        self.assertEqual(installer.bundle_files(self.old), self.before['files'])

    def test_preexisting_recovery_is_never_overwritten(self):
        self.backup.mkdir()
        (self.backup / 'keep.txt').write_text('independent recovery')
        with self.assertRaises(RuntimeError):
            self.promote()
        self.assertEqual((self.backup / 'keep.txt').read_text(), 'independent recovery')

    def test_promotion_failure_restores_exact_old_app(self):
        replace = os.replace
        def fail_new(source, destination):
            if source == self.stage:
                raise OSError('simulated full destination')
            return replace(source, destination)
        with patch.object(installer.os, 'replace', side_effect=fail_new):
            with self.assertRaises(OSError):
                self.promote()
        self.assertEqual(installer.bundle_files(self.old), self.before['files'])
        self.assertEqual(installer.bundle_files(self.stage), self.after['files'])

    def test_new_signature_failure_restores_old_app_before_recovery_path_is_used(self):
        checked = []

        def reject_new_signature(bundle):
            checked.append(bundle)
            self.assertFalse(self.backup.exists())
            if bundle == self.old:
                raise RuntimeError('simulated invalid new code signature')
            self.assertEqual(installer.bundle_files(bundle), self.before['files'])

        with patch.object(self, 'check_fixture_signature', reject_new_signature):
            with self.assertRaisesRegex(RuntimeError, 'invalid new code signature'):
                self.promote()
        self.assertEqual(checked, [self.old, self.stage.parent / 'previous-verified.app'])
        self.assertEqual(installer.bundle_files(self.old), self.before['files'])
        self.assertEqual(installer.bundle_files(self.stage), self.after['files'])
        self.assertFalse(self.backup.exists())

    def test_postpromotion_unknown_changes_are_not_overwritten(self):
        original = installer.verify_bundle
        def change_after_promote(bundle, manifest):
            if bundle == self.old and manifest is self.after:
                (bundle / 'concurrent-note.txt').write_text('concurrent user change')
            return original(bundle, manifest)
        with patch.object(installer, 'verify_bundle', side_effect=change_after_promote):
            with self.assertRaises(RuntimeError):
                self.promote()
        self.assertEqual((self.old / 'concurrent-note.txt').read_text(), 'concurrent user change')
        self.assertEqual(installer.bundle_files(self.backup), self.before['files'])

    def test_links_leaving_app_are_rejected(self):
        (self.stage / 'Contents/escape').symlink_to(self.root / 'Applications')
        with self.assertRaises(RuntimeError):
            self.promote()
        self.assertEqual(installer.bundle_files(self.old), self.before['files'])

    def test_owned_relative_library_links_are_preserved(self):
        link = self.stage / 'Contents/MacOS/library-link'
        link.symlink_to('ResearchHelper')
        self.after['files'] = installer.bundle_files(self.stage)
        self.promote()
        self.assertTrue((self.old / 'Contents/MacOS/library-link').is_symlink())

    def test_recorded_manifest_remains_usable_without_old_dmg(self):
        selected = self.authority()
        self.assertEqual(installer.recorded_manifest(selected, self.root), self.before)

    def test_tampered_manifest_is_rejected(self):
        selected = self.authority()
        (selected.parent / 'app-manifest.json').write_text('{}')
        with self.assertRaises(RuntimeError):
            installer.recorded_manifest(selected, self.root)

    def test_manifest_cannot_name_parent_files(self):
        value = dict(self.before, files={'Contents/../outside': '0' * 64})
        selected = self.authority(value)
        with self.assertRaises(RuntimeError):
            installer.recorded_manifest(selected, self.root)

    def test_native_and_backend_processes_each_prevent_updates(self):
        for executable in ('Contents/MacOS/ResearchHelper',
                'Contents/Resources/backend/researchhelper-server/researchhelper-server'):
            with self.subTest(executable=executable), patch.object(installer.subprocess,
                    'check_output', return_value='123 ' + str(self.old / executable)):
                with self.assertRaises(RuntimeError):
                    installer.require_closed(self.old)

    def test_signature_error_retains_concrete_cause(self):
        result = type('SignatureResult', (), dict(returncode=1,
            stderr='resource fork, Finder information, or similar detritus not allowed'))()
        with patch.object(installer.subprocess, 'run', return_value=result):
            with self.assertRaisesRegex(RuntimeError, 'Finder information'):
                installer.signature(self.stage)

    def test_explicit_recovery_does_not_require_or_use_trash(self):
        with patch.object(installer.Path, 'home', side_effect=AssertionError('No Trash access')):
            selected = installer.recovery_directory(self.backup.parent, self.old)
        self.assertEqual(selected, self.backup.parent)
        self.promote()
        self.assertEqual(installer.bundle_files(self.backup), self.before['files'])

    def test_linked_and_overlapping_recovery_paths_are_rejected(self):
        link = self.root / 'linked-recovery'
        link.symlink_to(self.backup.parent, target_is_directory=True)
        for path in (link, self.old, self.old / 'Contents', self.old.parent):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                installer.recovery_directory(path, self.old)
        self.assertEqual(installer.bundle_files(self.old), self.before['files'])

    def test_missing_recovery_is_not_implicitly_created(self):
        missing = self.root / 'not-created'
        with self.assertRaises(RuntimeError):
            installer.recovery_directory(missing, self.old)
        self.assertFalse(missing.exists())


if __name__ == '__main__':
    unittest.main()
