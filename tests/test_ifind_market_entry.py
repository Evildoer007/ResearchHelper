"""Direct market Q&A through the shared App/Skill acquisition and export path."""
from collections import Counter
from copy import deepcopy
import json
import socket
from urllib.error import HTTPError
from unittest.mock import patch

import pytest

from core.session import Session
from researchhelper.contracts import ContractError
from researchhelper.draft_sources import observations, stated_window_requests
from researchhelper.draft_workflow import direct_readout
from researchhelper.evidence import validate_source_request
from researchhelper.intraday_quotes import MINUTE, REALTIME, question_request
from researchhelper.market_calendar import FUNCTION
from researchhelper.settings import DataSettings
from tests.market_observation_fixtures import simulated_ifind_response


CODE = '600519.SH'
DAYS = ['2026-10-20', '2026-10-21', '2026-10-22']
TIMES = ['2026-10-20 09:30', '2026-10-20 09:31', '2026-10-20 09:35']
DAILY = 'cmd_history_quotation'


@pytest.mark.parametrize('first_failure,settings_change,expects_quote', [
    (401, 'replace_access', True),
    (401, 'save_same_access', False),
    (403, 'replace_access', False),
    ('unknown', 'replace_access', False),
    ('refresh_401', 'replace_refresh', True),
    ('refresh_401', 'replace_unused_access', False),
    (401, 'exhausted_budget', False),
    ('local_missing', 'replace_access', True),
])
def test_explicit_resume_uses_corrected_ifind_credentials(tmp_path, first_failure, settings_change, expects_quote):
    setup = Session(tmp_path)
    store = setup.archive.root
    setup.agent.close_runtime()
    settings = DataSettings(store)
    access = 'fixture-original-access'
    refresh = 'fixture-original-refresh'
    refresh_failed = first_failure == 'refresh_401'
    local_missing = first_failure == 'local_missing'
    old = {} if local_missing else {'access_token': access}
    if refresh_failed:
        old['refresh_token'] = refresh
    settings.save({'ifind': old})
    first = Session(tmp_path, allow_network=True)
    limits = {'data_requests': 1} if settings_change == 'exhausted_budget' else None
    task = first.create(f'查询{CODE}在{DAYS[0]}的收盘价，仅用iFinD。', limits=limits)
    ident = task['id']
    attempts = []

    def reject(task, request, timeout, event):
        attempts.append(event['operation'])
        first.cancel(ident)
        if first_failure == 'unknown':
            event.update(status='传输结果未知', network_request_started=True)
            raise ContractError('测试传输结果未知')
        raise HTTPError(request.full_url, 401 if refresh_failed else first_failure, 'fixture', {}, None)

    checkpoint = first.agent._save_model_checkpoint

    def interrupt_before_dispatch(task):
        checkpoint(task)
        if local_missing and any(attempt.get('failure_code') == 'ifind_credentials_unavailable'
                                 for attempt in task.get('source_attempts', {}).values()):
            first.cancel(ident)

    with (patch.object(first.agent.collector, '_http_json', side_effect=reject),
          patch.object(first.agent, '_save_model_checkpoint', side_effect=interrupt_before_dispatch)):
        first.draft(ident)
    original = first.status(ident)
    first.agent.close_runtime()
    assert original['status'] == '已取消'
    prior_requests = 0 if local_missing else 1
    assert original['ledger']['used']['data_requests'] == prior_requests
    first_operation = 'get_access_token' if refresh_failed else DAILY
    assert attempts == ([] if local_missing else [first_operation])
    credentials = ({'refresh_token': 'fixture-replacement-refresh'} if settings_change == 'replace_refresh'
                   else {'access_token': access if settings_change == 'save_same_access' else 'fixture-replacement-access'})
    settings.save({'ifind': credentials})
    fresh = Session(tmp_path, allow_network=True)
    replayed = []

    def respond(task, request, timeout, event):
        replayed.append(event['operation'])
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        if event['operation'] == 'get_access_token':
            assert request.get_header('Refresh_token') == credentials['refresh_token']
            return {'errorcode': 0, 'data': {'access_token': 'fixture-current-access'}}
        assert request.get_header('Access_token') == ('fixture-current-access' if refresh_failed else credentials['access_token'])
        if event['operation'] == 'get_trade_dates':
            return {'errorcode': 0, 'tables': {'time': [DAYS[0]]}}
        assert event['operation'] == DAILY
        return {'errorcode': 0, 'tables': [{'thscode': CODE, 'time': [DAYS[0]], 'table': {'close': [1234.56]}}]}

    with patch.object(fresh.agent.collector, '_http_json', side_effect=respond):
        recovered = fresh.resume(ident)
    assert recovered['version'] == original['version'] == 1
    assert recovered['batch'] == original['batch'] + 1
    assert recovered['cutoff'] == original['cutoff']
    assert recovered['ledger']['used']['model_calls'] == 0
    assert recovered['ledger']['dispatches'][:prior_requests] == original['ledger']['dispatches']
    assert recovered['ledger']['used']['data_requests'] == prior_requests + len(replayed)
    if expects_quote:
        assert replayed == (['get_access_token'] if refresh_failed else []) + [DAILY, 'get_trade_dates']
        assert recovered['delivery']
        assert [row['raw_value'] for row in recovered['draft_report']['facts']] == [1234.56]
        reason = '配置iFinD凭据后恢复' if local_missing else '更换iFinD凭据后恢复'
        assert any(reason in row['recovery_reason'] for row in recovered['source_attempts'].values())
        for profile in ('standard', 'detailed'):
            assert '1,234.56' in fresh.export(ident, profile=profile).read_text()
    else:
        assert not replayed
        assert not recovered['source_records']
    assert 'fixture-' not in json.dumps(recovered, ensure_ascii=False)
    fresh.agent.close_runtime()


@pytest.fixture
def session(tmp_path):
    value = Session(tmp_path, allow_network=True, source_credentials={})
    try:
        yield value
    finally:
        value.agent.close_runtime()


def create(session, question):
    task = session.create(question, research_mode='current')
    task['synthetic'] = True
    session.archive.save(task)
    return task


@pytest.mark.parametrize('price_fields, expected_fields', [
    ('日线量价', 'close,volume'),
    ('股价、成交量和成交额', 'close,volume,amount'),
])
def test_one_question_reaches_both_report_profiles_without_external_access(tmp_path, monkeypatch, price_fields, expected_fields):
    """Exercise the shared request planner, directory, fixed fields, benchmark, PE and export."""
    from datetime import date
    from lxml import html
    from researchhelper.draft_analysis import STOCK_BENCHMARK_SPREAD, VALUATION_POSITION
    from researchhelper.mainland_schedule import scheduled_sessions
    from researchhelper.market_series import PE_TTM_INDICATOR
    from tests.test_recent_financial_periods import H1, Q3, QUESTION, financial_payload, retained_inputs

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-01T12:00:00+00:00')
    monkeypatch.setattr(socket.socket, 'connect', lambda *args: pytest.fail('external connection'))
    session = Session(tmp_path, allow_network=True, source_credentials={'ifind': {'access_token': 'fixture'}})
    calls = []

    def respond(task, request, timeout, event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        op = event['operation']
        params = json.loads(request.data) if request.data else {}
        calls.append((op, params))
        if op == 'get_limit_policy':
            return retained_inputs()[0]['get_limit_policy']['snapshot']
        if op == 'report_query':
            return dict(errorcode=0, tables=[Q3, H1])
        if op == 'basic_data_service':
            return financial_payload(params)
        days = [day.isoformat() for day in scheduled_sessions(
            task, date.fromisoformat(params['startdate']), date.fromisoformat(params['enddate']))]
        if op == 'get_trade_dates':
            return dict(errorcode=0, tables=dict(time=days))
        code = params['codes']
        if op == 'date_sequence':
            echoes = [dict(name=k, value=v) for k,v in dict(THSCODE='', FTRADEDATE='', TTMBD='100', FDIR='').items()]
            return dict(errorcode=0, inputParams=dict(params=[dict(function=PE_TTM_INDICATOR, params=echoes)]),
                        tables=[dict(thscode=code, time=days, table={PE_TTM_INDICATOR: [20+i%8 for i in range(len(days))]})])
        assert op == DAILY and code in ('603855.SH', '000300.SH')
        base = 500 if code == '603855.SH' else 3500
        values = {field: [base+i for i in range(len(days))] for field in params['indicators'].split(',')}
        return dict(errorcode=0, tables=[dict(thscode=code, time=days, table=values)])

    monkeypatch.setattr(session.agent.collector, '_http_json', respond)
    try:
        task = create(session, QUESTION.replace('日线量价', price_fields)+'只用iFinD。')
        tools = session.tools(task['id'], scope='acquisition')
        assert [r['operation'] for r in tools['stated_financial_requests']] == ['report_query']
        assert not calls
        result = session.agent.start(task['id'])
        assert result['delivery'] and not result['ledger']['used']['model_calls']
        assert Counter(name for name, _ in calls) == dict(report_query=1, get_limit_policy=1, basic_data_service=2,
            get_trade_dates=1, cmd_history_quotation=2, date_sequence=2)
        assert {p['codes'] for op,p in calls if op == 'date_sequence'} == {'603855.SH'}
        assert {p['codes']:p['indicators'] for op,p in calls if op == DAILY} == {
            '603855.SH': expected_fields, '000300.SH': 'close'}
        draft = result['draft_report']
        assert len(draft['logics']) == 2 and '经营现金' in draft['logics'][1]['analysis']
        by_kind = {row.get('comparison_kind'): row for row in draft['calculations']}
        spread, position = by_kind[STOCK_BENCHMARK_SPREAD], by_kind[VALUATION_POSITION]
        assert len(spread['data_refs']) == 4 and len(position['data_refs']) == 13
        assert spread['window_start'] == '2026-07-30' and spread['window_end'] == '2026-10-30'
        for profile in ('standard', 'detailed'):
            doc = html.fromstring(session.export(task['id'], profile=profile).read_bytes().decode())
            refs = doc.xpath('//main//a/@data-calculation-ref')
            assert spread['id'] in refs and position['id'] in refs
            assert doc.xpath('//main//section[@id="logic-2"]/following::section[@id="risk"]')
        assert len(calls) == 9
    finally:
        session.agent.close_runtime()


@pytest.mark.parametrize('entry', ['app', 'skill', 'missing_day', 'missing_unit'])
def test_stock_panel_sessions_and_readout_replay(session, entry):
    from lxml import html
    from researchhelper.draft_readout import verified_stock_panel_answer
    from researchhelper.market_series import STOCK_MULTIPLE_PARAMETERS, PB_MRQ_INDICATOR, PE_TTM_INDICATOR

    fields = [PE_TTM_INDICATOR, PB_MRQ_INDICATOR]
    calls = []

    def transport(task, source, operation, params, credentials):
        assert (source, operation) == ('ifind', 'date_sequence')
        calls.append(params)
        echo = [dict(function=field, params=[dict(name=k, value=v)
                for k, v in STOCK_MULTIPLE_PARAMETERS[field].items()]) for field in fields]
        days = DAYS[:-1] if entry == 'missing_day' else DAYS
        table = {fields[0]: [23.04, 22.32, 21.425][:len(days)], fields[1]: [3.21, 3.27, 3.08][:len(days)]}
        payload = dict(errorcode=0, tables=[dict(thscode=CODE, time=days, table=table)])
        if entry != 'missing_unit':
            payload['inputParams'] = dict(params=echo)
        return simulated_ifind_response(task, operation, params, payload)

    with (patch('researchhelper.engine.now', return_value='2026-10-22T12:00:00+00:00'),
          patch.object(socket.socket, 'connect', side_effect=AssertionError('Offline only')),
          patch.object(session.agent.collector, 'external', transport)):
        task = create(session, f'查询{CODE}近3个交易日PE(TTM)和PB(MRQ)，生成报告。')
        tools = session.tools(task['id'], scope='acquisition')
        assert tools['direct_report'] == 'draft(task_id)'
        done = session.agent.start(task['id']) if entry == 'app' else session.draft(task['id'])
        assert calls == [r['parameters'] for r in tools['stated_window_requests']]
        params, = calls
        assert [value['indicator'] for value in params['indipara']] == fields
        assert (params['startdate'], params['enddate']) == (DAYS[0], DAYS[-1])
        assert done['delivery'] and done['ledger']['used']['model_calls'] == 0
        assert done['status'] == ('已完成' if entry in ('app', 'skill') else '部分完成')
        draft = done['draft_report']
        assert ('21.43' in draft['conclusion']) == (entry != 'missing_day')
        assert ('倍' in draft['conclusion']) == (entry != 'missing_unit')
        assert not verified_stock_panel_answer(done, dict(draft, conclusion='错引'))
        if entry in ('app', 'skill'):
            answer = verified_stock_panel_answer(done, draft)
            assert answer == done['questions'][0]['stock_panel_answer']
            assert len(answer['data_refs']) == 6 and not answer['financial_approval']
        for profile in ('standard', 'detailed'):
            doc = html.fromstring(session.export(task['id'], profile=profile).read_text())
            assert len(set(doc.xpath('//main//a/@data-observation-id'))) >= 4
            assert 'PE(TTM)' in doc.text_content() and 'PB(MRQ)' in doc.text_content()


def test_named_fields_reuse_only_matching_periods_and_parameters(session, monkeypatch):
    from researchhelper.market_series import (PE_TTM_INDICATOR, PB_MRQ_INDICATOR, stock_panel_requests,
                                              stock_panel_scope, validate_series_request)
    from tests.test_market_calendar_coverage import append_calendar_fixture_record

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T13:36:00+00:00')
    task = create(session, f'研究{CODE}近3个月量价、同期沪深300表现、过去一年PE(TTM)、PB(MRQ)、股息率(TTM)、总市值与换手率，给出策略逻辑。')
    assert direct_readout(task) is None
    assert direct_readout(task, policy_without_model=True)[0] == 'research_inputs'
    scope = stock_panel_scope(task)
    assert scope['fields'] == [PE_TTM_INDICATOR, PB_MRQ_INDICATOR, 'ths_dividend_yield_ttm_ex_sd_stock',
                               'ths_market_value_stock', 'ths_turnover_ratio_stock']
    recent, older = stock_panel_requests(task, scope)
    assert [validate_series_request(task, req['operation'], req['parameters']) for req in (recent, older)] == [
        ['2026-05-26', '2026-11-24'], ['2025-11-24', '2026-05-25']]
    params = deepcopy(recent['parameters'])
    params['indipara'] = params['indipara'][:1]
    payload = dict(errorcode=0, tables=[dict(thscode=CODE, time=['2026-11-24'], table={PE_TTM_INDICATOR: [14.2]})])
    record = append_calendar_fixture_record(task, 'date_sequence', params, payload)
    rest, previous = stock_panel_requests(task, scope)
    assert previous == older
    assert rest['parameters']['indipara'] == recent['parameters']['indipara'][1:]
    assert not stock_panel_requests(task, dict(scope, code='601318.SH'))
    record['question_ids'] = ['wrong_question']
    assert stock_panel_requests(task, scope) == [recent, older]
    task['ledger']['limits']['data_requests'] = task['ledger']['used']['data_requests'] + 1
    only, = stock_panel_requests(task, scope)
    assert only['parameters']['startdate'] == '2025-11-25'
    task['ledger']['used']['data_requests'] += 1
    assert not stock_panel_requests(task, scope)


@pytest.mark.parametrize('text', [
    '查询600519.SH过去一年静态市盈率和PB', '查询600519.SH最新市净率(预测)',
    '查询600519.SH和601318.SH近一年市净率和股息率', '查询510300.SH近一年市净率',
    '查询600519.SH过去一年市净率，限用本地数据，不联网', '研究600519.SH，别查过去一年市净率',
    '查询600519.SH过去一年市净率、近三个月总股本', '回到2025年查询600519.SH过去一年市净率',
    '查600519.SH，研究沪深300过去一年市净率与股息率', '引用“600519.SH近一年PE和PB”',
    '查600519.SH过去一年市净率或市盈率', '查600519.SH过去一年市盈率和市净率，数据仅限财报',
    '研究600519.SH最新PE(TTM)与PB(MRQ)，给出策略逻辑',
])
def test_no_guessing_issuer_period_or_metric_basis(session, text):
    from researchhelper.market_series import stock_panel_scope

    assert stock_panel_scope(create(session, text)) is None


def test_latest_extra_fields_respect_legacy_scope_and_explicit_exclusions(session):
    from researchhelper.market_series import DRAFT_SERIES_WINDOW_POLICY, stock_panel_scope

    task = create(session, f'查询{CODE}最新市盈率、市净率、总股本和换手率，不查市盈率。')
    assert stock_panel_scope(task)['fields'] == ['ths_pb_mrq_stock', 'ths_total_shares_stock', 'ths_turnover_ratio_stock']
    assert not stock_panel_scope(dict(task, **{DRAFT_SERIES_WINDOW_POLICY: 1}))


@pytest.mark.parametrize('mode', ['app', 'skill', 'missing_close', 'exchange', 'drivers', 'missing_initial_pe', 'missing_basis'])
def test_joint_quote_and_valuation_replay(tmp_path, monkeypatch, mode):
    from lxml import html
    from researchhelper.draft_analysis import VALUATION_ATTRIBUTION
    from researchhelper.mainland_quotes import STOCK_DAILY, parse_daily_snapshot
    from researchhelper.market_series import PB_MRQ_INDICATOR, PE_TTM_INDICATOR, STOCK_MULTIPLE_PARAMETERS

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-10-22T12:00:00+00:00')
    monkeypatch.setattr(socket.socket, 'connect', lambda *args: pytest.fail('unexpected external connection'))
    session = Session(tmp_path, allow_network=True, source_credentials={'ifind': {'access_token': 'fixture'}})
    calls = []
    analysis = mode in ('drivers', 'missing_initial_pe', 'missing_basis')
    external = session.agent.collector.external

    def exchange(task, operation, code, started, timeout, event, **options):
        assert mode == 'exchange' and operation == STOCK_DAILY and code == CODE
        calls.append(operation)
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        rows = [[DAYS[-1].replace('-', ''), '110', '100000']]
        return parse_daily_snapshot(operation, code, json.dumps(dict(code=CODE[:6], kline=rows)).encode())

    def transport(task, source, operation, params, credentials):
        if source == 'official':
            return external(task, source, operation, params, credentials)
        assert source == 'ifind'
        assert [params['startdate'], params['enddate']] == [DAYS[0], DAYS[-1]]
        calls.append(operation)
        if operation == 'get_trade_dates':
            return simulated_ifind_response(task, operation, params, dict(errorcode=0, tables=dict(time=DAYS)))
        assert params['codes'] == CODE
        data = {}
        if operation == DAILY:
            assert params['indicators'] == 'close'
            days = DAYS[:-1] if mode in ('missing_close', 'exchange') else DAYS
            table = dict(close=[100, 103, 110][:len(days)])
        else:
            assert operation == 'date_sequence'
            days = DAYS[1:] if mode == 'missing_initial_pe' else DAYS
            table = {PE_TTM_INDICATOR: [10, 10.4, 11.00001][-len(days):]}
            if not analysis:
                table[PB_MRQ_INDICATOR] = [1.1, 1.2, 1.3]
            assert [item['indicator'] for item in params['indipara']] == list(table)
            if mode != 'missing_basis':
                data['inputParams'] = dict(params=[dict(function=field, params=[dict(name=k, value=v)
                    for k, v in STOCK_MULTIPLE_PARAMETERS[field].items()]) for field in table])
        data.update(errorcode=0, tables=[dict(thscode=CODE, time=days, table=table)])
        return simulated_ifind_response(task, operation, params, data)

    monkeypatch.setattr('researchhelper.source_transport.official_stock_trading', exchange)
    monkeypatch.setattr(session.agent.collector, 'external', transport)
    try:
        fields = 'PE(TTM)、PB(MRQ)和收盘价' if mode == 'skill' else '收盘价、PE(TTM)和PB(MRQ)'
        question = (f'研究{CODE}近3个交易日股价和PE(TTM)，判断上涨靠盈利还是估值，给两条策略逻辑。'
                    if analysis else f'核对{CODE}近三个交易日{fields}，生成报告。')
        task = create(session, question + ('仅用iFinD。' if mode == 'missing_close' else ''))
        tools = session.tools(task['id'], scope='acquisition')
        assert [request['operation'] for request in tools['stated_window_requests']] == [DAILY, 'date_sequence']
        assert ('direct_report' in tools) != analysis
        result = session.draft(task['id']) if mode == 'skill' else session.agent.start(task['id'])
        assert calls == ['get_trade_dates', DAILY] + ([STOCK_DAILY] if mode == 'exchange' else []) + ['date_sequence']
        assert not result['ledger']['used']['model_calls']
        assert result['status'] == ('已完成' if mode in ('app', 'skill', 'exchange') else '部分完成')
        draft = result['draft_report']
        effects = [item for item in draft['calculations'] if item.get('comparison_kind') == VALUATION_ATTRIBUTION]
        assert len(effects) == (2 if mode == 'drivers' else 0)
        if mode in ('app', 'skill'):
            assert len(result['questions'][0]['stock_panel_answer']['data_refs']) == 9
        if mode == 'drivers':
            assert '估值扩张主导股价上涨' in draft['conclusion'] and '基本持平' in draft['conclusion']
            assert '盈利回落' not in draft['conclusion']
            assert len(draft['logics']) == 1
            assert all(row['window_start'] == DAYS[0] and row['window_end'] == DAYS[-1] for row in effects)
        for profile in ('standard', 'detailed'):
            doc = html.fromstring(session.export(task['id'], profile=profile).read_text())
            if mode == 'drivers':
                assert effects[0]['id'] in doc.xpath('//main//a/@data-calculation-ref')
                assert len(set(doc.xpath('//main//a/@data-observation-id'))) >= 4
            if mode in ('app', 'skill'):
                assert len(set(doc.xpath('//main//a/@data-observation-id'))) >= 6
    finally:
        session.agent.close_runtime()


@pytest.mark.parametrize('mode', ['activity', 'driver', 'combined', 'missing', 'literal',
                                  'above', 'below', 'single', 'partial_volume', 'price_driver', 'brief', 'named_brief',
                                  'range', 'forecast', 'missing_history', 'additional_scope', 'short_count',
                                  'plain_name', 'plain_code', 'plain_months', 'report_phrase', 'plain_board',
                                  'plain_display', 'plain_number', 'plain_pair'])
def test_activity_is_bound_to_daily_observations_and_survives_export(tmp_path, monkeypatch, mode):
    from datetime import date
    from lxml import html
    from researchhelper.draft_analysis import STOCK_ACTIVITY, analyze
    from researchhelper.draft_visuals import _calculation_dependencies
    from researchhelper.drafts import compose
    from researchhelper.mainland_schedule import scheduled_sessions
    from researchhelper.market_calendar import STOCK_ACTIVITY_POLICY
    from researchhelper.market_series import PE_TTM_INDICATOR, STOCK_MULTIPLE_PARAMETERS

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T12:00:00+00:00')
    monkeypatch.setattr(socket.socket, 'connect', lambda *args: pytest.fail('unexpected network request'))
    session = Session(tmp_path, allow_network=True, source_credentials={'ifind': {'access_token': 'fixture'}})
    calls = []
    driver = mode in ('driver', 'combined', 'price_driver')
    chat = dict(plain_name='帮我看一下贵州茅台最近的行情',
                plain_number='看看600519近期行情',
                plain_pair='帮我分析下贵州茅台（600519）近期走势，做成研报。',
                plain_display=f'帮我分析下贵州茅台（{CODE}）最近的行情，生成研报。',
                plain_board='请帮我分析下贵州茅台A股近期的股价走势，给出两条策略逻辑并生成报告。',
                plain_code=f'我想知道{CODE}近期的走势如何？',
                plain_months='分析一下贵州茅台近三个月的走势，写份研究报告',
                report_phrase='请帮我分析一下贵州茅台近期行情，给出两条策略逻辑并生成一份报告。')
    named = mode in ('named_brief', 'plain_name', 'plain_months', 'report_phrase', 'plain_board', 'plain_pair')
    briefs = ('brief', 'named_brief', 'range', 'forecast', 'missing_history', 'additional_scope', 'short_count', *chat)
    outside = mode in ('above', 'below', 'single', 'partial_volume', 'price_driver', *briefs)

    def transport(task, source, op, params, credentials):
        assert source == 'ifind'
        calls.append(op)
        if op == 'get_thscode':
            if mode == 'plain_number':
                assert params['seccode'] == '600519' and params['functionpara']['isexact'] == '1'
                return _number_lookup(task, params, [CODE])
            assert named and params['secname'] == '贵州茅台'
            return _stock_lookup(task, op, params, CODE)
        days = [d.isoformat() for d in scheduled_sessions(
            task, date.fromisoformat(params['startdate']), date.fromisoformat(params['enddate']))]
        if op == 'get_trade_dates':
            return simulated_ifind_response(task, op, params, dict(errorcode=0, tables=dict(time=days)))
        assert params['codes'] == CODE
        data = {}
        if op == DAILY:
            close = [100] * (len(days)-5) + [101, 102, 104, 105, 110]
            if outside:
                close[-40:-20] = [99, 100] * 10
                close[-20:] = ([99] + [98] * 14 + [97, 96, 95, 94, 90] if mode == 'below'
                               else [100] + [101] * 14 + [102, 103, 104, 105, 110])
            volume = [1000] * (len(days)-5) + [1000, 1500, 1500, 1500, 2000]
            if mode == 'range':
                close[-40:-20] = [98, 108] * 10
                close[-20:] = [109, 98, 108] + [101] * 12 + [100, 101, 103, 104, 105]
            table = dict(close=close, volume=volume)
            if not driver:
                table['amount'] = [p*v for p,v in zip(close, volume, strict=True)]
            assert set(params['indicators'].split(',')) == table.keys()
            if mode in ('missing', 'partial_volume'):
                volume[-2] = None
            if mode == 'missing_history':
                volume[1] = None
        else:
            assert driver and op == 'date_sequence'
            table = {PE_TTM_INDICATOR: [10] * (len(days)-1) + [11]}
            data['inputParams'] = dict(params=[dict(function=PE_TTM_INDICATOR, params=[dict(name=k, value=v)
                for k, v in STOCK_MULTIPLE_PARAMETERS[PE_TTM_INDICATOR].items()])])
        data.update(errorcode=0, tables=[dict(thscode=CODE, time=days, table=table)])
        return simulated_ifind_response(task, op, params, data)

    monkeypatch.setattr(session.agent.collector, 'external', transport)
    try:
        fields = '股价、成交量和PE(TTM)' if driver else '股价、成交量和成交额'
        count = 3 if outside else 2 if mode == 'driver' else 1
        q = (f'核对{CODE}近3个月的{fields}，生成报告。' if mode == 'literal' else
             f'研究{CODE}近3个月的{fields}，判断近期行情是否有成交支撑，给出{count}条策略逻辑。')
        if mode == 'single':
            q = q.replace('给出3条', '要求一条')
        if mode in briefs:
            security = '贵州茅台' if mode == 'named_brief' else CODE
            q = f'看看{security}最近行情，有什么机会？给我两条策略逻辑。'
            if mode == 'forecast':
                q += '能否预测目标价？'
            elif mode == 'additional_scope':
                q += '再分析管理层变化。'
            elif mode == 'short_count':
                q = q.replace('两条', '三条')
        task = create(session, chat.get(mode, q))
        if mode.startswith('plain_'):
            assert direct_readout(task)[0] == 'research_inputs'
            monkeypatch.setattr(session.agent, 'model', object())
        result = session.draft(task['id']) if mode in ('combined', 'named_brief') else session.agent.start(task['id'])
        assert result['delivery'] and not result['ledger']['used']['model_calls']
        lookup = ['get_thscode'] if named or mode == 'plain_number' else []
        assert calls == lookup + ['get_trade_dates', DAILY] + (['date_sequence'] if driver else [])
        report = result['draft_report']
        changes = {c['component']: c for c in report['calculations'] if c.get('comparison_kind') == STOCK_ACTIVITY}
        if mode in briefs:
            _check_conditional_report(session, result, mode)
            if mode not in ('brief', 'named_brief', *chat):
                return
            review = report['daily_quote_review']
            assert not review['literal']
            if mode == 'plain_months':
                assert not review.get('default_period')
            else:
                assert review['default_period'] == '近3个月'
            assert len(report['logics']) == 2 and len(review['fields']) == 3
            if mode == 'plain_display':
                assert CODE in report['title'] and '贵州茅台' not in report['title']
                assert 'market_name_replay' not in compose(result)
            assert all(f['observed'] == f['expected'] == 61 for f in review['fields'])
            for profile in ('standard', 'detailed'):
                doc = html.fromstring(session.export(task['id'], profile=profile).read_text())
                assert len(doc.xpath('//main//section[starts-with(@id,"logic-")]//figure')) == 2
                assert '默认回看' not in doc.xpath('//main')[0].text_content()
            if named or mode == 'plain_number':
                from researchhelper.evidence import declared_security_codes
                assert not declared_security_codes(result)
                content = compose(result)
                if mode == 'plain_number':
                    assert content['title'].startswith(CODE) and '600519（' not in content['title']
                else:
                    assert '贵州茅台' in content['title']
                bound = {v['id'] for v in changes.values()}
                assert bound and bound.issubset(_calculation_dependencies(content))
                proof = content['market_name_replay']
                proof['settings']['identity_candidate_lookup_version'] = 1
                assert not bound.intersection(_calculation_dependencies(content))
            return
        if outside:
            _check_price_thesis(session, result, mode, changes)
            return
        if mode in ('missing', 'literal'):
            assert not changes and '股价走强得到成交配合' not in report['conclusion']
            if mode == 'missing':
                for profile in ('standard', 'detailed'):
                    doc = html.fromstring(session.export(task['id'], profile=profile).read_text())
                    assert '其他相关读数' not in doc.xpath('//main')[0].text_content()
                    assert not doc.xpath('//main//section[starts-with(@id,"logic-") and count(*)=1]')
            return
        assert changes['close']['value'] == 10 and changes['volume']['value'] == 50
        assert len(changes['volume']['data_refs']) == 25
        assert len(report['logics']) == count
        assert '股价走强得到成交配合' in report['conclusion']
        if mode != 'combined':
            assert report['logics'][-1]['title'] == '上涨伴随成交放大'
            assert report['logics'][-1]['title'] not in report['conclusion']
        if driver:
            assert '估值扩张' in report['conclusion']
        else:
            assert changes['amount']['value'] == pytest.approx(57.5)
        for profile in ('standard', 'detailed'):
            doc = html.fromstring(session.export(task['id'], profile=profile).read_text())
            links = set(doc.xpath('//main//a/@data-calculation-ref'))
            assert all(c['id'] in links for c in changes.values())
            assert '其他相关读数' not in doc.xpath('//main')[0].text_content()
            assert doc.xpath('//main//section[@id="risk" and not(following-sibling::section)]')
        if mode == 'activity':
            from researchhelper.draft_visuals import logic_figure_plan
            facts = report['facts']
            frozen = compose(result)
            target = changes['volume']['id']
            assert target in _calculation_dependencies(frozen)
            for profile in ('standard', 'detailed'):
                chart, = [fig for fig in logic_figure_plan(frozen, report_profile=profile)
                          if fig.get('kind') == 'stock_activity']
                assert chart['field'] == 'volume' and chart['calculation_refs'] == [target]
                assert chart['data']['highlightFrom'] == 20
                assert chart['data']['series'][0]['values'][-5:] == [1, 1.5, 1.5, 1.5, 2]
                assert len(chart['point_refs'][-1]) == 21
            next(c for c in frozen['draft']['calculations'] if c['id'] == target)['inputs']['prior'][0] *= 2
            assert target not in _calculation_dependencies(frozen)
            for reason in ('basis', 'zero', 'duplicate', 'units', 'legacy'):
                rows = deepcopy(facts)
                item = next(r for r in rows if r['field'] == 'volume' and r['period'] == '2026-11-24')
                case = dict(result)
                if reason == 'duplicate':
                    rows.append(dict(item, id='Dx'))
                elif reason == 'legacy':
                    case.pop(STOCK_ACTIVITY_POLICY)
                elif reason == 'basis':
                    item['series_basis'] = 'different'
                elif reason == 'units':
                    item['unit'] = '手'
                else:
                    item['raw_value'] = item['value'] = 0
                assert not any(c.get('comparison_kind') == STOCK_ACTIVITY for c in analyze(case, rows)['results'])
    finally:
        session.agent.close_runtime()


def _check_conditional_report(session, result, mode):
    from lxml import html
    from researchhelper.draft_analysis import PRICE_OCCUPANCY
    from researchhelper.draft_visuals import _calculation_dependencies
    from researchhelper.drafts import compose
    from researchhelper.market_review import verified_market_study_answer

    question, = result['questions']
    draft = result['draft_report']
    if mode in ('forecast', 'missing_history', 'additional_scope', 'short_count'):
        assert result['status'] == '部分完成' and result['delivery']
        assert 'market_study_answer' not in question and not verified_market_study_answer(result, draft)
        assert question['status'] != '已回答'
        return
    proof = question['market_study_answer']
    assert result['status'] == '已完成' and question['status'] == '已回答'
    assert draft['status'] == '待验证' and not proof['financial_approval'] and not proof['forecast_verified']
    assert proof['scope'] == 'conditional_market_study' and proof == verified_market_study_answer(result, draft)
    assert proof['signal'] == ('inside' if mode == 'range' else 'above')
    assert proof['calculation_refs'] and set(proof['calculation_refs']) <= _calculation_dependencies(compose(result)).keys()
    if mode == 'range':
        item, = [c for c in draft['calculations'] if c['method'] == PRICE_OCCUPANCY]
        assert item['value'] == 19 and len(item['data_refs']) == 40
        assert '区间内' in draft['conclusion'] and '尚未形成方向性突破' in draft['conclusion']
        for profile in ('standard', 'detailed'):
            page = html.fromstring(session.export(result['id'], profile=profile).read_text())
            assert item['id'] in page.xpath('//main//a/@data-calculation-ref')
            assert len(page.xpath('//main//section[starts-with(@id,"logic-")][.//figure]')) == 2
            assert page.xpath('//main//section[@id="risk" and not(following-sibling::section)]')
            assert '待验证' not in page.xpath('//main')[0].text_content()
    if mode != 'brief':
        return
    from researchhelper.market_review import _daily_panel, _recheck_signals
    from researchhelper.market_calendar import stock_activity_scope
    panel = _daily_panel(draft['daily_quote_review'], stock_activity_scope(result), draft['facts'])
    replay = deepcopy(draft['calculations'])
    move, = [c for c in replay if c['id'] in proof['calculation_refs'] and not c.get('comparison_kind')]
    move['exact'] = '123.456'
    assert _recheck_signals(panel, draft['logics'], replay) is None
    for damage in ('calculation', 'quote', 'risks', 'evidence', 'text', 'scope', 'calendar', 'source', 'unit', 'legacy'):
        task = deepcopy(result)
        changed = task['draft_report']
        if damage == 'calculation':
            changed['calculations'][-1]['value'] -= 1
        elif damage == 'quote':
            changed['facts'][0]['raw_value'] = '0.12'
        elif damage == 'risks':
            changed['risks'].pop()
        elif damage == 'text':
            changed['logics'][0]['analysis'] += '目标价翻倍。'
        elif damage == 'evidence':
            changed['logics'][1]['calculation_refs'].pop()
        elif damage == 'scope':
            task['questions'][0]['method_needs'] = ['unfilled']
        elif damage == 'calendar':
            task['source_records'][0]['snapshot']['tables']['time'].pop()
        elif damage == 'source':
            task['source_records'][1]['snapshot']['tables'][0]['table']['close'][-1] += 1
        elif damage == 'unit':
            changed['daily_quote_review']['fields'][0]['unit_known'] = False
        else:
            task['stock_market_brief_version'] = 2
        assert not verified_market_study_answer(task, changed), damage



def _check_price_thesis(session, result, mode, changes):
    from lxml import html
    from researchhelper.draft_analysis import PRICE_PERSISTENCE, STOCK_ACTIVITY, analyze
    from researchhelper.draft_visuals import _calculation_dependencies, logic_figure_plan
    from researchhelper.drafts import compose
    from researchhelper.market_calendar import STOCK_ACTIVITY_POLICY

    report = result['draft_report']
    count, = [c for c in report['calculations'] if c['method'] == PRICE_PERSISTENCE]
    assert count['value'] == 19 and len(set(count['data_refs'])) == 40
    assert count['component'] == ('below' if mode == 'below' else 'above')
    threshold = '99元' if mode == 'below' else '100元'
    assert threshold in report['conclusion']
    assert bool(changes) == (mode != 'partial_volume')
    assert len(report['logics']) == {'single': 1, 'partial_volume': 1, 'price_driver': 3}.get(mode, 2)
    frozen = compose(result)
    assert count['id'] in _calculation_dependencies(frozen)
    for profile in ('standard', 'detailed'):
        doc = html.fromstring(session.export(result['id'], profile=profile).read_text())
        assert count['id'] in doc.xpath('//main//a/@data-calculation-ref')
        assert threshold in doc.get_element_by_id('summary').text_content()
        assert doc.xpath('//main//section[@id="risk" and not(following-sibling::section)]')
        for c in changes.values():
            assert c['id'] in doc.xpath('//main//a/@data-calculation-ref')
        if mode != 'price_driver':
            fields = [v.get('field') for v in logic_figure_plan(frozen, report_profile=profile)]
            assert fields.count('close') == 1
            assert fields.count('volume') == int(bool(changes))
    next(c for c in frozen['draft']['calculations'] if c['id'] == count['id'])['inputs']['prior'][0] *= 2
    assert count['id'] not in _calculation_dependencies(frozen)
    if mode != 'above':
        return
    for reason in ('legacy', 'missing', 'duplicate', 'unit', 'minority', 'reversal', 'opt_out'):
        case, rows = dict(result), deepcopy(report['facts'])
        by_id = {row['id']: row for row in rows}
        history = [by_id[ref] for ref in count['data_refs']]
        if reason == 'legacy':
            case[STOCK_ACTIVITY_POLICY] = 1
        elif reason == 'missing':
            rows.remove(history[0])
        elif reason == 'duplicate':
            rows.append(dict(history[0], id='Dx'))
        elif reason == 'unit':
            history[0]['unit'] = '美元'
        elif reason == 'opt_out':
            case['question'] += '不分析股价突破。'
            case['questions'] = [dict(q, question=case['question']) for q in case['questions']]
        else:
            for item in (history[-20:-10] if reason == 'minority' else history[-2:-1]):
                item['raw_value'] = item['value'] = 100
        methods = {c.get('comparison_kind') for c in analyze(case, rows)['results']}
        assert PRICE_PERSISTENCE not in methods, reason
        assert STOCK_ACTIVITY in methods, reason


def test_periods_are_shared_by_list_not_by_whole_question(session, monkeypatch):
    from researchhelper.market_series import (DRAFT_SERIES_WINDOW_POLICY, PE_TTM_INDICATOR, PB_MRQ_INDICATOR,
                                               stock_panel_scope)

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T13:36:00+00:00')
    task = create(session, f'研究{CODE}近3个月股价、成交量与换手率，再看近一年市盈率和市净率，给两条策略逻辑。')
    tools = session.tools(task['id'], scope='acquisition')
    requests = tools['stated_window_requests']
    assert len(requests) == 4
    quote = requests[0]['parameters']
    assert quote['indicators'] == 'close,volume' and quote['startdate'] == '2026-08-24'
    scopes = [(r['parameters']['startdate'], [item['indicator'] for item in r['parameters']['indipara']])
              for r in requests[1:]]
    assert ('2026-08-24', ['ths_turnover_ratio_stock']) in scopes
    assert {first for first, fields in scopes if fields == [PE_TTM_INDICATOR, PB_MRQ_INDICATOR]} == {
        '2025-11-24', '2026-05-26'}
    assert not stock_panel_scope(task)['literal']
    assert stock_panel_scope(dict(task, **{DRAFT_SERIES_WINDOW_POLICY: 2}))['fields'] == [
        PE_TTM_INDICATOR, PB_MRQ_INDICATOR]
    narrowed = create(session, f'查{CODE}近2个交易日收盘价、PE和PB，不查PE和PB。')
    quote, = session.tools(narrowed['id'], scope='acquisition')['stated_window_requests']
    assert quote['parameters']['indicators'] == 'close' and quote['parameters']['startdate'] == '2026-11-23'
    for wording in ('最新收盘价、PE(TTM)和PB(MRQ)', '最新收盘价和PE(TTM)'):
        latest = create(session, f'查询{CODE}{wording}。')
        tools = session.tools(latest['id'], scope='acquisition')
        assert not tools.get('stated_window_requests')
        assert len(tools['stated_latest_requests']) == (3 if 'PB' in wording else 2)


@pytest.mark.parametrize('mode', ['app', 'skill', 'incomplete', 'no_unit'])
def test_annual_history_sends_only_two_requests_and_replays_one_panel(session, mode):
    from lxml import html
    from researchhelper.draft_sources import acquisition_coverage
    from researchhelper.draft_visuals import logic_figure_plan
    from researchhelper.draft_workflow import _writing_messages
    from researchhelper.market_series import PE_TTM_INDICATOR

    dates = [f'2025-{m}-30' for m in (10, 11, 12)] + [f'2026-{m:02}-24' for m in range(1, 10)]
    cells = list(zip(dates, range(10, 22))) + [('2026-10-28', 15), ('2026-04-30', 16),
                                               ('2026-01-06', 42), ('2026-07-06', 43)]
    if mode == 'incomplete':
        cells.remove(('2026-03-24', 15))
    calls = []

    def transport(task, source, operation, params, credentials):
        assert (source, operation) == ('ifind', 'date_sequence')
        assert params['indipara'] == [dict(indicator=PE_TTM_INDICATOR, indiparams=['', '100'])]
        first, last = params['startdate'], params['enddate']
        calls.append((first, last))
        days, readings = zip(*(pair for pair in sorted(cells) if first <= pair[0] <= last))
        data = dict(thscode=CODE, time=list(days), table={PE_TTM_INDICATOR: list(readings)})
        payload = dict(errorcode=0, tables=[data])
        if mode != 'no_unit':
            arguments = dict(THSCODE='', FTRADEDATE='', TTMBD='100', FDIR='')
            echo = [dict(name=key, value=value) for key, value in arguments.items()]
            payload['inputParams'] = dict(params=[dict(function=PE_TTM_INDICATOR, params=echo)])
        return simulated_ifind_response(task, operation, params, payload)

    with (patch('researchhelper.engine.now', return_value='2026-10-29T12:00:00+00:00'),
          patch.object(socket.socket, 'connect', side_effect=AssertionError('No network')),
          patch.object(session.agent.collector, 'external', transport)):
        task = create(session, f'查询{CODE}过去一年滚动市盈率的历史分位。')
        tools = session.tools(task['id'], scope='acquisition')
        assert len(tools['stated_window_requests']) == 2 and tools['direct_report'] == 'draft(task_id)'
        if mode == 'app':
            done = session.agent.start(task['id'])
        else:
            done = session.draft(task['id'])
        assert calls == [('2026-04-30', '2026-10-29'), ('2025-10-29', '2026-04-29')]
        assert done['delivery'] and not done['ledger']['used']['model_calls']
        assert done['status'] == ('已完成' if mode in ('app', 'skill') else '部分完成')
        assert 'stated_window_requests' not in session.tools(task['id'], scope='acquisition')
        coverage = acquisition_coverage(done)['valuation_history']
        assert coverage['comparable_sample_available'] is (mode != 'incomplete')
        assert coverage['comparable_months'] == (11 if mode == 'incomplete' else 12)
        reports = [html.fromstring(session.export(task['id'], profile=profile).read_text())
                   for profile in ('standard', 'detailed')]
    for report in reports:
        text = report.xpath('//main')[0].text_content()
        assert '单位待核对' not in text and '现有资料不足以形成研究判断' not in text
        if mode == 'incomplete':
            assert '只有11个月' in text and not report.xpath('//main//a[@data-calculation-ref]')
    if mode == 'incomplete':
        return
    if mode in ('app', 'skill'):
        from researchhelper.draft_readout import verified_annual_valuation_answer

        answer = done['questions'][0]['annual_valuation_answer']
        assert answer == verified_annual_valuation_answer(done, done['draft_report'])
        assert not answer['financial_approval']
        altered = deepcopy(done['draft_report'])
        altered['calculations'][0]['display'] = '99'
        assert not verified_annual_valuation_answer(done, altered)
        assert not verified_annual_valuation_answer(done, dict(done['draft_report'], conclusion='错误结论'))
    messages = _writing_messages(done, observations(done))
    views = json.loads(messages[1]['content'])['data']['observations']
    refs = [row[0] for view in views for row in view['rows']]
    assert len(set(refs)) == len(refs) == 13
    content = session.archive.report(task['id'], 1)['content']
    chart, = logic_figure_plan(content)
    assert set(chart['data_refs']) == set(refs)
    for report in reports:
        link, = report.xpath('//main//a[@data-calculation-ref]')
        assert link.text == '50%' and set(link.get('data-calculation-inputs').split()) == set(refs)
        assert report.get_element_by_id(link.get('href')[1:]) is not None


@pytest.mark.parametrize('period', ['year', 'recent', 'previous'])
def test_valuation_supplement_reuses_only_requested_days_from_a_joint_query(session, period):
    from researchhelper.market_series import PB_MRQ_INDICATOR, PE_TTM_INDICATOR

    calls = []
    def transport(task, source, operation, params, credentials):
        assert (source, operation) == ('ifind', 'date_sequence')
        fields = [column['indicator'] for column in params['indipara']]
        calls.append((params['startdate'], params['enddate'], fields))
        data = dict(thscode=CODE, time=[params['enddate']], table={field: [15] for field in fields})
        return simulated_ifind_response(task, operation, params, dict(errorcode=0, tables=[data]))

    with (patch('researchhelper.engine.now', return_value='2026-10-29T12:00:00+00:00'),
          patch.object(socket.socket, 'connect', side_effect=AssertionError('No network')),
          patch.object(session.agent.collector, 'external', transport)):
        task = create(session, f'研究{CODE}近一年估值，分析行情机会。')
        recent, previous = session.tools(task['id'], scope='acquisition')['stated_window_requests']
        plan = deepcopy(previous if period == 'previous' else recent)
        plan['id'] = 'joint_history'
        plan['parameters']['indipara'].append(dict(indicator=PB_MRQ_INDICATOR, indiparams=['']))
        if period == 'year':
            plan['parameters']['startdate'] = previous['parameters']['startdate']
        done = session.draft(task['id'], data_requests=[plan], defer_delivery=True)
        assert not done['ledger']['used']['model_calls']
        assert 'stated_window_requests' not in session.tools(task['id'], scope='acquisition')
    both = [PE_TTM_INDICATOR, PB_MRQ_INDICATOR]
    newest, oldest = ('2026-04-30', '2026-10-29'), ('2025-10-29', '2026-04-29')
    first, second = (oldest, newest) if period == 'previous' else (newest, oldest)
    assert calls == [(*first, both), (*second, both if period == 'year' else [PE_TTM_INDICATOR])]
    assert len(done['draft_source_attempts']) == 2


@pytest.mark.parametrize('operation', [DAILY, REALTIME, MINUTE])
def test_direct_market_request_saves_both_reports(session, operation):
    questions = {
        DAILY: f'查询{CODE}在{DAYS[0]}至{DAYS[-1]}的收盘价、成交量、成交额。',
        REALTIME: f'查询{CODE}的最新报价。',
        MINUTE: f'查询{CODE}在2026年10月20日9:30至9:35的1分钟收盘价。',
    }
    task = create(session, questions[operation])
    calls = []

    def transport(task, source, selected, params, credentials):
        assert source == 'ifind'
        calls.append(selected)
        if selected == 'get_trade_dates':
            assert params['functionpara'] == FUNCTION
            snapshot = dict(errorcode=0, tables=dict(time=DAYS))
        else:
            assert selected == operation
            if selected == DAILY:
                assert params['indicators'] == 'close,volume,amount'
                times, columns = DAYS, dict(close=[1364, 1371, 1355], volume=[0, None, 93280])
            elif selected == REALTIME:
                assert params == {'codes': CODE, 'indicators': 'latest'}
                times, columns = [TIMES[0]+':52'], dict(latest=[1350.32])
            else:
                assert params['functionpara']['Fill'] == 'Original'
                assert params['starttime'] == TIMES[0]+':00' and params['endtime'] == TIMES[-1]+':00'
                times, columns = TIMES, dict(close=[1350.66, 1351, 1350.72])
            snapshot = dict(errorcode=0, tables=[dict(thscode=CODE, time=times, table=columns)])
        return simulated_ifind_response(task, selected, params, snapshot)

    with (patch.object(socket.socket, 'connect', side_effect=AssertionError('Offline only')),
          patch.object(session.agent.collector, 'external', transport)):
        done = session.draft(task['id'])
    assert calls == ([DAILY, 'get_trade_dates'] if operation == DAILY else [operation])
    assert done['delivery']
    assert done['ledger']['used']['model_calls'] == 0
    report = done['draft_report']
    rows = report['facts']
    if operation == DAILY:
        assert Counter(row['field'] for row in rows) == {'close': 3, 'volume': 3}
        assert [row['raw_value'] for row in rows if row['field'] == 'volume'] == [0, None, 93280]
        assert any('成交额' in gap for gap in report['readout_gaps'])
        assert [row['unit'] for row in rows if row['field'] == 'volume'] == ['原始单位待核对'] * 3
        assert not stated_window_requests(done)
    else:
        field = 'latest' if operation == REALTIME else 'minute_close'
        assert Counter(row['field'] for row in rows) == {field: 1 if operation == REALTIME else 3}
        assert all(row['locator']['field'] == ('close' if operation == MINUTE else 'latest') for row in rows)
        assert rows[0]['source_timestamp'] == (TIMES[0] if operation == MINUTE else TIMES[0]+':52')
        assert all('2026-10-20' in row['period'] for row in rows)
    for profile in ('standard', 'detailed'):
        rendered = session.export(task['id'], profile=profile).read_text()
        assert report['title'] in rendered
        assert '2026-10-20' in rendered
        if operation == DAILY:
            from lxml import html

            document = html.fromstring(rendered)
            links = document.xpath('//main//p//a[@data-observation-id]')
            refs = {(row['period'], row['field']): row['id'] for row in rows}
            assert [(a.text_content(), a.get('data-observation-id')) for a in links[:3]] == [
                ('1,364', refs[DAYS[0], 'close']), ('1,355', refs[DAYS[-1], 'close']),
                ('93,280', refs[DAYS[-1], 'volume'])]
            assert all(document.get_element_by_id(a.get('href')[1:], None) is not None for a in links[:3])
            assert '成交额' not in links[0].xpath('ancestor::p[1]')[0].text_content()


@pytest.mark.parametrize('case', ['raw', 'dated', 'missing', 'calendar', 'units', 'judgment'])
def test_daily_quote_coverage_never_approves_a_forecast(session, monkeypatch, case):
    from researchhelper.draft_readout import verified_daily_quote_answer
    from researchhelper.market_calendar import daily_quote_review

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-10-22T12:00:00+00:00')
    period = f'在{DAYS[0]}至{DAYS[-1]}的' if case == 'dated' else '近3个交易日'
    suffix = {'units': '', 'judgment': '，判断能否继续上涨'}.get(case, '原值')
    task = create(session, f'查询{CODE}{period}收盘价、成交量和成交额{suffix}。')
    calls = []

    def transport(task, source, operation, params, credentials):
        assert source == 'ifind'
        calls.append(operation)
        if operation == DAILY:
            assert params['indicators'] == 'close,volume,amount'
            columns = dict(close=[12, 14, 13], volume=[0, None if case == 'missing' else 3, 6],
                           amount=[0, 42, 78])
            tables = [dict(thscode=CODE, time=DAYS, table=columns)]
        else:
            assert operation == 'get_trade_dates'
            tables = dict(time=DAYS[::2] if case == 'calendar' else DAYS)
        return simulated_ifind_response(task, operation, params, dict(errorcode=0, tables=tables))

    with (patch.object(socket.socket, 'connect', side_effect=AssertionError('Offline only')),
          patch.object(session.agent.collector, 'external', transport)):
        saved = session.draft(task['id'])
    assert sorted(calls) == sorted([DAILY, 'get_trade_dates'])
    assert saved['delivery'] and not saved['ledger']['used']['model_calls']
    draft = saved['draft_report']
    review = draft['daily_quote_review']
    fields = {f['field']: f for f in review['fields']}
    assert fields['volume']['observed'] == (2 if case == 'missing' else 3)
    assert fields['volume']['missing_dates'] == ([DAYS[1]] if case == 'missing' else [])
    assert fields['amount']['expected'] == (None if case == 'calendar' else 3)
    assert not fields['amount']['unit_known']
    if case not in ('raw', 'dated'):
        assert saved['status'] == '部分完成'
        assert not verified_daily_quote_answer(saved, draft)
        assert 'daily_quote_answer' not in saved['questions'][0]
        return
    answer = saved['questions'][0]['daily_quote_answer']
    assert saved['status'] == '已完成' and answer['scope'] == 'raw'
    from lxml import html
    for profile in ('standard', 'detailed'):
        page = html.fromstring(session.export(saved['id'], profile=profile).read_text())
        for field in ('volume', 'amount'):
            section, = page.xpath('//main//section[starts-with(@id,"logic-")][h2[contains(.,$name)]]',
                                   name={'volume': '成交量', 'amount': '成交额'}[field])
            refs = section.xpath('.//p//a[@data-observation-id]/@data-observation-id')
            assert refs[:2] == fields[field]['data_refs'][::2]
            assert '按iFinD原值' in section.text_content()
            assert '原始单位待核对' not in section.text_content()
    assert not answer['financial_approval'] and len(answer['data_refs']) == 9
    assert verified_daily_quote_answer(saved, draft) == answer
    assert not verified_daily_quote_answer(saved, dict(draft, conclusion='换成了其他结论'))
    assert not verified_daily_quote_answer(saved, dict(draft, daily_quote_review=dict(review, code='000001.SZ')))
    changed = deepcopy(draft)
    changed['logics'][0]['data_refs'].pop()
    assert not verified_daily_quote_answer(saved, changed)
    doubled = daily_quote_review(saved, draft['facts'] + [draft['facts'][0]])
    assert any(field['conflict_dates'] for field in doubled['fields'])
    assert daily_quote_review(dict(saved, ifind_daily_liquidity_version=1), draft['facts']) is None


@pytest.mark.parametrize('question,indicators,start', [
    ('最近表现怎么样，有哪些机会？', 'close,volume,amount', '2026-08-24'),
    ('近期行情，给我三条策略逻辑。', 'close,volume,amount', '2026-08-24'),
    ('最近的量价关系', 'close,volume', '2026-08-24'),
    ('近一个月的量价关系', 'close,volume', '2026-10-24'),
    ('近一个月行情，有什么机会？', 'close,volume,amount', '2026-10-24'),
    ('近一个月行情，后市仅看股价', 'close', '2026-10-24'),
    ('最近一个月涨了多少？', 'close', '2026-10-24'),
])
def test_market_brief_prefetches_only_applicable_fields(session, monkeypatch, question, indicators, start):
    from researchhelper.market_calendar import MARKET_BRIEF_POLICY, trailing_stock_window

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T12:00:00+00:00')
    task = create(session, f'看看{CODE}{question}')
    request, = session.tools(task['id'], scope='acquisition')['stated_window_requests']
    assert request['operation'] == DAILY
    params = request['parameters']
    assert params['codes'] == CODE and params['indicators'] == indicators
    assert (params['startdate'], params['enddate']) == (start, '2026-11-24')
    assert direct_readout(task, policy_without_model=True)[0] == 'research_inputs'
    assert direct_readout(task) is None
    if start == '2026-08-24':
        assert trailing_stock_window(task)['default_period'] == '近3个月'
        old = dict(task)
        old.pop(MARKET_BRIEF_POLICY)
        assert trailing_stock_window(old) is None
    else:
        assert 'default_period' not in trailing_stock_window(task)


@pytest.mark.parametrize('question', [
    '研究600519.SH', '分析600519.SH最近财务表现', '600519.SH最近交易日收盘价',
    '研究510300.SH近期走势', '分析00700.HK近期走势', '分析600519.SH和000858.SZ近期走势',
    '研究600519.SH近期行情与沪深300的关系', '仅用本地材料分析600519.SH近期行情',
    '分析600519.SH最近这周的走势', '研究600519.SH近期走势，不要成交量',
    '分析600519.SH近期走势，仅看股价', '研究600519.SH最近两天的行情',
    '查询600519.SH近期日线量价原值', '分析600519.SH近期分时走势',
])
def test_market_brief_never_overrides_scope(session, question):
    from researchhelper.market_calendar import trailing_stock_window

    window = trailing_stock_window(create(session, question))
    assert not window or 'default_period' not in window


def test_market_brief_ignores_ticker_digits_and_anchors_to_last_completed_close(session, monkeypatch):
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-23T02:00:00+00:00')
    task = create(session, f'最近{CODE}走势如何？')
    request, = stated_window_requests(task)
    assert request['parameters']['enddate'] == '2026-11-20'


def _stock_lookup(task, operation, params, codes):
    return simulated_ifind_response(task, operation, params, dict(
        errorcode=0, inputParams=dict(mode='secname', isexact=0),
        tables=[dict(secname=params['secname'], table=dict(thscode=[codes]))]))


def _number_lookup(task, params, codes):
    return simulated_ifind_response(task, 'get_thscode', params, dict(
        errorcode=0, inputParams=dict(mode='seccode', isexact=1),
        tables=[dict(seccode=params['seccode'], table=dict(thscode=codes))]))


@pytest.mark.parametrize('query', [
    '分析比亚迪和宁德时代最近的走势', '仅用本地材料分析比亚迪最近行情',
    '核对比亚迪最近收盘价', '看看港股比亚迪近期走势', '分析沪深300最近行情',
    '研究半导体行业最近的行情', '分析比亚迪最近财报及股价', '分析比亚迪最近走势，不要联网',
    '看看比亚迪002594.SZ近期走势', '分析比亚迪近3个月和近6个月的走势',
    '比亚迪最近走势和宁德时代有什么不同', '研究比亚迪最近的表现与宁德时代相比如何',
])
def test_market_name_preserves_existing_scope(session, query):
    from researchhelper.stock_names import market_subject
    assert not market_subject(create(session, query))


@pytest.mark.parametrize('query,name', [
    ('看看华荣股份最近行情', '华荣股份'), ('最近华荣股份的行情', '华荣股份'),
    ('我想知道华荣股份最近的走势如何？', '华荣股份'), ('请你帮我复盘一下招商银行近期走势', '招商银行'),
    ('我想了解中国平安近3个月的行情，生成一份研究报告', '中国平安'),
    ('查一下华荣股份最近的行情', '华荣股份'),
    ('麻烦分析下华荣股份最近的行情', '华荣股份'),
    ('帮我解读下宁德时代近三个月的股价走势，做成研报', '宁德时代'),
    ('帮我看看招商银行近一个月股价表现', '招商银行'),
    ('看看贵州茅台近期的行情，给我两条策略逻辑。', '贵州茅台'),
    ('分析下万科A近一个月的走势', '万科A'),
    ('复盘下A股的比亚迪最近股价走势', '比亚迪'),
    ('最近两个月比亚迪A股走势怎么样？', '比亚迪'),
])
def test_plain_market_review_binds_the_literal_name(session, query, name):
    from researchhelper.stock_names import market_subject

    task = create(session, query)
    assert market_subject(task)['name'] == name
    op, = stated_window_requests(task)
    assert op['parameters']['secname'] == name
    assert direct_readout(task)[0] == 'research_inputs'
    assert task['question'] == query


@pytest.mark.parametrize('query', [
    '看看华荣股份最近行情和财报', '我想知道华荣股份近期走势，对比沪深300',
    '最近行情', '看看华荣股份近期行情，预测目标价', '看看华荣股份最近行情，只看股价',
    '分析贵州茅台和华荣股份最近行情', '查一下华荣股份最近的行情，不要联网',
    '我想知道华荣股份最近的盈利表现', '看看510300.SH近期走势', '看看00700.HK近期行情',
    '看看603855.SH最近行情，需要判断下季度收入', '看看603855.SH近期走势，给三条策略逻辑',
    '分析下比亚迪港股近期走势', '看看港股比亚迪A股近期走势',
    '分析下贵州茅台近期走势，给出两条策略逻辑，再预测目标价',
    '帮我看看比亚迪A股和港股近期走势', '分析下招商银行近期财务表现',
    '看看比亚迪最近的股价走势，解释上涨原因', '分析下比亚迪近期量价走势，不需要成交量',
])
def test_plain_review_does_not_claim_an_unrelated_or_broader_question(session, query):
    from researchhelper.stock_names import simple_review_scope

    task = create(session, query)
    assert not simple_review_scope(task)
    assert (direct_readout(task) or (None,))[0] != 'research_inputs'


@pytest.mark.parametrize('label', ['贵州茅台600519.SH', '贵州茅台(600519.SH)', '贵州茅台（600519.SH）'])
def test_named_display_uses_only_literal_code(session, label):
    from researchhelper.evidence import declared_security_codes
    from researchhelper.stock_names import market_subject, simple_review_scope

    task = create(session, f'帮我看看{label}最近的行情')
    assert not market_subject(task)
    assert declared_security_codes(task) == [CODE]
    assert simple_review_scope(task)['code'] == CODE
    request, = stated_window_requests(task)
    assert request['operation'] == DAILY and request['parameters']['codes'] == CODE
    assert request['parameters']['indicators'] == 'close,volume,amount'


@pytest.mark.parametrize('label', ['贵州茅台6005198', '沪深300ETF510300.SH', '港股比亚迪002594.SZ', '比亚迪和宁德时代300750.SZ',
                                   '贵州茅台(600519.SH', '宁德时代300750.SZ和比亚迪002594.SZ', '预测下周600519.SH'])
def test_ambiguous_stock_label_never_shortcuts_a_different_request(session, label):
    from researchhelper.stock_names import simple_review_scope

    assert not simple_review_scope(create(session, f'帮我看看{label}最近的行情'))


@pytest.mark.parametrize('label', ['贵州茅台600519', '贵州茅台(600519)', '贵州茅台（600519）'])
def test_short_code_requires_matching_provider_result(session, label):
    from researchhelper.stock_names import market_subject, market_lookup

    task = create(session, f'帮我看看{label}最近的行情')
    subject = market_subject(task)
    assert subject['name'] == '贵州茅台' and subject['number'] == '600519'
    request, = stated_window_requests(task)
    assert request['operation'] == 'get_thscode' and request['parameters']['secname'] == '贵州茅台'
    response = _stock_lookup(task, request['operation'], request['parameters'], '002594.SZ')
    task['source_records'].append(response)
    assert not market_lookup(task, subject)['code']
    assert not stated_window_requests(task)


def test_only_current_exact_number_mapping_can_authorize_a_quote(session):
    from researchhelper.stock_names import market_subject, market_lookup

    task = create(session, '帮我分析下000001最近的走势')
    request, = stated_window_requests(task)
    assert request['operation'] == 'get_thscode' and request['parameters']['seccode'] == '000001'
    subject = market_subject(task)
    for codes in ([], ['000001.SH', '000001.SZ'], ['600519.SH'], ['000001.SH']):
        task['source_records'] = [_number_lookup(task, request['parameters'], codes)]
        assert not market_lookup(task, subject)['code']
        assert not stated_window_requests(task)
    response = _number_lookup(task, request['parameters'], ['000001.SZ'])
    task['source_records'] = [response]
    assert market_lookup(task, subject)['code'] == '000001.SZ'
    quote, = stated_window_requests(task)
    assert quote['parameters']['codes'] == '000001.SZ'
    response['snapshot']['tables'][0]['table']['thscode'] = ['000001.SH']
    assert not market_lookup(task, subject)['code']
    assert not stated_window_requests(task)


@pytest.mark.parametrize('label', ['贵州茅台1600519', '贵州茅台6005198', '贵州茅台1600519.SH', '1600519'])
def test_overlong_security_number_is_never_split(session, label):
    from researchhelper.stock_names import market_subject, simple_review_scope

    task = create(session, f'请帮我分析下{label}最近的行情，给出两条策略逻辑。')
    assert not simple_review_scope(task)
    assert not market_subject(task)
    assert not stated_window_requests(task)


def test_two_supported_logics_share_one_price_and_activity_request(session, monkeypatch):
    from researchhelper.market_calendar import MARKET_BRIEF_POLICY

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T12:00:00+00:00')
    task = create(session, f'看看{CODE}近期行情，给我两条策略逻辑。')
    request, = session.tools(task['id'], scope='acquisition')['stated_window_requests']
    params = request['parameters']
    assert request['operation'] == DAILY and params['codes'] == CODE
    assert params['indicators'] == 'close,volume,amount'
    assert (params['startdate'], params['enddate']) == ('2026-08-24', '2026-11-24')
    assert direct_readout(task, policy_without_model=True)[0] == 'research_inputs'
    assert direct_readout(task)[0] == 'research_inputs'
    assert direct_readout(dict(task, **{MARKET_BRIEF_POLICY: 4})) is None


@pytest.mark.parametrize('target', [CODE, '贵州茅台', '600519'])
def test_missing_market_data_delivers_a_plan_without_a_directional_call(tmp_path, monkeypatch, target):
    from lxml import html

    monkeypatch.setattr(socket.socket, 'connect', lambda *args: pytest.fail('unexpected network request'))
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T12:00:00+00:00')
    offline = Session(tmp_path)
    try:
        task = offline.create(f'分析{target}最近行情，给出两条策略逻辑。')
        result = offline.agent.start(task['id'])
        draft = result['draft_report']
        assert result['status'] == '部分完成' and result['delivery']['kind'] == 'research_draft'
        assert not draft['facts'] and not draft['logics'] and draft['title'].endswith('量价研究提纲')
        assert result['questions'][0]['status'] != '已回答'
        assert not result['ledger']['used']['model_calls'] and not result['ledger']['used']['data_requests']
        assert draft['readout_gaps'] and not draft.get('quantity_links')
        for profile in ('standard', 'detailed'):
            page = html.fromstring(offline.export(task['id'], profile=profile).read_text())
            body = page.find('.//main')
            text = body.text_content()
            assert all(key in text for key in (target, '研究范围', '分析方法', '收盘价', '成交', '暂不判断股价方向'))
            assert not any(key in text for key in ('核心结论', '研究判断', '策略逻辑一', '等交易日', '口径与限制'))
            assert not body.xpath('.//figure|.//table|.//section[starts-with(@id,"logic-")]')
            assert ('20个交易日' in text) == (profile == 'detailed')
        answer = offline.agent._draft_conversation_answer(result)
        assert '核心结论' not in answer and draft['conclusion'] in answer
        assert '核心结论' not in offline.agent._draft_conversation_summary(result)
    finally:
        offline.agent.close_runtime()


def test_market_outline_survives_update_but_never_supplies_market_evidence(tmp_path, monkeypatch):
    from copy import deepcopy
    from researchhelper.draft_version import report_logic_evidence
    from datetime import date
    from lxml import html
    from researchhelper.mainland_schedule import scheduled_sessions

    monkeypatch.setattr(socket.socket, 'connect', lambda *args: pytest.fail('unexpected network request'))
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T12:00:00+00:00')
    offline = Session(tmp_path)
    try:
        ident = create(offline, f'看看{CODE}近期行情，给我两条策略逻辑。')['id']
        first = offline.agent.start(ident)
        frozen = offline.export(ident).read_bytes()
        assert first['draft_report']['market_outline']
    finally:
        offline.agent.close_runtime()
    calls = []

    def quotes(task, provider, op, params, credentials):
        calls.append(op)
        assert provider == 'ifind' and task['version'] == 2
        days = [day.isoformat() for day in scheduled_sessions(
            task, date.fromisoformat(params['startdate']), date.fromisoformat(params['enddate']))]
        if op == 'get_trade_dates':
            tables = dict(time=days)
        else:
            assert op == DAILY and params['codes'] == CODE
            prices = list(range(50, 50+len(days)))
            volume = [100]*(len(days)-5)+[150]*5
            columns = dict(close=prices, volume=volume, amount=[p*v for p,v in zip(prices, volume, strict=True)])
            tables = [dict(thscode=CODE, time=days, table=columns)]
        return simulated_ifind_response(task, op, params, dict(errorcode=0, tables=tables))

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T12:10:00+00:00')
    session = Session(tmp_path, allow_network=True, source_credentials={'ifind': {'access_token': 'fixture'}})
    monkeypatch.setattr(session.agent.collector, 'external', quotes)
    try:
        result = session.agent.update(ident)
        draft = result['draft_report']
        assert result['version'] == 2 and result['status'] == '已完成'
        assert not draft.get('market_outline') and not draft.get('readout_gaps')
        assert len(draft['logics']) == 2 and result['questions'][0]['market_study_answer']
        review = report_logic_evidence(result)
        assert [item['title'] for item in review] == [item['title'] for item in draft['logics']]
        assert '最高收盘价' in review[0]['evidence'] and '成交量' not in review[0]['evidence']
        assert '日均成交量增加50%' in review[1]['evidence'] and '最高收盘价' not in review[1]['evidence']
        assert report_logic_evidence(first) == []
        changed = deepcopy(result)
        changed['questions'][0]['market_study_answer']['research_version'] = 1
        assert report_logic_evidence(changed) == []
        changed = deepcopy(result)
        changed['draft_report']['calculations'][-1]['display'] = '1000'
        assert report_logic_evidence(changed) == []
        for profile in ('standard', 'detailed'):
            page = html.fromstring(session.export(ident, profile=profile).read_text())
            body = page.find('.//main')
            assert '核心结论' in body.text_content() and '研究提纲' not in body.text_content()
            assert len(body.xpath('.//section[starts-with(@id,"logic-")][.//figure]')) == 2
            assert body.xpath('.//section[@id="risk" and not(following-sibling::section)]')
        assert session.export(ident, version=1).read_bytes() == frozen
        assert calls == ['get_trade_dates', DAILY] and not result['ledger']['used']['model_calls']
    finally:
        session.agent.close_runtime()


def test_version_four_market_intent_remains_replayable(session):
    from researchhelper.market_calendar import MARKET_BRIEF_POLICY
    from researchhelper.stock_names import market_subject, simple_review_scope

    latest = create(session, '帮我分析下贵州茅台最近的行情')
    old = dict(latest, **{MARKET_BRIEF_POLICY: 4})
    assert market_subject(old)['name'] == '下贵州茅台'
    assert market_subject(latest)['name'] == '贵州茅台'
    task = create(session, '看看华荣股份近期行情，给我两条策略逻辑。')
    assert not simple_review_scope(dict(task, **{MARKET_BRIEF_POLICY: 4}))
    assert simple_review_scope(task)['name'] == '华荣股份'
    assert not simple_review_scope(dict(task, **{MARKET_BRIEF_POLICY: True}))


def test_version_three_study_keeps_its_original_route(session):
    from researchhelper.market_calendar import MARKET_BRIEF_POLICY, market_study_enabled
    from researchhelper.stock_names import market_subject

    task = create(session, '看看华荣股份最近行情')
    legacy = dict(task, **{MARKET_BRIEF_POLICY: 3})
    assert market_study_enabled(legacy) and not market_subject(legacy)
    assert not direct_readout(legacy, policy_without_model=True)
    assert direct_readout(task)[0] == 'research_inputs'


def test_market_name_after_a_stated_period(session):
    request, = stated_window_requests(create(session, '研究近三个月的比亚迪行情'))
    assert request['operation'] == 'get_thscode' and request['parameters']['secname'] == '比亚迪'


@pytest.mark.parametrize('market,question', [
    ('A股', '研究A股比亚迪最近行情，判断后续机会，给我两条策略逻辑。'),
    ('A股', '帮我复盘下比亚迪（A股）最近的股价走势'),
    ('A股', '最近两个月比亚迪A股走势怎么样？'),
    ('', '研究比亚迪最近行情，判断后续机会，给我两条策略逻辑。'),
    ('', '看看比亚迪最近行情'),
])
def test_market_name_requires_an_exact_choice_before_quotes(tmp_path, monkeypatch, market, question):
    from researchhelper.evidence import declared_security_codes
    from researchhelper.market_calendar import MARKET_BRIEF_POLICY
    from researchhelper.stock_names import market_lookup, market_subject, resolved_followup

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T12:00:00+00:00')
    monkeypatch.setattr(socket.socket, 'connect', lambda *args: pytest.fail('unexpected network request'))
    session = Session(tmp_path, allow_network=True, source_credentials={'ifind': {'access_token': 'fixture'}})
    requests = []

    def transport(task, source, op, params, credentials):
        requests.append(op)
        assert source == 'ifind' and op == 'get_thscode' and params['secname'] == '比亚迪'
        return _stock_lookup(task, op, params, '002594.SZ,1211.HK')

    monkeypatch.setattr(session.agent.collector, 'external', transport)
    try:
        task = create(session, question)
        assert market_subject(task)['name'] == '比亚迪'
        assert not market_subject(dict(task, **{MARKET_BRIEF_POLICY: 1}))
        if market:
            request, = stated_window_requests(task)
            assert request['operation'] == 'get_thscode'
            response = transport(task, 'ifind', request['operation'], request['parameters'], {})
            task['source_records'].append(response)
            selected = market_lookup(task, market_subject(task))
            assert selected['code'] == '002594.SZ' and not declared_security_codes(task)
            assert requests == ['get_thscode']
            quote, = stated_window_requests(task)
            assert quote['operation'] == DAILY and quote['parameters']['codes'] == '002594.SZ'
            response['snapshot']['tables'][0]['table']['thscode'] = ['600519.SH']
            assert not market_lookup(task, market_subject(task))['code']
            assert not stated_window_requests(task)
            return
        result = session.agent.start(task['id'])
        assert result['status'] == '部分完成' and not result['delivery']
        assert requests == ['get_thscode'] and not result['ledger']['used']['model_calls']
        assert '002594.SZ' in result['gaps'][-1] and '1211.HK' in result['gaps'][-1]
        assert not stated_window_requests(result)
        assert not resolved_followup(result, '600519.SH')
        assert not resolved_followup(result, '研究002594.SZ的最新财报')
        answer = '选择002594.SZ'
        child = session.agent.follow_up(task['id'], answer, start=False)
        assert child['messages'][-1]['content'] == answer
        assert child['question'] == question.replace('比亚迪', '比亚迪（002594.SZ）')
        if question.startswith('看看'):
            from researchhelper.stock_names import simple_review_scope
            assert simple_review_scope(child)['code'] == '002594.SZ'
            assert direct_readout(child, policy_without_model=True)[0] == 'research_inputs'
            context = dict(child['conversation_context'], scope_relation='compare')
            assert not simple_review_scope(dict(child, conversation_context=context))
            assert not simple_review_scope(dict(child, objects=['另一家公司', '002594.SZ']))
        assert not child['source_records'] and declared_security_codes(child) == ['002594.SZ']
        quote, = stated_window_requests(child)
        assert quote['operation'] == DAILY and quote['parameters']['codes'] == '002594.SZ'
        assert quote['parameters']['indicators'] == 'close,volume,amount'
    finally:
        session.agent.close_runtime()



def _pending_stock_selection(session, monkeypatch, question, codes):
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T12:00:00+00:00')
    calls = []

    def lookup(task, source, operation, params, credentials):
        calls.append(operation)
        assert source == 'ifind' and operation == 'get_thscode'
        if 'seccode' in params:
            return _number_lookup(task, params, codes)
        if codes:
            return _stock_lookup(task, operation, params, ','.join(codes))
        return simulated_ifind_response(task, operation, params, dict(
            errorcode=0, inputParams=dict(mode='secname', isexact=0), tables=[]))

    monkeypatch.setattr(session.agent.collector, 'external', lookup)
    task = create(session, question)
    pending = session.agent.start(task['id'])
    assert pending['status'] == '部分完成' and not pending['delivery']
    assert calls == ['get_thscode'] and pending['gap_records'][-1]['category'] == 'market_subject'
    from researchhelper.service import workspace_task_view

    assert workspace_task_view(pending)['market_selection_prompt'] == pending['gaps'][-1]
    assert 'market_selection_prompt' not in pending
    stale = dict(pending, version=pending['version']+1, market_selection_prompt='上一版提示')
    assert 'market_selection_prompt' not in workspace_task_view(stale)
    return pending


@pytest.mark.parametrize('subject, candidates, reply, target', [
    ('华荣股份', [], '603855.SH', '603855.SH'),
    ('华荣股份（603855）', [], '选择603855.sh', '603855.SH'),
    ('603855', [], '603855.SH', '603855.SH'),
    ('比亚迪', ['002594.SZ', '1211.HK'], '选A股', '比亚迪（002594.SZ）'),
    ('比亚迪', ['002594.SZ', '1211.HK'], '002594', '比亚迪（002594.SZ）'),
    ('比亚迪', ['002594.SZ', '1211.HK'], '看深市。', '比亚迪（002594.SZ）'),
    ('000001', ['000001.SH', '000001.SZ'], 'A股', '000001.SZ'),
])
def test_stock_choice_preserves_question_and_uses_fresh_evidence(session, monkeypatch, subject, candidates, reply, target):
    from researchhelper.evidence import declared_security_codes
    from researchhelper.stock_names import simple_review_scope

    question = f'帮我分析下{subject}近三个月的股价走势，给两条策略逻辑并生成报告。'
    pending = _pending_stock_selection(session, monkeypatch, question, candidates)
    child = session.follow_up(pending['id'], reply, expected_revision=pending['revision'])
    code = target.split('（')[-1].rstrip('）')
    assert child['question'] == question.replace(subject, target)
    assert child['messages'][-1]['content'] == reply
    assert child['messages'][-2]['content'] == pending['gaps'][-1]
    assert child['thread_id'] == pending['thread_id'] and child['id'] != pending['id']
    assert child['conversation_context']['scope_relation'] == 'replace'
    assert not child['source_records'] and not child['ledger']['dispatches']
    assert declared_security_codes(child) == [code]
    assert simple_review_scope(child)['code'] == code
    assert direct_readout(child)[0] == 'research_inputs'
    request, = stated_window_requests(child)
    assert request['operation'] == DAILY
    assert request['parameters']['codes'] == code
    assert request['parameters']['indicators'] == 'close,volume,amount'
    assert request['parameters']['startdate'] == '2026-08-24'
    assert request['parameters']['enddate'] == '2026-11-24'


@pytest.mark.parametrize('reply', ['港股', '选港股。', '1211.HK', '看01211.hk'])
def test_hk_choice_keeps_user_window_without_borrowing_mainland_inputs(session, monkeypatch, reply):
    from researchhelper.evidence import declared_security_codes
    from researchhelper.stock_names import resolved_followup

    question = '帮我分析下比亚迪近三个月的股价走势，给两条策略逻辑并生成报告。'
    pending = _pending_stock_selection(session, monkeypatch, question, ['002594.SZ', '1211.HK'])
    assert '港股' in pending['gaps'][-1]
    child = session.follow_up(pending['id'], reply, expected_revision=pending['revision'])
    assert child['question'] == question.replace('比亚迪', '比亚迪（01211.HK）')
    assert child['messages'][-1]['content'] == reply
    assert child['conversation_context']['scope_relation'] == 'replace'
    assert child['thread_id'] == pending['thread_id']
    assert not child['source_records'] and not child['ledger']['dispatches']
    assert declared_security_codes(child) == ['01211.HK']
    request, = stated_window_requests(child)
    assert request['operation'] == DAILY
    assert request['parameters'] == dict(codes='01211.HK', indicators='close',
        startdate='2026-08-24', enddate='2026-11-24', functionpara=dict(Currency='GHB', CPS='1', Fill='Omit'))
    assert direct_readout(child)[0] == 'research_inputs'
    for unbound in ('港股和A股', '不看港股', '01210.HK', '1211', '港股，顺便算估值', 'HK', '00000.HK'):
        assert not resolved_followup(pending, unbound)
    for mutation in (dict(source_records=[]), dict(input_hash='0'*64), dict(version=pending['version']+1)):
        assert not resolved_followup(dict(pending, **mutation), reply)


@pytest.mark.parametrize('entry, direction', [('app', 'above'), ('skill', 'below'), ('skill', 'inside')])
def test_hk_choice_finishes_on_hk_sessions_and_exports_both_reports(session, monkeypatch, entry, direction):
    from datetime import date
    from lxml import html
    from researchhelper.draft_version import report_logic_evidence
    from researchhelper.draft_visuals import _calculation_dependencies, _observed_series_rows
    from researchhelper.hkex_schedule import scheduled_sessions
    from researchhelper.market_review import verified_market_study_answer

    monkeypatch.setitem(session.agent.source_credentials, 'ifind', {'access_token': 'fixture'})
    question = '帮我分析下比亚迪近三个月的股价走势，给两条策略逻辑并生成报告。'
    pending = _pending_stock_selection(session, monkeypatch, question, ['002594.SZ', '1211.HK'])
    child = session.follow_up(pending['id'], '港股')
    child['synthetic'] = True
    session.archive.save(child)
    days = [day.isoformat() for day in scheduled_sessions(child, date(2026, 8, 24), date(2026, 11, 24))]
    assert '2026-10-02' in days and '2026-10-19' not in days
    operations = []

    def quotes(task, source, operation, params, credentials):
        operations.append(operation)
        assert source == 'ifind' and operation in ('get_trade_dates', DAILY)
        assert params['startdate'] == '2026-08-24' and params['enddate'] == '2026-11-24'
        if operation == 'get_trade_dates':
            assert params['marketcode'] == '212200'
            tables = dict(time=days)
        else:
            assert params['codes'] == '01211.HK' and params['functionpara']['Currency'] == 'GHB'
            recent = {'above': [103]*15+[104, 105, 106, 107, 108],
                      'below': [97]*15+[96, 95, 94, 93, 92], 'inside': [100]*20}[direction]
            close = [100]*(len(days)-40) + [99, 101]*10 + recent
            tables = [dict(thscode='1211.HK', time=days, table=dict(close=close))]
        return simulated_ifind_response(task, operation, params, dict(errorcode=0, tables=tables))

    monkeypatch.setattr(session.agent.collector, 'external', quotes)
    run = session.agent.start if entry == 'app' else session.draft
    result = run(child['id'])
    assert operations == ['get_trade_dates', DAILY]
    assert not result['ledger']['used']['model_calls']
    assert result['status'] == '已完成', result['gaps']
    assert result['questions'][0]['market_study_answer']['signal'] == direction
    draft = result['draft_report']
    assert all(r['unit'] == '港元' and r['currency'] == 'HKD' for r in draft['facts'])
    assert [r['period'] for r in draft['facts']] == days
    assert len(draft['logics']) == 2 and all(l['data_refs'] and l['calculation_refs'] for l in draft['logics'])
    assert len(report_logic_evidence(result)) == 2
    frozen = session.archive.report(child['id'], 1)['content']
    assert len(_observed_series_rows(frozen)) == len(days)
    dependencies = _calculation_dependencies(frozen)
    assert all(ref in dependencies for logic in draft['logics'] for ref in logic['calculation_refs'])
    broken = deepcopy(frozen)
    next(r for r in broken['source_records'] if r['operation'] == DAILY)['snapshot']['tables'][0]['table']['close'][-1] = 9999
    assert not _observed_series_rows(broken)
    assert not _calculation_dependencies(broken)
    for field, value in [('currency', 'RMB'), ('code', '002594.SZ'), ('period', '2026-10-19')]:
        changed = deepcopy(draft)
        changed['facts'][-1][field] = value
        assert not verified_market_study_answer(result, changed)
    for profile in ('standard', 'detailed'):
        page = html.fromstring(session.export(child['id'], profile=profile).read_text())
        assert page.xpath('//main//section/@id')[-1] == 'risk'
        assert len(page.xpath('//main//section[starts-with(@id,"logic-")]')) == 2
        body = page.xpath('//main')[0].text_content()
        assert '01211.HK' in body and '港元' in body
        assert not any(term in body for term in ['日均成交量', '日均成交额', '人民币', '002594.SZ', '放量'])


@pytest.mark.parametrize('issue', ['wrong_currency', 'missing_close', 'wrong_calendar', 'wrong_security', 'empty'])
def test_hk_price_study_preserves_real_gaps_and_limits_daily_backfill(session, monkeypatch, issue):
    from datetime import date
    from researchhelper.hkex_schedule import scheduled_sessions
    from researchhelper.market_review import verified_market_study_answer

    monkeypatch.setitem(session.agent.source_credentials, 'ifind', {'access_token': 'fixture'})
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T12:00:00+00:00')
    task = create(session, '分析00700.HK近三个月的股价走势，给两条策略逻辑。')
    days = [day.isoformat() for day in scheduled_sessions(task, date(2026, 8, 24), date(2026, 11, 24))]
    operations = []

    def quotes(current, source, operation, params, credentials):
        operations.append(operation)
        if source == 'official':
            assert issue == 'missing_close' and params['day'] == days[-1]
            raise ContractError('模拟缺失当日收盘。')
        if operation == 'get_trade_dates':
            return simulated_ifind_response(current, operation, params, dict(errorcode=0, tables=dict(
                time=days[:-1] if issue == 'wrong_calendar' else days)))
        assert source == 'ifind' and operation == DAILY
        currency = 'RMB' if issue == 'wrong_currency' else 'GHB'
        code = '01211.HK' if issue == 'wrong_security' else '00700.HK'
        dates = days[:-1] if issue == 'missing_close' else days
        bars = dict(thscode=code, time=dates, table=dict(close=list(range(100, 100+len(dates)))))
        return simulated_ifind_response(current, operation, params, dict(errorcode=0,
            inputParams=dict(functionpara=dict(Currency=currency)), tables=[] if issue == 'empty' else [bars]))

    monkeypatch.setattr(session.agent.collector, 'external', quotes)
    result = session.agent.start(task['id'])
    assert operations[:2] == ['get_trade_dates', DAILY] and len(operations) <= 3
    assert result['status'] == '部分完成' and result['delivery'], (result.get('error'), result['gaps'])
    assert not verified_market_study_answer(result, result['draft_report'])
    assert not result['questions'][0].get('market_study_answer')
    assert not result['ledger']['used']['model_calls']
    if issue in ('wrong_security', 'wrong_currency', 'empty'):
        draft = result['draft_report']
        assert not draft['facts'] and not draft['logics'] and draft['market_outline']
        assert '成交活跃度' not in str(draft['market_outline'])


def test_hk_price_review_honors_exchange_calendar_and_legacy_reader(session, monkeypatch):
    from researchhelper.market_calendar import MARKET_BRIEF_POLICY, trailing_stock_window

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-10-20T05:00:00+00:00')
    task = create(session, '分析00700.HK近十个交易日的股价走势')
    request, = stated_window_requests(task)
    assert request['parameters']['enddate'] == '2026-10-16'
    assert request['parameters']['startdate'] == '2026-10-05'
    assert not trailing_stock_window(dict(task, **{MARKET_BRIEF_POLICY: 5}))
    for query in ('分析00700.HK近三个月的量价表现', '仅用本地材料分析00700.HK近三个月的股价走势',
                  '分析00700.HK和01211.HK近三个月的股价走势', '分析00700.HK近三个月的股价走势和经营表现',
                  '分析A股00700.HK近三个月的股价走势', '分析00000.HK近三个月的股价走势'):
        assert not trailing_stock_window(create(session, query)), query


def test_multiple_hk_candidates_require_a_unique_code(session, monkeypatch):
    from researchhelper.stock_names import resolved_followup

    question = '看看同名甲最近的行情'
    pending = _pending_stock_selection(session, monkeypatch, question, ['0700.HK', '0701.HK', '000001.SZ'])
    assert not resolved_followup(pending, '港股')
    assert resolved_followup(pending, '0701.HK') == '看看同名甲（00701.HK）最近的行情'
    assert not resolved_followup(pending, '00002.HK')
    child = session.follow_up(pending['id'], '0701.HK')
    request, = stated_window_requests(child)
    assert request['parameters']['codes'] == '00701.HK'
    assert request['parameters']['startdate'] == '2026-08-24'
    assert request['parameters']['enddate'] == '2026-11-24'
    assert request['parameters']['functionpara']['Currency'] == 'GHB'


@pytest.mark.parametrize('label, candidates, messages', [
    ('比亚迪', ['002594.SZ', '1211.HK'], ['600519.SH', '600519', '沪市', '不选A股', 'A股和港股', 'A股，预测收益']),
    ('同名甲', ['600519.SH', '603855.SH'], ['沪市', 'A股', '第一只', '6038558']),
    ('华荣股份', [], ['603855', 'A股', '000001.SH', '沪市', '510300.SH', '1603855.SH', '603855.SH再看财报']),
    ('603855', [], ['600519.SH', '603855.SZ', '603855']),
    ('华荣股份（603855）', ['600519.SH'], ['600519.SH', '603855.SH', '603855', 'A股']),
    ('000001', ['000001.SH', '000001.SZ'], ['000001', '沪市', '000001.SH']),
])
def test_stock_choice_never_guesses_or_reuses_a_conflicting_subject(session, monkeypatch, label, candidates, messages):
    from researchhelper.stock_names import resolved_followup

    pending = _pending_stock_selection(session, monkeypatch, f'看看{label}最近的行情', candidates)
    for message in messages:
        assert resolved_followup(pending, message) is None, message
    for changed in (dict(version=pending['version']+1), dict(input_hash='0'*64), dict(status='已完成'),
                    dict(source_records=[]),
                    dict(gap_records=[]), dict(delivery={'version': pending['version']})):
        assert resolved_followup(dict(pending, **changed), '603855.SH') is None
    damaged = deepcopy(pending)
    damaged['source_records'][0]['snapshot']['tables'] = [{'table': {'thscode': ['603855.SH']}}]
    assert resolved_followup(damaged, '603855.SH') is None


@pytest.mark.parametrize('entry', ['app', 'skill'])
def test_stock_choice_completes_original_report_without_a_second_lookup(session, monkeypatch, entry):
    from datetime import date
    from lxml import html
    from researchhelper.mainland_schedule import scheduled_sessions
    from researchhelper.service import workspace_task_view

    question = '帮我分析下华荣股份近三个月的股价走势，给两条策略逻辑并生成报告。'
    monkeypatch.setitem(session.agent.source_credentials, 'ifind', {'access_token': 'fixture'})
    pending = _pending_stock_selection(session, monkeypatch, question, [])
    child = session.follow_up(pending['id'], '603855.SH')
    child['synthetic'] = True
    session.archive.save(child)
    operations = []

    def quotes(task, source, operation, params, credentials):
        operations.append(operation)
        assert source == 'ifind' and operation in ('get_trade_dates', DAILY)
        days = [day.isoformat() for day in scheduled_sessions(task, date(2026, 8, 24), date(2026, 11, 24))]
        if operation == 'get_trade_dates':
            tables = dict(time=days)
        else:
            assert params['codes'] == '603855.SH'
            close = [100] * (len(days)-40) + [99, 100] * 10 + [100] + [101] * 14 + [102, 103, 104, 105, 110]
            volume = [1000] * (len(days)-5) + [1000, 1500, 1500, 1500, 2000]
            data = dict(close=close, volume=volume, amount=[p*v for p, v in zip(close, volume, strict=True)])
            tables = [dict(thscode=params['codes'], time=days, table=data)]
        return simulated_ifind_response(task, operation, params, dict(errorcode=0, tables=tables))

    monkeypatch.setattr(session.agent.collector, 'external', quotes)
    run = session.agent.start if entry == 'app' else session.draft
    result = run(child['id'])
    assert result['status'] == '已完成', (result['gaps'], operations)
    assert not result['ledger']['used']['model_calls']
    assert operations == ['get_trade_dates', DAILY]
    assert 'market_selection_prompt' not in workspace_task_view(result)
    for profile in ('standard', 'detailed'):
        page = html.fromstring(session.export(child['id'], profile=profile).read_text())
        assert page.xpath('//main//section/@id')[-1] == 'risk'
        assert len(page.xpath('//main//section[starts-with(@id,"logic-")]')) == 2
        body = page.xpath('//main')[0].text_content()
        assert '603855.SH' in body and '华荣股份' not in body


def test_quote_summary_never_moves_a_stale_reading_to_the_final_date(session):
    from researchhelper.draft_readout import market_query_readout

    task = create(session, f'查询{CODE}在{DAYS[0]}至{DAYS[-1]}的收盘价、成交量、成交额。')
    request, = stated_window_requests(task)
    table = dict(close=[1351, 1354, 1351], volume=[100, 0, None], amount=[None, None, 25000])
    record = simulated_ifind_response(task, DAILY, request['parameters'],
        dict(errorcode=0, tables=[dict(thscode=CODE, time=DAYS, table=table)]))
    task['source_records'] = [dict(record, question_ids=['q1'])]
    result = market_query_readout(task, observations(task))
    text = result['conclusion']
    assert text.count(DAYS[-1]) == 1 and text.count(DAYS[1]) == 1
    assert '成交量为0' in text.split(DAYS[1])[1] and '成交额为25,000' in text.split(DAYS[1])[0]
    assert [text[r['start']:r['end']] for r in result['links']] == ['1,351', '1,351', '25,000', '0']


def test_inferred_intraday_request_respects_frequency_window_and_security(session):
    wrong = [
        f'查{CODE}在2026年10月20日9:30至9:35的5分钟收盘价。',
        f'查{CODE}在2026年10月20日9:30至9:35和10月21日的1分钟行情。',
        f'核对{CODE}最新收盘价。',
        f'不要查询{CODE}的最新价。',
        f'不用联网，查{CODE}的最新价。',
        f'查{CODE}和000001.SZ的实时行情。',
    ]
    for phrase in wrong:
        task = create(session, phrase)
        assert question_request(task) is None, phrase
    task = create(session, f'查询{CODE}在2026年10月20日9:30至9:35的1分钟收盘价。')
    params = direct_readout(task)[1]['parameters']
    for changed in (dict(params, codes='000001.SZ'), dict(params, endtime='2026-10-20 09:40:00')):
        with pytest.raises(ContractError):
            validate_source_request(task, 'ifind', MINUTE, changed)

    live = create(session, f'查询{CODE}的最新价。')
    params = question_request(live)['parameters']
    record = simulated_ifind_response(live, REALTIME, params, dict(errorcode=0,
        tables=[dict(thscode=CODE, time=['2099-12-30 09:33:00'], table=dict(latest=[1350.66]))]))
    live['source_records'] = [dict(record, question_ids=['q1'])]
    assert observations(live) == []
    forged = deepcopy(record)
    forged['snapshot']['tables'][0]['time'] = [TIMES[0]]
    live['source_records'] = [dict(forged, question_ids=['q1'])]
    assert observations(live) == []


@pytest.mark.parametrize('text, expected', [
    ('近5天收盘价、成交量、成交额', [('close,volume,amount', '2026-11-20')]),
    ('近1日成交额', [('amount', '2026-11-24')]),
    ('近一个月成交量走势', [('volume', '2026-10-24')]),
    ('近三个月股价和成交量，不需要成交量', [('close', '2026-08-24')]),
    ('近三个月股价不要成交量', [('close', '2026-08-24')]),
    ('近3个月收盘价、成交量、成交额', [('close,volume,amount', '2026-08-24')]),
    ('近三个月成交量、成交金额和股价', [('close,volume,amount', '2026-08-24')]),
    ('近三个月日线量价，成交额', [('close,volume,amount', '2026-08-24')]),
    ('近3个月收盘价、成交量和近1个月成交额', [('close,volume', '2026-08-24'), ('amount', '2026-10-24')]),
    ('近三个月成交额、近一个月成交额', [('amount', '2026-08-24')]),
    ('近三个月日线量价，不要成交量', [('close', '2026-08-24')]),
    ('近三个月收盘价和成交额，成交额不需要', [('close', '2026-08-24')]),
    ('近三个月股价、成交量、成交额，不查成交量', [('close,amount', '2026-08-24')]),
    ('近三个月股价、同期沪深300的成交额', [('close', '2026-08-24')]),
    ('近三个月的日均成交额', []),
    ('近三个月行业成交量', []),
    ('近5个交易日成交额', [('amount', '2026-11-18')]),
    ('近五个交易日股价、成交量、成交额', [('close,volume,amount', '2026-11-18')]),
    ('近3个月股价、成交量、成交额，仅用本地数据', []),
])
def test_trailing_quote_groups_bind_fields_to_their_own_period(session, monkeypatch, text, expected):
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T13:36:00+00:00')
    task = create(session, f'查询{CODE}{text}。')
    requests = [r['parameters'] for r in stated_window_requests(task) if r['operation'] == DAILY]
    assert [(p['indicators'], p['startdate']) for p in requests] == expected
    assert all(p['codes'] == CODE and p['enddate'] == '2026-11-24' for p in requests)


def test_trading_day_count_respects_published_closure_and_does_not_guess(session, monkeypatch):
    from researchhelper.mainland_schedule import POLICY

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-10-09T12:00:00+00:00')
    task = create(session, f'查询{CODE}近3个交易日成交量。')
    request, = stated_window_requests(task)
    assert request['parameters']['startdate'] == '2026-09-30'
    assert not stated_window_requests(dict(task, **{POLICY: None}))


def test_research_turnover_without_price_acquires_only_named_field(session, monkeypatch):
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-10-22T12:00:00+00:00')
    task = create(session, f'研究{CODE}近3天成交额。')
    assert direct_readout(task, policy_without_model=True)[0] == 'research_inputs'
    calls = []

    def transport(task, source, operation, params, credentials):
        assert source == 'ifind'
        calls.append(operation)
        if operation == DAILY:
            assert params['indicators'] == 'amount'
            assert (params['startdate'], params['enddate']) == (DAYS[0], DAYS[-1])
            tables = [dict(thscode=CODE, time=DAYS, table=dict(amount=[39100, 56900, 31400]))]
        else:
            assert operation == 'get_trade_dates'
            tables = dict(time=DAYS)
        return simulated_ifind_response(task, operation, params, dict(errorcode=0, tables=tables))

    with (patch.object(socket.socket, 'connect', side_effect=AssertionError('Offline only')),
          patch.object(session.agent.collector, 'external', transport)):
        done = session.draft(task['id'])
    assert calls.count(DAILY) == 1
    assert done['ledger']['used']['model_calls'] == 0
    assert [row['raw_value'] for row in done['draft_report']['facts'] if row['field'] == 'amount'] == [
        39100, 56900, 31400]


def test_trailing_liquidity_reuses_close_and_preserves_prior_scope(session, monkeypatch):
    from researchhelper.market_calendar import TRAILING_MARKET_POLICY

    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T13:36:00+00:00')
    task = create(session, f'查询{CODE}近三个月收盘价、成交量、成交额。')
    previous, = stated_window_requests(dict(task, **{TRAILING_MARKET_POLICY: 1}))
    assert previous['parameters']['indicators'] == 'close'
    record = simulated_ifind_response(task, DAILY, previous['parameters'],
        dict(errorcode=0, tables=[dict(thscode=CODE, time=DAYS, table=dict(close=[20, 21, 22]))]))
    task['source_records'] = [dict(record, question_ids=['q1'])]
    pending, = stated_window_requests(task)
    assert pending['parameters'] == dict(previous['parameters'], indicators='volume,amount')


def test_daily_requests_keep_aligned_scope_when_one_field_is_already_held(session):
    task = create(session, f'查{CODE}在{DAYS[0]}至{DAYS[-1]}的收盘价和成交额。')
    request, = stated_window_requests(task)
    original = dict(request['parameters'], indicators='close')
    record = simulated_ifind_response(task, DAILY, original,
        dict(errorcode=0, tables=[dict(thscode=CODE, time=DAYS, table=dict(close=[20, 21, 22]))]))
    task['source_records'] = [dict(record, question_ids=['q1'])]
    request, = stated_window_requests(task)
    assert request['parameters']['indicators'] == 'amount'

    task = create(session, f'查询{CODE}在{DAYS[0]}至{DAYS[-1]}的收盘价，不要成交量和成交额。')
    requests = stated_window_requests(task)
    assert all(row['parameters']['indicators'] == 'close' for row in requests)
