"""A local PDF parse retains acquisition lineage without approving any fact."""
import base64
import copy
from contextlib import closing, contextmanager
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import ROOT
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, fingerprint
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import candidate_evidence, current_original_reference
from researchhelper.financial_sources import financial_table_candidates, original_date_anchors

FIXTURE = Path(__file__).parent / 'fixtures/financial-original.json.gz'


class OriginalReparseLineageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_hash = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
        fixture = json.loads(gzip.decompress(FIXTURE.read_bytes()))
        cls.before = fixture['task']
        cls.delivery_snapshot = None
        cls.spec = fixture['financial_specs'][0]
        cls.prior = next(row for row in cls.before['source_records'] if row['kind'] == 'filing')
        cls.prior_reference = current_original_reference(cls.before, cls.prior)
        if cls.prior_reference is None:
            raise AssertionError('Fixture must retain its independently verifiable download receipt')
        folder = tempfile.TemporaryDirectory(prefix='original-lineage-', dir=ROOT / 'result/acceptance')
        cls.addClassCleanup(folder.cleanup)
        cls.agent = ResearchAgent(ResearchArchive(Path(folder.name)), ROOT, offline=True)
        cls.addClassCleanup(cls.agent.close_runtime)
        cls.agent.archive.save(cls.before)
        payload = base64.b64decode(cls.prior['snapshot']['material']['original_base64'], validate=True)
        cls.original_id = cls.agent.archive.retain_original(cls.before, 'filing',
            cls.prior['snapshot']['material']['name'], payload, cls.prior['directory'])
        with patch('socket.socket.connect', side_effect=AssertionError('No external request')):
            cls.after = cls.agent.retry_original(cls.before['id'], cls.original_id)
        cls.current_id = cls.after['source_records'][-1]['id']

    @classmethod
    def tearDownClass(cls):
        assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == cls.fixture_hash

    def setUp(self):
        self.task = copy.deepcopy(self.after)
        self.current = next(row for row in self.task['source_records'] if row['id'] == self.current_id)
        self.parent = next(row for row in self.task['source_records'] if row['id'] == self.prior['id'])

    def reference(self):
        return current_original_reference(self.task, self.current)

    def test_local_retry_preserves_the_original_time_and_spending(self):
        expected = dict(self.prior_reference, artifact_id=self.current['id'], snapshot_hash=self.current['hash'])
        self.assertEqual(self.reference(), expected)
        self.assertEqual(self.current['obtained_at'], self.prior['obtained_at'])
        self.assertEqual(self.after['ledger'], self.before['ledger'])
        self.assertEqual(self.parent, self.prior)
        self.assertNotIn('acquisition', self.current)
        self.assertEqual(self.current['stages']['source_check'], '待核验')
        self.assertEqual(self.current['stages']['applicability_check'], '待核验')

    def test_financial_amount_still_requires_original_verification(self):
        material = self.current['snapshot']['material']
        view = dict(id=self.current['id'], kind='filing', snapshot_hash=self.current['hash'], parts=material['parts'])
        choices = financial_table_candidates(self.task, self.current, view, maximum=64)['cells']
        cell = next(row for row in choices if row['metric'] == 'revenue'
                    and row['proposal_fields']['period'] == self.spec['period'])
        spec = dict(copy.deepcopy(self.spec), artifact_id=self.current['id'], availability=self.reference())
        spec.update(cell['proposal_fields'])
        anchor = next(row for row in original_date_anchors(view)
                      if row['date'] == spec['observation_date']
                      and row['part'] == self.spec['record_locator']['period_part'])
        spec['record_locator'].update(period_part=anchor['part'], period_quote=anchor['quote'])
        for basis in spec['calculation_context_basis'].values():
            basis.update(artifact_id=self.current['id'], snapshot_hash=self.current['hash'])
        column = spec['record_locator']['financial_column']
        spec['reporting_period_basis'] = dict(kind='material', artifact_id=self.current['id'],
            snapshot_hash=self.current['hash'], part=column['header_part'], quote=column['header_quote'])
        evidence = candidate_evidence(self.task, self.current, spec)
        self.assertEqual(evidence['source_check'], '通过')
        self.assertEqual(evidence['applicability_check'], '待核验')
        self.assertFalse(self.task['evidence'])

    def test_repeated_retry_does_not_add_a_new_dependency_or_charge(self):
        with patch('socket.socket.connect', side_effect=AssertionError('No external request')):
            result = self.agent.retry_original(self.after['id'], self.original_id)
        self.assertEqual(result, self.after)
        current = next(row for row in result['source_records'] if row['id'] == self.current_id)
        self.assertEqual(current_original_reference(result, current), self.reference())

    def test_without_the_actual_download_receipt_reparse_cannot_approve_availability(self):
        self.parent.pop('acquisition')
        self.assertIsNone(self.reference())

    def test_history_or_another_task_or_version_cannot_reuse_current_availability(self):
        for key, value in (('research_mode', 'historical'), ('id', 'another-task'), ('version', 2)):
            task = dict(self.task, **{key: value})
            with self.subTest(field=key):
                self.assertIsNone(current_original_reference(task, self.current))

    def test_ambiguous_missing_or_cyclic_parent_is_rejected(self):
        for variant in ('missing', 'duplicate', 'cycle'):
            task = copy.deepcopy(self.task)
            current = next(row for row in task['source_records'] if row['id'] == self.current_id)
            if variant == 'missing':
                task['source_records'] = [row for row in task['source_records'] if row['id'] != self.prior['id']]
            elif variant == 'duplicate':
                task['source_records'].append(copy.deepcopy(self.prior))
            else:
                current['local_reparse']['previous_artifact_id'] = current['id']
                current['local_reparse']['previous_snapshot_hash'] = current['hash']
            with self.subTest(variant=variant):
                self.assertIsNone(current_original_reference(task, current))

    def test_changed_source_binding_snapshot_or_parse_time_is_rejected(self):
        variants = [dict(source='other'), dict(obtained_at='2026-10-20T00:00:00+00:00'),
                    dict(parameters={}), dict(status='解析受限'), dict(hash='changed')]
        for values in variants:
            self.current.update(values)
            with self.subTest(fields=tuple(values)):
                self.assertIsNone(self.reference())
            self.setUp()
        for timestamp in ('2000-01-01T00:00:00+00:00', '2999-01-01T00:00:00+00:00', 'invalid'):
            self.current['local_reparse']['reparsed_at'] = timestamp
            with self.subTest(timestamp=timestamp):
                self.assertIsNone(self.reference())

    def test_changed_bytes_cannot_inherit_the_original_download(self):
        material = self.current['snapshot']['material']
        raw = base64.b64decode(material['original_base64'], validate=True) + b'changed'
        material['original_base64'] = base64.b64encode(raw).decode()
        material['hash'] = hashlib.sha256(raw).hexdigest()
        self.current['hash'] = fingerprint(self.current['snapshot'])
        self.assertIsNone(self.reference())

    def test_edited_parse_still_cannot_approve_a_number_against_original_bytes(self):
        part = next(row for row in self.current['snapshot']['material']['parts']
                    if row['locator'] == self.spec['record_locator']['part'])
        part['text'] = part['text'].replace(self.spec['raw_token'], '1.00')
        self.current['hash'] = fingerprint(self.current['snapshot'])
        reference = self.reference()
        self.assertIsNotNone(reference)  # Availability alone never approves an amount.
        spec = dict(copy.deepcopy(self.spec), artifact_id=self.current['id'], availability=reference,
                    raw_token='1.00', raw_value=1, value=1, text='营业收入1.00元')
        with self.assertRaises(ContractError):
            candidate_evidence(self.task, self.current, spec)

    def render_delivery(self):
        """Render the real filing once, before branching into independent archive mutations."""
        folder = tempfile.TemporaryDirectory(prefix='frozen-original-', dir=ROOT / 'result/acceptance')
        self.addClassCleanup(folder.cleanup)
        archive = ResearchArchive(Path(folder.name))
        agent = ResearchAgent(archive, ROOT, offline=True)
        try:
            task = copy.deepcopy(self.after)
            task['revision'] = 0
            task['ledger']['limits']['seconds'] = 1200
            archive.save(task)
            material = self.prior['snapshot']['material']
            payload = base64.b64decode(material['original_base64'], validate=True)
            original_id = archive.retain_original(task, 'filing', material['name'], payload, self.prior['directory'])
            host = json.loads(gzip.decompress(FIXTURE.read_bytes()))['host_proposal']
            host['data_requests'] = []
            delivered = agent.start(task['id'], host)
            self.assertTrue(delivered.get('delivery'), delivered.get('error'))
            return archive, delivered, original_id
        finally:
            agent.close_runtime()

    @contextmanager
    def frozen_copy(self):
        if self.delivery_snapshot is None:
            type(self).delivery_snapshot = self.render_delivery()
        original, delivered, original_id = self.delivery_snapshot
        with tempfile.TemporaryDirectory(prefix='original-branch-', dir=ROOT / 'result/acceptance') as work:
            archive = ResearchArchive(Path(work))
            with closing(original.connect()) as source, closing(archive.connect()) as target:
                source.backup(target)
            agent = ResearchAgent(archive, ROOT, offline=True)
            try:
                self.assertEqual(fingerprint(archive.get(delivered['id'])), fingerprint(delivered))
                yield agent, copy.deepcopy(delivered), original_id
            finally:
                agent.close_runtime()

    def test_delivered_report_retry_keeps_the_task_and_report_unchanged(self):
        with self.frozen_copy() as (agent, delivered, original_id):
            report = agent.archive.report(delivered['id'], delivered['version'])
            with patch('socket.socket.connect', side_effect=AssertionError('No external request')):
                result = agent.retry_original(delivered['id'], original_id)
            self.assertEqual([row['id'] for row in result.get('pending_source_records', [])], [])
            self.assertEqual(fingerprint(result), fingerprint(delivered))
            self.assertEqual(fingerprint(agent.archive.get(delivered['id'])), fingerprint(delivered))
            self.assertEqual(agent.archive.report(delivered['id'], delivered['version'])['digest'], report['digest'])
            self.assertEqual(result['ledger'], delivered['ledger'])
            self.assertFalse(result.get('pending_source_records'))

    def test_importing_the_same_snapshot_after_delivery_adds_no_pending_source(self):
        with self.frozen_copy() as (agent, delivered, _):
            source = delivered['source_records'][0]
            result = agent.add_snapshot(delivered['id'], source['source'], source['operation'],
                                        source['parameters'], source['snapshot'])
            self.assertEqual([row['id'] for row in result.get('pending_source_records', [])], [])
            self.assertEqual(fingerprint(result), fingerprint(delivered))
            self.assertFalse(result.get('pending_source_records'))

    def test_a_different_snapshot_stays_pending_without_rewriting_the_report(self):
        with self.frozen_copy() as (agent, delivered, _):
            report = agent.archive.report(delivered['id'], delivered['version'])
            source = delivered['source_records'][0]
            payload = dict(source['snapshot'], trace_id='independent offline response')
            result = agent.add_snapshot(delivered['id'], source['source'], source['operation'],
                                        source['parameters'], payload)
            self.assertEqual(len(result['pending_source_records']), 1)
            self.assertEqual(result['source_records'], delivered['source_records'])
            self.assertEqual(result['ledger'], delivered['ledger'])
            self.assertEqual(agent.archive.report(delivered['id'], delivered['version'])['digest'], report['digest'])

    def test_an_unversioned_old_parse_is_not_silently_upgraded(self):
        self.current['local_reparse'].pop('version')
        self.assertIsNone(self.reference())
