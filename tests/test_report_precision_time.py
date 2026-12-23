"""Shared report precision and explicit local time, without changing frozen values."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from researchhelper.contracts import fingerprint
from researchhelper.reports import research_date_label
from researchhelper.visual import percentage_reading_digits, statement_display_text


class ReportPrecisionTimeTests(unittest.TestCase):
    def quantity(self,value,method='etf_daily_nav_premium_v1'):
        text='折溢价'+str(value)+'%'
        calc=dict(id='observed',method=method,output=dict(value=value,unit='%'))
        binding=dict(span=[3,len(text)],display=text[3:],source_kind='calculation',ref='observed',
            unit='%',path='value',canonical_value=str(value),projection='identity')
        record=dict(answer=text,numeric_integrity=dict(fields=dict(answer=dict(
            text_hash=fingerprint(text),bindings=[binding]))))
        return record,dict(evidence=[],calculations=[calc])

    def test_daily_nav_prose_uses_the_same_four_places_as_the_figure(self):
        record,content=self.quantity(-0.014334862385334546)
        before=copy.deepcopy((record,content))
        self.assertEqual(statement_display_text(record,'answer',content),'折溢价-0.0143%')
        self.assertEqual(percentage_reading_digits(content['calculations'][0]['method'],-0.014334862385334546),4)
        self.assertEqual((record,content),before)

    def test_same_time_nav_and_zero_share_the_same_minimum_precision(self):
        for value in (0,1.123456,-1.123456):
            record,content=self.quantity(value,'etf_nav_premium_v1')
            self.assertIn(f'{value:.4f}%',statement_display_text(record,'answer',content))

    def test_other_percentages_keep_incumbent_two_places(self):
        record,content=self.quantity(50.754,'net_profit_margin_v1')
        self.assertEqual(statement_display_text(record,'answer',content),'折溢价50.75%')

    def test_fee_basis_and_nav_keep_their_respective_units_and_precision(self):
        from researchhelper.publication_content import calculation_result_reading

        fee = dict(method='fee_difference_v2', output=dict(value=-0.39999999999999997, unit='百分点/年'))
        nav = dict(method='etf_daily_nav_premium_v1', output=dict(value=0.012349862, unit='%'))
        window = dict(method='raw_range_v1', display='1.0035至1.7030', unit='%')
        before = copy.deepcopy((fee, nav, window))
        self.assertEqual(calculation_result_reading(fee), '-0.40百分点/年')
        self.assertEqual(calculation_result_reading(nav), '0.0123%')
        self.assertEqual(calculation_result_reading(window), '1.0035至1.7030%')
        self.assertEqual((fee, nav, window), before)

    def test_price_ranges_use_verified_endpoints_without_changing_the_frozen_result(self):
        from researchhelper.publication_content import calculation_result_reading

        lower = dict(id='D1', field='close', unit='元/股', value=1465.5, raw_value='1465.5000')
        upper = dict(id='D2', field='close', unit='元/股', value=1532.88, raw_value='1532.8800')
        result = dict(method='raw_range_v1', unit='元/股', display='1465.5000至1532.8800',
                      minimum='1465.5000', maximum='1532.8800', data_refs=['D1', 'D2'])
        self.assertEqual(calculation_result_reading(result, observations=[lower, upper]), '1,465.5至1,532.88元/股')
        self.assertEqual(calculation_result_reading(result, observations=[upper, lower]), '1465.5000至1532.8800元/股')
        self.assertEqual(result['display'], '1465.5000至1532.8800')

    def test_small_nonzero_is_not_rendered_as_zero(self):
        record,content=self.quantity(-0.000001)
        self.assertEqual(statement_display_text(record,'answer',content),'折溢价-0.000001%')

    def test_result_card_matches_bound_result_for_half_up_and_small_signed_amounts(self):
        from lxml import html
        from researchhelper import visual
        from tests.financial_presentation_fixture import load_content

        resources = Path(__file__).resolve().parents[1]
        saved = load_content()
        before = fingerprint(saved)
        figures = visual.research_figures(saved)
        ref = next(iter(figures))
        method = next(calculation['method'] for calculation in saved['calculations'] if calculation['id'] == ref)
        for value, expected in ((1.005, '1.01%'), (-1.005, '-1.01%'), (1e-10, '1e-10%'),
                                (-1e-10, '-1e-10%'), (-0.0, '0.00%')):
            with self.subTest(value=value):
                changed = copy.deepcopy(figures)
                changed[ref]['result_value'] = value
                with patch.object(visual, 'research_figures', return_value=changed):
                    markup, _ = visual.render_research(saved, resources)
                card, = html.document_fromstring(markup).xpath(
                    '//figure[@data-calculation-ref=$ref]//strong[@data-calculation-value]', ref=ref)
                record, calculation = self.quantity(value, method)
                self.assertEqual(card.text_content(), expected)
                self.assertEqual(card.get('data-calculation-value'), str(value))
                self.assertEqual(statement_display_text(record, 'answer', calculation), '折溢价' + expected)
        self.assertEqual(fingerprint(saved), before)

    def test_unbound_or_changed_text_is_not_repaired(self):
        record,content=self.quantity(-0.014334862385334546)
        record['answer']+='未经绑定的原文'
        self.assertEqual(statement_display_text(record,'answer',content),record['answer'])

    def test_aware_header_moves_to_beijing_without_changing_exact_detail(self):
        value='2026-10-22T23:36:29.603000+00:00'
        self.assertEqual(research_date_label(value,compact=True),'北京时间2026年10月23日07:36')
        self.assertEqual(research_date_label(value),'2026年10月22日23:36:29.603UTC+00:00')

    def test_known_other_offset_uses_the_same_instant(self):
        self.assertEqual(research_date_label('2026-10-23T09:36:00+10:00',compact=True),
            '北京时间2026年10月23日07:36')

    def test_naive_date_and_invalid_input_never_gain_an_invented_zone(self):
        self.assertEqual(research_date_label('2026-10-21',compact=True),'2026年10月21日')
        self.assertEqual(research_date_label('2026-10-21T12:30:00',compact=True),'2026年10月21日12:30')
        self.assertEqual(research_date_label('not-a-date',compact=True),'not-a-date')
