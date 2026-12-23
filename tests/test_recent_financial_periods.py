"""Relative filing periods require a bound directory, never calendar guesses."""
from copy import deepcopy

import pytest

from core.session import Session
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, fingerprint
from researchhelper.draft_analysis import BALANCE_MOVE, QUARTER_PACE, analyze, execute
from researchhelper.draft_sources import acquisition_coverage, observations, stated_financial_supplements
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import validate_source_request
from researchhelper.financial_sources import (
    STATED_FINANCIAL_POLICY, financial_request_parameters, recent_financial_catalog_requests,
    recent_financial_scope, stated_financial_input_scope, stated_financial_requests,
)
from tests import ROOT
from tests.market_observation_fixtures import simulated_ifind_response
from tests.test_financial_market_readout import retained_inputs
from tests.test_market_calendar_coverage import append_calendar_fixture_record


QUESTION = ('研究603855.SH未来1至3个月的行情机会，取近3个月日线量价、同期沪深300表现、'
            '最近两期业绩与过去一年估值，给出2条策略逻辑。')
REVENUE, PROFIT, CASH = 'ths_revenue_stock', 'ths_np_atoopc_stock', 'ths_ncf_from_oa_stock'


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-10-29T12:00:00+00:00')
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, require_argument_support=True, draft_first=True)
    try:
        yield agent
    finally:
        agent.close_runtime()


def filing(day, title, **changes):
    return dict(dict(thscode='603855.SH', secName='合成公司', reportDate=day, ctime=day+'T09:00:00+08:00',
                     reportTitle=title, pdfURL='https://www.sse.com.cn/fixture.pdf', seq=day), **changes)


H1 = filing('2026-08-27', '合成公司2026年半年度报告')
Q3 = filing('2026-10-29', '合成公司2026年第三季度报告')
Q1 = filing('2026-04-22', '合成公司2026年第一季度报告')
ANNUAL = filing('2026-04-27', '合成公司2025年年度报告', ctime=None)


def directory(task, rows, **metadata):
    request, = recent_financial_catalog_requests(task)
    parameters = request['parameters']
    assert request['operation'] == 'report_query' and request['source'] == 'ifind'
    assert validate_source_request(task, 'ifind', 'report_query', parameters) == parameters
    assert parameters['codes'] == '603855.SH' and parameters['endrDate'] == '2026-10-29'
    return append_calendar_fixture_record(task, 'report_query', parameters,
                                          dict(errorcode=0, tables=list(rows), **metadata))


def financial_payload(parameters):
    values = {}
    echoes = []
    for index, item in enumerate(parameters['indipara']):
        period, statement = item['indiparams']
        values[item['indicator']] = [(index+1)*100 + int(period[4:6]) + 10*(int(period[:4])-2025)]
        echoes.append(dict(function=item['indicator'], params=[
            dict(name='FDREPORT', value=period), dict(name='FL', value=statement)]))
    return dict(errorcode=0, inputParams=dict(params=echoes), tables=[dict(thscode=parameters['codes'], table=values)])


def test_mixed_question_acquires_each_declared_financial_cell_once_without_pdf(engine):
    task = engine.create(QUESTION+'不下载PDF。', research_mode='current')
    assert recent_financial_scope(task)['status'] == 'pending'
    assert not stated_financial_input_scope(task) and not stated_financial_requests(task)
    record = directory(task, [Q1, Q3, ANNUAL, H1])
    assert recent_financial_scope(task) == dict(
        code='603855.SH', periods=['20260630', '20260930'], indicators=[REVENUE, PROFIT, CASH],
        question_ids=['q1'], status='located', source_ref=record['id'])
    assert not recent_financial_catalog_requests(task)
    assert len(stated_financial_input_scope(task)['cells']) == 6
    policy = retained_inputs()[0]['get_limit_policy']
    append_calendar_fixture_record(task, 'get_limit_policy', policy['parameters'], policy['snapshot'])
    requests = stated_financial_supplements(task, acquisition_coverage(task))
    assert [r['parameters']['report_period'] for r in requests] == ['20260630', '20260930']
    for row in requests:
        assert row['operation'] == 'basic_data_service' and row['question_ids'] == ['q1']
        params = financial_request_parameters(task, row['operation'], row['parameters'])
        assert all(field['indiparams'] == [row['parameters']['report_period'], '1'] for field in params['indipara'])
        append_calendar_fixture_record(task, row['operation'], params, financial_payload(params))
    assert not stated_financial_supplements(task, acquisition_coverage(task))
    facts = observations(task)
    assert len(facts) == 6
    assert not [row for row in analyze(task, facts)['results'] if '同比' in row['label'] or '环比' in row['label']]


@pytest.mark.parametrize('prior,expected', [
    ([], []),
    ([filing('2025-08-26', '2025年半年度报告')], ['20250630']),
    ([filing('2025-08-26', '2025年半年度报告'), filing('2025-10-22', '2025年第三季度报告')], ['20250630', '20250930']),
])
def test_requested_yoy_uses_only_reported_equivalent_periods(engine, prior, expected):
    task = engine.create('研究603855.SH最近两期营业收入同比。', research_mode='current')
    record = directory(task, [*prior, H1, Q3])
    assert record['parameters']['beginrDate'] <= '2025-08-26'
    scope = recent_financial_scope(task)
    assert scope['comparison_periods'] == expected
    assert scope['missing_comparisons'] == ['20260630', '20260930'][len(expected):]
    assert scope['status'] == ('located' if len(expected) == 2 else 'incomplete')
    policy = retained_inputs()[0]['get_limit_policy']
    append_calendar_fixture_record(task, 'get_limit_policy', policy['parameters'], policy['snapshot'])
    requests = stated_financial_supplements(task, acquisition_coverage(task))
    assert len(requests) == 2 + len(expected)
    for row in requests:
        params = financial_request_parameters(task, row['operation'], row['parameters'])
        append_calendar_fixture_record(task, row['operation'], params, financial_payload(params))
    facts = observations(task)
    periods = {fact['id']: fact['period'] for fact in facts}
    results = analyze(task, facts)['results']
    assert len(results) == len(expected)
    for row in results:
        first, last = [periods[ref] for ref in row['data_refs']]
        assert first in expected and last == '2026' + first[4:]
        assert row['method'] == 'raw_change_v1'
        assert row['value'] == pytest.approx(1000 / (100 + int(first[4:6])))


def test_year_boundary_uses_period_not_publication_order(engine):
    task = engine.create(QUESTION.replace('沪深300', '沪深300指数000300.SH'), research_mode='current')
    directory(task, [ANNUAL, Q1, dict(H1, reportTitle='2026年半年度报告摘要'),
                     dict(Q3, reportTitle='关于延期披露2026年第三季度报告')])
    assert recent_financial_scope(task)['periods'] == ['20251231', '20260331']


@pytest.mark.parametrize('rows,metadata', [
    ([], {}), ([H1], {}), ([Q1, Q3], {}),
    ([H1, Q3], {'truncated': True}), ([H1, Q3], {'totalCount': 3}),
    ([H1, Q3, dict(Q3, seq='duplicate')], {}),
    ([H1, dict(Q3, thscode='600519.SH')], {}),
    ([H1, dict(Q3, reportTitle='2026年第三季度业绩预告')], {}),
    ([H1, dict(Q3, reportTitle='2026年第三季度报告摘要')], {}),
    ([Q1, H1, dict(Q3, reportTitle='2026年第三季度报告（修订版）')], {}),
    ([H1, dict(Q3, ctime='2026-10-29T21:00:00+08:00')], {}),
    ([H1, dict(Q3, ctime=None)], {}),
    ([H1, dict(Q3, reportTitle='2026年年度报告')], {}),
])
def test_unconfirmed_pair_cannot_trigger_financial_queries_or_retries(engine, rows, metadata):
    task = engine.create(QUESTION, research_mode='current')
    directory(task, rows, **metadata)
    assert not recent_financial_scope(task)['periods']
    assert not recent_financial_catalog_requests(task) and not stated_financial_requests(task)


@pytest.mark.parametrize('question', [
    QUESTION+'不用iFinD。', QUESTION+'仅用本地数据。', QUESTION+'不要查公告。', QUESTION+'不联网。',
    '研究603855.SH未来两期业绩。', '研究603855.SH最近两期业绩预告。', '分析603855.SH最近两期单季利润。',
    '只看603855.SH股价，别查最近两期业绩。', '研究603855.SH，参考同行最近两期业绩。',
    '比较603855.SH和600519.SH最近两期业绩。', '研究510300.SH最近两期业绩。',
    '回到2025年，研究603855.SH最近两期业绩。', '研究603855.SH，引用“最近两期业绩”。',
    '研究603855.SH最近两期业绩，按母公司报表。', '研究603855.SH最近两期业绩，只用财报原文。',
])
def test_restricted_or_ambiguous_requests_never_dispatch_a_directory(engine, question):
    assert not recent_financial_catalog_requests(engine.create(question, research_mode='current'))


def test_named_fields_and_archived_versions_remain_isolated(engine):
    task = engine.create('研究603855.SH最近两期业绩，只查营业收入、归母净利润。', research_mode='current')
    assert recent_financial_scope(task)['indicators'] == [REVENUE, PROFIT]
    assert not recent_financial_scope(dict(task, **{STATED_FINANCIAL_POLICY: 6}))
    assert not recent_financial_scope(dict(task, research_mode='historical'))
    record = directory(task, [H1, Q3])
    reported = stated_financial_requests(task)
    assert len(reported) == 2 and all(row['indicators'] == [REVENUE, PROFIT] for row in reported)
    record['catalog_entries'][0]['title'] = '2025年年度报告'
    assert not stated_financial_requests(task)


@pytest.mark.parametrize('phrase,days', [
    ('2026年半年报和三季报', ['20260630', '20260930']),
    ('2026年中报与第三季度报告', ['20260630', '20260930']),
    ('2026年一季报、上半年和前三季度', ['20260331', '20260630', '20260930']),
    ('2025年年报与2026年一季报', ['20251231', '20260331']),
    ('2026年三季报同比', ['20250930', '20260930']),
    ('2026年第三季度', []),
    ('2026年半年报和第三季度', []),
    ('2026年三季报单季', []),
    ('2026年三季报调整前', []),
])
def test_cumulative_filing_names_keep_year_and_quarter_semantics(engine, phrase, days):
    task = engine.create(f'研究603855.SH，分析{phrase}的合并报表营业收入。', research_mode='current')
    assert [r['report_period'] for r in stated_financial_requests(task)] == days
    if phrase == '2026年半年报和三季报':
        assert not stated_financial_requests(dict(task, **{STATED_FINANCIAL_POLICY: 6}))


def test_quarter_pace_is_neither_a_yoy_rate_nor_a_balance_change(engine):
    task = engine.create('研究603855.SH，分析2026年半年报和三季报的合并报表营业收入、应收账款。', research_mode='current')
    policy = retained_inputs()[0]['get_limit_policy']
    append_calendar_fixture_record(task, 'get_limit_policy', policy['parameters'], policy['snapshot'])
    for scope in stated_financial_requests(task):
        params = financial_request_parameters(task, 'basic_data_service', {k:v for k,v in scope.items() if k != 'question_ids'})
        payload = financial_payload(params)
        for i, item in enumerate(payload['inputParams']['params']):
            item.update(id=str(i+1))
            item['params'].append(dict(name='UNIT', value=''))
            value = 100 if scope['report_period'] == '20260630' else 175
            payload['tables'][0]['table'][item['function']] = [value]
        append_calendar_fixture_record(task, 'basic_data_service', params, payload)
    facts = observations(task)
    def rates(state, rows):
        return {item['method']: item['value'] for item in analyze(state, rows)['results']
                if item['method'] in (BALANCE_MOVE, QUARTER_PACE)}

    assert rates(task, facts) == {QUARTER_PACE: 50, BALANCE_MOVE: 75}
    assert rates(dict(task, research_mode='historical'), facts) == {}
    assert rates(dict(task, **{STATED_FINANCIAL_POLICY: 6}), facts) == {}
    assert not rates(task, [*facts, *facts])
    for change in ('missing', 'unit', 'basis', 'period', 'value', 'function'):
        state = deepcopy(task)
        record = state['source_records'][-1]
        body = record['snapshot']
        echo = body['inputParams']['params'][0]
        if change == 'missing':
            echo['params'].pop()
        elif change == 'unit':
            echo['params'][-1]['value'] = '万'
        elif change == 'basis':
            echo['params'].append(dict(name='FDIR', value='2'))
        elif change == 'period':
            echo['params'][0]['value'] = '20260331'
        elif change == 'function':
            echo['id'] = 'different'
        else:
            body['tables'][0]['table'][REVENUE] = [123]
        record['hash'] = fingerprint(body)
        record['acquisition']['snapshot_hash'] = record['hash']
        assert QUARTER_PACE not in rates(state, facts)
    for inputs in (dict(a=0,b=100,n=2), dict(a=-1,b=5,n=3), dict(a=100,b=110,n=True), dict(a=100,b=110,n=4)):
        with pytest.raises(ContractError):
            execute(QUARTER_PACE, inputs)


@pytest.fixture
def quarterly_task(tmp_path, monkeypatch):
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-10-29T12:00:00+00:00')
    monkeypatch.setattr('researchhelper.evidence.now', lambda: '2026-10-29T12:00:00+00:00')
    session = Session(tmp_path, allow_network=True, source_credentials={'ifind': {'access_token': 'fixture'}})
    agent = session.agent
    policy = retained_inputs()[0]['get_limit_policy']['snapshot']
    values = {REVENUE: (100, 160), PROFIT: (20, 36), CASH: (12, 34),
              'ths_account_receivable_stock': (60, 62), 'ths_inventory_stock': (50, 54)}

    def transport(task, source, operation, parameters, credentials):
        assert source == 'ifind'
        if operation == 'get_limit_policy':
            data = policy
        else:
            assert operation == 'basic_data_service'
            data = financial_payload(parameters)
            for index, item in enumerate(data['inputParams']['params'], 1):
                item['id'] = str(index)
                item['params'].append(dict(name='UNIT', value=''))
                period = ('20260630', '20260930').index(item['params'][0]['value'])
                field = item['function']
                data['tables'][0]['table'][field] = [values[field][period]]
        return simulated_ifind_response(task, operation, parameters, data)

    monkeypatch.setattr(agent.collector, 'external', transport)
    try:
        task = agent.create('研究603855.SH，比较2026年半年报和三季报的合并报表营业收入、归母净利润、'
                            '经营现金流、应收账款和存货，分析盈利质量和回款压力，形成策略报告。',
                            research_mode='current', owner_account='admin')
        result = agent.start(task['id'])
        assert result['ledger']['used']['model_calls'] == 0
        monkeypatch.setattr(agent.collector, 'external', lambda *a, **k: pytest.fail('unexpected live request'))
        yield session, result
    finally:
        agent.close_runtime()


def test_quarterly_report_keeps_each_linked_statement_cell_once(quarterly_task):
    from lxml import html
    from researchhelper.report_designer import render_html

    session, result = quarterly_task
    content = session.archive.report(result['id'], result['version'])['content']
    for profile in ('standard', 'detailed'):
        tree = html.fromstring(render_html(content, ROOT, profile=profile))
        first, second = tree.xpath('//main//section[starts-with(@id,"logic-")]')
        assert len(first.xpath('.//figure')) == 1 and not second.xpath('.//figure')
        assert first.xpath('.//div[@class="logic-reading-grid"]')
        assert tree.xpath('//main/section[last()]/@id') == ['risk']
        assert len(tree.xpath('//main//a[@data-calculation-ref]')) == 5
        for anchor in tree.xpath('//main//a[@data-calculation-ref]'):
            panel = tree.get_element_by_id(anchor.get('href')[1:])
            assert panel.xpath('.//tr/@data-observation-id') == anchor.get('data-calculation-inputs').split()
            assert panel.text_content().count('iFinD') == 1
            assert '原始单位待核对' not in panel.text_content()
            assert '未披露金额单位' in panel.text_content()
        if profile == 'standard':
            assert not tree.xpath('//main//table')
            continue
        assert len(tree.xpath('//main//table')) == 2
        originals = tree.xpath('//main//td/@data-observation-id')
        assert len(originals) == len(set(originals)) == 10
        assert second.xpath('.//a[@href="#logic-1" and contains(.,"经营现金流净额")]')
        assert len(tree.xpath('//main//td[@data-calculation-ref]/a')) == 5
        assert '266.67%' in first.text_content() and '3.33%' in second.text_content()


@pytest.mark.parametrize('mode', ['offline', 'direct', 'deferred'])
def test_skill_and_app_read_same_explicit_archive_cells(quarterly_task, mode):
    session, origin = quarterly_task
    if mode == 'offline':
        session.agent.offline = True
    local = session.create('仅使用本地归档。'+origin['question'], owner_account='admin')
    assert session.agent.can_run_without_model(local)
    tools = session.tools(local['id'], scope='acquisition')
    assert tools['direct_report'] == 'draft(task_id)' and not tools.get('stated_financial_requests')
    if mode == 'deferred':
        checkpoint = session.draft(local['id'], data_requests=[], defer_delivery=True)
        assert len(checkpoint['draft_observations']) == 10 and not checkpoint.get('delivery')
    saved = session.draft(local['id'])
    assert saved.get('delivery')
    assert saved['ledger']['used']['model_calls'] == saved['ledger']['used']['data_requests'] == 0
    assert [item['exact'] for item in saved['draft_report']['calculations']] == [
        item['exact'] for item in origin['draft_report']['calculations']]
    assert len(saved['source_records']) == 2
    assert all(record['archive_reuse']['task_id'] == origin['id'] for record in saved['source_records'])
    assert len([r for r in saved['revisions'] if r.get('action') == '本地归档取数']) == 1


def test_archive_scope_does_not_grant_other_accounts_or_excluded_sources_access(quarterly_task):
    from researchhelper.draft_sources import archived_financial_scope

    session, origin = quarterly_task
    for prefix in ('仅使用本地归档。不使用iFinD。', '仅使用本地归档。以财报原文为准。', '只用附件。', '“仅使用本地归档”。'):
        assert not archived_financial_scope(dict(origin, question=prefix+origin['question']))
    other = session.create('仅使用本地归档。'+origin['question'], owner_account='sales')
    saved = session.draft(other['id'])
    assert not saved['source_records'] and not saved['draft_report']['facts']


def test_failed_lookup_does_not_repeat_in_the_same_batch(engine):
    task = engine.create(QUESTION, research_mode='current')
    request, = recent_financial_catalog_requests(task)
    binding = dict(task_id=task['id'], research_version=task['version'], input_hash=task['input_hash'])
    task['draft_source_attempts'] = [dict(encoded=request, status='未取得', binding=binding, batch=task['batch'])]
    assert recent_financial_scope(task)['status'] == 'unavailable'
    assert not recent_financial_catalog_requests(task)


def test_earlier_permission_failure_blocks_directory_dispatch(engine):
    task = engine.create(QUESTION, research_mode='current')
    task['ledger']['dispatches'].append(dict(source='ifind', operation='report_query',
                                            supplier_rejection_category='permission_denied'))
    assert not recent_financial_catalog_requests(task)


def test_prior_year_lookups_cannot_take_the_place_of_missing_current_filings(engine):
    task = engine.create('研究603855.SH最近两期合并口径业绩，并对比上年同期。', research_mode='current')
    directory(task, [filing('2025-08-26', '2025年半年度报告'), filing('2025-10-22', '2025年第三季度报告')])
    scope = recent_financial_scope(task)
    assert scope['status'] == 'incomplete' and not scope['periods'] and not scope['comparison_periods']
    assert not stated_financial_requests(task)


def test_skill_preflight_and_session_draft_share_the_same_verified_periods(tmp_path, monkeypatch):
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-10-29T12:00:00+00:00')
    policy = retained_inputs()[0]['get_limit_policy']['snapshot']
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True,
                          require_argument_support=True, source_credentials={'ifind': {'access_token': 'fixture'}})
    session = Session.__new__(Session)
    session.agent, session.archive = agent, agent.archive
    calls = []

    def transport(task, source, operation, parameters, credentials):
        assert source == 'ifind'
        calls.append((operation, parameters))
        if operation == 'report_query':
            data = dict(errorcode=0, tables=[Q3, H1])
        elif operation == 'get_limit_policy':
            data = policy
        else:
            assert operation == 'basic_data_service'
            data = financial_payload(parameters)
        return simulated_ifind_response(task, operation, parameters, data)

    monkeypatch.setattr(agent.collector, 'external', transport)
    try:
        task = agent.create('研究603855.SH最近两期业绩，生成报告。不下载PDF。', research_mode='current')
        assert agent.can_run_without_model(task)
        tools = session.tools(task['id'], scope='acquisition')
        request, = tools['stated_financial_requests']
        assert request['operation'] == 'report_query' and not calls
        assert not any(r['operation'] == 'report_query' for r in tools.get('stated_window_requests', []))
        result = session.draft(task['id'])
        assert result.get('delivery') and result['ledger']['used']['model_calls'] == 0
        assert [name for name, _ in calls] == ['report_query', 'get_limit_policy', 'basic_data_service', 'basic_data_service']
        assert calls[0][1] == request['parameters']
        saved = agent.archive.report(task['id'], result['version'])['content']['draft']
        assert {(fact['field'], fact['period']) for fact in saved['facts']} == {
            (field, day) for day in ('20260630', '20260930') for field in (REVENUE, PROFIT, CASH)}
        assert not any('环比' in row['label'] or '同比' in row['label'] for row in saved['calculations'])
        after = session.tools(task['id'], scope='acquisition')
        assert not after.get('stated_financial_requests')
        assert after['acquisition_coverage']['recent_financial_disclosures']['status'] == 'located'
    finally:
        agent.close_runtime()
