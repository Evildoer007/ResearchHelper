"""Synthetic question graphs with source-checked financial facts and no external calls."""
from copy import deepcopy
from functools import lru_cache
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests import ROOT
from researchhelper import argument_support
from researchhelper.archive import ResearchArchive
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import candidate_evidence
from researchhelper.planning import input_fingerprint

PERIOD = '2026年半年度'
ENTITY = '合成财务样本'
AMOUNTS = {'revenue': ('合并利润表营业收入', 100), 'net_profit': ('合并利润表净利润', 12),
           'operating_cash_flow': ('合并现金流量表经营活动产生的现金流量净额', -8)}
METHODS = ('net_profit_margin_v1', 'operating_cash_profit_ratio_v1')
DISCLOSURES = {
    'q3': ('客户合同采用分期结算', '客户验收后确认收入', '销售退回冲减收入',
           '预收款项列入合同负债', '售后服务单独计价'),
    'q4': ('经营现金流包含客户回款', '票据贴现单独列示', '部分应收款项已逾期',
           '应收票据按承兑人分类', '期末未发生债务重组'),
    'q5': ('合并范围内交易已抵销', '母子公司会计期间一致', '期末未发生重大资产处置',
           '所有子公司采用相同记账本位币'),
}


def _questions(synthesis):
    if not synthesis:
        return [dict(id='q1', question='根据原始报表金额计算两项比率。', kind='fact',
                     dependencies=['q2'], method_needs=list(METHODS)),
                dict(id='q2', question='原件列示哪些财务金额？', kind='fact')]
    return [dict(id='q1', question='综合说明盈利表现与现金回收情况。', kind='mechanism',
                 dependencies=['q3', 'q4', 'q5']),
            dict(id='q2', question='原件披露的金额及两项比率如何？', kind='fact', method_needs=list(METHODS)),
            dict(id='q3', question='收入确认条款有哪些？', kind='fact'),
            dict(id='q4', question='回款与应收账款情况如何？', kind='fact', dependencies=['q2']),
            dict(id='q5', question='适用的报表范围是什么？', kind='fact')]


def _review(task):
    proposal = dict(answers={'q2': dict(refs=['revenue'], numeric_segments={'answer': [
        dict(text='合成报表已披露营业收入。')]})}, theses=[])
    request = argument_support.review_request(task, proposal)
    target, = request['targets']
    wire = dict(version=argument_support.VERSION, review_hash=request['review_hash'],
        questions=[dict(question_id='q2', status='answered', reason='合成流程复核。', missing_evidence=[])],
        reviews=[dict(target_id=target['id'], segments=[dict(text=target['text'], verdict='supported',
            basis_refs=['evidence:revenue'], explanation='验证隔离测试中的版本绑定。')])])
    result = argument_support.decode_review(wire, argument_support.review_schema(request), request)
    return argument_support.make_record(task, proposal, result, actor='host')


@lru_cache(maxsize=2)
def _checkpoint(synthesis):
    with TemporaryDirectory(prefix='rh-dependency-fixture-') as folder, patch(
            'socket.socket.connect', side_effect=AssertionError('No external calls')):
        agent = ResearchAgent(ResearchArchive(folder), ROOT, offline=True)
        try:
            with patch('researchhelper.engine.now', return_value='2026-07-02T18:00:00+08:00'):
                task = agent.create('核对合成财报的依赖关系', objects=[ENTITY], research_mode='current',
                                    questions=_questions(synthesis))
            task.update(synthetic=True, argument_support_contract=argument_support.VERSION,
                        argument_reference_format=2, analysis_citation_encoding=2, analysis_question_scope_version=1)
            task['input_hash'] = input_fingerprint(task)
            agent.archive.save(task)
            rows = [(metric, 'q2', f'人民币，企业会计准则，{label}{amount}元', metric)
                    for metric, (label, amount) in AMOUNTS.items()]
            if synthesis:
                rows.extend((f'disclosure_{owner}_{index}', owner, note, None)
                            for owner, notes in DISCLOSURES.items() for index, note in enumerate(notes, 1))
            paragraphs = [f'{ENTITY}，{PERIOD}，{note}。披露日期2026-07-01。' for _, _, note, _ in rows]
            task = agent.add_material(task['id'], '合成财务说明.txt', '\n\n'.join(paragraphs).encode())
            material, = task['materials']
            for (ident, owner, _, metric), paragraph in zip(rows, paragraphs, strict=True):
                part = next(p['locator'] for p in material['snapshot']['parts'] if paragraph in p['text'])
                anchor = dict(kind='material', artifact_id=material['id'],
                              snapshot_hash=material['snapshot_hash'], part=part, quote=paragraph)
                spec = dict(id=ident, artifact_id=material['id'], object=ENTITY, record_locator=dict(part=part),
                    text=paragraph, period=PERIOD, nature='已实现事实', unit='不适用', question_ids=[owner],
                    published_at='2026-07-01', publication=dict(at='2026-07-01', precision='日',
                        timezone='Asia/Shanghai', certainty='已确认', basis='原件披露日期', basis_ref=anchor))
                if metric:
                    amount = AMOUNTS[metric][1]
                    context = dict(entity_id=ENTITY, currency='CNY', period=PERIOD, metric=metric,
                                   accounting_standard='CAS', accounting_scope='consolidated')
                    spec.update(value=amount, raw_value=amount, raw_token=str(amount), unit='元', raw_unit='元',
                        conversion_factor=1, calculation_context=context,
                        calculation_context_basis={key:deepcopy(anchor) for key in context})
                candidate = candidate_evidence(task, material, spec)
                review = dict(question_ids=[owner], allowed_natures=['已实现事实'],
                              conditions=['仅限本合成报表及本期'], reason='逐项核对原句及适用问题')
                fact = agent.analyzer.assess(task, candidate, review, task['materials'])
                assert fact['source_check'] == fact['applicability_check'] == '通过', fact
                task['evidence'].append(fact)
            agent._adopt_method_knowledge(task)
            # Pre-synthesis review profile: the parent has never been answered.
            task['status'] = '部分完成'
            for question in task['questions']:
                question['status'] = '未回答'
            if synthesis:
                for method, other in zip(METHODS, ('revenue', 'operating_cash_flow'), strict=True):
                    agent._calculate_spec(task, dict(id='ratio_'+other, method=method, question_ids=['q2'],
                        inputs={'net_profit': 'net_profit', other:other}, parameters=dict(currency='CNY',
                        amount_unit='元', accounting_scope='consolidated', accounting_standard='CAS', period=PERIOD)))
                assert len(task['calculations']) == 2, task['gaps']
                task['argument_support_reviews'] = [_review(task)]
            return task
        finally:
            agent.close_runtime()


def dependency_task(*, synthesis=False):
    return deepcopy(_checkpoint(synthesis))
