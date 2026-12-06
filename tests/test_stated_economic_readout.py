"""Exercise model-free macro reads through the ordinary research entry."""
from copy import deepcopy
import gzip
import json
import socket
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from lxml import html

from core.session import Session
from researchhelper.contracts import ContractError, charge, fingerprint
from researchhelper.draft_workflow import direct_readout
from researchhelper.economic_sources import research_economic_scopes, research_economic_searches
from researchhelper.report_designer import render_html
from tests import ROOT
from tests.market_observation_fixtures import INDEX_OHLC, read_captures, simulated_ifind_response
from tests.test_financial_market_readout import scoped_retained_reply


CUTOFF = '2026-11-16T21:00:00+08:00'
QUERY = '中国居民消费价格指数同比'
CODE = 'M002826730'
INDEX = '000300.SH'
INDEX_DAY = '2026-10-30'
INDEX_QUESTION = f'核对{INDEX}在{INDEX_DAY}的收盘点位'
SEPTEMBER = '核对2026年9月中国CPI当月同比'
INFLATION_RESEARCH = '梳理2026年1月至9月中国CPI当月同比，并分析这段通胀变化对债券利率判断的意义，给一份完整研究报告。'
YIELD_QUERY = '中国中债国债到期收益率10年'
YIELD_LABEL = '中债国债到期收益率:10年'
YIELD_FIXTURE = 'L000000018'


def retained_economic_inputs():
    fixture = ROOT/'tests/fixtures/ifind-cpi-catalogue-and-values.json.gz'
    originals = json.loads(gzip.decompress(fixture.read_bytes()))['records']
    assert set(originals) == {'get_limit_policy', 'search_edb', 'edb_service'}
    for row in originals.values():
        assert fingerprint(row['snapshot']) == row['hash']
    calendar = json.loads((ROOT/'tests/fixtures/ifind-sse-calendar-202610.json').read_bytes())
    assert fingerprint(calendar['response']) == calendar['provenance']['snapshot_sha256']
    return originals, read_captures(INDEX_OHLC.read_bytes(), grouped=False), calendar


def economic_replay_transport(inputs, calls, *, edition='full'):
    originals, quote, calendar = inputs

    def transport(task, source, operation, params, credentials):
        assert source == 'ifind'
        calls.append((operation, params))
        if operation == 'cmd_history_quotation':
            assert params == dict(quote['parameters'], codes=INDEX, startdate=INDEX_DAY,
                                  enddate=INDEX_DAY, indicators='close')
            table = next(row for row in quote['snapshot']['tables'] if row['thscode'] == INDEX)
            value = table['table']['close'][table['time'].index(INDEX_DAY)]
            reply = dict(errorcode=0, tables=[dict(thscode=INDEX, time=[INDEX_DAY], table=dict(close=[value]))])
        elif operation == 'get_trade_dates':
            try:
                reply = scoped_retained_reply(({}, quote, calendar), operation, params)
            except ContractError:
                charge(task['ledger'], 'data_requests')
                raise
        else:
            original = originals[operation]
            reply = deepcopy(original['snapshot'])
            if operation == 'edb_service':
                first, last = params['startdate'], params['enddate']
                assert params['indicators'] == CODE
                assert original['parameters']['startdate'] <= first <= last <= original['parameters']['enddate']
                table, = reply['tables']
                indexes = [i for i, day in enumerate(table['time']) if first <= day <= last]
                for key in ('time', 'value', 'index_name', 'rtime'):
                    table[key] = [table[key][i] for i in indexes]
                reply['inputParams'].update(sdate=first.replace('-', ''), edate=last.replace('-', ''))
                if edition == 'unavailable':
                    charge(task['ledger'], 'data_requests')
                    raise ContractError('本次回放无序列响应。')
            else:
                assert params == original['parameters']
        return simulated_ifind_response(task, operation, params, reply)
    return transport

def replay_economic_readout(agent, submit, inputs, question, *, edition='full', owner=None):
    with patch('researchhelper.engine.now', return_value=CUTOFF):
        task = agent.create(question, research_mode='current', owner_account=owner)
    route, _ = direct_readout(task)
    assert route == ('compound' if '；' in question else 'economic')
    assert agent.can_run_without_model(task)
    task['synthetic'] = True
    agent.archive.save(task)
    calls = []
    with (patch.object(socket.socket, 'connect', side_effect=AssertionError('Retained responses only')),
          patch.object(agent.collector, 'external', economic_replay_transport(inputs, calls, edition=edition))):
        done = submit(task['id'])
    assert done.get('delivery'), (done.get('error'), calls)
    assert done['run_mode'] == 'direct' and not done['ledger']['used']['model_calls']
    report = agent.archive.report(done['id'], done['version'])
    assert report['html_integrity_verified']
    return done, report, calls


@pytest.mark.parametrize('question,edition,months,window,missing', [
    (SEPTEMBER+'。', 'full', ['2026-09-30'], ('2026-09-01', '2026-09-30'), ''),
    ('请查2026年8月和9月中国CPI当月同比，生成研究报告。', 'full',
     ['2026-08-31', '2026-09-30'], ('2026-08-01', '2026-09-30'), ''),
    ('核对2026年8月中国CPI当月同比；'+SEPTEMBER+'。', 'full',
     ['2026-08-31', '2026-09-30'], ('2026-08-01', '2026-09-30'), ''),
    ('核对2026年8月中国CPI当月同比。', 'full', [], None, '2026年8月'),
    ('核对2026年11月中国CPI当月同比。', 'full', [], None, '未来'),
    (f'核对{CODE}在2026年9月的读数。', 'full', ['2026-09-30'], ('2026-09-01', '2026-09-30'), ''),
    (SEPTEMBER+'；'+INDEX_QUESTION+'。', 'full', ['2026-09-30'], ('2026-09-01', '2026-09-30'), ''),
    (SEPTEMBER+'；核对沪深300指数2026年10月30日收盘点位。', 'full',
     ['2026-09-30'], ('2026-09-01', '2026-09-30'), ''),
    (SEPTEMBER+'；'+INDEX_QUESTION+'。', 'unavailable', [], ('2026-09-01', '2026-09-30'), '2026年9月'),
    ('核对2026年8月中国CPI当月同比；'+INDEX_QUESTION+'。', 'full', [], None, '2026年8月'),
])
def test_dated_macro_facts_through_skill(tmp_path, question, edition, months, window, missing):
    session = Session(tmp_path, allow_network=True, source_credentials={})

    def submit(ident):
        assert session.tools(ident, scope='acquisition')['direct_report'] == 'draft(task_id)'
        return session.draft(ident)

    try:
        inputs = retained_economic_inputs()
        task, report, calls = replay_economic_readout(session.agent, submit, inputs, question, edition=edition)
        draft = report['content']['draft']
        macro = sorted((row for row in draft['facts'] if row['code'] == CODE), key=lambda row: row['period'])
        assert [row['period'] for row in macro] == months
        assert [row['raw_value'] for row in macro] == [
            {'2026-08-31':'0.8', '2026-09-30':'0.9'}[month] for month in months]
        assert all(row['unit'] == ('%' if 'CPI' in question else '原始单位待核对') for row in macro)
        assert [params for op, params in calls if op == 'edb_service'] == (
            [dict(indicators=CODE, startdate=window[0], enddate=window[1])] if window else [])
        named_lookup = 'CPI' in question and missing != '未来'
        assert [params for op, params in calls if op == 'search_edb'] == ([dict(query=QUERY)] if named_lookup else [])
        assert [op for op, _ in calls].count('get_limit_policy') == int(named_lookup)
        mixed = INDEX in question or '沪深300指数' in question
        quote = [row for row in draft['facts'] if row['code'] == INDEX]
        assert [row['raw_value'] for row in quote] == ([3985.501] if mixed else [])
        assert ('宏观数据' in {item['title'] for item in draft['logics']}) == bool('；' in question and months)
        checked = {row['id'] for row in task['source_records']}
        assert all(row['artifact_id'] in checked for row in macro+quote)
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(render_html(report['content'], ROOT, profile=profile))
            body = page.xpath('//main')[0].text_content()
            if missing:
                assert ('缺少'+missing+'读数' if missing != '未来' else '尚未结束') in body
            if months and 'CPI' in question:
                expected_values = {'2026-08-31': ('0.8%', '0.80%'), '2026-09-30': ('0.9%', '0.90%')}
                for month in months:
                    assert any(value in body for value in expected_values[month])
            if len(months) == 2:
                assert '0.10个百分点' in body
            if mixed:
                assert '3,985.501' in body or '3985.501' in body
    finally:
        session.agent.close_runtime()


def test_direct_data_scope_does_not_take_over_investment_or_historical_questions(tmp_path):
    session = Session(tmp_path, allow_network=True, source_credentials={})
    try:
        with patch('researchhelper.engine.now', return_value=CUTOFF):
            for text, mode in [
                (SEPTEMBER+'，分析通胀对券商板块的影响。', 'current'),
                (SEPTEMBER+'。', 'historical'),
                (SEPTEMBER+'。只用Wind。', 'current'),
                ('中国CPI当月同比是什么？', 'current'),
            ]:
                args = dict(cutoff='2026-10-01T20:00:00+08:00') if mode == 'historical' else {}
                task = session.agent.create(text, research_mode=mode, **args)
                assert direct_readout(task) is None
    finally:
        session.agent.close_runtime()


@pytest.mark.parametrize('ambiguous', [False, True])
def test_open_research_spends_its_only_model_call_on_analysis_after_retrieval(tmp_path, ambiguous):
    session = Session(tmp_path, allow_network=True, source_credentials={})
    agent = session.agent
    calls, phases = [], []
    market_days = ['2026-01-05', '2026-07-31', '2026-09-30']
    base_transport = economic_replay_transport(retained_economic_inputs(), calls)

    def transport(task, source, operation, params, credentials):
        if operation == 'search_edb' and params['query'] == YIELD_QUERY:
            record = dict(id='18', indexName=YIELD_LABEL, country='中国', dataSource='中国债券信息网',
                          displayId=YIELD_FIXTURE, freq='D', unit='%', startDate='20020104',
                          endDate='20261113', node='国债到期收益率')
            records = [record]
            if ambiguous:
                records.append(dict(record, id='19', displayId='L000000019'))
            reply = dict(text='```json\n'+json.dumps(records, ensure_ascii=False)+'\n```')
        elif operation == 'edb_service' and params['indicators'] == YIELD_FIXTURE:
            reply = dict(errorcode=0, inputParams=dict(zb_str=YIELD_FIXTURE, sdate='20260101', edate='20260930'),
                         tables=[dict(id=[YIELD_FIXTURE], time=market_days, value=[1.8947, 1.7592, 1.8104])])
        else:
            return base_transport(task, source, operation, params, credentials)
        calls.append((operation, params))
        return simulated_ifind_response(task, operation, params, reply)

    def reason(task, messages, *, phase, **_):
        phases.append(phase)
        assert phase == 'draft_report'
        charge(task['ledger'], 'model_calls', delivery=True)
        body = json.loads(messages[-1]['content'])
        series = {row['code']: row for row in body['data']['observations']}
        assert set(series) == ({CODE} if ambiguous else {CODE, YIELD_FIXTURE})
        assert len(series[CODE]['rows']) == 9
        if not ambiguous:
            yields = series[YIELD_FIXTURE]
            assert yields['unit'] == '%'
            assert [row[yields['columns'].index('period')] for row in yields['rows']] == market_days
            assert any(rule['id'] == 'sovereign_yield_scope'
                       for rule in body['data']['interpretation_context']['rules'])
        evidence = ('' if ambiguous else
            '2026年1月5日10年期中债国债到期收益率为1.89%。2026年9月30日中债10年期国债到期收益率约为1.81%。'
            '2026年1月5日10年期中债国债到期收益率为2.37%。')
        refs = [row[0] for item in series.values() for row in item['rows']]
        return json.dumps(dict(title='中国物价变化与债券利率判断', report_scope='mechanism',
            conclusion='物价恢复期间出现波动，利率判断还需结合当前增长与政策预期。', logics=[
                dict(title='物价走势与利率重新定价', data_refs=refs,
                    argument=dict(claim='通胀回升未呈单边变化。',
                                  evidence=evidence,
                                  reasoning='名义债券利率包含对基本面、通胀和政策路径的定价。'
                                            '需把价格变化的广度与债券市场预期分别核对。'))]))

    agent.model = SimpleNamespace(reason=reason)
    try:
        with patch('researchhelper.engine.now', return_value=CUTOFF):
            task = agent.create(INFLATION_RESEARCH, research_mode='current', limits={'model_calls': 1})
        assert direct_readout(task) is None
        tools = session.tools(task['id'], scope='acquisition')
        assert 'direct_report' not in tools
        assert [row['parameters']['query'] for row in tools['stated_economic_searches']] == [QUERY, YIELD_QUERY]
        with (patch.object(socket.socket, 'connect', side_effect=AssertionError('Retained sources only')),
              patch.object(agent.collector, 'external', transport)):
            completed = agent.start(task['id'])
        assert completed.get('delivery') and phases == ['draft_report'], completed.get('error')
        assert completed['ledger']['used']['model_calls'] == 1
        queries = [params for operation, params in calls if operation == 'edb_service']
        assert queries == [dict(indicators=code, startdate='2026-01-01', enddate='2026-09-30')
                           for code in ([CODE] if ambiguous else [CODE, YIELD_FIXTURE])]
        assert len(completed['draft_report']['facts']) == (9 if ambiguous else 12)
        assert '物价恢复期间出现波动' in completed['draft_report']['conclusion']
        if not ambiguous:
            logic, = completed['draft_report']['logics']
            assert '为1.89%' in logic['analysis'] and '约为1.81%' in logic['analysis']
            assert '2.37%' not in logic['analysis']
            attached = {ref for item in logic['quantity_links']['analysis']['links'] for ref in item['data_refs']}
            assert attached and all(row['code']==YIELD_FIXTURE for row in completed['draft_report']['facts']
                                    if row['id'] in attached)
    finally:
        agent.close_runtime()


def test_research_data_scopes_keep_each_statistic_window_and_source_directive(tmp_path):
    session = Session(tmp_path, allow_network=True, source_credentials={})
    try:
        task = session.create('列出2026年8月和9月中国CPI当月同比；列出2026年7月中国PPI当月同比；解释这组数据是否支持需求改善。')
        scopes = research_economic_scopes(task)
        assert [(row['search'], [first.month for first, _ in row['windows']]) for row in scopes] == [
            (QUERY, [8, 9]), ('中国工业生产者出厂价格指数同比', [7])]
        prompt = '研究2026年1月至9月中国CPI当月同比，判断这段变化对债券利率的意义。'
        open_task = session.create(prompt, intent='解释变化')
        assert direct_readout(open_task) is None
        scope, = research_economic_scopes(open_task)
        assert scope['search'] == QUERY
        assert [row['parameters']['query'] for row in research_economic_searches(open_task)] == [QUERY, YIELD_QUERY]
        for clause, expected in (
            ('分析通胀变化对3年期国债利率的影响。', '中国中债国债到期收益率3年'),
            ('分析通胀变化对美国国债利率的影响。', None),
            ('分析通胀变化对债券利率的意义，不查国债行情。', None),
        ):
            rate_task = session.create('核对2026年1月至9月中国CPI当月同比；'+clause)
            assert [r['parameters']['query'] for r in research_economic_searches(rate_task)] == (
                [QUERY, expected] if expected else [QUERY])
        for text in (INFLATION_RESEARCH+'只用附件。', INFLATION_RESEARCH+'不用iFinD。',
                     '请解释这句话。‘请核对2026年9月中国CPI同比；分析物价。’'):
            assert not research_economic_scopes(session.create(text))
    finally:
        session.agent.close_runtime()
