from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lxml import html
import pytest

from researchhelper.archive import ResearchArchive
from researchhelper.contracts import charge
from researchhelper.draft_sources import observations
from researchhelper.draft_visuals import _calculation_dependencies, logic_figure_plan
from researchhelper.draft_workflow import direct_readout
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import data_request_contract
from researchhelper.lpr_rates import HISTORY_PAGE, OPERATION, source_url, study_scope
from researchhelper.lpr_readout import verified_lpr_answer
from researchhelper.report_designer import design

ROOT = Path(__file__).resolve().parents[1]
CUTOFF = '2026-11-23T14:00:00+08:00'
QUESTION = '最新一期LPR调了吗？对银行净息差和存量房贷有什么影响？按最新两期做份研究报告。'


def quote_reply(parameters, event, previous):
    event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
    rows = [{'showDateCN': '2026-11-20', '1Y': '3.00', '5Y': '3.50'}]
    if previous:
        rows.append({'showDateCN': '2026-10-20', '1Y': previous[0], '5Y': previous[1]})
    original = json.dumps(dict(head=dict(rep_code='200'), records=rows,
        data=dict(startDateCN=parameters['start'], endDateCN=parameters['end'], baseCurveCfgList=['1Y', '5Y'])))
    return dict(url=source_url(parameters), original_text=original, original_sha256=sha256(original.encode()).hexdigest())


@pytest.mark.parametrize('previous, expected_changes, bp_question', [
    (('3.00', '3.50'), (0, 0), ''),
    (('3.00', '3.50'), (0, 0), '各变化了几个基点？'),
    (('3.00', '3.45'), (0, 5), '变动多少bp？'),
    (('3.05', '3.45'), (-5, 5), ''),
    (None, (), '各变化了几个基点？'),
])
def test_one_prompt_uses_registered_monthly_quotes_for_a_client_report(tmp_path, previous, expected_changes, bp_question):
    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True)

    def reply(task, parameters, started, seconds, event, **kwargs):
        return quote_reply(parameters, event, previous)

    try:
        with (patch('researchhelper.engine.now', return_value=CUTOFF),
              patch('researchhelper.source_transport.official_lpr_history', side_effect=reply) as dispatched,
              patch('researchhelper.nfra_bank_statistics.request_options', return_value={}),
              patch('socket.socket.connect', side_effect=AssertionError('No external calls'))):
            task = agent.create(QUESTION + bp_question, research_mode='current')
            selected = [row for row in data_request_contract(task, first_report=True)['tools'] if row['operation'] == OPERATION]
            assert len(selected) == 1 and selected[0]['available_parameter_sets'] == [study_scope(task)['parameters']]
            assert direct_readout(task)[0] == 'lpr'
            result = agent.start(task['id'])
        assert dispatched.call_count == 1
        assert result['ledger']['used']['data_requests'] == 1
        assert result['ledger']['used']['model_calls'] == 0
        assert result['status'] == ('已完成' if previous else '部分完成'), (result['gaps'], result['error'])
        report = archive.report(task['id'], 1)
        content = report['content']
        assert logic_figure_plan(content) == []
        calculations = list(_calculation_dependencies(content).values())
        assert tuple(row['value'] for row in calculations if row['comparison_kind'] == 'lpr_move') == expected_changes
        page = html.document_fromstring(design(content, ROOT, profile='standard')['html'])
        shown = page.find('.//main').text_content()
        assert '1年期LPR3%' in shown and '5年期以上LPR3.5%' in shown
        assert '光大证券 金融创新业务总部' in shown
        assert '重定价日' in shown and '付息负债成本率' in shown
        assert shown.index('风险提示') > shown.index('策略逻辑二')
        assert HISTORY_PAGE in page.xpath('//footer//a/@href')
        assert '相邻月份的两期限报价未全部取得' not in shown
        if previous:
            assert result['questions'][0]['lpr_answer'] == verified_lpr_answer(result, result['draft_report'])
            answer = result['questions'][0]['answer']
            assert answer == result['draft_report']['conclusion']
            if expected_changes == (0, 0):
                if bp_question:
                    assert answer.count('0个基点') == 1 and '均为0个基点' in shown
                else:
                    assert '两期限报价维持不变' in shown and '0个基点' not in answer
            elif expected_changes == (0, 5):
                assert '1年期LPR变动0个基点' in answer and '5年期以上LPR上调5个基点' in answer
            else:
                assert '下调5个基点' in shown and '上调5个基点' in shown
                from researchhelper.draft_numeric_review import review_draft_quantities

                base = result['draft_report']
                correct = dict(title='LPR与贷款重定价', logics=[],
                    conclusion='2026年11月20日，1年期LPR下调5个基点，5年期以上LPR上调5个基点。')
                bindings = {}
                assert not review_draft_quantities(result, correct, base['facts'], base['calculations'],
                                                   quantity_links=bindings)
                lpr_links = [item for item in bindings['conclusion']['links'] if item['kind'] == 'rate_calculation']
                assert [item['calculation_refs'] for item in lpr_links] == [[item['id']] for item in calculations]
                reversed_claim = dict(correct, conclusion='2026年11月20日，5年期以上LPR下调5个基点。')
                wrong_date = dict(correct, conclusion='2026年10月20日，5年期以上LPR上调5个基点。')
                wrong_period = dict(correct, conclusion='2026年11月20日，5年期以上LPR同比上行5个基点。')
                for proposal in (reversed_claim, wrong_date, wrong_period):
                    assert review_draft_quantities(result, proposal, base['facts'], base['calculations'])
                calculation = calculations[0]
                base_proposal = dict(title='LPR与贷款重定价', logics=[])
                bare = dict(base_proposal, conclusion=calculation['label'] + '为-5。')
                bindings = {}
                edits = review_draft_quantities(result, bare, base['facts'], base['calculations'], quantity_links=bindings)
                assert [edit['reason'] for edit in edits] == ['draft_calculation_result_unit_restored']
                assert bare['conclusion'].endswith('为-5.00基点。')
                quantity, = bindings['conclusion']['links']
                assert quantity['original'] == '-5.00基点'
                assert quantity['calculation_refs'] == [calculation['id']]
                for claim in (calculation['label'] + '为5。', '复算结果为-5。'):
                    proposal = dict(base_proposal, conclusion=claim)
                    edits = review_draft_quantities(result, proposal, base['facts'], base['calculations'])
                    assert [edit['reason'] for edit in edits] == ['draft_quantity_unsubstantiated']
                    assert '5' not in proposal['conclusion']
            corrupted = deepcopy(result)
            corrupted['source_records'][0]['snapshot']['original_text'] += ' '
            assert not observations(corrupted)
            assert verified_lpr_answer(corrupted, result['draft_report']) is None
        else:
            assert '两期限报价维持不变' not in shown and '0个基点' not in result['draft_report']['conclusion']
            assert 'lpr_answer' not in result['questions'][0]
    finally:
        agent.close_runtime()


def test_explicit_constraints_and_other_metrics_do_not_become_a_complete_lpr_readout(tmp_path):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
    try:
        with patch('researchhelper.engine.now', return_value=CUTOFF):
            only_ifind = agent.create(QUESTION + ' 只用iFinD。', research_mode='current')
            bank = agent.create(QUESTION + ' 测算具体银行息差变化多少。', research_mode='current')
            future = agent.create('2026年12月LPR调了吗？', research_mode='current')
            no_source = agent.create(QUESTION + ' 请勿联网。', research_mode='current')
            alias = agent.create('国内贷款报价利率最近变了没，房贷和银行怎么理解？', research_mode='current')
        assert not study_scope(only_ifind) and not study_scope(future) and not study_scope(no_source)
        assert study_scope(bank) and not direct_readout(bank)
        assert direct_readout(alias)[0] == 'lpr'
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('extra,with_model', [
    ('另外查询最新一期CPI同比。', True),
    ('并注明最新城镇调查失业率。', True),
    ('一并核对同期中国企业贷款加权平均利率。', True),
    ('另外查询最新一期CPI同比。', False),
])
def test_lpr_does_not_complete_an_uncovered_parallel_request(tmp_path, extra, with_model):
    phases = []

    def reply(task, parameters, started, seconds, event, **options):
        phases.append('lpr')
        return quote_reply(parameters, event, ('3.00', '3.50'))

    def reason(task, messages, *, phase, delivery=False, **options):
        phases.append(phase)
        charge(task['ledger'], 'model_calls', 1, delivery=delivery)
        return '{"data_requests":[]}' if phase == 'draft_plan' else '{}'

    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True,
                          model=SimpleNamespace(reason=reason) if with_model else None)
    try:
        with (patch('researchhelper.engine.now', return_value=CUTOFF),
              patch('researchhelper.source_transport.official_lpr_history', side_effect=reply),
              patch('researchhelper.nfra_bank_statistics.request_options', return_value={}),
              patch('socket.socket.connect', side_effect=AssertionError('No external calls'))):
            task = agent.create(QUESTION.rstrip('。') + extra, research_mode='current')
            assert not direct_readout(task)
            assert direct_readout(task, policy_without_model=True)[0] == 'lpr_inputs'
            result = agent.start(task['id'])
        assert result['run_mode'] == ('model' if with_model else 'direct')
        assert phases == (['lpr', 'draft_plan', 'draft_report'] if with_model else ['lpr'])
        assert result['status'] == '部分完成' and result['delivery']
        assert result['questions'][0]['status'] != '已回答'
        assert 'lpr_answer' not in result['questions'][0]
        assert any('只覆盖本题的一部分' in gap for gap in result['gaps'])
        assert {row['field'] for row in result['draft_report']['facts']} == {'lpr_quote'}
        assert '两期限报价维持不变' in archive.report(task['id'], 1)['content']['draft']['conclusion']
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('cutoff, period, expected_month', [
    (CUTOFF, '上月', '2026-10'), (CUTOFF, '上个月', '2026-10'),
    (CUTOFF, '上上个月', '2026-09'), (CUTOFF, '两个月前', '2026-09'),
    (CUTOFF, '2026年9月', '2026-09'), (CUTOFF, '本月', '2026-11'),
    (CUTOFF, '最新一期', ''),
    ('2026-12-31T16:01:00Z', '上月', '2026-12'),
    ('2026-12-31T16:01:00Z', '上上月', '2026-11'),
    ('2026-12-31T16:01:00Z', '2个月前', '2026-11'),
    (CUTOFF, '上个月和本月', None), (CUTOFF, '前两个月', None),
    (CUTOFF, '三个月前', None), (CUTOFF, '本月与上月相比', '2026-11'),
    (CUTOFF, '上上月与上月相比', None),
])
def test_lpr_target_calendar_month_and_its_own_prior_month(tmp_path, cutoff, period, expected_month):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
    try:
        with patch('researchhelper.engine.now', return_value=cutoff):
            task = agent.create(f'{period}公布的LPR报价是多少？与前一个月比较有没有调整？', research_mode='current')
        scope = study_scope(task)
        if expected_month is None:
            assert scope is None and not direct_readout(task)
        else:
            assert scope['month'] == expected_month
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('period, cutoff, release_days, expected, missing', [
    ('上个月', CUTOFF, ['2026-09-20', '2026-10-20', '2026-11-20'], ['2026-09-20', '2026-10-20'], False),
    ('两个月前', '2026-12-03T05:00:00+08:00', ['2026-09-20', '2026-10-20', '2026-11-20'],
     ['2026-09-20', '2026-10-20'], False),
    ('上个月', '2025-12-31T16:01:00Z', ['2025-11-20', '2025-12-22'], ['2025-11-20', '2025-12-22'], False),
    ('本月', '2026-11-20T08:59:59+08:00', ['2026-10-20', '2026-11-20'], [], True),
    ('本月', '2026-11-20T09:00:00+08:00', ['2026-10-20', '2026-11-20'], ['2026-10-20', '2026-11-20'], False),
    ('上个月', CUTOFF, ['2026-08-20', '2026-10-20'], ['2026-10-20'], True),
    ('上个月', CUTOFF, ['2026-08-20', '2026-09-20'], [], True),
])
def test_explicit_lpr_month_does_not_complete_with_other_releases(tmp_path, period, cutoff, release_days,
                                                                  expected, missing):
    # Synthetic transport covers differing values, cutoff times, and a missing target or baseline.
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=False, draft_first=True)

    def reply(task, parameters, started, seconds, event, **kwargs):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        rows = [{'showDateCN': day, '1Y': f'3.{index}0', '5Y': f'4.{index}0'}
                for index, day in enumerate(release_days) if parameters['start'] <= day <= parameters['end']]
        raw = json.dumps(dict(head=dict(rep_code='200'), records=rows,
                              data=dict(startDateCN=parameters['start'], endDateCN=parameters['end'],
                                        baseCurveCfgList=['1Y', '5Y'])))
        return dict(url=source_url(parameters), original_text=raw, original_sha256=sha256(raw.encode()).hexdigest())

    try:
        with (patch('researchhelper.engine.now', return_value=cutoff),
              patch('researchhelper.source_transport.official_lpr_history', side_effect=reply),
              patch('socket.socket.connect', side_effect=AssertionError('No external calls'))):
            question = (f'{period}的1年期和5年期以上LPR报价各是多少？与前一个月比较变化几个基点？'
                        '说明存量浮动利率房贷的重定价条件，使用中国货币网公开报价。')
            task = agent.create(question, research_mode='current')
            assert direct_readout(task)[0] == 'lpr'
            result = agent.start(task['id'])
        assert sorted({row['period'] for row in observations(result) if row['field'] == 'lpr_quote'}) == expected
        assert result['ledger']['used']['model_calls'] == 0
        assert ('lpr_answer' in result['questions'][0]) == (not missing)
        assert (result['status'] == '已完成') == (not missing)
        if not missing:
            assert verified_lpr_answer(result, result['draft_report'])
            assert '上调10个基点' in result['draft_report']['conclusion']
    finally:
        agent.close_runtime()
