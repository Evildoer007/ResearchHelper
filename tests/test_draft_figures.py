"""Draft figures preserve actual values, independent bases and complete tables."""
import copy
import hashlib
import json
import unittest

from tests import ROOT
from researchhelper.contracts import fingerprint
from researchhelper.drafts import draft_figures, render
from researchhelper.draft_sources import observations
from tests.market_observation_fixtures import FIXED_FINANCIAL_RESPONSES, retained_cpi_run
from tests.test_draft_source_types import WEIGHTS, record, task_for
from researchhelper.index_sources import parse_csi_workbook

from tests.report_visual_fixture import financial_task

HISTORICAL_TASK = ROOT/'result/acceptance/one-sentence-research-q3r0y_qo/task.json'


def legacy_financial_task():
    """Replay the old unverified-unit layout on four captured metrics and one synthetic series."""
    from researchhelper.drafts import normalize_report, source_binding

    task = financial_task(legacy=True)
    facts = observations(task)
    arguments = [('收入与成本', '营业收入和营业成本均下降。', [1, 2, 6, 7]),
                 ('盈利表现', '净利润同比回落。', [3, 4, 8, 9]),
                 ('现金回收', '经营活动现金流量净额与利润变动方向不同。', [5, 10])]
    proposal = dict(title=task['question'], conclusion='经营现金流与盈利走势分化。',
                    logics=[dict(title=title, analysis=body, data_refs=[f'D{i}' for i in ids])
                            for title, body, ids in arguments])
    report = normalize_report(proposal, task, facts)
    task['draft_report'] = dict(report, facts=facts, calculations=[], source_binding=source_binding(task))
    return task


class DraftFigureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The portable case tests layout only. Use the actual archived task when available.
        cls.source = HISTORICAL_TASK if HISTORICAL_TASK.is_file() else FIXED_FINANCIAL_RESPONSES
        cls.original = hashlib.sha256(cls.source.read_bytes()).hexdigest()
        task = json.loads(cls.source.read_bytes()) if cls.source == HISTORICAL_TASK else legacy_financial_task()
        from researchhelper.drafts import compose
        cls.content = compose(task)
        cls.macro, _ = retained_cpi_run()

    @classmethod
    def tearDownClass(cls):
        assert hashlib.sha256(cls.source.read_bytes()).hexdigest() == cls.original

    def test_all_five_financial_series_include_cashflow(self):
        specs = draft_figures(self.content['draft']['facts'])
        self.assertEqual(len(specs), 5)
        self.assertIn('ths_ncf_from_oa_stock', {row['field'] for row in specs})
        self.assertTrue(all(row['type'] == 'bar' for row in specs))

    def test_monthly_series_is_a_line_of_nine_original_points(self):
        spec = draft_figures(observations(self.macro))[0]
        self.assertEqual(spec['type'], 'line')
        self.assertEqual(spec['dates'], sorted(spec['dates']))
        self.assertEqual((spec['values'][0], spec['values'][-1]), (.2, .9))

    def test_missing_points_remain_gaps_instead_of_becoming_zero(self):
        facts = observations(self.macro)
        facts[4]['value'] = None
        spec = draft_figures(facts)[0]
        self.assertIsNone(spec['values'][spec['dates'].index(facts[4]['period'])])

    def test_all_missing_values_use_table_without_an_empty_curve(self):
        facts = observations(self.macro)
        for row in facts:
            row['value'] = None
        self.assertEqual(draft_figures(facts), [])

    def test_identical_overlap_does_not_hide_a_usable_series(self):
        facts = observations(self.macro)
        specs = draft_figures(facts + copy.deepcopy(facts))
        self.assertEqual(len(specs), 1)
        self.assertEqual(len(specs[0]['values']), 9)

    def test_conflicting_source_revisions_are_not_merged(self):
        facts = observations(self.macro)
        revised = copy.deepcopy(facts)
        for row in revised:
            row['artifact_id'] = 'different_revision'
        revised[0]['value'] += .1
        specs = draft_figures(facts + revised)
        self.assertEqual(len(specs), 2)
        self.assertEqual(len(specs[0]['dates']), 9)
        self.assertNotEqual(specs[0]['values'], specs[1]['values'])

    def test_index_chart_ranks_actual_top_fifteen_without_dropping_table_rows(self):
        parsed = parse_csi_workbook(WEIGHTS.read_bytes(), '000300.SH', 'weights')
        source = record(dict(parsed=parsed, role='weights'), 'index_file'); source['source'] = 'official'
        facts = observations(task_for(source))
        spec = draft_figures(facts)[0]
        self.assertTrue(spec['horizontal'])
        self.assertEqual((len(spec['values']), spec['original_rows']), (15, 300))
        self.assertEqual(spec['values'], sorted([row['value'] for row in facts], reverse=True)[:15])
        content = copy.deepcopy(self.content)
        # The index has its own D1..D300 namespace. The company paragraphs do not cite it.
        for logic in content['draft']['logics']:
            logic['data_refs'] = []
        content['draft']['facts'] = facts
        content['source_records'] = [dict(source,task_id=content['task_id'],research_version=content['research_version'])]
        content.pop('content_hash', None);content['content_hash'] = fingerprint(content)
        html = render(content, ROOT)
        from lxml import html as html_parser
        tree=html_parser.document_fromstring(html)
        self.assertEqual(len(tree.get_element_by_id('complete-report-data').xpath('.//tbody/tr')),300)
        self.assertFalse(tree.xpath('//main//figure'))
        self.assertEqual(len(spec['data_refs']),15)
        self.assertTrue('000001.SZ' in html)

    def test_legacy_financial_report_keeps_cashflow_prose_and_original_amounts(self):
        before = copy.deepcopy(self.content)
        html = render(self.content, ROOT)
        self.assertEqual(self.content, before)
        # This older report has no registered arithmetic and no verified
        # amount unit. Preserve its prose and raw internal figures without
        # making absolute currency plots in the client publication.
        from lxml import html as html_parser
        client = html_parser.document_fromstring(html)
        self.assertFalse(client.xpath('//main//div[@class="chart"]'))
        detail = render(self.content, ROOT, report_profile='detailed')
        tree = html_parser.document_fromstring(detail)
        third = tree.get_element_by_id('logic-3')
        self.assertIn('经营活动现金流量净额', third.text_content())
        self.assertFalse(tree.xpath('//main//div[@class="chart"]'))
        source = tree.get_element_by_id('data')
        for row in self.content['draft']['facts']:
            self.assertTrue(source.xpath('.//tr[@data-observation-id=$ref]', ref=row['id']))
        for logic in self.content['draft']['logics']:
            self.assertIn(logic['analysis'], html)
            self.assertIn(logic['analysis'], detail)
        self.assertNotIn('<details', html)
        self.assertNotIn('<details', detail)
        self.assertEqual(self.content, before)


if __name__ == '__main__':
    unittest.main()
