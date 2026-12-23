"""Single-session HK listed prices through the normal research entry."""
import json
from copy import deepcopy
from unittest.mock import patch

import pytest
from lxml import html

from researchhelper.archive import ResearchArchive
from researchhelper.contracts import fingerprint
from researchhelper.engine import ResearchAgent
from researchhelper.report_designer import render_html
from researchhelper.hkex_quotes import snapshot_from_original
from researchhelper.hkex_schedule import POLICY as HKEX_SCHEDULE_POLICY, VERSION as HKEX_SCHEDULE_VERSION
from researchhelper.hkex_schedule import session_close
from researchhelper.market_calendar import QUOTE_ENDPOINT_POLICY, hk_close_available_at_cutoff, hk_dated_close_scope
from researchhelper.market_series import stated_latest_cutoff
from researchhelper.draft_workflow import direct_readout
from researchhelper.model import ModelService, ModelSettings
from tests import ROOT
from tests.test_retained_event_and_industry_readouts import SEPTEMBER, fomc_transport, hkex_report_fixture


DAY = '2026-10-29'
CODES = ['00700.HK', '02800.HK']
QUESTION = '核对00700.HK和02800.HK在2026年10月29日的收盘价'


@pytest.mark.parametrize('case', ['exchange', 'missing_last', 'mixed'])
def test_policy_trend_uses_the_listed_exchange_for_its_own_sessions(tmp_path, case):
    from researchhelper.event_market import TREND_RETURN, replay_price_trends

    days = ['2026-09-16', '2026-09-17', '2026-09-18']
    tencent = dict(zip(days, ['400.00', '404.00', '408.00']))
    pingan = dict(zip(days[:2], ['56.00', '57.00']))
    seen = []
    missing_last = case == 'missing_last'
    fomc = fomc_transport()

    def fed(task, url, started, timeout, event, **options):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        body = fomc(task, url, started, timeout, event, **options)
        if url.endswith(SEPTEMBER):
            body = body.replace(b'<p>The Committee', b'<p>For release at 2:00 p.m. EDT</p><p>The Committee', 1)
        return body

    def exchange(_task, params, _started, _timeout, event, **_options):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        seen.append((params['day'], tuple(params['codes'])))
        rows = []
        for code, series in [('00700.HK', tencent), ('02318.HK', pingan)]:
            if code not in params['codes'] or params['day'] not in series:
                continue
            if code == '00700.HK' and missing_last and params['day'] == days[-1]:
                continue
            price = series[params['day']]
            rows.extend([f'{int(code[:5])} STOCK HKD {price} {price} {price} 200',
                         f'           {price} {price} {price} 80,000'])
        return snapshot_from_original(hkex_report_fixture(params['day'], rows), params)

    def ifind(_task, request, _timeout, event):
        params = json.loads(request.data)
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        if event['operation'] == 'get_trade_dates':
            return dict(errorcode=0, tables=dict(sequencedate=[day for day in days if params['startdate'] <= day <= params['enddate']]))
        assert event['operation'] == 'cmd_history_quotation'
        assert params['functionpara']['Currency'] == 'GHB'
        code = params['codes']
        series = pingan if code == '02318.HK' else {day: tencent[day] for day in (days[0], days[2])}
        return dict(errorcode=0, inputParams=dict(Currency='GHB'), tables=[
            dict(thscode=code, time=list(series), table=dict(close=list(series.values())))])

    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True, require_argument_support=True)
    try:
        if case == 'mixed':
            agent.source_credentials = {'ifind': {'access_token': 'offline-fixture'}}
        with (patch('researchhelper.engine.now', return_value='2026-09-18T18:00:00+08:00'),
              patch('researchhelper.source_transport.official_html', side_effect=fed),
              patch('researchhelper.source_transport.official_hkex_day_close', side_effect=exchange),
              patch.object(agent.collector, '_http_json', side_effect=ifind),
              patch('socket.socket.connect', side_effect=AssertionError('Offline fixture only'))):
            question = ('2026年9月16日美联储议息后，核对02318.HK首个当地交易日未复权收盘涨跌幅。'
                        '另查看00700.HK最近三个交易日的收盘走势。')
            result = agent.start(agent.create(question, research_mode='current')['id'])
        trend_days = [day for day, codes in seen if codes == ('00700.HK',)]
        event_days = {day for day, codes in seen if codes == ('02318.HK',)}
        assert trend_days == ([days[1]] if case == 'mixed' else days)
        assert event_days == (set() if case == 'mixed' else set(days[:2]))
        assert result['ledger']['used']['model_calls'] == 0
        assert result['status'] == ('部分完成' if missing_last else '已完成')
        content = agent.archive.report(result['id'], result['version'])['content']
        draft = content['draft']
        change, = [row for row in draft['calculations'] if row.get('comparison_kind') == TREND_RETURN]
        assert change['code'] == '00700.HK' and change['complete_window'] is not missing_last
        assert change['inputs'] == dict(a='400.00', b='404.00' if missing_last else '408.00')
        assert change['display'] == ('1.00' if missing_last else '2.00')
        replay = replay_price_trends(content, draft['facts'])
        assert bool(replay) is not missing_last
        if replay:
            rows, = replay.values()
            assert [row['period'] for row in rows] == days
            assert len({row['artifact_id'] for row in rows}) == (2 if case == 'mixed' else 3)
            for profile in ('standard', 'detailed'):
                page = html.document_fromstring(render_html(content, ROOT, profile=profile))
                assert change['id'] in page.xpath('//main//a/@data-calculation-ref')
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('route', ['ifind', 'official', 'named', 'parenthesized', 'wrong_currency', 'no_currency',
                                   'only_ifind', 'holiday', 'before_close', 'wrong_date', 'not_traded', 'partial_ifind'])
def test_direct_hong_kong_close(tmp_path, route):
    requests = []
    official_routes = {'official', 'named', 'parenthesized', 'not_traded'}
    def received(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def ifind(task, request, timeout, event):
        received(event)
        operation = request.full_url.rsplit('/', 1)[-1]
        parameters = json.loads(request.data)
        requests.append(operation)
        assert parameters['startdate'] == parameters['enddate'] == DAY
        if operation == 'get_trade_dates':
            assert parameters['marketcode'] == '212200'
            return dict(errorcode=0, tables=dict(sequencedate=[] if route == 'holiday' else [DAY]))
        assert parameters['codes'] == ','.join(CODES) and parameters['indicators'] == 'close'
        assert parameters['functionpara'] == dict(Currency='GHB', Fill='Omit', CPS='1')
        metadata = {} if route in ('no_currency', 'only_ifind') else dict(Currency='RMB' if route == 'wrong_currency' else 'GHB')
        day = '2026-10-28' if route == 'wrong_date' else DAY
        return dict(errorcode=0, inputParams=metadata, tables=[
            dict(thscode=code, time=[day], table=dict(close=[price])) for code, price in zip(CODES[:1] if route == 'partial_ifind' else CODES, (370.6, 22.64))])

    def official(task, parameters, started, timeout, event, **options):
        received(event)
        requests.append('official')
        assert parameters == dict(codes=CODES[1:] if route == 'partial_ifind' else CODES, day=DAY, currency='HKD')
        trades = '0' if route == 'not_traded' else '3,000'
        raw = hkex_report_fixture(DAY, [
            '700 TENCENT HKD 399 401 405 200', '           377.60 400 398 80,000',
            f'2800 TRACKER FUND HKD 24 25 25.2 {trades}', '           23.64 24 24 75,000'])
        return snapshot_from_original(raw, parameters)

    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True, require_argument_support=True,
                          model=ModelService(ModelSettings(tmp_path), offline=False))
    try:
        if route not in official_routes:
            agent.source_credentials = {'ifind': {'access_token': 'test-access'}}
        cutoff = DAY+'T14:00:00+08:00' if route == 'before_close' else '2026-10-30T18:00:00+08:00'
        question = {
            'named': '核对腾讯控股00700.HK和盈富基金02800.HK在2026年10月29日的收盘价。',
            'parenthesized': '核对腾讯控股（00700.HK）和盈富基金（02800.HK）在2026年10月29日的收盘价。',
        }.get(route, QUESTION+('，仅用iFinD。' if route == 'only_ifind' else '。'))
        with (patch('researchhelper.engine.now', return_value=cutoff),
              patch.object(agent.collector, '_http_json', side_effect=ifind),
              patch('researchhelper.source_transport.official_hkex_day_close', side_effect=official),
              patch('socket.socket.connect', side_effect=AssertionError('Offline fixture only'))):
            task = agent.create(question, research_mode='current')
            assert direct_readout(task)[0] == 'market_day'
            assert hk_dated_close_scope(dict(task, **{QUOTE_ENDPOINT_POLICY: 13})) is None
            result = agent.start(task['id'])
        content = agent.archive.report(task['id'], result['version'])['content']
        draft = content['draft']
        rows = [(row['code'], row['period'], row['raw_value'], row['unit']) for row in draft['facts']]
        summary = draft['conclusion']
        assert result['ledger']['used']['model_calls'] == 0
        if route in ('only_ifind', 'holiday', 'before_close'):
            assert result['status'] == '部分完成' and not result['questions'][0].get('market_close_answer')
            assert not rows and '港元' not in summary and 'official' not in requests
            assert {'only_ifind': '币种均可核对', 'holiday': '休市', 'before_close': '研究截止时点尚无'}[route] in summary
            if route == 'before_close':
                assert not requests
            return
        prices = ('370.6', '22.64') if route == 'ifind' else ('377.60', '23.64')
        if route == 'partial_ifind':
            prices = ('370.6', '23.64')
        if route in ('official', 'ifind'):
            check_frozen_close_links(content, prices)
        count = 1 if route == 'not_traded' else 2
        if count == 2:
            assert result['status'] == '已完成', (result.get('gaps'), result['questions'])
            assert [cell['code'] for cell in result['questions'][0]['market_close_answer']['cells']] == CODES
            assert not draft.get('readout_gaps')
        else:
            assert result['status'] == '部分完成' and not result['questions'][0].get('market_close_answer')
        assert rows == [(code, DAY, price, '港元') for code, price in zip(CODES[:count], prices)]
        for code, price in zip(CODES[:count], prices):
            assert code in summary and price in summary
        assert requests == (['official'] if route in official_routes else
                            ['get_trade_dates', 'cmd_history_quotation'] + ([] if route == 'ifind' else ['official']))
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('mode', ('ifind', 'public', 'wrong_currency', 'not_traded', 'only_ifind'))
def test_hong_kong_close_window_finishes_from_each_eligible_date(tmp_path, mode):
    from researchhelper.event_market import frozen_hk_close_refs

    dates = ('2026-10-16', '2026-10-20')  # Weekend and Chung Yeung Festival excluded.
    calls = []

    def mark(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def ifind(task, request, timeout, event):
        mark(event)
        operation = request.full_url.rsplit('/', 1)[-1]
        params = json.loads(request.data)
        calls.append((operation, None))
        assert (params['startdate'], params['enddate']) == dates
        if operation == 'get_trade_dates':
            assert params['marketcode'] == '212200'
            return dict(errorcode=0, tables=dict(sequencedate=list(dates)))
        assert params['codes'] == '00700.HK' and params['functionpara']['Currency'] == 'GHB'
        if mode == 'only_ifind':
            return dict(errorcode=0, tables=[])
        metadata = dict(functionpara=dict(Currency='RMB')) if mode == 'wrong_currency' else dict(jsonrpc='2.0', params=[])
        return dict(errorcode=0, inputParams=metadata, tables=[
            dict(thscode='0700.HK', time=list(dates), table=dict(close=[400, 408]))])

    def official(task, params, started, timeout, event, **options):
        mark(event)
        day = params['day']
        calls.append(('official', day))
        assert params == dict(codes=['00700.HK'], day=day, currency='HKD') and day in dates
        trades = '-' if mode == 'not_traded' and day == dates[-1] else '200'
        price = '400.00' if day == dates[0] else '408.00'
        return snapshot_from_original(hkex_report_fixture(day, [f'700 TENCENT HKD 399 401 405 {trades}',
            f'           {price} 400 398 80,000']), params)

    credentials = {'ifind': {'access_token': 'fixture-only'}} if mode in ('ifind', 'wrong_currency', 'only_ifind') else {}
    engine = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True, require_argument_support=True,
                           source_credentials=credentials)
    try:
        question = '核对腾讯控股（00700.HK）在2026年10月16日至20日的每日港元收盘价及区间涨跌幅'
        if mode == 'only_ifind':
            question += '，仅用iFinD'
        with (patch('researchhelper.engine.now', return_value='2026-10-21T18:00:00+08:00'),
              patch.object(engine.collector, '_http_json', side_effect=ifind),
              patch('researchhelper.source_transport.official_hkex_day_close', side_effect=official),
              patch('socket.socket.connect', side_effect=AssertionError('No external requests'))):
            task = engine.create(question, research_mode='current')
            assert direct_readout(task)[0] == 'market_day'
            state = engine.start(task['id'])
        content = engine.archive.report(task['id'], 1)['content']
        rows = content['draft']['facts']
        assert state['ledger']['used']['model_calls'] == 0
        assert set(day for _, day in calls if day) <= set(dates)
        if mode in ('not_traded', 'only_ifind'):
            assert state['status'] == '部分完成' and len(rows) == (1 if mode == 'not_traded' else 0)
            assert not state['questions'][0].get('market_close_answer')
            if mode == 'only_ifind':
                assert not any(operation == 'official' for operation, _ in calls)
            return
        assert state['status'] == '已完成' and not content['draft'].get('readout_gaps')
        assert [(row['period'], row['currency'], row['value']) for row in rows] == [(dates[0], 'HKD', 400), (dates[1], 'HKD', 408)]
        assert {row['id'] for row in rows} == frozen_hk_close_refs(content, rows)
        if mode == 'ifind':
            assert all(row['source'] == 'ifind' for row in rows)
            assert calls == [('get_trade_dates', None), ('cmd_history_quotation', None)]
        else:
            assert all(row['source'] == 'official' for row in rows)
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(render_html(content, ROOT, profile=profile))
            link, = page.get_element_by_id('summary').xpath('.//a[@class="quantity-link"]')
            assert link.text_content() == '2.00%'
            assert all(day in page.get_element_by_id(link.attrib['href'][1:]).text_content() for day in dates)
        corrupt = deepcopy(rows)
        corrupt[0]['raw_value'] = '999'
        assert corrupt[0]['id'] not in frozen_hk_close_refs(content, corrupt)
    finally:
        engine.close_runtime()


def test_mixed_close_window_excludes_both_same_day_rows_before_close(tmp_path):
    first, last = '2026-10-29', '2026-10-30'

    def provider(task, request, timeout, event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        params = json.loads(request.data)
        if request.full_url.endswith('/get_trade_dates'):
            return dict(errorcode=0, tables=dict(sequencedate=[first, last]))
        code = params['codes']
        assert params['functionpara']['Currency'] == {'600519.SH': 'RMB', '00700.HK': 'GHB'}[code]
        price = 1354 if code.endswith('.SH') else 377.60
        return dict(errorcode=0, tables=[dict(thscode=code, time=[first, last], table=dict(close=[price, 999]))])

    engine = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True, require_argument_support=True,
                           source_credentials={'ifind': {'access_token': 'fixture-only'}})
    try:
        with (patch('researchhelper.engine.now', return_value=last+'T14:00:00+08:00'),
              patch.object(engine.collector, '_http_json', side_effect=provider),
              patch('socket.socket.connect', side_effect=AssertionError('No external requests'))):
            task = engine.create('核对600519.SH和00700.HK在2026年10月29日至30日的每日收盘价，按各自本币。',
                                 research_mode='current')
            assert direct_readout(task)[0] == 'market_day'
            state = engine.start(task['id'])
        assert state['status'] == '部分完成' and not state['questions'][0].get('market_close_answer')
        rows = state['draft_report']['facts']
        assert {row['code'] for row in rows} == {'600519.SH', '00700.HK'}
        assert {row['period'] for row in rows} == {first}
    finally:
        engine.close_runtime()


def check_frozen_close_links(content, prices):
    def linked_prices(body, profile):
        page = html.document_fromstring(render_html(body, ROOT, profile=profile))
        anchors = page.get_element_by_id('summary').xpath('.//a[@class="quantity-link"]')
        for anchor in anchors:
            target = page.get_element_by_id(anchor.get('href')[1:])
            assert anchor.text_content() in target.text_content()
        return [a.text_content() for a in anchors]

    for profile in ('standard', 'detailed'):
        assert linked_prices(content, profile) == list(prices)
    for change in ('foreign_task', 'foreign_version', 'row', 'day', 'code', 'currency', 'unit_locator',
                   'raw_value', 'snapshot_currency'):
        body = deepcopy(content)
        fact = body['draft']['facts'][0]
        record = next(r for r in body['source_records'] if r['id'] == fact['artifact_id'])
        if change == 'foreign_task':
            record['task_id'] = 'foreign'
        elif change == 'foreign_version':
            record['research_version'] += 1
        elif change == 'row':
            fact['locator']['row'] += 1
        elif change == 'day':
            fact['period'] = '2026-10-28'
        elif change == 'code':
            fact['code'] = CODES[1]
        elif change == 'currency':
            fact['currency'] = 'RMB'
        elif change == 'unit_locator':
            fact['unit_reference']['locator'] = dict(row=999, field='currency')
        elif change == 'raw_value':
            fact['raw_value'] = '377.6001'
        else:
            snapshot = record['snapshot']
            if fact['source'] == 'ifind':
                snapshot['inputParams']['Currency'] = 'RMB'
            else:
                snapshot['rows'][0]['currency'] = 'CNY'
            digest = fingerprint(snapshot)
            record['hash'] = record['snapshot_hash'] = record['acquisition']['snapshot_hash'] = digest
            fact['unit_reference']['snapshot_hash'] = digest
        link = next(link for link in body['draft']['quantity_links']['conclusion']['links'] if link['data_refs'] == [fact['id']])
        link['row_hash'] = fingerprint(fact)
        body['content_hash'] = fingerprint({k: v for k, v in body.items() if k != 'content_hash'})
        assert prices[0] not in linked_prices(body, 'standard'), change


@pytest.mark.parametrize('question', ['不核对腾讯控股00700.HK在2026年10月29日的收盘价。',
                                      '核对腾讯控股和02800.HK在2026年10月29日的收盘价。',
                                      '核对腾讯控股00700.HK在2026年10月29日的收盘价并分析下跌原因。'])
def test_hk_dated_price_does_not_discard_other_question_content(tmp_path, question):
    with patch('researchhelper.engine.now', return_value='2026-10-30T18:00:00+08:00'):
        agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
        try:
            assert hk_dated_close_scope(agent.create(question, research_mode='current')) is None
        finally:
            agent.close_runtime()


@pytest.mark.parametrize('route,question,cutoff,expected', [
    ('missing','核对腾讯控股（00700.HK）最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', '2026-10-30'),
    ('missing','核对腾讯控股（00700.HK）最近一个交易日的收盘价。', '2026-10-30T15:58:00+08:00', '2026-10-29'),
    ('missing','核对00700.HK最新收盘价。', '2026-10-31T18:00:00+08:00', '2026-10-30'),
    ('missing','核对00700.HK最近一个交易日的收盘价。', '2026-11-02T16:09:59+08:00', '2026-10-30'),
    ('missing','核对00700.HK最近一个交易日的收盘价。', '2026-11-02T16:10:00+08:00', '2026-11-02'),
    ('missing','核对00700.HK最近一个交易日的收盘价。', '2026-04-07T18:00:00+08:00', '2026-04-02'),
    ('missing','核对00700.HK最近一个交易日的收盘价。', '2026-02-16T12:09:59+08:00', '2026-02-13'),
    ('missing','核对00700.HK最近一个交易日的收盘价。', '2026-02-16T12:10:00+08:00', '2026-02-16'),
    ('missing','核对00700.HK最近一个交易日的收盘价。', '2026-02-17T18:00:00+08:00', '2026-02-16'),
    ('missing','核对00700.HK最近一个交易日的收盘价和PE(TTM)。', '2026-10-30T18:00:00+08:00', '2026-10-30'),
    ('missing','核对00700.HK最近一个交易日的收盘价和PE(TTM)，仅用iFinD。', '2026-10-30T18:00:00+08:00', None),
    ('missing','核对腾讯控股（00700.HK）最近一个交易日的收盘价，仅用iFinD。', '2026-10-30T18:00:00+08:00', None),
    ('401','核对00700.HK最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', '2026-10-30'),
    ('403','核对00700.HK最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', None),
    ('stale','核对00700.HK最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', '2026-10-30'),
    ('no_trade','核对00700.HK最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', '2026-10-30'),
    ('duplicate','核对00700.HK最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', '2026-10-30'),
    ('wrong_code','核对00700.HK最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', '2026-10-30'),
    ('wrong_currency','核对00700.HK最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', '2026-10-30'),
    ('missing','用人民币核对00700.HK最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', None),
    ('missing','禁止联网，核对00700.HK最近一个交易日的收盘价。', '2026-10-30T18:00:00+08:00', None),
])
def test_latest_hk_close_after_unavailable_credentials(tmp_path, route, question, cutoff, expected):
    from urllib.error import HTTPError

    requests, ifind_calls = [], []

    def ifind(task, request, timeout, event):
        ifind_calls.append(event['operation'])
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        raise HTTPError(request.full_url, int(route), 'fixture rejection', {}, None)

    def official(task, parameters, started, timeout, event, **options):
        requests.append(parameters)
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        code = '701' if route == 'wrong_code' else '700'
        currency = 'CNY' if route == 'wrong_currency' else 'HKD'
        volume = '0' if route == 'no_trade' else '200'
        lines = [f'{code} TENCENT {currency} 399 401 405 {volume}', '           377.60 400 398 80,000']
        day = '2026-10-29' if route == 'stale' else parameters['day']
        return snapshot_from_original(hkex_report_fixture(day, lines*2 if route == 'duplicate' else lines), parameters)

    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True, require_argument_support=True)
    try:
        if route in ('401', '403'):
            agent.source_credentials = {'ifind': {'access_token': 'fixture'}}
        with (patch('researchhelper.engine.now', return_value=cutoff),
              patch.object(agent.collector, '_http_json', side_effect=ifind),
              patch('researchhelper.source_transport.official_hkex_day_close', side_effect=official),
              patch('socket.socket.connect', side_effect=AssertionError('Offline fixture only'))):
            result = agent.start(agent.create(question, research_mode='current')['id'])
        assert requests == ([dict(codes=['00700.HK'], day=expected, currency='HKD')] if expected else [])
        assert len(ifind_calls) == (1 if route in ('401', '403') else 0)
        if expected and route in ('missing', '401'):
            content = agent.archive.report(result['id'], result['version'])['content']
            if 'PE(TTM)' in question:
                assert result['status'] == '部分完成'
                assert result['ledger']['used']['model_calls'] == 0
                close, = content['draft']['facts']
                assert (close['code'], close['period'], close['raw_value'], close['unit']) == (
                    '00700.HK', expected, '377.60', '港元')
                for profile in ('standard', 'detailed'):
                    document = html.document_fromstring(render_html(content, ROOT, profile=profile))
                    summary = document.get_element_by_id('summary')
                    assert 'PE(TTM)尚未取得' in summary.text_content()
                    link, = summary.xpath('.//a[@data-observation-id]')
                    assert '377.60' in document.get_element_by_id(link.get('href')[1:]).text_content()
                return
            assert result['status'] == '已完成', result['gaps']
            cell, = result['questions'][0]['market_close_answer']['cells']
            assert (cell['code'], cell['day'], cell['raw_value'], cell['unit']) == ('00700.HK', expected, '377.60', '港元')
            check_frozen_close_links(content, ('377.60',))
        else:
            assert not result['questions'][0].get('market_close_answer')
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('day,cutoff,ready,expected_text', [
    ('2026-02-16', '2026-02-16T12:09:59+08:00', False, '研究截止时点尚无'),
    ('2026-02-16', '2026-02-16T12:10:00+08:00', True, '377.60港元'),
    ('2026-02-17', '2026-02-17T18:00:00+08:00', False, '港交所按交易安排休市'),
    ('2026-10-31', '2026-10-31T18:00:00+08:00', False, '港交所按交易安排休市'),
])
def test_hk_dated_close_uses_published_session_hours(tmp_path, day, cutoff, ready, expected_text):
    requested = []

    def official(task, parameters, started, timeout, event, **options):
        requested.append(parameters['day'])
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        raw = hkex_report_fixture(day, ['700 TENCENT HKD 399 401 405 200', '           377.60 400 398 80,000'])
        return snapshot_from_original(raw, parameters)

    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True, require_argument_support=True)
    try:
        with (patch('researchhelper.engine.now', return_value=cutoff),
              patch('researchhelper.source_transport.official_hkex_day_close', side_effect=official),
              patch('socket.socket.connect', side_effect=AssertionError('Offline fixture only'))):
            task = agent.create(f'核对00700.HK在{day}的收盘价。', research_mode='current')
            result = agent.start(task['id'])
        content = agent.archive.report(task['id'], result['version'])['content']
        assert content[HKEX_SCHEDULE_POLICY] == HKEX_SCHEDULE_VERSION
        assert requested == ([day] if ready else [])
        assert expected_text in content['draft']['conclusion']
        assert (result['status'] == '已完成') == ready
        if ready:
            check_frozen_close_links(content, ('377.60',))
    finally:
        agent.close_runtime()


def test_hk_schedule_keeps_the_previous_cutoff_for_legacy_tasks():
    task = {'cutoff': '2026-12-24T12:10:00+08:00'}
    assert stated_latest_cutoff(task, '00700.HK', 'close') == '2026-12-23'
    assert not hk_close_available_at_cutoff(task, '2026-12-24')
    current = dict(task, **{HKEX_SCHEDULE_POLICY: HKEX_SCHEDULE_VERSION})
    assert stated_latest_cutoff(current, '00700.HK', 'close') == '2026-12-24'
    assert hk_close_available_at_cutoff(current, '2026-12-24')
    assert stated_latest_cutoff(current, '600000.SH', 'close') == '2026-12-23'


def test_hk_schedule_respects_publication_and_does_not_extend_holidays_to_unknown_years():
    task = dict(cutoff='2026-05-31T18:00:00+08:00', **{HKEX_SCHEDULE_POLICY: HKEX_SCHEDULE_VERSION})
    assert session_close(task, '2027-02-08') is not None
    task['cutoff'] = '2026-06-02T18:00:00+08:00'
    assert session_close(task, '2027-02-08') is None
    assert session_close(task, '2027-02-05').hour == 12
    assert session_close(task, '2028-12-25').hour == 16
