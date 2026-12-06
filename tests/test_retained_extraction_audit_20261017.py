"""Independent evidence replay on synthetic disclosures, prices and retained Fed HTML."""
import base64
from datetime import date, timedelta
import gzip
import copy
import hashlib
import io
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from tests import ROOT
from researchhelper.contracts import ContractError, validate_evidence
from researchhelper.evidence import candidate_evidence


from researchhelper.analyzer import ResearchAnalyzer
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import fingerprint
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import direct_code_reference
from tests.dependency_financial_fixture import dependency_task
from tests.fee_disclosure_fixture import fee_task, read_fee_task
from tests.market_observation_fixtures import close_price_proposals, etf_close_replay
from tests.test_fee_disclosure_intervals import fee_proposal
from tests.test_policy_report_polish import DATE, EXPECTED_HASHES, SOURCE


def assessed_item(task, source, spec):
    candidate = candidate_evidence(task, source, spec)
    checked = ResearchAnalyzer().assess(task, candidate, spec['review'], task['source_records'])
    validate_evidence(checked, task)
    return checked


def synthetic_prices():
    code = '510500.SH'
    days = [date(2026, 7, 1) + timedelta(days=i) for i in range(29)]
    times = [day.isoformat() for day in days if day.weekday() < 5]
    snapshot = dict(errorcode=0, tables=[dict(thscode=code, time=times,
                    table=dict(close=[round(5 + i / 100, 2) for i in range(len(times))]))])
    parameters = dict(codes=code, indicators='close', startdate=times[0], enddate=times[-1],
                      functionpara=dict(CPS='1', Currency='RMB', Fill='Omit'))
    task, source = etf_close_replay(dict(parameters=parameters, snapshot=snapshot,
        response_sha256=fingerprint(snapshot)), question='核对合成行情510500.SH在2026年7月的收盘价。')
    proposals = close_price_proposals(task, source)
    for proposal in proposals:
        proposal['direct_code_reference'] = direct_code_reference(task, source)
    return task, source, proposals


class RetainedExtractionAuditTests(unittest.TestCase):
    def setUp(self):
        guard = patch.object(socket.socket, 'connect', side_effect=AssertionError('No external network'))
        guard.start()
        self.addCleanup(guard.stop)

    def test_stock_excerpts_pass_original_validation(self):
        task = dependency_task(synthesis=True)
        self.assertEqual(len(task['evidence']), 17)
        original = fingerprint(task)
        for item in task['evidence']:
            validate_evidence(item, task)
        self.assertEqual(fingerprint(task), original)

    def test_four_fee_excerpts_pass_original_validation(self):
        task = fee_task()
        specs = fee_proposal(task, read_fee_task(task))
        sources = {record['id']: record for record in task['source_records']}
        items = [assessed_item(task, sources[spec['artifact_id']], spec) for spec in specs]
        self.assertEqual(len(items), 4)
        self.assertEqual(len({(i['object'], i['calculation_context']['metric']) for i in items}), 4)

    def test_all_twenty_one_prices_match_exact_returned_cells(self):
        task, source, proposals = synthetic_prices()
        table, = source['snapshot']['tables']
        self.assertEqual(table['thscode'], '510500.SH')
        expected = dict(enumerate(zip(table['time'], table['table']['close'], strict=True)))
        actual = {}
        for spec in proposals:
            item = assessed_item(task, source, spec)
            loc = item['record_locator']
            self.assertEqual((item['artifact_id'], loc['table'], loc['field']), (source['id'], 0, 'close'))
            self.assertNotIn(loc['row'], actual)
            actual[loc['row']] = item['period'], item['value']
        self.assertEqual(len(actual), 21)
        self.assertEqual(actual, expected)

    def test_changed_values_units_dates_and_cross_task_are_rejected(self):
        task, source, proposals = synthetic_prices()
        original = assessed_item(task, source, proposals[0])
        for field, value in (('value', 999), ('unit', '美元'), ('period', '2026-08-04'),
                             ('task_id', 'foreign'), ('research_version', task['version'] + 1),
                             ('research_version', True)):
            with self.subTest(field=field):
                item = copy.deepcopy(original)
                item[field] = value
                with self.assertRaises(ContractError):
                    validate_evidence(item, task)

        for field in ('task_id', 'research_version'):
            with self.subTest(removed=field):
                item = copy.deepcopy(original)
                del item[field]
                with self.assertRaises(ContractError):
                    validate_evidence(item, task)

    def test_fomc_statement_date_without_publication_basis_is_rejected(self):
        raw = SOURCE.read_bytes()
        html = base64.b64decode(json.loads(gzip.decompress(raw))['statement'], validate=True)
        self.assertEqual(hashlib.sha256(html).hexdigest(), EXPECTED_HASHES['statement'])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        agent = ResearchAgent(ResearchArchive(directory.name), ROOT, offline=True)
        self.addCleanup(agent.close_runtime)
        task = agent.create('核对美联储声明中的四项表述', objects=['美联储'],
                            questions=[dict(id='q1', question='声明如何表述？', kind='fact')])
        task = agent.add_material(task['id'], 'FOMC.html', html)
        source, = task['materials']
        parts = source['snapshot']['parts']
        date_part = next(p for p in parts if p['text'] == 'December 10, 2025')
        anchor = dict(kind='material', artifact_id=source['id'], snapshot_hash=source['snapshot_hash'],
                      part=date_part['locator'], quote=date_part['text'])
        proposals = []
        for idx, marker in enumerate(('Available indicators', 'The Committee seeks', 'In support of its goals', 'In assessing')):
            part = next(p for p in parts if p['text'].startswith(marker))
            spec = dict(id=f'fed_{idx}', artifact_id=source['id'], object='美联储', text=part['text'],
                record_locator=dict(part=part['locator']), period=DATE, nature='已实现事实', unit='不适用',
                question_ids=['q1'], published_at=DATE, publication=dict(at=DATE, precision='日',
                    timezone='America/New_York', certainty='已确认', basis='声明日期', basis_ref=anchor))
            proposals.append(spec)
            with self.subTest(marker=marker), self.assertRaisesRegex(ContractError, '发布或披露日期'):
                candidate_evidence(task, source, spec)
        task = agent.start(task['id'], dict(evidence_specs=proposals))
        self.assertEqual(task['status'], '部分完成', task.get('error'))
        self.assertEqual(len(task['rejected_evidence']), 4)
        for item in task['rejected_evidence']:
            self.assertIn('发布或披露日期', item['rejection'])
        self.assertFalse(task['evidence'])
        self.assertFalse(task.get('argument_support_reviews'))
        self.assertEqual(raw, SOURCE.read_bytes())


def run():
    folder = Path(tempfile.mkdtemp(prefix='retained-extraction-audit-', dir=ROOT / 'result/acceptance'))
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(RetainedExtractionAuditTests))
    (folder / 'checks.log').write_text(stream.getvalue())
    receipt = dict(status='scoped_passed' if result.wasSuccessful() else 'failed',
        tests=result.testsRun, failures=len(result.failures), errors=len(result.errors),
        external_calls=0, studies_reopened=False, production_store_accessed=False,
        original_authenticity_renewed=False, all_task_types_live_accepted=False,
        test_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    target = folder / 'receipt.json'
    target.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(stream.getvalue(), flush=True)
    print(str(target), flush=True)
    return target
