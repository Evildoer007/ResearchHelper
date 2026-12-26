"""End-to-end fixtures for priced hypotheses. Real providers and model calls are forbidden."""
from copy import deepcopy
import json
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from core.session import Session
from researchhelper.contracts import charge
from researchhelper.financial_sources import stated_financial_input_scope
from researchhelper.mainland_quotes import close_windows, parse_daily_snapshot
from researchhelper.opportunity import assess, evidence_tests, opportunity_plan, priced_study_ready
from researchhelper.research_methods import select_methods
from researchhelper.sse_financial_overview import QUERY, make_snapshot, requests

QUESTION = ('研究家电企业600000.SH未来三个月的投资机会，比较2024年和2025年半年报合并口径经营现金流，'
            '结合2026年9月21日至2026年9月23日每日未复权收盘价，提出两条独立策略逻辑，不下载PDF。')


@pytest.mark.parametrize('entry,theme,method', [
    ('个股', '商业银行净息差与信用成本', 'industry.bank'),
    ('个股', '消费品渠道库存', 'industry.consumer'),
    ('行业', '半导体行业产能利用率', 'industry.chip'),
    ('行业', '创新药支付与放量', 'industry.drug'),
    ('行业', '券商佣金率与成交金额', 'industry.broker'),
    ('ETF', '沪深300ETF跟踪偏离', 'etf.tracking'),
    ('事件', '美股与港股的跨市场传导', 'cross.transmission'),
])
def test_independent_method_and_counterexample(entry, theme, method):
    task = dict(opportunity_review_version=1, entry=entry, question='研究' + theme + '带来的投资机会',
                intent='综合研究', cutoff='2026-11-21')
    assert method in [item['id'] for item in select_methods(task)]
    assert opportunity_plan(task)['tests'][0]['rival']
    assert opportunity_plan(dict(task, question='只查现金流，不分析投资机会')) is None
    assert opportunity_plan(dict(task, question='给99条策略逻辑'))['preferred_count'] is None
    assert opportunity_plan(dict(task, question='给4条策略逻辑'))['preferred_count'] == 4


@pytest.mark.parametrize('question', [
    QUESTION, QUESTION.replace('，结合', '；结合'),
    '研究600000.SH的投资机会，结合2026年9月21日至2026年9月23日每日收盘价，对比2024年和2025年中报合并经营现金流。',
])
def test_price_window_does_not_become_a_financial_period(tmp_path, question):
    session = Session(tmp_path)
    try:
        task = session.create(question, research_mode='current')
        assert {cell[2] for cell in stated_financial_input_scope(task)['cells']} == {'20240630', '20250630'}
        assert [(item['start'], item['end']) for item in close_windows(task)] == [('2026-09-21', '2026-09-23')]
    finally:
        session.agent.close_runtime()


@pytest.mark.parametrize('restriction', ['只看经营现金流', '排除扣非净利润', '仅使用iFinD'])
def test_sse_supplement_respects_restrictions(tmp_path, restriction):
    session = Session(tmp_path)
    try:
        task = session.create(QUESTION + restriction, research_mode='current')
        scope = stated_financial_input_scope(task)
        assert scope
        proposed = requests(task, scope, set())
        if restriction == '仅使用iFinD':
            assert not proposed
        else:
            assert all(fields == ['ths_ncf_from_oa_stock']
                       for fields in proposed[0]['parameters']['fields_by_period'].values())
    finally:
        session.agent.close_runtime()


def test_repeated_and_unsupported_claims_stay_in_workpaper():
    task = dict(opportunity_review_version=1, question='提出投资逻辑', intent='综合研究')
    logic = dict(analysis='利润增长，营业收入也增长。', data_refs=['D1'], risk='市场波动风险')
    draft = dict(facts=[dict(id='D1', value=None)], calculations=[], logics=[logic, deepcopy(logic)])
    issues = assess(task, draft)['logics']
    assert len(issues[0]['issues']) >= 4
    assert '第1条' in issues[1]['issues'][-1]
    assert assess(dict(task, opportunity_review_version=None), draft) is None


def test_auth_failure_preserves_independent_public_evidence_and_one_writing_call(tmp_path):
    calls = []

    def received(event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)

    def reject(task, request, timeout, event):
        received(event)
        calls.append('ifind')
        raise HTTPError(request.full_url, 401, 'fixture', {}, None)

    def financial(task, params, started, timeout, event, **options):
        received(event)
        calls.append('overview')
        rows = [dict(STOCK_ID='600000', REPORT_YEAR=str(2024+i), REPORT_PERIOD_ID='1000',
                     S2090_0060=str(100-20*i), S2090_0040=str(140+10*i), S2090_0050=str(110+5*i))
                for i in range(2)]
        return make_snapshot(json.dumps(dict(sqlId=QUERY, result=rows)).encode(), params)

    def market(task, operation, code, started, timeout, event, **options):
        received(event)
        calls.append('market')
        rows = [['20260921', '20', '2300'], ['20260922', '21', '2000'], ['20260923', '22', '3200']]
        return parse_daily_snapshot(operation, code, json.dumps(dict(code=code[:6], kline=rows)).encode())

    class Writer:
        def reason(self, task, messages, *, phase, delivery=False, **options):
            charge(task['ledger'], 'model_calls', 1, delivery=delivery)
            calls.append(phase)
            packet = json.loads(messages[-1]['content'])
            assert packet['research_context']['opportunity']['preferred_count'] == 2
            check = packet['data']['evidence_tests'][0]
            assert check['relation'] == '方向相反'
            logic = dict(title='现金回收与风险溢价', calculation_refs=check['calculation_refs'],
                         argument=dict(claim='若回款回升，股价可能修复。', evidence='2025年中报合并口径经营现金流净额同比-20%，归母净利润同比增长7.14%。',
                                       reasoning='若市场已计入回款压力，回款恢复可降低融资需求和风险溢价，带动估值修复。',
                                       condition='需后续财报确认回款改善，排除结算时点干扰。'),
                         implication='风险折价收窄有利于股价修复。', risk='若经营现金流持续下降，回款假设失效。')
            return json.dumps(dict(title='回款观察', conclusion='关注现金回收。', logics=[logic], report_scope='research'))

    session = Session(tmp_path, allow_network=True, source_credentials={'ifind': {'access_token': 'offline-fixture'}})
    agent = session.agent
    agent.model = Writer()
    try:
        task = session.create(QUESTION, research_mode='current')
        with (patch.object(agent.collector, '_http_json', side_effect=reject),
              patch('researchhelper.source_transport.official_stock_trading', side_effect=market),
              patch('researchhelper.source_transport.official_sse_financial_overview', side_effect=financial),
              patch('socket.socket.connect', side_effect=AssertionError('fixture only'))):
            result = agent.start(task['id'])
        assert calls == ['ifind', 'overview', 'market', 'draft_report']
        assert result['ledger']['used']['model_calls'] == 1 and result.get('delivery')
        draft = result['draft_report']
        assert len(draft['facts']) == 9 and len(draft['logics']) == 1
        check, = draft['opportunity_review']['logics']
        assert not check['issues'] and len(check['data_refs']) == 4
        argument = draft['logics'][0]['argument']
        assert '-20%' in argument['evidence'] and '7.14%' in argument['evidence']
        assert '归属于普通股股东的净利润' in argument['evidence']
        assert '合并口径' not in argument['evidence']
        assert not priced_study_ready(result, [row for row in draft['facts'] if row['period'] != '2026-09-23'])
        mixed = [dict(row, code='000001.SZ') if row['field'] == 'sse_common_profit' else row for row in draft['facts']]
        assert not evidence_tests(result, mixed, draft['calculations'])
        _check_frozen_replay(result)
    finally:
        agent.close_runtime()


def _check_frozen_replay(result):
    """A bad scope in an old edition is repairable, a changed submission is not."""
    from types import SimpleNamespace
    from researchhelper.contracts import fingerprint
    from researchhelper.draft_workflow import reviewed_edition, workspace_edition
    from researchhelper.drafts import compose
    from researchhelper.report_designer import design
    from tests import ROOT

    frozen = deepcopy(result)
    draft = frozen['draft_report']
    flow_ids = [row['id'] for row in draft['facts'] if row['field'] == 'ths_ncf_from_oa_stock']
    draft['logics'][0]['off_scope_data_refs'] = flow_ids
    draft['conclusion'] = '原版缺少可核对的读数。'
    original = compose(frozen)
    digest = frozen['delivery']['digest'] = fingerprint(original)
    archive = SimpleNamespace(get=lambda ident, version: frozen,
                              report=lambda ident, version: dict(content=original, digest=digest))
    with patch('socket.socket.connect', side_effect=AssertionError('local replay only')):
        for profile in ('standard', 'detailed'):
            paper = design(original, ROOT, profile=profile, archive=archive)['document']
            assert paper['content_hash'] == digest and paper['edition_hash'] != digest
            assert 'grouped_bar' in paper['figure_coverage']['logic-1']['schemes']
        projected = workspace_edition(frozen, archive)
        assert projected['draft_report']['conclusion'] == result['draft_report']['conclusion']
        assert projected['draft_report'] == reviewed_edition(original, archive)['draft']
        assert workspace_edition(dict(frozen, input_hash='other'), archive)['draft_report'] == draft
        assert fingerprint(original) == digest
        assert frozen['draft_report']['logics'][0]['off_scope_data_refs'] == flow_ids
        frozen['draft_submissions'][-1]['payload'] += ' '
        assert reviewed_edition(original, archive) is original
        assert workspace_edition(frozen, archive) is frozen
