"""Compact macro presentation preserves all cells and source references."""
import copy, unittest
from lxml import html
from tests import ROOT
from researchhelper.draft_visuals import temporal_table,display_observation
from researchhelper.drafts import render

from researchhelper.contracts import fingerprint
from tests.report_visual_fixture import macro_report


class MacroDraftLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.content = macro_report()
        cls.digest = fingerprint(cls.content)

    @classmethod
    def tearDownClass(cls):
        assert fingerprint(cls.content) == cls.digest

    def test_twenty_seven_cells_are_a_nine_by_three_table(self):
        matrix=temporal_table(self.content)
        self.assertEqual((len(matrix['rows']),len(matrix['columns']),matrix['observations']),(9,3,27))
        ids=[row['id'] for period in matrix['rows'] for row in period['observations']]
        self.assertEqual(set(ids),{row['id'] for row in self.content['draft']['facts']})
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(matrix['rows'][0]['period'],'2026-01-31')

    def test_missing_date_never_gets_filled_or_drops_other_series(self):
        content=copy.deepcopy(self.content);content['draft']['facts'].pop()
        self.assertIsNone(temporal_table(content))

    def test_duplicate_dates_preserve_original_table_fallback(self):
        content=copy.deepcopy(self.content);content['draft']['facts'].append(dict(content['draft']['facts'][0],id='duplicate'))
        self.assertIsNone(temporal_table(content))

    def test_unit_or_ownership_conflicts_do_not_become_aligned_columns(self):
        for key,value in [('unit','万元'),('artifact_id','another-task-source')]:
            content=copy.deepcopy(self.content);content['draft']['facts'][0][key]=value
            self.assertIsNone(temporal_table(content))

    def test_display_rounding_preserves_raw_noise_and_nonzero_small_values(self):
        row=dict(value=1.0999999999999999,raw_value='1.0999999999999999',unit='%')
        self.assertEqual(display_observation(row),'1.10');self.assertEqual(row['raw_value'],'1.0999999999999999')
        self.assertNotEqual(float(display_observation(dict(value=1e-12,raw_value='1e-12',unit='%'))),0)
        self.assertEqual(display_observation(dict(value=1.0999999999999999,raw_value=row['raw_value'],unit='原始单位待核对')),row['raw_value'])
        self.assertEqual(display_observation(dict(value=None,raw_value=None,unit='%')),'未返回')

    def test_render_keeps_all_cells_and_removes_provider_ids_from_chart_titles(self):
        facts=self.content['draft']['facts']
        standard=html.fromstring(render(self.content,ROOT))
        detailed=html.fromstring(render(self.content,ROOT,report_profile='detailed'))
        # The standard edition keeps originals in the source reader. The
        # detailed edition aligns them by period, without rounding input data.
        rows=standard.xpath('//*[@id="complete-report-data"]//tbody/tr')
        self.assertCountEqual([row.xpath('./td/text()') for row in rows],
                              [[f[k] for k in ('code','label','period','raw_value','unit')] for f in facts])
        cells=detailed.xpath('//table[contains(@class,"temporal-comparison-table")]//td[@data-raw-value]')
        self.assertCountEqual([(cell.get('data-raw-value'),cell.text_content()) for cell in cells],
                              [(f['id'],f['raw_value']) for f in facts])
        for page in (standard,detailed):
            self.assertTrue(page.xpath('//main//figure'))
            self.assertFalse(page.xpath('//figcaption[contains(.,"M002")]'))
        self.assertEqual(fingerprint(self.content),self.digest)


    def test_unknown_units_do_not_imply_common_macro_scale(self):
        content=copy.deepcopy(self.content)
        for row in content['draft']['facts']:row['unit']='原始单位待核对'
        self.assertIsNone(temporal_table(content))
