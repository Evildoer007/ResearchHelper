"""Exercise mainland close intervals through the normal research and report entry points."""

import base64
from copy import deepcopy
import json
from unittest.mock import patch
from urllib.error import HTTPError

import pytest
from lxml import html

from researchhelper.archive import ResearchArchive
from researchhelper.draft_sources import stated_window_requests
from researchhelper.etf_sources import OPERATION as ETF_PCF
from researchhelper.draft_workflow import direct_readout
from researchhelper.engine import ResearchAgent
from researchhelper.mainland_quotes import STOCK_DAILY, frozen_mainland_close_refs, parse_daily_snapshot
from researchhelper.report_designer import render_html
from tests import ROOT


CODE = '600000.SH'
DAYS = ('2026-09-29', '2026-09-30', '2026-10-08')
PRICES = (10, 11, 12)
EXPIRED_REFRESH = 'head.' + base64.urlsafe_b64encode(
    b'{"user":{"refreshTokenExpiredTime":"2000-01-01 00:00:00"}}').decode() + '.signature'


def received(event):
    event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)


@pytest.mark.parametrize(('question', 'direct'), [
    ('查询000725.SZ在2026-12-10的未复权收盘价。仅使用iFinD。', True),
    ('核对000725.SZ于2026年12月10日不复权的收盘价。', True),
    ('核对000725.SZ从2026年12月8日到2026年12月10日的不复权收盘价。', True),
    ('核对000725.SZ在2026-12-10的未复权收盘价和涨跌幅。', True),
    ('核对腾讯控股00700.HK于2026-12-10的未复权收盘价。', True),
    ('查询000725.SZ在2026-12-10的前复权收盘价。', False),
    ('查询000725.SZ在2026-12-10的后复权收盘价。', False),
    ('查询000725.SZ在2026-12-10的未复权收盘价并解释当天上涨原因。', False),
])
def test_explicit_unadjusted_close_stays_within_the_direct_market_contract(tmp_path, question, direct):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, draft_first=True, require_argument_support=True)
    try:
        with patch('researchhelper.engine.now', return_value='2026-12-11T18:00:00+08:00'):
            task = agent.create(question, research_mode='current')
        route = direct_readout(task, policy_without_model=True)
        assert route == (('market_day', None) if direct else None)
        requests = stated_window_requests(task)
        if direct and '.SZ' in question:
            assert requests and all(row['parameters']['functionpara']['CPS'] == '1' for row in requests)
        if '前复权' in question or '后复权' in question:
            assert not requests
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('case', ('mixed_valuation', 'mixed_nav', 'authentication', 'permission', 'only_ifind'))
def test_compound_latest_readout_keeps_an_independent_close(tmp_path, case):
    day = '2026-10-22'
    credentials = {'ifind': {'access_token': 'offline-fixture'}} if case in ('authentication', 'permission') else {}
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True,
                          require_argument_support=True, source_credentials=credentials)
    requests = []

    def exchange(_task, operation, code, _started, _timeout, event, **_options):
        assert (operation, code) == (STOCK_DAILY, CODE)
        received(event)
        requests.append(operation)
        return parse_daily_snapshot(operation, code, json.dumps(dict(code=CODE[:6],
            kline=[['20261021', '11.7500', '200'], ['20261022', '12.3400', '200']])).encode())

    def nav(_task, code, _started, _timeout, event, **_options):
        assert code == '510300.SH'
        received(event)
        requests.append(ETF_PCF)
        return (ROOT/'tests/fixtures/sse-510300-pcf-20261021.json').read_bytes()

    def ifind(_task, request, _timeout, event):
        received(event)
        requests.append(event['operation'])
        raise HTTPError(request.full_url, 401 if case == 'authentication' else 403, 'fixture rejection', {}, None)

    question = f'核对{CODE}最近一个交易日的收盘价和PE(TTM)。'
    if case == 'mixed_nav':
        question = f'核对{CODE}最近一个交易日的收盘价和510300.SH最新单位净值。'
    elif case == 'only_ifind':
        question += '仅用iFinD。'
    try:
        with (patch('researchhelper.engine.now', return_value=day+'T18:00:00+08:00'),
              patch.object(agent.collector, '_http_json', side_effect=ifind),
              patch('researchhelper.source_transport.official_stock_trading', side_effect=exchange),
              patch('researchhelper.source_transport.official_etf', side_effect=nav),
              patch('socket.socket.connect', side_effect=AssertionError('Offline fixture only'))):
            task = agent.create(question, research_mode='current')
            assert agent.can_run_without_model(task)
            result = agent.start(task['id'])
        expected = {
            'mixed_valuation': [STOCK_DAILY], 'mixed_nav': [STOCK_DAILY, ETF_PCF],
            'authentication': ['cmd_history_quotation', STOCK_DAILY],
            'permission': ['cmd_history_quotation'], 'only_ifind': [],
        }
        assert requests == expected[case]
        assert result['ledger']['used']['model_calls'] == 0
        assert result['status'] == ('已完成' if case == 'mixed_nav' else '部分完成')
        report = agent.archive.report(task['id'], 1)['content']
        facts = report['draft']['facts']
        if case in ('only_ifind', 'permission'):
            assert not facts
            return
        close, = [row for row in facts if row['field'] == 'close']
        assert (close['code'], close['period'], close['raw_value']) == (CODE, day, '12.3400')
        assert frozen_mainland_close_refs(report, facts) == {close['id']}
        for profile in ('standard', 'detailed'):
            document = html.document_fromstring(render_html(report, ROOT, profile=profile))
            summary = document.get_element_by_id('summary')
            link, = summary.xpath('.//a[text()="12.34"]')
            assert '12.3400' in document.get_element_by_id(link.get('href')[1:]).text_content()
            assert '收盘读数尚未取得' not in summary.text_content()
            if case == 'mixed_nav':
                fund, = [row for row in facts if row['field'] == 'unit_nav']
                assert (fund['code'], fund['period'], fund['raw_value']) == ('510300.SH', '2026-10-21', '4.1856')
                assert summary.xpath('.//a[contains(text(),"4.1856")]')
            else:
                assert 'PE(TTM)尚未取得' in summary.text_content()
        if case == 'mixed_nav':
            from researchhelper.draft_readout import verified_latest_metrics_answer
            from researchhelper.market_series import NAV_INDICATOR

            proof = result['questions'][0]['latest_metrics_answer']
            assert [(cell['indicator'], cell['day']) for cell in proof['cells']] == [
                ('close', day), (NAV_INDICATOR, '2026-10-21')]
            assert not result['gaps'] and result['resolved_gap_records']
            tampered = deepcopy(result['draft_report'])
            tampered['facts'][1]['raw_value'] = '99.9'
            assert verified_latest_metrics_answer(result, tampered) is None
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('route', (
    'public', 'ifind', 'partial_ifind', 'wrong_currency', 'only_ifind', 'no_trade', 'before_close',
    'expired_refresh', 'expired_refresh_with_access',
))
def test_mainland_close_interval_with_exchange_supplement(tmp_path, route):
    with_provider = route in ('ifind', 'partial_ifind', 'wrong_currency', 'only_ifind', 'expired_refresh_with_access')
    credential = {'access_token': 'offline-fixture'} if with_provider else {}
    if route in ('expired_refresh', 'expired_refresh_with_access'):
        credential['refresh_token'] = EXPIRED_REFRESH
    credentials = {'ifind': credential} if credential else {}
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True,
                          require_argument_support=True, source_credentials=credentials)
    calls = []

    def ifind(task, request, timeout, event):
        received(event)
        operation = request.full_url.rsplit('/', 1)[-1]
        params = json.loads(request.data)
        calls.append(operation)
        assert (params['startdate'], params['enddate']) == (DAYS[0], DAYS[-1])
        if operation == 'get_trade_dates':
            assert params['marketcode'] == '212001'
            return dict(errorcode=0, tables=dict(sequencedate=list(DAYS)))
        assert operation == 'cmd_history_quotation' and params['codes'] == CODE
        assert params['functionpara'] == dict(Currency='RMB', CPS='1', Fill='Omit')
        dates, prices = (DAYS[:1], PRICES[:1]) if route in ('partial_ifind', 'only_ifind') else (DAYS, PRICES)
        currency = 'USD' if route == 'wrong_currency' else 'RMB'
        return dict(errorcode=0, inputParams=dict(functionpara=dict(currency=currency)), tables=[
            dict(thscode=CODE, time=list(dates), table=dict(close=list(prices)))])

    def exchange(task, operation, code, started, timeout, event, **options):
        received(event)
        calls.append(operation)
        assert (operation, code) == (STOCK_DAILY, CODE)
        days = (*DAYS, '2026-10-02', '2026-10-09')
        rows = [[day.replace('-', ''), str(value), '0' if route == 'no_trade' and day == DAYS[-1] else '100000']
                for day, value in zip(days, (*PRICES, 50, 60))]
        if route == 'partial_ifind':
            rows.pop(0)  # The final interval must combine iFinD and the exchange.
        return parse_daily_snapshot(operation, code, json.dumps(dict(code=CODE[:6], kline=rows)).encode())

    question = '核对600000.SH在2026年9月29日至10月8日的每日收盘价及区间涨跌幅。'
    if route == 'only_ifind':
        question += '仅用iFinD。'
    cutoff = DAYS[-1]+'T14:00:00+08:00' if route == 'before_close' else '2026-10-09T18:00:00+08:00'
    try:
        with (patch('researchhelper.engine.now', return_value=cutoff),
              patch.object(agent.collector, '_http_json', side_effect=ifind),
              patch('researchhelper.source_transport.official_stock_trading', side_effect=exchange),
              patch('socket.socket.connect', side_effect=AssertionError('Offline fixture only'))):
            task = agent.create(question, research_mode='current')
            assert direct_readout(task)[0] == 'market_day'
            result = agent.start(task['id'])
        report = agent.archive.report(task['id'], 1)['content']
        draft = report['draft']
        assert result['ledger']['used']['model_calls'] == 0
        expected_calls = ['get_trade_dates', 'cmd_history_quotation'] if with_provider else []
        if route == 'expired_refresh':
            assert not any(row['proposed']['source'] == 'ifind' for row in result['draft_source_attempts'])
        if route not in ('ifind', 'only_ifind', 'expired_refresh_with_access'):
            expected_calls.append(STOCK_DAILY)
        assert calls == expected_calls
        complete = route not in ('only_ifind', 'no_trade', 'before_close')
        days = DAYS if complete else (DAYS[:1] if route == 'only_ifind' else DAYS[:2])
        rows = draft['facts']
        assert sorted((row['period'], row['value']) for row in rows) == list(zip(days, PRICES))
        assert result['status'] == ('已完成' if complete else '部分完成')
        if not complete:
            assert not result['questions'][0].get('market_close_answer')
            return
        assert not draft.get('readout_gaps')
        native_sources = {row['period']: row['source'] for row in rows}
        expected_sources = ('ifind', 'ifind', 'ifind') if route in ('ifind', 'expired_refresh_with_access') else (
            ('ifind', 'official', 'official') if route == 'partial_ifind' else ('official', 'official', 'official'))
        assert [native_sources[day] for day in DAYS] == list(expected_sources)
        verified = {row['id'] for row in rows if row['source'] == 'official'}
        assert frozen_mainland_close_refs(report, rows) == verified
        if verified:
            altered = deepcopy(rows)
            changed = next(row for row in altered if row['id'] in verified)
            changed['raw_value'] = '999'
            assert frozen_mainland_close_refs(report, altered) == verified - {changed['id']}
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(render_html(report, ROOT, profile=profile))
            assert len(page.xpath('//figure')) == 1
            link, = page.get_element_by_id('summary').xpath('.//a[@class="quantity-link"]')
            assert link.text_content() == '20.00%'
            dependency = page.get_element_by_id(link.attrib['href'][1:]).text_content()
            assert all(day in dependency for day in (DAYS[0], DAYS[-1]))
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('scenario', ('public', 'mixed', 'conflict', 'no_previous', 'holiday', 'before_close'))
def test_dated_price_and_return_verify_the_prior_cash_session(tmp_path, scenario):
    mixed = scenario in ('mixed', 'conflict')
    credentials = {'ifind': {'access_token': 'offline-fixture'}} if mixed else {}
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True,
                          require_argument_support=True, source_credentials=credentials)
    day = '2026-10-02' if scenario == 'holiday' else DAYS[-1]
    cutoff = day + 'T14:30:00+08:00' if scenario == 'before_close' else '2026-10-09T18:00:00+08:00'
    calls = []

    def vendor(_task, request, _timeout, event):
        received(event)
        calls.append(request.full_url.rsplit('/', 1)[-1])
        params = json.loads(request.data)
        assert params['codes'] == CODE and (params['startdate'], params['enddate']) == (DAYS[1], day)
        return dict(errorcode=0, tables=[dict(thscode=CODE, time=[day], table=dict(close=[12]))])

    def exchange(_task, operation, code, _started, _timeout, event, **_options):
        received(event)
        calls.append(operation)
        values = {'20260929': 99, '20260930': 11, '20261002': 98, '20261008': 13 if scenario == 'conflict' else 12,
                  '20261009': 97}
        if scenario == 'mixed':
            values.pop('20261008')
        if scenario == 'no_previous':
            values.pop('20260930')
        rows = [[date, f'{value}.0000', '100'] for date, value in values.items()]
        raw = json.dumps(dict(code=CODE[:6], kline=rows)).encode()
        return parse_daily_snapshot(operation, code, raw)

    try:
        with (patch('researchhelper.engine.now', return_value=cutoff),
              patch.object(agent.collector, '_http_json', side_effect=vendor),
              patch('researchhelper.source_transport.official_stock_trading', side_effect=exchange),
              patch('socket.socket.connect', side_effect=AssertionError('Offline fixture only'))):
            task = agent.create(f'核对{CODE}在{day}的收盘价和较上一交易日的涨跌幅。', research_mode='current')
            assert direct_readout(task)[0] == 'market_day'
            result = agent.start(task['id'])
        report = agent.archive.report(task['id'], 1)['content']
        draft = report['draft']
        assert result['ledger']['used']['model_calls'] == 0
        if scenario in ('holiday', 'before_close'):
            assert not calls and not draft['facts']
            expected = '休市' if scenario == 'holiday' else '研究截止时点尚无'
            assert expected in ' '.join(draft['readout_gaps'])
            return
        assert calls == (['cmd_history_quotation'] if mixed else []) + [STOCK_DAILY]
        assert all(row['period'] in (DAYS[1], day) for row in draft['facts'])
        if scenario in ('conflict', 'no_previous'):
            assert result['status'] == '部分完成'
            assert not any(calc.get('comparison_kind') == 'previous_session' for calc in draft['calculations'])
            expected = '原值不一致' if scenario == 'conflict' else '上一交易日2026-09-30缺少收盘读数'
            assert expected in ' '.join(draft['readout_gaps'])
            return
        rate, = [calc for calc in draft['calculations'] if calc.get('comparison_kind') == 'previous_session']
        assert (rate['window_start'], rate['window_end'], rate['display']) == (DAYS[1], day, '9.09')
        assert rate['session_basis']['kind'] == 'published_exchange_schedule'
        assert result['status'] == '已完成' and result['questions'][0]['market_close_answer']['returns']
        by_id = {row['id']: row for row in draft['facts']}
        previous, closing = [by_id[ident] for ident in rate['data_refs']]
        assert previous['previous_close_for'] == day and closing['source'] == ('ifind' if mixed else 'official')
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(render_html(report, ROOT, profile=profile))
            summary = page.get_element_by_id('summary')
            link, = summary.xpath('.//a[@data-calculation-ref]')
            price, = summary.xpath('.//a[@data-observation-id]')
            assert price.text_content() == '12'
            if scenario == 'public':
                assert closing['raw_value'] == '12.0000'
                original = page.get_element_by_id(price.get('href')[1:])
                assert '12.0000' in original.text_content()
                assert '12.0000' in page.get_element_by_id('complete-report-data').text_content()
            panel = page.get_element_by_id(link.get('href')[1:])
            assert '2026年上交所休市安排' in panel.text_content()
            assert all(period in panel.text_content() for period in (DAYS[1], day))
            assert not page.xpath('//figure')
    finally:
        agent.close_runtime()
