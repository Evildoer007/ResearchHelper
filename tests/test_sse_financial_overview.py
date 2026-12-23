"""Exercise the public-source alternative with controlled, non-live responses."""
from copy import deepcopy
import json
from unittest.mock import patch

from lxml import html
import pytest

from core.session import Session
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, charge
from researchhelper.draft_workflow import direct_readout
from researchhelper.engine import ResearchAgent
from researchhelper.financial_sources import STATED_FINANCIAL_INPUT_POLICY
from researchhelper.sse_financial_overview import (
    OPERATION, QUERY, make_snapshot, requests, validate_request, validated_snapshot, verified_report_refs,
)
from tests import ROOT


QUESTION = '核对600519.SH的2024年和2025年年报合并口径经营现金流'
OPEN_QUESTION = '研究600519.SH的2024年和2025年年报合并口径营业收入和经营现金流，解释两者变动的差异。不要下载PDF'
REVENUE = 'ths_revenue_stock'
CASH = 'ths_ncf_from_oa_stock'
PARAMETERS = {'code': '600519.SH', 'fields_by_period': {'20241231': [CASH], '20251231': [CASH]}}
ROWS = [
    dict(STOCK_ID='600519', REPORT_YEAR='2025', REPORT_PERIOD_ID='5000',
         S2020_0010='1,250,000', S2090_0060='240,000.50', S2090_0040='71.11'),
    dict(STOCK_ID='600519', REPORT_YEAR='2024', REPORT_PERIOD_ID='5000',
         S2020_0010='1,000,000', S2090_0060='300,000.00', S2090_0040='99.99'),
    dict(STOCK_ID='600519', REPORT_YEAR='2025', REPORT_PERIOD_ID='1000',
         S2020_0010='600,000', S2090_0060='100,000'),
]


def payload(rows=ROWS):
    return json.dumps(dict(sqlId=QUERY, result=rows)).encode()


def new_agent(tmp_path):
    archive = ResearchArchive(tmp_path)
    return ResearchAgent(archive, ROOT, offline=False, require_argument_support=True, draft_first=True)


@pytest.mark.parametrize('extra,missing', [('', ''), ('、归母净利润', '归属于母公司所有者的净利润'),
                                           ('和营业收入', '营业收入')])
def test_public_route_preserves_originals_and_partial_financial_coverage(tmp_path, extra, missing):
    agent = new_agent(tmp_path)
    session = Session.__new__(Session)
    session.agent, session.archive = agent, agent.archive
    calls = []

    def read(_task, params, _started, _timeout, event, **_options):
        assert params == PARAMETERS
        calls.append(params)
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        return make_snapshot(payload(), params)

    try:
        task = agent.create(QUESTION + extra, research_mode='current')
        with patch('researchhelper.source_transport.official_sse_financial_overview', side_effect=read):
            result = session.draft(task['id'])
        assert result['status'] == ('部分完成' if missing else '已完成')
        assert len(calls) == result['ledger']['used']['data_requests'] == 1
        assert result['ledger']['used']['model_calls'] == 0
        if missing:
            gaps = ' '.join(result['gaps'])
            assert missing in gaps
        else:
            assert not result['gaps']
        report = agent.archive.report(task['id'], result['version'])
        draft = report['content']['draft']
        facts = draft['facts']
        assert {(row['period'], row['field'], row['unit']) for row in facts} == {
            (period, CASH, '万元') for period in ('20241231', '20251231')}
        assert {row['locator']['original_text'] for row in facts} == {'240,000.50', '300,000.00'}
        assert all(row['source_operation'] == OPERATION for row in facts)
        assert verified_report_refs(report['content'], facts) == {row['id'] for row in facts}
        edited = [dict(facts[0], raw_value='1'), *facts[1:]]
        assert facts[0]['id'] not in verified_report_refs(report['content'], edited)
        assert verified_report_refs(dict(report['content'], task_id='other_task'), facts) == set()
        assert '上交所经营业绩概览' in draft['conclusion'] and '20.00%' in draft['conclusion']
        tree = html.document_fromstring(report['html'])
        links = tree.xpath('//main//a[@data-calculation-ref and @data-calculation-inputs]')
        assert links and len(links[0].get('data-calculation-inputs').split()) == 2
    finally:
        agent.close_runtime()


def test_scope_only_fills_requested_uncovered_cells(tmp_path):
    agent = new_agent(tmp_path)
    try:
        task = agent.create(QUESTION+'和营业收入', research_mode='current')
        _, scope = direct_readout(task)
        covered = {('600519.SH', CASH, '20241231', '1')}
        request, = requests(task, scope, covered)
        assert request['parameters']['fields_by_period'] == {'20251231': [CASH]}
        assert not requests(task, scope, set(scope['cells']) - {('600519.SH', REVENUE, '20251231', '1')})
        assert not requests(task, scope, scope['cells'])
        for bad in (
            dict(PARAMETERS, code='600000.SH'),
            dict(PARAMETERS, fields_by_period={'20251231': ['ths_np_atoopc_stock']}),
            dict(PARAMETERS, fields_by_period={'20251231': [CASH, REVENUE]}),
            dict(PARAMETERS, fields_by_period={'20231231': [CASH]}),
        ):
            with pytest.raises(ContractError):
                validate_request(task, bad)
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('mode', ['direct', 'model', 'host'])
def test_open_financial_inputs_are_available_before_reasoning(tmp_path, mode):
    calls = []

    def read(_task, params, _started, _timeout, event, **_options):
        assert params == PARAMETERS
        calls.append(OPERATION)
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        return make_snapshot(payload(), params)

    class RetainedModel:
        def reason(self, task, messages, *, phase, delivery=False, **options):
            calls.append(phase)
            charge(task['ledger'], 'model_calls', 1, delivery=delivery)
            message = json.loads(messages[-1]['content'])
            if phase == 'draft_plan':
                periods = message['acquisition_coverage']['stated_financial_periods']
                assert {row['report_period'] for row in periods} == {'20241231', '20251231'}
                assert all(row['missing_indicators'] == [REVENUE] for row in periods)
                return '{"data_requests":[]}'
            assert phase == 'draft_report' and message['data']['calculations']
            raise ContractError('测试模型未取得正文，继续交付已取得数据。')

    session = Session(tmp_path, allow_network=True, source_credentials={})
    agent = session.agent
    if mode == 'model':
        agent.model = RetainedModel()
    try:
        task = session.create(OPEN_QUESTION, research_mode='current')
        assert direct_readout(task) is None
        assert direct_readout(task, policy_without_model=True)[0] == 'financial_inputs'
        old = deepcopy(task)
        old.pop(STATED_FINANCIAL_INPUT_POLICY)
        assert direct_readout(old, policy_without_model=True) is None
        with pytest.raises(ContractError):
            validate_request(old, PARAMETERS)
        with (patch('researchhelper.source_transport.official_sse_financial_overview', side_effect=read),
              patch('socket.socket.connect', side_effect=AssertionError('Fixture only'))):
            if mode == 'host':
                staged = session.draft(task['id'], defer_delivery=True)
                assert staged['host_checkpoint'] and not staged.get('delivery')
                assert staged['ledger']['used']['model_calls'] == 0
                assert all(row.get('source_operation') == OPERATION for row in staged['draft_observations'])
                assert len(staged['draft_observations']) == 2
                result = session.draft(task['id'], report={})
            else:
                result = agent.start(task['id'])
        assert result['run_mode'] == mode and result['status'] == '部分完成'
        assert calls == ([OPERATION,'draft_plan','draft_report'] if mode == 'model' else [OPERATION])
        assert result['ledger']['used']['data_requests'] == 1
        assert all('Access Token' not in gap for gap in result['gaps'])
        assert any('经营披露' in gap for gap in result['gaps'])
        draft = result['draft_report']
        assert '20.00%' in draft['conclusion'] and '25.00%' not in draft['conclusion']
        report = agent.archive.report(task['id'], result['version'])
        assert verified_report_refs(report['content'], draft['facts']) == {row['id'] for row in draft['facts']}
        assert not result['questions'][0].get('financial_answer')
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('question,mode,cutoff', [
    (QUESTION+'；只使用iFinD', 'current', None),
    (QUESTION+'；不要用上交所', 'current', None),
    (QUESTION+'；不要联网', 'current', None),
    (QUESTION+'；以年报原文为准', 'current', None),
    (QUESTION.replace('合并口径', '母公司报表'), 'current', None),
    (QUESTION, 'historical', '2026-08-10T12:00:00+08:00'),
])
def test_respects_source_date_and_statement_restrictions(tmp_path, question, mode, cutoff):
    agent = new_agent(tmp_path)
    try:
        task = agent.create(question, research_mode=mode, cutoff=cutoff)
        with pytest.raises(ContractError):
            validate_request(task, PARAMETERS)
    finally:
        agent.close_runtime()


def test_wrong_company_duplicate_period_and_changed_cell_are_not_admitted():
    with pytest.raises(ContractError):
        make_snapshot(payload([dict(ROWS[0], STOCK_ID='600000')]), PARAMETERS)
    duplicate = make_snapshot(payload([ROWS[0], ROWS[0], ROWS[1]]), PARAMETERS)
    assert {row['period'] for row in duplicate['cells']} == {'20241231'}
    missing = make_snapshot(payload([dict(ROWS[0], S2020_0010='1,2,50,000')]), PARAMETERS)
    assert {row['field'] for row in missing['cells']} == {CASH}
    changed = deepcopy(make_snapshot(payload(), PARAMETERS))
    changed['cells'][0]['value'] = '2'
    with pytest.raises(ContractError):
        validated_snapshot(changed, PARAMETERS)


def test_export_requires_correction_of_older_overview_revenue(tmp_path):
    agent = new_agent(tmp_path)
    original = dict(html='archived', digest='original', content=dict(draft=dict(facts=[
        dict(source_operation=OPERATION, field=REVENUE, locator=dict(field='S2020_0010'))
    ])))
    try:
        with patch.object(agent.archive, 'report', return_value=original):
            with pytest.raises(ContractError, match='营业总收入'):
                agent.export('older_version', 1)
        assert original['html'] == 'archived' and original['digest'] == 'original'
    finally:
        agent.close_runtime()
