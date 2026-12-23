"""Review compound, reproducible market calculations against retained responses."""
from copy import deepcopy
import json
from unittest.mock import patch

from lxml import html
import pytest

from core.session import Session
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, charge, fingerprint
from researchhelper.draft_workflow import direct_readout
from researchhelper.engine import ResearchAgent
from researchhelper.mainland_quotes import ETF_DAILY
from researchhelper.market_calendar import LITERAL_MARKET_SCOPE_VERSION, stated_market_points
from researchhelper.report_designer import render_html
from tests import ROOT
from tests.market_observation_fixtures import (
    ETF_CLOSES, ETF_UNIT_NAV_AND_SHARES, read_captures, retained_etf_nav,
    scoped_etf_nav_reply, simulated_ifind_response,
)
from tests.test_financial_market_readout import (
    ETF_CUTOFF, ETF_DIRECTORY_QUERY, ETF_NAV_REFERENT, REPLAY_CREDENTIALS, scoped_retained_reply,
)

CALCULATION_QUERIES = {
    'daily': '核对510300.SH在2026-10-20的收盘价及当日涨跌幅',
    'same_day': '核对510300.SH在2026-10-21的收盘价及当日涨跌幅',
    'interval': '比较510300.SH在2026-10-15与2026-10-22的收盘价及区间涨跌幅',
    'premium': '核对510300.SH在2026-10-21的收盘折溢价率',
}


def retained_calculation_inputs():
    directory_path = ROOT/'tests/fixtures/ifind-etf-filing-catalogue.json'
    calendar_path = ROOT/'tests/fixtures/ifind-sse-calendar-202610.json'
    exchange_path = ROOT/'tests/fixtures/sse-510300-pcf-20261021.json'
    if not any(path.exists() for path in (
            directory_path, calendar_path, exchange_path, ETF_CLOSES, ETF_UNIT_NAV_AND_SHARES)):
        pytest.skip('Requires the original local ETF data captures.')
    directory = json.loads(directory_path.read_text())
    calendar = json.loads(calendar_path.read_text())
    assert fingerprint(directory['response']) == directory['provenance']['business_snapshot_sha256']
    assert fingerprint(calendar['response']) == calendar['provenance']['snapshot_sha256']
    return dict(prices=read_captures(ETF_CLOSES.read_bytes(), grouped=False),
                exchange=exchange_path.read_text(),
                nav=retained_etf_nav(), calendar=calendar, directory=directory)


def replay_compound_calculation(agent, submit, inputs, kind, missing=None, *, owner=None):
    """Execute and freeze one real-input replay through the normal draft entry."""
    question = CALCULATION_QUERIES[kind]
    other = {'premium': ETF_DIRECTORY_QUERY, 'same_day': '再取同日净值'}.get(kind, ETF_NAV_REFERENT)
    if missing == 'other_valuation_day':
        question = question.replace('10-21', '10-20')
    text = question+'；'+other+'。'
    if missing == 'ifind_only':
        text += '只用iFinD。'
    with patch('researchhelper.engine.now', return_value=ETF_CUTOFF):
        task = agent.create(text, entry='ETF', research_mode='current', owner_account=owner)
    task['synthetic'] = True
    agent.archive.save(task)
    route, scope = direct_readout(task)
    assert route == 'compound' and len(scope['market_calculations']) == 1
    assert agent.can_run_without_model(task)
    calls = []
    external = agent.collector.external

    def reproduce(task, source, operation, parameters, credentials):
        calls.append((source, operation, deepcopy(parameters)))
        if operation == missing:
            charge(task['ledger'], 'data_requests')
            raise ContractError('该响应在回放中不可用。')
        if (source, operation) == ('official', 'etf_pcf'):
            assert parameters == {'ts_code':'510300.SH'} and missing != 'ifind_only'
            return external(task, source, operation, parameters, credentials)
        if (source, operation) == ('official', ETF_DAILY):
            assert parameters == {'ts_code': '510300.SH'} and missing != 'ifind_only'
            charge(task['ledger'], 'data_requests')
            raise ContractError('本次回放未留存上交所ETF日行情。')
        assert source == 'ifind'
        if operation == 'report_query':
            assert inputs['directory']['request'] == parameters
            response = inputs['directory']['response']
        elif operation == 'date_sequence':
            response = scoped_etf_nav_reply(inputs['nav'], parameters)
        else:
            response = scoped_retained_reply(({}, inputs['prices'], inputs['calendar']), operation, parameters)
        if operation == 'cmd_history_quotation' and missing in ('previous_close', 'right_endpoint'):
            omitted = '2026-10-19' if missing == 'previous_close' else '2026-10-22'
            table, = response['tables']
            if omitted in table['time']:
                index = table['time'].index(omitted)
                table['time'].pop(index)
                for values in table['table'].values():
                    values.pop(index)
        return simulated_ifind_response(task, operation, parameters, response)

    def public_pcf(task, code, started, timeout, event, **options):
        assert code == '510300.SH'
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        return inputs['exchange'].encode('utf-8')

    with (patch.object(agent, 'source_credentials', REPLAY_CREDENTIALS),
          patch.object(agent.collector, 'external', side_effect=reproduce),
          patch('researchhelper.source_transport.official_etf', side_effect=public_pcf)):
        result = submit(task['id'])
    assert result.get('delivery'), result.get('error')
    assert result['ledger']['used']['model_calls'] == 0 and result['run_mode'] == 'direct'
    assert len({fingerprint(call) for call in calls}) == len(calls)
    return result, agent.archive.report(task['id'], result['version']), calls


@pytest.mark.parametrize(('kind','missing'), [
    ('daily', None), ('daily', 'get_trade_dates'), ('daily', 'previous_close'),
    ('same_day', None), ('same_day', 'date_sequence'),
    ('interval', None), ('interval', 'right_endpoint'),
    ('premium', None), ('premium', 'other_valuation_day'), ('premium', 'ifind_only'),
])
def test_compound_calculations_freeze_the_part_that_can_be_verified(tmp_path, kind, missing):
    inputs = retained_calculation_inputs()
    session = Session(tmp_path, allow_network=True, source_credentials={})

    def submit(ident):
        assert session.tools(ident, scope='acquisition')['direct_report'] == 'draft(task_id)'
        return session.draft(ident)

    try:
        result, report, calls = replay_compound_calculation(session.agent, submit, inputs, kind, missing)
        draft = report['content']['draft']
        section = next(row for row in draft['logics'] if row['title'] == '行情数据')
        label = ('区间收盘涨跌幅' if kind == 'interval' else '收盘折溢价率' if kind == 'premium'
                 else '较上一交易日的收盘原值变化')
        matched = [row for row in draft['calculations'] if row['label'] == label]
        body = draft['conclusion']+' '.join(draft.get('readout_gaps', ()))
        facts = {row['id']: row for row in draft['facts']}

        if missing in ('previous_close', 'right_endpoint', 'other_valuation_day', 'ifind_only'):
            assert matched == [] and not section['calculation_refs']
            gap = dict(daily='日涨跌幅暂缺', interval='区间收盘涨跌幅暂缺', premium='收盘折溢价率暂缺')
            assert gap[kind] in body
        else:
            calculation, = matched
            assert calculation['id'] in section['calculation_refs']
            first, second = (facts[ref] for ref in calculation['data_refs'])
            dates = dict(daily=('2026-10-19','2026-10-20'), same_day=('2026-10-20','2026-10-21'),
                         interval=('2026-10-15','2026-10-22'),
                         premium=('2026-10-21','2026-10-21'))
            assert (first['period'],second['period']) == dates[kind]
            if kind == 'premium':
                assert (first['source'],second['source']) == ('ifind','official')
                expected = (first['value']/second['value']-1)*100
            else:
                assert first['source']==second['source']=='ifind'
                expected = (second['value']/first['value']-1)*100
            assert calculation['value'] == pytest.approx(expected)
            if missing == 'get_trade_dates':
                assert calculation['session_basis']['kind'] == 'published_exchange_schedule'
                assert all(operation != 'get_trade_dates' for _, operation, _ in calls)
            links = draft['quantity_links']['conclusion']['links']
            assert sum(calculation['id'] in item['calculation_refs'] for item in links) == 1

        expected_pcf = 0 if kind == 'same_day' or missing == 'ifind_only' else 1
        assert sum(operation=='etf_pcf' for _,operation,_ in calls) == expected_pcf
        assert not any(operation=='filing_original' for _,operation,_ in calls)
        if kind == 'same_day':
            nav_request, = (params for _, operation, params in calls if operation == 'date_sequence')
            assert nav_request['startdate'] == nav_request['enddate'] == '2026-10-21'
            nav_values = [row for row in facts.values() if row.get('field') == 'ths_unit_nvnf_fund']
            if missing:
                assert not nav_values
                assert '未取得510300.SH在2026-10-21的单位净值' in body
            else:
                nav, = nav_values
                assert (nav['period'], nav['value']) == ('2026-10-21', 4.1856)
        for profile in ('standard','detailed'):
            tree = html.document_fromstring(render_html(report['content'],ROOT,profile=profile))
            summary = tree.get_element_by_id('summary')
            main = tree.find('.//main')
            if kind == 'premium':
                assert len(main.xpath('.//section[@id="filing-directory"]//tbody/tr')) == 36
            elif missing != 'date_sequence':
                assert '4.1856' in summary.text_content()
            if matched:
                links = summary.xpath('.//a[@class="quantity-link"]')
                assert any(matched[0]['display'].lstrip('+-') in link.text_content() for link in links)
    finally:
        session.agent.close_runtime()


@pytest.mark.parametrize(('question', 'second_code', 'requested_field'), [
    ('核对510300.SH在2026-10-21的收盘价及当日涨跌幅；再取同日单位净值。', '510300.SH', 'unit_nav'),
    ('核对510300.SH在2026-10-21的收盘价及当日涨跌幅，再核对该ETF同日净值。', '510300.SH', 'unit_nav'),
    ('核对510300.SH在2026-10-21的收盘价及当日涨跌幅；510500.SH同日收盘价及涨跌幅。', '510500.SH', 'close'),
])
def test_same_day_is_bound_to_each_clauses_requested_security(tmp_path, question, second_code, requested_field):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
    try:
        with patch('researchhelper.engine.now', return_value=ETF_CUTOFF):
            task = agent.create(question, research_mode='current')
        route, scope = direct_readout(task)
        assert route == 'compound'
        assert scope['points'] == {('510300.SH', '2026-10-21', 'close'), (second_code, '2026-10-21', requested_field)}
        codes = {'510300.SH'} if requested_field == 'unit_nav' else {'510300.SH', second_code}
        assert scope['market_calculations'] == {(code, '2026-10-21','2026-10-21','daily_return') for code in codes}
        assert task['question'] == question
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('question', [
    '核对510300.SH和510500.SH在2026-10-21的收盘价；再取同日单位净值。',
    '核对510300.SH在2026-10-20和2026-10-21的收盘价；再取同日单位净值。',
    '查510300.SH在2026-10-01至2026-10-21的公告目录；再取同日单位净值。',
    '核对510300.SH在2026-10-21的收盘价；查510300.SH在2026-10-01至2026-10-20的公告目录；再取同日单位净值。',
    '“核对510300.SH在2026-10-21的收盘价”；再取同日单位净值。',
    '核对510300.SH在2027-10-21的收盘价；再取同日单位净值。',
    '核对510300.SH在2026-10-21的收盘价；不要查询同日单位净值。',
])
def test_same_day_does_not_inherit_an_ambiguous_or_unrelated_date(tmp_path, question):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
    try:
        with patch('researchhelper.engine.now', return_value=ETF_CUTOFF):
            task = agent.create(question, research_mode='current')
        assert not any(field == 'unit_nav' for _, _, field, _ in stated_market_points(task))
        route = direct_readout(task)
        assert not route or route[0] != 'compound'
    finally:
        agent.close_runtime()


def test_same_day_resolution_does_not_reinterpret_saved_tasks(tmp_path):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
    try:
        with patch('researchhelper.engine.now', return_value=ETF_CUTOFF), patch(
                'researchhelper.market_calendar.QUOTE_ENDPOINT_VERSION', LITERAL_MARKET_SCOPE_VERSION):
            task = agent.create(CALCULATION_QUERIES['same_day'] + '；再取同日单位净值。', research_mode='current')
        assert not any(field == 'unit_nav' for _, _, field, _ in stated_market_points(task))
        assert not direct_readout(task)
    finally:
        agent.close_runtime()
