"""Signed absolute and relative outcomes use independently bound forward tests."""
from copy import deepcopy
from operator import gt, lt
import unittest

from tests import ROOT
from researchhelper.drafts import _bind_payoff_tests, draft_conditions, payoff_condition_text
from researchhelper.draft_workflow import _include_update


class DraftPayoffConditionTests(unittest.TestCase):
    def setUp(self):
        window = '随后一周'
        self.logic = dict(title='短端久期与陡峭化', analysis='短债多头看收益率，陡峭化组合看利差，分别观察随后一周。',
                          implication='分别跟踪两项头寸。', risk='', workpaper_notes=[], calculation_refs=['A4','A8'],
                          tracking=dict(window='决议发布当日', source='央行公告', indicator='政策利率',
                                        condition='央行公布降息后才评估参与。'))
        self.rows = [dict(position='短债多头', calculation_ref='A4', favorable_sign='negative', window=window),
                     dict(position='陡峭化组合', calculation_ref='A8', favorable_sign='positive', window=window)]
        self.calcs = {ref:dict(id=ref, comparison_kind=kind, label=label, period='同一交易窗', data_refs=data)
                      for ref, kind, label, data in (
                          ('A4','treasury_event_move','短端收益率变动',['D1','D3']),
                          ('A8','treasury_curve_shift','长端减短端利差变动',['D1','D2','D3','D4']))}

    def test_short_duration_and_steepener_react_independently(self):
        initial_tracking = deepcopy(self.logic['tracking'])
        _bind_payoff_tests(self.logic, self.rows, self.calcs)
        rules = self.logic['payoff_tests']
        self.assertEqual(self.logic['tracking'], initial_tracking)
        self.assertIn('短端收益率变动为负', self.logic['risk'])
        self.assertIn('长端减短端利差变动为正', self.logic['risk'])
        self.assertNotIn('央行公告', self.logic['risk'])
        for short, long, flags in [(1,4,[False,True]),(-1,-4,[True,False]),
                                    (-7,-5,[True,True]),(0,0,[False,False])]:
            with self.subTest(short=short,long=long):
                moves = {'A4':short, 'A8':long-short}
                actual = [(gt if r['favorable_sign']=='positive' else lt)(moves[r['calculation_ref']], 0)
                          for r in rules]
                self.assertEqual(actual, flags)

    def test_standalone_rules_survive_freezing_and_active_update_without_a_trigger(self):
        self.logic.pop('tracking')
        self.logic['analysis'] += '观察随后一周。'
        _bind_payoff_tests(self.logic, self.rows, self.calcs)
        report = dict(draft=dict(tracking_version=1, logics=[self.logic], calculations=list(self.calcs.values())))
        row, = draft_conditions(report)
        self.assertIsNone(row['tracking'])
        self.assertEqual(row['payoff_tests'], self.logic['payoff_tests'])
        self.assertNotIn('status', row)
        task = dict(draft_source_reader_version=12, draft_tracking_version=1, update_from=dict(version=1,
                    draft_conditions=[row]))
        planner, writer = {}, {}
        _include_update(task, planner, include_prior_findings=False)
        _include_update(task, writer)
        self.assertEqual(planner['active_update']['tracking_inputs'], [
            dict(logic_index=1, indicator='短端收益率变动', window='随后一周'),
            dict(logic_index=1, indicator='长端减短端利差变动', window='随后一周')])
        self.assertEqual(writer['active_update']['original_report_conditions'], [row])
        stale = deepcopy(report)
        stale['draft']['logics'][0]['payoff_tests'][1]['data_refs'] = ['other-version-D4']
        self.assertEqual(draft_conditions(stale), [])
        legacy = deepcopy(report)
        legacy['draft']['logics'][0].pop('payoff_condition_version')
        self.assertEqual(draft_conditions(legacy), [])

    def test_invalid_or_uncited_payoffs_leave_an_independent_condition_intact(self):
        for field, value in (('calculation_ref','A99'),('favorable_sign',True),('window','未提交的新期限'),
                             ('position','短债多头')):
            with self.subTest(field=field):
                logic = deepcopy(self.logic)
                rows = deepcopy(self.rows)
                rows[1][field] = value
                _bind_payoff_tests(logic, rows, self.calcs)
                self.assertEqual(logic['tracking'], self.logic['tracking'])
                self.assertNotIn('payoff_tests', logic)
                self.assertTrue(logic['analysis'])
                self.assertTrue(logic['workpaper_notes'])
        logic = deepcopy(self.logic)
        self.rows[1].update(calculation_ref='A4', favorable_sign='negative')
        _bind_payoff_tests(logic, self.rows, self.calcs)
        self.assertNotIn('payoff_tests', logic)

    def test_prose_shape_preserves_business_premise_and_exposes_separate_signs(self):
        initial_tracking = deepcopy(self.logic['tracking'])
        _bind_payoff_tests(self.logic, None, self.calcs)
        self.assertIn('利差扩大时，两端收益率也可能同时上升', self.logic['risk'])
        self.assertNotIn('payoff_tests', self.logic)
        self.assertEqual(self.logic['tracking'], initial_tracking)

    def test_update_fetches_both_entry_evidence_and_each_payoff_window(self):
        _bind_payoff_tests(self.logic, self.rows, self.calcs)
        archive = dict(draft=dict(tracking_version=1, logics=[self.logic], calculations=list(self.calcs.values())))
        entry, = draft_conditions(archive)
        task = dict(draft_source_reader_version=12, draft_tracking_version=1,
                    update_from=dict(version=1, draft_conditions=[entry]))
        original = deepcopy(task)
        planning, writing = {}, {}
        _include_update(task, planning, include_prior_findings=False)
        _include_update(task, writing)
        self.assertEqual(planning['active_update']['tracking_inputs'], [
            dict(logic_index=1, indicator='政策利率', source='央行公告', window='决议发布当日'),
            dict(logic_index=1, indicator='短端收益率变动', window='随后一周'),
            dict(logic_index=1, indicator='长端减短端利差变动', window='随后一周')])
        self.assertEqual(writing['active_update']['original_report_conditions'], [entry])
        self.assertEqual(task, original)

        legacy = deepcopy(task)
        old_entry = legacy['update_from']['draft_conditions'][0]
        old_entry['tracking'].update(indicator='短端收益率变动、长端减短端利差变动', window='随后一周',
            condition=''.join(payoff_condition_text(rule) for rule in old_entry['payoff_tests']))
        planning = {}
        _include_update(legacy, planning, include_prior_findings=False)
        self.assertEqual(planning['active_update']['tracking_inputs'], [
            dict(logic_index=1, indicator='短端收益率变动', window='随后一周'),
            dict(logic_index=1, indicator='长端减短端利差变动', window='随后一周')])

    def test_citing_the_components_does_not_replace_an_explicit_single_metric(self):
        self.logic['tracking']['indicator'] = self.calcs['A8']['label']
        before = deepcopy(self.logic)
        _bind_payoff_tests(self.logic, None, self.calcs)
        self.assertEqual(self.logic, before)

    def test_absolute_and_benchmark_equity_returns_only_share_a_comparable_window(self):
        self.calcs['A4']['comparison_kind'] = 'event_close_return'
        self.calcs['A8']['comparison_kind'] = 'event_market_spread'
        for field, value in (('period','另一期间'),('data_refs',['X1','X2'])):
            with self.subTest(field=field):
                calcs = deepcopy(self.calcs)
                calcs['A8'][field] = value
                logic = deepcopy(self.logic)
                _bind_payoff_tests(logic, None, calcs)
                self.assertEqual(logic, self.logic)
        _bind_payoff_tests(self.logic, None, self.calcs)
        self.assertIn('相对基准跑赢时，标的和基准也可能同时下跌', self.logic['risk'])
