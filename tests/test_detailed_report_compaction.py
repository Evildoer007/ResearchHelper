"""Presentation compaction preserves every raw cell and its research references."""
from copy import deepcopy
from decimal import Decimal
import gzip,hashlib,json
import unittest
from lxml import html
from tests import ROOT
from researchhelper.contracts import canonical,fingerprint
from researchhelper.draft_analysis import METHODS, RETAIL_CONTRIBUTION
from researchhelper.publication_content import (
    _retail_contribution_blocks, _retail_contribution_groups, project_content, unit_basis_table,
)
from researchhelper.report_designer import _block_html, _blocks, design

FIXTURE=ROOT/'tests/fixtures/report-compaction.json.gz'
FIXTURE_SHA256='9f3fb9402a74b1390be111a3ae4713e2bd1e1231fae40dc1588f2c7db8d6c7e3'


class RetailCalculationCompactionTests(unittest.TestCase):
    def test_separate_formula_groups_preserve_every_export_and_inspection_reference(self):
        condition = METHODS[RETAIL_CONTRIBUTION]['condition']
        values = [
            dict(id=f'A{index}', method=RETAIL_CONTRIBUTION, method_version=1, code='中国',
                 period=f'2026-{9+index%2:02d}', component='汽车' if residual else '除汽车外',
                 condition=condition, inputs={'residual':residual}, unit='个百分点',
                 display='-2.4' if residual else '3.5', data_refs=[f'D{index}a', f'D{index}b'])
            for index,residual in enumerate((False,False,True,True))
        ]
        verified = {calc['id']:calc for calc in values}
        inspectable = {ref for calc in values for ref in calc['data_refs']}
        groups = _retail_contribution_groups(values, verified, inspectable)
        self.assertEqual(list(groups), ['A0','A2'])
        for key,text in [('A0','分项同比增量'), ('A2','非汽车同比贡献')]:
            rows = groups[key]
            rendered = html.fragment_fromstring(_block_html(_retail_contribution_blocks(rows, 'draft-basis-2')),
                                                create_parent='section')
            self.assertEqual(len(rendered.xpath('.//math')), 1)
            self.assertIn(text, rendered.xpath('.//math')[0].text_content())
            notes = rendered.xpath('.//p/text()')
            self.assertEqual(len(notes), 1)
            self.assertNotIn('T为当月', notes[0])
            self.assertIn('扣除非汽车消费的贡献' if key == 'A2' else '反推上年同期金额', notes[0])
            self.assertEqual(rendered.xpath('.//tbody/tr/@data-calculation-ref'), [row['id'] for row in rows])
            self.assertEqual(rendered.xpath('.//tbody/tr/td/a/@data-inspection-observation'),
                             [' '.join(row['data_refs']) for row in rows])
            table = next(block for block in _blocks(rendered, {}, detailed=True) if block['kind']=='table')
            self.assertEqual(table['calculation_rows'],
                             [dict(id=row['id'], data_refs=row['data_refs']) for row in rows])

    def test_group_requires_same_verified_method_version_unit_conditions_and_visible_inputs(self):
        before = dict(id='A1', method=RETAIL_CONTRIBUTION, method_version=1, code='中国',
                      unit='个百分点', condition='同口径', inputs={'residual':False}, data_refs=['D1'])
        after = dict(before, id='A2', data_refs=['D2'])
        visible = {'D1','D2'}
        for field,value in [('method_version',2), ('unit','%'), ('method','raw_change_v1'),
                            ('condition','异口径'), ('inputs',{'residual':True}),
                            ('data_refs',['hidden']), ('conditional_equal_scale',True)]:
            with self.subTest(field=field):
                verified = {'A1':before, 'A2':dict(after, **{field:value})}
                self.assertEqual(_retail_contribution_groups([before,after], verified, visible), {})
        self.assertEqual(_retail_contribution_groups([before,after], {'A1':before}, visible), {})
        self.assertEqual(_retail_contribution_groups([before], {'A1':before,'A2':after}, visible), {})


class TimeSeriesUnitBasisCompactionTests(unittest.TestCase):
    @staticmethod
    def source(ident, operation, parameters, snapshot):
        request = dict(source='official', operation=operation, parameters=parameters)
        return dict(request, id=ident, task_id='task', research_version=1, snapshot=snapshot,
                    request_hash=fingerprint(request), hash=fingerprint(snapshot))

    @classmethod
    def release(cls, ident, channel, url):
        origin = dict(id='release-'+ident, url=url, title='公开统计发布')
        catalog = cls.source('catalog-'+ident, 'release_catalog', dict(channel=channel, page='0'),
                             dict(entries=[origin]))
        original = cls.source(ident, 'release_original', dict(catalog_id=catalog['id'], release_id=origin['id']),
                              dict(official_origin=origin))
        return [catalog, original]

    @staticmethod
    def observation(record, *, date, offset, code, field, label):
        locator = dict(kind='time_series_cell', row=offset, field=field)
        return dict(id='cell-'+date, source='official', artifact_id=record['id'], code=code, field=field,
                    label=label, period=date, period_basis='发布日期口径', unit='%', axis_role='time',
                    series_basis='同一登记序列', locator=locator, raw_value='4.25',
                    unit_reference=dict(kind='literal_source', artifact_id=record['id'],
                                        snapshot_hash=record['hash'], locator=deepcopy(locator)))

    def setUp(self):
        first = self.release('nbs-september', 'nbs_release', 'https://www.stats.gov.cn/sj/zxfbhjd/202610/t20261019_1965614.html')
        second = self.release('nbs-october', 'nbs_release', 'https://www.stats.gov.cn/sj/zxfbhjd/202611/t20261116_1965839.html')
        self.sources = first+second
        self.rows = [self.observation(original, date=date, offset=0, code='中国', field='nbs_retail', label='社零名义同比')
                     for original, date in [(first[1], '2026-09'), (second[1], '2026-10')]]

    def test_cross_date_fred_cells_share_the_unit_explanation(self):
        from researchhelper.treasury_rates import OPERATION, source_url

        parameters = dict(series=['DGS2'], start='2026-07-28', end='2026-07-29')
        source = self.source('h15', OPERATION, parameters, dict(url=source_url(parameters)))
        rows = [self.observation(source, date=date, offset=index, code='DGS2', field='treasury_yield', label='2年期美债收益率')
                for index, date in enumerate(['2026-07-28', '2026-07-29'])]
        self.assertEqual(len(unit_basis_table(rows, [source])), 3)
        self.assertEqual(unit_basis_table(rows, [source], compact=True)[1:],
                         [['DGS2：2年期美债收益率', '%', '原件字面标注']])

    def test_registered_monthly_releases_share_only_the_reviewed_unit_explanation(self):
        before = canonical([self.rows, self.sources])
        self.assertEqual(len(unit_basis_table(self.rows, self.sources)), 3)
        self.assertEqual(unit_basis_table(self.rows, self.sources, compact=True)[1:],
                         [['中国：社零名义同比', '%', '原件字面标注']])
        self.assertEqual(canonical([self.rows, self.sources]), before)

    def test_different_time_series_or_scope_and_missing_proof_remain_separate(self):
        changes = [('code', '美国'), ('field', '另一指标'), ('unit', '亿元'), ('period_basis', '累计同比'),
                   ('series_basis', '另一序列'), ('raw_unit', '个百分点'), ('currency', 'RMB')]
        for field, value in changes:
            with self.subTest(field=field):
                rows = deepcopy(self.rows)
                rows[1][field] = value
                self.assertEqual(len(unit_basis_table(rows, self.sources, compact=True)), 3)
        for field, value in [('snapshot_hash', '不同摘要'), ('artifact_id', '不同记录'), ('locator', {})]:
            with self.subTest(reference=field):
                rows = deepcopy(self.rows)
                rows[1]['unit_reference'][field] = value
                self.assertEqual(len(unit_basis_table(rows, self.sources, compact=True)), 3)
        self.assertEqual(len(unit_basis_table(self.rows, self.sources[:-2]+self.sources[-1:], compact=True)), 3)
        rows = [dict(row, unit='原始单位待核对') for row in self.rows]
        self.assertEqual(len(unit_basis_table(rows, self.sources, compact=True)), 3)

    def test_different_release_channels_do_not_share_a_unit_explanation(self):
        other = self.release('other', 'fed_fomc', 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm')
        rows = [self.rows[0], self.observation(other[1], date='2026-10', offset=0, code='中国', field='nbs_retail', label='社零名义同比')]
        self.assertEqual(len(unit_basis_table(rows, self.sources+other, compact=True)), 3)


class DetailedReportCompactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if hashlib.sha256(FIXTURE.read_bytes()).hexdigest()!=FIXTURE_SHA256:
            raise AssertionError('Frozen compaction fixture changed')
        with gzip.open(FIXTURE,'rt') as stream:cls.original=json.load(stream)
    def setUp(self):self.content=deepcopy(self.original)
    def test_standard_layout_keeps_compact_tables_complete_data_and_real_charts(self):
        before=canonical(self.content)
        publication=design(self.content,ROOT)
        tree=html.document_fromstring(publication['html'])
        document=publication['document']
        self.assertEqual(document['template']['id'],'report-standard')
        self.assertEqual(len(document['dataset']['rows']),301)
        rows = tree.xpath('//main//tbody/tr')
        self.assertEqual([[cell.text_content() for cell in row[:2]] for row in rows],
                         [['510300.SH', '单位净值'], ['000001.SZ', '成分权重'], ['688981.SH', '成分权重']])
        charts = [block['spec'] for block in document['blocks'] if block['kind'] == 'chart']
        self.assertEqual([(chart['field'], chart['original_rows']) for chart in charts], [('weight', 300)])
        for column in tree.xpath('//main//div[@class="logic-copy"]'):
            self.assertTrue(column.text_content().strip())
        self.assertEqual(canonical(self.content),before)
        self.assertEqual(hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),FIXTURE_SHA256)
    def test_compact_unit_basis_merges_only_one_literal_source_cohort(self):
        rows=self.content['draft']['facts'][1:];sources=self.content['source_records']
        self.assertEqual(len(unit_basis_table(rows,sources)),301)
        compact=unit_basis_table(rows,sources,compact=True)
        self.assertEqual(len(compact),2);self.assertIn('300项',compact[1][0])
        self.assertEqual(compact[1][1:],['%','原件字面标注'])
    def test_different_units_dates_fields_or_bases_are_not_merged(self):
        original=self.content['draft']['facts'][1:]
        for field,value in [('unit','元'),('period','2026-10-20'),('field','different'),('series_basis','different')]:
            rows=deepcopy(original);rows[0][field]=value
            with self.subTest(field=field):self.assertEqual(len(unit_basis_table(rows,self.content['source_records'],compact=True)),3)
    def test_unmatched_provenance_cannot_join_the_shared_unit_explanation(self):
        rows=deepcopy(self.content['draft']['facts'][1:]);rows[0]['unit_reference']['snapshot_hash']='changed'
        self.assertEqual(len(unit_basis_table(rows,self.content['source_records'],compact=True)),3)
    def test_independent_originals_remain_separate_cohorts(self):
        source=deepcopy(self.content['source_records'][1]);source['id']='independent'
        rows=deepcopy(self.content['draft']['facts'][1:])
        for row in rows:row['artifact_id']='independent';row['unit_reference']['artifact_id']='independent'
        combined=self.content['draft']['facts'][1:]+rows
        table=unit_basis_table(combined,self.content['source_records']+[source],compact=True)
        self.assertEqual(len(table),3)
    def test_large_argument_links_all_its_data_without_repeating_the_table(self):
        projection=project_content(self.content,'detailed');blocks=projection['logic_blocks']['logic-2']
        refs=[row for row in blocks if row['kind']=='data_reference']
        self.assertEqual(len(refs),1);self.assertEqual(refs[0]['data_refs'],[r['id'] for r in self.content['draft']['facts'][1:]])
        self.assertFalse(any(row['kind']=='table' and row['rows'][0][0]=='对象与指标' for row in blocks))
    def test_detailed_html_keeps_every_literal_raw_value_once_in_complete_data(self):
        before=canonical(self.content);document=design(self.content,ROOT,profile='detailed');tree=html.fromstring(document['html'])
        rows=tree.xpath('//main//*[@id="data"]//tbody/tr[@data-observation-id]')
        facts={row['id']:row for row in self.content['draft']['facts']}
        self.assertEqual(len(rows),301)
        self.assertEqual({row.get('data-observation-id') for row in rows},set(facts))
        for row in rows:
            fact=facts[row.get('data-observation-id')]
            self.assertEqual(row.xpath('./td')[4].text_content(),str(fact['raw_value']))
        self.assertEqual(canonical(self.content),before)
        self.assertEqual(len(document['document']['dataset']['rows']),301)
        self.assertLess(len(tree.xpath('//main//tbody/tr')),340)
        self.assertFalse(tree.xpath('//main//figure//*[contains(concat(" ",normalize-space(@class)," ")," evidence-ledger ")]'))
        linked=tree.xpath('//main//*[@id="logic-2"]//p[@data-observation-refs]/a[@href="#data"]')
        self.assertEqual(len(linked),1)
        self.assertTrue(any(block.get('data_refs')==[r['id'] for r in self.content['draft']['facts'][1:]] for block in document['document']['blocks']))
    def test_small_argument_values_stay_beside_their_logic(self):
        blocks=project_content(self.content,'detailed')['logic_blocks']['logic-3']
        tables=[block for block in blocks if block['kind']=='table' and block['rows'][0][0]=='对象与指标']
        self.assertEqual(len(tables),1);self.assertEqual(len(tables[0]['rows']),4)
    def test_long_data_table_title_stays_inside_the_table_and_export_projection(self):
        paper=design(self.content,ROOT,profile='detailed')
        tree=html.fromstring(paper['html'])
        titles=tree.xpath('//main//*[@id="data"]//table/caption[@class="publication-table-title"]/h2')
        self.assertEqual([node.text_content() for node in titles],['关键数据'])
        blocks=paper['document']['blocks']
        index=next(i for i,block in enumerate(blocks) if block.get('text')=='关键数据')
        self.assertEqual(blocks[index]['kind'],'heading')
        self.assertEqual(blocks[index+1]['kind'],'table')
        self.assertEqual(len(blocks[index+1]['rows']),302)
    def test_long_internal_arguments_can_flow_between_print_pages(self):
        standard=design(self.content,ROOT)['html']
        detailed=design(self.content,ROOT,profile='detailed')['html']
        self.assertIn('@media print{body.rh-publication .strategy{break-inside:auto;page-break-inside:auto}}',detailed)
        self.assertEqual(design(self.content,ROOT)['html'],standard)
        self.assertEqual(hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),FIXTURE_SHA256)

    def test_missing_values_do_not_turn_into_zero(self):
        self.content['draft']['facts'][1].update(raw_value=None,value=None)
        self.content.pop('content_hash',None);self.content['content_hash']=fingerprint(self.content)
        tree=html.fromstring(design(self.content,ROOT,profile='detailed')['html'])
        row=tree.xpath('//main//*[@id="data"]//tr[@data-observation-id="D2"]')[0]
        self.assertEqual(row.xpath('./td')[4].text_content(),'未返回')

if __name__=='__main__':unittest.main()
