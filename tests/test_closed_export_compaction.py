"""Export compression never needs permission to remove an occupied database."""
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from maintenance.compact_acceptance import compact_closed_exports
from tests import read_retained_export, read_retained_json


class ClosedExportCompactionTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name).resolve();self.folder=self.root/'result/acceptance/autonomous-data-phase-fixture'
        self.folder.mkdir(parents=True)
        self.task=json.dumps(dict(id='closed_fixture',status='已取消',text='原始材料。'*20000)).encode()
        (self.folder/'task.json').write_bytes(self.task)
        self.receipt=dict(task_id='closed_fixture',status='data_phase_incomplete',owned_runtime_closed=True,
            production_unchanged=True,source_unchanged=False)
        (self.folder/'receipt.json').write_text(json.dumps(self.receipt))
        (self.folder/'store').mkdir();(self.folder/'store/researchhelper.sqlite3').write_bytes(b'untouched database')

    def check(self,returncode=1,stdout=b''):
        return patch('maintenance.compact_acceptance.subprocess.run',return_value=type('Probe',(),
            dict(returncode=returncode,stdout=stdout))())

    def test_failed_freeze_stays_failed_and_original_export_is_exactly_recoverable(self):
        receipt=(self.folder/'receipt.json').read_bytes()
        with self.check() as probe:result=compact_closed_exports(self.folder,root=self.root)
        self.assertEqual(gzip.decompress((self.folder/'task.json.gz').read_bytes()),self.task)
        self.assertFalse((self.folder/'task.json').exists())
        self.assertEqual((self.folder/'receipt.json').read_bytes(),receipt)
        self.assertEqual((self.folder/'store/researchhelper.sqlite3').read_bytes(),b'untouched database')
        self.assertFalse(result['store_touched']);self.assertGreater(result['saved_bytes'],0)
        self.assertTrue(all('store' not in call.args[0][-1] for call in probe.call_args_list))

    def with_report(self, *, suffix=b''):
        value = dict(title='存档报告', figures=[{'y': 0.25}], note='中文正文' * 200)
        content = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + suffix
        task = dict(json.loads(self.task), pending_content=value)
        (self.folder/'task.json').write_text(json.dumps(task, ensure_ascii=False))
        (self.folder/'report.json').write_bytes(content)
        return content

    def test_recover_exact_report_only_from_an_identical_checkpoint(self):
        body = self.with_report()
        with self.check():
            summary = compact_closed_exports(self.folder, root=self.root)
        self.assertFalse((self.folder/'report.json.gz').exists())
        self.assertFalse((self.folder/'report.json').exists())
        self.assertEqual(read_retained_export(self.folder/'report.json'), body)
        mapping = self.folder/'report-storage.json'
        self.assertEqual(read_retained_json(self.folder/'report.json'), json.loads(body))
        self.assertEqual(summary['compressed_bytes'],
                         (self.folder/'task.json.gz').stat().st_size + mapping.stat().st_size)
        metadata = json.loads(mapping.read_bytes())
        metadata['sha256']['report.json'] = '0' * 64
        mapping.write_text(json.dumps(metadata))
        with self.assertRaises(ValueError):
            read_retained_export(self.folder/'report.json')

    def test_same_json_with_different_bytes_keeps_an_independent_copy(self):
        body = self.with_report(suffix=b'\n')
        with self.check():
            compact_closed_exports(self.folder, root=self.root)
        self.assertFalse((self.folder/'report-storage.json').exists())
        self.assertEqual(gzip.decompress((self.folder/'report.json.gz').read_bytes()), body)

    def test_changed_archive_never_supplies_a_checkpoint_report(self):
        self.with_report()
        with self.check():
            compact_closed_exports(self.folder, root=self.root)
        (self.folder/'task.json.gz').write_bytes(gzip.compress(self.task))
        with self.assertRaisesRegex(ValueError, '不一致'):
            read_retained_json(self.folder/'report.json')

    def test_reject_dangling_recovery_mapping_and_keep_both_originals(self):
        body = self.with_report()
        (self.folder/'report-storage.json').symlink_to(self.root/'missing')
        with self.check(), self.assertRaises(ValueError):
            compact_closed_exports(self.folder, root=self.root)
        self.assertTrue((self.folder/'task.json').is_file())
        self.assertEqual((self.folder/'report.json').read_bytes(), body)

    def test_report_mutation_during_staging_preserves_both_raw_files(self):
        self.with_report()
        from maintenance.compact_acceptance import _stage_exports

        def alter(*args):
            result = _stage_exports(*args)
            (self.folder/'report.json').write_bytes(b'changed')
            return result

        with self.check(), patch('maintenance.compact_acceptance._stage_exports', side_effect=alter):
            with self.assertRaisesRegex(ValueError, '发生变化'):
                compact_closed_exports(self.folder, root=self.root)
        self.assertTrue((self.folder/'task.json').exists())
        self.assertEqual((self.folder/'report.json').read_bytes(), b'changed')
        self.assertFalse((self.folder/'task.json.gz').exists())

    def test_open_export_is_not_removed_or_compressed(self):
        with self.check(0,b'open file'):
            with self.assertRaises(ValueError):compact_closed_exports(self.folder,root=self.root)
        self.assertEqual((self.folder/'task.json').read_bytes(),self.task)
        self.assertFalse((self.folder/'task.json.gz').exists())

    def test_running_task_is_not_accepted_even_with_an_old_closed_receipt(self):
        (self.folder/'task.json').write_text(json.dumps(dict(id='closed_fixture',status='运行中')))
        with self.check(),self.assertRaises(ValueError):compact_closed_exports(self.folder,root=self.root)

    def test_javascript_fixture_keeps_export_at_its_original_path(self):
        tests = self.root / 'tests'
        tests.mkdir()
        (tests / 'replay.mjs').write_text(f"const fixture = 'result/acceptance/{self.folder.name}/task.json';")
        with self.assertRaisesRegex(ValueError, '仍被回归引用'):
            compact_closed_exports(self.folder, root=self.root)
        self.assertEqual((self.folder / 'task.json').read_bytes(), self.task)
        self.assertFalse((self.folder / 'task.json.gz').exists())

    def test_unknown_directory_and_existing_archive_are_not_overwritten(self):
        (self.folder/'task.json.gz').write_bytes(b'existing')
        with self.check(),self.assertRaises(ValueError):compact_closed_exports(self.folder,root=self.root)
        self.assertEqual((self.folder/'task.json.gz').read_bytes(),b'existing')
        with self.assertRaises(ValueError):compact_closed_exports(self.root,root=self.root)
