"""Verify that literal data requests share one draft without losing scope."""
from copy import deepcopy
import gzip
import json
from unittest.mock import patch

from lxml import html
import pytest

from core.session import Session
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, charge, fingerprint
from researchhelper.draft_workflow import direct_readout
from researchhelper.engine import ResearchAgent
from researchhelper.mainland_quotes import ETF_DAILY, STOCK_DAILY
from researchhelper.sse_financial_overview import OPERATION as SSE_FINANCE
from tests import ROOT
from tests.market_observation_fixtures import ETF_CLOSES, INDEX_CAPTURES, read_captures, simulated_ifind_response


FINANCIAL_QUERY = '核对贵州茅台600519.SH的2026年上半年合并口径营业收入、净利润、经营现金流和营业成本'
DATED_QUERY = '核对600519.SH在2026年10月16日的收盘价'
LATEST_QUERY = '核对600519.SH最新可用收盘价'
DATED_QUESTION = FINANCIAL_QUERY + '；' + DATED_QUERY + '。'
PRICE_DAY = '2026-10-16'
EARLIER_DAY = '2026-10-15'
EARLIER_QUERY = DATED_QUERY.replace('16日', '15日')
REPLAY_CREDENTIALS = {'ifind': {'access_token': 'fixture'}}


def retained_inputs():
    fixture = ROOT/'tests/fixtures/retained-financial-mixed-extraction.json.gz'
    retained = json.loads(gzip.decompress(fixture.read_bytes()))['task']['source_records']
    finance = {row['operation']: row for row in retained if row['operation'] in ('get_limit_policy', 'basic_data_service')}
    assert all(fingerprint(row['snapshot']) == row['hash'] for row in finance.values())
    prices = read_captures(INDEX_CAPTURES.read_bytes(), grouped=True)['prices']
    calendar = json.loads((ROOT/'tests/fixtures/ifind-sse-calendar-202610.json').read_text())
    assert fingerprint(calendar['response']) == calendar['provenance']['snapshot_sha256']
    return finance, prices, calendar


def scoped_retained_reply(archive_inputs, operation, parameters):
    """Project the requested exact cells from already held responses."""
    finance, prices, calendar = archive_inputs
    if operation in finance:
        assert parameters == finance[operation]['parameters']
        return deepcopy(finance[operation]['snapshot'])
    begin, end = parameters['startdate'], parameters['enddate']
    if operation == 'get_trade_dates':
        original = calendar['request']
        assert {key: parameters[key] for key in ('marketcode', 'functionpara')} == {
            key: original[key] for key in ('marketcode', 'functionpara')}
        # The complete business calendar is retained only for the original window.
        if begin < original['startdate'] or end > original['enddate']:
            raise ContractError('本次回放未留存完整交易日历区间。')
        days = [day for day in calendar['response']['tables']['time'] if begin <= day <= end]
        return dict(errorcode=0, tables=dict(time=days))
    assert operation == 'cmd_history_quotation', operation
    assert parameters['codes'] in prices['parameters']['codes'].split(',')
    assert parameters['indicators'] == prices['parameters']['indicators']
    assert parameters['functionpara'] == prices['parameters']['functionpara']
    quote = next(row for row in prices['snapshot']['tables'] if row['thscode'] == parameters['codes'])
    indices = [index for index, day in enumerate(quote['time']) if begin <= day <= end]
    return dict(errorcode=0, tables=[dict(quote, time=[quote['time'][i] for i in indices],
        table={field: [values[i] for i in indices] for field, values in quote['table'].items()})])


@pytest.mark.parametrize(('market_clause', 'missing', 'expected_days'), [
    (DATED_QUERY, None, (PRICE_DAY,)),
    (LATEST_QUERY, None, (PRICE_DAY,)),
    (DATED_QUERY, 'basic_data_service', (PRICE_DAY,)),
    (LATEST_QUERY, 'cmd_history_quotation', ()),
    (EARLIER_QUERY + '；' + LATEST_QUERY, None, (EARLIER_DAY, PRICE_DAY)),
    (EARLIER_QUERY + '；' + DATED_QUERY, None, (EARLIER_DAY, PRICE_DAY)),
    (DATED_QUERY + '；' + LATEST_QUERY, None, (PRICE_DAY,)),
    (DATED_QUERY + '；' + LATEST_QUERY, 'empty_cutoff_day', (EARLIER_DAY,)),
    (EARLIER_QUERY + '；' + LATEST_QUERY, 'latest_window', (EARLIER_DAY,)),
])
def test_single_submit_keeps_both_scopes_or_reports_the_actual_missing_side(tmp_path, market_clause, missing, expected_days):
    question = FINANCIAL_QUERY + '；' + market_clause
    archive_inputs = retained_inputs()
    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=False, require_argument_support=True, draft_first=True,
                          source_credentials=REPLAY_CREDENTIALS)
    session = Session.__new__(Session)
    session.agent, session.archive = agent, archive
    calls = []
    alternate_calls = []
    alternate_quotes = []

    def reply(task, source, operation, parameters, _credentials):
        if (source, operation) == ('official', SSE_FINANCE):
            alternate_calls.append(deepcopy(parameters))
            charge(task['ledger'], 'data_requests')
            raise ContractError('本次回放未留存相应报告期的上交所概览。')
        if (source, operation) == ('official', STOCK_DAILY):
            alternate_quotes.append(deepcopy(parameters))
            charge(task['ledger'], 'data_requests')
            raise ContractError('本次回放未留存上交所历史行情。')
        assert source == 'ifind'
        calls.append((operation, deepcopy(parameters)))
        quote = operation == 'cmd_history_quotation'
        if operation == missing or (missing == 'latest_window' and quote
                                    and parameters['startdate'] < parameters['enddate']):
            charge(task['ledger'], 'data_requests')
            raise ContractError('受控来源未返回所需数据。')
        reply_data = scoped_retained_reply(archive_inputs, operation, parameters)
        if quote and missing == 'empty_cutoff_day':
            row, = reply_data['tables']
            if row['time'] and row['time'][-1] == PRICE_DAY:
                row['time'].pop()
                for values in row['table'].values():
                    values.pop()
        return simulated_ifind_response(task, operation, parameters, reply_data)

    try:
        with patch('researchhelper.engine.now', return_value=PRICE_DAY+'T19:00:00+08:00'):
            task = agent.create(question, research_mode='current')
        assert agent.can_run_without_model(task)
        tools = session.tools(task['id'], scope='acquisition')
        assert tools['direct_report'] == tools['direct_financial_market_report'] == 'draft(task_id)'
        route, scope = direct_readout(task)
        assert route == 'compound'
        assert scope['latest'] is (LATEST_QUERY in market_clause)
        assert {point[1] for point in scope['points']} == {
            day for day, marker in [(EARLIER_DAY, EARLIER_QUERY), (PRICE_DAY, DATED_QUERY)] if marker in market_clause}
        with patch.object(agent.collector, 'external', side_effect=reply):
            completed = session.draft(task['id'])
        assert completed.get('delivery'), completed.get('error')
        assert completed['run_mode'] == 'direct' and completed['ledger']['used']['model_calls'] == 0
        assert [op for op, _ in calls][:3] == ['get_limit_policy', 'basic_data_service', 'cmd_history_quotation']
        assert len(alternate_calls) == int(missing == 'basic_data_service')
        assert alternate_quotes == ([{'ts_code': '600519.SH'}]
                                    if missing == 'empty_cutoff_day' else [])
        if alternate_calls:
            assert set(alternate_calls[0]['fields_by_period']) == {'20260630'}
        assert len({fingerprint(call) for call in calls}) == len(calls)
        assert {'get_limit_policy', 'basic_data_service', 'cmd_history_quotation', 'get_trade_dates'} >= {op for op, _ in calls}
        if market_clause == DATED_QUERY + '；' + LATEST_QUERY:
            quotes = [parameters for operation, parameters in calls if operation == 'cmd_history_quotation']
            assert len(quotes) == (2 if missing == 'empty_cutoff_day' else 1)

        saved = archive.report(task['id'], completed['version'])
        draft = saved['content']['draft']
        fact_ids = {fact['id']: fact for fact in draft['facts']}
        sections = {section['title']: [fact_ids[ref] for ref in section['data_refs']] for section in draft['logics']}
        expected = set()
        if missing != 'basic_data_service':
            expected.add('财务数据')
            assert {row['field']: row['raw_value'] for row in sections['财务数据']} == {
                field: value[0] for field, value in archive_inputs[0]['basic_data_service']['snapshot']['tables'][0]['table'].items()}
            assert all(row['period'] == '20260630' for row in sections['财务数据'])
        if expected_days:
            expected.add('行情数据')
            captured = next(row for row in archive_inputs[1]['snapshot']['tables'] if row['thscode'] == '600519.SH')
            expected_market = {day:value for day, value in zip(captured['time'], captured['table']['close'], strict=True)
                               if day in expected_days}
            market = sections['行情数据']
            assert len(market) == len(expected_days)
            assert {(row['code'], row['field']) for row in market} == {('600519.SH', 'close')}
            assert {row['period']:row['raw_value'] for row in market} == expected_market
            conclusion_refs = [ref for link in draft['quantity_links']['conclusion']['links'] for ref in link['data_refs']]
            assert all(conclusion_refs.count(row['id']) == 1 for row in market)
        assert set(sections) == expected
        tree = html.document_fromstring(saved['html'])
        visible = tree.find('.//main').text_content()
        assert '600519.SH财务与行情核对' == tree.find('.//main//h1').text_content()
        assert '策略逻辑' not in visible and '现有资料不足以形成研究判断' not in visible
        if missing == 'basic_data_service':
            assert '2026-06-30报告期原值' in visible and '尚缺' in visible
        if missing in ('cmd_history_quotation', 'latest_window'):
            assert '最近' in visible and ('暂缺' in visible or '尚未取得' in visible)
        if missing == 'empty_cutoff_day':
            assert '未取得600519.SH在2026-10-16的收盘价。' in draft['reader_notes']
    finally:
        agent.close_runtime()



ETF_CLOSE_DAY = '2026-10-20'
ETF_NAV_DAY = '2026-10-21'
ETF_CUTOFF = '2026-10-22T20:00:00+08:00'
ETF_CLOSE_QUERY = f'核对510300.SH在{ETF_CLOSE_DAY}的收盘价'
ETF_NAV_QUERY = '用上交所申赎清单核对510300.SH最近可用的单位净值'
ETF_NAV_REFERENT = ETF_NAV_QUERY.replace('510300.SH', '它')
ETF_DIRECTORY_QUERY = '用iFinD列出510300.SH从2026年7月1日至10月22日的公告标题和日期'


@pytest.mark.parametrize(('nav_query', 'unavailable'), [
    (ETF_CLOSE_QUERY + '；' + ETF_NAV_QUERY, None),
    (ETF_CLOSE_QUERY + '；' + ETF_NAV_REFERENT, None),
    (ETF_CLOSE_QUERY + '，再' + ETF_NAV_REFERENT, 'cmd_history_quotation'),
    (ETF_CLOSE_QUERY + '；' + ETF_NAV_REFERENT, 'etf_pcf'),
])
def test_etf_dated_close_and_exchange_nav_share_a_report(tmp_path, nav_query, unavailable):
    session = Session(tmp_path, allow_network=True, source_credentials=REPLAY_CREDENTIALS)
    agent = session.agent
    prices = read_captures(ETF_CLOSES.read_bytes(), grouped=False)
    calendar = json.loads((ROOT / 'tests/fixtures/ifind-sse-calendar-202610.json').read_text())
    assert fingerprint(calendar['response']) == calendar['provenance']['snapshot_sha256']
    close_table, = prices['snapshot']['tables']
    close = close_table['table']['close'][close_table['time'].index(ETF_CLOSE_DAY)]
    exchange = (ROOT / 'tests/fixtures/sse-510300-pcf-20261021.json').read_bytes()
    external = agent.collector.external
    requests = []

    def replay(task, source, operation, parameters, credentials):
        requests.append((source, operation, parameters))
        if operation == unavailable:
            charge(task['ledger'], 'data_requests')
            raise ContractError('留存重放模拟该来源无法取数。')
        if operation == 'etf_pcf':
            assert source == 'official' and parameters == {'ts_code': '510300.SH'}
            return external(task, source, operation, parameters, credentials)
        if (source, operation) == ('official', ETF_DAILY):
            assert parameters == {'ts_code': '510300.SH'}
            charge(task['ledger'], 'data_requests')
            raise ContractError('本次回放未留存上交所ETF日行情。')
        assert source == 'ifind'
        response = scoped_retained_reply(({}, prices, calendar), operation, parameters)
        return simulated_ifind_response(task, operation, parameters, response)

    def retained_exchange(task, code, started, timeout, event, **kwargs):
        assert code == '510300.SH'
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        return exchange

    try:
        with patch('researchhelper.engine.now', return_value=ETF_CUTOFF):
            task = agent.create(nav_query + '。', entry='ETF', research_mode='current')
        assert direct_readout(task) == ('compound', dict(
            financial=None, latest=True, directories=[], points={('510300.SH', ETF_CLOSE_DAY, 'close')}))
        assert session.tools(task['id'], scope='acquisition')['direct_report'] == 'draft(task_id)'
        with patch.object(agent.collector, 'external', side_effect=replay), patch(
                'researchhelper.source_transport.official_etf', side_effect=retained_exchange):
            result = session.draft(task['id'])
        assert result.get('delivery'), result.get('error')
        assert result['run_mode'] == 'direct' and result['ledger']['used']['model_calls'] == 0
        expected_requests = [('ifind', 'cmd_history_quotation')]
        if unavailable != 'cmd_history_quotation':
            expected_requests.append(('ifind', 'get_trade_dates'))
        else:
            expected_requests.append(('official', ETF_DAILY))
        expected_requests.append(('official', 'etf_pcf'))
        assert [(source, operation) for source, operation, _ in requests] == expected_requests
        saved = agent.export(task['id'])
        draft = saved['content']['draft']
        actual = {(row['source'], row['period'], row['field']): str(row['raw_value']) for row in draft['facts']}
        expected = {}
        if unavailable != 'cmd_history_quotation':
            expected['ifind', ETF_CLOSE_DAY, 'close'] = str(close)
        if unavailable != 'etf_pcf':
            expected['official', ETF_NAV_DAY, 'unit_nav'] = '4.1856'
        assert actual == expected
        visible = html.document_fromstring(saved['html']).find('.//main')
        assert visible.find('.//h1').text_content() == '510300.SH收盘价与单位净值核对'
        assert '策略逻辑' not in visible.text_content()
        summary = visible.find('.//*[@id="summary"]')
        assert len(summary.xpath('.//a[@class="quantity-link"]')) == len(expected)
        if unavailable == 'cmd_history_quotation':
            assert f'未取得510300.SH在{ETF_CLOSE_DAY}的收盘价' in visible.text_content()
        if unavailable == 'etf_pcf':
            assert f'未从上交所申赎清单取得510300.SH截至{ETF_NAV_DAY}的最近单位净值' in visible.text_content()
    finally:
        agent.close_runtime()



@pytest.mark.parametrize('outcome', ['both', 'empty_directory', 'missing_directory', 'missing_price'])
def test_etf_catalogue_and_dated_close_share_a_report(tmp_path, outcome):
    fixture = json.loads((ROOT / 'tests/fixtures/ifind-etf-filing-catalogue.json').read_text())
    assert fingerprint(fixture['response']) == fixture['provenance']['business_snapshot_sha256']
    prices = read_captures(ETF_CLOSES.read_bytes(), grouped=False)
    calendar = json.loads((ROOT / 'tests/fixtures/ifind-sse-calendar-202610.json').read_text())
    session = Session(tmp_path, allow_network=True, source_credentials=REPLAY_CREDENTIALS)
    agent = session.agent
    calls = []

    def replay(task, source, operation, parameters, _credentials):
        calls.append((source, operation))
        if (source, operation) == ('official', ETF_DAILY):
            assert parameters == {'ts_code': '510300.SH'}
            charge(task['ledger'], 'data_requests')
            raise ContractError('本次回放未留存上交所ETF日行情。')
        assert source == 'ifind'
        if operation == 'report_query':
            assert parameters == fixture['request']
            payload = fixture['response'] if outcome != 'empty_directory' else dict(errorcode=0, tables=[])
        else:
            payload = scoped_retained_reply(({}, prices, calendar), operation, parameters)
        if (operation, outcome) in [('report_query', 'missing_directory'), ('cmd_history_quotation', 'missing_price')]:
            charge(task['ledger'], 'data_requests')
            raise ContractError('留存重放模拟该来源无法响应。')
        return simulated_ifind_response(task, operation, parameters, payload)

    try:
        question = ETF_DIRECTORY_QUERY + '；' + ETF_CLOSE_QUERY + '；不下载PDF。'
        if outcome == 'missing_directory':
            question = '只' + question
        with patch('researchhelper.engine.now', return_value=ETF_CUTOFF):
            task = session.create(question, entry='ETF')
        assert direct_readout(task) == ('compound', dict(
            financial=None, latest=False, directories=[fixture['request']], points={('510300.SH', ETF_CLOSE_DAY, 'close')}))
        assert session.tools(task['id'], scope='acquisition')['direct_report'] == 'draft(task_id)'
        with patch.object(agent.collector, 'external', side_effect=replay):
            done = session.draft(task['id'])
        assert done.get('delivery'), done.get('error')
        assert done['run_mode'] == 'direct' and done['ledger']['used']['model_calls'] == 0
        expected_calls = [('ifind', 'report_query'), ('ifind', 'cmd_history_quotation')]
        if outcome != 'missing_price':
            expected_calls.append(('ifind', 'get_trade_dates'))
        else:
            expected_calls.append(('official', ETF_DAILY))
        assert calls == expected_calls
        assert not any(q.get('provenance_integrity') or q['status'] == '已回答' for q in done['questions'])

        saved = agent.archive.report(task['id'], done['version'])
        draft = saved['content']['draft']
        directory, = draft['filing_directories']
        expected_status = {'empty_directory':'empty', 'missing_directory':'unavailable'}.get(outcome, 'returned')
        assert directory['status'] == expected_status and directory['code'] == '510300.SH'
        assert [(row['field'], row['period'], row['raw_value']) for row in draft['facts']] == (
            [] if outcome == 'missing_price' else [('close', ETF_CLOSE_DAY, 4.22)])
        columns = fixture['response']['tables'][0]['table']
        rows = sorted(zip(columns['reportDate'], columns['reportTitle'], strict=True), reverse=True)
        assert sorted(((row['date'], row['title']) for row in directory['rows']), reverse=True) == (
            rows if expected_status == 'returned' else [])
        from researchhelper.report_designer import render_html

        for profile in ('standard', 'detailed'):
            markup = render_html(saved['content'], ROOT, profile=profile)
            tree = html.document_fromstring(markup)
            main = tree.find('.//main')
            assert main.find('.//h1').text_content() == '510300.SH公告目录与行情核对'
            table = main.xpath('.//section[@id="filing-directory"]//tbody/tr')
            assert sorted(((row[1].text_content(), row[0].text_content()) for row in table), reverse=True) == (
                rows if expected_status == 'returned' else [])
            summary = tree.get_element_by_id('summary')
            volume = {'returned': '36条可核对记录', 'empty': '本次返回为空', 'unavailable': '暂未取得可核对的结果'}
            assert volume[expected_status] in summary.text_content()
            if outcome == 'missing_price':
                assert f'未取得510300.SH在{ETF_CLOSE_DAY}的收盘价' in summary.text_content()
            else:
                assert [link.text_content() for link in summary.xpath('.//a[@class="quantity-link"]')] == ['4.22']
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('question', [
    '比较510300.SH和510500.SH的收盘价；' + ETF_NAV_REFERENT,
    '比较510300.SH和中证500ETF的收盘价；' + ETF_NAV_REFERENT,
    '“核对510300.SH的收盘价；查看其他数据”；' + ETF_NAV_REFERENT,
    ETF_NAV_REFERENT + '；' + ETF_CLOSE_QUERY,
    ETF_DIRECTORY_QUERY + '；' + ETF_CLOSE_QUERY + '；解释公告对涨跌的影响',
])
def test_compound_readout_keeps_ambiguous_references_and_analysis_outside_direct_path(tmp_path, question):
    from researchhelper.market_series import stated_mixed_latest_scopes
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
    try:
        with patch('researchhelper.engine.now', return_value=ETF_CUTOFF):
            task = agent.create(question, research_mode='current')
        assert direct_readout(task) is None
        assert not stated_mixed_latest_scopes(task)
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('extra', [
    '解释业绩与股价为什么联动', '分析交易机会', '以财报原文为准', '只用现有材料',
    '补充贵州茅台下一季度预测', '使用Tinyshare',
])
def test_compound_direct_dispatch_preserves_other_research_requirements(tmp_path, extra):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, require_argument_support=True, draft_first=True)
    try:
        task = agent.create(DATED_QUESTION+extra+'。', research_mode='current')
        route = direct_readout(task)
        assert route is None or route[0] != 'compound'
    finally:
        agent.close_runtime()


def test_compound_scope_preserves_each_financial_clause_and_market_date(tmp_path):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, require_argument_support=True, draft_first=True)
    try:
        other_financial = '核对比亚迪002594.SZ的2025年上半年合并口径营业收入'
        question = '；'.join((EARLIER_QUERY, FINANCIAL_QUERY, other_financial, LATEST_QUERY))
        task = agent.create(question, research_mode='current')
        route, scope = direct_readout(task)
        assert route == 'compound'
        cells = scope['financial']['cells']
        assert {(code, period) for code, _, period, _ in cells} == {
            ('600519.SH', '20260630'), ('002594.SZ', '20250630')}
        assert len(cells) == 5
        assert scope['points'] == {('600519.SH', EARLIER_DAY, 'close')}
        assert scope['latest']
    finally:
        agent.close_runtime()


def test_latest_request_metadata_does_not_expand_a_date_only_question(tmp_path):
    from researchhelper.draft_sources import bound_ifind_market_scope
    from researchhelper.evidence import IFIND_QUOTE_FUNCTION
    from researchhelper.market_calendar import market_question_ranges

    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, require_argument_support=True, draft_first=True)
    try:
        task = agent.create(EARLIER_QUERY, research_mode='current')
        parameters = dict(codes='600519.SH', indicators='close', functionpara=IFIND_QUOTE_FUNCTION,
                          startdate=EARLIER_DAY, enddate=PRICE_DAY)
        source = simulated_ifind_response(task, 'cmd_history_quotation', parameters,
            scoped_retained_reply(retained_inputs(), 'cmd_history_quotation', parameters))
        source['question_ids'] = [task['questions'][0]['id']]
        selected = bound_ifind_market_scope(task, source, latest_only=True,
                                           question_ranges=market_question_ranges(task, source))
        assert selected['tables'][0]['cells']['close'] == {0}
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('bound', [False, True])
def test_dated_report_uses_the_same_bound_quote_in_the_summary_and_table(tmp_path, bound):
    from researchhelper.evidence import IFIND_QUOTE_FUNCTION

    archive_inputs = retained_inputs()
    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=True, require_argument_support=True, draft_first=True)
    try:
        task = agent.create(DATED_QUESTION, research_mode='current')
        dates = dict(archive_inputs[2]['request'], startdate=PRICE_DAY, enddate=PRICE_DAY)
        quote = dict(codes='600519.SH', indicators='close', functionpara=IFIND_QUOTE_FUNCTION,
                     startdate=PRICE_DAY, enddate=PRICE_DAY)
        sources = [('get_limit_policy', {}), ('basic_data_service', archive_inputs[0]['basic_data_service']['parameters']),
                   ('cmd_history_quotation', quote), ('get_trade_dates', dates)]
        for operation, parameters in sources:
            record = simulated_ifind_response(task, operation, parameters,
                scoped_retained_reply(archive_inputs, operation, parameters))
            if bound or operation != 'cmd_history_quotation':
                record.update(question_ids=[task['questions'][0]['id']], data_need_ids=['saved_'+operation])
            task['source_records'].append(record)
        archive.save(task)
        result = agent.start(task['id'])
        assert result.get('delivery'), result.get('error')
        report = result['draft_report']
        assert any(row['field'] == 'close' and row['raw_value'] == 1329 for row in report['facts'])
        assert ('收盘价为人民币1,329元' in report['conclusion']) is bound
        assert any(logic['title'] == '行情数据' for logic in report['logics']) is bound
        assert ('未取得600519.SH在2026-10-16的收盘价。' in report['reader_notes']) is not bound
    finally:
        agent.close_runtime()
