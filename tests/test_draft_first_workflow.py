"""First-paper behavior through actual source contracts, renderer and SQLite.

Only provider transports are fake. No real model/data call, browser, installed
App or production Store is used. Retained provider replies carry their original
response hashes and are independent of disposable acceptance runs.
"""
import copy
import hashlib
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from tests import ROOT
from tests.market_observation_fixtures import FIXED_FINANCIAL_RESPONSES, read_captures
from core.session import Session
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, charge, now, fingerprint
from researchhelper.drafts import observations, normalize_report
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import snapshot_record, _record_current_acquisition, _controlled_financial_definitions
from researchhelper.reports import compose, render
from researchhelper.model import ModelService, ModelSettings

QUESTION = '研究比亚迪002594.SZ在2026年上半年的经营表现，对照上年同期，生成报告。'

def html_main_text(value):
    from lxml import html
    return html.document_fromstring(value).xpath('//main')[0].text_content()

REPORT = dict(title='比亚迪经营观察', conclusion='收入、成本、利润与现金回收呈现不同变化，应分开判断。',
    logics=[dict(title='盈利与现金兑现', analysis='结合本期与上期原始取数，比较经营表现与现金兑现的差异。',
                 implication='保留竞争解释后，再评估经营变化能否持续。', risk='附注与业务结构仍需补充。')],
    risks=['单期变化不代表未来表现。'])


def period(parameters):
    return parameters.get('report_period') or next((item['indiparams'][0]
        for item in parameters.get('indipara', []) if item.get('indiparams')), '')


class Model:
    def __init__(self, *, malformed_plan=False, fail_report=False):
        self.calls = []
        self.malformed_plan = malformed_plan
        self.fail_report = fail_report
        self.invalid_optional = False
        self.cite_knowledge = False
        self.knowledge_contexts = []

    def reason(self, task, messages, *, phase, delivery=False, **options):
        self.calls.append(phase)
        charge(task['ledger'], 'model_calls', 1, delivery=delivery)
        if phase == 'draft_plan':
            if self.malformed_plan:
                return 'not-json'
            requests = [dict(id='financial_' + period, source='ifind', operation='basic_data_service',
                parameters=dict(codes='002594.SZ', report_period=period, statement_type='1',
                    indicators=['ths_revenue_stock', 'ths_operating_cost_stock', 'ths_np_stock', 'ths_ncf_from_oa_stock']),
                question_ids=[task['questions'][0]['id']], selection_reason='比较本期与上年同期。')
                for period in ('20260630', '20250630')]
            if self.invalid_optional:
                requests.insert(0, dict(id='optional_bad', unknown=True))
            return json.dumps(dict(data_requests=requests), ensure_ascii=False)
        if self.fail_report:
            raise ContractError('离线模拟正文失败')
        report=copy.deepcopy(REPORT)
        knowledge=json.loads(messages[-1]['content']).get('knowledge_context',{})
        self.knowledge_contexts.append(knowledge)
        if self.cite_knowledge:
            mechanism=next(row for row in knowledge['entries'] if row['type']=='机制')
            report['logics'][0]['knowledge_refs']=[{key:mechanism[key] for key in ('id','version')}]
        return json.dumps(report, ensure_ascii=False)


class DraftFirstWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = FIXED_FINANCIAL_RESPONSES.read_bytes()
        cls.original_hash = hashlib.sha256(raw).hexdigest()
        cls.responses = {key: row['snapshot'] for key, row in read_captures(raw, grouped=True).items()}

    @classmethod
    def tearDownClass(cls):
        assert hashlib.sha256(FIXED_FINANCIAL_RESPONSES.read_bytes()).hexdigest() == cls.original_hash

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='rh-draft-test-')
        self.addCleanup(self.directory.cleanup)
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Real network denied'))
        self.network.start(); self.addCleanup(self.network.stop)
        self.model = Model()
        self.agent = ResearchAgent(ResearchArchive(self.directory.name), ROOT, offline=False,
            model=self.model, require_argument_support=True, draft_first=True)
        self.agent.collector.external = self.transport

    def transport(self, task, source, operation, params, credentials):
        charge(task['ledger'], 'data_requests', 1)
        snapshot = copy.deepcopy(self.responses[operation + ':' + period(params)])
        if operation=='basic_data_service':
            if period(params)==getattr(self,'failed_financial_period',None):
                snapshot['errorcode']=-1
            if getattr(self, 'missing_financial_fields', ()):
                fields = {item['indicator'] for item in params['indipara']}
                items = snapshot['inputParams']['params']
                snapshot['inputParams']['params'] = [item for item in items if item['function'] in fields]
                for table in snapshot['tables']:
                    for field in set(table['table']) - (fields - set(self.missing_financial_fields)):
                        table['table'].pop(field)
        record = snapshot_record(task, source, operation, params, snapshot)
        # Synthetic transport receipt, just as in the existing metadata test
        # harness. It is never exported as proof of actual provider access.
        event = dict(kind='data_requests', source=source, operation=operation,
            fingerprint=record['request_hash'], batch=task['batch'], status='成功' if record['status']=='成功待核验' else '失败', time=now(),
            transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        task['ledger']['dispatches'].append(event)
        if operation == 'basic_data_service':
            record.update(fixed_financial_catalog_version=1,
                fixed_financial_catalog_digest=fingerprint(_controlled_financial_definitions()))
        _record_current_acquisition(task, record, event)
        return record

    def run_task(self):
        task = self.agent.create(QUESTION, research_mode='current')
        result = self.agent.start(task['id'])
        self.assertIsNotNone(result.get('delivery'), result.get('error'))
        self.assertEqual(result['delivery'].get('kind'), 'research_draft')
        return result, self.agent.archive.report(task['id'], result['version'])

    def test_one_sentence_data_to_saved_paper_without_review_prerequisite(self):
        task, paper = self.run_task()
        self.assertEqual(self.model.calls, ['draft_plan', 'draft_report'])
        proposal = task['draft_submissions'][0]
        self.assertEqual(json.loads(proposal['payload']), REPORT)
        self.assertEqual(proposal['origin'], 'model')
        self.assertEqual(proposal['model_call_count'], 2)
        self.assertEqual(len(task['draft_report']['facts']), 8)
        self.assertEqual(task['ledger']['used']['data_requests'], 3)
        self.assertEqual(task['evidence'], [])
        self.assertEqual(task['theses'], [])
        self.assertEqual(task['status'], '部分完成')
        self.assertIn('核心结论', paper['html'])
        self.assertIn('策略逻辑一', paper['html'])
        self.assertIn('经营活动产生的现金流量净额', paper['html'])
        self.assertIn('echarts.init', paper['html'])
        self.assertNotIn('<details', paper['html'])
        self.assertNotIn('原文逐项诊断', paper['html'])
        self.assertNotIn('研究草稿已生成，独立核验', paper['html'])

    def test_normalized_fallback_survives_packaging_failure_without_restarting_research(self):
        from researchhelper.draft_workflow import has_composed_draft
        from researchhelper.service import workspace_task_view
        from researchhelper.report_designer import render_html
        from lxml import html

        task = self.agent.create(QUESTION, research_mode='current')
        self.model.fail_report = True
        with patch('researchhelper.reports.compose', side_effect=OSError('Controlled report packaging failure')):
            failed = self.agent.start(task['id'])
        self.assertEqual(failed['status'], '失败')
        self.assertTrue(has_composed_draft(failed))
        self.assertEqual(failed['draft_report']['origin'], 'data_outline')
        self.assertEqual(len(failed['draft_report']['facts']), 8)
        self.assertFalse(failed.get('pending_content') or failed.get('draft_submissions'))
        view = workspace_task_view(failed)
        self.assertTrue(view['has_pending_content'])
        self.assertFalse(view.get('can_finish_from_data'))
        self.assertNotIn('draft_composition_binding', view)
        with self.assertRaisesRegex(ContractError, '重试保存'):
            self.agent.start(task['id'], retained_data_only=True)
        for changed in ('report', 'source', 'batch'):
            with self.subTest(changed=changed):
                draft = copy.deepcopy(failed)
                if changed == 'report':
                    draft['draft_report']['conclusion'] = '旧正文'
                elif changed == 'source':
                    draft['source_records'][0]['question_ids'] = []
                else:
                    draft['batch'] += 1
                self.assertFalse(has_composed_draft(draft))

        reopened = ResearchAgent(ResearchArchive(self.directory.name), ROOT, offline=True,
            require_argument_support=True, draft_first=True)
        self.addCleanup(reopened.close_runtime)
        with patch('researchhelper.draft_workflow.normalize_report', side_effect=AssertionError('No new writing')):
            with patch('researchhelper.reports.render', side_effect=OSError('Controlled report rendering failure')):
                with self.assertRaises(OSError):
                    reopened.retry_save(task['id'])
            staged = reopened.archive.get(task['id'])
            self.assertTrue(staged.get('pending_content'))
            self.assertFalse(staged.get('pending_html'))
            done = reopened.retry_save(task['id'])
        self.assertTrue(done.get('delivery'))
        self.assertEqual(done['draft_report'], failed['draft_report'])
        self.assertEqual((done['id'], done['version'], done['batch'], done['input_hash']),
                         (failed['id'], failed['version'], failed['batch'], failed['input_hash']))
        self.assertEqual(done['ledger']['dispatches'], failed['ledger']['dispatches'])
        for field in ('data_requests', 'model_calls'):
            self.assertEqual(done['ledger']['used'][field], failed['ledger']['used'][field])
        self.assertEqual(len(reopened.archive.delivery_versions(task['id'])), 1)
        self.assertFalse(has_composed_draft(done))
        for profile in ('standard', 'detailed'):
            report = reopened.archive.report(task['id'], 1)
            main = html.document_fromstring(render_html(report['content'], ROOT, profile=profile)).find('.//main')
            self.assertEqual(report['content']['draft']['conclusion'], failed['draft_report']['conclusion'])
            summary = main.xpath('.//*[@id="summary"]')[0]
            self.assertEqual([link.get('data-original-display') or link.text_content()
                              for link in summary.xpath('.//a[@data-calculation-ref]')],
                             ['7.13%', '23.10%', '17.28%'])
            self.assertNotIn('Controlled report', main.text_content())

    def test_locked_knowledge_reaches_the_saved_first_report_in_the_existing_two_calls(self):
        self.model.cite_knowledge=True
        task,paper=self.run_task()
        self.assertEqual(self.model.calls,['draft_plan','draft_report'])
        self.assertEqual(task['ledger']['used']['model_calls'],2)
        self.assertEqual(task['ledger']['used']['data_requests'],3)
        refs=paper['content']['draft']['logics'][0]['knowledge_refs']
        self.assertEqual(len(refs),1)
        entry=next(row for row in task['knowledge']['entries'] if row['id']==refs[0]['id'])
        self.assertEqual(refs[0]['version'],entry['version'])
        self.assertEqual(refs[0]['entry_hash'],fingerprint(entry))
        self.assertIn(entry['content'],paper['html'])
        self.assertEqual(self.model.knowledge_contexts[0],paper['content']['draft']['knowledge_context'])

    def test_missing_data_still_produces_a_report(self):
        self.agent.collector.external = lambda *args: (_ for _ in ()).throw(ContractError('离线模拟缺数'))
        task, paper = self.run_task()
        self.assertEqual(task['draft_report']['facts'], [])
        self.assertEqual(paper['content']['draft']['conclusion'], REPORT['conclusion'])
        self.assertEqual(paper['content']['report_kind'],'research_draft')
        self.assertNotIn('研究草稿',html_main_text(paper['html']))
        self.assertNotIn('离线模拟缺数', paper['html'])

    def test_failed_financial_response_keeps_originals_but_not_residual_numbers(self):
        self.failed_financial_period='20260630'
        task,paper=self.run_task()
        failed=next(row for row in task['source_records'] if row['operation']=='basic_data_service' and period(row['parameters'])=='20260630')
        self.assertTrue(failed['snapshot']['tables'])
        self.assertEqual(len(task['draft_report']['facts']),4)
        self.assertTrue(all(row['period']=='20250630' for row in task['draft_report']['facts']))
        # Independent same-period ratios remain usable; missing current data
        # must not manufacture a comparison across the two reporting periods.
        allowed={row['id'] for row in task['draft_report']['facts']}
        for calculation in task['draft_report']['calculations']:
            self.assertEqual(calculation['period'],'20250630')
            self.assertTrue(set(calculation['data_refs']) <= allowed)
            self.assertNotIn('yoy',calculation['method'])
        self.assertEqual(task['draft_source_issues'][0]['artifact_id'],failed['id'])
        self.assertEqual(next(node['status'] for node in task['nodes'] if node['id']=='evidence'),'部分成功')
        self.assertTrue(paper['html']);self.assertEqual(self.model.calls,['draft_plan','draft_report'])
        self.assertEqual(task['ledger']['used']['data_requests'],3)

    def test_bad_optional_request_does_not_discard_independent_data(self):
        self.model.invalid_optional = True
        task, _ = self.run_task()
        self.assertEqual(len(task['draft_report']['facts']), 8)
        self.assertTrue(task.get('draft_notices'))
        self.assertEqual(task['ledger']['used']['data_requests'], 3)

    def test_cancel_is_respected_without_discarding_spent_budget(self):
        original = self.model.reason
        def reason(task, messages, **options):
            value = original(task, messages, **options)
            if options['phase'] == 'draft_report':
                self.agent.cancel(task['id'])
            return value
        self.model.reason = reason
        task = self.agent.create(QUESTION, research_mode='current')
        result = self.agent.start(task['id'])
        self.assertEqual(result['status'], '已取消')
        self.assertIsNone(result['delivery'])

    def test_updated_paper_does_not_overwrite_previous_report(self):
        task, paper = self.run_task()
        updated = self.agent.prepare_update(task['id'])
        self.assertNotIn('draft_report', updated)
        result = self.agent.start(task['id'], dict(draft_report=dict(REPORT, conclusion='第二版研究初稿。'), data_requests=[]))
        self.assertIsNotNone(result['delivery'], result.get('error'))
        self.assertEqual(result['version'], 2)
        self.assertEqual(self.agent.archive.report(task['id'], 1)['html'], paper['html'])

    def test_bad_planning_format_does_not_block_data_outline(self):
        self.model.malformed_plan = True
        task, paper = self.run_task()
        self.assertEqual(self.model.calls, ['draft_plan','draft_report'])
        self.assertEqual(task['draft_report']['origin'], 'model')
        self.assertTrue(paper['content']['draft']['logics'])
        self.assertEqual(paper['content']['draft']['conclusion'],REPORT['conclusion'])

    def test_duplicate_planning_field_stops_acquisition_and_keeps_the_report(self):
        reason = self.model.reason

        def reply(task, messages, *, phase, **options):
            body = reason(task, messages, phase=phase, **options)
            if phase == 'draft_plan':
                return '{"data_requests":[],' + body[1:]
            return body

        with patch.object(self.model, 'reason', side_effect=reply):
            task, paper = self.run_task()
        self.assertEqual(self.model.calls, ['draft_plan', 'draft_report'])
        self.assertFalse(any(row.get('operation') == 'basic_data_service' for row in task['source_records']))
        self.assertTrue(paper['html'])

    def test_model_outage_preserves_the_stated_close_window(self):
        from researchhelper.market_calendar import FUNCTION
        from researchhelper.evidence import IFIND_QUOTE_FUNCTION
        from researchhelper.mainland_quotes import STOCK_DAILY

        first, last = '2026-10-19', '2026-10-22'
        dates = ['2026-10-19', '2026-10-20', '2026-10-21', '2026-10-22']
        quote = dict(codes='600519.SH', indicators='close', startdate=first, enddate=last,
                     functionpara=IFIND_QUOTE_FUNCTION)
        calendar = dict(marketcode='212001', startdate=first, enddate=last, functionpara=FUNCTION)
        seen = []

        def transport(task, source, operation, params, credentials):
            if source == 'official' and operation == STOCK_DAILY:
                seen.append(operation)
                charge(task['ledger'], 'data_requests')
                raise ContractError('该测试的公开日报未覆盖指定区间。')
            self.assertEqual(source, 'ifind')
            self.assertEqual(params, {'cmd_history_quotation': quote, 'get_trade_dates': calendar}[operation])
            seen.append(operation)
            if operation == 'cmd_history_quotation':
                response = dict(errorcode=0, tables=[dict(thscode='600519.SH', time=[first, last],
                    table=dict(close=[100, 110]))])
            else:
                response = dict(errorcode=0, tables=dict(time=dates))
            charge(task['ledger'], 'data_requests')
            record = snapshot_record(task, source, operation, params, response)
            event = dict(kind='data_requests', source=source, operation=operation,
                fingerprint=record['request_hash'], batch=task['batch'], status='成功', time=now(),
                transport_isolated=True, network_request_started=True, network_worker_reaped=True)
            task['ledger']['dispatches'].append(event)
            return _record_current_acquisition(task, record, event)

        settings = ModelSettings(Path(self.directory.name) / 'offline-provider')
        settings.save(dict(endpoint='https://fixture.invalid', model='fixture', api_key='TEST_ONLY'))
        self.agent.model = ModelService(settings, offline=False, journal=self.agent._journal)
        self.agent.source_credentials = {'ifind': {'access_token': 'fixture'}}
        self.agent.collector.external = transport
        task = self.agent.create(f'计算600519.SH在{first}至{last}的区间收盘涨跌幅。分析这段上涨能否持续。', research_mode='current')
        self.assertFalse(self.agent.can_run_without_model(task))
        error = HTTPError('https://fixture.invalid/chat/completions', 402, 'offline', {}, None)
        with patch.object(self.agent.model, '_request_bytes', side_effect=error) as model:
            result = self.agent.start(task['id'])
        model.assert_called_once()
        self.assertEqual(result['ledger']['used']['model_calls'], 1)
        self.assertEqual(result['ledger']['used']['data_requests'], 3)
        self.assertEqual(seen, ['get_trade_dates', 'cmd_history_quotation', STOCK_DAILY])
        draft = result['draft_report']
        self.assertEqual(draft['origin'], 'data_outline')
        self.assertEqual([row['value'] for row in draft['facts']], [100, 110])
        rate, = [row for row in draft['calculations'] if row['method'] == 'raw_change_v1']
        self.assertEqual((rate['window_start'], rate['window_end'], rate['display']), (first, last, '10.00'))
        report = self.agent.archive.report(task['id'], 1)
        self.assertTrue(report['html_integrity_verified'])
        self.assertIn('10.00%', html_main_text(report['html']))
        self.assertIn('2026-10-20、2026-10-21', html_main_text(report['html']))

    def test_window_recovery_skips_unrequested_sources_and_bases(self):
        from researchhelper.draft_sources import stated_window_requests

        title = '核对600519.SH在2026-10-19至2026-10-22的区间收盘涨跌幅'
        for question in (title+'，只使用交易所公告数据。', title+'，不联网。',
                         title+'，不查收盘价。', title+'，用前复权口径。',
                         '比较600519.SH的收盘价和510300.SH的净值，区间为2026-10-19至2026-10-22。',
                         '核对510300.SH在2026-10-19至2026-10-22的单位净值涨跌幅。只用本地材料。',
                         '核对510300.SH在2026-10-19至2026-10-22的累计净值。',
                         '核对510300.SH在2026-10-19至2026-10-22的单位净值与持有人总回报。',
                         '核对中国CPI在2026年1月至9月的逐月读数。'):
            with self.subTest(question=question):
                task = self.agent.create(question, research_mode='current')
                self.assertEqual(stated_window_requests(task), [])
        history = self.agent.create(title+'，截至2026年10月22日14时30分。')
        self.assertEqual(stated_window_requests(history), [])

    def test_mixed_windows_keep_separate_subjects_and_metric_exclusions(self):
        from researchhelper.draft_sources import stated_window_requests

        early, late = '2026-10-19至2026-10-22', '2026-10-29至2026-10-30'
        stock = f'600519.SH在{early}的收盘价'
        etf = f'510300.SH在{late}的单位净值'
        quote = ('cmd_history_quotation', '600519.SH', '2026-10-19', '2026-10-22')
        nav = ('date_sequence', '510300.SH', '2026-10-29', '2026-10-30')
        for question, expected in (
            (f'核对{stock}；核对{etf}。', {quote, nav}),
            (f'核对{stock}，并核对{etf}。', {quote, nav}),
            (f'核对{stock}以及{etf}。', {quote, nav}),
            (f'核对{early}的600519.SH收盘价，以及{etf}。', {quote, nav}),
            (f'核对{stock.replace("收盘价", "前复权收盘价")}；核对{etf}。', {nav}),
            (f'核对{stock}；核对{etf.replace("单位净值", "累计净值")}。', {quote}),
            (f'核对{stock}；核对{etf}。不要查询单位净值。', {quote}),
            (f'核对{stock}；核对{etf}。不要查询收盘价。', {nav}),
            (f'核对{stock}；核对{etf}。只使用本地材料。', set()),
            (f'核对600519.SH和510300.SH在{late}的收盘价和单位净值。', set()),
            (f'比较600519.SH和510300.SH在{late}的单位净值。', set()),
            (f'核对510300.SH与510500.SH在{late}的单位净值。', {
                nav, ('date_sequence', '510500.SH', '2026-10-29', '2026-10-30')}),
        ):
            with self.subTest(question=question):
                task = self.agent.create(question, research_mode='current')
                requests = stated_window_requests(task)
                self.assertEqual({(request['operation'], request['parameters']['codes'],
                                   request['parameters']['startdate'], request['parameters']['enddate'])
                                  for request in requests}, expected)

    def test_direct_mixed_market_windows_preserve_a_missing_nav_endpoint(self):
        from io import BytesIO
        from zipfile import ZipFile
        from lxml import etree
        from lxml import html
        from researchhelper.artifact_exporter import export_report
        from researchhelper.draft_sources import stated_window_requests
        from researchhelper.report_designer import render_html

        prices = ['2026-10-19', '2026-10-20', '2026-10-21', '2026-10-22']
        nav_days = ['2026-10-29', '2026-10-30']
        question = ('核对600519.SH在2026-10-19至2026-10-22的区间收盘涨跌幅；'
                    '核对510300.SH在2026-10-29至2026-10-30的单位净值涨跌幅。')
        self.agent.source_credentials = {'ifind': {'access_token': 'fixture'}}
        task = self.agent.create(question, research_mode='current')
        self.assertTrue(self.agent.can_run_without_model(task))

        snapshots = {
            'cmd_history_quotation:': dict(errorcode=0, tables=[
                dict(thscode='600519.SH', time=prices, table=dict(close=[100, 104, 108, 110]))]),
            'get_trade_dates:': dict(errorcode=0, tables=dict(time=prices)),
            'date_sequence:': dict(errorcode=0, tables=[
                dict(thscode='510300.SH', time=nav_days, table=dict(ths_unit_nvnf_fund=[4.1176, None]))]),
        }
        with patch.dict(self.responses, snapshots):
            done = self.agent.start(task['id'])
        self.assertEqual(self.model.calls, [])
        self.assertEqual([row['operation'] for row in done['source_records']],
                         ['get_trade_dates', 'cmd_history_quotation', 'date_sequence'])
        self.assertEqual(stated_window_requests(done), [])
        paper = self.agent.archive.report(task['id'], 1)
        self.assertTrue(paper['html_integrity_verified'])
        gap, = done['draft_report']['readout_gaps']
        self.assertIn('510300.SH', gap)
        self.assertIn('缺少2026-10-30的可用单位净值', gap)
        self.assertFalse(any(row['code']=='510300.SH' and row['method']=='raw_change_v1'
                             for row in done['draft_report']['calculations']))
        for profile in ('standard', 'detailed'):
            tree = html.document_fromstring(render_html(paper['content'], ROOT, profile=profile))
            links = tree.get_element_by_id('summary').xpath('.//a[@class="quantity-link"]')
            self.assertEqual({link.text_content() for link in links}, {'10.00%', '4.1176'})
            self.assertEqual(tree.find('.//main').text_content().count(gap), 1)
            # 10.00% and the original ETF observation resolve to different
            # anchors in the detailed Word file, using the existing paper.
            receipt = export_report(paper['content'], ROOT, Path(self.directory.name)/'exports',
                                    profile=profile, format='docx')
            with ZipFile(BytesIO(Path(receipt['path']).read_bytes())) as package:
                word = etree.fromstring(package.read('word/document.xml'))
            namespace = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            word_links = word.xpath('//w:hyperlink', namespaces=namespace)
            self.assertIn(gap, ''.join(word.xpath('//w:t/text()', namespaces=namespace)))
            if profile == 'standard':
                self.assertFalse(word_links)
                continue
            self.assertEqual([link.text_content() for link in links], [
                ''.join(link.xpath('.//w:t/text()', namespaces=namespace)) for link in word_links])
            for label, target, expected in zip(('10.00%', '4.1176'), word_links,
                                               ('计算依据', '2026-10-29'), strict=True):
                name, = target.xpath('./@w:anchor', namespaces=namespace)
                mark, = word.xpath('//w:bookmarkStart[@w:name=$name]', name=name, namespaces=namespace)
                row = next(mark.iterancestors('{'+namespace['w']+'}tr'), None)
                context = row if row is not None else mark.getparent()
                text = ''.join(context.xpath('.//w:t/text()', namespaces=namespace))
                self.assertIn(expected, text)
                if label == '4.1176':
                    self.assertIn(label, text)
            self.assertEqual(self.agent.archive.report(task['id'], 1), paper)

    def test_stated_nav_window_survives_planner_failure_with_exact_dates(self):
        from researchhelper.draft_sources import stated_window_requests
        from researchhelper.report_designer import render_html
        from researchhelper.draft_visuals import _calculation_dependencies, planned_figures

        code, field = '510300.SH', 'ths_unit_nvnf_fund'
        first, middle, last = '2026-10-28', '2026-10-29', '2026-10-30'
        self.model.malformed_plan = True
        for dates, values, missing in (([middle,last],[4.1176,4.0609],first),
                ([first,middle,last],[4.13,4.1176,4.0609],None),
                ([first,middle,last],[4.13,4.1176,None],last)):
            with self.subTest(dates=dates, values=values):
                self.model.calls.clear()
                question = f'核对{code}在{first}至{last}的单位净值涨跌幅。'
                task = self.agent.create(question, research_mode='current')
                request, = stated_window_requests(task)
                params = dict(codes=code, startdate=first, enddate=last, functionpara={'Fill':'Blank'},
                              indipara=[dict(indicator=field,indiparams=[''])])
                self.assertEqual(request['parameters'], params)
                self.assertEqual(request['question_ids'], ['q1'])
                response = dict(errorcode=0, tables=[dict(thscode=code, time=dates, table={field:values})])
                with patch.dict(self.responses, {'date_sequence:':response}):
                    result = self.agent.start(task['id'])
                self.assertEqual(self.model.calls, ['draft_plan', 'draft_report'])
                self.assertEqual(result['ledger']['used']['data_requests'], 1)
                self.assertEqual(stated_window_requests(result), [])
                draft = result['draft_report']
                self.assertEqual([row['value'] for row in draft['facts']], values)
                changes = [row for row in draft['calculations'] if row['method']=='raw_change_v1']
                report = self.agent.archive.report(task['id'], 1)
                content = report['content']
                self.assertTrue(report['html_integrity_verified'])
                detailed = html_main_text(render_html(content, ROOT, profile='detailed'))
                if missing:
                    self.assertFalse(changes)
                    self.assertIn('缺少'+missing+'的可用单位净值', html_main_text(report['html']))
                    self.assertIn('缺少'+missing+'的可用单位净值', detailed)
                    self.assertIn(dict(code=code,field=field), draft['incomplete_quote_series'])
                    self.assertFalse(any(chart['type']=='line' and chart['field']==field
                                         for chart in planned_figures(content)))
                else:
                    change, = changes
                    self.assertEqual((change['window_start'],change['window_end'],change['display']),
                                     (first,last,'-1.67'))
                    self.assertIn(change['id'], _calculation_dependencies(content))
                    self.assertTrue(any(chart['field']==field for chart in planned_figures(content)))

    def test_empty_plan_still_queries_explicit_nav_and_reports_nulls(self):
        from lxml import html
        from researchhelper.draft_sources import stated_window_requests
        from researchhelper.report_designer import render_html

        code, field = '510300.SH', 'ths_unit_nvnf_fund'
        dates = ['2026-10-29', '2026-10-30']

        def reply(task, messages, *, phase, delivery=False, **options):
            self.model.calls.append(phase)
            charge(task['ledger'], 'model_calls', 1, delivery=delivery)
            return '{"data_requests":[]}' if phase == 'draft_plan' else '{"title":"单位净值核对"}'

        for values, missing in (([4.1176, 4.0609], []), ([4.1176, None], dates[1:]), ([None, None], dates)):
            with self.subTest(values=values):
                self.model.calls.clear()
                question = f'核对{code}在{dates[0]}至{dates[1]}的单位净值涨跌幅。'
                task = self.agent.create(question, research_mode='current')
                response = dict(errorcode=0, tables=[dict(thscode=code, time=dates, table={field:values})])
                with patch.object(self.model, 'reason', side_effect=reply), patch.dict(self.responses, {'date_sequence:':response}):
                    done = self.agent.start(task['id'])
                self.assertEqual(self.model.calls, ['draft_plan', 'draft_report'])
                self.assertEqual(done['ledger']['used']['data_requests'], 1)
                self.assertEqual(stated_window_requests(done), [])
                draft = done['draft_report']
                self.assertEqual([row['value'] for row in draft['facts']], values)
                evidence = next(node['status'] for node in done['nodes'] if node['id'] == 'evidence')
                self.assertEqual(evidence, '部分成功' if all(value is None for value in values) else '成功')
                paper = self.agent.archive.report(task['id'], 1)
                self.assertTrue(paper['html_integrity_verified'])
                for profile in ('standard', 'detailed'):
                    page = html.document_fromstring(render_html(paper['content'], ROOT, profile=profile))
                    summary = page.get_element_by_id('summary').text_content()
                    if missing:
                        gap, = draft['readout_gaps']
                        self.assertIn('缺少'+'、'.join(missing)+'的可用单位净值', gap)
                        self.assertEqual(page.find('.//main').text_content().count(gap), 1)
                        self.assertIn('4.1176' if values[0] is not None else gap, summary)
                    else:
                        self.assertFalse(draft.get('readout_gaps'))
                        self.assertIn('1.38%', summary)

    def test_fixed_financial_windows_recover_planning_failures_and_omissions(self):
        from researchhelper.draft_sources import acquisition_coverage, stated_financial_supplements
        from researchhelper.report_designer import render_html

        code, revenue, profit = '002594.SZ', 'ths_revenue_stock', 'ths_np_stock'
        question = f'核对比亚迪{code}在2025年和2026年上半年合并报表的营业收入和净利润，并分析盈利变化原因。'
        periods = ('20250630', '20260630')
        self.missing_financial_fields = ('fixture_projection_only',)
        reason = self.model.reason
        cases = [(False, plan) for plan in ('broken', 'empty', 'incomplete', 'partial_return', 'complete')]
        cases.extend((True, plan) for plan in ('incomplete', 'complete'))
        for configured, plan in cases:
            with self.subTest(configured=configured, plan=plan):
                self.agent.source_credentials = {'ifind': {'access_token': 'fixture'}} if configured else {}
                self.model.calls.clear()
                calls = []
                def reply(task, messages, *, phase, **options):
                    body = reason(task, messages, phase=phase, **options)
                    if phase != 'draft_plan':
                        return body
                    if configured:
                        coverage = json.loads(messages[-1]['content'])['acquisition_coverage']
                        self.assertTrue(all(not row['missing_indicators'] for row in coverage['stated_financial_periods']))
                    if plan == 'broken':
                        return '{'
                    if self.model.calls.count('draft_plan') > 1 or plan == 'empty':
                        return '{"data_requests":[]}'
                    picked = {p: [revenue, profit] for p in periods}
                    if plan == 'incomplete':
                        picked = {'20260630': [revenue]}
                    return json.dumps(dict(data_requests=[
                        dict(id='financial_'+p, source='ifind', operation='basic_data_service',
                             parameters=dict(codes=code, report_period=p, statement_type='1', indicators=fields),
                             question_ids=['q1'], selection_reason='取得本期同口径数据。')
                        for p, fields in picked.items()]))

                def transport(task, source, operation, params, credentials):
                    calls.append((operation, params))
                    return self.transport(task, source, operation, params, credentials)

                self.failed_financial_period = '20250630' if plan == 'partial_return' else None
                self.agent.collector.external = transport
                with patch.object(self.model, 'reason', side_effect=reply):
                    created = self.agent.create(question, research_mode='current')
                    result = self.agent.start(created['id'])
                self.assertEqual(calls[0][0], 'get_limit_policy')
                self.assertTrue(all(operation=='basic_data_service' for operation, _ in calls[1:]))
                query_cells = [(item['indiparams'][0], item['indicator'])
                               for _, params in calls[1:] for item in params['indipara']]
                self.assertCountEqual(query_cells, [(p,f) for p in periods for f in (revenue,profit)])
                self.assertEqual(len(calls), 4 if plan == 'incomplete' and not configured else 3)
                self.assertEqual(self.model.calls, ['draft_plan', 'draft_report'])
                coverage = acquisition_coverage(result)
                self.assertFalse(stated_financial_supplements(result, coverage))
                self.assertTrue(result['delivery'])
                paper = self.agent.archive.report(result['id'], 1)
                for profile in ('standard', 'detailed'):
                    content = html_main_text(render_html(paper['content'], ROOT, profile=profile))
                    self.assertEqual('2025-06-30报告期原值尚缺' in content, plan=='partial_return')
                self.assertEqual(len(result['draft_report']['facts']), 2 if plan=='partial_return' else 4)
                changes = [row for row in result['draft_report']['calculations'] if row['method']=='raw_change_v1']
                self.assertEqual(len(changes), 0 if plan=='partial_return' else 2)

    def test_strategy_plan_extends_each_prefetched_period_without_repeating_cells(self):
        from researchhelper.draft_workflow import _missing_financial_fields
        from researchhelper.financial_sources import financial_request_parameters

        self.agent.source_credentials = {'ifind': {'access_token': 'fixture'}}
        self.missing_financial_fields = ('fixture_projection_only',)
        question = ('研究比亚迪002594.SZ，比较2026年与2025年上半年合并报表的营业收入、净利润和经营现金流，'
                    '形成策略逻辑并生成报告。')
        task = self.agent.create(question, research_mode='current', limits={'model_calls': 2})
        result = self.agent.start(task['id'])
        self.assertTrue(result['delivery'])
        self.assertEqual(self.model.calls, ['draft_plan', 'draft_report'])
        fields = ('ths_revenue_stock', 'ths_np_stock', 'ths_ncf_from_oa_stock', 'ths_operating_cost_stock')
        expected = [(day, field) for day in ('20250630', '20260630') for field in fields]
        submitted = [(item['indiparams'][0], item['indicator']) for row in result['source_records']
                     if row['operation'] == 'basic_data_service' for item in row['parameters']['indipara']]
        self.assertCountEqual(submitted, expected)
        self.assertCountEqual([(row['period'], row['field']) for row in result['draft_report']['facts']], expected)

        plan = result['draft_acquisition_checkpoint']['requests'][0]
        original = copy.deepcopy(plan)
        params = plan['parameters']
        self.assertCountEqual(params['indicators'], fields)
        known = {('002594.SZ', field, params['report_period'], '1'): set(plan['question_ids']) for field in fields[:3]}
        wire = financial_request_parameters(result, plan['operation'], params)
        pending = _missing_financial_fields(result, dict(plan, parameters=wire), set(known), known)
        self.assertEqual([item['indicator'] for item in pending['parameters']['indipara']], [fields[-1]])
        completed = {**known, ('002594.SZ', fields[-1], params['report_period'], '1'): set(plan['question_ids'])}
        self.assertIsNone(_missing_financial_fields(result, plan, set(known), completed))
        for other in (dict(plan, question_ids=['unrelated']), dict(plan, parameters=dict(params, statement_type='2')),
                      dict(plan, parameters=dict(params, indicators=[*fields, fields[0]]))):
            self.assertEqual(_missing_financial_fields(result, other, set(known), known), other)
        self.assertEqual(plan, original)

    def test_direct_financial_report_uses_only_requested_fields_and_never_calls_model(self):
        from lxml import html
        from researchhelper.report_designer import render_html

        question = ('比较比亚迪002594.SZ在2025年和2026年上半年合并报表的营业收入、净利润和经营现金流，'
                    '生成报告。仅用iFinD。不下载PDF。')
        expected_fields = {'ths_revenue_stock', 'ths_np_stock', 'ths_ncf_from_oa_stock'}
        self.missing_financial_fields = ('projection_only',)
        for failed in ('', '20250630'):
            with self.subTest(failed=failed):
                self.failed_financial_period = failed
                task = self.agent.create(question, research_mode='current')
                with patch.object(self.model, 'reason', side_effect=AssertionError('Direct readout cannot call the model')):
                    result = self.agent.start(task['id'])
                self.assertTrue(result['delivery'])
                self.assertEqual(result['ledger']['used']['model_calls'], 0)
                self.assertEqual([row['operation'] for row in result['ledger']['dispatches']],
                                 ['get_limit_policy', 'basic_data_service', 'basic_data_service'])
                cells = [(period(row['parameters']), {item['indicator'] for item in row['parameters']['indipara']})
                         for row in result['source_records'] if row['operation'] == 'basic_data_service']
                self.assertEqual(cells, [(p, expected_fields) for p in ('20250630', '20260630')])
                draft = result['draft_report']
                self.assertEqual(draft['organization'], 'comparison')
                self.assertEqual({row['field'] for row in draft['facts']}, expected_fields)
                self.assertEqual(len(draft['facts']), 3 if failed else 6)
                self.assertEqual(len([c for c in draft['calculations'] if c['method'] == 'raw_change_v1']), 0 if failed else 3)
                saved = self.agent.archive.report(result['id'], 1)
                for profile in ('standard', 'detailed'):
                    page = html.document_fromstring(render_html(saved['content'], ROOT, profile=profile))
                    summary = page.get_element_by_id('summary')
                    self.assertEqual(len(summary.xpath('.//a[@class="quantity-link"]')), 3)
                    self.assertEqual('2025-06-30报告期原值尚缺' in page.find('.//main').text_content(), bool(failed))
                    self.assertNotIn('策略逻辑', page.find('.//main').text_content())

    def test_financial_field_exclusions_preserve_positive_lookups(self):
        from researchhelper.draft_sources import stated_window_requests
        from researchhelper.financial_sources import direct_financial_scope

        revenue, profit = 'ths_revenue_stock', 'ths_np_stock'
        prefix = '核对比亚迪002594.SZ在2026年上半年合并报表的'
        for tail, expected in (
                ('营业收入，剔除净利润、营业成本和经营现金流。', [revenue]),
                ('营业收入，不要净利润和经营现金流。', [revenue]),
                ('排除净利润和经营现金流，再核对营业收入。', [revenue]),
                ('营业收入和净利润，剔除净利润。', [revenue]),
                ('营业收入和净利润。剔除净利润。', [revenue]),
                ('营业收入，剔除净利润和经营现金流，再查询净利润。', [revenue, profit]),
                ('营业收入，无需查询扣非净利润和经营现金流，再查询净利润。', [revenue, profit]),
                ('营业收入，排除净利润。不要联网。', []),
                ('营业收入，无需查询净利润。不用iFinD。', []),
                ('营业收入，不查净利润。只使用本地材料。', []),
                ('营业收入，无需查询净利润。禁止取数。', [])):
            with self.subTest(tail=tail):
                task = self.agent.create(prefix + tail, research_mode='current')
                requests = stated_window_requests(task)
                self.assertEqual([r['parameters']['indicators'] for r in requests], [expected] if expected else [])
                scope = direct_financial_scope(task)
                self.assertEqual({c[1] for c in scope['cells']} if scope else set(), set(expected))

        question = (prefix + '营业收入，排除净利润和经营现金流；'
                    '核对600519.SH的2025年年报合并报表净利润。')
        task = self.agent.create(question, research_mode='current')
        self.assertEqual([(p['codes'], p['report_period'], p['indicators'])
                          for p in (r['parameters'] for r in stated_window_requests(task))],
                         [('002594.SZ', '20260630', [revenue]), ('600519.SH', '20251231', [profit])])

    def test_grouped_financial_exclusions_use_the_same_skill_plan_and_delivered_observation(self):
        question = ('核对比亚迪002594.SZ在2026年上半年合并报表的营业收入，'
                    '无需查询净利润、营业成本和经营现金流，生成报告。')
        self.missing_financial_fields = ('projection_only',)
        with tempfile.TemporaryDirectory() as project:
            session = Session(Path(project), allow_network=True, source_credentials={})
            self.addCleanup(session.agent.close_runtime)
            session.agent.collector.external = self.transport
            task = session.create(question)
            policy, = session.tools(task['id'], scope='acquisition')['direct_financial_report']
            self.assertEqual(policy['operation'], 'get_limit_policy')
            session.draft(task['id'], data_requests=[policy], defer_delivery=True)
            request, = session.tools(task['id'], scope='acquisition')['direct_financial_report']
            self.assertEqual(request['parameters']['indicators'], ['ths_revenue_stock'])
            result = session.draft(task['id'], data_requests=[request])
            self.assertTrue(result['delivery'])
            self.assertEqual(result['ledger']['used']['model_calls'], 0)
            self.assertEqual(result['ledger']['used']['data_requests'], 2)
            fact, = result['draft_report']['facts']
            self.assertEqual((fact['code'], fact['field'], fact['period']), ('002594.SZ', 'ths_revenue_stock', '20260630'))
            original, = self.responses['basic_data_service:20260630']['tables']
            self.assertEqual(fact['raw_value'], original['table']['ths_revenue_stock'][0])
            self.assertEqual(result['status'], '部分完成')
            self.assertNotIn('financial_answer', result['questions'][0])
            self.assertIn('金额单位', result['gaps'][0])
            paper = session.archive.report(task['id'], 1)
            from researchhelper.report_designer import render_html
            for profile in ('standard', 'detailed'):
                self.assertNotIn(result['gaps'][0], html_main_text(render_html(paper['content'], ROOT, profile=profile)))

    def test_current_financial_answer_rechecks_original_cells_units_and_saved_conclusion(self):
        from researchhelper.draft_readout import verified_financial_answer
        from researchhelper.financial_sources import FINANCIAL_ANSWER_POLICY
        from researchhelper.planning import input_fingerprint

        capture = read_captures((ROOT/'tests/fixtures/ifind-two-company-20260630.json.gz').read_bytes(), grouped=False)
        self.assertEqual(capture['request_sha256'], fingerprint(capture['request']))
        self.assertEqual(capture['response_sha256'], '6bb52a7e72aad3d16c22af27c324b8ccf8982b5d67d2d6c703451175b92a298b')
        snapshot = copy.deepcopy(capture['snapshot'])
        snapshot['tables'] = [t for t in snapshot['tables'] if t['thscode'] == '600519.SH']
        self.missing_financial_fields = ('projection_only',)
        with patch.dict(self.responses, {'basic_data_service:20260630': snapshot}):
            for wording, expected in (
                    ('核对贵州茅台600519.SH在2026年上半年合并报表的营业收入，无需查询净利润。', '已完成'),
                    ('比较贵州茅台600519.SH在2026年上半年合并报表的营业收入和净利润。', '已完成'),
                    ('核对贵州茅台600519.SH在2026年上半年合并报表的营业收入，并分析经营质量。', '部分完成')):
                with self.subTest(wording=wording):
                    task = self.agent.create(wording, research_mode='current')
                    result = self.agent.start(task['id'])
                    self.assertEqual(result['status'], expected)
                    self.assertEqual(result['ledger']['used']['model_calls'], 0)
                    original = self.agent.archive.get(task['id'])
                    question, = original['questions']
                    if expected == '部分完成':
                        self.assertNotIn('financial_answer', question)
                        self.assertTrue(original['gaps'])
                        continue
                    self.assertEqual(question['status'], '已回答')
                    self.assertEqual(question['financial_answer'], verified_financial_answer(original, original['draft_report']))
                    revenue = next(c for c in question['financial_answer']['cells'] if c['address'][1]=='ths_revenue_stock')
                    self.assertEqual((revenue['raw_value'], revenue['unit']), (90703260964.48, '元'))
                    self.assertEqual(revenue['unit_reference']['scope'], dict(codes=['600519.SH'], periods=['20260630'], report_type='1'))
                    self.assertEqual(original['gaps'], [])
                    for corrupt in ('foreign_receipt', 'changed_unit', 'changed_conclusion', 'changed_logic', 'legacy'):
                        with self.subTest(corrupt=corrupt):
                            other = copy.deepcopy(original)
                            if corrupt == 'foreign_receipt':
                                record = next(r for r in other['source_records'] if r['operation']=='basic_data_service')
                                record['acquisition']['task_id'] = 'another_task'
                            elif corrupt == 'changed_unit':
                                other['draft_report']['facts'][0]['unit'] = '万元'
                            elif corrupt == 'changed_conclusion':
                                other['draft_report']['conclusion'] += '。'
                            elif corrupt == 'changed_logic':
                                other['draft_report']['logics'][0]['analysis'] += '净利润为100亿元。'
                            else:
                                other.pop(FINANCIAL_ANSWER_POLICY)
                                other['input_hash'] = input_fingerprint(other)
                            self.assertIsNone(verified_financial_answer(other, other['draft_report']))

    def test_direct_financial_scope_requires_the_whole_question_and_complete_periods(self):
        from researchhelper.financial_sources import STATED_FINANCIAL_POLICY, direct_financial_scope

        simple = '核对比亚迪002594.SZ的2026年上半年合并报表营业收入'
        task = self.agent.create(simple+'，比较去年同期并生成报告。', research_mode='current')
        scope = direct_financial_scope(task)
        self.assertEqual({cell[2] for cell in scope['cells']}, {'20250630', '20260630'})
        self.assertEqual(scope['kind'], 'comparison')
        self.assertIsNone(direct_financial_scope(dict(task, **{STATED_FINANCIAL_POLICY: 2})))
        self.assertIsNone(direct_financial_scope(dict(task, parent='other')))
        self.assertIsNone(direct_financial_scope(dict(task, pending_materials=[{'name': '明细.html'}])))
        peer = self.agent.create('对比茅台（600519.SH）和比亚迪（002594.SZ）在2026年上半年合并报表的营业收入分别是多少。', research_mode='current')
        self.assertEqual({cell[0] for cell in direct_financial_scope(peer)['cells']}, {'600519.SH', '002594.SZ'})
        for text in (simple+'及净利率。', simple+'，分析下降原因。', simple+'，同时查最新收盘价。',
                     simple+'，只用现有材料。', simple+'，以公告原文为准。', simple+'，请使用Tinyshare。',
                     simple+'出报告原因。',
                     simple.replace('上半年', '下半年'), simple.replace('2026年', '2028年'),
                     '核对比亚迪002594.SZ截至2026年上半年合并报表营业收入。',
                     '比较比亚迪002594.SZ的2024年和2026年上半年合并报表营业收入同比。',
                     '核对比亚迪002594.SZ的2026年上半年母公司报表归母净利润。'):
            with self.subTest(text=text):
                self.assertIsNone(direct_financial_scope(self.agent.create(text, research_mode='current')))

    def test_explicit_financial_research_collects_the_data_and_writes_the_arguments(self):
        question = ('比较比亚迪002594.SZ的2026年上半年合并报表营业收入、营业成本、净利润和经营现金流，'
                    '并对比上年同期，分析盈利质量并生成一份完整研究报告。')
        task = self.agent.create(question, research_mode='current')
        self.assertFalse(task['source_records'])
        result = self.agent.start(task['id'])
        self.assertTrue(result['delivery'], result.get('error'))
        self.assertEqual(result['run_mode'], 'direct')
        self.assertEqual(self.model.calls, [])
        draft = result['draft_report']
        self.assertEqual(draft['organization'], 'research')
        self.assertEqual(len(draft['facts']), 8)
        self.assertEqual({row['operation'] for row in result['source_records']},
                         {'get_limit_policy', 'basic_data_service'})
        self.assertEqual(len(draft['logics']), 3)
        self.assertTrue(all(logic['analysis'] and logic['calculation_refs'] for logic in draft['logics']))
        text = html_main_text(self.agent.archive.report(task['id'], 1)['html'])
        self.assertIn('成本占收入的比重已下降', text)
        self.assertIn('其余损益', text)
        self.assertIn('净利润基数缩小', text)

    def test_independent_skill_uses_same_direct_financial_requests(self):
        question = '核对比亚迪002594.SZ的2026年上半年合并报表营业收入，生成报告。'
        self.missing_financial_fields = ('projection_only',)
        with tempfile.TemporaryDirectory() as project:
            session = Session(Path(project), allow_network=True, source_credentials={})
            session.agent.collector.external = self.transport
            try:
                task = session.create(question)
                tools = session.tools(task['id'], scope='acquisition')
                policy, = tools['direct_financial_report']
                self.assertEqual(policy['operation'], 'get_limit_policy')
                session.draft(task['id'], data_requests=[policy], defer_delivery=True)
                request, = session.tools(task['id'], scope='acquisition')['direct_financial_report']
                result = session.draft(task['id'], data_requests=[request])
                self.assertTrue(result['delivery'])
                self.assertEqual(result['ledger']['used']['data_requests'], 2)
                observation, = result['draft_report']['facts']
                self.assertEqual((observation['field'], observation['period']), ('ths_revenue_stock', '20260630'))
                self.assertEqual(session.tools(task['id'], scope='acquisition')['direct_financial_report'], [])
            finally:
                session.agent.close_runtime()

    def test_direct_financial_request_keeps_good_cells_when_limit_or_policy_is_unavailable(self):
        from researchhelper.draft_sources import acquisition_coverage, direct_financial_requests
        from researchhelper.financial_sources import direct_financial_scope
        from researchhelper.report_designer import render_html

        question = '核对比亚迪002594.SZ的2026年上半年合并报表营业收入和净利润，生成报告。'
        policy = copy.deepcopy(self.responses['get_limit_policy:'])
        for rule in policy['request_data_limit']['rules']:
            if 'basicData' in rule['data_types']:
                rule['max_per_request'] = 1
        self.missing_financial_fields = ('projection_only',)
        for calls_allowed, expected_count in ((1, 0), (2, 1), (3, 3)):
            with self.subTest(calls_allowed=calls_allowed):
                visited = []
                def transport(task, source, operation, params, credentials):
                    visited.append(operation)
                    if calls_allowed == 2 and operation == 'get_limit_policy':
                        charge(task['ledger'], 'data_requests', 1)
                        raise ContractError('测试用账号策略拒绝')
                    with patch.dict(self.responses, {'get_limit_policy:': policy}):
                        return self.transport(task, source, operation, params, credentials)

                self.agent.collector.external = transport
                task = self.agent.create(question, research_mode='current', limits=dict(data_requests=calls_allowed))
                with patch.object(self.model, 'reason', side_effect=AssertionError('No model for direct financial readout')):
                    result = self.agent.start(task['id'])
                expected = ['get_limit_policy', 'basic_data_service', 'basic_data_service'][:expected_count]
                self.assertEqual(visited, expected)
                self.assertTrue(result['delivery'])
                self.assertEqual(result['ledger']['used']['model_calls'], 0)
                if calls_allowed == 2:
                    request = fingerprint(dict(source='ifind', operation='get_limit_policy', parameters={}))
                    failed_policy = dict(task, source_attempts={request: {'status': '失败'}})
                    self.assertEqual(direct_financial_requests(failed_policy, acquisition_coverage(task), direct_financial_scope(task)), [])
                for profile in ('standard', 'detailed'):
                    saved = self.agent.archive.report(result['id'], 1)
                    content = html_main_text(render_html(saved['content'], ROOT, profile=profile))
                    self.assertEqual('尚缺2026-06-30报告期原值' in content, calls_allowed != 3)

    def test_direct_financial_checks_stop_second_period_only_after_confirmed_basic_data_limit(self):
        from researchhelper.report_designer import render_html

        question = '核对比亚迪002594.SZ在2025年和2026年上半年合并报表的净利润，生成报告。'
        self.missing_financial_fields = ('projection_only',)
        for business_code in (-4301, -4317, -4318, -4302, -4001):
            with self.subTest(business_code=business_code):
                visited = []
                exhausted = business_code in (-4301, -4317, -4318)

                def transport(task, source, operation, params, credentials):
                    day = period(params)
                    visited.append((operation, day))
                    if operation == 'basic_data_service' and day == '20250630':
                        charge(task['ledger'], 'data_requests', 1)
                        task['ledger']['dispatches'].append(dict(kind='data_requests', source=source, operation=operation,
                            fingerprint=fingerprint(dict(source=source, operation=operation, parameters=params)),
                            batch=task['batch'], status='业务失败', business_code=business_code, network_request_started=True,
                            supplier_rejection_category='no_data' if business_code == -4001 else 'quota_exhausted', time=now()))
                        raise ContractError('试验：第一期响应失败')
                    return self.transport(task, source, operation, params, credentials)

                self.agent.collector.external = transport
                task = self.agent.create(question, research_mode='current')
                with patch.object(self.model, 'reason', side_effect=AssertionError('No model for direct financial readout')):
                    result = self.agent.start(task['id'])
                self.assertEqual(visited, [('get_limit_policy', ''), ('basic_data_service', '20250630')]
                                 + ([] if exhausted else [('basic_data_service', '20260630')]))
                self.assertTrue(result['delivery'])
                self.assertEqual(result['ledger']['used']['model_calls'], 0)
                self.assertEqual(len(result['draft_report']['facts']), 0 if exhausted else 1)
                paper = self.agent.archive.report(result['id'], 1)
                for profile in ('standard', 'detailed'):
                    main = html_main_text(render_html(paper['content'], ROOT, profile=profile))
                    self.assertEqual('额度已用尽' in main, exhausted)
                    self.assertIn('2025-06-30', main)

    def test_fixed_financial_windows_keep_the_requested_reporting_basis(self):
        from researchhelper.financial_sources import stated_financial_requests
        from researchhelper.draft_sources import stated_window_requests

        label = '核对比亚迪002594.SZ的'
        for request, dates, statement, fields in (
                ('2026年上半年合并报表的营业收入和归母净利润，对照去年同期。',
                 ('20250630','20260630'), '1', ['ths_revenue_stock','ths_np_atoopc_stock']),
                ('2025、2026年上半年母公司报表的净利润和扣非净利润。',
                 ('20250630','20260630'), '2', ['ths_np_stock']),
                ('报告期20260630合并报表（调整）的存货。',
                 ('20260630',), '3', ['ths_inventory_stock']),
                ('2025年年报与2026年半年报合并报表的营业收入。',
                 ('20251231','20260630'), '1', ['ths_revenue_stock']),
                ('2026年前三季度合并报表的经营活动产生的现金流量净额。',
                 ('20260930',), '1', ['ths_ncf_from_oa_stock'])):
            with self.subTest(request=request):
                task = self.agent.create(label+request, research_mode='current')
                scopes = stated_financial_requests(task)
                self.assertEqual(tuple(row['report_period'] for row in scopes), dates)
                self.assertTrue(all(row['statement_type']==statement and row['indicators']==fields for row in scopes))
        for request in (
                '2026年上半年净利润。', '2026年下半年合并报表的净利润。',
                '2026年第二季度合并报表的单季净利润。', '2026年上半年合并报表的扣非净利润。',
                '2026年上半年合并和母公司报表的净利润。',
                '2026年上半年合并报表的净利率和存货周转率。',
                '2026年上半年合并报表的净利润，只用本地材料。',
                '2026年上半年合并报表的营业收入，以公告原文为准。',
                '2026年上半年合并报表的营业收入。用公告原文。',
                '2026年上半年合并报表的营业收入，不用iFinD。'):
            with self.subTest(request=request):
                task = self.agent.create(label+request, research_mode='current')
                self.assertFalse(stated_window_requests(task))
        task = self.agent.create(label+'2026年上半年合并报表的营业收入。',
                                 research_mode='historical', cutoff='2026-10-31')
        self.assertFalse(stated_window_requests(task))
        adjacent = self.agent.create('比亚迪002594.SZ2026年上半年合并报表净利润，不用PDF。', research_mode='current')
        self.assertEqual(len(stated_window_requests(adjacent)), 1)

    def test_open_financial_research_fetches_both_periods_before_the_only_writer_call(self):
        from researchhelper.draft_workflow import direct_readout
        from researchhelper.financial_sources import stated_financial_requests

        question = ('研究比亚迪002594.SZ，比较2026年上半年与上年同期的营业收入、营业成本、净利润及经营现金流，'
                    '判断利润和现金回收是否同步，写一份完整投研报告。')
        task = self.agent.create(question, research_mode='current', limits={'model_calls': 1})
        self.assertIsNone(direct_readout(task))
        scopes = stated_financial_requests(task)
        self.assertEqual([(item['report_period'], item['statement_type']) for item in scopes],
                         [('20250630', '1'), ('20260630', '1')])
        done = self.agent.start(task['id'])
        self.assertTrue(done['delivery'], done.get('error'))
        self.assertEqual(self.model.calls, ['draft_report'])
        self.assertEqual(done['draft_report']['origin'], 'model')
        self.assertEqual(len(done['draft_report']['facts']), 8)

    def test_default_financial_basis_respects_explicit_company_scope(self):
        from researchhelper.financial_sources import stated_financial_requests

        standard = ('研究比亚迪002594.SZ2026年上半年的归属于母公司所有者的净利润和经营活动现金流，'
                    '分析两者的变化。')
        scopes = stated_financial_requests(self.agent.create(standard, research_mode='current'))
        self.assertEqual(scopes[0]['statement_type'], '1')
        self.assertEqual(scopes[0]['indicators'], ['ths_np_atoopc_stock', 'ths_ncf_from_oa_stock'])
        for wording, expected in (('母公司报表的', ['2']), ('合并报表（调整）的', ['3']),
                                  ('合并和母公司报表的', []), ('本部的', [])):
            with self.subTest(wording=wording):
                question = '研究比亚迪002594.SZ2026年上半年' + wording + '营业收入，分析经营表现。'
                task = self.agent.create(question, research_mode='current')
                self.assertEqual([item['statement_type'] for item in stated_financial_requests(task)], expected)

    def test_fixed_financial_windows_preserve_subjects_in_shared_and_independent_clauses(self):
        from researchhelper.draft_sources import stated_window_requests
        from researchhelper.financial_sources import STATED_FINANCIAL_POLICY

        revenue, profit = 'ths_revenue_stock', 'ths_np_atoopc_stock'
        shared = '对比茅台（600519.SH）和比亚迪（002594.SZ）在2025年和2026年上半年合并报表的营业收入和归母净利润。'
        distinct = '核对600519.SH的2026年上半年合并报表营业收入，以及002594.SZ的2025年上半年合并报表归母净利润。'
        for question, expected in (
            (shared, [(code, day, [revenue, profit]) for day in ('20250630', '20260630')
                      for code in ('600519.SH', '002594.SZ')]),
            ('核对600519.SH、002594.SZ在2026年上半年合并报表的营业收入分别是多少。',
             [(code, '20260630', [revenue]) for code in ('600519.SH', '002594.SZ')]),
            (distinct, [('600519.SH', '20260630', [revenue]), ('002594.SZ', '20250630', [profit])]),
            ('对照600519.SH，并核对002594.SZ的2026年上半年合并报表营业收入。',
             [('002594.SZ', '20260630', [revenue])]),
            ('对照600519.SH，以及核对002594.SZ的2026年上半年合并报表营业收入。',
             [('002594.SZ', '20260630', [revenue])]),
            ('核对600519.SH的2026年上半年合并报表营业收入，不用核对002594.SZ的2025年上半年合并报表归母净利润。',
             [('600519.SH', '20260630', [revenue])]),
            ('核对600519.SH的2026年上半年合并报表营业收入，排除002594.SZ的2025年上半年合并报表归母净利润。',
             [('600519.SH', '20260630', [revenue])]),
            ('比较600519.SH和002594.SZ分别在2025年和2026年上半年合并报表的营业收入。', []),
            ('比较600519.SH和510300.SH在2026年上半年合并报表的营业收入。', []),
            (shared+'只使用本地材料。', []),
        ):
            with self.subTest(question=question):
                task = self.agent.create(question, research_mode='current')
                params = [row['parameters'] for row in stated_window_requests(task)]
                self.assertEqual([(row['codes'],row['report_period'],row['indicators']) for row in params], expected)
        legacy = self.agent.create(shared, research_mode='current')
        legacy[STATED_FINANCIAL_POLICY] = 1
        self.assertFalse(stated_window_requests(legacy))

    def test_direct_two_company_financial_comparison_uses_actual_batch_limit(self):
        from collections import Counter
        from researchhelper.report_designer import render_html

        codes = ('600519.SH', '002594.SZ')
        periods = ('20250630', '20260630')
        fields = ('ths_revenue_stock', 'ths_np_atoopc_stock')
        # The batch limit is a transport test. Keep the captured current period
        # and build a distinct, explicitly synthetic prior period in memory.
        raw = (ROOT/'tests/fixtures/ifind-two-company-20260630.json.gz').read_bytes()
        current = read_captures(raw, grouped=False)['snapshot']
        prior = copy.deepcopy(current)
        for field in prior['inputParams']['params']:
            for param in field['params']:
                if param['name'] == 'FDREPORT':
                    param['value'] = periods[0]
        prior['tables'] = [
            {'thscode': code, 'table': {fields[0]: [index * 1000], fields[1]: [index * 100]}}
            for index, code in enumerate(codes, 1)
        ]
        snapshots = {periods[0]: prior, periods[1]: current}
        question = '比较贵州茅台600519.SH和比亚迪002594.SZ在2025年和2026年上半年合并报表的营业收入和归母净利润。'

        for limit, partial in ((None, False), (4, False), (2, False), (4, True)):
            with self.subTest(account_limit=limit, partial=partial):
                self.model.calls.clear()
                requests, returned = [], {}
                policy = copy.deepcopy(self.responses['get_limit_policy:'])
                for row in policy['request_data_limit']['rules']:
                    if 'basicData' in row['data_types'] and limit is not None:
                        row['max_per_request'] = limit

                def transport(task, source, operation, params, credentials):
                    day = period(params)
                    if operation == 'get_limit_policy':
                        payload = policy
                    else:
                        requested = params['codes'].split(',')
                        indicators = [row['indicator'] for row in params['indipara']]
                        self.assertEqual(indicators, list(fields))
                        requests.append((day, requested, indicators))
                        payload = copy.deepcopy(snapshots[day])
                        payload['inputParams']['params'] = [row for row in payload['inputParams']['params']
                                                           if row['function'] in fields]
                        payload['tables'] = [row for row in payload['tables'] if row['thscode'] in requested]
                        for table in payload['tables']:
                            table['table'] = {field: table['table'][field] for field in indicators}
                            if partial and day == periods[0] and table['thscode'] == codes[1]:
                                table['table'].pop(fields[1])
                            returned.update({(table['thscode'], field, day): cells[0]
                                             for field, cells in table['table'].items()})
                    with patch.dict(self.responses, {operation+':'+day:payload}):
                        return self.transport(task, source, operation, params, credentials)

                self.agent.collector.external = transport
                with patch.object(self.model, 'reason', side_effect=AssertionError('No model for direct comparison')):
                    created = self.agent.create(question, research_mode='current')
                    result = self.agent.start(created['id'])
                cells = Counter((code, field, day) for day, symbols, indicators in requests
                                for code in symbols for field in indicators)
                self.assertEqual(cells, Counter((code, field, day) for code in codes for field in fields for day in periods))
                self.assertEqual(len(requests), 4 if limit == 2 else 2)
                self.assertEqual(result['ledger']['used']['data_requests'], len(requests)+1)
                self.assertEqual(result['ledger']['used']['model_calls'], 0)
                self.assertTrue(result['delivery'])
                draft = result['draft_report']
                facts = {row['id']:row for row in draft['facts'] if row['value'] is not None}
                self.assertEqual({(row['code'],row['field'],row['period']):row['value'] for row in facts.values()}, returned)
                changes = [row for row in draft['calculations'] if row['method']=='raw_change_v1']
                comparable = {('600519.SH', fields[1]), ('002594.SZ', fields[0]), ('002594.SZ', fields[1])}
                if partial:
                    comparable.remove(('002594.SZ', fields[1]))
                # 茅台营业收入只有一期证明了单位，两期原值仍保存。
                self.assertEqual({(row['code'], facts[row['data_refs'][0]]['field']) for row in changes}, comparable)
                for calculation in changes:
                    self.assertEqual({facts[ref]['code'] for ref in calculation['data_refs']}, {calculation['code']})
                paper = self.agent.archive.report(result['id'], 1)
                unit_note = ('600519.SH合并报表的营业收入，尚未确认2025-06-30报告期的金额单位，'
                             '暂不比较这些期间的变化。')
                self.assertIn(unit_note, draft['readout_gaps'])
                if partial:
                    self.readout_profiles_with_unit_gap(paper, unit_note)
                for profile in ('standard', 'detailed'):
                    content = html_main_text(render_html(paper['content'], ROOT, profile=profile))
                    self.assertTrue(all(code in content for code in codes))
                    self.assertEqual('002594.SZ合并报表的归属于母公司所有者的净利润尚缺2025-06-30' in content, partial)
                    self.assertEqual(content.count(unit_note), 1)

    def readout_profiles_with_unit_gap(self, paper, unit_note):
        from lxml import html
        from researchhelper.report_designer import render_html

        for profile in ('standard', 'detailed'):
            tree = html.document_fromstring(render_html(paper['content'], ROOT, profile=profile))
            summary = tree.get_element_by_id('summary')
            self.assertIn(unit_note, summary.text_content())
            link, = summary.xpath('.//a[@class="quantity-link" and text()="90,703,260,964.48"]')
            popup = tree.get_element_by_id(link.get('href')[1:])
            row, = popup.xpath('.//tr[@data-observation-id]')
            code, label, period_label, amount, unit = row.xpath('./td/text()')
            self.assertEqual((code, label, period_label.replace('-', ''), amount, unit),
                             ('600519.SH', '营业收入', '20260630', '90703260964.48', '元'))

    def test_single_day_market_report_calls_only_the_requested_date_without_a_model(self):
        from lxml import html
        from researchhelper.market_series import NAV_INDICATOR
        from researchhelper.report_designer import render_html

        self.agent.source_credentials = {'ifind': {'access_token': 'fixture'}}
        cases = (
            ('600519.SH', '收盘价', 'close', '2026-08-05', '2026年8月5日', 110, [110], '为人民币110元'),
            ('000300.SH', '收盘点位', 'close', '2026-08-05', '2026/08/05', 4027.31, [4027.31], '为4,027.31点'),
            ('600519.SH', '收盘价', 'close', '2026-08-08', '2026-08-08', None, [], '2026-08-08交易所休市'),
            ('510300.SH', '单位净值', NAV_INDICATOR, '2026-08-05', '2026-08-05', 4.3356, [4.3356], '为4.3356'),
            ('510300.SH', '单位净值', NAV_INDICATOR, '2026-08-05', '2026-08-05', None, [], '未取得510300.SH在2026-08-05的单位净值'),
        )
        for code, label, field, day, literal, price, expected, statement in cases:
            with self.subTest(code=code, day=day, price=price):
                seen = []
                closed = day.endswith('-08')
                main = 'cmd_history_quotation' if field=='close' else 'date_sequence'

                def transport(task, source, operation, params, credentials):
                    seen.append(operation)
                    self.assertEqual(source, 'ifind')
                    self.assertEqual((params['startdate'],params['enddate']), (day,day))
                    if operation=='get_trade_dates':
                        snapshot = dict(errorcode=0, tables=dict(time=[] if closed else [day]))
                    else:
                        self.assertEqual(params['codes'], code)
                        times = ['2026-08-04'] if closed else ['2026-08-04',day]
                        values = [327.19] if closed else [327.19,price]
                        snapshot = dict(errorcode=0, tables=[dict(thscode=code,time=times,table={field:values})])
                    with patch.dict(self.responses, {operation+':':snapshot}):
                        return self.transport(task,source,operation,params,credentials)

                self.agent.collector.external = transport
                created = self.agent.create(f'核对{code}在{literal}的{label}。',research_mode='current')
                self.assertTrue(self.agent.can_run_without_model(created))
                result = self.agent.start(created['id'])
                self.assertEqual(seen, [] if closed else [main,'get_trade_dates'] if field=='close' else [main])
                self.assertEqual(self.model.calls, [])
                self.assertTrue(result['delivery'])
                draft = result['draft_report']
                self.assertEqual([(row['period'],row['value']) for row in draft['facts']],[(day,value) for value in expected])
                self.assertFalse(draft['calculations'])
                if closed:
                    self.assertFalse(result['source_records'])
                else:
                    raw = result['source_records'][0]['snapshot']['tables'][0]
                    self.assertEqual(raw['time'][0],'2026-08-04')
                    self.assertEqual(raw['table'][field][-1],price)
                content = self.agent.archive.report(result['id'],1)['content']
                for profile in ('standard','detailed'):
                    summary = html.document_fromstring(render_html(content,ROOT,profile=profile)).get_element_by_id('summary')
                    self.assertIn(statement,summary.text_content())
                    self.assertNotIn('2026-08-04',summary.text_content())
                    self.assertEqual(len(summary.xpath('.//a[@class="quantity-link"]')),int(price is not None))

    def test_dated_daily_return_uses_only_the_exact_prior_session_and_links_both_prices(self):
        from datetime import date, timedelta
        from lxml import html
        from researchhelper.mainland_quotes import STOCK_DAILY
        from researchhelper.report_designer import render_html

        self.agent.source_credentials = {'ifind': {'access_token': 'fixture'}}
        cases = (
            ('2026-08-10', '2026-08-07', 100, '收盘价和较上一交易日的涨跌幅', '12.00%', 'published_exchange_schedule', False),
            ('2026-08-10', '2026-08-07', None, '当日涨跌幅', '上一交易日2026-08-07缺少收盘读数', None, False),
            ('2026-08-08', None, None, '涨跌幅', '无当日涨跌幅', None, False),
            ('2024-08-12', '2024-08-09', 100, '收盘涨跌幅', '12.00%', 'exchange_calendar', True),
            ('2024-08-13', '2024-08-12', 100, '收盘涨跌幅', '12.00%', 'consecutive_observed_dates', True),
        )
        for day, previous, base, metrics, statement, basis, calendar_call in cases:
            with self.subTest(day=day, base=base):
                seen = []
                ignored = (date.fromisoformat(previous or day) - timedelta(days=1)).isoformat()

                def transport(task, source, operation, params, credentials):
                    if source == 'official' and operation == STOCK_DAILY:
                        seen.append((operation, None, day))
                        charge(task['ledger'], 'data_requests')
                        raise ContractError('该测试的公开日报未覆盖指定日期。')
                    self.assertEqual(source,'ifind')
                    seen.append((operation, params['startdate'], params['enddate']))
                    if operation == 'get_trade_dates':
                        snapshot = (dict(errorcode=0,tables=dict(time=[previous, day]))
                                    if basis == 'exchange_calendar' else dict(errorcode=-1,errmsg='模拟日历不可用'))
                    else:
                        self.assertEqual(operation,'cmd_history_quotation')
                        self.assertEqual((params['codes'],params['indicators']),('600519.SH','close'))
                        snapshot = dict(errorcode=0, tables=[dict(thscode='600519.SH',
                            time=[ignored, previous, day], table={'close':[60, base, 112]})])
                    with patch.dict(self.responses,{operation+':':snapshot}):
                        return self.transport(task,source,operation,params,credentials)

                self.agent.collector.external = transport
                created = self.agent.create(f'核对600519.SH在{day}的{metrics}。',research_mode='current')
                self.assertTrue(self.agent.can_run_without_model(created))
                done = self.agent.start(created['id'])
                expected = (['get_trade_dates'] if calendar_call else []) + (['cmd_history_quotation'] if previous else [])
                if previous and base is None:
                    expected.append(STOCK_DAILY)
                self.assertEqual([(operation, end) for operation, _, end in seen], [(name, day) for name in expected])
                if previous:
                    quote, = [call for call in seen if call[0] == 'cmd_history_quotation']
                    self.assertEqual(quote[1], previous)
                self.assertEqual(self.model.calls, [])
                self.assertTrue(done['delivery'])
                draft = done['draft_report']
                self.assertEqual([(row['period'],row['value']) for row in draft['facts']
                                  if not row.get('previous_close_for')], [(day,112)] if previous else [])
                calculations = draft['calculations']
                if basis:
                    result, = calculations
                    self.assertEqual((result['window_start'],result['window_end']),(previous,day))
                    self.assertEqual(result['session_basis']['kind'],basis)
                    self.assertEqual(result['inputs'],dict(a=100,b=112))
                else:
                    self.assertFalse(calculations)
                content = self.agent.archive.report(done['id'],1)['content']
                for profile in ('standard','detailed'):
                    tree = html.document_fromstring(render_html(content,ROOT,profile=profile))
                    self.assertIn(statement,tree.xpath('//main')[0].text_content())
                    summary = tree.get_element_by_id('summary')
                    self.assertNotIn(ignored, summary.text_content())
                    if basis:
                        link, = summary.xpath('.//a[@class="quantity-link" and text()="12.00"]')
                        inspector = tree.get_element_by_id(link.get('href')[1:])
                        self.assertEqual(inspector.get('data-inspection-title'),'日涨跌幅计算依据')
                        self.assertEqual([row.xpath('./td/text()')[2:4] for row in
                                          inspector.xpath('.//tr[@data-observation-id]')],
                                         [['上一交易日，'+previous,'100'],['指定日，'+day,'112']])
                        if basis == 'exchange_calendar':
                            self.assertIn('核对交易日：'+previous+'、'+day,inspector.text_content())
                        elif basis == 'published_exchange_schedule':
                            self.assertIn('2026年上交所休市安排', inspector.text_content())
                        self.assertIn(day, summary.text_content())
                        self.assertNotIn(previous, summary.text_content())
                        reading, = summary.xpath('.//a[@data-observation-id]')
                        self.assertEqual(reading.text_content(), '112')
                        original = tree.get_element_by_id(reading.get('href')[1:]).text_content()
                        self.assertIn(day, original)
                        self.assertNotIn(previous, original)

    def test_market_date_groups_report_each_bound_reading_without_a_model(self):
        from lxml import html
        from researchhelper.market_series import NAV_INDICATOR
        from researchhelper.report_designer import render_html

        from researchhelper.mainland_quotes import STOCK_DAILY

        self.agent.source_credentials = {'ifind': {'access_token': 'fixture'}}
        cases = (
            ('核对600519.SH在2026-08-10和2026-08-11的收盘价与各日涨跌幅。',
             '2026-08-07', None, 105, ['112','12.00','105','-6.25'], False),
            ('核对600519.SH在2026-08-10、2026-08-11两天的收盘价和涨跌幅。',
             '2026-08-10', None, None, ['112'], True),
            ('比较600519.SH在2026-08-10和2026-08-11的收盘价及区间涨跌幅。',
             '2026-08-10', None, 105, ['112','105','6.25%'], True),
            ('分别核对600519.SH和510300.SH在2026-08-11的日涨跌幅、单位净值。',
             '2026-08-10', '2026-08-11', 105, ['105','-6.25','4.216'], False),
            ('核对2026-08-11的600519.SH日涨跌幅和510300.SH单位净值。',
             '2026-08-10', '2026-08-11', 105, ['105','-6.25','4.216'], False),
        )
        for question, quote_start, nav_day, final_price, links, endpoint_pair in cases:
            with self.subTest(question=question):
                seen = []

                def transport(task, source, operation, params, credentials):
                    if source == 'official' and operation == STOCK_DAILY:
                        seen.append((operation, params['ts_code'], None, None))
                        charge(task['ledger'], 'data_requests')
                        raise ContractError('该测试的公开日报未覆盖指定日期。')
                    self.assertEqual(source,'ifind')
                    seen.append((operation,params.get('codes'),params['startdate'],params['enddate']))
                    all_closes = {'2026-08-07': 100, '2026-08-10': 112, '2026-08-11': final_price}
                    dates = [day for day in all_closes if params['startdate'] <= day <= params['enddate']]
                    if operation == 'get_trade_dates':
                        snapshot = dict(errorcode=0, tables=dict(time=dates))
                    elif operation == 'cmd_history_quotation':
                        snapshot = dict(errorcode=0, tables=[dict(thscode='600519.SH',
                            time=dates, table={'close': [all_closes[day] for day in dates]})])
                    else:
                        self.assertEqual(operation,'date_sequence')
                        snapshot = dict(errorcode=0,tables=[dict(thscode='510300.SH',
                            time=['2026-08-10','2026-08-11'],table={NAV_INDICATOR:[4.2,4.216]})])
                    with patch.dict(self.responses,{operation+':':snapshot}):
                        return self.transport(task,source,operation,params,credentials)

                self.agent.collector.external = transport
                task = self.agent.create(question,research_mode='current')
                self.assertTrue(self.agent.can_run_without_model(task))
                done = self.agent.start(task['id'])
                self.assertTrue(done['delivery'])
                expected = ['cmd_history_quotation', 'get_trade_dates'] if endpoint_pair else ['cmd_history_quotation']
                if nav_day:
                    expected.append('date_sequence')
                if final_price is None:
                    expected.append(STOCK_DAILY)
                self.assertEqual([name for name, *_ in seen], expected)
                quote, = [call for call in seen if call[0] == 'cmd_history_quotation']
                self.assertEqual(quote, ('cmd_history_quotation', '600519.SH', quote_start, '2026-08-11'))
                self.assertEqual(done['ledger']['used']['data_requests'], len(expected))
                if nav_day:
                    self.assertIn(('date_sequence','510300.SH',nav_day,nav_day), seen)
                self.assertEqual(self.model.calls,[])
                content = self.agent.archive.report(done['id'],1)['content']
                for profile in ('standard','detailed'):
                    root = html.document_fromstring(render_html(content,ROOT,profile=profile))
                    summary = root.get_element_by_id('summary')
                    self.assertEqual(summary.xpath('.//a[@class="quantity-link"]/text()'),links)
                    if endpoint_pair:
                        self.assertNotIn('较上一交易日', summary.text_content())
                        self.assertNotIn('2026-08-07', summary.text_content())
                        if final_price is None:
                            self.assertIn('区间收盘涨跌幅暂缺', root.xpath('//main')[0].text_content())
                    if nav_day:
                        self.assertNotIn('2026-08-10',summary.text_content())

    def test_simple_latest_readouts_use_current_provider_data_without_a_model(self):
        from datetime import date, timedelta
        from researchhelper.market_series import NAV_INDICATOR, stated_latest_cutoff
        from researchhelper.report_designer import render_html

        examples = [
            ('核对贵州茅台600519.SH最近一个交易日的收盘价。', 'close', ['600519.SH'], [], ['600519.SH']),
            ('比较000300.SH和000016.SH的最新收盘点位。', 'close',
             ['000300.SH','000016.SH'], [], ['000300.SH']),
            ('核对510300.SH最近可用的单位净值。', NAV_INDICATOR, ['510300.SH'], [], ['510300.SH']),
            ('查一下港股腾讯控股最新收盘价。', 'close', ['0700.HK'], ['0700.HK'], ['0700.HK']),
            ('查一下工商银行最近收盘价。', 'close', [], ['601398.SH','1398.HK'], []),
        ]
        for question, field, codes, candidates, returned in examples:
            with self.subTest(question=question):
                calls = []
                created = self.agent.create(question, research_mode='current')
                code = (codes or candidates)[0]
                as_of = stated_latest_cutoff(created, code, field)
                day = (date.fromisoformat(as_of)-timedelta(days=1)).isoformat()

                def transport(task, source, operation, params, credentials):
                    calls.append(operation)
                    self.assertEqual(source, 'ifind')
                    if operation == 'get_thscode':
                        snapshot = dict(errorcode=0, inputParams=dict(mode='secname', isexact=0),
                            tables=[dict(secname=params['secname'],table=dict(thscode=[','.join(candidates)]))])
                    elif operation == 'get_trade_dates':
                        snapshot = dict(errorcode=0, tables=dict(time=[day,as_of]))
                    else:
                        self.assertEqual(params['codes'].split(','), codes)
                        self.assertEqual(params['enddate'], as_of)
                        self.assertEqual((date.fromisoformat(as_of)-date.fromisoformat(params['startdate'])).days, 29)
                        snapshot = dict(errorcode=0, tables=[dict(thscode=code,time=[day,as_of],
                            table={field:[100,None]}) for code in returned])
                    with patch.dict(self.responses, {operation+':':snapshot}):
                        return self.transport(task,source,operation,params,credentials)

                self.agent.collector.external = transport
                result = self.agent.start(created['id'])
                self.assertEqual(self.model.calls, [])
                self.assertTrue(result['delivery'])
                self.assertEqual(calls.count('get_thscode'), int(bool(candidates)))
                self.assertEqual(sum(operation in ('cmd_history_quotation','date_sequence') for operation in calls),
                                 int(bool(codes)))
                facts = [row for row in result['draft_report']['facts'] if row['value'] is not None]
                self.assertEqual([(row['code'],row['field'],row['period'],row['value']) for row in facts],
                                 [(code,field,day,100) for code in returned])
                paper = self.agent.archive.report(result['id'], 1)
                for profile in ('standard','detailed'):
                    main = html_main_text(render_html(paper['content'],ROOT,profile=profile))
                    if '工商银行' in question:
                        self.assertIn('明确市场或证券代码', main)
                        self.assertIn('本次未取得可用的收盘行情', main)
                    elif '最近一个交易日' in question:
                        self.assertIn(f'600519.SH在最近一个交易日{as_of}的收盘读数暂缺', main)
                        self.assertIn('留存读数按原观测日期列示', main)
                        self.assertIn(day, main)
                        self.assertNotIn(f'{day}，600519.SH', main)
                    elif len(returned) < len(codes):
                        self.assertIn(f'截至{as_of}，{codes[-1]}缺少可比读数。', main)
                    else:
                        self.assertIn(day, main)
                        self.assertIn(f'{day}，{returned[0]}', main)
                        self.assertNotIn('尚未取得', main)

    def test_latest_hk_close_completes_with_bound_readings_and_keeps_conflicts_partial(self):
        from lxml import html
        from researchhelper.report_designer import render_html

        day = '2026-10-30'
        single = '查一下港股腾讯控股最新收盘价。'
        comparison = '比较600519.SH和00700.HK最近一个交易日的收盘价。'
        checks = (
            (single, '', ['0700.HK'], True),
            (comparison, '', ['600519.SH', '0700.HK'], True),
            (comparison, 'table_currency', ['600519.SH'], False),
            (single, 'response_currency', [], False),
        )
        for question, issue, codes, complete in checks:
            with self.subTest(question=question, issue=issue):
                def transport(task, source, operation, params, credentials):
                    self.assertEqual(source, 'ifind')
                    if operation == 'get_thscode':
                        mode = params['functionpara']['mode']
                        snapshot = dict(errorcode=0, inputParams=dict(mode=mode,
                            isexact=int(mode == 'seccode')), tables=[{mode: params[mode],
                            'table': dict(thscode=['0700.HK'])}])
                    elif operation == 'get_trade_dates':
                        snapshot = dict(errorcode=0, tables=dict(time=['2026-10-29', day]))
                    else:
                        self.assertEqual(operation, 'cmd_history_quotation')
                        self.assertEqual((params['enddate'],params['functionpara']['Currency']), (day,'RMB'))
                        tables = [dict(thscode=code, time=[day], table=dict(close=[100.25 if code.endswith('.HK') else 160.5]))
                                  for code in params['codes'].split(',')]
                        if issue == 'table_currency':
                            for table in tables:
                                if table['thscode'].endswith('.HK'):
                                    table['quoteCurrency'] = 'HKD'
                        snapshot = dict(errorcode=0, tables=tables)
                        if issue == 'response_currency':
                            snapshot['inputParams'] = dict(Currency='GHB')
                    with patch.dict(self.responses, {operation+':': snapshot}):
                        return self.transport(task, source, operation, params, credentials)

                self.agent.collector.external = transport
                with patch('researchhelper.engine.now', return_value=day+'T21:00:00+08:00'):
                    task = self.agent.create(question, research_mode='current')
                    result = self.agent.start(task['id'])
                self.assertEqual(result['status'], '已完成' if complete else '部分完成')
                proof = result['questions'][0].get('market_close_answer')
                self.assertEqual([row['code'] for row in proof['cells']] if proof else [], codes if complete else [])
                self.assertEqual(self.model.calls, [])
                body = self.agent.archive.report(result['id'], 1)['content']
                self.assertEqual([row['code'] for row in body['draft']['facts']], codes)
                for profile in ('standard', 'detailed'):
                    summary = html.document_fromstring(render_html(body, ROOT, profile=profile)).get_element_by_id('summary')
                    readings = summary.xpath('.//a[@class="quantity-link"]/text()')
                    if len(codes) == 2:
                        self.assertEqual(readings, ['160.5', '100.25'])
                    self.assertEqual('人民币100.25元' in summary.text_content(), '0700.HK' in codes)
                    self.assertNotIn('港元100.25', summary.text_content())

    def test_mixed_financial_and_recent_market_reads_keep_independent_results(self):
        from lxml import html
        from researchhelper.market_series import NAV_INDICATOR
        from researchhelper.report_designer import render_html

        question = ('核对002594.SZ在2026年上半年合并报表的营业收入；'
                    '核对600519.SH最近一个交易日的收盘价；'
                    '核对510300.SH最近可用的单位净值。不用Wind。')
        cases = ((True, True, None), (False, True, None), (True, False, None),
                 (True, True, False), (True, False, True))
        for has_price, has_nav, plan_fails in cases:
            with self.subTest(has_price=has_price, has_nav=has_nav, plan_fails=plan_fails):
                operations = []
                self.model.calls.clear()
                self.missing_financial_fields = ('fixture_projection_only',)

                def transport(task, source, operation, params, credentials):
                    self.assertEqual(source, 'ifind')
                    operations.append(operation)
                    snapshots = {
                        'cmd_history_quotation': dict(errorcode=0, tables=[dict(thscode='600519.SH',
                            time=['2026-11-12', '2026-11-13'], table=dict(close=[1410.03, 1435.26 if has_price else None]))]),
                        'get_trade_dates': dict(errorcode=0, tables=dict(time=['2026-11-12', '2026-11-13'])),
                        'date_sequence': dict(errorcode=0, tables=[dict(thscode='510300.SH',
                            time=['2026-11-12'], table={NAV_INDICATOR:[4.1203 if has_nav else None]})]),
                    }
                    if operation in snapshots:
                        self.assertEqual(params['enddate'], '2026-11-13')
                        self.assertEqual(params['startdate'], '2026-10-15')
                        with patch.dict(self.responses, {operation+':'+period(params):snapshots[operation]}):
                            return self.transport(task, source, operation, params, credentials)
                    return self.transport(task, source, operation, params, credentials)

                def reply(task, messages, *, phase, delivery=False, **options):
                    self.model.calls.append(phase)
                    charge(task['ledger'], 'model_calls', 1, delivery=delivery)
                    if phase == 'draft_plan' and plan_fails:
                        raise ContractError('fixture: planning unavailable')
                    return '{"data_requests":[]}' if phase == 'draft_plan' else '{"title":"财报与市场读数"}'

                prompt = question if plan_fails is None else question + '分析收入变化能否解释股价波动。'
                with patch('researchhelper.engine.now', return_value='2026-11-13T18:00:00+00:00'):
                    task = self.agent.create(prompt, research_mode='current')
                self.agent.collector.external = transport
                with patch.object(self.model, 'reason', side_effect=reply):
                    done = self.agent.start(task['id'])
                phases = [] if plan_fails is None else ['draft_plan'] if plan_fails else ['draft_plan','draft_report']
                self.assertEqual(self.model.calls, phases)
                self.assertCountEqual(operations, ['get_limit_policy','basic_data_service','cmd_history_quotation','get_trade_dates','date_sequence'])
                self.assertLess(operations.index('get_limit_policy'), operations.index('basic_data_service'))
                self.assertEqual(done['ledger']['used']['data_requests'], len(operations))
                financial, = [record for record in done['source_records'] if record['operation'] == 'basic_data_service']
                self.assertEqual(financial['parameters']['codes'], '002594.SZ')
                self.assertEqual(period(financial['parameters']), '20260630')
                self.assertEqual([item['indicator'] for item in financial['parameters']['indipara']], ['ths_revenue_stock'])
                fact, = [row for row in done['draft_report']['facts'] if row['artifact_id'] == financial['id']]
                self.assertEqual((fact['code'], fact['field'], fact['period'], fact['value']),
                                 ('002594.SZ', 'ths_revenue_stock', '20260630', 344815421000))
                self.assertEqual([s['indicator'] for s in done['draft_acquisition_coverage']['stated_latest_observations']],
                                 ['close', NAV_INDICATOR])
                report = self.agent.archive.report(done['id'],1)
                for profile in ('standard','detailed'):
                    tree = html.document_fromstring(render_html(report['content'], ROOT, profile=profile))
                    summary = tree.get_element_by_id('summary')
                    amounts = summary.xpath('.//a[@class="quantity-link"]/text()')
                    self.assertIn('344,815,421,000', amounts)
                    self.assertEqual('1,435.26' in amounts, has_price)
                    self.assertNotIn('1,410.03', amounts)
                    self.assertEqual('4.1203' in amounts, has_nav)
                    self.assertEqual('600519.SH在最近一个交易日2026-11-13的收盘读数暂缺' in summary.text_content(), not has_price)
                    self.assertEqual('510300.SH截至2026-11-13的最近单位净值尚未取得' in summary.text_content(), not has_nav)

    def test_mixed_recent_readouts_respect_source_and_metric_exclusions(self):
        from researchhelper.draft_sources import acquisition_coverage, stated_latest_requests, stated_window_requests
        from researchhelper.market_series import NAV_INDICATOR, stated_latest_request
        from researchhelper.draft_workflow import _serialize_request

        base = ('核对002594.SZ在2026年上半年合并报表的营业收入，'
                '并核对600519.SH最近交易日的收盘价，并核对510300.SH最近可用的单位净值。')
        for question, expected in (
            (base+'不用Wind。', ['cmd_history_quotation','date_sequence']),
            (base+'不要下载PDF。', ['cmd_history_quotation','date_sequence']),
            (base+'不查收盘价。', ['date_sequence']),
            (base+'不查单位净值。', ['cmd_history_quotation']),
            (base+'只用本地材料。', []),
            (base+'不联网。', []),
            (base+'不取外部数据。', []),
            (base+'不用iFinD。', []),
            (base+'别用iFinD。', []),
            (base+'只用Wind。', []),
            (base.replace('核对510300.SH最近可用的单位净值', '只用上海证券交易所官网的申赎清单核对510300.SH最新单位净值'),
             ['cmd_history_quotation','etf_pcf']),
        ):
            with self.subTest(question=question):
                task = self.agent.create(question, research_mode='current')
                self.assertEqual([r['operation'] for r in stated_latest_requests(task,acquisition_coverage(task))], expected)
                self.assertEqual([r['operation'] for r in stated_window_requests(task)], ['basic_data_service'] if expected else [])
        task = self.agent.create(base+'只用iFinD。', research_mode='current')
        scopes = acquisition_coverage(task)['stated_latest_observations']
        self.assertEqual([s.get('nav_source') for s in scopes if s['indicator']==NAV_INDICATOR], ['ifind'])
        task = self.agent.create('核对贵州茅台最近交易日的收盘价。生成报告。不下载PDF。', research_mode='current')
        self.assertEqual(stated_latest_request(task)['name'], '贵州茅台')
        allowed = self.agent.create(base, research_mode='current')
        request = _serialize_request(stated_latest_requests(allowed, acquisition_coverage(allowed))[0], allowed)
        restricted = self.agent.create(base+'不用iFinD。', research_mode='current')
        with self.assertRaisesRegex(ContractError, '已排除本次数据来源'):
            self.agent._validated_data_needs(restricted, [request], first_report=True)

    def test_recent_followup_uses_the_bound_subject_and_current_version(self):
        from lxml import html
        from researchhelper.report_designer import render_html

        price = '600519.SH'
        requested = []
        value = {1: 1392.05, 2: None, 3: 1401.75}
        sessions = {1: '2026-10-30', 2: '2026-11-02', 3: '2026-11-03'}
        def transport(task, source, operation, params, credentials):
            key = 1 if not task.get('parent') else task['version'] + 1
            day = sessions[key]
            self.assertEqual(source, 'ifind')
            self.assertEqual(params['enddate'], day)
            requested.append((task['id'], task['version'], operation, day))
            if operation == 'get_trade_dates':
                snapshot = dict(errorcode=0, tables=dict(time=[day]))
            else:
                self.assertEqual(params['codes'], price)
                snapshot = dict(errorcode=0, tables=[dict(thscode=price, time=[day], table=dict(close=[value[key]]))])
            with patch.dict(self.responses, {operation+':':snapshot}):
                return self.transport(task, source, operation, params, credentials)

        self.agent.collector.external = transport
        with patch('researchhelper.engine.now', return_value=sessions[1]+'T14:00:00+00:00'):
            parent = self.agent.start(self.agent.create(f'核对贵州茅台{price}最近交易日的收盘价。', research_mode='current')['id'])
        frozen = self.agent.archive.report(parent['id'], 1)
        with patch('researchhelper.engine.now', return_value=sessions[2]+'T14:00:00+00:00'):
            child = self.agent.follow_up(parent['id'], '那它最近一个交易日的收盘价呢？')
        self.assertEqual(child['objects'], [price])
        self.assertEqual(child['conversation_parent']['delivery']['digest'], frozen['digest'])
        before = self.agent.archive.report(child['id'], 1)
        self.assertEqual(child['status'], '部分完成')
        self.assertEqual(child['draft_report']['readout_gaps'], [f'{price}缺少2026-11-02的收盘读数'])
        self.assertNotIn('1,392.05', before['content']['draft']['conclusion'])
        with patch('researchhelper.engine.now', return_value=sessions[3]+'T14:00:00+00:00'):
            updated = self.agent.update(child['id'])
        self.assertEqual(self.model.calls, [])
        self.assertEqual(updated['version'], 2)
        self.assertEqual(updated['status'], '已完成')
        self.assertEqual(updated['draft_report'].get('readout_gaps', []), [])
        self.assertEqual(self.agent.archive.report(child['id'], 1), before)
        self.assertEqual(self.agent.archive.report(parent['id'], 1), frozen)
        self.assertEqual(requested, [(ident, version, operation, day)
            for ident, version, day in ((parent['id'],1,sessions[1]), (child['id'],1,sessions[2]), (child['id'],2,sessions[3]))
            for operation in ('cmd_history_quotation','get_trade_dates')])
        for profile in ('standard','detailed'):
            report = self.agent.archive.report(child['id'], 2)
            summary = html.document_fromstring(render_html(report['content'], ROOT, profile=profile)).get_element_by_id('summary')
            self.assertIn('2026-11-03，600519.SH收盘价为人民币1,401.75元', summary.text_content())
            self.assertNotIn('收盘读数暂缺', summary.text_content())
            self.assertEqual(summary.xpath('.//a[@class="quantity-link"]/text()'), ['1,401.75'])

    def test_plural_stock_followup_binds_new_quotes_to_both_reported_prices(self):
        from lxml import html
        from researchhelper.report_designer import render_html
        from tests.market_observation_fixtures import INDEX_CAPTURES

        capture = read_captures(INDEX_CAPTURES.read_bytes(), grouped=True)['prices']
        codes = '600519.SH,300750.SZ'
        day = '2026-10-16'
        requested = []

        def transport(task, source, operation, params, credentials):
            if operation == 'get_trade_dates':
                self.assertEqual(params['enddate'], day)
                days = capture['snapshot']['tables'][0]['time']
                with patch.dict(self.responses, {operation + ':': dict(errorcode=0, tables=dict(time=days))}):
                    return self.transport(task, source, operation, params, credentials)
            requested.append((task['id'], source, operation, params['codes'], params['enddate'], params['indicators']))
            self.assertEqual(params['functionpara'], capture['parameters']['functionpara'])
            tables = []
            for table in capture['snapshot']['tables']:
                start = next(i for i, date in enumerate(table['time']) if date >= params['startdate'])
                tables.append(dict(thscode=table['thscode'], time=table['time'][start:],
                                   table=dict(close=table['table']['close'][start:])))
            with patch.dict(self.responses, {operation + ':': dict(errorcode=0, tables=tables)}):
                return self.transport(task, source, operation, params, credentials)

        self.agent.collector.external = transport
        with patch('researchhelper.engine.now', return_value='2026-10-15T14:00:00+00:00'):
            parent = self.agent.create('比较贵州茅台600519.SH和宁德时代300750.SZ的最近收盘价。', research_mode='current')
        questions = ('这两只股票的最新收盘价是多少？', '那它们的最新收盘价分别是多少？',
                     '这两个标的的最新收盘价分别是多少？')
        for question in questions:
            with self.subTest(question=question), patch('researchhelper.engine.now', return_value=day+'T14:00:00+00:00'):
                requested.clear()
                child = self.agent.follow_up(parent['id'], question)
                self.assertEqual(requested, [(child['id'], 'ifind', 'cmd_history_quotation', codes, day, 'close')])
                self.assertTrue(child.get('delivery'), (child.get('status'), child.get('error'), child.get('events', [])[-3:]))
                self.assertEqual(child['status'], '已完成')
                self.assertEqual([row['code'] for row in child['questions'][0]['market_close_answer']['cells']], codes.split(','))
                report = self.agent.archive.report(child['id'], 1)
                for profile in ('standard', 'detailed'):
                    summary = html.document_fromstring(render_html(report['content'], ROOT, profile=profile))
                    for code, price in zip(codes.split(','), ('1,329', '277')):
                        self.assertIn(f'{day}，{code}收盘价为人民币{price}元',
                                      summary.get_element_by_id('summary').text_content())
                self.assertEqual(self.model.calls, [])

    def test_recent_followup_keeps_comparison_order_and_refuses_ambiguous_subject(self):
        from researchhelper.draft_sources import acquisition_coverage, stated_latest_requests
        from researchhelper.market_series import stated_latest_request

        parent = self.agent.create('比较贵州茅台600519.SH和比亚迪002594.SZ的最近收盘价。', research_mode='current')
        for message, codes in (('核对前者最近收盘价。', '600519.SH'),
                               ('核对后者的最近收盘价。', '002594.SZ'),
                               ('分别核对两只最新收盘价。', '600519.SH,002594.SZ')):
            with self.subTest(message=message):
                child = self.agent.follow_up(parent['id'], message, start=False)
                request, = stated_latest_requests(child, acquisition_coverage(child))
                self.assertEqual(request['parameters']['codes'], codes)
        self.agent.collector.external = lambda *args: self.fail('Unbound subject must not dispatch')
        child = self.agent.follow_up(parent['id'], '它的最新收盘价呢？')
        self.assertIn('请明确要核对的标的', child['draft_report']['conclusion'])
        self.assertEqual(child['source_records'], [])
        self.assertEqual(self.model.calls, [])

        known = self.agent.create('查一下港股腾讯控股最新收盘价。', research_mode='current')
        question = self.agent.follow_up(known['id'], '最新收盘价呢？', start=False)
        scope = stated_latest_request(question)
        self.assertEqual((scope['name'],scope['market']), ('腾讯控股','港股'))
        question = self.agent.follow_up(question['id'], '为什么它波动较大？', start=False)
        child = self.agent.follow_up(question['id'], '那它最新收盘价是多少？', start=False)
        scope = stated_latest_request(child)
        self.assertEqual((scope['name'],scope['market']), ('腾讯控股','港股'))

        known_etf = self.agent.create('核对510300.SH最新单位净值。', research_mode='current')
        request = self.agent.follow_up(known_etf['id'], '仅用上交所申赎清单核对它最近单位净值。', start=False)
        item, = stated_latest_requests(request, acquisition_coverage(request))
        self.assertEqual((item['source'],item['operation'],item['parameters']), ('official','etf_pcf',{'ts_code':'510300.SH'}))

    def test_recent_session_distinguishes_holiday_missing_date_and_unavailable_calendar(self):
        from lxml import html
        from researchhelper.report_designer import render_html

        question = '核对600519.SH最近交易日的收盘价。'
        day, cutoff_day = '2026-10-23', '2026-10-24'
        for days, value, gap in (([day], 1435.26, ''),
                                 (None, 1435.26, '600519.SH的最近交易日尚未核实'),
                                 ([day], None, f'600519.SH缺少{day}的收盘读数')):
            with self.subTest(days=days, value=value):
                def transport(task, source, operation, params, credentials):
                    if operation == 'get_trade_dates':
                        if days is None:
                            raise ContractError('fixture calendar unavailable')
                        snapshot = dict(errorcode=0, tables=dict(time=days))
                    else:
                        self.assertEqual(params['enddate'], cutoff_day)
                        snapshot = dict(errorcode=0, tables=[dict(thscode='600519.SH', time=[day],
                                        table=dict(close=[value]))])
                    with patch.dict(self.responses, {operation+':':snapshot}):
                        return self.transport(task, source, operation, params, credentials)

                self.agent.collector.external = transport
                with patch('researchhelper.engine.now', return_value=cutoff_day+'T14:00:00+00:00'):
                    task = self.agent.create(question, research_mode='current')
                done = self.agent.start(task['id'])
                self.assertEqual(self.model.calls, [])
                self.assertTrue(done['delivery'])
                draft = done['draft_report']
                self.assertEqual(draft.get('readout_gaps', []), [gap] if gap else [])
                if days is None:
                    self.assertIn('最近交易日尚未核实', draft['conclusion'])
                paper = self.agent.archive.report(done['id'], 1)
                for profile in ('standard', 'detailed'):
                    document = html.document_fromstring(render_html(paper['content'], ROOT, profile=profile))
                    links = document.get_element_by_id('summary').xpath('.//a[@class="quantity-link"]')
                    if value is None:
                        self.assertFalse(links)
                        self.assertIn(f'在最近一个交易日{day}的收盘读数暂缺', draft['conclusion'])
                    else:
                        link, = links
                        self.assertEqual(link.text, '1,435.26')
                        evidence = document.get_element_by_id(link.get('href')[1:]).text_content()
                        self.assertIn('iFinD', evidence)
                        self.assertIn(day, evidence)

    def test_latest_nav_updates_keep_prior_readings_without_calling_them_current(self):
        from researchhelper.draft_sources import source_issues
        from researchhelper.market_series import NAV_INDICATOR
        from researchhelper.report_designer import render_html

        code = '510300.SH'
        responses = {
            '2026-11-10': (['2026-11-09', '2026-11-10'], [3.9, 4.0]),
            '2026-11-12': (['2026-11-11', '2026-11-12'], [4.1, 4.2]),
            '2026-11-13': ([], []),
        }
        calls = []

        def transport(task, source, operation, params, credentials):
            calls.append((task['version'], operation, params['enddate']))
            days, values = responses[params['enddate']]
            tables = [dict(thscode=code, time=days, table={NAV_INDICATOR: values})] if days else []
            with patch.dict(self.responses, {'date_sequence:': dict(errorcode=0, tables=tables)}):
                return self.transport(task, source, operation, params, credentials)

        self.agent.collector.external = transport
        with patch('researchhelper.engine.now', return_value='2026-11-11T14:00:00+00:00'):
            ident = self.agent.create(f'核对{code}最新单位净值，生成报告。', research_mode='current')['id']
            first = self.agent.start(ident)
        original = self.agent.archive.report(ident, 1)
        self.assertEqual([row['period'] for row in first['draft_report']['facts']], ['2026-11-10'])

        with patch('researchhelper.engine.now', return_value='2026-11-13T14:00:00+00:00'):
            second = self.agent.update(ident)
        self.assertIsNotNone(second['delivery'], second.get('error'))
        self.assertFalse(source_issues(second))
        current_reading = f'2026-11-12，{code}单位净值为4.2，单位待核对。'
        self.assertEqual(second['draft_report']['conclusion'], current_reading)
        changes = second['changes']['draft_observations']
        self.assertEqual({key: changes['counts'][key] for key in ('added', 'retained', 'unmatched')},
                         dict(added=1, retained=1, unmatched=0))

        with patch('researchhelper.engine.now', return_value='2026-11-14T14:00:00+00:00'):
            third = self.agent.update(ident)
        self.assertIsNotNone(third['delivery'], third.get('error'))
        self.assertFalse(source_issues(third))
        self.assertEqual(third['draft_report']['conclusion'], '本次未取得可用的单位净值。留存读数按原观测日期列示。')
        self.assertEqual([row['period'] for row in third['draft_report']['facts']], ['2026-11-10', '2026-11-12'])
        self.assertEqual(self.agent.archive.report(ident, 1), original)
        self.assertEqual(calls, [(version, 'date_sequence', day) for version, day in enumerate(responses, 1)])
        self.assertEqual(self.model.calls, [])

        for version, phrase in ((2, current_reading), (3, '本次未取得可用的单位净值。')):
            content = self.agent.archive.report(ident, version)['content']
            for profile in ('standard', 'detailed'):
                with self.subTest(version=version, profile=profile):
                    main = html_main_text(render_html(content, ROOT, profile=profile))
                    self.assertIn(phrase, main)
                    self.assertIn('2026-11-10', main)
                    self.assertIn('2026-11-12', main)

    def test_latest_trading_day_nav_does_not_promote_the_previous_nav(self):
        from datetime import date, timedelta
        from lxml import html
        from researchhelper.market_series import NAV_INDICATOR
        from researchhelper.report_designer import render_html

        code = '510300.SH'
        days = ['2026-11-12', '2026-11-13']
        responses = dict(errorcode=0, tables=[dict(thscode=code, time=days, table={NAV_INDICATOR: [4.11, 4.12]})])
        cases = [
            ('最近可用的单位净值', '2026-11-13T14:00:00+00:00', None, '2026-11-12', ['4.11'], ''),
            ('最近一个交易日的单位净值', '2026-11-13T06:00:00+00:00', days[:1], '2026-11-12', ['4.11'], ''),
            ('最近一个交易日的单位净值', '2026-11-13T14:00:00+00:00', days, '2026-11-13', [], '2026-11-13的单位净值暂缺'),
            ('最近一个交易日的单位净值', '2026-11-14T14:00:00+00:00', days, '2026-11-14', ['4.12'], ''),
            ('最近一个交易日的单位净值', '2026-11-14T14:00:00+00:00', None, '2026-11-14', ['4.12'], '最近交易日尚未核实'),
        ]
        for phrasing, clock, calendar, calendar_end, expected, notice in cases:
            with self.subTest(phrasing=phrasing, clock=clock, calendar=calendar):
                end = (date.fromisoformat(clock[:10])-timedelta(days=1)).isoformat()
                calls = []

                def transport(task, source, operation, params, credentials):
                    calls.append((operation, params['enddate']))
                    dates = [day for day in days if day <= end]
                    payload = copy.deepcopy(responses)
                    payload['tables'][0]['time'] = dates
                    payload['tables'][0]['table'][NAV_INDICATOR] = [4.11, 4.12][:len(dates)]
                    if operation == 'get_trade_dates':
                        payload = dict(errorcode=0, tables=dict(time=calendar)) if calendar else dict(errorcode=-4001, tables=[])
                    with patch.dict(self.responses, {operation+':'+period(params):payload}):
                        return self.transport(task, source, operation, params, credentials)

                self.agent.collector.external = transport
                with patch('researchhelper.engine.now', return_value=clock):
                    task = self.agent.create(f'核对{code}{phrasing}。', research_mode='current')
                    done = self.agent.start(task['id'])
                assert done['delivery'], done.get('error')
                assert calls == [('date_sequence', end)] + ([('get_trade_dates', calendar_end)] if '交易日' in phrasing else [])
                assert self.model.calls == []
                frozen = self.agent.archive.report(task['id'], 1)
                for profile in ('standard', 'detailed'):
                    document = html.document_fromstring(render_html(frozen['content'], ROOT, profile=profile))
                    summary = document.get_element_by_id('summary')
                    assert summary.xpath('.//a[@class="quantity-link"]/text()') == expected
                    if notice:
                        assert notice in summary.text_content()
                    if not expected:
                        assert any(row['period'] == '2026-11-12' for row in done['draft_report']['facts'])
                        assert '留存读数按原观测日期列示' in summary.text_content()

    def test_sse_nav_is_direct_or_a_bounded_supplement_after_ifind_quota(self):
        from researchhelper.evidence import EvidenceCollector
        from researchhelper.report_designer import render_html

        self.agent.source_credentials = {'ifind': {'access_token': 'synthetic-fixture-access'}}
        collector = EvidenceCollector(offline=False)
        self.agent.collector.external = collector.external
        public = (ROOT/'tests/fixtures/sse-510300-pcf-20261021.json').read_bytes()
        main_question = '核对510300.SH最新单位净值'
        direct_question = '仅用上交所申购赎回清单核对510300.SH的基金份额净值和所属日期，生成报告。'
        cases = [
            (direct_question, -4301, 3, ['etf_pcf'], True),
            (main_question+'。', -4301, 3, ['date_sequence', 'etf_pcf'], True),
            (main_question+'，仅用iFinD。', -4301, 3, ['date_sequence'], False),
            ('核对159919.SZ最新单位净值。', -4301, 3, ['date_sequence'], False),
            ('用上交所申赎清单核对159919.SZ最新单位净值。', -4301, 3, [], False),
            (main_question+'。', -4301, 1, ['date_sequence'], False),
            (main_question+'。', -4001, 3, ['date_sequence'], False),
            (main_question+'。', 0, 3, ['date_sequence'], False),
        ]

        def exchange(task, code, started, timeout, event, **kwargs):
            event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
            self.assertEqual(code, '510300.SH')
            return public

        checks = [(question, error, budget, operations, current, '2026-10-25T14:00:00+00:00')
                  for question, error, budget, operations, current in cases]
        checks.extend((
            (direct_question, 0, 3, ['etf_pcf'], False, '2026-11-25T14:00:00+00:00'),
            ('仅用上交所申赎清单核对510300.SH最近一个交易日的基金份额净值。', 0, 3,
             ['etf_pcf'], False, '2026-10-25T14:00:00+00:00'),
            ('用上交所申赎清单核对510300.SH最近一个交易日的基金份额净值。', 0, 3,
             ['etf_pcf','get_trade_dates'], False, '2026-10-25T14:00:00+00:00'),
            (main_question.replace('最新', '最近一个交易日的')+'。', -4301, 3,
             ['date_sequence','etf_pcf','get_trade_dates'], False, '2026-10-25T14:00:00+00:00'),
        ))
        for question, error, budget, operations, current, clock in checks:
            with self.subTest(question=question, error=error, budget=budget, clock=clock):
                business = dict(errorcode=error, tables=[])
                if error:
                    business['errmsg'] = 'fixture-private-text'

                def provider(task, request, timeout, event):
                    event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
                    if request.full_url.endswith('/get_trade_dates'):
                        return dict(errorcode=0,tables=dict(time=['2026-10-21','2026-10-22','2026-10-23']))
                    return business

                with patch('researchhelper.engine.now', return_value=clock), \
                        patch.object(collector, '_http_json', side_effect=provider) as ifind, \
                        patch('researchhelper.source_transport.official_etf', side_effect=exchange) as sse:
                    task = self.agent.create(question, research_mode='current', limits={'data_requests': budget})
                    done = self.agent.start(task['id'])
                self.assertTrue(done['delivery'], done.get('error'))
                self.assertEqual(ifind.call_count, operations.count('date_sequence')+operations.count('get_trade_dates'))
                self.assertEqual(sse.call_count, operations.count('etf_pcf'))
                events = done['ledger']['dispatches']
                self.assertEqual([row['operation'] for row in events], operations)
                self.assertEqual(self.model.calls, [])
                quota = 'date_sequence' in operations and error == -4301
                if quota:
                    self.assertEqual(events[0]['supplier_rejection_category'], 'quota_exhausted')
                    self.assertEqual(events[0]['business_code'], -4301)
                self.assertNotIn('fixture-private-text', json.dumps(done))
                saved = self.agent.archive.report(done['id'], 1)
                for profile in ('standard', 'detailed'):
                    rendered = render_html(saved['content'], ROOT, profile=profile)
                    from lxml import html
                    document = html.document_fromstring(rendered)
                    main = document.find('.//main').text_content()
                    summary = document.get_element_by_id('summary')
                    if current:
                        self.assertIn('上交所2026-10-22申赎清单载明，510300.SH在2026-10-21的单位净值为4.1856元。', main)
                        self.assertNotIn('最近单位净值尚未取得', main)
                        link, = summary.xpath('.//a[@class="quantity-link" and @data-observation-id]')
                        self.assertEqual(link.text, '4.1856')
                        self.assertEqual(link.getparent().get('class'), 'quantity-with-unit')
                        self.assertEqual(link.getparent().text_content(), '4.1856元。')
                        evidence = document.get_element_by_id(link.get('href')[1:]).text_content()
                        self.assertIn('2026-10-21', evidence)
                        self.assertIn('上交所', evidence)
                    elif 'get_trade_dates' in operations:
                        self.assertIn('510300.SH在最近一个交易日2026-10-23的单位净值暂缺。', summary.text_content())
                        self.assertIn('留存读数按原观测日期列示。', summary.text_content())
                        self.assertNotIn('4.1856', summary.text_content())
                        self.assertRegex(main, r'2026-10-21\s+单位净值为4\.1856元。')
                    elif '交易日' in question:
                        self.assertIn('最近交易日尚未核实', main)
                        self.assertIn('2026-10-21的单位净值为4.1856元。', main)
                    else:
                        self.assertIn('本次未取得可用的单位净值。', main)
                        if 'etf_pcf' in operations:
                            self.assertIn('留存读数按原观测日期列示。', main)
                            self.assertIn('2026-10-21', main)
                        else:
                            self.assertNotIn('4.1856', main)
                    self.assertEqual('iFinD本周基础数据额度已用尽' in main, quota)

    def test_sse_latest_nav_can_complete_after_ifind_credentials_are_unavailable(self):
        from urllib.error import HTTPError

        from lxml import html
        from researchhelper.evidence import EvidenceCollector
        from researchhelper.report_designer import render_html

        collector = EvidenceCollector(offline=False)
        self.agent.collector.external = collector.external
        original = (ROOT/'tests/fixtures/sse-510300-pcf-20261021.json').read_bytes()
        question = '核对510300.SH最新单位净值。'
        checks = (
            (question, 401, 3, ['date_sequence', 'etf_pcf'], True),
            (question, None, 3, ['etf_pcf'], True),
            ('核对510300.SH最新单位净值，仅用iFinD。', 401, 3, ['date_sequence'], False),
            (question, 403, 3, ['date_sequence'], False),
            (question, 401, 1, ['date_sequence'], False),
            ('核对510300.SH最近一个交易日的单位净值。', 401, 3, ['date_sequence', 'etf_pcf'], False),
        )

        def exchange(task, code, started, timeout, event, **kwargs):
            event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
            self.assertEqual(code, '510300.SH')
            return original

        for prompt, rejection, budget, operations, complete in checks:
            with self.subTest(question=prompt, http=rejection, budget=budget):
                self.agent.source_credentials = ({'ifind': {'access_token': 'fixture-access'}} if rejection else {})

                def provider(task, request, timeout, event):
                    event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
                    self.assertTrue(request.full_url.endswith('/date_sequence'))
                    raise HTTPError(request.full_url, rejection, 'fixture-private-text', {}, None)

                with (patch('researchhelper.engine.now', return_value='2026-10-25T14:00:00+00:00'),
                      patch.object(collector, '_http_json', side_effect=provider),
                      patch('researchhelper.source_transport.official_etf', side_effect=exchange)):
                    created = self.agent.create(prompt, research_mode='current', limits={'data_requests': budget})
                    result = self.agent.start(created['id'])
                self.assertEqual([row['operation'] for row in result['ledger']['dispatches']], operations)
                self.assertEqual(self.model.calls, [])
                self.assertEqual(result['status'], '已完成' if complete else '部分完成')
                proof = result['questions'][0].get('latest_nav_answer')
                if complete:
                    cell, = proof['cells']
                    self.assertEqual((cell['code'], cell['day'], cell['raw_value']), ('510300.SH','2026-10-21','4.1856'))
                else:
                    self.assertIsNone(proof)
                self.assertNotIn('fixture-private-text', json.dumps(result))
                content = self.agent.archive.report(created['id'], created['version'])['content']
                for profile in ('standard', 'detailed'):
                    page = html.document_fromstring(render_html(content, ROOT, profile=profile))
                    summary = page.get_element_by_id('summary')
                    self.assertEqual(summary.xpath('.//a[@class="quantity-link"]/text()'),
                                     ['4.1856'] if 'etf_pcf' in operations else [])
                    if '最近一个交易日' in prompt:
                        self.assertIn('2026-10-21', summary.text_content())
                        self.assertIn('最近交易日尚未核实', summary.text_content())

    def test_recent_market_request_respects_broader_questions_and_source_constraints(self):
        from researchhelper.draft_sources import acquisition_coverage, stated_latest_requests

        from researchhelper.draft_workflow import direct_readout
        for question in ('研究贵州茅台600519.SH最新收盘价。', '分析600519.SH最新收盘价，结合营收解释变化。'):
            with self.subTest(question=question):
                task = self.agent.create(question, research_mode='current')
                request, = stated_latest_requests(task, acquisition_coverage(task))
                self.assertEqual((request['source'], request['operation'], request['parameters']['codes'],
                                  request['parameters']['indicators']), ('ifind', 'cmd_history_quotation', '600519.SH', 'close'))
                self.assertIsNone(direct_readout(task))

        for question in (
                '核对600519.SH最新收盘价和未登记口径PE。',
                '核对600519.SH今日盘中最新收盘价。',
                '核对600519.SH上周的最新收盘价。',
                '核对600519.SH最新收盘价超过1500元时再分析。',
                '核对600519.SH与五粮液的最新收盘价。',
                '核对510300.SH最近单位净值和累计净值。',
                '仅用上交所申赎清单核对510300.SH最新单位净值，只用本地材料。',
                '不要用上交所申赎清单核对510300.SH最新单位净值。',
                '用上交所申赎清单核对510300.SH最新单位净值，只用iFinD。',
                '用上交所申赎清单核对510300.SH的区间单位净值变化。',
                '核对600519.SH最新收盘价，只用本地材料。',
                '不要查询600519.SH最新收盘价。',
                '核对贵州茅台600519.SH与五粮液最新收盘价。'):
            with self.subTest(question=question):
                task = self.agent.create(question, research_mode='current')
                self.assertEqual(stated_latest_requests(task, acquisition_coverage(task)), [])

    def test_latest_close_and_valuation_use_same_calendar_but_independent_values(self):
        from lxml import html
        from researchhelper.market_series import PE_TTM_INDICATOR
        from researchhelper.report_designer import render_html

        code = '600519.SH'
        day, previous = '2026-10-30', '2026-10-29'
        question = f'核对{code}最近交易日的收盘价和PE(TTM)。'
        for close, pe, ttm, has_unit in (
                (1392.05, 21.896008878325, '100', True),
                (1392.05, 21.896008878325, None, False),
                (1392.05, 21.896008878325, '200', False),
                (1392.05, None, '100', False),
                (None, 21.896008878325, '100', True)):
            with self.subTest(close=close, pe=pe, ttm=ttm):
                expected = (['1,392.05'] if close is not None else []) + (['21.90'] if pe is not None else [])
                calls = []
                def transport(task, source, operation, params, credentials):
                    calls.append(operation)
                    self.assertEqual(source, 'ifind')
                    self.assertEqual((params['startdate'],params['enddate']), ('2026-10-01',day))
                    if operation == 'get_trade_dates':
                        snapshot = dict(errorcode=0,tables=dict(time=[previous,day]))
                    else:
                        field = 'close' if operation == 'cmd_history_quotation' else PE_TTM_INDICATOR
                        self.assertEqual(params['codes'], code)
                        if field == PE_TTM_INDICATOR:
                            self.assertEqual(params['indipara'], [dict(indicator=field,indiparams=['','100'])])
                        values = [1354, close] if field == 'close' else [20.24745592025, pe]
                        snapshot = dict(errorcode=0,tables=[dict(thscode=code,time=[previous,day],
                            table={field: values})])
                        if field == PE_TTM_INDICATOR and ttm is not None:
                            arguments = dict(THSCODE='', FTRADEDATE='', TTMBD=ttm, FDIR='')
                            snapshot['inputParams'] = dict(params=[dict(function=field, params=[
                                dict(name=name, value=value) for name, value in arguments.items()])])
                    with patch.dict(self.responses, {operation+':'+period(params):snapshot}):
                        return self.transport(task,source,operation,params,credentials)

                self.agent.collector.external = transport
                with patch('researchhelper.engine.now', return_value=day+'T14:00:00+00:00'):
                    task = self.agent.create(question,research_mode='current')
                saved = self.agent.start(task['id'])
                self.assertTrue(saved.get('delivery'),saved.get('error'))
                self.assertEqual(calls,['cmd_history_quotation','get_trade_dates','date_sequence'])
                self.assertEqual(self.model.calls,[])
                self.assertEqual(saved['status'], '已完成' if close is not None and has_unit else '部分完成')
                self.assertEqual(saved['draft_report']['title'], '600519.SH收盘价与PE(TTM)核对')
                coverage = saved['draft_acquisition_coverage']['stated_latest_observations']
                self.assertEqual([row['latest_sessions'] for row in coverage],[{code:day}]*2)
                paper = self.agent.archive.report(task['id'],1)
                for profile in ('standard','detailed'):
                    tree = html.document_fromstring(render_html(paper['content'],ROOT,profile=profile))
                    summary = tree.get_element_by_id('summary')
                    self.assertEqual(summary.xpath('.//a[@class="quantity-link"]/text()'),expected)
                    text = summary.text_content()
                    self.assertEqual('PE(TTM)暂缺' in text, pe is None)
                    self.assertEqual('收盘读数暂缺' in text, close is None)
                    self.assertEqual('21.90倍' in text, has_unit)
                    if close is not None and pe is not None:
                        self.assertEqual(text.count(day), 1)
                        self.assertEqual(text.count(code), 1)
                        if profile == 'standard':
                            cited = summary.xpath('.//a[@data-observation-id]/@data-observation-id')
                            repeated = tree.xpath('.//main//section[starts-with(@id,"logic-")]'
                                                  '//p[@class="measured-reading"]/span/@data-observation-id')
                            self.assertFalse(set(cited).intersection(repeated))
                        else:
                            evidence = tree.xpath('.//main//h3[text()="数据依据"]/following-sibling::*[1]//tr')
                            prices = [[cell.text_content() for cell in row.xpath('./td')]
                                      for row in evidence if '收盘价' in row.text_content()]
                            self.assertEqual([(row[1], row[2]) for row in prices],
                                             [(day, str(close)), (previous, '1354')])
                            self.assertTrue(all(row.xpath('.//a[@data-inspection-observation]')
                                                for row in evidence if '收盘价' in row.text_content()))
                    for link in summary.xpath('.//a[@class="quantity-link"]'):
                        popup = tree.get_element_by_id(link.get('href')[1:])
                        self.assertIn(day,popup.text_content())
                        if has_unit and link.text_content() == '21.90':
                            self.assertIn('21.896008878325', popup.text_content())

    def test_stated_valuation_keeps_field_family_and_does_not_take_over_research(self):
        from researchhelper.draft_sources import acquisition_coverage, stated_latest_requests, stated_window_requests
        from researchhelper.draft_workflow import _serialize_request
        from researchhelper.market_series import stated_direct_latest_scopes

        for question, fields, direct in (
            ('核对600519.SH最近可用PB(MRQ)。', ['ths_pb_mrq_stock'], True),
            ('核对000300.SH最新指数PE和指数PB。', ['ths_pe_index','ths_pb_index'], True),
            ('核对510300.SH最新PE(TTM)。', [], True),
            ('核对600519.SH最新收盘价和PE(TTM)。不查估值。', ['close'], False),
            ('核对600519.SH最近PE(TTM)为何变化。', [], False),
            ('核对600519.SH最新PE(TTM)，只用本地材料。', [], False),
            ('核对002594.SZ在2026年上半年合并报表的营业收入；核对600519.SH最新收盘价和PE(TTM)。',
             ['close','ths_pe_ttm_stock'], False),
            ('研究600519.SH的盈利；查看最近交易日收盘价和PE(TTM)，形成策略逻辑。', ['close','ths_pe_ttm_stock'], False),
        ):
            with self.subTest(question=question):
                with patch('researchhelper.engine.now',return_value='2026-11-13T06:59:00+00:00'):
                    task = self.agent.create(question,research_mode='current')
                self.assertEqual(bool(stated_direct_latest_scopes(task)),direct)
                requests = stated_latest_requests(task,acquisition_coverage(task))
                actual = [row['parameters']['indicators'] if row['operation']=='cmd_history_quotation' else
                          row['parameters']['indipara'][0]['indicator'] for row in requests]
                self.assertEqual(actual,fields)
                for request in requests:
                    self.assertEqual(_serialize_request(request,task)['parameters']['enddate'],'2026-11-12')
                if '002594.SZ' in question:
                    self.assertEqual([row['operation'] for row in stated_window_requests(task)],['basic_data_service'])

    def test_compound_latest_queries_bind_each_explicit_subject_and_its_cutoff(self):
        from researchhelper.draft_sources import acquisition_coverage, stated_latest_requests
        from researchhelper.draft_workflow import _serialize_request
        from researchhelper.market_series import NAV_INDICATOR, PE_TTM_INDICATOR, stated_direct_latest_scopes

        close = ('600519.SH', 'close', '2026-11-13')
        etf_close = ('510300.SH', 'close', '2026-11-13')
        nav = ('510300.SH', NAV_INDICATOR, '2026-11-12')
        pe = ('000858.SZ', PE_TTM_INDICATOR, '2026-11-13')
        for question, direct, expected in (
            ('核对600519.SH最新收盘价和000858.SZ最新PE(TTM)。', True, [close, pe]),
            ('核对600519.SH最新收盘价、五粮液000858.SZ最新PE(TTM)。', True, [close, pe]),
            ('核对600519.SH最新收盘价和510300.SH最新单位净值。', True, [close, nav]),
            ('核对510300.SH最新收盘价和单位净值。', True, [etf_close, nav]),
            ('核对510300.SH最新收盘价，及最新单位净值。', True, [etf_close, nav]),
            ('核对600519.SH最新收盘价和000858.SZ最新PE(TTM)以及510300.SH最新单位净值。', True, [close, pe, nav]),
            ('比较600519.SH和000858.SZ最新收盘价。', True, [('600519.SH,000858.SZ', 'close', '2026-11-13')]),
            ('核对600519.SH最新收盘价和510300.SH最新单位净值，再分析近期表现。', False, [close, nav]),
            ('核对600519.SH最新收盘价和000858.SZ最新PE(TTM)，不用iFinD。', False, []),
            ('核对600519.SH最新收盘价和000858.SZ最新PE(TTM)，只用本地材料。', False, []),
            ('核对600519.SH最新收盘价和不查000858.SZ最新PE(TTM)。', False, []),
        ):
            with self.subTest(question=question):
                with patch('researchhelper.engine.now', return_value='2026-11-13T10:00:00+00:00'):
                    task = self.agent.create(question, research_mode='current')
                self.assertEqual(bool(stated_direct_latest_scopes(task)), direct)
                requests = [_serialize_request(row, task)['parameters']
                            for row in stated_latest_requests(task, acquisition_coverage(task))]
                actual = [(row['codes'], row['indicators'] if 'indicators' in row else row['indipara'][0]['indicator'],
                           row['enddate']) for row in requests]
                self.assertEqual(actual, expected)

    def test_stated_latest_window_respects_market_close_and_has_no_same_day_nav(self):
        from researchhelper.draft_sources import acquisition_coverage, stated_latest_requests
        from researchhelper.draft_workflow import _serialize_request
        from researchhelper.market_series import validate_observation_scope

        question = '核对600519.SH最新收盘价。'
        for stamp, as_of in (('2026-11-13T06:59:00+00:00','2026-11-12'),
                            ('2026-11-13T07:00:00+00:00','2026-11-12'),
                            ('2026-11-13T07:01:00+00:00','2026-11-13')):
            with patch('researchhelper.engine.now', return_value=stamp):
                task = self.agent.create(question, research_mode='current')
            request, = stated_latest_requests(task, acquisition_coverage(task))
            encoded = _serialize_request(request, task)
            self.assertEqual(encoded['parameters']['enddate'], as_of)
            validate_observation_scope(task, encoded)
        with patch('researchhelper.engine.now', return_value='2026-11-13T14:00:00+00:00'):
            task = self.agent.create('核对510300.SH最新单位净值。', research_mode='current')
        request, = stated_latest_requests(task, acquisition_coverage(task))
        self.assertEqual(_serialize_request(request,task)['parameters']['enddate'], '2026-11-12')

    def test_failed_model_generation_keeps_acquired_data_and_delivers(self):
        self.model.fail_report = True
        task, paper = self.run_task()
        self.assertEqual(len(task['draft_report']['facts']), 8)
        self.assertEqual(task['draft_report']['origin'], 'data_outline')
        self.assertIn('344815421000', paper['html'])
        self.assert_data_outline(task, paper)
        summary = self.readout_profiles(paper, ['7.13%', '23.10%', '17.28%'], rows_per_link=2)
        self.assertIn('若两期单位一致', summary)
        self.assertIn('营业收入同比下降7.13%', summary)
        self.assertIn('净利润同比下降23.10%', summary)
        self.assertIn('经营现金流净额同比上升17.28%', summary)

    def test_client_financial_results_bind_exact_inputs_and_disclose_scale(self):
        from lxml import html
        from researchhelper.report_designer import render_html

        self.model.fail_report = True
        task, paper = self.run_task()
        draft = task['draft_report']
        calculations = {item['id']: item for item in draft['calculations']}
        facts = {row['id']: row for row in draft['facts']}
        for profile in ('standard', 'detailed'):
            tree = html.document_fromstring(render_html(paper['content'], ROOT, profile=profile))
            links = tree.get_element_by_id('summary').xpath('.//a[@data-calculation-ref]')
            self.assertEqual([link.get('data-calculation-ref') for link in links], ['A1','A3','A4'])
            for link in links:
                item = calculations[link.get('data-calculation-ref')]
                self.assertEqual(link.get('data-calculation-inputs').split(), item['data_refs'])
                detail = tree.get_element_by_id(link.get('href')[1:])
                self.assertIn(item['display'] + item['unit'], detail.text_content())
                self.assertIn('iFinD', detail.text_content())
                self.assertTrue(detail.xpath('.//*[local-name()="math"]'))
                rows = detail.xpath('.//tr[@data-observation-id]')
                self.assertEqual([row.get('data-observation-id') for row in rows], item['data_refs'])
                self.assertEqual(detail.text_content().count('未披露金额单位'), 1)
                for row, ref in zip(rows, item['data_refs']):
                    code, _, period_label, value = row.xpath('./td/text()')
                    fact = facts[ref]
                    self.assertEqual((code, float(value), row.get('data-raw-unit')),
                                     ('002594.SZ', fact['value'], fact['unit']))
                    self.assertIn(fact['period'], period_label.replace('-', ''))
            risk = tree.get_element_by_id('risk').text_content()
            if profile == 'standard':
                self.assertRegex(risk, r'若(?:报表披露口径不同|计量单位不一致)，同比(?:和比率|增速)(?:需重新计算|须统一口径后重算)。')
            else:
                self.assertEqual(risk.count('跨期比较以单位一致为前提。'), 1)
                self.assertNotIn('尚未核实', risk)
                detail = tree.xpath('//main//*[@data-calculation-ref]')
                self.assertEqual({node.get('data-calculation-ref') for node in detail}, set(calculations))
                for node in detail:
                    if node.tag == 'div':
                        item = calculations[node.get('data-calculation-ref')]
                        self.assertIn(item['display'] + item['unit'], node.text_content())
                        if item['conditional_equal_scale']:
                            self.assertIn('尺度一致', node.text_content())

    def test_failed_writer_reports_available_financial_levels_when_base_period_is_missing(self):
        self.model.fail_report = True
        self.failed_financial_period = '20250630'
        task, paper = self.run_task()
        self.assertEqual(len(task['draft_report']['facts']), 4)
        self.assertEqual(task['draft_report']['readout_gaps'], [
            '002594.SZ合并报表原值仅覆盖2026-06-30，2025-06-30报告期原值尚缺，暂不作这些期间的比较。'])
        summary = self.readout_profiles(paper, ['344,815,421,000', '12,334,059,000', '37,334,744,000'], rows_per_link=1)
        self.assertIn('金额单位待核对', summary)
        self.assertIn('2025-06-30报告期原值尚缺', summary)
        self.assertNotIn('同比', task['draft_report']['conclusion'])

    def readout_profiles(self, paper, expected, *, rows_per_link):
        from lxml import html
        from researchhelper.report_designer import render_html

        for profile in ('standard', 'detailed'):
            tree = html.document_fromstring(render_html(paper['content'], ROOT, profile=profile))
            summary = tree.get_element_by_id('summary')
            links = summary.xpath('.//a[@class="quantity-link"]')
            self.assertEqual([link.get('data-original-display') or link.text_content() for link in links], expected)
            for link in links:
                detail = tree.get_element_by_id(link.get('href')[1:])
                self.assertEqual(len(detail.xpath('.//tr[@data-observation-id]')), rows_per_link)
                self.assertEqual(len(detail.xpath('.//*[local-name()="math"]')), rows_per_link - 1)
            self.assertNotIn('以下列示本次已取得', summary.text_content())
        return summary.text_content()

    def assert_data_outline(self, task, paper):
        from lxml import html
        from researchhelper.report_designer import render_html

        draft = task['draft_report']
        self.assertTrue(draft['data_outline'])
        self.assertEqual(draft['origin'], 'data_outline')
        self.assertEqual(self.model.calls, ['draft_plan', 'draft_report'])
        self.assertEqual(task['ledger']['used']['data_requests'], 3)
        linked = {ref for row in draft['logics'] for ref in row['calculation_refs']}
        self.assertEqual(linked, {row['id'] for row in draft['calculations']})
        self.assertTrue(linked)
        standard = html.document_fromstring(paper['html'])
        income, = [row for row in draft['calculations'] if row['method'] == 'raw_change_v1' and '营业收入' in row['label']]
        link, = standard.xpath('//*[@id="summary"]//a[@data-calculation-ref=$ident]', ident=income['id'])
        original = standard.get_element_by_id(link.get('href')[1:])
        self.assertIn(income['display'] + '%', original.text_content())
        self.assertEqual(original.xpath('.//tr/@data-observation-id'), income['data_refs'])
        detailed = html_main_text(render_html(paper['content'], ROOT, profile='detailed'))
        self.assertIn(income['display'] + '%', detailed)

    def test_invalid_writer_payload_is_retained_privately_and_falls_back_once(self):
        for payload in ('{"title":"不完整标题","conclusion":"无效模型正文',
                        '```json\n{"conclusion":"无效模型正文"\n```',
                        '{"conclusion":"无效模型正文","conclusion":"重复字段"}',
                        '[{"conclusion":"无效模型正文"}]',
                        '{"title":"无效模型正文","logics":[{"title":"只有标题","analysis":"  "}]}'):
            with self.subTest(payload=payload):
                self.model.calls.clear()
                previous = self.model.reason

                def reply(task, messages, *, phase, delivery=False, **options):
                    if phase == 'draft_report':
                        self.model.calls.append(phase)
                        charge(task['ledger'], 'model_calls', delivery=delivery)
                        return payload
                    return previous(task, messages, phase=phase, delivery=delivery, **options)

                with patch.object(self.model, 'reason', side_effect=reply):
                    task, paper = self.run_task()
                self.assert_data_outline(task, paper)
                self.assertEqual(task['draft_submissions'][0]['payload'], payload)
                self.assertNotIn('无效模型正文', html_main_text(paper['html']))

    def test_partial_prose_keeps_the_conclusion_and_adds_reproducible_results(self):
        previous = self.model.reason
        conclusion = '收入与成本应在同一报告期对照。'

        def reply(task, messages, *, phase, delivery=False, **options):
            if phase == 'draft_report':
                self.model.calls.append(phase)
                charge(task['ledger'], 'model_calls', delivery=delivery)
                return json.dumps(dict(title='财务对照', conclusion=conclusion), ensure_ascii=False)
            return previous(task, messages, phase=phase, delivery=delivery, **options)

        with patch.object(self.model, 'reason', side_effect=reply):
            task, paper = self.run_task()
        self.assertEqual(task['draft_report']['origin'], 'model')
        self.assertTrue(task['draft_report']['data_outline'])
        self.assertEqual(task['draft_report']['conclusion'], conclusion)
        self.assertIn(conclusion, html_main_text(paper['html']))
        self.assertIn('calculation-results-table', paper['html'])

    def test_failed_structured_supplement_keeps_the_writing_call(self):
        settings = ModelSettings(Path(self.directory.name) / 'model-test')
        settings.save(dict(endpoint='https://api.deepseek.com/responses', model='deepseek-flash',
                           api_key='FAKE_RESPONSES_KEY', reasoning_effort='low'))
        service = ModelService(settings, offline=False, journal=self.agent._journal)
        self.agent.model = service
        self.missing_financial_fields = ('ths_np_stock',)
        phases, payloads = [], []

        def reply(task, request, started, timeout, record):
            record['network_request_started'] = True
            phase = record['research_phase']
            phases.append(phase)
            wire = json.loads(request.data)
            payload = json.loads(wire['input'][-1]['content'])
            payloads.append(payload)
            if phases == ['acquire']:
                need = dict(id='financial', source='ifind', operation='basic_data_service',
                            parameters=dict(codes='002594.SZ', report_period='20260630', statement_type='1',
                                            indicators=['ths_revenue_stock', 'ths_np_stock']),
                            question_ids=['q1'], selection_reason='核对本期财务。')
                answer = dict(version=1, binding_ref=payload['binding_ref'], data_requests=[need], stop_reason='')
            elif phase == 'acquire':
                answer = dict(version=1, binding_ref='invalid-binding', data_requests=[], stop_reason='停止')
            else:
                groups = payload['data']['observations']
                answer = dict(title='单期财务核对', conclusion='本期收入可供核对。',
                              logics=[dict(title='当期收入', analysis='按原值列示本期收入。',
                                           data_refs=[row[0] for group in groups for row in group['rows']])])
            return json.dumps(dict(object='response', status='completed', model='deepseek-flash',
                output=[dict(type='message', role='assistant', status='completed',
                             content=[dict(type='output_text', text=json.dumps(answer, ensure_ascii=False))])])).encode()

        task = self.agent.create('核对比亚迪002594.SZ在2026年半年报中的收入和净利润。',
                                 research_mode='current', limits=dict(model_calls=3))
        with patch.object(service, '_request_bytes', side_effect=reply):
            result = self.agent.start(task['id'])
        self.assertEqual(phases, ['acquire', 'acquire', 'draft_report'],
                         (result['ledger']['dispatches'], result.get('draft_notices'), result.get('gaps')))
        self.assertTrue(payloads[1]['acquisition_coverage']['unresolved'])
        data = payloads[2]['data']
        self.assertEqual([group['field'] for group in data['observations']], ['ths_revenue_stock'])
        self.assertTrue(any('净利润' in note for note in data['financial_period_scope']['notes']),
                        (result.get('draft_financial_period_gap_version'), result.get('draft_source_attempts'),
                         data['financial_period_scope']))
        self.assertEqual(result['ledger']['used']['model_calls'], 3)
        attempts = [row for row in result['ledger']['dispatches'] if row['kind']=='model_calls']
        self.assertEqual(attempts[1]['failure_code'], 'structured_output_rejected')
        self.assertEqual(result['draft_report']['origin'], 'model')
        paper = self.agent.archive.report(task['id'], 1)
        self.assertTrue(paper['html_integrity_verified'])
        self.assertIn('净利润', html_main_text(paper['html']))
        self.assertIn('尚缺2026-06-30报告期原值', html_main_text(paper['html']))

    def test_model_balance_failure_uses_saved_data_without_another_call(self):
        settings = ModelSettings(Path(self.directory.name) / 'model-test')
        settings.save(dict(endpoint='https://model.fixture.invalid', model='fixture',
                           api_key='FAKE_DRAFT_BALANCE_KEY'))
        service = ModelService(settings, offline=False, journal=self.agent._journal)
        self.agent.model = service
        error = HTTPError('https://model.fixture.invalid/chat/completions', 402, 'synthetic', {}, None)
        with patch.object(service, '_request_bytes', side_effect=error) as transport:
            task, paper = self.run_task()
        transport.assert_called_once()
        self.assertEqual(task['ledger']['used']['model_calls'], 1)
        self.assertEqual(task['ledger']['dispatches'][0]['failure_code'], 'insufficient_balance')
        self.assertEqual(task['draft_report']['origin'], 'data_outline')
        self.assertTrue(paper['html_integrity_verified'])

    def test_host_can_collect_then_write_with_zero_model_calls(self):
        task = self.agent.create(QUESTION, research_mode='current')
        first = self.agent.start(task['id'], dict(draft_report=None, data_requests=[]), defer_delivery=True)
        self.assertEqual(first['status'], '待开始')
        self.assertNotIn('pending_html', first)
        second = self.agent.start(task['id'], dict(draft_report=REPORT, data_requests=[]))
        self.assertIsNotNone(second['delivery'])
        self.assertEqual(self.model.calls, [])
        self.assertEqual(second['ledger']['used']['model_calls'], 0)

    def test_initial_host_acquisition_does_not_spend_verified_supplement_rounds(self):
        task = self.agent.create(QUESTION, research_mode='current')
        for index in range(4):
            result = self.agent.start(task['id'], dict(draft_report=None,
                data_requests=[dict(id='optional_' + str(index), unknown=True)]), defer_delivery=True)
            self.assertEqual(result['status'], '待开始', result.get('error'))
        result = self.agent.start(task['id'], dict(draft_report=REPORT, data_requests=[]))
        self.assertIsNotNone(result['delivery'], result.get('error'))
        self.assertEqual(result['ledger']['supplements'], 0)
        self.assertEqual(result['ledger']['used']['model_calls'], 0)

    def test_raw_numbers_keep_vendor_units_and_periods(self):
        task, _ = self.run_task()
        rows = observations(task)
        row = next(item for item in rows if item['field'] == 'ths_revenue_stock' and item['period'] == '20260630')
        self.assertEqual((row['value'], row['unit']), (344815421000, '原始单位待核对'))
        self.assertEqual(row['status'], '原始取数')

    def test_foreign_task_cells_are_not_adopted(self):
        task, _ = self.run_task()
        for row in task['source_records']:
            row['task_id'] = 'other_task'
        self.assertEqual(observations(task), [])

    def test_changed_sources_cannot_silently_overwrite_a_frozen_paper(self):
        task, _ = self.run_task()
        task['source_records'][0]['snapshot'] = {'changed': True}
        with self.assertRaises(ContractError):
            compose(task)

    def test_prose_and_report_headings_are_escaped(self):
        task, _ = self.run_task()
        task['draft_report']['title'] = '<script>bad()</script>'
        html = render(compose(task), ROOT)
        self.assertIn('&lt;script&gt;bad()', html)
        self.assertNotIn('<script>bad()', html)

    def test_plain_text_response_is_retained_as_a_draft(self):
        value = normalize_report('可读但不是JSON的初稿。', dict(question=QUESTION, objects=[]), [])
        self.assertEqual(value['conclusion'], '可读但不是JSON的初稿。')

    def test_fixture_cases_retain_their_existing_workflow(self):
        task = self.agent.create('fixture', fixture='mechanism')
        self.assertNotIn('draft_first_version', task)

    def test_report_is_restored_after_archive_reopen(self):
        task, paper = self.run_task()
        archive = ResearchArchive(self.directory.name)
        self.assertEqual(archive.report(task['id'], task['version'])['html'], paper['html'])

    def test_skill_entry_uses_host_reasoning_without_an_app_model(self):
        with tempfile.TemporaryDirectory(prefix='rh-skill-draft-') as project:
            session = Session(project)
            task = session.create(QUESTION)
            result = session.draft(task['id'], REPORT)
            self.assertIsNotNone(result['delivery'], result.get('error'))
            self.assertEqual(result['ledger']['used']['model_calls'], 0)
            self.assertEqual(session.archive.report(task['id'], result['version'])['content']['report_kind'], 'research_draft')

    def test_actual_model_transport_can_use_the_final_call_for_a_draft(self):
        task = self.agent.create(QUESTION, research_mode='current')
        settings = ModelSettings(Path(self.directory.name) / 'model-test')
        settings.save(dict(endpoint='https://api.deepseek.com/responses', model='deepseek-flash',
            api_key='SYNTHETIC_DRAFT_TEST_KEY', reasoning_effort='low'))
        service = ModelService(settings, offline=False)
        response = dict(id='rsp_draft_test', object='response', status='completed', model='deepseek-flash',
            output=[dict(type='message', role='assistant', status='completed', content=[dict(type='output_text', text=json.dumps(REPORT))])],
            usage=dict(input_tokens=3, output_tokens=3))
        with patch.object(service, '_request_bytes', return_value=json.dumps(response).encode()) as transport:
            value = service.reason(task, [dict(role='user', content='Produce JSON draft.')],
                delivery=True, phase='draft_report', delivery_margin=5)
        self.assertEqual(json.loads(value)['title'], REPORT['title'])
        transport.assert_called_once()
        wire = json.loads(transport.call_args.args[1].data)
        self.assertLessEqual(wire['max_output_tokens'], 16384)
        self.assertEqual(task['ledger']['used']['model_calls'], 1)


if __name__ == '__main__':
    unittest.main()
