"""Offline synthetic context and revision checkpoints, independent of historical runs."""
from functools import lru_cache
import json
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests import ROOT, read_retained_export
from tests.argument_review_fixture import financial_review_fixture
from tests.test_argument_support_workflow import assessed
from researchhelper import argument_support
from researchhelper.analyzer import ResearchAnalyzer
from researchhelper.archive import ResearchArchive
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import candidate_evidence
from researchhelper.planning import input_fingerprint
from researchhelper.source_reader import binding, read


def reviewed_checkpoint(*, for_revision=False):
    study = 'one-sentence-research-hkjs04kz' if for_revision else 'one-sentence-research-z9drr8h1'
    source = ROOT / 'result/acceptance' / study / 'task.json'
    if source.exists() or source.with_suffix('.json.gz').exists():
        return read_retained_export(source)
    return _synthetic_checkpoint(for_revision=for_revision)


@lru_cache(maxsize=2)
def _synthetic_checkpoint(*, for_revision=False):
    """Freeze test inputs only. The semantic reviewer is a deterministic stub."""
    task, _ = financial_review_fixture()
    question = task['questions'][0]
    for key in ('answer', 'refs', 'calculation_refs', 'numeric_segments', 'numeric_integrity'):
        question.pop(key, None)
    question['status'] = '未回答'
    need = '合并报表披露的营业收入'
    question['evidence_needs'] = [need]
    question['method_needs'] = ['operating_cash_profit_ratio_v1']
    task.update(argument_support_contract=argument_support.VERSION, reasoning_state={},
                theses=[], tracking=[], evidence=[], calculations=[], status='运行中')
    if for_revision:
        task.update(reviewed_writing_revision_version=1, run_mode='model')
        # Exercise the legacy two-call revision with one call reserved for delivery.
        task['ledger']['used']['model_calls'] = 5
    task['input_hash'] = input_fingerprint(task)
    proposal = task['host_result']
    reading = read(task, task['source_readings'][0]['selection'], binding(task))
    task['source_readings'] = [reading]
    proposal['reading_hash'] = reading['reading_hash']
    materials = {item['id']: item for item in task['materials']}
    analyzer = ResearchAnalyzer()
    for spec in proposal['evidence_specs']:
        if spec['id'] == 'revenue':
            spec['review']['evidence_need_texts'] = {'q1': [need]}
        candidate = candidate_evidence(task, materials[spec['artifact_id']], spec)
        task['evidence'].append(analyzer.assess(task, candidate, spec['review'], task['materials']))

    with TemporaryDirectory() as store, patch('socket.socket.connect', side_effect=AssertionError('Offline fixture')):
        agent = ResearchAgent(ResearchArchive(store), ROOT, offline=True)
        try:
            for spec in proposal['calculations']:
                agent._calculate_spec(task, spec)
        finally:
            agent.close_runtime()

    # The focused claim compares cash flow with profit. The full answer also
    # gives revenue and margin. The cash-to-profit calculation is required for the claim.
    thesis = proposal['theses'][0]
    thesis['support'].remove('revenue')
    thesis['calculation_refs'] = ['cash_conversion']
    rejected = ['thesis:0.title'] if for_revision else []
    _, review = assessed(task, proposal, rejected)
    task['argument_support_reviews'] = [argument_support.make_record(task, proposal, review, actor='host')]
    return json.dumps(task, ensure_ascii=False).encode()
