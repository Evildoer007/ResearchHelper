"""Offline observation checks and a separate full-archive acquisition audit."""
import hashlib,itertools,json,socket,unittest
from decimal import Decimal
from unittest.mock import patch
from tests import ROOT
from researchhelper.draft_sources import observations
from researchhelper.draft_analysis import analyze
from researchhelper.contracts import fingerprint
from researchhelper.ifind_financial_catalog import definition
from tests.market_observation_fixtures import read_captures

LIVE=ROOT/'result/acceptance/working-capital-values-live-h_cxwzya'
FIELDS={'ths_account_receivable_stock','ths_inventory_stock','ths_accounts_payable_stock'}


class RetainedBalanceProjectionTests(unittest.TestCase):
    """The observation export can verify arithmetic, not original transport events."""

    def setUp(self):
        guard = patch.object(socket.socket, 'connect', side_effect=AssertionError('Offline replay only'))
        guard.start()
        self.addCleanup(guard.stop)
        raw = (ROOT / 'tests/fixtures/ifind-working-capital-20261027/observation-projection.json').read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        self.assertEqual(digest, '2e28944af3ff89f8741af2197cfce4ea71336ec82b956a98efc0b8bcebcd2714')
        data = json.loads(raw)
        self.assertEqual(data['receipt']['status'], 'raw_fields_acquired')
        self.assertEqual(data['receipt']['actual_used']['data_requests'], 4)
        self.assertEqual(data['receipt']['actual_used']['model_calls'], 0)
        source = dict(id='projection', task_id='balances', research_version=1, source='archive',
                      operation='retained_projection', snapshot=data, hash=fingerprint(data))
        self.task = dict(id='balances', version=1, input_hash=digest, source_records=[source])
        self.facts = {
            f'D{i+1}': dict(row, id=f'D{i+1}', value=row['raw_value'], source='archive',
                            artifact_id=source['id'], label=definition(row['field'])['name'],
                            locator={'kind': 'projection', 'row': i})
            for i, row in enumerate(data['rows'])
        }

    def test_coverage_and_independent_later_period_response(self):
        expected = itertools.product(('002594.SZ', '600519.SH'), ('20250630', '20260630'), FIELDS)
        self.assertCountEqual([(r['code'], r['period'], r['field']) for r in self.facts.values()], expected)
        self.assertEqual({r['period_kind'] for r in self.facts.values()}, {'point_in_time'})
        self.assertEqual({r['unit'] for r in self.facts.values()}, {'原始单位待核对'})
        capture = read_captures((ROOT / 'tests/fixtures/ifind-two-company-20260630.json.gz').read_bytes(),
                                grouped=False)
        self.assertEqual(capture['response_sha256'],
                         '6bb52a7e72aad3d16c22af27c324b8ccf8982b5d67d2d6c703451175b92a298b')
        for row in self.facts.values():
            if row['period'] == '20260630':
                table, = [t for t in capture['snapshot']['tables'] if t['thscode'] == row['code']]
                value, = table['table'][row['field']]
                self.assertEqual(Decimal(str(value)), Decimal(str(row['raw_value'])))

    def test_each_change_uses_same_company_balance_and_reporting_month(self):
        result = analyze(self.task, list(reversed(self.facts.values())))['results']
        refs = []
        for change in result:
            before, after = [self.facts[key] for key in change['data_refs']]
            self.assertEqual((before['period'], after['period']), ('20250630', '20260630'))
            self.assertEqual(before['field'], after['field'])
            self.assertEqual(before['code'], after['code'])
            self.assertEqual(change['code'], after['code'])
            a, b = (Decimal(str(row['raw_value'])) for row in (before, after))
            self.assertEqual(change['display'], format(100 * (b / a - 1), '.2f'))
            self.assertEqual(change['period_kind'], 'point_in_time')
            self.assertIn('不能视为当期经营现金流贡献', change['condition'])
            self.assertTrue(change['conditional_equal_scale'])
            self.assertFalse(change['financial_approval'])
            refs.extend(change['data_refs'])
        self.assertCountEqual(refs, list(self.facts))

    def test_foreign_cell_cannot_supply_a_missing_prior_period(self):
        rows = list(self.facts.values())
        missing = next(r for r in rows if r['period'] == '20250630' and r['field'] == 'ths_inventory_stock')
        missing['artifact_id'] = 'unrelated'
        other = dict(self.task['source_records'][0], id='unrelated', task_id='other-task')
        self.task['source_records'].append(other)
        result = analyze(self.task, rows)['results']
        self.assertEqual(len(result), 5)
        self.assertTrue(all(missing['id'] not in item['data_refs'] for item in result))


class ActualWorkingCapitalValuesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paths=[LIVE/name for name in ('task.json','raw-values.json','receipt.json')]
        cls.hashes={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in cls.paths}
        cls.task=json.loads(cls.paths[0].read_text());cls.saved=json.loads(cls.paths[1].read_text())
        cls.receipt=json.loads(cls.paths[2].read_text())

    @classmethod
    def tearDownClass(cls):
        assert all(hashlib.sha256(p.read_bytes()).hexdigest()==sha for p,sha in cls.hashes.items())

    def setUp(self):
        guard=patch.object(socket.socket,'connect',side_effect=AssertionError('Do not repeat actual acquisition'))
        guard.start();self.addCleanup(guard.stop)

    def test_every_requested_code_period_field_returned_once(self):
        expected=set(itertools.product(['002594.SZ','600519.SH'],['20260630','20250630'],FIELDS))
        keys=[(row['code'],row['period'],row['field']) for row in self.saved]
        self.assertEqual(set(keys),expected);self.assertEqual(len(keys),len(expected))
        self.assertTrue(all(row['value'] is not None for row in self.saved))

    def test_saved_values_reconstruct_from_unchanged_provider_snapshots(self):
        self.assertEqual(observations(self.task),self.saved)
        records={row['id']:row for row in self.task['source_records']}
        for fact in self.saved:
            record=records[fact['artifact_id']];where=fact['locator']
            raw=record['snapshot']['tables'][where['table']]['table'][where['field']][where['row']]
            self.assertEqual(Decimal(str(raw)),Decimal(str(fact['raw_value'])))
            self.assertEqual(fingerprint(record['snapshot']),record['hash'])

    def test_no_directory_retrieval_model_pdf_or_shared_store_change(self):
        self.assertEqual([row['operation'] for row in self.receipt['calls']],
                         ['get_limit_policy','basic_data_service','basic_data_service'])
        self.assertEqual(self.receipt['actual_used']['data_requests'],4)
        self.assertEqual(self.receipt['actual_used']['model_calls'],0)
        self.assertEqual(self.receipt['pdf_downloads'],0)
        for key in ('production_unchanged','temporary_store_removed','owned_workers_stopped','temporary_credentials_cleared'):
            self.assertTrue(self.receipt[key])

    def test_no_guessed_unit_or_cashflow_contribution(self):
        self.assertEqual({row['unit'] for row in self.saved},{'原始单位待核对'})
        calculations=analyze(self.task,self.saved)['results']
        self.assertEqual(len(calculations),6)
        self.assertEqual({row['code'] for row in calculations},{'002594.SZ','600519.SH'})
        for row in calculations:
            self.assertEqual(row['period_kind'],'point_in_time')
            self.assertIn('不能视为当期经营现金流贡献',row['condition'])
            self.assertTrue(row['conditional_equal_scale']);self.assertFalse(row['financial_approval'])
