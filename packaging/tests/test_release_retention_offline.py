"""New isolated release-retirement safety tests; no production artifacts used."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release_retention as retention
from artifact_integrity import directory_record


class ReleaseRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / 'repo'
        self.root.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        self.trash = Path(self.temp.name) / 'recovery'
        self.trash.mkdir()
        self.current = self.archive(b'current', 'app')
        self.old = self.archive(b'old', 'app')
        self.skill = self.archive(b'current skill', 'skill')
        self.old_skill = self.archive(b'old skill', 'skill')
        self.record = self.root / 'result/build-candidates/current/candidate.json'
        self.record.parent.mkdir(parents=True)
        self.record.write_text('{}')
        (self.root / 'dist').mkdir()
        for file in (self.current, self.skill):
            (self.root / 'dist' / file.name).write_bytes(file.read_bytes())
        self.candidate = {'artifacts': {'dmg': {'path': str(self.current)},
                                        'skill': {'path': str(self.skill)}}}
        self.verifier = patch.object(retention, 'verify_candidate', return_value=self.candidate)
        self.verifier.start()
        self.addCleanup(self.verifier.stop)

    def archive(self, content, kind):
        name = ('ResearchHelper-0.10.0-arm64.dmg' if kind == 'app'
                else 'ResearchHelper-Skill-0.10.0.zip')
        import hashlib
        folder = self.root / 'versions' / kind / 'v0.10.0' / hashlib.sha256(content).hexdigest()
        folder.mkdir(parents=True)
        file = folder / name
        file.write_bytes(content)
        (folder / 'artifact.json').write_text('{}')
        return file

    def inventory(self, **kwargs):
        return retention.inventory(self.root, self.record, **kwargs)

    def test_keeps_current_archives_and_downloads(self):
        plan = self.inventory()
        self.assertEqual({t['path'] for t in plan['targets']}, {str(self.old), str(self.old_skill)})
        result = retention.apply_inventory(plan, recovery=self.trash)
        self.assertEqual(result['moved'], 2)
        self.assertTrue(self.current.is_file())
        self.assertTrue(self.skill.is_file())
        self.assertTrue((self.root / 'dist' / self.current.name).is_file())
        receipt = json.loads(Path(result['receipt']).read_text())
        for move in receipt['moves']:
            self.assertFalse(Path(move['source']).exists())
            self.assertTrue(Path(move['destination']).is_file())
        self.assertFalse(receipt['permanent_deletion'])

    def test_changed_content_aborts_before_any_move(self):
        plan = self.inventory()
        self.old.write_bytes(b'changed')
        with self.assertRaisesRegex(RuntimeError, 'inventory changed'):
            retention.apply_inventory(plan, recovery=self.trash)
        self.assertTrue(self.old_skill.is_file())
        self.assertEqual(list(self.trash.iterdir()), [])

    def test_new_archive_aborts_old_plan(self):
        plan = self.inventory()
        self.archive(b'another old image', 'app')
        with self.assertRaisesRegex(RuntimeError, 'inventory changed'):
            retention.apply_inventory(plan, recovery=self.trash)

    def test_hash_mismatch_is_skipped(self):
        self.old.write_bytes(b'not the recorded hash')
        plan = self.inventory()
        self.assertNotIn(str(self.old), {t['path'] for t in plan['targets']})
        self.assertEqual(len(plan['skipped']), 1)

    def test_tracked_archive_is_not_retired(self):
        subprocess.run(['git', 'add', str(self.old.relative_to(self.root))], cwd=self.root, check=True)
        self.assertNotIn(str(self.old), {t['path'] for t in self.inventory()['targets']})

    def test_cloud_only_index_stops_before_reading_tracked_files(self):
        index = self.root / '.git/index'
        actual_stat = Path.stat

        def placeholder_status(path, *args, **kwargs):
            if path == index:
                return SimpleNamespace(st_flags=0x40000000)
            return actual_stat(path, *args, **kwargs)

        with (patch.object(Path, 'stat', placeholder_status),
              patch.object(subprocess, 'run', return_value=SimpleNamespace(stdout=b'.git/index\n')) as run):
            with self.assertRaisesRegex(RuntimeError, 'Git索引仍是iCloud占位'):
                self.inventory()
        self.assertEqual(run.call_count, 1)
        self.assertTrue(self.old.is_file())

    def test_tracking_timeout_leaves_older_archives_intact(self):
        results = [SimpleNamespace(stdout=b'.git/index\n'), subprocess.TimeoutExpired(['git', 'ls-files'], 5)]
        with patch.object(subprocess, 'run', side_effect=results) as run:
            with self.assertRaisesRegex(RuntimeError, '核对Git跟踪状态超时'):
                self.inventory()
        self.assertEqual(run.call_args.kwargs['timeout'], 5)
        self.assertTrue(self.old.is_file())

    def test_linked_archive_root_rejected(self):
        base = self.root / 'versions/app'
        base.rename(self.root / 'saved-app')
        base.symlink_to(self.root / 'saved-app', target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, 'Archive directory'):
            self.inventory()

    def test_recovery_inside_repository_rejected(self):
        recovery = self.root / 'backup'
        recovery.mkdir()
        with self.assertRaisesRegex(RuntimeError, 'outside'):
            retention.apply_inventory(self.inventory(), recovery=recovery)
        self.assertTrue(self.old.is_file())

    def test_invalid_current_candidate_never_cleans(self):
        with patch.object(retention, 'verify_candidate', side_effect=RuntimeError('bad current candidate')):
            with self.assertRaisesRegex(RuntimeError, 'bad current'):
                self.inventory()
        self.assertTrue(self.old.is_file())

    def test_independent_other_platform_download_keeps_its_skill(self):
        folder = self.root / 'result/windows-candidate'
        folder.mkdir()
        (folder / self.old_skill.name).write_bytes(self.old_skill.read_bytes())
        self.assertNotIn(str(self.old_skill), {t['path'] for t in self.inventory()['targets']})

    def test_old_demo_requires_exact_manifest_and_retains_receipt(self):
        record = self.root / 'result/build-candidates/old/candidate.json'
        demo = record.parent / 'demo'
        demo.mkdir(parents=True)
        (demo / 'manifest.json').write_text('{}')
        (demo / 'index.html').write_text('<h1>old generated demo</h1>')
        record.write_text(json.dumps({'directory_artifacts': {'demo': directory_record(demo)}}))
        plan = self.inventory(include_old_demos=True)
        self.assertIn(str(demo), {t['path'] for t in plan['targets']})
        retention.apply_inventory(plan, recovery=self.trash)
        self.assertTrue(record.is_file())
        self.assertFalse(demo.exists())

    def test_cloud_only_receipt_does_not_block_local_demo_inventory(self):
        cloud = self.record.parent.parent / 'cloud/candidate.json'
        cloud.parent.mkdir()
        cloud.write_text('{}')
        local = self.record.parent.parent / 'local/candidate.json'
        demo = local.parent / 'demo'
        demo.mkdir(parents=True)
        (demo / 'manifest.json').write_text('{}')
        local.write_text(json.dumps({'directory_artifacts': {'demo': directory_record(demo)}}))
        read_text = Path.read_text

        def read_local(path, *args, **kwargs):
            self.assertNotEqual(path, cloud, 'a cloud-only receipt must never trigger a content read')
            return read_text(path, *args, **kwargs)

        with (patch.object(retention, '_is_cloud_placeholder', side_effect=lambda path: path == cloud),
              patch.object(Path, 'read_text', read_local)):
            plan = self.inventory(include_old_demos=True)
        self.assertIn(str(demo), {item['path'] for item in plan['targets']})
        self.assertIn(str(cloud), {item['path'] for item in plan['skipped']})
        self.assertTrue(cloud.is_file())

    def test_numbered_archive_authority_skips_cloud_only_history(self):
        from reconcile_delivery import _archive_authority

        value = retention.digest(self.old)
        artifact = dict(path=str(self.old), sha256=value, bytes=self.old.stat().st_size)
        records = self.record.parent.parent
        local = records / 'older-local/candidate.json'
        local.parent.mkdir()
        manifest = local.with_name('release-manifest.json')
        manifest.write_text(json.dumps({'artifacts': {'dmg': artifact}}))
        local.write_text(json.dumps({'schema': 'researchhelper.current-build.v1',
            'manifest_sha256': retention.digest(manifest), 'artifacts': {'dmg': artifact}}))
        cloud = records / 'z-cloud-receipt/candidate.json'
        cloud.parent.mkdir()
        cloud.write_text(local.read_text())
        newer = records / 'y-cloud-manifest/candidate.json'
        newer.parent.mkdir()
        newer.write_text(local.read_text())
        cloud_manifest = newer.with_name('release-manifest.json')
        cloud_manifest.write_text(manifest.read_text())
        unavailable = {cloud, cloud_manifest}
        original_open = Path.open

        def open_local(path, *args, **kwargs):
            self.assertNotIn(path, unavailable, 'historical lookup would block on a cloud-only file')
            return original_open(path, *args, **kwargs)

        with (patch.object(retention, '_is_cloud_placeholder', side_effect=unavailable.__contains__),
              patch.object(Path, 'open', open_local)):
            authority = _archive_authority(self.old, self.old.name, self.root, value)
        self.assertEqual(authority, str(local))

    def test_routine_retirement_binds_both_archives_without_reading_unrelated_candidates(self):
        record = self.record.parent.parent / 'previous/candidate.json'
        demo = record.parent / 'demo'
        demo.mkdir(parents=True)
        (demo / 'manifest.json').write_text('{}')
        (demo / 'index.html').write_text('previous demo')
        artifacts = {role: dict(path=str(path), sha256=retention.digest(path), bytes=path.stat().st_size)
                     for role, path in [('dmg', self.old), ('skill', self.old_skill)]}
        release = dict(platform='macos', artifacts=artifacts, directory_artifacts={'demo': directory_record(demo)})
        manifest = record.with_name('release-manifest.json')
        manifest.write_text(json.dumps(release))
        sha = retention.digest(manifest)
        record.write_text(json.dumps(dict(release, schema='researchhelper.current-build.v1',
            status='built_local_candidate', manifest_sha256=sha)))
        self.candidate.update(previous_artifacts=[str(self.old), str(self.old_skill)],
                              previous_macos_candidate=dict(path=str(record), manifest_sha256=sha))
        glob = Path.glob
        def checked_glob(path, pattern):
            if path == self.record.parent.parent:
                self.fail('routine retirement scanned unrelated candidates')
            return glob(path, pattern)
        with patch.object(Path, 'glob', checked_glob):
            plan = self.inventory(replaced_only=True, include_old_demos=True)
            self.assertEqual({item['path'] for item in plan['targets']}, {str(p) for p in (self.old, self.old_skill, demo)})
            self.candidate['previous_artifacts'].remove(str(self.old_skill))
            with self.assertRaisesRegex(RuntimeError, '被替换'):
                self.inventory(replaced_only=True, include_old_demos=True)
            self.candidate['previous_artifacts'].append(str(self.old_skill))
            manifest.write_text(json.dumps(release) + ' ')
            with self.assertRaisesRegex(RuntimeError, '冻结发布清单'):
                retention.apply_inventory(plan, recovery=self.trash)
            self.assertTrue(self.old.is_file())
            self.assertTrue(self.old_skill.is_file())
            manifest.write_text(json.dumps(release))
            with patch.object(retention, 'permanent_cleanup_enabled', return_value=True):
                result = retention.apply_inventory(plan)
            self.assertEqual(result['deleted'], 3)
            self.assertTrue(self.current.is_file())
            self.assertTrue(self.skill.is_file())
            self.assertTrue(record.is_file())
            self.assertFalse(demo.exists())

    def test_extra_demo_file_preserves_entire_demo(self):
        record = self.root / 'result/build-candidates/old/candidate.json'
        demo = record.parent / 'demo'
        demo.mkdir(parents=True)
        (demo / 'manifest.json').write_text('{}')
        record.write_text(json.dumps({'directory_artifacts': {'demo': directory_record(demo)}}))
        (demo / 'research.sqlite').write_bytes(b'original research')
        plan = self.inventory(include_old_demos=True)
        self.assertNotIn(str(demo), {t['path'] for t in plan['targets']})
        self.assertTrue(plan['skipped'])

    def test_diagnostic_images_only_by_explicit_option(self):
        file = self.root / 'result/acceptance/old/failed-default-filesystem.dmg'
        file.parent.mkdir(parents=True)
        file.write_bytes(b'failed test image')
        self.assertNotIn(str(file), {t['path'] for t in self.inventory()['targets']})
        self.assertIn(str(file), {t['path'] for t in self.inventory(include_test_images=True)['targets']})

    def test_missing_policy_does_not_retire(self):
        self.assertEqual(retention.retire_after_build(self.root, self.record)['status'], 'policy_not_configured')
        self.assertTrue(self.old.is_file())

    def test_invalid_policy_does_not_retire(self):
        folder = self.root / 'packaging'
        folder.mkdir()
        (folder / 'release-retention.json').write_text('{"recovery":"delete everything"}')
        with self.assertRaisesRegex(RuntimeError, 'Unknown release retention'):
            retention.retire_after_build(self.root, self.record)
        self.assertTrue(self.old.is_file())

    def test_macos_policy_does_not_touch_windows(self):
        folder = self.root / 'packaging'
        folder.mkdir()
        (folder / 'release-retention.json').write_text(json.dumps({
            'schema': 'researchhelper.release-retention.v1',
            'macos': 'current_candidate_only', 'recovery': 'trash'}))
        with patch.object(retention.sys, 'platform', 'win32'):
            self.assertEqual(retention.retire_after_build(self.root, self.record)['status'], 'macos_policy_not_applicable')
        self.assertTrue(self.old.is_file())

    def test_old_bundle_is_owned_and_internal_links_move_together(self):
        import plistlib
        app = self.root / 'versions/app/v0.9.0/ResearchHelper.app'
        (app / 'Contents/MacOS').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({
            'CFBundleName': 'ResearchHelper', 'CFBundleExecutable': 'ResearchHelper'}))
        (app / 'Contents/MacOS/ResearchHelper').write_bytes(b'compiled fixture')
        (app / 'Contents/current').symlink_to('MacOS/ResearchHelper')
        plan = self.inventory(include_old_apps=True)
        self.assertIn(str(app), {t['path'] for t in plan['targets']})
        retention.apply_inventory(plan, recovery=self.trash)
        self.assertFalse(app.exists())

    def test_bundle_linking_outside_is_not_retired(self):
        import plistlib
        app = self.root / 'versions/app/v0.9.0/ResearchHelper.app'
        (app / 'Contents/MacOS').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({
            'CFBundleName': 'ResearchHelper', 'CFBundleExecutable': 'ResearchHelper'}))
        (app / 'Contents/MacOS/ResearchHelper').write_bytes(b'compiled fixture')
        (app / 'Contents/external').symlink_to(self.current)
        plan = self.inventory(include_old_apps=True)
        self.assertNotIn(str(app), {t['path'] for t in plan['targets']})
        self.assertTrue(plan['skipped'])

    def test_opt_in_build_retires_only_after_current_commit(self):
        self.verifier.stop()
        import build_current as delivery
        from tests.test_current_delivery_offline import CurrentDeliveryTests
        fixture = CurrentDeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        subprocess.run(['git', 'init', '-q', str(fixture.root)], check=True)
        recovery = fixture.root.parent / (fixture.root.name + '-recovery')
        recovery.mkdir()
        self.addCleanup(lambda: __import__('shutil').rmtree(recovery))
        def builder(**kwargs):
            built = fixture.builder(**kwargs)
            (fixture.root / 'packaging/release-retention.json').write_text(json.dumps({
                'schema': 'researchhelper.release-retention.v1',
                'macos': 'current_candidate_only', 'recovery': 'trash'}))
            return built
        actual_apply = retention.apply_inventory
        with patch.object(delivery, 'verify_release_binding'), patch.object(retention, 'apply_inventory',
                side_effect=lambda plan: actual_apply(plan, recovery=recovery)), patch.object(
                retention, '_bounded_retirement', side_effect=lambda root, record, **kw: retention._retire_now(root, record)):
            result = delivery.build_current(fixture.root, builder=builder)
            record = Path(result['payload']) / 'candidate.json'
            self.assertEqual(delivery.verify_current_build(record, fixture.root), result)
        self.assertEqual(result['release_retirement']['status'], 'retired_recoverably')
        self.assertEqual(result['release_retirement']['moved'], 1)
        self.assertFalse(Path(result['previous_artifacts'][0]).exists())
        self.assertTrue(all(Path(item['path']).is_file() for item in result['artifacts'].values()))


if __name__ == '__main__':
    unittest.main()
