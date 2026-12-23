"""Metadata-only classification cannot retire edited or live deliverables."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from maintenance import retire_release_metadata as cleanup
from maintenance.retire_release_metadata import metadata_only, retire, digest

ROOT = Path(__file__).resolve().parents[1]


class ReleaseMetadataTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='metadata-policy-', dir=ROOT/'result/acceptance')
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)/'project'
        self.folder = self.project/'versions/app/v0.10.0'/('a'*64)
        self.folder.mkdir(parents=True)
        self.recovery = Path(temporary.name)/'recovery'
        self.recovery.mkdir()
        self.owner = dict(filename='ResearchHelper-0.10.0-arm64.dmg', sha256='a'*64, version='0.10.0')
        self.value = dict(self.owner, status='retained_bytes', formal_release_verified=False)
        (self.folder/'artifact.json').write_text(json.dumps(self.value))

    def test_only_known_metadata_is_eligible(self):
        self.assertTrue(metadata_only(self.folder, self.owner))

    def test_archive_directory_privacy_attribute_stays_scoped_to_verified_metadata(self):
        record = self.folder/'artifact.json'
        files = {'artifact.json': digest(record)}
        with patch.object(cleanup.sys, 'platform', 'darwin'), patch.object(cleanup.subprocess, 'check_output') as call:
            call.return_value = f'{self.folder}: com.apple.macl\n'
            self.assertEqual(cleanup._check_backup(self.folder, files), ({}, record.stat().st_size))
            for source, tag in ((record, 'com.apple.macl'), (self.folder, 'com.example.extra')):
                call.return_value = f'{source}: {tag}\n'
                with self.assertRaises(RuntimeError):
                    cleanup._check_backup(self.folder, files)
            call.return_value = f'{self.folder}: com.apple.macl\n'
            with self.assertRaises(RuntimeError):
                cleanup._check_backup(self.folder, files, bundle=True)

    def test_archive_or_unknown_file_is_never_a_metadata_only_folder(self):
        (self.folder/'ResearchHelper-0.10.0-arm64.dmg').write_bytes(b'fixture')
        self.assertFalse(metadata_only(self.folder, self.owner))

    def test_changed_metadata_is_preserved(self):
        self.value['formal_release_verified'] = True
        (self.folder/'artifact.json').write_text(json.dumps(self.value))
        self.assertFalse(metadata_only(self.folder, self.owner))

    def test_linked_metadata_is_preserved(self):
        file = self.folder/'artifact.json'
        file.rename(self.folder.parent/'retained.json')
        file.symlink_to(self.folder.parent/'retained.json')
        self.assertFalse(metadata_only(self.folder, self.owner))

    def test_recovery_move_has_a_saved_receipt_before_and_after_transfer(self):
        stamp = self.folder.stat()
        plan = dict(root=str(self.project), candidate=str(self.project/'candidate.json'), skipped=[],
            targets=[dict(source=str(self.folder), inode=stamp.st_ino, modified_ns=stamp.st_mtime_ns,
                          metadata_sha256=digest(self.folder/'artifact.json'), authority='offline_fixture')])
        with patch('maintenance.retire_release_metadata.inventory', return_value=plan), \
                patch('maintenance.retire_release_metadata.verify_current_build'):
            result = retire(plan['candidate'], self.project, self.recovery)
        record = json.loads(Path(result['receipt']).read_text())
        self.assertEqual(record['status'], 'retired_recoverably')
        self.assertFalse(record['permanent_deletion'])
        self.assertEqual(len(record['moves']), 1)
        self.assertFalse(self.folder.exists())
        self.assertTrue((Path(record['moves'][0]['destination'])/'artifact.json').is_file())


class ProjectSkillRecoveryTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix='researchhelper-profile-')
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.target = self.root/'.skills/researchhelper'
        self.source = self.target.with_name('researchhelper 2')
        self.source.mkdir(parents=True)
        self.link = self.root/'.agents/skills/researchhelper'
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to('../../.skills/researchhelper')
        self.entry = self.source/'SKILL.md'
        self.entry.write_text('controlled Skill')
        manifest = self.source/'manifest.json'
        manifest.write_text(json.dumps(dict(version='0.1.0', project_level=True, offline_default=True,
                                            starts_second_model=False, files={'SKILL.md': digest(self.entry)})))
        self.expected = digest(manifest)
        self.tracked = set()
        self.enterContext(patch.object(cleanup.retention, '_tracked_paths', return_value=self.tracked))

    def plan(self):
        pending = []
        cleanup._verified_skill(self.root, self.expected, pending=pending)
        return pending

    def test_displaced_skill_requires_a_single_exact_untracked_copy(self):
        self.assertEqual(len(self.plan()), 1)
        self.assertFalse(self.target.exists())
        self.tracked.add('.skills/researchhelper 2/SKILL.md')
        with self.assertRaises(RuntimeError):
            self.plan()
        self.tracked.clear()
        other = self.target.with_name('researchhelper 3')
        other.mkdir()
        with self.assertRaises(RuntimeError):
            self.plan()
        other.rmdir()
        self.entry.write_text('user edits')
        with self.assertRaises(RuntimeError):
            self.plan()
        self.assertEqual(self.entry.read_text(), 'user edits')

    def test_wrong_discovery_or_changed_destination_cannot_overwrite_a_directory(self):
        repair, = self.plan()
        self.link.unlink()
        self.link.symlink_to(self.source)
        with self.assertRaises(RuntimeError):
            self.plan()
        self.link.unlink()
        self.link.symlink_to(self.target)
        self.target.mkdir()
        with self.assertRaises(RuntimeError):
            cleanup._restore_skill(self.root, repair)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertTrue(self.entry.exists())

    @unittest.skipUnless(cleanup.sys.platform == 'darwin', 'macOS exclusive rename')
    def test_closeout_recovers_without_deleting_and_rechecks_the_link(self):
        plans = self.plan()
        with (patch.object(cleanup, 'ROOT', self.root),
              patch.object(cleanup, '_upgrade_targets', return_value=plans),
              patch.object(cleanup.retention, '_require_inactive'),
              patch.object(cleanup.subprocess, 'check_output', return_value=b''),
              patch.object(cleanup, '_verified_delivery'),
              patch.object(cleanup.delivery, 'download_inventory', return_value={'copies': []})):
            preview = cleanup.finish_local_upgrade('current', 'install', 'sync')
            self.assertEqual(preview['restorations'], plans)
            self.assertEqual(preview['targets'], [])
            self.assertTrue(self.entry.is_file())
            done = cleanup.finish_local_upgrade('current', 'install', 'sync', apply=True)
        self.assertEqual(done['status'], 'restored')
        self.assertEqual(done['restored'], [str(self.target)])
        self.assertEqual(done['deleted'], [])
        self.assertEqual((self.link/'SKILL.md').read_text(), 'controlled Skill')
        self.assertFalse(self.source.exists())
        self.assertEqual(self.plan(), [])


class InstalledUpgradeTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix='researchhelper-upgrade-check-')
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.backup = self.root/'result/demo-sync-recovery/demo'
        self.backup.mkdir(parents=True)
        self.original = self.backup/'page.html'
        self.original.write_text('old release')
        self.files = {'page.html': digest(self.original)}

    def test_exact_content_only_and_no_links_or_custom_files(self):
        self.assertEqual(cleanup._check_backup(self.backup, self.files), ({}, len('old release')))
        extra = self.backup/'notes.txt'
        extra.write_text('preserve')
        with self.assertRaises(RuntimeError):
            cleanup._check_backup(self.backup, self.files)
        extra.unlink()
        extra.symlink_to(self.original)
        with self.assertRaises(RuntimeError):
            cleanup._check_backup(self.backup, self.files)
        extra.unlink()
        extra.hardlink_to(self.original)
        with self.assertRaises(RuntimeError):
            cleanup._check_backup(self.backup, self.files)
        extra.unlink()
        self.original.write_text('edited')
        with self.assertRaises(RuntimeError):
            cleanup._check_backup(self.backup, self.files)
        self.assertEqual(self.original.read_text(), 'edited')

    def test_recovery_privacy_metadata_is_root_only_and_bound_to_the_release(self):
        manifest = b'{"files":{}}'
        tag = cleanup.hashlib.sha256(manifest).hexdigest()[:12]
        skill = self.root/'result/skill-installation-recovery'/f'ResearchHelper-project-skill-20261220-001122-123456-{tag}'
        demo = self.root/'result/demo-sync-recovery/ResearchHelper-demo-sync-20261220-001122-123456'
        skill.mkdir(parents=True)
        demo.mkdir()
        (skill/'manifest.json').write_bytes(manifest)
        (skill/'SKILL.md').write_text('old')
        receipt = demo/'ResearchHelper-recovery.json'
        info = dict(schema='researchhelper.demo-sync.v2', status='synced_offline_candidate', recovery_directory=str(demo))
        receipt.write_text(json.dumps(info))
        with (patch.object(cleanup, 'ROOT', self.root), patch.object(cleanup.sys, 'platform', 'darwin'),
              patch.object(cleanup.subprocess, 'check_output') as call):
            for directory in (skill, demo):
                files = {p.name:digest(p) for p in directory.iterdir()}
                call.return_value = f'{directory}: com.apple.macl\n'
                self.assertEqual(cleanup._check_backup(directory, files)[0], {})
                with self.assertRaises(RuntimeError):
                    cleanup._check_backup(directory, files, bundle=True)
                call.return_value = f'{directory/next(iter(files))}: com.apple.macl\n'
                with self.assertRaises(RuntimeError):
                    cleanup._check_backup(directory, files)
            receipt.write_text(json.dumps(dict(info, recovery_directory=str(self.backup))))
            (skill/'manifest.json').write_text('changed')
            for directory in (skill, demo, self.backup):
                call.return_value = f'{directory}: com.apple.macl\n'
                with self.assertRaises(RuntimeError):
                    cleanup._check_backup(directory, {p.name:digest(p) for p in directory.iterdir()})

    def test_icloud_pin_is_only_metadata_on_the_verified_old_skill(self):
        skill = self.root/'result/skill-installation-recovery/old'
        skill.mkdir(parents=True)
        item = skill/'page.html'
        item.write_bytes(self.original.read_bytes())
        tag = 'com.apple.fileprovider.pinned#PX'
        with patch.object(cleanup.sys, 'platform', 'darwin'), patch.object(cleanup.subprocess, 'check_output') as call:
            call.side_effect = [f'{item}: {tag}\n', b'1\n']
            self.assertEqual(cleanup._check_backup(skill, self.files), ({}, len('old release')))
            for folder, replies in (
                    (skill, [f'{item}: {tag}\n', b'other']),
                    (skill, [f'{item}: com.example.custom\n']),
                    (skill, [f'{self.original}: {tag}\n']),
                    (self.backup, [f'{self.original}: {tag}\n'])):
                call.side_effect = replies
                with self.assertRaises(RuntimeError):
                    cleanup._check_backup(folder, self.files)

    def test_sync_receipt_is_insufficient_without_the_prior_released_bytes(self):
        current = {'index.html':'new'}
        previous = {'directory_artifacts':{'demo':{'files':{'index.html':'old','manifest.json':'manifest'}}}}
        record = dict(destination=1, file='index.html', before='old', after='new')
        self.assertEqual(cleanup._demo_before_images({'changes':[record]}, previous, current),
                         {'1/index.html':'old'})
        for changes in ({'before':'user edit'}, {'after':'different'}, {'file':'../private'}, {'destination':2}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                cleanup._demo_before_images({'changes':[dict(record, **changes)]}, previous, current)

    def test_current_numbered_demo_asset_requires_planned_path_and_exact_identity(self):
        selected = self.root/'candidate.json'
        released = {'public/demo-data.js': digest(self.original)}
        saved = 'generated-copies/0/public/demo-data 2.js'
        plan = dict(destination=0, file='public/demo-data 2.js', provenance=str(selected),
                    sha256=digest(self.original))
        copy = dict(plan, recovery=str(self.backup/saved))

        def verify(records, plans):
            sync = dict(generated_copies=records, planned_generated_copies=plans)
            return cleanup._generated_demo_backups(self.root, selected, sync, self.backup, released)

        self.assertEqual(verify([copy], [plan]), {saved: digest(self.original)})
        for changes in ({'destination':False}, {'destination':2}, {'file':'public/reports/a 2.html'},
                        {'file':'public/unknown 2.js'}, {'sha256':'edited'}, {'recovery':'/tmp/other'}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                verify([dict(copy, **changes)], [dict(plan, **changes)])
        for records, plans in (([copy], []), ([copy, copy], [plan, plan]), ([copy], [dict(plan, file='other')])):
            with self.assertRaises(RuntimeError):
                verify(records, plans)

    def test_earlier_demo_asset_requires_matching_receipt_and_accepted_release(self):
        selected = self.root/'current.json'
        previous = self.root/'result/build-candidates/20261210-120000-000001/candidate.json'
        prior_sync = self.root/'result/maintenance/demo-sync/20261210-120000-000002/receipt.json'
        acceptance = self.root/'result/acceptance/offline.json'
        for path in (previous, prior_sync, acceptance):
            path.parent.mkdir(parents=True, exist_ok=True)
        manifest = previous.with_name('release-manifest.json')
        original, sha = 'public/demo-data.js', digest(self.original)
        manifest.write_text(json.dumps({'directory_artifacts':{'demo':{'files':{original:sha}}}}))
        acceptance.write_text(json.dumps(dict(status='scoped_passed', candidate=str(previous),
            manifest_sha256=digest(manifest), dataset_parity=True, service_stopped=True,
            mount_detached=True, temporary_research_removed=True)))
        previous.write_text(json.dumps(dict(schema='researchhelper.current-build.v1',
            status='built_local_candidate', manifest_sha256=digest(manifest),
            postbuild_acceptance=dict(status='scoped_passed', path=str(acceptance), sha256=digest(acceptance)))))
        change = dict(destination=1, file=original, after=sha)
        receipt = dict(schema='researchhelper.demo-sync.v2', status='synced_offline_candidate',
                       destinations=['project', 'desktop'], candidate=str(previous),
                       untouched_files_unchanged=True, changes=[change])
        saved = 'generated-copies/1/public/demo-data 2.js'
        plan = dict(destination=1, file='public/demo-data 2.js', provenance=str(prior_sync), sha256=sha)
        sync = dict(destinations=receipt['destinations'], planned_generated_copies=[plan],
                    generated_copies=[dict(plan, recovery=str(self.backup/saved))])

        def verify(**changes):
            prior_sync.write_text(json.dumps({**receipt, **changes}))
            return cleanup._generated_demo_backups(self.root, selected, sync, self.backup, {original:'new'})

        self.assertEqual(verify(), {saved:sha})
        for bad in ({'status':'failed'}, {'destinations':['desktop', 'project']},
                    {'changes':[dict(change, destination=0)]}, {'changes':[dict(change, after='unverified')]}):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                verify(**bad)
        manifest.write_text('{}')
        with self.assertRaises(RuntimeError):
            verify()
        acceptance.unlink()
        with self.assertRaises(RuntimeError):
            verify()

    def test_receipt_must_identify_the_exact_installed_candidate(self):
        directory = self.root/'result/maintenance/app-installation/20261212-234512-456789'
        directory.mkdir(parents=True)
        path = directory/'receipt.json'
        current = self.root/'result/build-candidates/release/candidate.json'
        for state, candidate in [('failed', current), ('installed_verified', current.with_name('older.json'))]:
            path.write_text(json.dumps({'candidate':str(candidate), 'status':state}))
            with self.assertRaises(RuntimeError):
                cleanup._upgrade_receipt(self.root, path, 'app-installation', current, 'installed_verified')

    def recorded_download(self):
        dist = self.root/'dist'
        dist.mkdir()
        canonical = dist/'ResearchHelper-Skill-0.1.0.zip'
        canonical.write_bytes(b'installed package')
        copy = dist/'ResearchHelper-Skill-0.1.0 2.zip'
        copy.write_bytes(b'previous package')
        candidates = self.root/'result/build-candidates'
        selected = candidates/'20261213-002608-050262/candidate.json'
        old = candidates/'20261212-233519-027875/candidate.json'
        old.parent.mkdir(parents=True)
        manifest = old.with_name('release-manifest.json')
        artifact = dict(path=str(self.root/'versions/skill/v0.1.0'/digest(copy)/canonical.name),
                        sha256=digest(copy), bytes=copy.stat().st_size)
        manifest.write_text(json.dumps(dict(artifacts=dict(skill=artifact))))
        accepted = self.root/'result/acceptance/previous/receipt.json'
        accepted.parent.mkdir(parents=True)
        accepted.write_text(json.dumps(dict(status='scoped_passed', candidate=str(old),
            manifest_sha256=digest(manifest), dataset_parity=True, service_stopped=True,
            mount_detached=True, temporary_research_removed=True)))
        old.write_text(json.dumps(dict(schema='researchhelper.current-build.v1', status='built_local_candidate',
            artifacts=dict(skill=artifact), manifest_sha256=digest(manifest),
            postbuild_acceptance=dict(path=str(accepted), status='scoped_passed', sha256=digest(accepted)))))
        current = dict(artifacts=dict(skill=dict(path=str(canonical), sha256=digest(canonical))))
        return selected, current, canonical, copy, accepted

    def test_late_download_requires_accepted_origin_and_intact_current_file(self):
        selected, current, canonical, copy, accepted = self.recorded_download()
        inventory = cleanup.delivery.download_inventory(self.root, canonical.parent)
        def check(tracked=()):
            return cleanup._download_targets(self.root, selected, current, tracked, inventory)
        self.assertEqual([t['path'] for t in check()], [str(copy)])
        with self.assertRaises(RuntimeError):
            check([copy.relative_to(self.root).as_posix()])
        with self.assertRaises(RuntimeError):
            cleanup._download_targets(self.root, selected.parent.with_name('20251201-100000-000000')/'candidate.json',
                                      current, set(), inventory)
        canonical.write_bytes(b'changed')
        with self.assertRaises(RuntimeError):
            check()
        canonical.write_bytes(b'installed package')
        accepted.write_text('{}')
        with self.assertRaises(RuntimeError):
            check()
        self.assertEqual(copy.read_bytes(), b'previous package')

    def test_numbered_copy_is_handled_even_without_an_app_backup(self):
        selected, current, canonical, copy, _ = self.recorded_download()
        inventory = cleanup.delivery.download_inventory(self.root, canonical.parent)
        targets = cleanup._download_targets(self.root, selected, current, set(), inventory)
        with patch.object(cleanup, 'ROOT', self.root), patch.object(cleanup.sys, 'platform', 'darwin'), \
                patch.object(cleanup, '_upgrade_targets', return_value=targets), \
                patch.object(cleanup.retention, '_tracked_paths', return_value=set()), \
                patch.object(cleanup.retention, '_require_inactive'), \
                patch.object(cleanup.subprocess, 'check_output', return_value=''), \
                patch.object(cleanup, '_verified_delivery', return_value=(current, {}, {}, {})):
            self.assertEqual(cleanup.finish_local_upgrade(selected, 'install', 'sync')['status'], 'verified')
            self.assertTrue(copy.exists())
            copy.write_bytes(b'unrecognized')
            with self.assertRaises(RuntimeError):
                cleanup.finish_local_upgrade(selected, 'install', 'sync', apply=True)
            self.assertEqual(copy.read_bytes(), b'unrecognized')
            copy.write_bytes(b'previous package')
            inventory = cleanup.delivery.download_inventory(self.root, canonical.parent)
            targets[:] = cleanup._download_targets(self.root, selected, current, set(), inventory)
            done = cleanup.finish_local_upgrade(selected, 'install', 'sync', apply=True)
            self.assertEqual(done['deleted'], [str(copy)])
            self.assertEqual(json.loads(Path(done['download_receipt']).read_text())['deleted'], [copy.name])
            self.assertFalse(copy.exists())
            self.assertEqual(canonical.read_bytes(), b'installed package')

    def test_reappearing_demo_copy_must_match_again_before_unlink(self):
        target = self.backup/'page 2.html'
        target.write_text('old')
        info = target.stat()
        entry = dict(path=str(target), category='numbered_demo', bytes=info.st_size,
                     record=dict(sha256=digest(target), mtime_ns=info.st_mtime_ns,
                                 inode=info.st_ino, bytes=info.st_size))
        with (patch.object(cleanup, 'ROOT', self.root), patch.object(cleanup.sys, 'platform', 'darwin'),
              patch.object(cleanup, '_upgrade_targets', return_value=[entry]),
              patch.object(cleanup.retention, '_require_inactive'),
              patch.object(cleanup.subprocess, 'check_output', return_value=b''),
              patch.object(cleanup, '_verified_delivery', return_value=({}, {}, {}, {})),
              patch.object(cleanup, '_demo_targets', return_value=[]) as verify):
            with self.assertRaisesRegex(RuntimeError, '副本在核对期间变化'):
                cleanup.finish_local_upgrade('selected', 'install', 'sync', apply=True)
            self.assertTrue(target.exists())
            verify.return_value = [entry]
            result = cleanup.finish_local_upgrade('selected', 'install', 'sync', apply=True)
            self.assertEqual(result['deleted'], [str(target)])
            self.assertFalse(target.exists())
            self.assertEqual(self.original.read_text(), 'old release')

    def test_only_apply_removes_closed_files_and_rechecks_delivery(self):
        target = dict(path=str(self.backup), files=self.files, links={}, bytes=11, category='demo')
        with patch.object(cleanup, 'ROOT', self.root), patch.object(cleanup.sys, 'platform', 'darwin'), \
                patch.object(cleanup, '_upgrade_targets', return_value=[target]), \
                patch.object(cleanup.retention, '_require_inactive'), \
                patch.object(cleanup.subprocess, 'check_output') as opened, \
                patch.object(cleanup, '_verified_delivery') as verify:
            opened.return_value = b'n' + str(self.original).encode()
            with self.assertRaisesRegex(RuntimeError, '使用'):
                cleanup.finish_local_upgrade('current','install','sync',apply=True)
            opened.side_effect = lambda command, **kw: '' if kw.get('text') else b''
            self.assertEqual(cleanup.finish_local_upgrade('current','install','sync')['status'], 'verified')
            self.assertTrue(self.original.exists())
            done = cleanup.finish_local_upgrade('current','install','sync',apply=True)
            self.assertEqual(done['deleted'], [str(self.backup)])
            self.assertFalse(self.backup.exists())
            self.assertEqual(json.loads(Path(done['receipt']).read_text()), done)
            verify.assert_called_once()


if __name__ == '__main__':
    unittest.main()
