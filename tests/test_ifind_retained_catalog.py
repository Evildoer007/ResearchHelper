"""Replay the retained iFinD business response with a new task binding."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from urllib.parse import parse_qsl, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if importlib.util.find_spec('researchhelper') is None:
    from core.bootstrap import configure_imports
    configure_imports()
from researchhelper.contracts import ContractError, fingerprint
from researchhelper.evidence import (IFIND_REPORT_FIELDS, _filing_catalog, snapshot_record,
    validate_filing_catalog_binding, validate_filing_original_request)

CATALOGUE = ROOT / 'tests/fixtures/ifind-etf-filing-catalogue.json'
CATALOGUE_SHA256 = 'a60616f86da5f1a7ca1893dda2d1efd7037ccf962f0af35455cb35585247fdf8'


class RetainedFilingCatalogTests(unittest.TestCase):
    def setUp(self):
        frozen = CATALOGUE.read_bytes()
        self.assertEqual(hashlib.sha256(frozen).hexdigest(), CATALOGUE_SHA256)
        fixture = json.loads(frozen)
        self.assertEqual(fixture['version'], 1)
        self.provenance = fixture['provenance']
        self.task = dict(id='rh_ifind_catalogue_replay', version=1, cutoff=fixture['cutoff'],
                         question='核对510300.SH公告目录', entry='ETF', intent='综合研究',
                         objects=['510300.SH'], source_records=[], evidence=[], filing_filter_profile_version=1)
        self.source = snapshot_record(self.task, 'ifind', 'report_query', fixture['request'], fixture['response'])
        self.assertEqual(self.source['hash'], self.provenance['business_snapshot_sha256'])
        self.assertEqual(self.source['request_hash'], self.provenance['request_sha256'])
        self.assertNotEqual(self.source['id'], self.provenance['artifact_id'])
        self.source['obtained_at'] = fixture['obtained_at']
        self.task['source_records'].append(self.source)
        self.entry = copy.deepcopy(next(entry for entry in self.source['catalog_entries']
                                        if entry['source_id'] == '5347748122'))

    def tearDown(self):
        self.assertEqual(hashlib.sha256(CATALOGUE.read_bytes()).hexdigest(), CATALOGUE_SHA256)

    def test_complete_retained_catalogue_and_request_are_replayed(self):
        self.assertEqual(self.source['parameters']['codes'], '510300.SH')
        self.assertEqual(self.source['parameters']['functionpara'], {})
        self.assertEqual(len(self.source['catalog_entries']), 36)
        self.assertEqual(self.source['catalog_coverage']['returned_rows'], 36)
        self.assertEqual(self.source['hash'], fingerprint(self.source['snapshot']))
        original_ids = self.source['snapshot']['tables'][0]['table']['seq']
        self.assertEqual([row['source_id'] for row in self.source['catalog_entries']], list(map(str, original_ids)))

    def test_catalog_is_rederived_from_actual_fields(self):
        rebuilt = _filing_catalog(self.task, self.source)
        for key in ('catalog_entries', 'catalog_status', 'catalog_coverage', 'catalog_limitations', 'status'):
            self.assertEqual(rebuilt[key], self.source[key])
        for entry in self.source['catalog_entries']:
            self.assertEqual(validate_filing_catalog_binding(self.task, entry), entry)
            self.assertEqual(set(entry['catalog_ref']['original_fields']), set(IFIND_REPORT_FIELDS))

    def test_unknown_publication_stays_unknown_and_unapproved(self):
        self.assertEqual(self.source['catalog_coverage']['completeness'], '未证实')
        self.assertEqual(self.source['source_check'], '待核验')
        self.assertEqual(self.source['applicability_check'], '待核验')
        for entry in self.source['catalog_entries']:
            self.assertIsNone(entry['published_at'])
            self.assertEqual(entry['publication_precision'], '未知')
            self.assertIn('发布时间缺失、格式或时区不明确', entry['gaps'])
            self.assertEqual(entry['source_check'], '待核验')
            self.assertEqual(entry['applicability_check'], '待核验')
        self.assertFalse(self.task['evidence'])

    def test_original_selection_keeps_bound_id_despite_unknown_publication(self):
        selected = validate_filing_original_request(self.task, {
            'catalog_id': self.source['id'], 'source_id': self.entry['source_id']})
        self.assertEqual(selected, self.entry)
        self.assertTrue(selected['downloadable'])
        self.assertEqual(selected['original_fetch'], 'ifind_temporary_resource')
        self.assertIsNone(selected['published_at'])

    def test_modified_candidate_fields_are_rejected(self):
        for key, value in [('title', '伪造标题'), ('issuer', '510500.SH'),
                           ('report_date', '2026-10-13'), ('published_at', '2026-10-09'),
                           ('downloadable', False)]:
            with self.subTest(key=key):
                entry = copy.deepcopy(self.entry)
                entry[key] = value
                with self.assertRaises(ContractError):
                    validate_filing_catalog_binding(self.task, entry)

    def test_changed_raw_response_cannot_keep_original_hash(self):
        self.task['source_records'][0]['snapshot']['errorcode'] = -4001
        with self.assertRaises(ContractError):
            validate_filing_catalog_binding(self.task, self.entry)

    def test_changed_request_cannot_keep_response_identity(self):
        self.task['source_records'][0]['parameters']['functionpara'] = {'reportType': '901'}
        with self.assertRaises(ContractError):
            validate_filing_catalog_binding(self.task, self.entry)

    def test_other_task_and_other_research_version_are_rejected(self):
        for changes in ({'id': 'another-task'}, {'version': self.task['version'] + 1}):
            with self.subTest(changes=changes):
                task = copy.deepcopy(self.task)
                task.update(changes)
                with self.assertRaises(ContractError):
                    validate_filing_catalog_binding(task, self.entry)

    def test_ambiguous_duplicate_catalog_record_is_rejected(self):
        self.task['source_records'].append(copy.deepcopy(self.source))
        with self.assertRaises(ContractError):
            validate_filing_original_request(self.task, {
                'catalog_id': self.source['id'], 'source_id': self.entry['source_id']})

    def test_unknown_source_and_external_url_are_not_download_instructions(self):
        for params in ({'catalog_id': self.source['id'], 'source_id': 'unknown'},
                       {'catalog_id': self.source['id'], 'source_id': self.entry['source_id'],
                        'url': 'https://www.sse.com.cn/unknown.pdf'}):
            with self.subTest(params=params):
                with self.assertRaises(ContractError):
                    validate_filing_original_request(self.task, params)

    def test_public_resource_locator_contains_no_ephemeral_authentication(self):
        self.assertTrue(self.provenance['url_credentials_removed'])
        redacted = self.source['snapshot']['_researchhelper_privacy']['redacted_url_paths']
        for entry in self.source['catalog_entries']:
            self.assertIn(entry['catalog_ref']['field_mapping']['pdfURL'], redacted)
            for url in (entry['original_url'], entry['catalog_ref']['original_fields']['pdfURL']):
                parsed = urlsplit(url)
                self.assertIsNone(parsed.username)
                self.assertIsNone(parsed.password)
                keys = {name.lower() for name, _ in parse_qsl(parsed.query)}
                self.assertFalse(keys & {'token', 'access_token', 'refresh_token', 'ip', 'account', 'password', 'userid'})

    def test_acquisition_does_not_change_announced_date_or_publication_precision(self):
        for entry in self.source['catalog_entries']:
            raw = entry['catalog_ref']['original_fields']
            self.assertEqual(entry['report_date'], raw['reportDate'])
            self.assertNotEqual(entry['report_date'], self.source['obtained_at'][:10])
            self.assertIsNone(entry['published_at'])


if __name__ == '__main__':
    unittest.main()
