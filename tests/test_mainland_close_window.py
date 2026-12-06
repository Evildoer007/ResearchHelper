"""Exercise mainland close intervals through the normal research and report entry points."""

from copy import deepcopy
import json
from unittest.mock import patch

import pytest
from lxml import html

from researchhelper.archive import ResearchArchive
from researchhelper.draft_workflow import direct_readout
from researchhelper.engine import ResearchAgent
from researchhelper.mainland_quotes import STOCK_DAILY, frozen_mainland_close_refs, parse_daily_snapshot
from researchhelper.report_designer import render_html
from tests import ROOT


CODE = '600000.SH'
DAYS = ('2026-09-29', '2026-09-30', '2026-10-08')
PRICES = (10, 11, 12)


def received(event):
    event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)


@pytest.mark.parametrize('route', ('public', 'ifind', 'partial_ifind', 'wrong_currency', 'only_ifind', 'no_trade', 'before_close'))
def test_mainland_close_interval_with_exchange_supplement(tmp_path, route):
    with_provider = route in ('ifind', 'partial_ifind', 'wrong_currency', 'only_ifind')
    credentials = {'ifind': {'access_token': 'offline-fixture'}} if with_provider else {}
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
        if route not in ('ifind', 'only_ifind'):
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
        expected_sources = ('ifind', 'ifind', 'ifind') if route == 'ifind' else (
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
