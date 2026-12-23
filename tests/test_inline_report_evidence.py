"""Compact detailed reports keep every literal cell, basis and usable link."""
from copy import deepcopy
import gzip
import json
import unittest
from unittest.mock import patch
from lxml import html
from tests import ROOT
from researchhelper.contracts import canonical, fingerprint
from researchhelper.publication_content import project_content
from researchhelper.report_designer import design


def visible_observations(tree):
    return tree.xpath('//main//tr[@data-observation-id] | //main//p[@class="measured-reading"]//span[@data-observation-id]')


class InlineReportEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with gzip.open(ROOT/'tests/fixtures/partial-financial-content.json.gz','rt') as source:
            cls.original=json.load(source)

    def setUp(self):
        self.content=deepcopy(self.original)

    def seal(self):
        self.content.pop('content_hash',None)
        self.content['content_hash']=fingerprint(self.content)

    def render(self,profile='detailed'):
        result=design(self.content,ROOT,profile=profile)
        return result,html.fromstring(result['html'])

    def test_small_report_prints_each_literal_row_once_beside_its_logic(self):
        before=canonical(self.content)
        result,tree=self.render()
        self.assertEqual([row.get('data-observation-id') for row in visible_observations(tree)],['D1','D2','D3'])
        self.assertFalse(tree.xpath('//main//table[.//tr[@data-observation-id]]'))
        self.assertFalse(tree.xpath('//main//*[@id="data"]'))
        self.assertFalse(tree.xpath('//main//h3[text()="数据依据"]'))
        self.assertEqual(len(result['document']['dataset']['rows']),3)
        scope=tree.xpath('//main//p[@data-report-scope="financial-period"]')
        self.assertEqual(len(scope),1)
        self.assertIn('2025-12-31报告期原值尚缺',scope[0].text_content())
        self.assertIn('单一样本不代表行业',tree.get_element_by_id('risk').text_content())
        self.assertEqual(canonical(self.content),before)

    def test_appendix_completes_inline_readings_without_printing_them_twice(self):
        self.content['draft']['logics'][1]['data_refs']=['D2']
        self.seal()
        result,tree=self.render()
        self.assertEqual(tree.xpath('//main//*[@id="data"]//tr[@data-observation-id]/@data-observation-id'),['D3'])
        self.assertCountEqual([row.get('data-observation-id') for row in visible_observations(tree)],
                              ['D1','D2','D3'])
        self.assertEqual(tree.xpath('//main//p[@class="measured-reading"]//span[@data-observation-id]/@data-observation-id'),
                         ['D1','D2'])
        self.assertEqual(len(result['document']['dataset']['rows']),3)

    def test_plot_references_alone_do_not_remove_numeric_workpapers(self):
        blocks=project_content(self.content,'detailed',{'logic-1':{'data_refs':['D1']}})['logic_blocks']['logic-1']
        tables=[b for b in blocks if b['kind']=='table' and b['rows'][0][0]=='对象与指标']
        self.assertEqual(len(tables),1)
        self.assertIn('100',str(tables[0]['rows'][1]))

    def test_partial_inline_table_keeps_the_remaining_numeric_basis(self):
        blocks=project_content(self.content,'detailed',{'logic-2':{'table_data_refs':['D2']}})['logic_blocks']['logic-2']
        tables=[b for b in blocks if b['kind']=='table' and b['rows'][0][0]=='对象与指标']
        self.assertEqual(len(tables),1)
        self.assertEqual(len(tables[0]['rows']),2)
        self.assertIn('经营活动产生的现金流量净额',tables[0]['rows'][1][0])
        self.assertEqual(tables[0]['rows'][1][2],'15')

    def test_uncertain_unit_basis_and_research_notes_remain_visible(self):
        self.content['draft']['facts'][0]['unit_reference']={'kind':'unresolved'}
        self.content['draft']['logics'][0]['workpaper_notes']=['仅用于本次原值范围核对。']
        self.seal()
        result,tree=self.render()
        logic=tree.get_element_by_id('logic-1')
        self.assertIn('单位依据',logic.text_content())
        self.assertIn('依据待定位',logic.text_content())
        self.assertIn('仅用于本次原值范围核对。',logic.text_content())
        self.assertEqual([row.get('data-observation-id') for row in visible_observations(tree)],['D1','D2','D3'])

    def test_detailed_inline_cells_keep_literal_percentage_precision(self):
        # Controlled formatting input; this does not approve a field or unit.
        row=self.content['draft']['facts'][0]
        row.update(raw_value='0.4761234567890123',value=0.4761234567890123,unit='%')
        self.seal()
        with patch('researchhelper.draft_visuals.logic_figure_plan',return_value=[]):
            result,tree=self.render()
        actual, = [node for node in visible_observations(tree) if node.get('data-observation-id') == 'D1']
        self.assertIn(row['raw_value'], actual.text_content())
        self.assertEqual(result['document']['dataset']['rows'][0][3],row['raw_value'])

    def test_equal_numbers_in_different_fields_are_both_preserved(self):
        row=self.content['draft']['facts'][1]
        row.update(raw_value=100,value=100)
        self.seal()
        result,tree=self.render()
        for ident in ['D1','D2']:
            found, = [node for node in visible_observations(tree) if node.get('data-observation-id') == ident]
            self.assertIn('100', found.text_content())
        self.assertEqual(len(result['document']['dataset']['rows']),3)

    def test_all_report_links_resolve_after_the_redundant_table_is_removed(self):
        _,tree=self.render()
        identities=set(tree.xpath('//*[@id]/@id'))
        for link in tree.xpath('//main//a[starts-with(@href,"#")]|//nav//a[starts-with(@href,"#")]'):
            with self.subTest(link=link.get('href')):
                self.assertIn(link.get('href')[1:],identities)

    def test_compact_report_retains_all_unplotted_inputs(self):
        with gzip.open(ROOT/'tests/fixtures/complete-financial-content.json.gz','rt') as source:
            self.content=json.load(source)
        before=canonical(self.content)
        result,tree=self.render()
        expected=[row['id'] for row in self.content['draft']['facts']]
        self.assertCountEqual([row.get('data-observation-id') for row in visible_observations(tree)],expected)
        self.assertFalse([block for block in result['document']['blocks'] if block['kind']=='chart'])
        self.assertFalse(tree.xpath('//main//*[@id="data"]//figure'))
        self.assertEqual(len(result['document']['dataset']['rows']),6)
        self.assertEqual(canonical(self.content),before)

    def test_a_missing_inline_value_stays_visible_without_becoming_zero(self):
        self.content['draft']['facts'][2].update(raw_value=None,value=None)
        self.seal()
        result,tree=self.render()
        rows=tree.xpath('//main//tr[@data-observation-id="D3"]')
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0].xpath('./td')[2].text_content(),'未返回')
        self.assertIsNone(result['document']['dataset']['rows'][2][3])

    def test_client_and_internal_reports_use_the_same_unchanged_dataset(self):
        standard,_=self.render('standard')
        detailed,_=self.render('detailed')
        self.assertEqual(standard['document']['dataset'],detailed['document']['dataset'])
        self.assertEqual(self.content,self.original)


if __name__=='__main__':
    unittest.main()
