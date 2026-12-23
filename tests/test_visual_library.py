"""Versioned visual choices never mutate research or fabricate chart inputs."""
import copy,json,tempfile,unittest
from pathlib import Path
from urllib.parse import urlsplit
from types import SimpleNamespace
from unittest.mock import Mock
from tests import ROOT
from researchhelper.visual_catalog import catalogue,browser_catalogue,theme
from researchhelper.draft_visuals import catalogue_figures,ohlc_figures
from researchhelper.drafts import render,draft_figures
from core.session import Session
from researchhelper.contracts import ContractError, canonical

from tests.report_visual_fixture import macro_report, quote_report


class VisualLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.macro = macro_report()
        cls.hk = quote_report()
        cls.original = canonical([cls.macro, cls.hk])

    @classmethod
    def tearDownClass(cls):
        assert canonical([cls.macro, cls.hk]) == cls.original

    def test_single_catalogue_matches_browser_derived_file(self):
        self.assertEqual(browser_catalogue(),(ROOT/'products/app/frontend/visual-catalog-data.js').read_text())
        c=catalogue();self.assertEqual((len(c['schemes']),len(c['themes'])),(46,11))
        self.assertNotIn('dumbbell', {row['id'] for row in c['schemes']})
        self.assertEqual(len({r['id'] for r in c['schemes']}),len(c['schemes']))
        families = [family for group in c['groups'] for family in group['families']]
        self.assertEqual(set(families), {row['family'] for row in c['schemes']})
        self.assertEqual(len(families), len(set(families)))
        for row in c['schemes']:
            parsed = urlsplit(row['reference'])
            with self.subTest(scheme=row['id']):
                self.assertTrue(row['requires'] and row['purpose'])
                self.assertEqual(row['renderer'], 'echarts_svg')
                self.assertEqual(parsed.scheme, 'https')
                self.assertIn(parsed.netloc, {'plotly.com', 'matplotlib.org', 'seaborn.pydata.org'})
                self.assertNotIn('template', row)

    def test_catalogue_is_defensive_and_theme_unknown_is_not_substituted(self):
        c=catalogue();before=len(c['schemes']);c['schemes'].clear()
        self.assertEqual(len(catalogue()['schemes']),before)
        self.assertIsNone(theme('unknown'));p=theme('research');p['colors'].clear()
        self.assertGreater(len(theme('research')['colors']),0)

    def test_macro_comparison_and_heatmap_preserve_all_cells(self):
        content=copy.deepcopy(self.macro);before=copy.deepcopy(content)
        figures=catalogue_figures(content,draft_figures(content['draft']['facts']))
        self.assertEqual([r['scheme'] for r in figures],['multi_line','heatmap'])
        self.assertEqual(len(figures[0]['data']['series']),3)
        self.assertEqual(sum(len(r['values']) for r in figures[0]['data']['series']),27)
        self.assertEqual(figures[1]['data']['matrix'],[r['values'] for r in figures[0]['data']['series']])
        self.assertEqual(set(figures[1]['data_refs']),{r['id'] for r in content['draft']['facts']})
        by_id = {row['id']: row for row in content['draft']['facts']}
        self.assertEqual(figures[0]['series_point_refs'], figures[1]['series_point_refs'])
        for series, cells in zip(figures[0]['data']['series'], figures[0]['series_point_refs'], strict=True):
            for day, value, refs in zip(figures[0]['data']['labels'], series['values'], cells, strict=True):
                ref, = refs
                original = by_id[ref]
                self.assertEqual((original['period'], original['label'], original['value']),
                                 (day, series['name'], value))
        self.assertEqual(content,before)

    def test_macro_matrix_aligns_valid_date_aliases_and_rejects_duplicate_periods(self):
        content = copy.deepcopy(self.macro)
        expected = catalogue_figures(content,[])
        facts = content['draft']['facts']
        code = facts[0]['code']
        for row in facts:
            if row['code']==code:
                row['period'] = row['period'].replace('-','/')
        before = copy.deepcopy(content)
        self.assertEqual(catalogue_figures(content,[]),expected)
        self.assertEqual(content,before)
        facts.append(dict(facts[0],id='duplicate-date',period=facts[0]['period'].replace('/','-')))
        self.assertEqual(catalogue_figures(content,[]),[])

    def test_partial_or_conflicting_macro_does_not_fabricate_matrix(self):
        for change in ('missing','unit','foreign'):
            content=copy.deepcopy(self.macro)
            if change=='missing':content['draft']['facts'].pop()
            elif change=='unit':content['draft']['facts'][0]['unit']='万元'
            else:content['draft']['facts'][0]['artifact_id']='foreign'
            original=[dict(name='保留原图',data_refs=[])]
            self.assertEqual(catalogue_figures(content,original),original)

    def candles(self):
        content=copy.deepcopy(self.hk);facts=[]
        for i,row in enumerate(content['draft']['facts']):
            for field,delta in [('open',-.5),('close',0),('low',-1),('high',1)]:
                facts.append(dict(row,id=f'C{i}-{field}',field=field,value=row['value']+delta,
                                  locator=dict(row['locator'],field=field)))
        content['draft']['facts']=facts
        return content

    def test_complete_native_ohlc_uses_candles_and_every_owned_ref(self):
        content=self.candles();before=copy.deepcopy(content);figures=ohlc_figures(content,[])
        self.assertEqual(figures[0]['scheme'],'candlestick');self.assertEqual(len(figures[0]['data']['values']),5)
        self.assertEqual(set(figures[0]['data_refs']),{r['id'] for r in content['draft']['facts']})
        self.assertEqual(figures[0]['point_refs'][0],['C0-open','C0-close','C0-low','C0-high'])
        self.assertEqual(content,before)

    def test_candles_use_the_same_calendar_labels_as_other_market_charts(self):
        content = self.candles()
        facts = content['draft']['facts']
        day = facts[0]['period']
        for row in facts:
            if row['period']==day:
                row['period'] = day.replace('-','/')
        figure, = ohlc_figures(content,[])
        self.assertIn(day,figure['data']['labels'])
        self.assertNotIn(day.replace('-','/'),figure['data']['labels'])
        self.assertEqual(facts[0]['period'],day.replace('-','/'))

    def test_incomplete_or_duplicate_ohlc_preserves_raw_fallback(self):
        for change in ('missing','duplicate','bounds','nan','date','foreign','basis','table','row','locator','date_alias'):
            content=self.candles();rows=content['draft']['facts']
            if change=='missing':rows.pop()
            elif change=='duplicate':rows.append(copy.deepcopy(rows[0]))
            elif change=='bounds':rows[2]['value']=999
            elif change=='nan':rows[2]['value']=float('nan')
            elif change=='date':rows[0]['period']='invalid'
            elif change=='foreign':rows[0]['artifact_id']='foreign'
            elif change=='basis':rows[0]['series_basis']='other'
            elif change=='table':rows[0]['locator']['table']+=1
            elif change=='row':rows[0]['locator']['row']+=1
            elif change=='locator':rows[0].pop('locator')
            elif change=='date_alias':
                rows.extend(dict(row,id=row['id']+'-alias',period=row['period'].replace('-','/'))
                            for row in rows[:4])
            fallback=[dict(name='原始价格')]
            self.assertEqual(ohlc_figures(content,fallback),fallback,change)

    def test_calculation_only_previous_close_does_not_replace_a_candle_cell(self):
        content = self.candles()
        facts = content['draft']['facts']
        reference = next(row for row in facts if row['field']=='close')
        facts.append(dict(reference, id='previous-close', previous_close_for=facts[4]['period']))
        candle, = ohlc_figures(content, [])
        self.assertNotIn('previous-close', candle['data_refs'])
        self.assertEqual(len(candle['data']['values']), 5)

    def test_close_only_report_never_becomes_ohlc(self):
        original=draft_figures(self.hk['draft']['facts'])
        self.assertEqual(ohlc_figures(self.hk,original),original)

    def test_profile_only_changes_presentation_and_content_stays_frozen(self):
        from lxml import html
        content = copy.deepcopy(self.macro)
        before = canonical(content)
        facts = content['draft']['facts']
        self.assertEqual(len(facts), 27)
        for edition in ('standard', 'detailed'):
            with self.subTest(edition=edition):
                original = html.document_fromstring(render(content, ROOT, report_profile=edition))
                styled = html.document_fromstring(render(content, ROOT, report_profile=edition,
                                                        visual_profile={'theme': 'porcelain'}))
                self.assertEqual(json.loads(styled.get_element_by_id('rh-visual-profile').text),
                                 {'theme': 'porcelain'})
                self.assertEqual(styled.find('.//main').text_content(), original.find('.//main').text_content())
                for tree in (original, styled):
                    if edition == 'standard':
                        rows = tree.get_element_by_id('complete-report-data').xpath('.//tbody/tr')
                        fields = ('code', 'label', 'period', 'raw_value', 'unit')
                        self.assertCountEqual([row.xpath('./td/text()') for row in rows],
                                              [[fact[key] for key in fields] for fact in facts])
                    else:
                        cells = tree.xpath('//main//td[@data-raw-value]')
                        self.assertCountEqual([(cell.get('data-raw-value'), cell.text_content()) for cell in cells],
                                              [(fact['id'], fact['raw_value']) for fact in facts])
                self.assertEqual(canonical(content), before)

    def test_skill_style_export_keeps_archived_body_and_default_export(self):
        from core.session import Session
        session=object.__new__(Session);session.archive=Mock();session.archive.get.return_value={'version':1}
        original=render(self.macro,ROOT);session.agent=SimpleNamespace(resources=ROOT,export=Mock(return_value={'html':original,'content':self.macro}))
        with tempfile.TemporaryDirectory() as folder:
            session.project=Path(folder)
            default=session.export('task');before=default.read_bytes()
            styled=session.export('task',visual_theme='midnight')
            self.assertEqual(default.read_bytes(),before);self.assertNotEqual(styled.read_bytes(),before)
            self.assertEqual(json.loads(styled.with_suffix('.json').read_text()),self.macro)
            self.assertEqual(styled.name,'research-v1-midnight.html')
            with self.assertRaises(ContractError):session.export('task',visual_theme='unregistered')
        self.assertEqual(session.visuals(), catalogue())
        self.assertTrue(all(row['family']=='趋势' for row in session.visuals('趋势')['schemes']))
