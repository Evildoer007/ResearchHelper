"""Readable registered monetary units, without rewriting frozen research."""
import copy
import hashlib
import json
import os
from pathlib import Path
import unittest

from researchhelper.contracts import FINANCIAL_AMOUNT_UNITS, fingerprint
from researchhelper.reports import READER_VERSION
from researchhelper.visual import (MONEY_UNIT_FACTORS, display_money_scale,
    statement_display_text, render)

ROOT = Path(__file__).resolve().parents[1]
from tests.financial_presentation_fixture import SOURCE as PRESENTATION_FIXTURE, load_content
SOURCE = Path(os.environ.get('RESEARCHHELPER_CASHFLOW_REPORT_INPUT', str(PRESENTATION_FIXTURE)))


class FinancialDisplayUnitTests(unittest.TestCase):
    def quantity(self, value, unit, metric='revenue'):
        text = str(value)+unit
        evidence = dict(id='explicit_amount', value=value, unit=unit,
                        calculation_context=dict(metric=metric))
        binding = dict(span=[0, len(text)], display=text, source_kind='evidence',
            ref=evidence['id'], unit=unit, path='value', canonical_value=str(value), projection='identity')
        record = dict(answer=text, numeric_integrity=dict(fields=dict(answer=dict(
            text_hash=fingerprint(text), bindings=[binding]))))
        return record, dict(evidence=[evidence], calculations=[])

    def test_every_registered_amount_unit_has_one_explicit_display_factor(self):
        self.assertEqual(set(MONEY_UNIT_FACTORS), set(FINANCIAL_AMOUNT_UNITS))
        for unit, factor in MONEY_UNIT_FACTORS.items():
            figure = dict(unit=unit, rows=[dict(value=100_000_000/factor)])
            before = copy.deepcopy(figure)
            shown = display_money_scale(figure)
            self.assertEqual(shown['unit'], '亿元')
            self.assertEqual(shown['source_unit'], unit)
            self.assertEqual(figure['rows'][0]['value']/shown['divisor'], 1)
            self.assertEqual(figure, before)

    def test_thousand_yuan_prose_links_only_change_reading_precision(self):
        record, content = self.quantity(276916580, '千元')
        before = copy.deepcopy((record, content))
        self.assertEqual(statement_display_text(record, 'answer', content), '2,769.17亿元')
        self.assertEqual((record, content), before)
        negative, values = self.quantity(-47030638, '千元', 'net_profit')
        self.assertEqual(statement_display_text(negative, 'answer', values), '-470.31亿元')

    def test_unknown_currency_unbound_money_and_price_observations_do_not_convert(self):
        for unit in ('万美元', '%', '点'):
            figure = dict(unit=unit, rows=[dict(value=100000000)])
            self.assertFalse(display_money_scale(figure)['monetary'])
        for kind in ('points', 'observations'):
            self.assertFalse(display_money_scale(dict(kind=kind, unit='千元', rows=[dict(value=100000000)]))['monetary'])
        record, content = self.quantity(123456, '千元', 'close')
        self.assertEqual(statement_display_text(record, 'answer', content), '123456千元')
        record['numeric_integrity']['fields']['answer']['text_hash'] = 'not_the_frozen_text'
        self.assertEqual(statement_display_text(record, 'answer', content), '123456千元')

    def test_real_completed_research_remains_frozen_when_presented_in_billions(self):
        original = SOURCE.read_bytes()
        content = load_content(SOURCE)
        before = copy.deepcopy(content)
        resources = Path(os.environ.get('RESEARCHHELPER_CASHFLOW_REPORT_RESOURCES', str(ROOT)))
        page = render(content, resources)
        self.assertEqual(content, before)
        self.assertEqual(SOURCE.read_bytes(), original)
        self.assertTrue(f"data-reader-version='{READER_VERSION}'" in page)
        self.assertIn('2,769.17亿元', page)
        self.assertIn('470.31亿元', page)
        self.assertIn('602.17亿元', page)
        self.assertIn('原值：276,916,580千元', page)
        from lxml import html
        tree = html.document_fromstring(page)
        amounts = {row.get('data-raw-value'): row.text_content() for row in
                   tree.xpath('//figure[@data-presentation="inline"]//*[@data-raw-value]')}
        self.assertIn('2,769.17亿元', amounts['276916580'])
        self.assertIn('470.31亿元', amounts['47030638'])
        self.assertIn('602.17亿元', amounts['60216851'])
        self.assertNotIn('<details', page)
        target = os.environ.get('RESEARCHHELPER_CASHFLOW_REPORT_EXPORT')
        if target:
            Path(target).write_text(page)
            self.assertEqual(hashlib.sha256(SOURCE.read_bytes()).digest(), hashlib.sha256(original).digest())

    def test_real_calculation_basis_uses_reading_precision_and_keeps_exact_dataset(self):
        from lxml import html
        from researchhelper.report_designer import design

        content = load_content(PRESENTATION_FIXTURE)
        before = fingerprint(content)
        standard = design(content, ROOT, profile='standard')
        detailed = design(content, ROOT, profile='detailed')
        self.assertEqual(detailed['document']['dataset'], standard['document']['dataset'])
        self.assertEqual(detailed['document']['content_hash'], before)
        view = html.document_fromstring(detailed['html']).find('.//main').text_content()
        for exact, shown in ((16.98368440055124, '16.98%'), (128.03749547263212, '128.04%')):
            with self.subTest(result=shown):
                self.assertIn('结果：' + shown, view)
                self.assertNotIn('结果：' + str(exact) + '%', view)
                self.assertIn(exact, [row['value'] for row in detailed['document']['dataset']['calculations']])
        self.assertEqual(fingerprint(content), before)

    def test_real_optional_evidence_diagnostics_stay_in_detailed_workpaper(self):
        from lxml import html
        from researchhelper.report_designer import design

        saved = PRESENTATION_FIXTURE.read_bytes()
        content = load_content(PRESENTATION_FIXTURE)
        before = fingerprint(content)
        unanswered, = [q for q in content['questions'] if not q['required'] and q['status'] == '未回答']
        label = '可选问题未回答：' + unanswered['question']
        diagnosis, = [note for note in content['optional_findings'] if note.startswith(label + '；未覆盖：')]
        standard = design(content, ROOT, profile='standard')
        detailed = design(content, ROOT, profile='detailed')
        self.assertEqual(detailed['document']['dataset'], standard['document']['dataset'])
        for publication in (standard, detailed):
            tree = html.document_fromstring(publication['html'])
            main = tree.find('.//main')
            risk = main.get_element_by_id('risk').text_content()
            self.assertNotIn(diagnosis, main.text_content())
            self.assertIn('非经常性损益、收入确认政策及少数股东权益影响', risk)
            self.assertEqual(publication['document']['content_hash'], before)
            self.assertTrue(main.xpath('./footer//a[@href="#scope"]'))
        self.assertNotIn(diagnosis, standard['html'])
        detailed_tree = html.document_fromstring(detailed['html'])
        diagnostics = detailed_tree.xpath('//div[@id="report-records"]//section[@id="scope"]'
                                          '/h3[.="补充核验记录"]/following-sibling::ul[1]/li/text()')
        self.assertEqual(diagnostics, [diagnosis])
        self.assertEqual(fingerprint(content), before)
        self.assertEqual(PRESENTATION_FIXTURE.read_bytes(), saved)


if __name__ == '__main__': unittest.main()
