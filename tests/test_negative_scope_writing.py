"""Writing guidance cannot turn selective reading into proof of absence."""
import copy
import unittest
from unittest.mock import patch

from tests.financial_presentation_fixture import load_review_task
from tests.test_negative_claim_review_scope import UNSUPPORTED_ABSENCE, proposal_with_unsupported_absence
from researchhelper import argument_support
from researchhelper.contracts import canonical
from researchhelper.engine import ResearchAgent
from researchhelper.reasoning import analysis_contract


class NegativeScopeWritingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.task = load_review_task()

    def test_guidance_keeps_question_and_financial_obligations_unchanged(self):
        before=canonical(self.task)
        with patch('socket.socket.connect',side_effect=AssertionError('Offline contract audit')):
            contract=analysis_contract(self.task)
        guard=contract['client_writing']['absence_scope']
        self.assertEqual(guard['version'],1)
        self.assertTrue(guard['negative_claim_requires_coverage'])
        self.assertFalse(guard['automatic_approval'])
        self.assertEqual(set(contract['by_question']),{q['id'] for q in self.task['questions']})
        self.assertEqual(canonical(self.task),before)

    def test_answerable_question_cannot_adopt_an_unsupported_negative_sentence(self):
        task = copy.deepcopy(self.task)
        proposal = proposal_with_unsupported_absence(task)
        request = argument_support.review_request(task, proposal)
        question_id, = proposal['answers']
        units = argument_support.reference_units(request)
        # A simulated independent reviewer rejects only the added assertion.
        wire = dict(version=argument_support.VERSION, review_hash=request['review_hash'],
            questions=[dict(question_id=question_id, status='answered', missing_evidence=[],
                reason='已有依据可回答原问题；新增的整份报告缺失断言超出选读范围。')],
            reviews=[dict(target_id=target_id, segments=[dict(text=unit['text'],
                verdict='insufficient' if UNSUPPORTED_ABSENCE in unit['text'] else 'supported',
                basis_refs=['scope:task'], explanation='隔离复核结果，验证单句拒绝对采用的影响。')
                for unit in target_units]) for target_id, target_units in units.items()])
        result = argument_support.decode_review(wire, argument_support.review_schema(request), request)
        self.assertTrue(result['answer_complete'])
        self.assertFalse(result['supported'])
        unsupported = [segment['text'] for item in result['assessments'] for segment in item['segments']
                       if segment['verdict'] != 'supported']
        self.assertEqual(unsupported, [UNSUPPORTED_ABSENCE])
        task['argument_support_reviews'] = [argument_support.make_record(task, proposal, result, actor='host')]
        agent = ResearchAgent.__new__(ResearchAgent)
        agent._answer_questions(task, [question_id], proposal, {})
        question = next(q for q in task['questions'] if q['id'] == question_id)
        self.assertEqual(question['status'], '未回答')
        self.assertNotIn('answer', question)
        self.assertEqual(task['evidence'], self.task['evidence'])

    def test_omitted_material_is_not_erased_to_support_a_negative_claim(self):
        coverage=self.task['reasoning_state']['reading']['bundle']['coverage']
        self.assertTrue(any(row.get('omitted_characters',0)>0 for row in coverage))
        before=canonical(coverage)
        analysis_contract(self.task)
        self.assertEqual(canonical(coverage),before)
