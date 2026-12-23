import json
from copy import deepcopy
from datetime import date
from decimal import Decimal
from unittest.mock import patch
from urllib.error import HTTPError

import pytest
from lxml import html

from tests import ROOT
from researchhelper import etf_trading
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, fingerprint, now
from researchhelper.draft_analysis import analyze
from researchhelper.draft_readout import etf_product_readout
from researchhelper.draft_sources import observations
from researchhelper.draft_workflow import direct_readout
from researchhelper.engine import ResearchAgent
from researchhelper.etf_comparison import comparison_scope, filing_requests
from researchhelper.etf_sources import parse_snapshot as parse_pcf
from researchhelper.evidence import _record_current_acquisition
from researchhelper.mainland_schedule import POLICY as SCHEDULE_POLICY, VERSION as SCHEDULE_VERSION, latest_possible_session
from researchhelper.report_designer import render_html
from researchhelper.source_catalogue import official_record_label

SH_CODE = '510300.SH'
SZ_CODE = '159925.SZ'
QUESTION = f'比较沪深300ETF {SH_CODE}和{SZ_CODE}最近2个共同交易日的日均成交额和收盘折溢价。'


def research(question=QUESTION):
    return dict(id='ETF-window', version=1, batch=1, created_at=now(), cutoff='2026-11-23T10:00:00+08:00',
                question=question, questions=[dict(id='q1', required=True, question=question)], objects=[],
                research_mode='current', entry='混合', intent='综合研究', draft_first_version=1,
                official_source_expansion_version=1, official_etf_listing_version=1, official_etf_pcf_version=2,
                official_etf_trading_version=1, ledger={'dispatches': []}, source_records=[])


def retain(state, operation, code, snapshot):
    request = dict(source='official', operation=operation, parameters={'ts_code': code})
    record = dict(request, kind='api', status='成功待核验', task_id=state['id'], research_version=state['version'],
                  id=f'{code}-{operation}', obtained_at=now(), snapshot=snapshot, hash=fingerprint(snapshot),
                  request_hash=fingerprint(request))
    event = dict(kind='data_requests', status='成功', fingerprint=record['request_hash'], batch=1,
                 transport_isolated=True, network_request_started=True, network_worker_reaped=True)
    state['ledger']['dispatches'].append(event)
    state['source_records'].append(_record_current_acquisition(state, record, event))
    return record


def retained_market(state, monkeypatch, *, nav_date='2026-11-19', extra_latest=True):
    sh = [[20261118, 4.12, 800000000], [20261119, 4.1, 1000000000], [20261120, 4.07, 1400000000]]
    sz = [['2026-11-19', 4.0, 3.9, 3.9, 4.1, 0, 0, 1, 100000000],
          ['2026-11-20', 4.0, 3.8, 3.8, 4.1, 0, 0, 1, 200000000]]
    if extra_latest:
        sh.append([20261123, 9, 999])
        sz.append(['2026-11-23', 9, 9, 9, 9, 0, 0, 1, 999])
    for code, data in [(SH_CODE, dict(code='510300', kline=sh)),
                       (SZ_CODE, dict(code='0', data=dict(code='159925', picupdata=sz)))]:
        retain(state, etf_trading.DAILY, code, etf_trading.parse_snapshot(
            etf_trading.DAILY, code, json.dumps(data).encode()))
    payload = {'result': [dict(TRADE_CODE='510300', FUND_NAME='沪深300ETF甲方', TRADING_DAY='20261120',
                               PRE_TRADING_DAY='20261119', NAV='￥4.0')]}
    retain(state, 'etf_pcf', SH_CODE, parse_pcf(json.dumps(payload).encode(), SH_CODE, state['cutoff']))
    monkeypatch.setattr(etf_trading, '_nav_records', lambda code, raw: [(nav_date, 4.0)])
    return retain(state, etf_trading.NAV_HISTORY, SZ_CODE,
                  etf_trading.parse_snapshot(etf_trading.NAV_HISTORY, SZ_CODE, b'synthetic NAV response'))


def readout(state):
    facts = observations(state)
    calculations = analyze(state, facts)['results']
    return facts, calculations, etf_product_readout(state, facts, calculations)


def test_trading_uses_four_public_operations_and_no_pdf():
    state = research()
    kind, scope = direct_readout(state)
    assert kind == 'etf_comparison' and scope['codes'] == [SZ_CODE, SH_CODE]
    assert filing_requests(state, scope) == []
    operations = {(item['operation'], item['parameters']['ts_code'])
                  for item in etf_trading.trading_requests(state, scope)}
    assert operations == {(etf_trading.DAILY, SH_CODE), (etf_trading.DAILY, SZ_CODE),
                          ('etf_pcf', SH_CODE), (etf_trading.NAV_HISTORY, SZ_CODE)}
    with pytest.raises(ContractError):
        etf_trading.validate_request(state, etf_trading.DAILY, {'ts_code': '510330.SH'})


def test_daily_rows_mean_and_same_day_price_nav_use_actual_evidence(monkeypatch):
    state = research()
    nav = retained_market(state, monkeypatch)
    facts, results, report = readout(state)
    assert official_record_label(nav) == '深交所ETF单位净值'
    assert {fact['period'] for fact in facts} == {'2026-11-19', '2026-11-20'}
    means = {row['code']: Decimal(row['exact']) for row in results if row.get('comparison_kind')=='etf_turnover_mean'}
    assert means == {SH_CODE: 1200000000, SZ_CODE: 150000000}
    premiums = {row['code']: Decimal(row['display']) for row in results
                if row.get('comparison_kind')=='etf_exchange_close_premium'}
    assert premiums == {SH_CODE: Decimal('2.5'), SZ_CODE: Decimal('-2.5')}
    assert report['coverage']['trading'] == dict(turnover_days=['2026-11-19','2026-11-20'],
                                                valuation_day='2026-11-19')
    assert [part['title'] for part in report['sections']] == ['二级市场成交活跃度', '同日收盘折溢价']


@pytest.mark.parametrize('defect', ['wrong_valuation_day', 'changed_retained_cell'])
def test_missing_comparable_nav_preserves_turnover_and_reports_partial(monkeypatch, defect):
    state = research()
    nav = retained_market(state, monkeypatch, nav_date='2026-11-20' if defect=='wrong_valuation_day' else '2026-11-19')
    if defect=='changed_retained_cell':
        nav['snapshot']['rows'][0]['nav'] = '100'
    facts, calculations, report = readout(state)
    assert not any(row['field']==etf_trading.NAV for row in facts)
    assert sum(row.get('comparison_kind')=='etf_turnover_mean' for row in calculations) == 2
    assert report['coverage'] is None and '配对覆盖不足' in report['sections'][1]['analysis']


def test_deterministic_path_keeps_missing_execution_depth_unanswered(monkeypatch):
    state = research(QUESTION+'评估1000万元买单的执行条件。')
    assert direct_readout(state)[1]['trading']['ticket'] == '10000000'
    retained_market(state, monkeypatch)
    _, results, report = readout(state)
    ratios = {row['code']: row['display'] for row in results if row.get('comparison_kind')=='etf_ticket_participation'}
    assert ratios == {SH_CODE:'0.83', SZ_CODE:'6.67'}
    assert report['coverage'] is None
    assert '日均成交额的比例' in report['sections'][0]['analysis']
    assert '同步盘口核验' in report['conclusion']


def test_incomplete_time_window_and_special_requested_statistics_are_not_marked_complete():
    state = research(QUESTION.replace('最近2个共同交易日', '最近一个月'))
    assert comparison_scope(state, direct=True) is None
    assert comparison_scope(state)['trading']['unresolved_window']
    state = research(QUESTION.replace('的日均成交额', '的最低成交额'))
    assert comparison_scope(state, direct=True) is None


@pytest.mark.parametrize(('code', 'condition', 'exchange_used', 'answered'), [
    (SH_CODE, 'no_credentials', True, True),
    (SZ_CODE, '401', True, True),
    (SH_CODE, 'healthy', False, True),
    (SH_CODE, '403', False, False),
    (SH_CODE, 'no_trade', True, False),
    (SH_CODE, 'stale', True, False),
    (SH_CODE, 'before_close', True, True),
    (SH_CODE, 'weekend', True, True),
    (SZ_CODE, 'holiday', True, True),
    (SH_CODE, 'wrong_code', True, False),
    (SH_CODE, 'ifind_only', False, False),
    (SH_CODE, 'local_only', False, False),
])
def test_latest_etf_close_uses_verified_exchange_only_when_ifind_unavailable(
        tmp_path, code, condition, exchange_used, answered):
    when = '14:30' if condition == 'before_close' else '18:00'
    day = {'weekend': '2026-10-31', 'holiday': '2026-10-07'}.get(condition, '2026-10-29')
    cutoff = f'{day}T{when}:00+08:00'
    question = f'核对{code}最近一个交易日的收盘价。'
    if condition == 'ifind_only':
        question = f'核对{code}最近一个交易日的收盘价，仅用iFinD。'
    if condition == 'local_only':
        question = '禁止联网，' + question
    credentials = ({'ifind': {'access_token': 'fixture'}}
                   if condition in ('401', '403', 'healthy') else {})
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True, require_argument_support=True,
                          source_credentials=credentials)

    def mark(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def exchange(_task, operation, requested_code, _started, _timeout, event, **_options):
        assert (operation, requested_code) == (etf_trading.DAILY, code)
        mark(event)
        rows = [('2026-10-28', '4.152', 900000)]
        if condition != 'stale':
            rows.append(('2026-10-29', '4.111', 0 if condition == 'no_trade' else 800000))
        rows.append(('2026-10-30', '9.900', 1100000))
        if condition == 'weekend':
            rows.extend([('2026-10-31', '9.999', 2000), ('2026-11-02', '9.890', 1000)])
        if condition == 'holiday':
            rows[:0] = [('2026-09-30', '4.319', 900000), ('2026-10-06', '9.999', 2000)]
        parsed_code = '510330' if condition == 'wrong_code' else requested_code[:6]
        if requested_code.endswith('.SH'):
            payload = dict(code=parsed_code, kline=[[day.replace('-', ''), close, amount]
                                                   for day, close, amount in rows])
        else:
            payload = dict(code='0', data=dict(code=parsed_code, picupdata=[
                [day, 4.13, close, 4.10, 4.15, 0, 0, 1, amount] for day, close, amount in rows]))
        return etf_trading.parse_snapshot(operation, requested_code, json.dumps(payload).encode())

    def ifind(_task, request, _timeout, event):
        mark(event)
        if condition != 'healthy':
            raise HTTPError(request.full_url, int(condition), 'fixture rejection', {}, None)
        assert event['operation'] in ('get_trade_dates', 'cmd_history_quotation')
        if event['operation'] == 'get_trade_dates':
            return dict(errorcode=0, tables=[dict(time=['2026-10-29'])])
        return dict(errorcode=0, tables=[dict(thscode=code, time=['2026-10-29'], table={'close': [4.184]})])

    try:
        with (patch('researchhelper.engine.now', return_value=cutoff),
              patch('socket.socket.connect', side_effect=AssertionError('Offline fixture')),
              patch('researchhelper.source_transport.official_etf_trading', side_effect=exchange) as public,
              patch.object(agent.collector, '_http_json', side_effect=ifind) as primary):
            result = agent.start(agent.create(question, research_mode='current')['id'])
        assert public.call_count == int(exchange_used)
        assert primary.called == bool(credentials)
        assert result['ledger']['used']['model_calls'] == 0
        proof = result['questions'][0].get('market_close_answer')
        if not answered:
            assert proof is None
            if condition in ('no_trade', 'stale'):
                assert '最近交易日尚未核实' in result['draft_report']['conclusion']
                assert '4.152' in result['draft_report']['conclusion']
            return
        assert result['status'] == '已完成', result.get('gaps')
        cell, = proof['cells']
        if condition == 'healthy':
            assert cell['raw_value'] == 4.184
            return
        expected = {
            'before_close': ('2026-10-28', '4.152'), 'weekend': ('2026-10-30', '9.900'),
            'holiday': ('2026-09-30', '4.319'),
        }.get(condition, ('2026-10-29', '4.111'))
        assert (cell['day'], cell['raw_value']) == expected
        assert cell['unit'] == '元/份'
        content = agent.archive.report(result['id'], 1)['content']
        assert content[SCHEDULE_POLICY] == SCHEDULE_VERSION
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(render_html(content, ROOT, profile=profile))
            ref, = page.get_element_by_id('summary').xpath('.//a[@class="quantity-link"]')
            assert ref.text_content() == expected[1].rstrip('0').rstrip('.')
            assert expected[1] in page.get_element_by_id(ref.get('href')[1:]).text_content()
        altered = deepcopy(content)
        record, = altered['source_records']
        altered['etf_trading_replay']['events'][record['id']]['operation'] = 'date_sequence'
        assert not etf_trading.frozen_latest_close_refs(altered, altered['draft']['facts'])
        altered = deepcopy(content)
        altered['draft']['facts'][0]['locator']['row'] = 999
        assert not etf_trading.frozen_latest_close_refs(altered, altered['draft']['facts'])
        if condition in ('weekend', 'holiday'):
            legacy_policy = dict(content)
            legacy_policy.pop(SCHEDULE_POLICY)
            assert not etf_trading.frozen_latest_close_refs(legacy_policy, legacy_policy['draft']['facts'])
    finally:
        agent.close_runtime()


@pytest.mark.parametrize(('cutoff', 'first', 'last', 'expected'), [
    ('2025-10-08', '2025-09-28', '2025-10-08', '2025-09-30'),
    ('2026-02-23', '2026-02-12', '2026-02-23', '2026-02-13'),
    ('2026-10-07', '2026-10-01', '2026-10-07', None),
    ('2026-10-08', '2026-10-01', '2026-10-08', '2026-10-08'),
    ('2026-10-10', '2026-10-01', '2026-10-10', '2026-10-09'),
    ('2027-01-02', '2026-12-29', '2027-01-02', '2027-01-01'),
])
def test_published_mainland_calendar_does_not_expand_the_lookback(cutoff, first, last, expected):
    task = dict(cutoff=cutoff, **{SCHEDULE_POLICY: SCHEDULE_VERSION})
    result = latest_possible_session(task, date.fromisoformat(first), date.fromisoformat(last))
    assert result == (date.fromisoformat(expected) if expected else None)
