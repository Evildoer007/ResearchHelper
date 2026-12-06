"""Readable calendar labels preserve frozen periods and each date's meaning."""
from copy import deepcopy
import gzip,json,socket,subprocess,unittest
from unittest.mock import patch
from lxml import html
from tests import ROOT
from researchhelper.contracts import canonical,fingerprint
from researchhelper.publication_content import reader_period_label,observation_period_heading,calculation_title
from researchhelper.report_designer import design
from researchhelper.draft_sources import observations
from researchhelper.draft_analysis import analyze
from researchhelper.drafts import draft_figures
from researchhelper.visual_selection import ledger_html


def retained_content(name='complete'):
    filename='complete-financial-content.json.gz' if name=='complete' else 'partial-financial-content.json.gz'
    with gzip.open(ROOT/'tests/fixtures'/filename,'rt') as source:return json.load(source)


def interim_content():
    # Controlled D-query inputs. The response timestamps stay unchanged,
    # exercising the real reader and arithmetic without a provider request.
    content=retained_content()
    periods={'20241231':'20240630','20251231':'20250630'}
    for record in content['source_records']:
        for query in record.get('parameters',{}).get('indipara',[]):
            if query.get('indiparams') and query['indiparams'][0] in periods:
                query['indiparams'][0]=periods[query['indiparams'][0]]
        record['request_hash']=fingerprint({key:record.get(key) for key in ('source','operation','parameters')})
    task=dict(content,id=content['task_id'],version=content['research_version'])
    facts=observations(task)
    content['draft'].update(facts=facts,calculations=analyze(task,facts)['results'])
    content['draft']['logics'][0].update(data_refs=['D1','D4','D2','D5'],calculation_refs=['A1','A2'])
    content.pop('content_hash');content['content_hash']=fingerprint(content)
    return content


class CalendarReportLabelTests(unittest.TestCase):
    def setUp(self):
        guard=patch.object(socket.socket,'connect',side_effect=AssertionError('Offline presentation only'))
        guard.start();self.addCleanup(guard.stop)

    def test_only_explicit_valid_calendar_days_are_separated(self):
        values={'20240229':'2024-02-29','20251231':'2025-12-31','20230229':'20230229',
                '20241301':'20241301','2024/02/29':'2024-02-29','2024/02/30':'2024/02/30',
                '2024-12-31':'2024-12-31','2024-06':'2024-06',
                '2024年上半年':'2024年上半年','2024Q4':'2024Q4','20241231.SH':'20241231.SH',
                '截至20241231':'截至20241231','20241231T09:00:00+08:00':'20241231T09:00:00+08:00'}
        for raw,expected in values.items():
            with self.subTest(raw=raw):self.assertEqual(reader_period_label(raw),expected)
        for raw in [None,20241231,True,[],{}]:self.assertEqual(reader_period_label(raw),raw)

    def test_literal_ranges_keep_their_endpoints_and_separator(self):
        for raw,expected in [('20241231至20251231','2024-12-31至2025-12-31'),
                ('2024-12-31 - 20251231','2024-12-31 - 2025-12-31'),
                ('2024/12/31至20251231','2024-12-31至2025-12-31'),
                ('20241231-20251231','2024-12-31-2025-12-31'),
                ('20240230至20251231','20240230至20251231'),
                ('2024年上半年至2025年上半年','2024年上半年至2025年上半年')]:
            with self.subTest(raw=raw):self.assertEqual(reader_period_label(raw),expected)

    def test_daily_aliases_share_the_same_position_without_merging_conflicts(self):
        observations = []
        for origin, labels in (
            ('first', ('2026-10-13','2026/10/14','20261015')),
            ('second', ('20261013','2026-10-14','2026/10/15')),
        ):
            observations.extend(dict(id=f'{origin}-{i}',artifact_id=origin,code='510300.SH',
                field='close',label='收盘价',unit='元',period=period,value=value)
                for i,(period,value) in enumerate(zip(labels, (10, 11, 12))))
        before = deepcopy(observations)
        one, = draft_figures(observations)
        days = ['2026-10-13','2026-10-14','2026-10-15']
        self.assertEqual((one['type'],one['dates'],one['values']), ('line',days,[10,11,12]))
        self.assertEqual(observations,before)
        observations[-2]['value'] = 13
        first, second = draft_figures(observations)
        self.assertEqual(first['dates'],days)
        self.assertEqual(second['dates'],days)
        self.assertEqual(first['values'],[10,11,12])
        self.assertEqual(second['values'],[10,13,12])
        self.assertTrue(all(ref.startswith('first-') for ref in first['data_refs']))
        self.assertTrue(all(ref.startswith('second-') for ref in second['data_refs']))

    def test_month_labels_retain_month_precision_and_do_not_join_mixed_granularity(self):
        facts = [dict(id=f'D{i}',artifact_id='raw',code='macro',field='value',label='指标',
                      unit='%',period=period,value=i)
                 for i,period in enumerate(('202603','2026-02','202601'),1)]
        monthly, = draft_figures(facts)
        self.assertEqual((monthly['type'],monthly['dates']), ('line',['2026-01','2026-02','2026-03']))
        facts[0]['period'] = '2026/03/20'
        mixed, = draft_figures(facts)
        self.assertEqual((mixed['type'],mixed['dates']), ('bar',['2026-01','2026-02','2026-03-20']))
        facts[0]['period'] = '2026/02/30'
        invalid, = draft_figures(facts)
        self.assertEqual(invalid['type'],'bar')
        self.assertIn('2026/02/30',invalid['dates'])

    def test_only_explicit_d_report_basis_changes_the_column_heading(self):
        self.assertEqual(observation_period_heading([{'period_basis':'请求D报告期'}]),'报告期')
        for rows in [[],[{}],[{'period_basis':'发布日期'}],[{'period_basis':'请求D报告期'},{}]]:
            self.assertEqual(observation_period_heading(rows,'期间'),'期间')

    def assert_report_observations(self, tree, expected):
        nodes = tree.xpath('//main//*[@data-observation-id]')
        self.assertEqual({node.get('data-observation-id') for node in nodes}, set(expected))
        for node in nodes:
            ref = node.get('data-observation-id')
            label, day, value = expected[ref]
            self.assertIn(label, node.text_content())
            self.assertIn(day, node.text_content())
            self.assertEqual(node.xpath('.//a[@data-inspection-observation=$ref]/text()', ref=ref), [value])
            link = node.xpath('.//a/@href')[0]
            basis = tree.get_element_by_id(link[1:])
            source_row, = basis.xpath('.//tr[@data-observation-id=$ref]', ref=ref)
            self.assertEqual(source_row.xpath('./td')[2].text_content(), day)
            self.assertEqual(source_row.xpath('./td')[3].text_content(), value)
            self.assertIn('报告期', basis.xpath('.//table[1]//thead//th/text()'))
            self.assertIn('iFinD', basis.text_content())

    def test_both_report_profiles_show_report_days_but_export_raw_periods(self):
        content = retained_content('partial')
        before = canonical(content)
        expected = {'D1': ('营业收入','2024-12-31','100'), 'D2': ('净利润','2024-12-31','9'),
                    'D3': ('经营活动产生的现金流量净额','2024-12-31','15')}
        for profile in ('standard', 'detailed'):
            with self.subTest(profile=profile):
                result = design(content, ROOT, profile=profile)
                tree = html.fromstring(result['html'])
                self.assert_report_observations(tree, expected)
                for reading in tree.xpath('//main//*[@data-observation-id]'):
                    if profile == 'standard':
                        self.assertIn('单位待核对', reading.text_content())
                    else:
                        self.assertIn('原始读数为', reading.text_content())
                        self.assertNotIn('单位待核对', reading.text_content())
                        ref = reading.get('data-observation-id')
                        original = tree.get_element_by_id('complete-report-data').xpath('.//tr[@data-observation-id=$ref]', ref=ref)
                        self.assertEqual([row[-1].text_content() for row in original], ['原始单位待核对'])
                self.assertFalse(tree.xpath('//main//figure'))
                self.assertEqual([row[1:4] for row in result['document']['dataset']['rows']],
                    [[label, '20241231', int(value)] for label, _, value in expected.values()])
        self.assertEqual(canonical(content), before)

    def test_partial_standard_readings_require_the_bound_scope_and_original_cell(self):
        for change in ('other task', 'edited cell', 'unrequested field'):
            with self.subTest(change=change):
                content = retained_content('partial')
                scope = content['draft']['financial_period_scope']
                if change == 'other task':
                    scope['binding']['task_id'] = 'other-task'
                elif change == 'edited cell':
                    content['draft']['facts'][0].update(value=999, raw_value=999)
                    scope['facts_hash'] = fingerprint(content['draft']['facts'])
                else:
                    scope['comparisons'] = [group for group in scope['comparisons']
                                            if group['field'] != 'ths_revenue_stock']
                content.pop('content_hash')
                content['content_hash'] = fingerprint(content)
                tree = html.fromstring(design(content, ROOT)['html'])
                refs = tree.xpath('//main//*[@data-observation-id]/@data-observation-id')
                self.assertEqual(refs, [] if change == 'other task' else ['D2', 'D3'])

    def test_detailed_sparse_readings_and_tables_agree_on_days(self):
        content = retained_content()
        result = design(content, ROOT, profile='detailed')
        tree = html.fromstring(result['html'])
        self.assert_report_observations(tree, {
            'D1': ('营业收入','2024-12-31','100'), 'D4': ('营业收入','2025-12-31','120'),
            'D2': ('净利润','2024-12-31','9'), 'D5': ('净利润','2025-12-31','12'),
            'D3': ('经营活动产生的现金流量净额','2024-12-31','15'),
            'D6': ('经营活动产生的现金流量净额','2025-12-31','10')})
        self.assertTrue(tree.xpath('//main//th[text()="报告期"]'))
        self.assertFalse(tree.xpath('//main//figure'))

    def test_period_formatting_never_rewrites_an_eight_digit_amount(self):
        content=retained_content('partial');content['draft']['facts'][0].update(value=20241231,raw_value=20241231)
        content.pop('content_hash');content['content_hash']=fingerprint(content)
        result=design(content,ROOT,profile='detailed');tree=html.fromstring(result['html'])
        row, = tree.xpath('//main//*[@data-observation-id="D1"]')
        self.assertEqual(row.xpath('.//a[@data-inspection-observation="D1"]/text()'), ['20,241,231'])
        self.assertIn('2024-12-31',row.text_content())
        original, = tree.get_element_by_id('complete-report-data').xpath('.//tr[@data-observation-id="D1"]')
        self.assertEqual(original[-2].text_content(), '20241231')
        self.assertEqual(result['document']['dataset']['rows'][0][3],20241231)

    def test_publication_and_observation_dates_cannot_replace_a_report_period(self):
        content=retained_content('partial');fact=content['draft']['facts'][0]
        fact.update(observation_date='2025-02-15',available_at='2025-03-01',publication_date='2025-02-20')
        content.pop('content_hash');content['content_hash']=fingerprint(content);before=deepcopy(content)
        tree=html.fromstring(design(content,ROOT,profile='detailed')['html'])
        row, = tree.xpath('//main//*[@data-observation-id="D1"]')
        self.assertIn('2024-12-31', row.text_content())
        for other in ('2025-02-15', '2025-03-01', '2025-02-20'):
            self.assertNotIn(other, row.text_content())
        self.assertEqual(content,before)

    def test_calculation_titles_format_only_the_period_segment(self):
        row={'label':'20241231指标','code':'600519.SH','method':'raw_change_v1','period':'20241231至20251231'}
        before=deepcopy(row)
        self.assertEqual(calculation_title(row),'600519.SH：20241231指标，2024-12-31至2025-12-31')
        self.assertEqual(row,before)

    def test_interim_reader_keeps_dates_independent_of_response_time(self):
        content=interim_content();before=canonical(content)
        self.assertEqual({row['period'] for row in content['draft']['facts']},{'20240630','20250630'})
        report = design(content, ROOT, profile='detailed')
        self.assert_report_observations(html.fromstring(report['html']), {
            'D1': ('营业收入','2024-06-30','100'), 'D4': ('营业收入','2025-06-30','120'),
            'D2': ('净利润','2024-06-30','9'), 'D5': ('净利润','2025-06-30','12'),
            'D3': ('经营活动产生的现金流量净额','2024-06-30','15'),
            'D6': ('经营活动产生的现金流量净额','2025-06-30','10')})
        self.assertEqual(canonical(content),before)

    def test_sparse_interim_comparison_retains_periods_and_growth(self):
        content = interim_content()
        before = canonical(content)
        for profile in ('standard', 'detailed'):
            result = design(content, ROOT, profile=profile)
            tree = html.fromstring(result['html'])
            section = tree.get_element_by_id('logic-1').text_content()
            for token in ('2025-06-30', '20.00%', '33.33%'):
                self.assertIn(token, section)
            self.assertFalse(tree.xpath('//main//figure'))
            self.assertEqual([row[2:4] for row in result['document']['dataset']['rows']],
                [['20240630',100],['20240630',9],['20240630',15],['20250630',120],['20250630',12],['20250630',10]])
        self.assertEqual(canonical(content),before)

    def test_offline_agent_replay_requests_and_reads_the_interim_days(self):
        import tempfile
        from tests.test_industry_sample_workflow import run_industry_sample
        from tests.test_draft_discovery_navigation import retained_inputs
        inputs=retained_inputs()
        with tempfile.TemporaryDirectory(dir=ROOT/'result/acceptance') as folder:
            replay=run_industry_sample(folder,ROOT,[inputs[3],inputs[0]],periods=('20240630','20250630'),
                question='研究证券行业，比较选定样本2024年及2025年中报的收入、净利润和经营现金流。',include_profit=True)
            self.assertEqual(replay['phases'],['draft_plan']*3+['draft_report'])
            task=replay['task'];self.assertEqual({row['period'] for row in task['draft_report']['facts']},{'20240630','20250630'})
            requests=[record['parameters'] for record in task['source_records'] if record.get('operation')=='basic_data_service']
            self.assertEqual({request['indipara'][0]['indiparams'][0] for request in requests},{'20240630','20250630'})
            report = design(replay['paper']['content'], ROOT, profile='detailed')
            tree = html.fromstring(report['html'])
            rows = tree.xpath('//main//tr[@data-observation-id="D1" or @data-observation-id="D4"]')
            self.assertEqual([[cell.text_content() for cell in row.xpath('./td')][1:3] for row in rows],
                             [['2024-06-30','100'],['2025-06-30','120']])

    def test_annual_comparison_uses_fiscal_year_end_days(self):
        content=retained_content()
        content['draft']['logics'][0].update(data_refs=['D1','D4','D2','D5'],calculation_refs=['A1','A2'])
        content.pop('content_hash');content['content_hash']=fingerprint(content)
        report = design(content, ROOT, profile='detailed')
        section = html.fromstring(report['html']).get_element_by_id('logic-1')
        rows = [[cell.text_content() for cell in row.xpath('./td')][:3]
                for row in section.xpath('.//tr[@data-observation-id]')]
        self.assertEqual(rows, [['营业收入','2024-12-31','100'],['净利润','2024-12-31','9'],
                                ['营业收入','2025-12-31','120'],['净利润','2025-12-31','12']])

    def test_period_columns_do_not_change_a_literal_metric_or_object_name(self):
        spec={'kind':'changes','auto_visual':{'scheme':'lollipop','data':{},'ledger':{'columns':['指标','20241231','20251231','同比'],
            'rows':[{'label':'20241231','cells':['100','120','20%']}]}}}
        before=deepcopy(spec);tree=html.fromstring(ledger_html(spec,'<div></div>'))
        self.assertEqual(tree.xpath('.//thead//th/text()'),['指标','2024-12-31','2025-12-31','同比'])
        self.assertEqual(tree.xpath('.//tbody//th/text()'),['20241231'])
        self.assertEqual(spec,before)


if __name__=='__main__':unittest.main()
