"""Exercise the ordinary draft path, including its no-model fallback."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

import pytest
from lxml import html

from core.session import Session
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, charge, fingerprint
from researchhelper.draft_readout import fomc_readout, policy_transmission_sections, verified_fomc_answer
from researchhelper.draft_sources import observations, retained_public_excerpts
from researchhelper.draft_workflow import direct_readout
from researchhelper.evidence import _record_current_acquisition, snapshot_record
from researchhelper.engine import ResearchAgent
from researchhelper.event_market import close_history_url, market_scope, parse_close_history
from researchhelper.model import ModelService, ModelSettings
from researchhelper.official_sources import (catalogue_url, direct_fomc_rate_request, fomc_rate_request,
                                             fomc_statement_release_clock, release_choices, research_fomc_rate_request)
from researchhelper.report_designer import design
from researchhelper.reports import render
from tests import ROOT


JULY = '/newsevents/pressreleases/monetary20260729a.htm'
SEPTEMBER = '/newsevents/pressreleases/monetary20260916a.htm'
NOVEMBER = '/newsevents/pressreleases/monetary20261104a.htm'
FOMC = '核对美联储2026年9月16日FOMC联邦基金目标利率区间，比较前次声明的变化。'
FOMC_RESEARCH = FOMC + '再分析对港股科技估值的影响，并参考2026年9月17日和2026年9月18日的行情。'
FOMC_LISTED_RESEARCH = (
    '研究2026年12月9日FOMC会议对中国平安A股601318.SH和港股02318.HK的影响。'
    '对照前一次联邦基金目标利率区间，比较议息日2年期、10年期美债收益率和期限利差，'
    '核对两地首个交易日未复权收盘涨跌幅，分析跨市场差异的机制、反证和后续验证条件。不下载PDF。')
FOMC_LISTED_READOUT = (
    '2026年12月9日美联储议息后，核对601318.SH和02318.HK首个当地交易日未复权收盘涨跌幅，'
    '同时核对议息日2年期和10年期美债收益率与期限利差。')
INDUSTRY = '核对证券行业2026年半年报营业收入及归母净利润的样本覆盖和完整名单。'
PMI_MARKET = (
    '研究2026年10月31日国家统计局发布的10月制造业PMI对A股和港股的事件影响，核对官方原文的发布时间、制造业PMI、生产和新订单，'
    '比较沪深300（000300.SH）、盈富基金（02800.HK）和恒生科技ETF（03067.HK）在2026年10月30日至2026年11月3日'
    '的每日收盘价、首日和次日表现及累计涨跌，写清可能的传导、其他解释和可验证的反证条件，生成一份研究报告。')
REVENUE = '营业收入[20260630]'
PROFIT = '归属于母公司所有者的净利润[20260630]'


@pytest.fixture
def session(tmp_path):
    with patch('socket.socket.connect', side_effect=AssertionError('No external data or model')):
        app = Session(tmp_path)
        try:
            yield app
        finally:
            app.agent.close_runtime()


def statement(day, decision):
    return (f'<html><head><title>Federal Reserve issues FOMC statement</title></head>'
            f'<body><p>{day}</p><p>{decision}</p><p>Last Update: {day}</p></body></html>').encode()


@pytest.mark.parametrize(('extra', 'with_model', 'expected_mode'), [
    ('', True, 'direct'),
    ('另外查询比亚迪（002594.SZ）最新市盈率PE(TTM)。', True, 'model'),
    ('另查询2026年9月和10月国家统计局CPI同比。', True, 'model'),
    ('同时查询最新的10年期美国国债收益率。', True, 'model'),
    ('顺带比较市净率与沪深300（000300.SH）的表现。', True, 'model'),
    ('另外查询2026年11月31日收盘。', True, 'model'),
    ('另查询2026年9月和10月国家统计局CPI同比。', False, 'direct'),
])
def test_dated_pmi_acquisition_runs_independent_requests_through_the_planner(tmp_path, monkeypatch, extra,
                                                                         with_model, expected_mode):
    from researchhelper import draft_workflow
    from researchhelper.monthly_statistics import dated_pmi_scope, pmi_market_inputs_ready

    dispatched = []

    def reason(task, messages, *, phase, delivery=False, **options):
        dispatched.append(phase)
        charge(task['ledger'], 'model_calls', 1, delivery=delivery)
        if phase == 'draft_plan':
            if '11月31日' in extra:
                return json.dumps({'data_requests': []})
            if 'CPI' in extra:
                source, operation = 'official', 'release_catalog'
                parameters = {'channel': 'nbs_release', 'page': '0'}
            elif '美国国债' in extra:
                source, operation = 'ifind', 'edb_service'
                parameters = {'indicators': 'US10Y_fixture', 'startdate': '2026-11-23', 'enddate': '2026-11-23'}
            else:
                source, operation = 'ifind', 'date_sequence'
                code, indicator = (('002594.SZ', 'ths_pe_ttm_stock') if '市盈率' in extra
                                   else ('000300.SH', 'ths_pb_index'))
                parameters = {'codes': code, 'startdate': '2026-11-24', 'enddate': '2026-11-24',
                              'indipara': [{'indicator': indicator}]}
            return json.dumps({'data_requests': [dict(id='remaining_scope', source=source, operation=operation,
                parameters=parameters, question_ids=['q1'], selection_reason='核对额外指标口径。')]})
        return json.dumps({'title': '事件观察', 'conclusion': '短窗价格仍需结合其他解释。'})

    monkeypatch.setattr('socket.socket.connect', lambda *args: pytest.fail('No external request'))
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T15:00:00+08:00')
    monkeypatch.setattr(draft_workflow, '_acquire_nbs_monthly',
                        lambda engine, task, scope: dispatched.append(scope['release_day']))
    monkeypatch.setattr(draft_workflow, '_acquire_stated_windows',
                        lambda engine, task, **kwargs: dispatched.append(('window', kwargs.get('include_financial', True))))
    monkeypatch.setattr(draft_workflow, '_acquire',
                        lambda engine, task, requests: dispatched.extend(row['id'] for row in requests))
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True,
                          model=SimpleNamespace(reason=reason) if with_model else None,
                          source_credentials={'ifind': {'access_token': 'offline-planning-fixture'}})
    try:
        task = agent.create(PMI_MARKET + extra, entry='混合', research_mode='current')
        if extra:
            assert not pmi_market_inputs_ready(task, dated_pmi_scope(task))
        result = agent.start(task['id'])
        assert result['run_mode'] == expected_mode
        assert dispatched[0] == '2026-10-31' and ('window', False) in dispatched
        if expected_mode == 'model':
            assert dispatched.index('2026-10-31') < dispatched.index('draft_plan') < dispatched.index('draft_report')
            if '11月31日' in extra:
                assert 'remaining_scope' not in dispatched
            else:
                assert dispatched.index('draft_plan') < dispatched.index('remaining_scope') < dispatched.index('draft_report')
            assert 'draft_report' in dispatched
        else:
            assert 'draft_plan' not in dispatched and result['ledger']['used']['model_calls'] == 0
        if extra and not with_model:
            assert ('window', True) in dispatched
            assert result['status'] == '部分完成'
        assert result['delivery']
    finally:
        agent.close_runtime()


@pytest.mark.parametrize(('market', 'assets', 'families'), [
    ('A股', '沪深300（000300.SH）', ['mainland']),
    ('A股', '沪深300（000300.SH）和沪深300ETF（159919.SZ）', ['mainland']),
    ('港股', '盈富基金（02800.HK）和恒生科技ETF（03067.HK）', ['hong_kong']),
    ('A股和港股', '沪深300（000300.SH）和盈富基金（02800.HK）', ['mainland', 'hong_kong']),
    ('A股和港股', '沪深300（000300.SH）和沪深300ETF（159919.SZ）', None),
    ('跨市场', '沪深300（000300.SH）和沪深300ETF（159919.SZ）', None),
])
def test_pmi_readout_routes_by_trading_market_instead_of_exchange_suffix_count(
        tmp_path, monkeypatch, market, assets, families):
    from researchhelper.monthly_statistics import pmi_quote_readout_scope

    question = PMI_MARKET.replace('A股和港股', market).replace(
        '沪深300（000300.SH）、盈富基金（02800.HK）和恒生科技ETF（03067.HK）', assets)
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-11-24T15:00:00+08:00')
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
    try:
        task = agent.create(question, entry='混合', research_mode='current')
        scope = pmi_quote_readout_scope(task)
        if families is None:
            assert scope is None
            assert direct_readout(task, policy_without_model=True)[0] == 'dated_pmi_inputs'
        else:
            assert scope['markets'] == families
            assert direct_readout(task)[0] == 'dated_pmi_market'
    finally:
        agent.close_runtime()


def test_statement_clock_uses_the_dated_header_and_matching_eastern_offset():
    record = dict(source='official', operation='release_original', snapshot={'official_origin': {
        'url': 'https://www.federalreserve.gov'+SEPTEMBER}})
    parts = [dict(locator='段落1', text='September 16, 2026'),
             dict(locator='段落2', text='For release at 2:00 p.m. EDT'),
             dict(locator='段落3', text='The Committee decided to raise the target range')]
    decision = dict(date='2026-09-16', part_index=2)
    assert fomc_statement_release_clock(record, decision, parts)['scheduled_at'] == '2026-09-16T14:00:00-04:00'
    parts[1]['text'] = 'For release at 2:00 p.m. EST'
    assert fomc_statement_release_clock(record, decision, parts) is None


def test_policy_question_gets_both_aligned_index_closes_and_draws_no_causal_conclusion(tmp_path):
    question = ('研究2026年9月16日美联储议息会议对港股科技估值的影响，'
                '核对政策并比较同一交易窗口的市场表现。')
    history = [
        dict(indexCode=code, indexName=name, valueHistory=[dict(date=day, close=value)
             for day, value in zip(('2026-09-16', '2026-09-17', '2026-09-18'), values, strict=True)])
        for code, name, values in [('02083.00', 'Hang Seng TECH Index', ('4325.45', '4310.74', '4405.50')),
                                   ('00001.00', 'Hang Seng Index', ('24713.78', '24604.29', '24750.78'))]
    ]
    payload = json.dumps(dict(code='0', data=history))
    fetched = []

    def confirm_send(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def fed(task, url, started, timeout, event, **options):
        confirm_send(event)
        output = fomc_transport()(task, url)
        if url.endswith(SEPTEMBER):
            output = output.replace(b'</p><p>The Committee', b'</p><p>For release at 2:00 p.m. EDT</p><p>The Committee')
        return output

    def hong_kong(task, codes, started, timeout, event, **options):
        confirm_send(event)
        fetched.append((codes, market_scope(task)))
        return dict(url=close_history_url(codes), original_text=payload, original_sha256=sha256(payload.encode()).hexdigest())

    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True,
                          model=ModelService(ModelSettings(tmp_path), offline=False))
    try:
        with (patch('researchhelper.source_transport.official_html', side_effect=fed),
              patch('researchhelper.source_transport.official_hsi_history', side_effect=hong_kong),
              patch('socket.socket.connect', side_effect=AssertionError('No external sources in unit test'))):
            with patch('researchhelper.engine.now', return_value='2026-09-19T05:10:00+08:00'):
                task = agent.create(question, research_mode='current', entry='事件')
            final = agent.start(task['id'])
        assert final['delivery'] and final['ledger']['used']['model_calls'] == 0, final.get('error')
        assert fetched == [(['HSTECH.HI', 'HSI.HI'], dict(codes=['HSTECH.HI', 'HSI.HI'], session_day='2026-09-17',
                                                            start='2026-09-03', end='2026-09-18',
                                                            verify_hk_index_calendar=True))]
        report = archive.report(task['id'], task['version'])
        for page in (report['html'], render(report['content'], ROOT, report_profile='detailed')):
            visible = html.document_fromstring(page).find('.//main').text_content()
            assert '恒生科技指数下跌0.34%' in visible and '恒生指数下跌0.44%' in visible
            assert '0.10个百分点' in visible and '会前利率预期' in visible
        standard = html.document_fromstring(design(report['content'], ROOT, profile='standard')['html'])
        assert standard.xpath('//*[contains(@class,"paper-dateline")]//time/@datetime') == ['2026-09-17']
        assert not standard.get_element_by_id('logic-2').xpath('.//table')
        changed = deepcopy(history)
        changed[0]['indexName'] += ' Net Total Return'
        with pytest.raises(ContractError, match='指数身份不匹配'):
            parse_close_history(json.dumps(dict(code='0',data=changed)),
                                ['HSTECH.HI','HSI.HI'], '2026-09-16', '2026-09-17')
        changed_final = deepcopy(final)
        record = next(row for row in changed_final['source_records'] if row['operation']=='hsi_close_history')
        record['snapshot']['original_text'] = payload.replace('4310.74','5010.74')
        assert all(row['artifact_id'] != record['id'] for row in observations(changed_final))
    finally:
        agent.close_runtime()


def test_policy_study_does_not_present_unrelated_closes_as_event_observations(session):
    question = ('研究2026年9月16日美联储议息会议对港股科技估值的影响。'
                '对照513130.SH在2026年9月16日至2026年9月17日的收盘价变化。')
    task = session.create(question, research_mode='current', entry='事件')
    assert direct_readout(task, policy_without_model=True)[0] == 'policy_context'
    event = dict(links=[dict(document={'source_ref': 'official-ref'})], policy_direction='tightening',
                 release_clock=dict(scheduled_at='2026-09-16T14:00:00-04:00', part='段落2',
                                    quote='For release at 2:00 p.m. EDT'))
    rows = [dict(id=ref, field='close', code='513130.SH', object_label='港股科技ETF', unit='元', period=period)
            for ref, period in zip(('D1', 'D2'), ('2026-09-16', '2026-09-17'))]
    calcs = [dict(id='A1', method='raw_change_v1', data_refs=['D1', 'D2'], exact='2.4')]
    for first, last in (('2026-09-14', '2026-09-15'), ('2026-09-17', '2026-09-18'), ('2026-09-16', '2026-09-17')):
        left, right = (dict(row, period=day) for row, day in zip(rows, (first, last)))
        mechanism, observation = policy_transmission_sections(task, event, [left, right], calcs)
        assert '2026-09-17 02:00' in mechanism['analysis']
        assert ('2.4%' in observation['analysis']) == (first == '2026-09-16')
        assert '会前利率预期' in observation['risk']


@pytest.mark.parametrize(('tech', 'wide', 'interpretation'), [
    ('1', '2', '若同期实际利率上行'),
    ('-1', '-2', '若同期实际利率回落'),
    ('1', '1', '科技指数与大盘涨跌幅持平'),
])
def test_event_report_distinguishes_relative_performance_from_market_direction(session, tech, wide, interpretation):
    task = session.create('研究2026年9月16日美联储议息后港股科技和A股券商首个交易日收盘表现，'
                          '分别比较恒生指数和沪深300指数。', research_mode='current')
    event = dict(links=[dict(document={'source_ref': 'official-ref'})], policy_direction='hold',
                 release_clock=dict(scheduled_at='2026-09-16T14:00:00-04:00', part='段落2',
                                    quote='For release at 2:00 p.m. EDT'))
    start, end = '2026-09-16', '2026-09-17'
    period = start + '至' + end
    returns = {code: dict(id=code, code=code, exact=rate, data_refs=[code + 'A', code + 'B'],
                          window_start=start, window_end=end, period=period, comparison_kind='event_close_return')
               for code, rate in [('HSTECH.HI', tech), ('HSI.HI', wide), ('399975.SZ', '3'), ('000300.SH', '4')]}
    calculations = list(returns.values())
    rows = [dict(id=ref) for item in calculations for ref in item['data_refs']]
    for code, benchmark in [('HSTECH.HI', 'HSI.HI'), ('399975.SZ', '000300.SH')]:
        a, b = returns[code], returns[benchmark]
        calculations.append(dict(id=code + '_spread', code=code, benchmark_code=benchmark,
                                 exact=str(Decimal(a['exact']) - Decimal(b['exact'])), period=period,
                                 data_refs=[*a['data_refs'], *b['data_refs']], comparison_kind='event_market_spread'))
    _, hong_kong, mainland = policy_transmission_sections(task, event, rows, calculations)
    assert interpretation in hong_kong['analysis']
    assert '中证全指证券公司指数上涨3.00%' in mainland['analysis']
    assert '回落中' not in mainland['analysis']


def test_effective_event_session_uses_calendar_without_inventing_a_missing_close(session):
    from researchhelper.event_market import matched_sessions
    from researchhelper.market_calendar import FUNCTION, MARKETS
    from tests.test_market_calendar_coverage import append_calendar_fixture_record

    task = session.create('核对上次美联储议息后000300.SH首个交易日收盘表现。', research_mode='current')
    scope = dict(codes=['000300.SH'], start='2026-09-13', end='2026-09-18', session_day='2026-09-17')
    rows = [dict(code='000300.SH', field='close', unit='点', source='official', artifact_id='prices',
                 period=day, value=value, raw_value=str(value))
            for day, value in [('2026-09-16', 4200), ('2026-09-18', 4242)]]
    assert not matched_sessions(scope, rows, task=task)
    params = dict(marketcode=MARKETS['SH'], functionpara=FUNCTION,
                  startdate=scope['start'], enddate=scope['end'])
    original = dict(errorcode=0, tables=dict(time=['2026-09-16', '2026-09-18']))
    append_calendar_fixture_record(task, 'get_trade_dates', params, original)
    assert matched_sessions(scope, rows, task=task)['000300.SH'][:2] == ('2026-09-16', '2026-09-18')
    assert not matched_sessions(scope, rows[:1], task=task)


@pytest.mark.parametrize(('release', 'cutoff', 'mainland_days', 'hk_days'), [
    ('2022-05-05', '2022-05-05T16:20:00+08:00', ('2022-04-29', '2022-05-05'), ('2022-05-04', '2022-05-05')),
    ('2026-10-01', '2026-10-09T16:20:00+08:00', ('2026-09-30', '2026-10-09'), ('2026-09-30', '2026-10-02')),
])
def test_cross_market_event_first_close_across_long_holidays(session, release, cutoff, mainland_days, hk_days):
    from researchhelper import event_market
    from researchhelper.market_calendar import FUNCTION, MARKETS, dependency_requests
    from tests.test_market_calendar_coverage import append_calendar_fixture_record

    task = session.create('这次美联储议息后，核对沪深300指数和恒生指数首个交易日收盘表现。', research_mode='current')
    task['cutoff'] = cutoff
    clock = datetime.fromisoformat(release+'T02:00:00+08:00')
    with patch.object(event_market, 'policy_release_time', return_value=clock):
        scopes = event_market.market_scopes(task)
        old = event_market.market_scopes(dict(task, draft_event_reading_version=10))
        assert old['mainland']['start'] == (clock.date()-timedelta(days=4)).isoformat()
        before_hk_close = event_market.market_scopes(dict(task, cutoff=release+'T15:30:00+08:00'))
        assert 'hong_kong' not in before_hk_close and before_hk_close['mainland']['end'] == release
        for market, venue, days in [('mainland', 'SH', mainland_days), ('hong_kong', 'HK', hk_days)]:
            scope = scopes[market]
            code, = scope['codes']
            params = dict(marketcode=MARKETS[venue], functionpara=FUNCTION, startdate=scope['start'], enddate=scope['end'])
            quote = event_market.ifind_parameters(scope)
            append_calendar_fixture_record(task, 'cmd_history_quotation', quote,
                dict(errorcode=0, tables=[dict(thscode=code, time=list(days), table=dict(close=[100, 101]))]))
            needs = dependency_requests(task, [({'question_ids': ['q1']}, 'ifind', 'cmd_history_quotation', quote)])
            assert [need['parameters'] for need in needs] == [params]
            append_calendar_fixture_record(task, 'get_trade_dates', params, dict(errorcode=0, tables=dict(time=list(days))))
            rows = [dict(code=code, field='close', unit='点', source='official', artifact_id=code,
                         period=day, value=value, raw_value=str(value)) for day, value in zip(days, (100, 101))]
            assert event_market.matched_sessions(scope, rows, task=task)[code][:2] == days
            assert not event_market.matched_sessions(scope, rows[:1], task=task)
            if market == 'mainland':
                assert not event_market.matched_sessions(old[market], rows, task=task)


@pytest.mark.parametrize(('code', 'subject', 'market', 'unit', 'days'), [
    ('000300.SH', '沪深300指数', 'mainland', '点', ('2025-01-27', '2025-02-05')),
    ('510300.SH', '沪深300ETF510300.SH', 'mainland', '元/份', ('2025-01-27', '2025-02-05')),
    ('HSI.HI', '恒生指数', 'hong_kong', '点', ('2025-01-28', '2025-02-03')),
    ('00700.HK', '腾讯控股00700.HK', 'hong_kong_listed', '港元', ('2025-01-28', '2025-02-03')),
])
def test_published_event_schedule_resolves_the_actual_cash_sessions(session, code, subject, market, unit, days):
    from researchhelper import event_market
    from researchhelper.hkex_quotes import OPERATION as HKEX_CLOSE, available_requests
    from researchhelper.market_calendar import calendar_market

    task = session.create(f'核对美联储2025年1月29日议息后{subject}首个当地交易日收盘涨跌幅。',
                          research_mode='current')
    task['cutoff'] = '2025-02-06T18:00:00+08:00'
    clock = datetime.fromisoformat('2025-01-30T03:00:00+08:00')
    with patch.object(event_market, 'policy_release_time', return_value=clock):
        scope = event_market.market_scopes(task)[market]
        operation = HKEX_CLOSE if market == 'hong_kong_listed' else 'exchange_close'
        rows = [dict(code=code, field='close', unit=unit, source='official', artifact_id=code,
                     source_operation=operation, series_basis='cash', period=day, value=value, raw_value=str(value))
                for day, value in zip(days, (100, 101), strict=True)]
        assert event_market.matched_sessions(scope, rows, task=task)[code][:2] == days
        assert event_market.event_schedule_proof(task, scope, code, *days, [])['notices']
        assert not event_market.matched_sessions(scope, rows[:1], task=task)
        older = dict(task, draft_event_reading_version=event_market.HK_LISTED_TREND_VERSION)
        assert not event_market.matched_sessions(scope, rows, task=older)
        restricted = dict(task, question=task['question']+'本次只用iFinD。')
        assert not event_market.matched_sessions(scope, rows, task=restricted)

        anchor = scope['session_day']
        record = dict(parameters=dict(marketcode=calendar_market(code), startdate=anchor, enddate=days[1]))
        matching = [(record, {'dates': [days[1]]})]
        conflict = [(record, {'dates': [anchor, days[1]]})]
        assert event_market.matched_sessions(scope, rows, task=task, calendars=matching)[code][:2] == days
        assert not event_market.matched_sessions(scope, rows, task=task, calendars=conflict)
        if market == 'hong_kong_listed':
            assert available_requests(task) == [dict(codes=[code], day=day, currency='HKD') for day in days]


@pytest.mark.parametrize(('before', 'after', 'expected'), [
    ('2025-10-28', '2025-10-29', True),
    ('2025-10-27', '2025-10-29', False),
    ('2025-10-24', '2025-10-27', True),
])
def test_treasury_previous_session_requires_an_observation_on_that_date(before, after, expected):
    from researchhelper.treasury_rates import requested_previous_session_matches

    question = '核对恒指首日收盘表现。同时核对2年期和10年期美债收益率在议息日较前一交易日的变化及期限利差。'
    assert requested_previous_session_matches({'question': question}, before, after) is expected
    cash_only = '核对恒指首日收盘较前一交易日的表现。同时核对2年期美债收益率在议息日较前一公布日的变化。'
    assert requested_previous_session_matches({'question': cash_only}, before, after)


@pytest.mark.parametrize('levels', (False, True))
def test_holiday_event_reports_local_windows_without_duplicate_quote_summary(tmp_path, levels):
    from researchhelper.market_calendar import MARKETS
    from researchhelper.report_designer import render_html

    releases = {
        'monetary20220504a.htm': ('May 4, 2022', '0.75 to 1 percent'),
        'monetary20220316a.htm': ('March 16, 2022', '0.25 to 0.5 percent'),
    }
    days = {'000300.SH': ('2022-04-29', '2022-05-05'), 'HSI.HI': ('2022-05-04', '2022-05-05')}

    def transport_receipt(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def fed(task, url, started, timeout, event, **options):
        transport_receipt(event)
        if url == catalogue_url('0', channel='fed_fomc'):
            return ''.join(f'<a href="/newsevents/pressreleases/{name}">Statement</a>' for name in releases).encode()
        day, rate = releases[url.rsplit('/', 1)[-1]]
        return statement(day, 'The Committee decided to raise the target range for the federal '
            f'funds rate to {rate}.').replace(b'</p><p>The Committee',
            b'</p><p>For release at 2:00 p.m. EDT</p><p>The Committee')

    def provider(task, request, timeout, event):
        transport_receipt(event)
        operation = request.full_url.rsplit('/', 1)[-1]
        params = json.loads(request.data)
        if operation == 'get_trade_dates':
            code = '000300.SH' if params['marketcode'] == MARKETS['SH'] else 'HSI.HI'
            return dict(errorcode=0, tables=dict(time=list(days[code])))
        assert operation == 'cmd_history_quotation'
        code = params['codes']
        assert params['startdate'] <= days[code][0] <= days[code][1] <= params['enddate']
        return dict(errorcode=0, tables=[dict(thscode=code, time=list(days[code]),
            table=dict(close=[100, 101] if code == '000300.SH' else [200, 199]))])

    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True,
                          source_credentials={'ifind': {'access_token': 'fixture-only'}})
    try:
        with (patch('researchhelper.engine.now', return_value='2022-05-05T18:20:00+08:00'),
              patch('researchhelper.source_transport.official_html', side_effect=fed),
              patch.object(agent.collector, '_http_json', side_effect=provider),
              patch('socket.socket.connect', side_effect=AssertionError('Offline calendar and prices'))):
            measure = ('前一交易日和首个当地交易日的收盘点位和涨跌幅' if levels else '首个当地交易日收盘表现')
            task = agent.create(f'核对美联储2022年5月4日议息后沪深300指数和恒生指数{measure}，生成研究报告。',
                                research_mode='current')
            result = agent.start(task['id'])
        assert result['status'] == '已完成' and result['ledger']['used']['model_calls'] == 0
        asserted = result['questions'][0]['event_market_answer']['windows']
        assert {item['codes'][0]: (item['start'], item['end']) for item in asserted.values()} == days
        assert '收盘点位为' not in result['draft_report']['conclusion']
        saved = archive.report(task['id'], result['version'])
        content = saved['content']
        if levels:
            from researchhelper.market_calendar import resolve_market_date_reference

            with patch('socket.socket.connect', side_effect=AssertionError('Date scope must be local')):
                cases = [
                    ('沿用上一轮的日期区间，核对000300.SH的收盘点位。',
                     dict(startdate='2022-04-29', enddate='2022-05-05')),
                    ('沿用上一轮的首日交易窗口，核对HSI.HI的收盘点位。',
                     dict(startdate='2022-05-04', enddate='2022-05-05')),
                    ('沿用上一轮的日期区间，核对000300.SH和HSI.HI的收盘点位。', {}),
                    ('沿用上一轮的首日收盘日期，核对000300.SH和HSI.HI的收盘点位。',
                     dict(startdate='2022-05-05', enddate='2022-05-05')),
                ]
                for question, dates in cases:
                    followup = agent.follow_up(task['id'], question, start=False)
                    assert followup['conversation_context']['market_date_reference'] == dates
                    assert not followup['source_records']
                damaged = deepcopy(saved)
                damaged['content']['event_market_replay']['events'].clear()
                assert resolve_market_date_reference(followup, result, followup['objects'],
                                                     read_report=lambda *_: damaged) == {}
                assert archive.report(task['id'], result['version']) == saved
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(render_html(content, ROOT, profile=profile))
            references = page.xpath('//main//a[@data-calculation-ref]/@data-calculation-inputs')
            assert {tuple(value.split()) for value in references} == {('D1', 'D2'), ('D3', 'D4')}
            paper = page.find('.//main').text_content()
            assert '沪深300指数上涨1.00%' in paper and '恒生指数下跌0.50%' in paper
            core = page.get_element_by_id('summary')
            if levels:
                assert '2022-04-29收盘' in core.text_content() and '2022-05-04收盘' in core.text_content()
                assert {link.get('data-observation-id') for link in core.xpath('.//a[@data-observation-id]')} == {
                    'D1', 'D2', 'D3', 'D4'}
                assert {link.text_content() for link in core.xpath('.//a[@data-calculation-ref]')} == {'下跌0.50%', '上涨1.00%'}
                forged = deepcopy(content)
                forged['event_market_replay']['events'].clear()
                forged['content_hash'] = fingerprint({key: value for key, value in forged.items() if key != 'content_hash'})
                rejected = html.document_fromstring(render_html(forged, ROOT, profile=profile)).get_element_by_id('summary')
                assert not rejected.xpath('.//a[@data-observation-id or @data-calculation-ref]')
            else:
                assert not core.xpath('.//a[@data-observation-id]')
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('missing_short_yield,extra,with_model', [
    (False, '', False),
    (True, '', False),
    (False, '另查最新美国非农就业人数。', True),
    (False, '还要给出纳斯达克100的年度收益率。', True),
    (False, '并注明最新美国CPI同比。', False),
])
def test_fomc_treasury_curve_reads_both_tenors_on_the_us_date_and_replays_exact_bps(tmp_path, missing_short_yield,
                                                                                extra, with_model):
    from researchhelper.draft_analysis import interpretation_context
    from researchhelper.draft_readout import verified_event_market_answer
    from researchhelper.evidence import validate_source_request
    from researchhelper.treasury_rates import OPERATION, TREASURY_FEED, requested_series, source_url
    from researchhelper.draft_visuals import _calculation_dependencies, logic_figure_plan

    question = '美联储最近一次议息后，两年期和十年期美债收益率怎么走？结合期限利差写一份研究报告'
    question += extra or '。'
    calls = []
    phases = []
    csv = ('observation_date,DGS2,DGS10\n2026-09-14,4.55,4.82\n2026-09-15,4.70,4.99\n'
           f'2026-09-16,{"" if missing_short_yield else "4.67"},5.05\n2026-09-17,9.99,9.99\n')

    def sent(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def fed(task, url, started, timeout, event, **options):
        sent(event)
        calls.append(url)
        return fomc_transport()(task, url).replace(
            b'</p><p>The Committee', b'</p><p>For release at 2:00 p.m. EDT</p><p>The Committee')

    def h15(task, parameters, started, timeout, event, **options):
        sent(event)
        calls.append(parameters)
        assert validate_source_request(task, 'official', OPERATION, parameters) == parameters
        if parameters.get('feed') == TREASURY_FEED:
            assert missing_short_yield
            raise ContractError('该验收场景的两个官方渠道均缺少同窗短端读数')
        with pytest.raises(ContractError):
            validate_source_request(task, 'official', OPERATION, dict(parameters, end='2026-09-17'))
        return dict(url=source_url(parameters), original_text=csv, original_sha256=sha256(csv.encode()).hexdigest())

    def reason(task, messages, *, phase, delivery=False, **options):
        assert isinstance(calls[-1], dict) and calls[-1]['series'] == ['DGS2', 'DGS10']
        phases.append(phase)
        charge(task['ledger'], 'model_calls', 1, delivery=delivery)
        return '{"data_requests":[]}' if phase == 'draft_plan' else '{}'

    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True,
                          model=SimpleNamespace(reason=reason) if with_model else None)
    try:
        with (patch('researchhelper.source_transport.official_html', side_effect=fed),
              patch('researchhelper.source_transport.official_h15_treasury_yields', side_effect=h15),
              patch('researchhelper.engine.now', return_value='2026-09-19T12:00:00+08:00'),
              patch('socket.socket.connect', side_effect=AssertionError('No external requests'))):
            task = agent.create(question, research_mode='current', entry='事件')
            assert requested_series(task) == ('DGS2', 'DGS10')
            if extra:
                assert not direct_readout(task)
                assert direct_readout(task, policy_without_model=True)[0] == 'policy_inputs'
            else:
                assert direct_readout(task)[0] == 'policy_context'
            result = agent.start(task['id'])
        primary = dict(series=['DGS2', 'DGS10'], start='2026-09-12', end='2026-09-16')
        expected = [primary, dict(primary, feed=TREASURY_FEED)] if missing_short_yield else [primary]
        assert [call for call in calls if isinstance(call, dict)] == expected
        assert result.get('delivery') and result['ledger']['used']['model_calls'] == (2 if with_model else 0)
        frozen = archive.report(task['id'], 1)['content']
        draft = result['draft_report']
        facts = [row for row in draft['facts'] if row['field'] == 'treasury_yield']
        assert {row['period'] for row in facts} == {'2026-09-15', '2026-09-16'}
        assert {row['unit'] for row in facts} == {'%'}
        assert all(rule['id'] != 'financial_period_scope' for rule in interpretation_context(result, facts)['rules'])
        deltas = {row['code']: float(row['exact']) for row in draft['calculations'] if row.get('comparison_kind') == 'treasury_event_move'}
        if extra:
            assert result['run_mode'] == ('model' if with_model else 'direct')
            assert phases == (['draft_plan', 'draft_report'] if with_model else [])
            assert deltas == {'DGS2': -3.0, 'DGS10': 6.0}
            assert result['status'] == '部分完成' and result['questions'][0]['status'] != '已回答'
            assert 'event_market_answer' not in result['questions'][0]
            assert any('只覆盖本题的一部分' in gap for gap in result['gaps'])
            return
        if missing_short_yield:
            assert result['status'] == '部分完成' and deltas == {'DGS10': 6.0}
            assert 'event_market_answer' not in result['questions'][0]
            for profile in ('standard', 'detailed'):
                tree = html.document_fromstring(design(frozen, ROOT, profile=profile)['html'])
                risk = tree.get_element_by_id('risk').text_content()
                assert '判断2年期美债收益率的议息日变动' in risk
                assert '期限利差方向须用两个期限' in risk
                assert '10年期美债收益率' in tree.get_element_by_id('summary').text_content()
            return
        assert result['status'] == '已完成', result.get('gaps')
        answer = verified_event_market_answer(result, draft)
        assert result['questions'][0]['event_market_answer'] == answer
        assert answer['windows']['us_treasury'] == dict(codes=['DGS2', 'DGS10'], start='2026-09-15', end='2026-09-16')
        assert deltas == {'DGS2': -3.0, 'DGS10': 6.0}
        assert [float(row['exact']) for row in draft['calculations'] if row.get('comparison_kind') == 'treasury_term_spread'] == [29, 38]
        assert [float(row['exact']) for row in draft['calculations'] if row.get('comparison_kind') == 'treasury_curve_shift'] == [9]
        assert {calc['id'] for calc in draft['calculations']} <= _calculation_dependencies(frozen).keys()
        revised = deepcopy(frozen)
        next(row['snapshot'] for row in revised['source_records'] if row['operation'] == OPERATION)['original_text'] += '\n'
        assert not set(_calculation_dependencies(revised)) & {calc['id'] for calc in draft['calculations']}
        assert not logic_figure_plan(frozen)
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(design(frozen, ROOT, profile=profile)['html'])
            main = page.find('.//main').text_content()
            assert '9个基点' in main and '9.99%' not in main
            assert '10年期与2年期利差' in main or '10年期减2年期的利差' in main
            addresses = page.xpath('//footer[contains(@class,"report-source-line")]//a/@href')
            assert {"https://www.federalreserve.gov"+SEPTEMBER, source_url(calls[-1])} <= set(addresses)

        from researchhelper.draft_numeric_review import review_draft_quantities
        from researchhelper.drafts import compose, normalize_report, source_binding

        calculated = draft['calculations']
        period = '9月15日至16日，'
        proposal = dict(title='议息日的美债敞口', report_scope='research',
            conclusion=period+'2年期和10年期美债收益率分别变动-3个和6个基点。',
            logics=[dict(title='长短端收益率方向分化',
                         analysis=period+'2年期美债收益率由4.70%降至4.67%，10年期由4.99%升至5.05%。',
                         data_refs=[row['id'] for row in facts],
                         calculation_refs=[row['id'] for row in calculated[:2]]),
                    dict(title='利差扩大与久期回报分开判断',
                         analysis=period+'10年期与2年期美债利差由29个扩大至38个基点。'
                                  '未来如果利差收窄9个基点，则原判断需要复核。',
                         data_refs=[row['id'] for row in facts])])
        for wrong in (period+'2年期美债收益率上行6个基点。',
                      period+'10年期美债收益率下行6个基点。',
                      '9月14日至16日，10年期美债收益率上行6个基点。',
                      '9月15日，2年期美债收益率为4.99%。',
                      '9月15日，10年期与2年期美债利差为38个基点。',
                      period+'10年期与2年期美债利差收窄9个基点。',
                      period+'10年期与2年期美债利差由29个基点收窄至38个基点。',
                      period+'10年期美债收益率由4.99%降至5.05%。',
                      period+'10年期美债收益率由4.99%升至5.06%。',
                      period+'10年期与2年期美债利差由29个扩大至39个基点。',
                      '9月16日，2年期减10年期美债利差为38个基点。',
                      '9月16日，10年期美债实际收益率为5.05%。',
                      period+'2年期和10年期美债收益率分别变动6个和-3个基点。',
                      period+'2年期和10年期美债收益率分别变动-3个和9个基点。'):
            incorrect = dict(title=proposal['title'], conclusion=wrong, logics=[])
            bindings = {}
            edits = review_draft_quantities(result, incorrect, facts, calculated, quantity_links=bindings)
            assert any(item['reason'] == 'draft_quantity_unsubstantiated' for item in edits), wrong
            assert not bindings, (wrong, bindings)

        mixed = dict(title=proposal['title'], logics=[], conclusion=period +
                     '2年期美债收益率下行6个基点，10年期美债收益率上行6个基点。')
        bindings = {}
        assert review_draft_quantities(result, mixed, facts, calculated, quantity_links=bindings)
        assert [link['calculation_refs'] for link in bindings['conclusion']['links']] == [[calculated[1]['id']]]
        assert '10年期美债收益率上行6个基点' in mixed['conclusion']

        normalized = normalize_report(proposal, result, facts, original_excerpts=retained_public_excerpts(result))
        normalized.update(facts=facts, calculations=calculated, origin='host', source_binding=source_binding(result))
        authored = compose(dict(result, draft_report=normalized))
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(design(authored, ROOT, profile=profile)['html'])
            summary = page.get_element_by_id('summary')
            logic = page.get_element_by_id('logic-1')
            assert len(summary.xpath('.//a[@data-calculation-ref]')) == 2
            assert len(logic.xpath('.//p//a[@data-observation-id]')) == 4
            assert len(page.get_element_by_id('logic-2').xpath('.//p//a[@data-calculation-ref]')) == 2
            assert '未来如果利差收窄9个基点' in page.find('.//main').text_content()
            if profile == 'standard':
                assert not logic.xpath('.//p//a[@data-calculation-ref]')
                assert '缺少可核对' not in page.find('.//main').text_content()
        changed_source = deepcopy(authored)
        next(row for row in changed_source['source_records'] if row['operation'] == OPERATION)['snapshot']['original_text'] += '\n'
        changed_source['content_hash'] = fingerprint({k: v for k, v in changed_source.items() if k != 'content_hash'})
        changed_page = html.document_fromstring(design(changed_source, ROOT)['html'])
        assert not changed_page.get_element_by_id('summary').xpath('.//a[@data-calculation-ref]')
        assert not changed_page.get_element_by_id('logic-1').xpath('.//p//a[@data-observation-id]')
    finally:
        agent.close_runtime()


def test_dated_curve_change_still_opens_research_when_the_question_asks_for_explanation(session):
    question = ('围绕美联储2025年9月17日议息，比较会前与当天的2年期和10年期美债收益率及期限利差。'
                '基于FOMC原文与H.15公开数据，分析降息能否解释曲线变化、期限敞口如何区分。')
    task = session.create(question, entry='事件', research_mode='current')
    scope = research_fomc_rate_request(task)
    assert scope and scope['dates'] == ('2025-09-17',)
    assert direct_readout(task) is None

    comparison = session.create('美联储2025年9月17日议息当天，两年期和十年期美债收益率如何变化？',
                                entry='事件', research_mode='current')
    assert direct_readout(comparison)[0] == 'policy_context'
    hypothetical = session.create('如果美联储2025年9月17日议息，分析美债收益率变化。',
                                  entry='事件', research_mode='current')
    assert research_fomc_rate_request(hypothetical) is None


@pytest.mark.parametrize('suffix', ('取30年期美债收益率。', '只用iFinD。', '看盘中行情。', '用实际收益率。'))
def test_unavailable_or_excluded_treasury_series_are_not_substituted(session, suffix):
    from researchhelper.treasury_rates import requested_series

    task = session.create('最近一次美联储议息后，美债收益率怎么走？'+suffix, research_mode='current')
    assert not requested_series(task)


@pytest.mark.parametrize(('terms', 'expected'), [
    ('研究沪深300指数收盘表现，不要港股。', {'mainland': ['000300.SH']}),
    ('研究沪深300指数收盘表现，不要港股任何数据。', {'mainland': ['000300.SH']}),
    ('研究沪深300指数收盘表现，不看港股、不看券商板块。', {'mainland': ['000300.SH']}),
    ('研究沪深300指数收盘表现，港股只给政策传导。', {'mainland': ['000300.SH']}),
    ('A股只分析政策传导，港股科技请取首个交易日收盘表现。', {'hong_kong': ['HSTECH.HI', 'HSI.HI']}),
    ('核对恒生科技指数首个交易日收盘表现，不要查询恒生指数，也不查沪深300指数。', {'hong_kong': ['HSTECH.HI']}),
    ('核对沪深300指数首个交易日收盘，不看港股估值。', {'mainland': ['000300.SH']}),
    ('比较沪深300指数与恒生指数的表现，不查行情。', {}),
    ('分析沪深300指数与恒生指数，只给政策传导。', {}),
    ('比较沪深300指数与恒生指数的收盘表现，不查恒生指数和沪深300指数。', {}),
    ('比较恒生指数与沪深300指数的收盘表现，不查港股估值。', {'hong_kong': ['HSI.HI'], 'mainland': ['000300.SH']}),
    ('核对港股和000300.SH首个交易日收盘。', {'hong_kong': ['HSI.HI'], 'mainland': ['000300.SH']}),
    ('核对港股和000001.SH首个交易日收盘。', {'hong_kong': ['HSI.HI'], 'mainland': ['000001.SH']}),
    ('核对港股和沪指首个交易日收盘。', {'hong_kong': ['HSI.HI'], 'mainland': ['000001.SH']}),
    ('对照港股券商板块与沪深300指数收盘。', {'hong_kong': ['HSI.HI'], 'mainland': ['000300.SH']}),
    ('分别核对香港券商板块、内地的券商和000300.SH收盘。', {'mainland': ['399975.SZ', '000300.SH']}),
    ('核对港股和000300.SH首个交易日收盘，不查000300.SH。', {'hong_kong': ['HSI.HI']}),
    ('核对恒生科技ETF首个交易日的收盘表现。', {}),
    ('核对恒生科技ETF（513180.SH）首个交易日的收盘表现。', {'mainland': ['513180.SH']}),
    ('核对港股科技ETF（513180.SH）和恒生科技指数首个交易日收盘。',
     {'mainland': ['513180.SH'], 'hong_kong': ['HSTECH.HI', 'HSI.HI']}),
    ('核对沪深300ETF510300.SH首个交易日的收盘表现。', {'mainland': ['510300.SH']}),
    ('核对贵州茅台600519.SH首个交易日收盘表现。', {'mainland': ['600519.SH']}),
    ('核对沪深300指数首个交易日收盘表现，不查恒生科技ETF（513180.SH）的首个交易日收盘。',
     {'mainland': ['000300.SH']}),
    ('核对港股互联网ETF首个交易日收盘表现。', {}),
    ('核对港股互联网ETF（513180.SH）首个本地交易日收盘。', {'mainland': ['513180.SH']}),
    ('核对港股互联网ETF和恒生科技指数首个当地交易日收盘。', {'hong_kong': ['HSTECH.HI', 'HSI.HI']}),
    ('核对恒生科技指数挂钩的ETF首个交易日收盘。', {}),
    ('比较513180.SH和510300.SH首个当地交易日收盘。', {'mainland': ['513180.SH', '510300.SH']}),
    ('核对恒生科技ETF（513180.SH）首个交易日收盘，另外比较510300.SH过去一个月的收盘走势。',
     {'mainland': ['513180.SH']}),
    ('核对513180.SH首个交易日收盘，而且看沪深300指数近20日的走势。', {'mainland': ['513180.SH']}),
])
def test_event_window_exclusions_preserve_other_scopes(session, terms, expected):
    from researchhelper.event_market import requested_markets

    task = session.create('这次美联储议息后，'+terms, research_mode='current')
    assert requested_markets(task) == expected


def test_event_scope_upgrade_keeps_old_research_bounds_and_fingerprints(session):
    from researchhelper.event_market import READING_POLICY, requested_markets
    from researchhelper.planning import input_fingerprint

    task = session.create('这次美联储议息后，分析沪深300指数首个交易日的收盘表现，不看港股。', research_mode='current')
    old = dict(task, **{READING_POLICY: 3})
    assert requested_markets(old) == {'hong_kong': ['HSI.HI'], 'mainland': ['000300.SH']}
    assert input_fingerprint(old) == input_fingerprint(dict(old, **{READING_POLICY: 2}))
    assert input_fingerprint(old) != task['input_hash'] == input_fingerprint(task)


def test_event_identity_upgrade_preserves_archived_scope(session):
    from researchhelper.event_market import MARKET_EXCLUSION_VERSION, READING_POLICY, requested_markets
    from researchhelper.planning import input_fingerprint

    task = session.create('这次美联储议息后，核对港股和000300.SH首个交易日收盘。', research_mode='current')
    old = dict(task, **{READING_POLICY: MARKET_EXCLUSION_VERSION})
    assert requested_markets(old) == {'hong_kong': ['HSI.HI']}
    assert requested_markets(task) == {'hong_kong': ['HSI.HI'], 'mainland': ['000300.SH']}
    assert input_fingerprint(old) != task['input_hash'] == input_fingerprint(task)


def test_event_fund_window_upgrade_retains_previous_scope(session):
    from researchhelper.event_market import MARKET_IDENTITY_VERSION, READING_POLICY, requested_markets
    from researchhelper.planning import input_fingerprint

    task = session.create('这次美联储议息后，核对恒生科技ETF（513180.SH）首个交易日的收盘表现。',
                          research_mode='current')
    old = dict(task, **{READING_POLICY: MARKET_IDENTITY_VERSION})
    assert requested_markets(old) == {'hong_kong': ['HSTECH.HI', 'HSI.HI']}
    assert requested_markets(task) == {'mainland': ['513180.SH']}
    assert input_fingerprint(old) != task['input_hash'] == input_fingerprint(task)


def test_event_horizon_upgrade_preserves_v6_recorded_targets(session):
    from researchhelper.event_market import READING_POLICY, SECURITY_WINDOW_VERSION, requested_markets
    from researchhelper.planning import input_fingerprint

    task = session.create('这次美联储议息后，核对513180.SH首个交易日收盘，另外比较510300.SH过去一个月走势。',
                          research_mode='current')
    prior = dict(task, **{READING_POLICY: SECURITY_WINDOW_VERSION})
    assert requested_markets(prior) == {'mainland': ['513180.SH', '510300.SH']}
    assert requested_markets(task) == {'mainland': ['513180.SH']}
    assert input_fingerprint(prior) != task['input_hash'] == input_fingerprint(task)


def test_event_first_session_inherits_the_two_explicit_listings(session):
    from researchhelper.event_market import CASH_CLOSE_LEVEL_VERSION, HK_LISTED_MARKET, READING_POLICY, requested_markets
    from researchhelper.planning import input_fingerprint
    from researchhelper.treasury_rates import requested_series

    task = session.create(FOMC_LISTED_RESEARCH, research_mode='current')
    assert requested_markets(task) == {'mainland': ['601318.SH'], HK_LISTED_MARKET: ['02318.HK']}
    assert requested_series(task) == ('DGS2', 'DGS10')
    prior = dict(task, **{READING_POLICY: CASH_CLOSE_LEVEL_VERSION})
    assert requested_markets(prior) == {}
    assert input_fingerprint(prior) != task['input_hash'] == input_fingerprint(task)


@pytest.mark.parametrize('extra', ('', '分析冲击的因果。', '并核对议息日10年期实际收益率。'))
def test_cash_and_nominal_yield_readouts_compose_only_for_bounded_questions(session, extra):
    task = session.create(FOMC_LISTED_READOUT+extra, research_mode='current')
    resolved = direct_readout(task)
    assert (resolved is not None and resolved[0] == 'policy_context') == (not extra)


@pytest.mark.parametrize(('scope', 'expected'), (
    ('核对600000.SH首个交易日收盘涨跌幅。', {'mainland': ['600000.SH']}),
    ('核对两地首个交易日估值与盘中价格。', {}),
    ('再看FOMC对600000.SH和00700.HK的影响。核对两地首个交易日未复权收盘涨跌幅。', {}),
    ('排除02318.HK。核对两地首个交易日未复权收盘涨跌幅。', {}),
    ('不查行情，只解释传导。核对两地首个交易日未复权收盘涨跌幅。', {}),
))
def test_event_first_session_does_not_guess_ambiguous_references(session, scope, expected):
    from researchhelper.event_market import requested_markets

    task = session.create('研究2026年12月9日FOMC对601318.SH和02318.HK的影响。'+scope, research_mode='current')
    assert requested_markets(task) == expected


def test_hong_kong_listings_require_exact_codes_and_keep_only_explicit_benchmarks(session):
    from researchhelper.event_market import (HK_LISTED_MARKET, PRICE_TREND_VERSION, READING_POLICY,
                                             price_trend_scopes, requested_markets)

    task = session.create('这次美联储议息后，核对港股科技公司腾讯0700.HK和盈富ETF2800.HK首个当地交易日收盘，'
                          '只比较恒生指数，另外查看00700.HK和510300.SH过去一个月收盘走势。', research_mode='current')
    assert requested_markets(task) == {'hong_kong': ['HSI.HI'], HK_LISTED_MARKET: ['00700.HK', '02800.HK']}
    assert requested_markets(dict(task, **{READING_POLICY: PRICE_TREND_VERSION})).get(HK_LISTED_MARKET) is None
    assert {scope['market']: scope['codes'] for scope in price_trend_scopes(task)} == {
        'mainland': ['510300.SH'], HK_LISTED_MARKET: ['00700.HK']}
    standalone = session.create('这次美联储议息后，核对港股科技公司腾讯0700.HK首个交易日收盘表现。', research_mode='current')
    assert requested_markets(standalone) == {HK_LISTED_MARKET: ['00700.HK']}


@pytest.mark.parametrize(('question', 'pairs'), [
    ('核对腾讯0700.HK和恒生科技指数首个交易日收盘，以恒生指数为基准。',
     [('00700.HK', 'HSI.HI'), ('HSTECH.HI', 'HSI.HI')]),
    ('核对600000.SH和腾讯0700.HK首个当地交易日收盘，以沪深300指数为基准，以恒指为基准。',
     [('600000.SH', '000300.SH'), ('00700.HK', 'HSI.HI')]),
    ('核对600000.SH首个交易日收盘，以平安银行（000001.SZ）为对照。', [('600000.SH', '000001.SZ')]),
    ('核对腾讯0700.HK首个交易日收盘相对沪深300的涨跌。', [('00700.HK', '000300.SH')]),
    ('核对腾讯0700.HK首个交易日收盘，不以恒生指数为基准。', []),
    ('核对腾讯0700.HK首个交易日收盘，另外核对腾讯0700.HK过去一个月相对恒生指数的收盘表现。', []),
])
def test_event_benchmarks_are_bound_to_the_requested_window_and_subjects(session, question, pairs):
    from researchhelper.event_market import MAINLAND_STOCK_VERSION, READING_POLICY, named_event_benchmarks, requested_markets

    task = session.create('这次美联储议息后，'+question, research_mode='current')
    assert named_event_benchmarks(task, requested_markets(task)) == pairs
    archived = dict(task, **{READING_POLICY: MAINLAND_STOCK_VERSION})
    assert not named_event_benchmarks(archived, requested_markets(archived))


@pytest.mark.parametrize(('question', 'direct'), [
    ('核对腾讯（0700.HK）首日收盘价。', True),
    ('比较600000.SH和000001.SZ第1个交易日收盘涨跌。', True),
    ('分别核对浦发银行（600000.SH）和腾讯控股（00700.HK）前一交易日与首个当地交易日的收盘价和涨跌幅。', True),
    ('核对浦发银行（600000.SH）首个当地交易日的收盘价，以港元计价。', False),
    ('核对浦发银行（600000.SH）首个当地交易日相对平安银行（000001.SZ）的收盘涨跌。', True),
    ('港股科技和A股券商开市第一天收盘表现怎么样？分别跟恒生指数和沪深300指数比较收盘表现。', True),
    ('核对513180.SH首个交易日收盘表现，另外查看510300.SH过去一个月收盘走势。', True),
    ('核对腾讯0700.HK首个交易日的收盘表现，再分析议息能否解释这次涨跌。', False),
    ('核对腾讯0700.HK首个交易日的收盘表现，并给出能否参与的策略。', False),
    ('核对浦发银行（600000.SH）首个交易日收盘表现、境内市盈率（600000.SH）。', False),
    ('核对浦发银行（600000.SH）首个交易日收盘表现，列出下一期净利润（600000.SH）。', False),
    ('核对浦发银行（600000.SH）首个交易日的收盘表现和利率变动，解释驱动。', False),
    ('核对腾讯0700.HK首个当地交易日收盘表现，另外计算近20日相对恒生指数的涨跌幅。', False),
    ('核对腾讯0700.HK首个当地交易日收盘表现，港股只给政策传导。', False),
    ('核对腾讯和恒生科技ETF首个当地交易日的收盘表现。', False),
    ('核对腾讯0700.HK首个当地交易日收盘表现。仅用iFinD。', False),
    ('核对腾讯0700.HK首个当地交易日收盘表现，分析远期资金动向（00700.HK）。', False),
])
def test_configured_model_bypasses_only_the_covered_cash_session_question(session, question, direct):
    from researchhelper.event_market import NAMED_BENCHMARK_VERSION, READING_POLICY

    task = session.create('这次美联储议息后，'+question, research_mode='current')
    selected = direct_readout(task)
    assert bool(selected and selected[0] == 'policy_context') is direct
    assert ('direct_report' in session.tools(task['id'], scope='acquisition')) is direct
    archived = dict(task, **{READING_POLICY: NAMED_BENCHMARK_VERSION})
    assert direct_readout(archived) is None


def test_meeting_date_is_distinct_from_a_literal_quote_date(session):
    from researchhelper.event_market import CASH_SESSION_READOUT_VERSION, READING_POLICY
    from researchhelper.market_calendar import stated_market_points

    primary = ('2026年9月16日美联储议息后，核对浦发银行（600000.SH）和腾讯控股（00700.HK）'
               '首个当地交易日的收盘价。')
    task = session.create(primary, research_mode='current')
    assert not stated_market_points(task)
    archived = dict(task, **{READING_POLICY: CASH_SESSION_READOUT_VERSION})
    assert {point[1] for point in stated_market_points(archived)} == {date(2026, 9, 16)}
    comparison = session.create(primary + '另外核对600000.SH在2026年9月16日的收盘价。', research_mode='current')
    assert stated_market_points(comparison) == {('600000.SH', date(2026, 9, 16), 'close', 'q1')}


@pytest.mark.parametrize(('mode', 'hsi_first', 'hsi_last'), [
    ('wider_loss', '30000', '29700'),
    ('equal', '30000', '29400'),
    ('tiny_difference', '30000', '29401'),
    ('missing', '30000', None),
    ('foreign_currency', '30000', '29700'),
])
def test_named_benchmark_report_uses_four_exact_closes_or_retains_absolute_change(tmp_path, mode, hsi_first, hsi_last):
    from researchhelper.draft_visuals import _calculation_dependencies
    from researchhelper.event_market import OPERATION
    from researchhelper.hkex_quotes import snapshot_from_original

    days = ('2026-09-16', '2026-09-17')
    listed_receipts = []

    def sent(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def fed(task, url, started, timeout, event, **options):
        sent(event)
        return fomc_transport()(task, url).replace(b'</p><p>The Committee',
            b'</p><p>For release at 2:00 p.m. EDT</p><p>The Committee')

    def published_index(task, codes, started, timeout, event, **options):
        sent(event)
        assert codes == ['HSI.HI']
        raw = json.dumps(dict(code=0, data=[dict(indexCode='00001.00', indexName='Hang Seng Index',
            valueHistory=[dict(date=day, close=close) for day, close in zip(days, (hsi_first, hsi_last), strict=True) if close])]))
        return dict(url=close_history_url(codes), original_text=raw, original_sha256=sha256(raw.encode()).hexdigest())

    def cash_market(task, params, started, timeout, event, **options):
        sent(event)
        listed_receipts.append(params['day'])
        close = '400' if params['day'] == days[0] else '392'
        raw = hkex_report_fixture(params['day'], ['700 TENCENT HKD 399 401 405 200', f'           {close} 400 398 80,000'])
        return snapshot_from_original(raw, params)

    def preferred(task, request, timeout, event):
        assert mode == 'foreign_currency'
        params = json.loads(request.data)
        sent(event)
        assert request.full_url.endswith('/cmd_history_quotation')
        if params['codes'] == 'HSI.HI':
            return dict(errorcode=0, tables=[dict(thscode='HSI.HI', time=list(days),
                table=dict(close=[int(hsi_first), int(hsi_last)]))])
        assert params['codes'] == '00700.HK' and params['functionpara']['Currency'] == 'RMB'
        return dict(errorcode=0, inputParams=dict(Currency='RMB'), tables=[dict(thscode='00700.HK',
            time=list(days), table=dict(close=[400, 392]))])

    archive = ResearchArchive(tmp_path)
    def unexpected_model(*args, **options):
        pytest.fail('A fixed price comparison must not dispatch the configured model')

    agent = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True,
                          model=SimpleNamespace(reason=unexpected_model))
    if mode == 'foreign_currency':
        agent.source_credentials = {'ifind': {'access_token': 'offline-fixture-token'}}
    try:
        with (patch('researchhelper.source_transport.official_html', side_effect=fed),
              patch('researchhelper.source_transport.official_hsi_history', side_effect=published_index),
              patch('researchhelper.source_transport.official_hkex_day_close', side_effect=cash_market),
              patch.object(agent.collector, '_http_json', side_effect=preferred),
              patch('socket.socket.connect', side_effect=AssertionError('验收不访问网络')),
              patch('researchhelper.engine.now', return_value='2026-09-19T05:10:00+08:00')):
            currency = '按人民币计价核对' if mode == 'foreign_currency' else '核对'
            task = agent.create(f'2026年9月16日美联储议息后，{currency}腾讯（00700.HK）首个当地交易日的收盘表现，'
                                '以恒生指数为基准，比较两者的涨跌。', research_mode='current')
            result = agent.start(task['id'])
        assert result['run_mode'] == 'direct' and result['ledger']['used']['model_calls'] == 0
        assert listed_receipts == ([] if mode == 'foreign_currency' else list(days))
        frozen = archive.report(task['id'], 1)['content']
        spread = [row for row in frozen['draft']['calculations'] if row.get('requested_benchmark')]
        complete = mode not in ('missing', 'foreign_currency')
        assert result['status'] == ('已完成' if complete else '部分完成'), result.get('gaps')
        assert len(spread) == int(complete)
        if complete:
            comparison, = spread
            assert result['questions'][0]['event_market_answer']['relative_comparisons'][0]['calculation_ref'] == comparison['id']
            assert comparison['id'] in _calculation_dependencies(frozen)
            altered = deepcopy(frozen)
            basis = next(row for row in altered['source_records'] if row['operation'] == OPERATION)
            altered['event_market_replay']['events'].pop(basis['id'])
            assert comparison['id'] not in _calculation_dependencies(altered)
        else:
            assert 'event_market_answer' not in result['questions'][0]
            assert any('00700.HK与恒生指数缺少同口径' in reason for reason in result['gaps'])
        for profile in ('standard', 'detailed'):
            tree = html.document_fromstring(design(frozen, ROOT, profile=profile)['html'])
            report = tree.find('.//main').text_content()
            assert '00700.HK下跌2.00%' in report
            assert tree.xpath('//main/section[@id][last()]/@id') == ['risk']
            if complete:
                summary = tree.get_element_by_id('summary')
                link, = summary.xpath('.//a[@data-calculation-ref=$ref]', ref=comparison['id'])
                expected = {'wider_loss': '低1.00个百分点', 'equal': '涨跌幅持平',
                            'tiny_difference': '略低，差距不足0.01个百分点'}
                assert link.text_content() == expected[mode]
                targets = tree.get_element_by_id(link.get('href')[1:]).xpath('.//tr[@data-observation-id]')
                assert [row.get('data-observation-id') for row in targets] == comparison['data_refs']
                assert all(token in ''.join(row.text_content() for row in targets) for token in ('400', '392', *days, hsi_first, hsi_last))
            else:
                assert '00700.HK与恒生指数缺少同口径的收盘比较' in report
    finally:
        agent.close_runtime()


def test_event_stock_fallback_is_bound_to_code_window_and_source(session):
    from researchhelper import event_market
    from researchhelper.mainland_quotes import STOCK_DAILY, validate_stock_request

    wording = ('这次美联储议息后，核对600000.SH和00700.HK首个当地交易日收盘，'
               '另外查看000001.SZ从2026年9月10日至2026年9月21日的收盘走势。')
    task = session.create(wording, research_mode='current')
    task['cutoff'] = '2026-09-22T17:00:00+08:00'
    release = datetime.fromisoformat('2026-09-17T02:00:00+08:00')
    with patch.object(event_market, 'policy_release_time', return_value=release):
        primary, trend = event_market.price_request_scopes(task, 'mainland')
        assert primary['stock_codes'] == ['600000.SH'] and trend['stock_codes'] == ['000001.SZ']
        for code in ('600000.SH', '000001.SZ'):
            validate_stock_request(task, {'ts_code': code})
        for code in ('600519.SH', '001001.SZ', '00700.HK'):
            with pytest.raises(ContractError):
                validate_stock_request(task, {'ts_code': code})
        record = dict(source='official', operation=STOCK_DAILY, parameters={'ts_code': '000001.SZ'})
        assert not event_market.record_matches_price_scope(record, primary)
        assert event_market.record_matches_price_scope(record, trend)
        old = dict(task, **{event_market.READING_POLICY: event_market.HOLIDAY_WINDOW_VERSION})
        with pytest.raises(ContractError, match='未授权'):
            validate_stock_request(old, {'ts_code': '600000.SH'})
        for restriction in ('仅用iFinD。', '禁止联网。', '统一换算成美元。'):
            limited = session.create(wording + restriction, research_mode='current')
            limited['cutoff'] = task['cutoff']
            with pytest.raises(ContractError):
                validate_stock_request(limited, {'ts_code': '600000.SH'})


def test_stock_event_uses_first_open_session_after_a_published_holiday(session):
    from researchhelper.event_market import market_scopes, matched_sessions

    task = session.create('美联储议息后，核对600000.SH首个当地交易日收盘表现。', research_mode='current')
    task['cutoff'] = '2026-10-09T16:00:00+08:00'
    release = datetime.fromisoformat('2026-10-01T02:00:00+08:00')
    with patch('researchhelper.event_market.policy_release_time', return_value=release):
        scope = market_scopes(task)['mainland']
    rows = [dict(code='600000.SH', field='close', unit='元/股', source='official', artifact_id='stock',
                 period=day, value=price, raw_value=str(price))
            for day, price in [('2026-09-30', 10), ('2026-10-08', 11), ('2026-10-09', 12)]]
    assert matched_sessions(scope, rows, task=task)['600000.SH'][:2] == ('2026-09-30', '2026-10-08')
    assert matched_sessions(scope, [rows[0], rows[2]], task=task) == {}


@pytest.mark.parametrize('route', ('ifind', 'auth_failed', 'suspended'))
def test_mainland_stock_event_binds_each_exchange_close_and_report(tmp_path, route):
    from researchhelper.draft_visuals import _calculation_dependencies
    from researchhelper.hkex_quotes import snapshot_from_original
    from researchhelper.mainland_quotes import STOCK_CELL_KIND, STOCK_DAILY, parse_daily_snapshot

    days = ('2026-09-16', '2026-09-17')
    codes = ('600000.SH', '000001.SZ')
    public, vendor = [], []

    def sent(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def fed(task, url, started, timeout, event, **options):
        sent(event)
        return fomc_transport()(task, url).replace(b'</p><p>The Committee',
            b'</p><p>For release at 2:00 p.m. EDT</p><p>The Committee')

    def quotes(task, operation, code, started, timeout, event, **options):
        assert operation == STOCK_DAILY
        public.append(code)
        sent(event)
        if code == codes[0]:
            raw = b'{"code":"600000","kline":[[20260916,9.8500,10000],[20260917,9.9900,15000],[20260918,10.10,12000]]}'
        else:
            last, turnover = ('null', '0') if route == 'suspended' else ('11.54', '15000')
            raw = ('{"code":"0","data":{"code":"000001","picupdata":[["20260916",0,11.31,0,0,0,0,1,10000],'
                   '["20260917",0,' + last + ',0,0,0,0,1,' + turnover + ']]}}').encode()
        return parse_daily_snapshot(operation, code, raw)

    def ifind(task, request, timeout, event):
        sent(event)
        operation = request.full_url.rsplit('/', 1)[-1]
        vendor.append(operation)
        if route == 'auth_failed':
            raise HTTPError(request.full_url, 401, 'offline fixture', {}, None)
        if operation == 'get_trade_dates':
            return dict(errorcode=0, tables=dict(time=list(days)))
        assert operation == 'cmd_history_quotation'
        params = json.loads(request.data)
        assert params['codes'] == ','.join(codes) and params['functionpara']['Currency'] == 'RMB'
        return dict(errorcode=0, tables=[dict(thscode=code, time=[*days, '2026-09-18'], table=dict(close=closes))
                    for code, closes in zip(codes, ([9.85, 9.99, 10.1], [11.31, 11.54, 11.56]), strict=True)])

    def hong_kong(task, parameters, started, timeout, event, **options):
        assert route == 'auth_failed' and parameters['codes'] == ['00700.HK']
        sent(event)
        day = parameters['day']
        close = '400' if day == days[0] else '396'
        raw = hkex_report_fixture(day, ['700 TENCENT HKD 399 401 405 200', f'           {close} 400 398 80,000'])
        return snapshot_from_original(raw, parameters)

    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True,
        require_argument_support=True, source_credentials={'ifind': {'access_token': 'fixture'}} if route != 'suspended' else {})
    try:
        with (patch('researchhelper.source_transport.official_html', side_effect=fed),
              patch('researchhelper.source_transport.official_stock_trading', side_effect=quotes),
              patch('researchhelper.source_transport.official_hkex_day_close', side_effect=hong_kong),
              patch.object(agent.collector, '_http_json', side_effect=ifind),
              patch('researchhelper.engine.now', return_value='2026-09-19T05:10:00+08:00'),
              patch('socket.socket.connect', side_effect=AssertionError('No external request'))):
            targets = '600000.SH、000001.SZ和腾讯00700.HK' if route == 'auth_failed' else '600000.SH和000001.SZ'
            task = agent.create(f'2026年9月16日美联储议息后，比较{targets}首个当地交易日的收盘表现，'
                                '写一份研究报告。', research_mode='current')
            result = agent.start(task['id'])
        assert public == ([] if route == 'ifind' else list(codes))
        assert 'cmd_history_quotation' in vendor if route != 'suspended' else not vendor
        assert result['ledger']['used']['model_calls'] == 0
        assert result['status'] == ('部分完成' if route == 'suspended' else '已完成')
        frozen = agent.archive.report(result['id'], 1)['content']
        findings = {row['code']: row for row in frozen['draft']['calculations']
                    if row.get('comparison_kind') == 'event_close_return'}
        expected = {codes[0]} if route == 'suspended' else set(codes)
        if route == 'auth_failed':
            expected.add('00700.HK')
        assert set(findings) == expected
        facts = {row['id']: row for row in frozen['draft']['facts']}
        assert {row['period'] for row in facts.values() if row.get('field') == 'close' and row['code'] in codes} == set(days)
        for code in (expected & set(codes)):
            atom = findings[code]
            rows = [facts[ref] for ref in atom['data_refs']]
            assert [(row['period'], row['unit']) for row in rows] == [(day, '元/股') for day in days]
            if public:
                assert all(row['source_operation'] == STOCK_DAILY and row['locator']['kind'] == STOCK_CELL_KIND for row in rows)
        assert {row['id'] for row in findings.values()} <= _calculation_dependencies(frozen).keys()
        if route == 'auth_failed':
            altered = deepcopy(frozen)
            record = next(row for row in altered['source_records'] if row['operation'] == STOCK_DAILY)
            record['snapshot']['rows'][1]['close'] = '90.00'
            assert findings[record['parameters']['ts_code']]['id'] not in _calculation_dependencies(altered)
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(design(frozen, ROOT, profile=profile)['html'])
            assert {row['id'] for row in findings.values()} <= set(page.xpath('//main//a/@data-calculation-ref'))
            assert page.xpath('//main/section[@id][last()]/@id') == ['risk']
            if route == 'auth_failed':
                summary = page.get_element_by_id('summary').text_content()
                assert '00700.HK首日收跌' in summary and '所列A股首日均上涨' in summary
    finally:
        agent.close_runtime()


def hkex_report_fixture(day, rows):
    value = date.fromisoformat(day)
    months = 'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split()
    head = f'''<html><pre>
THE STOCK EXCHANGE OF HONG KONG LIMITED
DATE: {value.day} {months[value.month-1]} {value.year} (THURSDAY)
MAIN BOARD AND TRADING ONLY STOCKS
<a name = "quotations">QUOTATIONS</a>
 CODE  NAME OF STOCK    CUR PRV.CLO./   ASK/    HIGH/     SHARES TRADED/
                            CLOSING    BID     LOW      TURNOVER ($)
'''
    return (head + '\n'.join(rows) + '\n<a name = "sales_all">SALES RECORDS FOR ALL STOCKS</a></pre></html>').encode()


@pytest.mark.parametrize('routes', ('primary', 'partial', 'alternate', 'certificate_rejected'))
def test_policy_event_uses_requested_listings_and_links_the_yield_counterevidence(tmp_path, monkeypatch, routes):
    from researchhelper.event_market import CASH_CLOSE_LEVEL_VERSION, READING_POLICY
    from researchhelper.hkex_quotes import SIMPLIFIED_SITE, snapshot_from_original, source_url as hkex_url
    from researchhelper.mainland_quotes import parse_daily_snapshot
    from researchhelper.treasury_rates import TREASURY_FEED, source_url

    partial = routes in ('partial', 'certificate_rejected')
    csv = 'observation_date,DGS2,DGS10\n2026-12-08,4.83,5.01\n2026-12-09,4.78,4.92\n'
    xml = ('''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices"
                     xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
              <title>DailyTreasuryYieldCurveRateData</title>'''
           + ''.join(f'<entry><content><m:properties><d:NEW_DATE>{day}T00:00:00</d:NEW_DATE>'
                     f'<d:BC_2YEAR>{short}</d:BC_2YEAR><d:BC_10YEAR>{long}</d:BC_10YEAR></m:properties></content></entry>'
                     for day, short, long in (('2026-12-08', '4.83', '5.01'), ('2026-12-09', '4.78', '4.92')))
           + '</feed>')
    dispatched = []
    statements = {'monetary20261028a.htm': ('October 28', 'EDT', 'maintain', 'at 3-3/4 to 4'),
                  'monetary20261209a.htm': ('December 09', 'EST', 'raise', 'by 1/4\u202fpercentage point to 4 to 4-1/4')}

    def mark(event, route):
        dispatched.append(route)
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def fed(task, url, started, timeout, event, **options):
        if url == catalogue_url('0', channel='fed_fomc'):
            mark(event, 'calendar')
            return ''.join(f'<a href="/newsevents/pressreleases/{name}">Statement</a>' for name in statements).encode()
        mark(event, 'statement')
        meeting, zone, action, rates = statements[url.rsplit('/', 1)[1]]
        return statement(f'{meeting}, 2026', f'For release at 2:00 p.m. {zone}</p><p>The Committee decided to {action} '
                         f'the target range for the federal funds rate {rates} percent.')

    def ylds(task, parameters, started, timeout, event, **options):
        if parameters.get('feed') == TREASURY_FEED:
            assert routes == 'alternate'
            mark(event, 'treasury-xml')
            return dict(url=source_url(parameters), original_text=xml, original_sha256=sha256(xml.encode()).hexdigest())
        mark(event, 'treasuries')
        if routes in ('alternate', 'certificate_rejected'):
            event['failure_code'] = 'connection_interrupted' if routes == 'alternate' else 'tls_failure'
            raise ContractError('验收夹具中的美债连接中断')
        if partial:
            raise ContractError('验收夹具中的美债连接中断')
        return dict(url=source_url(parameters), original_text=csv, original_sha256=sha256(csv.encode()).hexdigest())

    def sh(task, operation, code, started, timeout, event, **options):
        mark(event, code)
        raw = b'{"code":"601318","kline":[[20261209,56.02,10000],[20261210,55.12,12000]]}'
        return parse_daily_snapshot(operation, code, raw)

    def hk(task, parameters, started, timeout, event, **options):
        assert parameters['codes'] == ['02318.HK']
        day = parameters['day']
        if parameters.get('edition') == SIMPLIFIED_SITE:
            assert routes == 'alternate'
            mark(event, 'hkex-alternate:'+day)
        else:
            mark(event, day)
            if routes == 'alternate' or routes == 'certificate_rejected' and day.endswith('10'):
                event['failure_code'] = 'connection_interrupted' if routes == 'alternate' else 'tls_failure'
                raise ContractError('验收夹具中的港股连接中断')
        if day not in ('2026-12-09', '2026-12-10'):
            raise AssertionError(f'Unexpected Hong Kong session {day}')
        if partial and day.endswith('10'):
            raise ContractError('验收夹具中的港股连接中断')
        close = '62' if day.endswith('09') else '62.5'
        return snapshot_from_original(hkex_report_fixture(day, [
            '2318 PING AN HKD 61.00 63.00 64.00 5,000', f'           {close} 62 60 310,000']), parameters)

    for name, handler in (('official_html', fed), ('official_h15_treasury_yields', ylds),
                          ('official_stock_trading', sh), ('official_hkex_day_close', hk)):
        monkeypatch.setattr(f'researchhelper.source_transport.{name}', handler)
    monkeypatch.setattr('researchhelper.engine.now', lambda: '2026-12-10T17:30:00+08:00')
    with patch('socket.socket.connect', side_effect=AssertionError('No external requests')):
        agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True, require_argument_support=True)
        try:
            question = FOMC_LISTED_READOUT if routes == 'alternate' else FOMC_LISTED_RESEARCH
            task = agent.create(question, research_mode='current')
            result = agent.start(task['id'])
            assert result.get('delivery'), (dispatched, result['gaps'])
            frozen = agent.archive.report(task['id'], 1)['content']
        finally:
            agent.close_runtime()
    assert dispatched.count('statement') == 2
    assert {'treasuries', '601318.SH', '2026-12-09', '2026-12-10'} <= set(dispatched), (
        result['gaps'], [(record['operation'], record['status']) for record in result['source_records']],
        frozen['draft']['conclusion'])
    assert result['ledger']['used']['model_calls'] == 0
    if routes == 'alternate':
        assert result['status'] == '已完成' and result['questions'][0]['status'] == '已回答'
        assert set(result['questions'][0]['event_market_answer']['windows']) == {'mainland', 'hong_kong_listed', 'us_treasury'}
    else:
        assert result['status'] == '部分完成' and result['questions'][0]['status'] != '已回答'
    draft = frozen['draft']
    delta = {item['code']: Decimal(item['exact']) for item in draft['calculations']
             if item.get('comparison_kind') == 'treasury_event_move'}
    assert delta == ({} if partial else {'DGS2': Decimal(-5), 'DGS10': Decimal(-9)})
    assert '4%至4.25%' in draft['conclusion']
    assert {item['code'] for item in draft['calculations'] if item.get('comparison_kind') == 'event_close_return'} == (
        {'601318.SH'} if partial else {'601318.SH', '02318.HK'})
    if routes == 'alternate':
        assert {'treasury-xml', 'hkex-alternate:2026-12-09', 'hkex-alternate:2026-12-10'} <= set(dispatched)
        assert not any('连接中断' in gap for gap in result['gaps'])
        assert sum('连接中断' in row['message'] and bool(row['resolution']['source_refs'])
                   for row in result['resolved_gap_records']) == 3
    else:
        assert all('alternate' not in name and name != 'treasury-xml' for name in dispatched)
    if partial:
        assert any('验收夹具中的港股连接中断' in gap for gap in result['gaps'])
        assert any('验收夹具中的美债连接中断' in gap for gap in result['gaps'])
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(design(frozen, ROOT, profile=profile)['html'])
            summary = page.get_element_by_id('summary').text_content()
            risk = page.get_element_by_id('risk').text_content()
            assert '601318.SH首日收跌' in summary and '02318.HK' not in summary
            assert '比较02318.HK的首日涨跌仍需' in risk
            assert '2年期美债收益率、10年期美债收益率的议息日变动' in risk
            assert '期限利差方向须用两个期限' in risk
            assert '港股上市标的首个收盘窗口' not in page.text_content()
            assert '连接中断' not in page.text_content()
            basis = page.get_element_by_id('draft-basis-1').text_content()
            assert ('核对02318.HK时，香港上市证券采用同一币种' in basis) == (profile == 'detailed')
            assert page.xpath('//main/section[@id][last()]/@id') == ['risk']
        return
    counter = next(logic for logic in draft['logics'] if '两端名义收益率却回落' in logic['analysis'])
    assert len(counter['source_refs']) == len(counter['calculation_refs']) == 2
    for profile in ('standard', 'detailed'):
        page = html.document_fromstring(design(frozen, ROOT, profile=profile)['html'])
        assert '两端名义收益率却回落' in page.get_element_by_id('logic-2').text_content()
        assert page.xpath('//main/section[@id][last()]/@id') == ['risk']
        if routes == 'alternate':
            assert page.xpath('//a[text()="美国财政部"]/@href') == [source_url(dict(
                series=['DGS2','DGS10'], start='2026-12-05', end='2026-12-09', feed=TREASURY_FEED))]
            assert not page.xpath('//main//section[@id="data"]')
            assert '北京时间12月10日03:00' in page.get_element_by_id('logic-1').text_content()
            if profile == 'detailed':
                assert page.xpath('//main//a[text()="查看美债收益率原值"]/@href') == ['#logic-2']
                assert not page.xpath('//main//section[@id="logic-3"]//tr[@data-observation-id]')
                assert page.xpath('//*[@id="complete-report-data"]//tr')
            assert {record['snapshot']['url'] for record in frozen['source_records'] if record.get('parameters', {}).get('edition')} == {
                hkex_url('2026-12-09', SIMPLIFIED_SITE), hkex_url('2026-12-10', SIMPLIFIED_SITE)}
    retained = dict(result, **{READING_POLICY: CASH_CLOSE_LEVEL_VERSION})
    event = fomc_readout(retained, retained_public_excerpts(retained, verify_text=True))
    assert all('两端名义收益率却回落' not in logic['analysis'] for logic in
               policy_transmission_sections(retained, event, draft['facts'], draft['calculations']))


def test_hkex_daily_close_keeps_original_currency_and_rejects_non_traded_rows():
    from researchhelper.hkex_quotes import snapshot_from_original, validated_snapshot

    day = '2026-09-03'
    raw = hkex_report_fixture(day, [
        '* 700 TENCENT HKD 400.20 400.60 400.80 900', '           400.60 400.50 400.00 360,540',
        '80700 TENCENT-R CNY 355.20 356.50 358.80 100', '           356.50 356.00 353.00 35,650',
        '2800 TRACKER FUND HKD 23.5 23.6 23.6 -', '           23.5 23.5 - -',
    ])
    hk = dict(day=day, codes=['00700.HK', '02800.HK', '80700.HK'], currency='HKD')
    hk_snapshot = snapshot_from_original(raw, hk)
    assert [(row['code'], row['close'], row['currency']) for row in validated_snapshot(hk_snapshot, hk)] == [
        ('00700.HK', '400.60', 'HKD')]
    cn = dict(hk, currency='CNY')
    assert [(row['code'], row['close']) for row in snapshot_from_original(raw, cn)['rows']] == [('80700.HK', '356.50')]
    edited = deepcopy(hk_snapshot)
    edited['rows'][0]['close'] = '401.60'
    with pytest.raises(ContractError, match='不能在同一原件复核'):
        validated_snapshot(edited, hk)
    with pytest.raises(ContractError, match='日期'):
        snapshot_from_original(raw, dict(hk, day='2026-09-04'))


@pytest.mark.parametrize('route', ('hkex', 'ifind_hkd', 'ifind_cny', 'wrong_currency'))
def test_listed_hong_kong_stock_and_etf_first_session_use_real_security_rows(tmp_path, route):
    from researchhelper.draft_readout import verified_event_market_answer
    from researchhelper.draft_visuals import _calculation_dependencies
    from researchhelper.event_market import HK_LISTED_MARKET, HK_LISTED_VERSION, READING_POLICY, ifind_parameters, market_scopes
    from researchhelper.evidence import validate_source_request
    from researchhelper.hkex_quotes import OPERATION as HKEX_CLOSE, snapshot_from_original

    preferred, fallback = [], []
    currency = 'CNY' if route == 'ifind_cny' else 'HKD'
    lookup = {'HKD': 'GHB', 'CNY': 'RMB'}[currency]
    days = ('2026-09-16', '2026-09-17')

    def sent(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def fed(task, url, started, timeout, event, **options):
        sent(event)
        return fomc_transport()(task, url).replace(b'</p><p>The Committee',
            b'</p><p>For release at 2:00 p.m. EDT</p><p>The Committee')

    def hkex(task, params, started, timeout, event, **options):
        sent(event)
        day = params['day']
        fallback.append(day)
        assert params['codes'] == ['00700.HK', '02800.HK'] and params['currency'] == 'HKD'
        close_stock, close_fund = ('400', '25.00') if day == days[0] else ('404', '24.50')
        raw = hkex_report_fixture(day, [
            f'700 TENCENT HKD 399 401 405 200', f'           {close_stock} 400 398 80,000',
            f'2800 TRACKER FUND HKD 24 25 25.2 3,000', f'           {close_fund} 24 24 75,000',
            '80700 TENCENT-R CNY 390 390 392 100', '           390 390 388 39,000',
        ])
        return snapshot_from_original(raw, params)

    def ifind(task, request, timeout, event):
        sent(event)
        operation = request.full_url.rsplit('/', 1)[-1]
        params = json.loads(request.data)
        if operation == 'get_trade_dates':
            assert params['marketcode'] == '212200'
            return dict(errorcode=0, tables=dict(sequencedate=list(days)))
        assert (operation, params['codes'], params['functionpara']) == (
            'cmd_history_quotation', '00700.HK,02800.HK', dict(Currency=lookup, CPS='1', Fill='Omit'))
        preferred.append(params)
        return dict(errorcode=0, inputParams=dict(Currency='RMB' if route == 'wrong_currency' else lookup), tables=[
            dict(thscode='0700.HK', time=list(days), table=dict(close=[400, 404])),
            dict(thscode='02800.HK', time=list(days), table=dict(close=[25, 24.5])),
        ])

    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True,
                          model=ModelService(ModelSettings(tmp_path), offline=False))
    if route != 'hkex':
        agent.source_credentials = {'ifind': {'access_token': 'offline-acceptance-token'}}
    try:
        with (patch('researchhelper.source_transport.official_html', side_effect=fed),
              patch('researchhelper.source_transport.official_hkex_day_close', side_effect=hkex),
              patch('researchhelper.source_transport.official_hsi_history', side_effect=AssertionError('不要替代成指数')),
              patch.object(agent.collector, '_http_json', side_effect=ifind),
              patch('socket.socket.connect', side_effect=AssertionError('验收不访问网络'))):
            with patch('researchhelper.engine.now', return_value='2026-09-19T05:10:00+08:00'):
                prefix = '按人民币口径' if currency == 'CNY' else ''
                task = agent.create(f'这次美联储议息后，{prefix}核对港股科技公司腾讯（0700.HK）和盈富基金ETF（2800.HK）'
                                    '首个当地交易日收盘表现，写一份研究报告。', research_mode='current')
            result = agent.start(task['id'])
        assert result['status'] == '已完成', (result.get('error'), result.get('gaps'))
        receipt = result['questions'][0]['event_market_answer']
        assert receipt['windows'] == {HK_LISTED_MARKET: dict(codes=['00700.HK', '02800.HK'], start=days[0], end=days[1])}
        changed = deepcopy(result['draft_report'])
        observed = changed['logics'][-1]
        observed['implication'] += '两个标的后续会继续分化。'
        assert verified_event_market_answer(result, changed) is None
        prior = dict(result, **{READING_POLICY: HK_LISTED_VERSION})
        legacy_event = fomc_readout(result, retained_public_excerpts(result))
        legacy = policy_transmission_sections(prior, legacy_event, result['draft_report']['facts'],
                                              result['draft_report']['calculations'])[-1]
        assert '00700.HK上涨1.00%' in legacy['event_session_summary'] and not legacy['implication']
        assert len(preferred) == (0 if route == 'hkex' else 1)
        assert fallback == (list(days) if route in ('hkex', 'wrong_currency') else [])
        scope = market_scopes(result)[HK_LISTED_MARKET]
        with pytest.raises(ContractError, match='币种|扩大研究范围'):
            validate_source_request(result, 'ifind', 'cmd_history_quotation', dict(ifind_parameters(scope),
                functionpara=dict(Currency='MHB', CPS='1', Fill='Omit')))
        frozen = archive.report(result['id'], 1)['content']
        derived = _calculation_dependencies(frozen)
        first_returns = {item['id'] for item in result['draft_report']['calculations']
                         if item['comparison_kind'] == 'event_close_return'}
        assert first_returns <= derived.keys()
        altered = deepcopy(frozen)
        statement = next(source for source in altered['source_records']
                         if source.get('snapshot', {}).get('official_origin', {}).get('path_date_hint') == '2026-09-16')
        altered['event_market_replay']['events'].pop(statement['id'])
        assert not first_returns.intersection(_calculation_dependencies(altered))
        for profile in ('standard', 'detailed'):
            tree = html.document_fromstring(design(frozen, ROOT, profile=profile)['html'])
            text = tree.find('.//main').text_content()
            core = tree.get_element_by_id('summary').text_content()
            assert '所列标的首日表现分化，02800.HK相对较弱' in core
            assert '00700.HK上涨1.00%' not in core and '02800.HK下跌2.00%' not in core
            assert text.count('00700.HK上涨1.00%') == text.count('02800.HK下跌2.00%') == 1
            assert {ref for ref in tree.xpath('//main//a/@data-calculation-ref') if ref in first_returns} == first_returns
            assert '若差距很快收窄，首日排序的延续性较弱' in text
            assert ('港元计价' if currency == 'HKD' else '人民币计价') in text
            assert '美联储议息与港股首日表现' in text
            assert '港股估值' not in tree.find('.//h1').text_content()
            assert '恒生科技指数' not in text and '80700.HK' not in text
            assert tree.xpath('//main/section[@id][last()]/@id') == ['risk']
        facts = result['draft_report']['facts']
        if fallback:
            from researchhelper.publication_content import unit_basis_table

            sources = frozen['source_records']
            expected_unit = '港元' if currency == 'HKD' else '人民币元'
            assert unit_basis_table(facts, sources, compact=True)[1:] == [
                ['00700.HK：未复权收盘价', expected_unit, '原件字面标注'],
                ['02800.HK：未复权收盘价', expected_unit, '原件字面标注'],
            ]
            changed_facts = deepcopy(facts)
            changed_facts[-1]['unit_reference']['locator']['row'] += 1
            assert len(unit_basis_table(changed_facts, sources, compact=True)) == 4
            assert len(unit_basis_table(facts, sources)) == 5
        assert {row['period_basis'] for row in facts} == {'香港当地交易日'}
        assert {row['currency'] for row in facts} == {'HKD' if currency == 'HKD' else 'RMB'}
        assert result['ledger']['used']['model_calls'] == 0
    finally:
        agent.close_runtime()


@pytest.mark.parametrize(('addition', 'codes', 'interval', 'sessions'), [
    ('查看510300.SH过去一个月收盘走势', ['510300.SH'], ('2026-08-30', '2026-09-30'), 0),
    ('查看沪深300指数最近两周收盘走势', ['000300.SH'], ('2026-09-16', '2026-09-30'), 0),
    ('查看恒生科技指数近10个交易日收盘走势', ['HSTECH.HI'], ('2026-08-31', '2026-09-30'), 10),
    ('查看510300.SH在2026年9月1日至2026年9月22日收盘走势', ['510300.SH'], ('2026-09-01', '2026-09-22'), 0),
    ('查看港股互联网ETF过去一个月收盘走势', [], None, 0),
    ('查看510300.SH过去一个月净值走势', [], None, 0),
    ('查看510300.SH未来一个月收盘走势', [], None, 0),
    ('查看510300.SH在2026年9月1日至2026年10月9日收盘走势', [], None, 0),
])
def test_event_trend_scope_matches_each_stated_security_and_period(session, addition, codes, interval, sessions):
    from researchhelper.event_market import EVENT_CLAUSE_VERSION, READING_POLICY, price_trend_scopes, requested_markets

    with patch('researchhelper.engine.now', return_value='2026-10-01T05:00:00+08:00'):
        task = session.create('这次美联储议息后，核对513180.SH首个交易日收盘表现，另外'+addition+'。',
                              research_mode='current')
    assert requested_markets(task) == {'mainland': ['513180.SH']}
    assert not price_trend_scopes(dict(task, **{READING_POLICY: EVENT_CLAUSE_VERSION}))
    scopes = price_trend_scopes(task)
    if not codes:
        assert not scopes
        return
    scope, = scopes
    assert scope['codes'] == codes and (scope['start'], scope['end']) == interval and scope['sessions'] == sessions


@pytest.mark.parametrize(('fund', 'benchmark', 'outcome'), [
    ('恒生科技ETF', '', 'unresolved'),
    ('港股互联网ETF', '', 'unresolved'),
    ('恒生科技ETF', '和恒生科技指数', 'unresolved'),
    ('恒生科技ETF（513180.SH）', '', 'official'),
    ('恒生科技ETF（513180.SH）', '和恒生科技指数', 'official'),
    ('恒生科技ETF（513180.SH）', '', 'ifind'),
    ('恒生科技ETF（513180.SH）', '', 'ifind_unauthorized'),
    ('恒生科技ETF（513180.SH）', '和恒生科技指数', 'wrong_code'),
    ('恒生科技ETF（513180.SH）', '', 'missing_first_close'),
    ('恒生科技ETF（513180.SH）', '', 'mixed_period'),
    ('恒生科技ETF（513180.SH）', '', 'mixed_complete'),
    ('恒生科技ETF（513180.SH）', '', 'mixed_inner_gap'),
    ('恒生科技ETF（513180.SH）', '', 'mixed_wrong_code'),
    ('恒生科技ETF（513180.SH）', '', 'mixed_same_fund'),
    ('恒生科技ETF（513180.SH）', '', 'mixed_same_fund_gap'),
    ('恒生科技ETF（513180.SH）', '', 'mixed_same_fund_conflict'),
])
def test_event_fund_study_uses_its_exchange_closes_without_substituting_an_index(tmp_path, fund, benchmark, outcome):
    from researchhelper.draft_visuals import _calculation_dependencies
    from researchhelper.etf_trading import DAILY, parse_snapshot
    from researchhelper.evidence import validate_source_request
    from researchhelper.event_market import FOLLOW_THROUGH_RETURN, TREND_RETURN, market_scopes
    from researchhelper.report_designer import read_presentation_document

    dispatched = []
    mixed = outcome.startswith('mixed')
    same_fund = outcome.startswith('mixed_same_fund')
    trend_code = '513180.SH' if same_fund else '510300.SH'
    has_ifind = outcome.startswith('ifind') or same_fund or outcome in ('mixed_complete', 'mixed_inner_gap', 'mixed_wrong_code')
    first = date(2026, 8, 18)
    trade_dates = [(first + timedelta(days=offset)).isoformat() for offset in range(32)
                   if (first + timedelta(days=offset)).weekday() < 5]
    trend_cells = {day: round(.80 + offset * .001, 3) if same_fund else round(4 + offset * .01, 2)
                   for offset, day in enumerate(trade_dates)
                   if outcome not in ('mixed_inner_gap', 'mixed_same_fund_gap') or offset != 5}
    if same_fund:
        trend_cells['2026-09-16'] = .75
        trend_cells['2026-09-17'] = .764 if outcome == 'mixed_same_fund_conflict' else .765
        trend_cells['2026-09-18'] = .72

    def sent(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def fed(task, url, started, timeout, event, **options):
        sent(event)
        return fomc_transport()(task, url).replace(b'</p><p>The Committee',
            b'</p><p>For release at 2:00 p.m. EDT</p><p>The Committee')

    def prices(task, operation, code, started, timeout, event, **options):
        assert operation == DAILY and code in ('513180.SH', '510300.SH')
        sent(event)
        dispatched.append(('official', code))
        if (code == '510300.SH' or same_fund and code == trend_code):
            assert mixed
            rows = [[int(day.replace('-', '')), price, 30000] for day, price in trend_cells.items()]
            returned = '510310' if outcome == 'mixed_wrong_code' else code.split('.')[0]
            return parse_snapshot(operation, code, json.dumps(dict(code=returned, kline=rows)).encode())
        rows = [[20260916, 0.75, 31000], [20260917, 0.765, 30000], [20260918, 0.72, 40000]]
        if outcome == 'missing_first_close':
            rows.pop(1)
        raw = json.dumps(dict(code='513130' if outcome == 'wrong_code' else '513180', kline=rows)).encode()
        return parse_snapshot(operation, code, raw)

    def hong_kong(task, codes, started, timeout, event, **options):
        sent(event)
        assert codes == ['HSTECH.HI', 'HSI.HI']
        dispatched.append(('official', 'HK index'))
        data = [dict(indexCode=code, indexName=name, valueHistory=[
            dict(date='2026-09-16', close=before), dict(date='2026-09-17', close=after)])
            for code, name, before, after in [('02083.00', 'Hang Seng TECH Index', '4000', '3960'),
                                              ('00001.00', 'Hang Seng Index', '20000', '19600')]]
        raw = json.dumps(dict(code='0', data=data))
        return dict(url=close_history_url(codes), original_text=raw, original_sha256=sha256(raw.encode()).hexdigest())

    def ifind(task, request, timeout, event):
        calls = json.loads(request.data)
        operation = request.full_url.rsplit('/', 1)[-1]
        if operation == 'get_trade_dates':
            sent(event)
            assert calls['marketcode'] == '212001'
            return dict(errorcode=0, tables=dict(sequencedate=[day for day in trade_dates
                if calls['startdate'] <= day <= calls['enddate']]))
        assert operation == 'cmd_history_quotation' and calls['indicators'] == 'close'
        sent(event)
        code = calls['codes']
        dispatched.append(('ifind', code))
        if outcome == 'ifind_unauthorized':
            raise HTTPError(request.full_url, 401, 'fixture rejected', {}, None)
        if code == trend_code and calls['startdate'] == trade_dates[0]:
            assert mixed and (calls['startdate'], calls['enddate']) == (trade_dates[0], trade_dates[-1])
            returned = '510310.SH' if outcome == 'mixed_wrong_code' else trend_code
            return dict(errorcode=0, tables=[dict(thscode=returned, time=list(trend_cells),
                                                 table=dict(close=list(trend_cells.values())))])
        assert code == '513180.SH'
        return dict(errorcode=0, tables=[dict(thscode='513180.SH',
            time=['2026-09-16', '2026-09-17'], table=dict(close=[0.75, 0.765]))])

    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True,
                          model=ModelService(ModelSettings(tmp_path), offline=False))
    if has_ifind:
        agent.source_credentials = {'ifind': {'access_token': 'offline-acceptance-token'}}
    try:
        with (patch('researchhelper.source_transport.official_html', side_effect=fed),
              patch('researchhelper.source_transport.official_etf_trading', side_effect=prices),
              patch('researchhelper.source_transport.official_hsi_history', side_effect=hong_kong),
              patch.object(agent.collector, '_http_json', side_effect=ifind),
              patch('socket.socket.connect', side_effect=AssertionError('研究验收不允许外部调用'))):
            with patch('researchhelper.engine.now', return_value='2026-09-19T05:10:00+08:00'):
                window = (f'首个当地交易日收盘表现，另外分析{trend_code}过去一个月的收盘走势'
                          if mixed else '首个交易日收盘表现')
                task = agent.create(f'这次美联储议息后，核对{fund}{benchmark}{window}，写一份研究报告。',
                                    research_mode='current')
            result = agent.start(task['id'])
        is_complete = outcome in ('official', 'ifind', 'ifind_unauthorized', 'mixed_complete',
                                  'mixed_same_fund', 'mixed_same_fund_conflict')
        assert result['status'] == ('已完成' if is_complete else '部分完成'), (result.get('error'), result.get('gaps'))
        assert result['delivery'] and result['ledger']['used']['model_calls'] == 0
        assert (('official', 'HK index') in dispatched) == bool(benchmark)
        assert (('ifind', '513180.SH') in dispatched) == has_ifind
        official_fund_expected = outcome != 'unresolved' and (not has_ifind or outcome in ('ifind_unauthorized', 'mixed_same_fund_gap'))
        assert (('official', '513180.SH') in dispatched) == official_fund_expected
        receipt = result['questions'][0].get('event_market_answer')
        assert bool(receipt) == is_complete
        if is_complete:
            window = receipt['windows']['mainland']
            assert window == dict(codes=['513180.SH'], start='2026-09-16', end='2026-09-17')
        if mixed:
            assert market_scopes(result)['mainland']['codes'] == ['513180.SH']
            trends = [row for row in result['draft_report']['calculations'] if row.get('comparison_kind') == TREND_RETURN]
            follow = [row for row in result['draft_report']['calculations'] if row.get('comparison_kind') == FOLLOW_THROUGH_RETURN]
            assert bool(follow) == (outcome == 'mixed_same_fund')
            if outcome == 'mixed_wrong_code':
                assert not trends
            else:
                change, = trends
                assert change['code'] == trend_code and change['complete_window'] == is_complete
                assert change['window_start'] == trade_dates[0] and change['window_end'] == trade_dates[-1]
                expected = Decimal('-10') if same_fund else Decimal(len(trade_dates) - 1) / 4
                assert Decimal(change['exact']) == expected
            if follow:
                later, = follow
                assert later['inputs'] == dict(a='0.765', b='0.72')
                assert (later['window_start'], later['window_end'], later['display']) == ('2026-09-17', '2026-09-18', '-5.88')
            if is_complete:
                assert receipt['price_trends'][0]['sessions'] == len(trade_dates)
            else:
                assert any('首日收盘与另行询问的区间走势需要分别核对' in gap for gap in result['gaps'])
        if benchmark:
            assert market_scopes(result)['hong_kong']['codes'] == ['HSTECH.HI', 'HSI.HI']
        if outcome != 'unresolved':
            with pytest.raises(ContractError, match='本轮未授权'):
                validate_source_request(result, 'official', DAILY, {'ts_code': '513130.SH'})
        content = archive.report(task['id'], 1)['content']
        if outcome == 'mixed_same_fund':
            altered = deepcopy(content)
            row = next(row for row in altered['draft']['facts'] if row['id'] == later['data_refs'][0])
            row.update(raw_value='0.78', value=0.78)
            assert later['id'] not in _calculation_dependencies(altered)
        documents = []
        for profile in ('standard', 'detailed'):
            tree, document = read_presentation_document(design(content, ROOT, profile=profile)['html'])
            text = tree.find('.//main').text_content()
            answered_fund_window = is_complete or mixed
            assert ('513180.SH上涨2.00%' in text) == answered_fund_window
            if answered_fund_window:
                assert '跟踪指数和基金净值' in text and '折溢价' in text
            assert ('ETF未明确到具体证券代码' in text) == (outcome == 'unresolved')
            assert ('恒生科技指数下跌1.00%' in text) == bool(benchmark)
            if outcome in ('wrong_code', 'missing_first_close'):
                assert '比较513180.SH的首日涨跌仍需' in tree.get_element_by_id('risk').text_content()
                assert '513180.SH缺少该窗口可配对的收盘读数' not in tree.get_element_by_id('summary').text_content()
            if mixed and outcome != 'mixed_wrong_code':
                reading = ('513180.SH收盘下跌10.00%' if same_fund else f'510300.SH收盘上涨{(len(trade_dates)-1)/4:.2f}%')
                assert reading in text
                assert (trend_code+'区间收盘走势' in text) == is_complete
                if same_fund:
                    conclusion = tree.get_element_by_id('summary').text_content()
                    assert ('区间末收盘低于议息后首日收盘' in conclusion) == (outcome == 'mixed_same_fund')
                    assert ('到区间末累计下跌5.88%' in text) == (outcome == 'mixed_same_fund')
                    if outcome == 'mixed_same_fund':
                        link, = tree.xpath('//main//a[@data-calculation-ref=$ref]', ref=later['id'])
                        assert link.text_content() == '下跌5.88%' and link.get('data-calculation-inputs').split() == later['data_refs']
            assert '513130.SH' not in text and 'fixture rejected' not in text
            documents.append(document)
        assert documents[0]['dataset'] == documents[1]['dataset']
        if outcome == 'mixed_complete':
            from researchhelper.draft_visuals import logic_figure_plan

            figures = logic_figure_plan(content, report_profile='standard')
            figure, = [spec for spec in figures if set(spec['data_refs']) == set(change['series_refs'])]
            assert figure['type'] == 'line' and figure['dates'] == trade_dates
            edited = deepcopy(content)
            altered = next(row for row in edited['draft']['facts'] if row['id'] == change['series_refs'][3])
            altered['value'] += 100
            assert not any(set(spec['data_refs']).intersection(change['series_refs'])
                           for spec in logic_figure_plan(edited, report_profile='standard'))
    finally:
        agent.close_runtime()


@pytest.mark.parametrize(('missing_sector', 'missing_hk_day', 'venue', 'ifind_rejection'), [
    (False, False, 'both', None), (True, False, 'both', None), (False, True, 'both', None),
    (False, False, 'hk', None), (False, False, 'both', 'cmd_history_quotation'),
    (False, False, 'both', 'get_access_token'), (True, False, 'both', 'cmd_history_quotation'),
    (False, False, 'mainland_only', None), (False, False, 'technology_only', None),
    (False, False, 'mainland_and_hk_mechanism', None),
    (False, False, 'ticker_cross', 'cmd_history_quotation'),
])
def test_natural_mixed_policy_study_keeps_local_market_benchmarks(tmp_path, missing_sector, missing_hk_day,
                                                                  venue, ifind_rejection):
    from researchhelper.draft_readout import verified_event_market_answer
    from researchhelper.draft_workflow import _resolve_policy_market_gaps
    from researchhelper.event_market import (MAINLAND_OPERATION, ifind_parameters, mainland_endpoint, market_scopes,
                                             parse_mainland_history, requested_markets)
    from researchhelper.evidence import validate_source_request

    question = ('这次美联储议息后，港股科技和A股券商开市第一天收盘表现怎么样？'
                '分别跟恒生指数和沪深300指数比较收盘表现，写一份研究报告。')
    if venue == 'hk':
        question = '这次美联储议息后，港股科技开市第一天收盘表现怎么样？对照恒生指数，写一份研究报告。'
    if venue == 'mainland_only':
        question = '这次美联储议息后，分析沪深300指数首个交易日的收盘表现，不看港股。'
    if venue == 'mainland_and_hk_mechanism':
        question = '这次美联储议息后，分析沪深300指数首个交易日的收盘表现，港股只给政策传导。'
    if venue == 'technology_only':
        question = '这次美联储议息后，只核对恒生科技指数首个交易日的收盘表现，不要查询恒生指数，也不查沪深300指数。'
    if venue == 'ticker_cross':
        question = '这次美联储议息后，港股科技与000300.SH首个交易日收盘表现怎么样？港股科技对照恒生指数。'
    days = ['2026-09-16', '2026-09-17', '2026-09-18']
    hk_json = json.dumps(dict(code='0', data=[
        dict(indexCode=code, indexName=name, valueHistory=[dict(date=day, close=value)
             for day, value in zip(days, values, strict=True) if not (missing_hk_day and day == '2026-09-17')])
        for code, name, values in [('02083.00', 'Hang Seng TECH Index', ['4000', '3960', '3970']),
                                   ('00001.00', 'Hang Seng Index', ['20000', '19600', '19700'])]]))
    equity = {'000300.SH': dict(code='000300',kline=[[20260916,4200],[20260917,4242],[20260918,4300]]),
              '399975.SZ': dict(code='0',data=dict(code='399975',picupdata=[
                  [day,'100',close,'99','130','0','0','100','200']
                  for day,close in zip(days,('100','98','110'),strict=True)]))}
    hk_calls = []
    calls=[]
    ifind_calls = []

    def sent(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def fed(task, url, started, timeout, event, **options):
        sent(event)
        payload=fomc_transport()(task,url)
        return payload.replace(b'</p><p>The Committee',b'</p><p>For release at 2:00 p.m. EDT</p><p>The Committee')

    def hong_kong(task, codes, started, timeout, event, **options):
        sent(event)
        hk_calls.append(codes)
        payload = json.loads(hk_json)
        if codes == ['HSTECH.HI']:
            payload['data'] = [item for item in payload['data'] if item['indexCode'] == '02083.00']
        raw = json.dumps(payload)
        return dict(url=close_history_url(codes),original_text=raw,original_sha256=sha256(raw.encode()).hexdigest())

    def mainland(task, parameters, started, timeout, event, **options):
        sent(event)
        code=parameters['ts_code']
        calls.append(code)
        if missing_sector and code=='399975.SZ':
            raise ContractError('验收样例缺少券商指数窗口')
        payload=json.dumps(equity[code])
        return dict(url=mainland_endpoint(code)[0],original_sha256=sha256(payload.encode()).hexdigest(),
                    original_text=payload,rows=parse_mainland_history(payload,**parameters))

    def reject_ifind(task, request, timeout, event):
        operation = request.full_url.rsplit('/', 1)[-1]
        assert operation == ifind_rejection
        sent(event)
        ifind_calls.append(operation)
        raise HTTPError(request.full_url, 401, 'provider-private-rejection', {}, None)

    archive=ResearchArchive(tmp_path)
    agent=ResearchAgent(archive,ROOT,offline=False,draft_first=True,require_argument_support=True,
                        model=ModelService(ModelSettings(tmp_path),offline=False))
    credentials = {}
    if ifind_rejection:
        field = 'refresh_token' if ifind_rejection == 'get_access_token' else 'access_token'
        credentials[field] = 'offline-fixture-credential'
    agent.source_credentials={'ifind':credentials}
    try:
        with (patch('researchhelper.source_transport.official_html',side_effect=fed),
              patch('researchhelper.source_transport.official_hsi_history',side_effect=hong_kong),
              patch('researchhelper.source_transport.official_mainland_index_history',side_effect=mainland),
              patch.object(agent.collector, '_http_json', side_effect=reject_ifind),
              patch('socket.socket.connect',side_effect=AssertionError('验收不联网'))):
            with patch('researchhelper.engine.now',return_value='2026-09-19T05:10:00+08:00'):
                task=agent.create(question,research_mode='current')
            expected = dict(hong_kong=['HSTECH.HI','HSI.HI'])
            if venue == 'both':
                expected['mainland'] = ['399975.SZ','000300.SH']
            elif venue == 'ticker_cross':
                expected['mainland'] = ['000300.SH']
            elif venue in ('mainland_only', 'mainland_and_hk_mechanism'):
                expected = dict(mainland=['000300.SH'])
            elif venue == 'technology_only':
                expected = dict(hong_kong=['HSTECH.HI'])
            assert requested_markets(task) == expected
            assert direct_readout(task,policy_without_model=True)[0]=='policy_context'
            final=agent.start(task['id'])
        assert final['ledger']['used']['model_calls']==0 and final['delivery'],final.get('error')
        assert calls == expected.get('mainland', [])
        assert hk_calls == ([expected['hong_kong']] if 'hong_kong' in expected else [])
        assert ifind_calls == ([ifind_rejection] if ifind_rejection else [])
        ifind_events = [event for event in final['ledger']['dispatches'] if event.get('source') == 'ifind']
        assert len(ifind_events) == len(ifind_calls)
        if ifind_rejection:
            assert ifind_events[0]['http_status'] == 401
            assert ifind_events[0]['supplier_rejection_category'] == 'authentication_failed'
            assert not any(row['source'] == 'ifind' for row in final['source_records'])
            assert 'offline-fixture-credential' not in json.dumps(final)
        scopes=market_scopes(final)
        assert {scope['session_day'] for scope in scopes.values()}=={'2026-09-17'}
        paper = html.document_fromstring(archive.report(final['id'],1)['html'])
        page = paper.find('.//main').text_content()
        assert 'HTTP状态401' not in page and 'provider-private-rejection' not in page
        assert '会前利率预期' in page
        receipt=final['questions'][0].get('event_market_answer')
        close_windows = [(row['code'], row['window_end']) for row in final['draft_report']['calculations']
                         if row.get('comparison_kind') == 'event_close_return']
        assert all(day == '2026-09-17' for _, day in close_windows)
        if venue == 'mainland_and_hk_mechanism':
            assert final['status'] == '部分完成' and not receipt
            assert any('港股的政策传导' in gap for gap in final['gaps'])
            assert close_windows == [('000300.SH', '2026-09-17')]
            assert '沪深300指数上涨1.00%' in page
            return
        if venue in ('mainland_only', 'technology_only'):
            assert final['status'] == '已完成' and receipt == verified_event_market_answer(final, final['draft_report'])
            assert {market: scope['codes'] for market, scope in receipt['windows'].items()} == expected
            assert {code for code, _ in close_windows} == set(next(iter(expected.values())))
            return
        if missing_hk_day:
            assert not receipt and final['status'] == '部分完成'
            assert '补充区间收盘表现' in page and '2026-09-16至2026-09-18收盘区间' in page
            assert '港股首个收盘窗口' not in page
            assert [('HSTECH.HI', '2026-09-18'), ('HSI.HI', '2026-09-18')] == [
                (row['code'], row['window_end']) for row in final['draft_report']['calculations']
                if row.get('comparison_kind') == 'event_observed_return']
            return
        assert all(term in page for term in ('恒生科技指数下跌1.00%','恒生指数下跌2.00%'))
        if venue == 'hk':
            assert final['status'] == '已完成' and receipt == verified_event_market_answer(final, final['draft_report'])
            assert list(receipt['windows']) == ['hong_kong']
            return
        assert all(term in page for term in ('沪深300指数上涨1.00%', '沪深与香港收盘时刻不同'))
        if venue == 'ticker_cross':
            assert final['status'] == '已完成' and receipt == verified_event_market_answer(final, final['draft_report'])
            assert {market: scope['codes'] for market, scope in receipt['windows'].items()} == expected
            assert {code for code, _ in close_windows} == {'HSTECH.HI', 'HSI.HI', '000300.SH'}
            return
        if missing_sector:
            assert not receipt and final['status']=='部分完成'
            risk = paper.get_element_by_id('risk').text_content()
            assert '比较中证全指证券公司指数的首日涨跌仍需' in risk
            assert '中证全指证券公司指数较沪深300指数低3.00个百分点' not in page
        else:
            assert '中证全指证券公司指数较沪深300指数低3.00个百分点' in page.replace(' ','')
            spread = {row['code']: row['display'] for row in final['draft_report']['calculations']
                      if row.get('comparison_kind') == 'event_market_spread'}
            assert spread == {'HSTECH.HI': '1.00', '399975.SZ': '-3.00'}
            assert final['status']=='已完成' and receipt==verified_event_market_answer(final,final['draft_report'])
            assert receipt['windows']['mainland']['end']=='2026-09-17'
            changed=deepcopy(final['draft_report'])
            changed['logics'][-1]['analysis']+='券商上涨。'
            assert verified_event_market_answer(final,changed) is None
            changed = deepcopy(final['draft_report'])
            changed['logics'][1]['detail_analysis'] += '同期成分股业绩已确认。'
            assert verified_event_market_answer(final, changed) is None
            frozen = archive.report(final['id'], 1)['content']
            presentation = design(frozen, ROOT, profile='detailed')
            detailed = html.document_fromstring(presentation['html'])
            dataset = presentation['document']['dataset']
            assert dataset == design(frozen, ROOT, profile='standard')['document']['dataset']
            roles = ['标的基期收盘', '标的本期收盘', '基准基期收盘', '基准本期收盘']
            for calculation in (row for row in frozen['draft']['calculations']
                                if row.get('comparison_kind') == 'event_market_spread'):
                basis, = [row for row in dataset['calculations'] if row['label'] == calculation['label']]
                assert (basis['benchmark_code'], basis['base_period'], basis['period']) == (
                    calculation['benchmark_code'], '2026-09-16', '2026-09-16至2026-09-17')
                cells = [dataset['rows'][item['index']] for item in basis['input_rows']]
                assert [item['label'] for item in basis['input_rows']] == roles
                a, b, c, d = [Decimal(str(cell[3])) for cell in cells]
                assert (100 * (b / a - d / c)).quantize(Decimal('0.01')) == Decimal(calculation['display'])
                fractions = detailed.xpath('//main//div[@data-calculation-ref=$ref]/math//mfrac', ref=calculation['id'])
                assert [[child.text_content() for child in fraction] for fraction in fractions] == [
                    ['标的本期收盘', '标的基期收盘'], ['基准本期收盘', '基准基期收盘']]
                link, = detailed.xpath('//main//*[@id="summary"]//a[@data-calculation-ref=$ref]', ref=calculation['id'])
                assert link.get('data-calculation-inputs').split() == calculation['data_refs']
                targets = detailed.get_element_by_id(link.get('href')[1:]).xpath('.//tr[@data-observation-id]')
                assert [target.get('data-observation-id') for target in targets] == calculation['data_refs']
                assert all(target[2].text_content().startswith(role) for target, role in zip(targets, roles, strict=True))
            from researchhelper.draft_readout import event_relative_summary_links
            from researchhelper.draft_visuals import _calculation_dependencies

            dependencies = _calculation_dependencies(frozen)
            original = frozen['draft']
            assert len(event_relative_summary_links(original, dependencies)) == 2
            assert not event_relative_summary_links(dict(original, conclusion='另一窗口。'+original['conclusion']), dependencies)
            mismatched = deepcopy(frozen)
            changed_spread = next(calc for calc in mismatched['draft']['calculations']
                                  if calc.get('comparison_kind') == 'event_market_spread')
            changed_spread['benchmark_code'] = changed_spread['code']
            assert changed_spread['id'] not in _calculation_dependencies(mismatched)
            assert not detailed.xpath('//main/section[@id="data"]')
            assert detailed.xpath('//footer//a[@href="#complete-report-data"]')
            assert '少数权重股' in detailed.find('.//main').text_content()
            assert '少数权重股' not in page
        with pytest.raises(ContractError,match='窗口和研究指数'):
            validate_source_request(final,'official',MAINLAND_OPERATION,
                                    dict(ts_code='000001.SH',start='2026-09-13',end='2026-09-18'))
        staged=deepcopy(final)
        binding=dict(task_id=final['id'],research_version=final['version'],input_hash=final['input_hash'])
        read_gap={}
        for market, scope in scopes.items():
            ident='policy_ifind_'+market+'_closes'
            structured=dict(id=ident,source='ifind',operation='cmd_history_quotation',parameters=ifind_parameters(scope),
                            question_ids=[final['questions'][0]['id']])
            staged['draft_source_attempts'].append(dict(proposed=structured,encoded=structured,binding=binding))
            read_gap[market]='数据需求'+ident+'：请配置ResearchHelper独立Access Token或Refresh Token'
            agent._gap(staged,read_gap[market],structured['question_ids'])
        unrelated='另一个时间窗仍缺收盘读数。'
        denied='数据需求policy_ifind_hong_kong_closes：来源已遇到授权权限失败'
        agent._gap(staged,unrelated)
        agent._gap(staged,denied)
        _resolve_policy_market_gaps(agent,staged,observations(staged))
        assert unrelated in staged['gaps'] and denied in staged['gaps']
        assert read_gap['hong_kong'] not in staged['gaps']
        assert (read_gap['mainland'] in staged['gaps'])==missing_sector
        assert all(item['resolution']['source_refs'] for item in staged['resolved_gap_records'])
    finally:
        agent.close_runtime()


def fomc_transport(*, earlier=True, broken_header=False, directory_fails=False, runoff=''):
    from researchhelper.contracts import ContractError

    entries = ''.join(f'<a href="{path}">Statement</a>' for path in (JULY, SEPTEMBER, NOVEMBER)).encode()
    pages = {
        SEPTEMBER: statement('September 17, 2026' if broken_header else 'September 16, 2026',
            'The Committee decided to raise the target range for the federal funds rate '
            'by 1/4 percentage point to 3-3/4 to 4 percent. The Committee will assess incoming data.' + runoff),
        JULY: statement('July 29, 2026', 'The Committee decided to maintain the target range '
                       'for the federal funds rate at 3-1/2 to 3-3/4 percent.'),
        NOVEMBER: statement('November 4, 2026', 'The Committee decided to lower the target range '
                            'for the federal funds rate to 3.625 to 3.875 percent.'),
    }

    def transport(_task, url, *_args, **_kwargs):
        if url == catalogue_url('0', channel='fed_fomc'):
            if directory_fails:
                raise ContractError('离线夹具：官网目录暂不可用')
            return entries
        path = url.removeprefix('https://www.federalreserve.gov')
        if not earlier and path == JULY:
            raise ContractError('离线夹具：7月声明暂不可用')
        return pages[path]

    return transport


def retain_fomc(session, task, *, earlier=True, broken_header=False):
    from researchhelper.evidence import EvidenceCollector

    collector = EvidenceCollector(offline=False)
    with patch('researchhelper.source_transport.official_html', side_effect=fomc_transport(earlier=earlier, broken_header=broken_header)):
        catalogue = collector.external(task, 'official', 'release_catalog', {'channel': 'fed_fomc', 'page': '0'}, {})
        task['source_records'].append(catalogue)
        for choice in release_choices(task, with_details=True):
            if choice['path_date_hint'] == '2026-07-29' and not earlier:
                continue
            parameters = {key: choice[key] for key in ('catalog_id', 'release_id')}
            task['source_records'].append(collector.external(task, 'official', 'release_original', parameters, {}))
    session.archive.save(task)


def retain_industry(session, task, *, numeric=True):
    parameters = dict(searchtype='stock', searchstring='证券行业股票，2026年半年报营业收入，2026年半年报归属于母公司所有者的净利润')
    payload = dict(errorcode=0, tables=[dict(table={
        '股票代码': ['600030.SH', '600999.SH'], '股票简称': ['合成甲', '合成乙'],
        '所属同花顺行业': ['供方分类甲', '供方分类乙'],
        REVENUE: [100, '--'] if numeric else ['--', None],
        PROFIT: [0, -4] if numeric else [None, 'N/A'], '市值[20260630]': [12, 14]})])
    source = snapshot_record(task, 'ifind', 'smart_stock_picking', parameters, payload)
    event = dict(kind='data_requests', batch=task['batch'], status='成功', fingerprint=source['request_hash'],
                 transport_isolated=True, network_request_started=True, network_worker_reaped=True)
    task['ledger']['dispatches'].append(event)
    task['source_records'].append(_record_current_acquisition(task, source, event))
    session.archive.save(task)


def papers(session, task):
    final = session.draft(task['id'])
    assert final['delivery'] and final['ledger']['used']['model_calls'] == 0, final.get('error')
    report = session.archive.report(final['id'], final['version'])
    return final, [html.document_fromstring(page) for page in (report['html'], render(report['content'], ROOT, report_profile='detailed'))]


def test_report_reads_only_the_requested_statements_and_links_both_originals(session):
    task = session.create(FOMC, research_mode='current', entry='事件')
    retain_fomc(session, task)
    final, views = papers(session, task)
    assert final['ledger']['used']['data_requests'] == task['ledger']['used']['data_requests']
    assert final['draft_report']['title'] == 'FOMC目标利率区间核对'
    assert final['status'] == '已完成'
    question, = final['questions']
    assert question['status'] == '已回答' and len(question['fomc_answer']['source_refs']) == 2
    tampered = deepcopy(final['draft_report'])
    tampered['quantity_links']['conclusion']['links'].pop()
    assert verified_fomc_answer(final, tampered) is None
    for paper in views:
        summary = paper.get_element_by_id('summary')
        assert '上下限均上调0.25个百分点' in summary.text_content()
        links = summary.xpath('.//a[@class="quantity-link"]')
        assert [link.text_content() for link in links] == ['3.5%至3.75%', '3.75%至4%']
        for link in links:
            source = paper.get_element_by_id(link.get('href')[1:]).text_content()
            assert '美联储' in source and 'The Committee decided' in source and 'Last Update' not in source
        decisions = paper.xpath('//main//q/text()')
        assert len(decisions) == 2 and all(value.startswith('The Committee decided') for value in decisions)
        assert all('assess incoming data' not in value for value in decisions)


@pytest.mark.parametrize(('has_previous', 'bad_current_date', 'available', 'missing'), [
    (False, False, '3.75%至4%', '2026-07-29的声明目标利率区间尚未核对'),
    (True, True, '3.5%至3.75%', '2026-09-16的声明目标利率区间尚未核对'),
])
def test_incomplete_statement_comparison_keeps_the_verified_other_side(session, has_previous, bad_current_date, available, missing):
    task = session.create(FOMC, research_mode='current', entry='事件')
    retain_fomc(session, task, earlier=has_previous, broken_header=bad_current_date)
    final, views = papers(session, task)
    assert final['status'] == '部分完成'
    assert not final['questions'][0].get('fomc_answer')
    assert any(missing in gap for gap in final['gaps'])
    assert available in final['draft_report']['conclusion']
    assert any(missing in note for note in final['draft_report']['readout_gaps'])
    for paper in views:
        assert missing in paper.find('.//main').text_content()
        assert '上下限均上调' not in paper.find('.//main').text_content()


def test_fomc_readout_refuses_cross_task_or_tampered_excerpt(session):
    task = session.create(FOMC, research_mode='current', entry='事件')
    retain_fomc(session, task)
    excerpts = retained_public_excerpts(task, verify_text=True)
    assert len(excerpts) == 2
    excerpts[0]['excerpt_hash'] = 'tampered'
    assert len(fomc_readout(task, excerpts)['links']) == 1
    foreign = deepcopy(task)
    foreign['id'] += '-foreign'
    assert retained_public_excerpts(foreign, verify_text=True) == []
    assert fomc_readout(foreign, excerpts)['links'] == []


def test_selection_keeps_historical_cutoffs_and_exclusion_requests_outside_current_readout():
    assert fomc_rate_request(dict(question=FOMC, research_mode='historical')) is None
    assert fomc_rate_request(dict(question=FOMC + '不比较上次。', research_mode='current')) is None
    assert fomc_rate_request(dict(question='核对美联储最近两次FOMC目标利率区间。', research_mode='current'))['previous']


@pytest.mark.parametrize(('options', 'expected'), [
    ({}, '上下限均上调0.25个百分点'),
    ({'earlier': False}, '两次声明的区间变化暂缺'),
    ({'directory_fails': True}, '前次声明日期尚未核实'),
])
def test_app_direct_request_acquires_only_bound_statements_and_does_not_call_model(tmp_path, options, expected):
    def unexpected_model(*_args, **_kwargs):
        raise AssertionError('Explicit statement comparison requires no model')

    with patch('researchhelper.source_transport.official_html', side_effect=fomc_transport(**options)) as transport:
        agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False,
                              draft_first=True, model=SimpleNamespace(reason=unexpected_model))
        try:
            task = agent.create(FOMC + '生成报告。', research_mode='current', entry='事件')
            assert direct_fomc_rate_request(task)['previous']
            final = agent.start(task['id'])
            assert final['delivery'] and final['ledger']['used']['model_calls'] == 0, final.get('error')
            urls = [call.args[1] for call in transport.call_args_list]
            expected_urls = [catalogue_url('0', channel='fed_fomc')]
            if not options.get('directory_fails'):
                expected_urls.extend('https://www.federalreserve.gov' + url for url in (JULY, SEPTEMBER))
            assert urls == expected_urls
            assert final['ledger']['used']['data_requests'] == len(expected_urls)
            report = agent.archive.report(task['id'], 1)
            assert expected in html.document_fromstring(report['html']).find('.//main').text_content()
            if options:
                assert '上下限均上调' not in final['draft_report']['conclusion']
        finally:
            agent.close_runtime()


@pytest.mark.parametrize(('failure', 'http_status', 'limits', 'outcome'), [
    ('connection_interrupted', None, None, 'recovered'),
    ('http_failure', 503, None, 'still_unavailable'),
    ('tls_failure', None, None, 'stopped'),
    ('permission_denied', 403, None, 'stopped'),
    ('rate_limited', 429, None, 'stopped'),
    ('transport_timeout', None, {'data_requests': 1}, 'stopped'),
])
def test_fomc_anonymous_html_reconnect_is_bounded_and_metered(tmp_path, failure, http_status, limits, outcome):
    from researchhelper.transport import TransportFailure

    calendar = catalogue_url('0', channel='fed_fomc')
    host = 'https://www.federalreserve.gov'
    target = host + SEPTEMBER
    seen = []
    available = fomc_transport()

    def transport(task, url, started, timeout, event, **options):
        seen.append(url)
        assert 0 < timeout <= 12
        event.update(network_request_started=True, transport_isolated=True, network_worker_reaped=True)
        if url in (calendar, target) and (seen.count(url) == 1 or outcome == 'still_unavailable'):
            event['failure_code'] = failure
            if http_status is not None:
                event['http_status'] = http_status
            raise TransportFailure(failure, '离线夹具：官方响应中断', http_status)
        return available(task, url)

    with patch('researchhelper.source_transport.official_html', side_effect=transport):
        agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True)
        try:
            options = dict(limits=limits) if limits else {}
            task = agent.create(FOMC, research_mode='current', entry='事件', **options)
            final = agent.start(task['id'])
        finally:
            agent.close_runtime()
    expected = ([calendar, calendar, host + JULY, target, target] if outcome == 'recovered'
                else [calendar, calendar] if outcome == 'still_unavailable' else [calendar])
    assert seen == expected
    events = [event for event in final['ledger']['dispatches'] if event['kind'] == 'data_requests']
    assert len(events) == final['ledger']['used']['data_requests'] == len(seen)
    assert final['ledger']['used']['model_calls'] == 0
    assert final['status'] == ('已完成' if outcome == 'recovered' else '部分完成')
    if outcome == 'recovered':
        assert [event['attempt'] for event in events] == [1, 2, 1, 1, 2]
        assert [event['status'] for event in events] == ['失败', '成功', '成功', '失败', '成功']
        assert events[0]['fingerprint'] == events[1]['fingerprint']
        assert events[3]['fingerprint'] == events[4]['fingerprint']
        for record in final['source_records']:
            if record['operation'] == 'release_original':
                index = record['acquisition']['dispatch_index']
                assert events[index]['status'] == '成功'
                assert events[index]['response_snapshot_hash'] == record['snapshot_hash']


@pytest.mark.parametrize('question', [
    FOMC + '解释对美股估值的影响。', FOMC + '只用iFinD。', FOMC + '只用附件。',
    '请核对美联储最近两次FOMC声明的目标利率区间，并比较前次变化，再分析原因。',
])
def test_automatic_statement_fetch_does_not_capture_other_research_or_source_instructions(session, question):
    task = session.create(question, research_mode='current', entry='事件')
    assert direct_fomc_rate_request(task) is None


@pytest.mark.parametrize('writer_available', [True, False])
def test_event_research_collects_bound_decisions_before_inference(tmp_path, writer_available):
    phases = []

    def reason(task, messages, *, phase, **_):
        phases.append(phase)
        assert [row['operation'] for row in task['source_records']] == ['release_catalog', 'release_original', 'release_original']
        if phase == 'draft_plan':
            return '{"data_requests":[]}'
        if not writer_available:
            raise ContractError('Test writer unavailable')
        documents = json.loads(messages[1]['content'])['data']['documents']
        assert len(documents) == 2 and all(doc['parts'] for doc in documents)
        assert '会议声明可核对的政策利率区间及前次变化' in messages[0]['content']
        return json.dumps(dict(title='美联储政策与港股科技估值', report_scope='mechanism',
            conclusion='政策变化提供了折现率分析的起点，市场定价影响仍须结合利率预期验证。',
            logics=[dict(title='折现率渠道', argument=dict(claim='折现率变化对远期现金流估值的影响更大。',
                evidence='两份会议声明用于确定政策区间的调整方向。',
                reasoning='政策利率调整只有在实际利率与风险溢价发生相应变化时才会改变折现率。',
                condition='同期盈利预期与汇率波动也可能影响估值，需对照同一窗口的数据。'),
                source_refs=[doc['source_ref'] for doc in documents])]))

    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False,
                          draft_first=True, model=SimpleNamespace(reason=reason))
    try:
        task = agent.create(FOMC_RESEARCH, research_mode='current', entry='事件')
        assert direct_readout(task) is None
        assert research_fomc_rate_request(task) == dict(dates=('2026-09-16',), previous=True, compare=True)
        with patch('researchhelper.source_transport.official_html', side_effect=fomc_transport()) as wire:
            final = agent.start(task['id'])
        assert final['delivery'] and final['run_mode'] == 'model' and final['status'] == '部分完成'
        assert phases == ['draft_plan', 'draft_report']
        assert [call.args[1] for call in wire.call_args_list] == [catalogue_url('0', channel='fed_fomc'),
            'https://www.federalreserve.gov' + JULY, 'https://www.federalreserve.gov' + SEPTEMBER]
        conclusion = final['draft_report']['conclusion']
        assert '上下限均上调0.25个百分点' in conclusion
        if writer_available:
            assert '利率预期' in conclusion
            logic, = final['draft_report']['logics']
            assert len(logic['source_refs']) == 2 and '风险溢价' in logic['analysis']
            report = agent.archive.report(task['id'], 1)
            for paper in (report['html'], render(report['content'], ROOT, report_profile='detailed')):
                doc = html.document_fromstring(paper)
                links = doc.get_element_by_id('summary').xpath('.//a[@class="quantity-link"]')
                assert [link.text_content() for link in links] == ['3.5%至3.75%', '3.75%至4%']
                assert 'FOMC声明原文' not in doc.find('.//main').text_content()
        else:
            assert '具体对象的实际影响需结合相应证据判断' in conclusion
    finally:
        agent.close_runtime()


def test_skill_offers_event_originals_to_host_without_claiming_a_direct_answer(tmp_path):
    api = Session(tmp_path, allow_network=True)
    try:
        task = api.create(FOMC_RESEARCH)
        tools = api.tools(task['id'], scope='acquisition')
        assert 'direct_report' not in tools
        catalogue, = tools['stated_official_requests']
        assert catalogue['parameters'] == dict(channel='fed_fomc', page='0')
        for directive in ('只用iFinD。', '只用附件。', '不要查询美联储。'):
            restricted = api.create(FOMC_RESEARCH + directive)
            assert 'stated_official_requests' not in api.tools(restricted['id'], scope='acquisition')
    finally:
        api.agent.close_runtime()


def test_natural_fomc_question_retrieves_the_meeting_and_qualifies_transmission(tmp_path):
    question = '2026年9月16日美联储议息会议对港股科技估值有什么影响？请研究。'

    def reason(task, messages, *, phase, **kwargs):
        if phase == 'draft_plan':
            return '{"data_requests":[]}'
        raise ContractError('Use the evidence-based report without a live model')

    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False,
                          draft_first=True, model=SimpleNamespace(reason=reason))
    try:
        task = agent.create(question, research_mode='current')
        assert research_fomc_rate_request(task) == dict(dates=('2026-09-16',), previous=True, compare=True)
        for alternative in ('如果' + question, question + '只用iFinD。'):
            assert research_fomc_rate_request(agent.create(alternative, research_mode='current')) is None
        with patch('researchhelper.source_transport.official_html', side_effect=fomc_transport()) as wire:
            final = agent.start(task['id'])
        assert wire.call_count == 3 and final['delivery']
        draft = final['draft_report']
        assert '上下限均上调0.25个百分点' in draft['conclusion']
        assert '远期现金流' in draft['logics'][0]['analysis']
        assert '下一可交易时段' in draft['logics'][0]['analysis']
        assert '会前利率预期' in draft['logics'][1]['analysis']
    finally:
        agent.close_runtime()


@pytest.mark.parametrize(('description', 'expected'), [
    ('2026年7月29日FOMC会议后', True),
    ('FOMC于2026-07-29的会议后', True),
    ('2026年7月29日美联储 FOMC会议后', True),
    ('2026年7月29日美联储会议后', False),
    ('2026年7月29日FOMC会议纪要公布后', False),
    ('2026年7月29日美联储议息会议的记者会后', False),
    ('假设2026年7月29日FOMC会议后', False),
])
def test_natural_fomc_meeting_routes_only_to_the_named_policy_decision(tmp_path, description, expected):
    question = description + '，两年期和十年期美债收益率怎么走？结合期限利差写一份研究报告。不要下载PDF。'
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True)
    try:
        task = agent.create(question, research_mode='current')
        request = research_fomc_rate_request(task)
        if not expected:
            assert request is None
            return
        assert request == dict(dates=('2026-07-29',), previous=True, compare=True)
        assert direct_readout(task, policy_without_model=True) == ('policy_context', request)
    finally:
        agent.close_runtime()


def test_fed_website_scope_keeps_the_official_acquisition_and_report(tmp_path):
    from researchhelper.evidence import data_request_contract, validate_source_request
    from researchhelper.output_schema import _matches, _planned_request_schemas

    question = ('研究2026年9月16日美联储议息，解释利率变化和结束缩表对美债定价的影响。'
                '只用美联储官网，别下载PDF。')

    def reason(task, messages, *, phase, **kwargs):
        if phase == 'draft_plan':
            return '{"data_requests":[]}'
        raise ContractError('Use the evidence-based report without a live model')

    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False,
                          draft_first=True, model=SimpleNamespace(reason=reason))
    try:
        task = agent.create(question, research_mode='current')
        tools = data_request_contract(task, first_report=True)['tools']
        assert [(row['source'], row['operation']) for row in tools] == [
            ('official','release_catalog'), ('official','release_original')]
        fed = dict(channel='fed_fomc', page='0')
        other = dict(channel='nbs_release', page='0')
        assert tools[0]['available_parameter_sets'] == [fed]
        schema_request = dict(id='fed_calendar', source='official', operation='release_catalog',
            parameters=fed, question_ids=[task['questions'][0]['id']], selection_reason='核对政策声明')
        schemas = _planned_request_schemas(task)
        assert any(_matches(schema_request, schema) for schema in schemas)
        assert not any(_matches(dict(schema_request, parameters=other), schema) for schema in schemas)
        with pytest.raises(ContractError):
            validate_source_request(task, 'official', 'release_catalog', other)
        with pytest.raises(ContractError):
            validate_source_request(task, 'ifind', 'cmd_history_quotation', {})
        for directive in ('全程离线。', '仅使用本地归档。', '只用iFinD。'):
            restricted = agent.create(question + directive, research_mode='current')
            assert research_fomc_rate_request(restricted) is None
        runoff = ' The Committee decided to conclude the reduction of its aggregate securities holdings on October 5.'
        with patch('researchhelper.source_transport.official_html', side_effect=fomc_transport(runoff=runoff)) as wire:
            final = agent.start(task['id'])
        draft = final['draft_report']
        assert final['delivery'] and len(draft['logics']) == 2
        assert '上下限均上调0.25个百分点' in draft['conclusion']
        assert '10月5日结束证券持仓缩减' in draft['conclusion']
        assert '短端美债收益率可能上行' in str(draft['logics'][0]['mechanism'])
        assert '长端期限溢价可能回落' in str(draft['logics'][1]['mechanism'])
        assert '联邦基金利率期货' in draft['logics'][0]['detail_analysis']
        assert '财政部净发行' in draft['logics'][1]['detail_analysis']
        assert '两地股票' not in str(draft['logics'])
        assert draft['logics'][1]['source_refs'] == [final['source_records'][-1]['id']]
        assert '策略逻辑二' in draft['logics'][1]['display_heading']
        assert [call.args[1] for call in wire.call_args_list] == [
            catalogue_url('0', channel='fed_fomc'),
            'https://www.federalreserve.gov' + JULY,
            'https://www.federalreserve.gov' + SEPTEMBER,
        ]
    finally:
        agent.close_runtime()


def test_skill_exposes_catalogue_then_uses_the_same_bound_original_requests(tmp_path):
    api = Session(tmp_path, allow_network=True)
    question = '仅用美联储官网原文核对最近两次FOMC声明的联邦基金目标利率区间，生成报告。'
    try:
        task = api.create(question)
        ident = task['id']
        with patch('researchhelper.source_transport.official_html', side_effect=fomc_transport()) as wire:
            tools = api.tools(ident, scope='acquisition')
            assert tools['direct_report'] == 'draft(task_id)'
            catalogue, = tools['stated_official_requests']
            assert catalogue['operation'] == 'release_catalog'
            api.draft(ident, data_requests=[catalogue], defer_delivery=True)
            originals = api.tools(ident, scope='acquisition')['stated_official_requests']
            assert [row['id'] for row in originals] == ['stated_fomc_20260916', 'stated_fomc_20261104']
            api.draft(ident, data_requests=originals, defer_delivery=True)
            tools = api.tools(ident, scope='acquisition')
            assert not tools['stated_official_requests'] and 'direct_report' not in tools
            final = api.draft(ident)
        assert wire.call_count == final['ledger']['used']['data_requests'] == 3
        assert final['ledger']['used']['model_calls'] == 0
        assert '上下限均下调0.125个百分点' in final['draft_report']['conclusion']
    finally:
        api.agent.close_runtime()


def test_industry_coverage_counts_valid_cells_without_plotting_unverified_amounts(session):
    task = session.create(INDUSTRY, research_mode='current', entry='行业')
    retain_industry(session, task)
    final, views = papers(session, task)
    draft = final['draft_report']
    assert draft['organization'] == 'fact' and draft['title'] == '证券行业财务样本核对'
    assert set(row['field'] for row in draft['facts']) == {REVENUE, PROFIT}
    assert '无法计算行业覆盖率' in draft['conclusion'] and '2个证券代码' in draft['conclusion']
    for paper in views:
        coverage = paper.get_element_by_id('sample-coverage')
        assert [row.xpath('./td/text()')[-2:] for row in coverage.xpath('.//tbody/tr')][:2] == [['1', '1'], ['2', '0']]
        assert not paper.xpath('//main//div[@role="img"]')
        assert [text for text in paper.xpath('//th[@scope="row"]/text()') if text == '600030.SH']
    assert '市值[20260630]' in final['source_records'][0]['snapshot']['tables'][0]['table']


def test_newly_received_columns_never_repair_a_changed_copy(session):
    task = session.create(INDUSTRY, research_mode='current', entry='行业')
    retain_industry(session, task)
    before = fingerprint(task)
    assert len(observations(task)) == 4 and fingerprint(task) == before
    task['source_records'][0]['snapshot']['tables'][0]['table'][REVENUE][0] = 99
    assert observations(task) == []


def test_local_delivery_still_opens_with_a_sample_and_all_requested_values_missing(session):
    task = session.create(INDUSTRY, research_mode='current', entry='行业')
    retain_industry(session, task, numeric=False)
    task.update(status='已取消', batch=1)
    session.archive.save(task)
    final = session.finish_draft(task['id'])
    assert final['delivery'] and final['ledger']['used']['data_requests'] == 0, final.get('error')
    assert all(row['value'] is None for row in final['draft_report']['facts'])
    assert '营业收入0条，缺2条' in final['draft_report']['conclusion']
