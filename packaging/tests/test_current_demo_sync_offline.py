"""Independent sync safety checks; mocked package receipts are not App acceptance."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('current_demo_sync', ROOT / 'packaging/demo/sync_demo.py')
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)
from artifact_integrity import directory_record, freeze_demo_delta


class CurrentDemoSyncTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / 'ResearchHelper'
        self.root.mkdir()
        (self.root / 'VERSION').write_text('0.1.0\n')
        self.desktop = self.base / 'desktop-demo'
        self.desktop.mkdir()
        self.trash = self.base / 'Trash'
        self.trash.mkdir()
        self.candidate_path = self.root / 'result/build-candidates/fixture/candidate.json'
        self.candidate_path.parent.mkdir(parents=True)
        self.candidate_path.write_text('{}')
        self.source = self.candidate_path.parent / 'demo'
        self.source.mkdir()
        (self.source / 'public').mkdir()
        (self.source / 'index.html').write_text('current demo entry')
        (self.source / 'public/workspace.js').write_text('current workspace')
        self.bind_source()
        self.package_path = self.root / 'result/package.json'
        self.browser_path = self.root / 'result/browser.json'
        shared = {'status': 'scoped_passed', 'candidate': str(self.candidate_path),
                  'native_window_opened': False, 'production_store_touched': False, 'installed': False,
                  'model_calls': 0, 'real_data_requests': 0, 'mount_detached': True}
        self.package = {**shared, 'public_reports': 6}
        for flag in ('headless', 'backend_stopped', 'skill_zip_inventory_verified', 'demo_private_files_absent',
                     'app_complete_inventory_verified', 'vendor_licenses_verified', 'app_private_files_absent',
                     'signature_verified', 'readonly_image_verified', 'development_and_shared_products_denied', 'anaconda_denied'):
            self.package[flag] = True
        self.browser = {**shared, 'backend_mode': 'readonly_dmg', 'system_dialog_presented': False,
                        'bundled_backend_isolated': True, 'signature_verified': True, 'service_stopped': True,
                        'browser': {'status': 'passed', 'errors': [], 'externalRequests': 0, 'headless': True,
                                    'browserClosed': True, 'systemClipboardTouched': False, 'systemPrintOpened': False,
                                    'checks': ['synthetic fixture'], 'screens': ['synthetic.png'],
                                    'syntheticCases': [{'fixture': name, 'id': name, 'version': 1,
                                                       'ledger': {'used': {'model_calls': 0, 'data_requests': 0}}}
                                                      for name in ('mechanism', 'etf')]}}
        self.save_receipts()
        self.targets = (self.root / 'demo', self.desktop)
        for target in self.targets:
            target.mkdir(exist_ok=True)
            (target / 'index.html').write_text('previous retained entry')
            (target / 'public').mkdir()
            (target / 'public/workspace.js').write_text('previous workspace')
            (target / '.local').mkdir()
            (target / '.local/private.sqlite').write_bytes(b'private original')
            (target / 'wrangler.jsonc').write_text('preserved deployment config')
        self.verifier = patch.object(sync, 'verify_current_build', return_value=self.candidate).start()
        self.addCleanup(patch.stopall)
        patch.object(sync, 'DESTINATION', self.desktop).start()

    def bind_source(self, version='0.1.0'):
        manifest = {'source': 'ResearchHelper', 'version': version,
                    'runtime': {'version': version, 'protocol_id': 'researchhelper.module-request'}, 'files': {
                        file.relative_to(self.source).as_posix(): sync.digest(file)
                        for file in self.source.rglob('*') if file.is_file() and file.name != 'manifest.json'}}
        (self.source / 'manifest.json').write_text(json.dumps(manifest))
        (self.candidate_path.parent / 'release-manifest.json').write_text(json.dumps({'version': version}))
        self.candidate = {'payload': str(self.candidate_path.parent),
                          'directory_artifacts': {'demo': directory_record(self.source)}}
        if hasattr(self, 'verifier'):
            self.verifier.return_value = self.candidate

    def save_receipts(self):
        self.package_path.write_text(json.dumps(self.package))
        self.browser_path.write_text(json.dumps(self.browser))

    def run_sync(self):
        return sync.sync_current(self.candidate_path, self.package_path, self.browser_path,
                                 root=self.root, recovery=self.trash)

    def contents(self):
        return [{file.relative_to(target).as_posix(): file.read_bytes() for file in target.rglob('*') if file.is_file()}
                for target in self.targets]

    def test_delta_sync_reuses_local_bytes_but_updates_both_manifests_and_desktop(self):
        import zipfile
        import shutil
        payload = self.candidate_path.parent
        (self.targets[0]/'index.html').write_bytes((self.source/'index.html').read_bytes())
        shutil.copyfile(self.source/'manifest.json', payload/'demo-manifest.json')
        record = freeze_demo_delta(self.source, payload)
        self.candidate['directory_artifacts']['demo'] = record
        with zipfile.ZipFile(record['path']) as zipped:
            self.assertEqual(zipped.namelist(), [record['files']['public/workspace.js']])
        shutil.rmtree(self.source)
        self.run_sync()
        for folder in self.targets:
            for name, value in record['files'].items():
                self.assertEqual(sync.digest(folder/name), value)
            self.assertEqual(sync.digest(folder/'researchhelper-release.json'), record['files']['manifest.json'])
            self.assertEqual((folder/'.local/private.sqlite').read_bytes(), b'private original')

    def test_delta_refuses_a_modified_base_before_writing_either_copy(self):
        payload = self.candidate_path.parent
        (self.targets[0]/'index.html').write_bytes((self.source/'index.html').read_bytes())
        (payload/'demo-manifest.json').write_bytes((self.source/'manifest.json').read_bytes())
        self.candidate['directory_artifacts']['demo'] = freeze_demo_delta(self.source, payload)
        (self.targets[0]/'index.html').write_bytes(b'local edit')
        self.assert_rejected_unchanged()

    def assert_rejected_unchanged(self):
        before = self.contents()
        with self.assertRaises((ValueError, RuntimeError)):
            self.run_sync()
        self.assertEqual(self.contents(), before)

    def test_both_targets_updated_and_private_files_preserved(self):
        before = [sync.untouched_state(target, {'index.html', 'public/workspace.js'}) for target in self.targets]
        result = self.run_sync()
        self.assertEqual(result['status'], 'synced_offline_candidate')
        self.assertEqual(result['version'], '0.1.0')
        self.assertFalse(result['native_ui_verified'])
        self.assertFalse(result['published'])
        self.assertTrue(all(not tree['unexpected'] and not tree['missing']
                            for tree in result['public_after_copy']))
        self.assertEqual(result['files_verified'], 8)
        for index, target in enumerate(self.targets):
            self.assertEqual((target / 'index.html').read_text(), 'current demo entry')
            self.assertEqual((target / 'manifest.json').read_bytes(), (target / 'researchhelper-release.json').read_bytes())
            self.assertEqual(sync.untouched_state(target, {'index.html', 'public/workspace.js', 'manifest.json', 'researchhelper-release.json'}), before[index])
        recovery = Path(result['recovery_directory'])
        self.assertFalse(list(recovery.rglob('*.sqlite')))
        self.assertEqual((recovery / '0/index.html').read_text(), 'previous retained entry')

    def test_unmanaged_public_files_block_both_destinations_before_any_write(self):
        for target, name in zip(self.targets, ('workspace 2.js', 'notes.html')):
            (target / 'public' / name).write_bytes(b'keep these bytes')
        before = self.contents()
        with self.assertRaisesRegex(ValueError, 'public发布目录'):
            self.run_sync()
        self.assertEqual(self.contents(), before)
        receipt = json.loads(next(self.root.glob('result/maintenance/demo-sync/*/receipt.json')).read_text())
        self.assertEqual(receipt['changes'], [])
        self.assertEqual([[entry['path'] for entry in tree['unexpected']]
                          for tree in receipt['public_preflight']], [['workspace 2.js'], ['notes.html']])

    def prepare_generated_copies(self):
        generated = self.source / 'public/demo-data.js'
        previous = b'older generated data'
        generated.write_bytes(previous)
        self.bind_source()
        old = self.run_sync()
        generated.write_bytes(b'newly generated data')
        self.bind_source()
        self.run_sync()
        copies = [target / 'public' / name for target, name in
                  zip(self.targets, ('demo-data 2.js', 'demo-data 10.js'), strict=True)]
        for copy in copies:
            copy.write_bytes(previous)
        return generated, copies, previous, old

    def test_proven_generated_copies_can_be_recovered_even_without_an_update(self):
        _, copies, previous, old = self.prepare_generated_copies()
        result = self.run_sync()
        self.assertEqual(result['changed_files'], 0)
        self.assertEqual(len(result['generated_copies']), 2)
        for path, copy in zip(copies, result['generated_copies'], strict=True):
            self.assertFalse(path.exists())
            self.assertEqual(copy['provenance'], old['receipt'])
            self.assertEqual(Path(copy['recovery']).read_bytes(), previous)
        self.assertFalse(self.run_sync()['recovery_directory'])

    def test_numbered_component_uses_only_its_own_release_history(self):
        component = self.source / 'public/ui/desk-workingpaper.js'
        component.parent.mkdir()
        previous = b'previous research workpaper'
        component.write_bytes(previous)
        self.bind_source()
        old = self.run_sync()
        component.write_bytes(b'current research workpaper')
        self.bind_source()
        self.run_sync()
        copy = self.targets[1] / 'public/ui/desk-workingpaper 2.js'
        copy.write_bytes((self.source / 'public/workspace.js').read_bytes())
        self.assert_rejected_unchanged()
        copy.write_bytes(previous)
        result = self.run_sync()
        self.assertFalse(copy.exists())
        item, = result['generated_copies']
        self.assertEqual(item['provenance'], old['receipt'])
        self.assertEqual(Path(item['recovery']).read_bytes(), previous)

    def test_new_matching_name_with_unknown_content_prevents_all_moves(self):
        _, copies, _, _ = self.prepare_generated_copies()
        copies[1].write_bytes(b'user copy')
        self.assert_rejected_unchanged()
        copies[1].unlink()
        copies[1].symlink_to(copies[0])
        self.assert_rejected_unchanged()
        self.assertTrue(copies[1].is_symlink())

    def test_previous_local_override_is_not_proven_by_a_before_digest(self):
        generated, copies, _, _ = self.prepare_generated_copies()
        local = b'local override, never published'
        (self.targets[1] / 'public/demo-data.js').write_bytes(local)
        for copy in copies:
            copy.unlink()
        generated.write_bytes(b'third generated version')
        self.bind_source()
        self.run_sync()
        copies[1].write_bytes(local)
        self.assert_rejected_unchanged()

    def test_failed_copy_restores_numbered_files_without_overwriting_a_concurrent_file(self):
        for occupied in (False, True):
            with self.subTest(occupied=occupied):
                generated, copies, previous, _ = self.prepare_generated_copies()
                generated.write_bytes(b'the next release')
                self.bind_source()
                commit = sync.commit_file

                def fail_on_desktop(staged, target):
                    if target == self.desktop / 'public/demo-data.js':
                        if occupied:
                            copies[1].write_bytes(b'concurrent user file')
                        raise OSError('injected delivery failure')
                    commit(staged, target)

                existing = set(self.root.glob('result/maintenance/demo-sync/*/receipt.json'))
                with patch.object(sync, 'commit_file', side_effect=fail_on_desktop):
                    with self.assertRaisesRegex(OSError, 'injected delivery failure'):
                        self.run_sync()
                receipt, = set(self.root.glob('result/maintenance/demo-sync/*/receipt.json')) - existing
                record = json.loads(receipt.read_text())
                self.assertEqual([path.read_bytes() for path in copies],
                                 [previous, b'concurrent user file' if occupied else previous])
                self.assertEqual(record['rollback_conflicts'], [str(copies[1])] if occupied else [])
                for target in self.targets:
                    self.assertEqual((target / 'public/demo-data.js').read_bytes(), b'newly generated data')
                if occupied:
                    self.assertEqual(Path(record['generated_copies'][1]['recovery']).read_bytes(), previous)
                for copy in copies:
                    copy.unlink()

    def test_copy_replaced_between_final_check_and_rename_returns_to_its_original_path(self):
        _, copies, previous, _ = self.prepare_generated_copies()
        concurrent = self.base / 'replacement'
        concurrent.write_bytes(b'user replaced the old file')
        replace = os.replace

        def replace_with_race(source, target):
            if source == copies[0]:
                replace(concurrent, source)
            replace(source, target)

        existing = set(self.root.glob('result/maintenance/demo-sync/*/receipt.json'))
        with patch.object(sync.os, 'replace', side_effect=replace_with_race):
            with self.assertRaisesRegex(RuntimeError, '移动期间变化'):
                self.run_sync()
        receipt, = set(self.root.glob('result/maintenance/demo-sync/*/receipt.json')) - existing
        record = json.loads(receipt.read_text())
        self.assertEqual(copies[0].read_bytes(), b'user replaced the old file')
        self.assertEqual(copies[1].read_bytes(), previous)
        self.assertEqual(record['restored_generated_copies'], [str(copies[0])])
        self.assertEqual(record['rollback_conflicts'], [])
        self.assertFalse(Path(record['unverified_moved_copy']['recovery']).exists())

    def test_desktop_only_public_pages_keep_their_original_bytes(self):
        for name in sync.DESKTOP_PUBLIC_PAGES:
            (self.desktop / 'public' / name).write_text('site-owned ' + name)
        result = self.run_sync()
        project, desktop = result['public_after_copy']
        self.assertEqual(project['preserved'], {})
        self.assertEqual(desktop['preserved'], {name: sync.digest(self.desktop / 'public' / name)
                                                for name in sync.DESKTOP_PUBLIC_PAGES})
        self.assertEqual(result['public_preflight'][1]['preserved'], desktop['preserved'])
        (self.root / 'demo/public/introduction.html').write_text('unexpected copy')
        self.assert_rejected_unchanged()

    def test_extra_public_symlink_is_reported_without_following_it(self):
        (self.desktop / 'public/archive').symlink_to(self.desktop / '.local', target_is_directory=True)
        tree = sync.public_inventory(self.desktop, {'public/workspace.js': 'unused'})
        self.assertEqual([(row['path'], row['kind']) for row in tree['unexpected']], [('archive', 'symlink')])
        with self.assertRaisesRegex(ValueError, 'public发布目录'):
            self.run_sync()
        self.assertTrue((self.desktop / 'public/archive').is_symlink())

    def test_unexpected_file_during_copy_rolls_back_managed_files_only(self):
        before = self.contents()
        extra = self.desktop / 'public/workspace 2.js'
        commit = sync.commit_file
        def copy_and_create_extra(staged, target):
            commit(staged, target)
            extra.write_bytes(b'keep')
        with patch.object(sync, 'commit_file', side_effect=copy_and_create_extra):
            with self.assertRaisesRegex(RuntimeError, '复制后public'):
                self.run_sync()
        after = self.contents()
        self.assertEqual(after[1].pop('public/workspace 2.js'), b'keep')
        self.assertEqual(after, before)

    def test_builder_rejects_preexisting_demo_output_before_manifest_creation(self):
        spec = importlib.util.spec_from_file_location('isolated_demo_builder', ROOT / 'packaging/demo/build_demo.py')
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        output = self.base / 'build-output'
        public = output / 'demo/public'
        public.mkdir(parents=True)
        (public / 'index 2.html').write_text('old entry')
        with self.assertRaises(FileExistsError):
            builder.demo(output)
        self.assertEqual([file.name for file in public.iterdir()], ['index 2.html'])
        self.assertFalse((public.parent / 'manifest.json').exists())

    def test_frozen_release_version_controls_demo_validation_and_sync_receipt(self):
        (self.root / 'VERSION').write_text('0.2.0\n')
        self.assertEqual(self.run_sync()['version'], '0.1.0')
        (self.candidate_path.parent / 'release-manifest.json').write_text(json.dumps({'version':'0.2.0'}))
        with self.assertRaisesRegex(ValueError, '清单不一致'):
            self.run_sync()
        self.bind_source('0.2.0')
        self.assertEqual(self.run_sync()['version'], '0.2.0')

    def test_repeat_is_idempotent_without_new_backup(self):
        self.run_sync()
        backups = list(self.trash.iterdir())
        second = self.run_sync()
        self.assertEqual(second['changed_files'], 0)
        self.assertIsNone(second['recovery_directory'])
        self.assertEqual(list(self.trash.iterdir()), backups)

    def test_actual_candidate_verifier_is_not_bypassed(self):
        self.verifier.side_effect = RuntimeError('stale source')
        self.assert_rejected_unchanged()

    def test_stale_failed_or_wrong_scope_receipts_rejected(self):
        for key, value in (('candidate', '/previous/candidate.json'), ('status', 'failed'),
                           ('model_calls', 1), ('real_data_requests', 1), ('installed', True),
                           ('mount_detached', False), ('production_store_touched', True)):
            original = self.package[key]
            with self.subTest(key=key):
                self.package[key] = value
                self.save_receipts()
                self.assert_rejected_unchanged()
            self.package[key] = original

    def test_missing_package_checks_rejected(self):
        self.package['app_complete_inventory_verified'] = False
        self.save_receipts()
        self.assert_rejected_unchanged()

    def test_unclosed_or_failed_browser_rejected(self):
        for key, value in (('errors', ['failed']), ('externalRequests', 1), ('externalRequests', []),
                           ('externalRequests', False),
                           ('browserClosed', False), ('systemPrintOpened', True)):
            original = self.browser['browser'][key]
            with self.subTest(key=key):
                self.browser['browser'][key] = value
                self.save_receipts()
                self.assert_rejected_unchanged()
            self.browser['browser'][key] = original

    def test_missing_fixed_cases_rejected(self):
        self.browser['browser']['syntheticCases'].pop()
        self.save_receipts()
        self.assert_rejected_unchanged()

    def test_private_source_cannot_be_published(self):
        (self.source / 'public/source-settings.json').write_text('must not be published')
        self.bind_source()
        self.assert_rejected_unchanged()

    def test_unknown_source_top_level_rejected(self):
        (self.source / 'extra.py').write_text('not in the release contract')
        self.bind_source()
        self.assert_rejected_unchanged()

    def test_bare_path_validation_blocks_traversal_and_private_fields(self):
        for name in ('../index.html', '/index.html', 'public//index.html', 'public\\index.html',
                     'public/.env.production', 'app/data/task.json', 'public/data/task.json', 'public/tasks.db'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                sync.release_name(name)
        self.assertEqual(sync.release_name('app/data/reports/semi.html'), 'app/data/reports/semi.html')

    def test_changed_source_rejected_before_target_mutation(self):
        (self.source / 'index.html').write_text('changed after acceptance')
        self.assert_rejected_unchanged()

    def test_internal_destination_symlink_rejected(self):
        target = self.desktop / 'public/workspace.js'
        target.unlink()
        target.symlink_to(self.desktop / 'index.html')
        self.assert_rejected_unchanged()

    def test_file_directory_conflict_rejected(self):
        target = self.desktop / 'public/workspace.js'
        target.unlink()
        target.mkdir()
        self.assert_rejected_unchanged()

    def test_error_rolls_back_both_targets(self):
        before = self.contents()
        real_commit = sync.commit_file
        calls = []
        def fail(staged, target):
            calls.append(target)
            if len(calls) == 3:
                raise OSError('simulated save failure')
            real_commit(staged, target)
        with patch.object(sync, 'commit_file', side_effect=fail), self.assertRaises(OSError):
            self.run_sync()
        self.assertEqual(self.contents(), before)
        receipt = next((self.root / 'result/maintenance/demo-sync').glob('*/receipt.json'))
        record = json.loads(receipt.read_text())
        self.assertEqual(record['status'], 'failed')
        self.assertEqual(record['rollback_conflicts'], [])

    def test_concurrent_edit_to_next_target_not_overwritten(self):
        real_commit = sync.commit_file
        changed = self.desktop / 'public/workspace.js'
        calls = []
        def concurrent(staged, target):
            real_commit(staged, target)
            calls.append(target)
            if len(calls) == 1:
                changed.write_text('concurrent user edit')
        with patch.object(sync, 'commit_file', side_effect=concurrent), self.assertRaises(RuntimeError):
            self.run_sync()
        self.assertEqual(changed.read_text(), 'concurrent user edit')
        self.assertEqual((self.targets[0] / 'public/workspace.js').read_text(), 'previous workspace')

    def test_incomplete_placeholder_read_reopens_and_binds_hydrated_inode(self):
        target = self.desktop / 'index.html'
        hydrated = self.base / 'hydrated.html'
        hydrated.write_bytes(b'complete report')
        expected = sync.file_state(hydrated)
        read = sync.digest_stream

        def hydrate(stream):
            if hydrated.exists():
                os.replace(hydrated, target)
                return sync.hashlib.sha256(b'').hexdigest(), 0
            return read(stream)

        with patch.object(sync, 'digest_stream', side_effect=hydrate) as reads:
            self.assertEqual(sync.file_state(target), expected)
        self.assertEqual(reads.call_count, 2)

    def test_persistently_short_reads_cannot_supply_an_empty_digest(self):
        target = self.desktop / 'index.html'
        with patch.object(sync, 'digest_stream', return_value=(sync.hashlib.sha256(b'').hexdigest(), 0)) as reads:
            with self.assertRaisesRegex(ValueError, '完整读取'):
                sync.file_state(target)
        self.assertEqual(reads.call_count, 3)

    def test_full_read_rejects_concurrent_replacement_even_with_identical_bytes(self):
        target = self.desktop / 'index.html'
        replacement = self.base / 'replacement.html'
        replacement.write_bytes(target.read_bytes())
        read = sync.digest_stream

        def replace_after_read(stream):
            result = read(stream)
            os.replace(replacement, target)
            return result

        with patch.object(sync, 'digest_stream', side_effect=replace_after_read):
            with self.assertRaisesRegex(ValueError, '读取期间变化'):
                sync.file_state(target)

    def test_timestamp_normalization_preserves_identical_owned_destination(self):
        target = self.desktop / 'public/workspace.js'
        plan = sync.destination_plan

        def normalize_timestamp(directory, files):
            result = plan(directory, files)
            if directory == self.desktop:
                stat = target.stat()
                os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns - 1000))
                self.assertNotEqual(target.stat().st_mtime_ns, stat.st_mtime_ns)
            return result

        with patch.object(sync, 'destination_plan', side_effect=normalize_timestamp):
            result = self.run_sync()
        self.assertEqual(result['status'], 'synced_offline_candidate')
        self.assertEqual(target.read_text(), 'current workspace')
        backup = Path(result['recovery_directory']) / '1/public/workspace.js'
        self.assertEqual(backup.read_text(), 'previous workspace')

    def test_concurrent_edit_to_committed_file_preserved_during_rollback(self):
        real_commit = sync.commit_file
        changed = self.targets[0] / 'public/workspace.js'
        calls = []
        def concurrent(staged, target):
            calls.append(target)
            if len(calls) == 2:
                changed.write_text('concurrent user edit')
                raise OSError('simulated failure after user edit')
            real_commit(staged, target)
        with patch.object(sync, 'commit_file', side_effect=concurrent), self.assertRaises(OSError):
            self.run_sync()
        self.assertEqual(changed.read_text(), 'concurrent user edit')
        receipt = next((self.root / 'result/maintenance/demo-sync').glob('*/receipt.json'))
        self.assertEqual(json.loads(receipt.read_text())['rollback_conflicts'], [str(changed)])

    def test_changed_receipt_during_staging_blocks_commit(self):
        original = sync.shutil.copyfile
        def change_receipt(source, target, **kwargs):
            result = original(source, target, **kwargs)
            self.package['backend_stopped'] = False
            self.save_receipts()
            return result
        with patch.object(sync.shutil, 'copyfile', side_effect=change_receipt):
            self.assert_rejected_unchanged()

    def permanent_policy(self):
        folder=self.root/'packaging'
        folder.mkdir(exist_ok=True)
        (folder/'release-retention.json').write_text(json.dumps(dict(
            schema='researchhelper.release-retention.v2',macos='current_candidate_only',recovery='permanent')))

    def test_permanent_policy_defaults_to_the_owned_recovery_namespace(self):
        self.permanent_policy()
        original=self.contents()
        result=sync.sync_current(self.candidate_path,self.package_path,self.browser_path,root=self.root)
        backup=Path(result['recovery_directory'])
        self.assertEqual(backup.parent,self.root/'result/demo-sync-recovery')
        self.assertEqual((backup/'0/index.html').read_bytes(),original[0]['index.html'])
        self.assertEqual(list(self.trash.iterdir()),[])
        for target in self.targets:
            self.assertEqual((target/'.local/private.sqlite').read_bytes(),b'private original')
        self.assertEqual(result['status'],'synced_offline_candidate')

    def test_explicit_owned_namespace_is_created_and_remains_idempotent(self):
        recovery=self.root/'result/demo-sync-recovery'
        first=sync.sync_current(self.candidate_path,self.package_path,self.browser_path,root=self.root,recovery=recovery)
        backups=list(recovery.iterdir())
        second=sync.sync_current(self.candidate_path,self.package_path,self.browser_path,root=self.root,recovery=recovery)
        self.assertEqual(Path(first['recovery_directory']).parent,recovery)
        self.assertEqual(second['changed_files'],0)
        self.assertIsNone(second['recovery_directory'])
        self.assertEqual(list(recovery.iterdir()),backups)

    def test_other_in_repository_recovery_paths_cannot_mutate_targets(self):
        original=self.contents()
        for recovery in (self.root,self.root/'demo',self.root/'result/reports',
                         self.root/'result/demo-sync-recovery/nested'):
            with self.subTest(recovery=recovery),self.assertRaises(ValueError):
                sync.sync_current(self.candidate_path,self.package_path,self.browser_path,
                                  root=self.root,recovery=recovery)
            self.assertEqual(self.contents(),original)

    def test_linked_owned_namespace_is_rejected_before_target_mutation(self):
        self.permanent_policy()
        recovery=self.root/'result/demo-sync-recovery'
        recovery.symlink_to(self.trash,target_is_directory=True)
        original=self.contents()
        with self.assertRaises(ValueError):
            sync.sync_current(self.candidate_path,self.package_path,self.browser_path,root=self.root)
        self.assertEqual(self.contents(),original)
        self.assertEqual(list(self.trash.iterdir()),[])

    def test_project_recovery_retains_complete_rollback_after_a_copy_failure(self):
        self.permanent_policy()
        original=self.contents();commit=sync.commit_file;calls=[]
        def fail_second(staged,target):
            calls.append(target)
            if len(calls)==2:raise OSError('Controlled project recovery copy failure')
            commit(staged,target)
        with patch.object(sync,'commit_file',side_effect=fail_second),self.assertRaises(OSError):
            sync.sync_current(self.candidate_path,self.package_path,self.browser_path,root=self.root)
        self.assertEqual(self.contents(),original)
        backup=next((self.root/'result/demo-sync-recovery').iterdir())
        receipt=json.loads((backup/'ResearchHelper-recovery.json').read_text())
        self.assertEqual(receipt['status'],'failed')
        self.assertEqual(receipt['rollback_conflicts'],[])

    def test_legacy_default_uses_only_the_selected_temporary_home_trash(self):
        legacy=self.base/'.Trash';legacy.mkdir()
        with patch.object(sync.Path,'home',return_value=self.base):
            result=sync.sync_current(self.candidate_path,self.package_path,self.browser_path,root=self.root)
        self.assertEqual(Path(result['recovery_directory']).parent,legacy)
        self.assertFalse((self.root/'result/demo-sync-recovery').exists())
