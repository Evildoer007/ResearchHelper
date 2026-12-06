"""Concrete answer examples are source-bound shapes, never repaired answers."""
import copy
import unittest
from unittest.mock import patch

from tests.legacy_replay_fixtures import financial_task
from researchhelper.contracts import ContractError, fingerprint, missing_evidence_requirements
from researchhelper.numeric_integrity import bind_numeric_statement, numeric_segment_shape_errors
from researchhelper.reasoning import analysis_contract


class CurrentAnalysisShapeExampleTests(unittest.TestCase):
    def setUp(self):
        guard = patch('socket.socket.connect', side_effect=AssertionError('No network'))
        guard.start()
        self.addCleanup(guard.stop)
        # The example is generated after source verification and before calculation or writing.
        self.task = financial_task()
        self.task['calculations'] = []

    def test_example_has_exact_business_container_without_values_or_extra_keys(self):
        before = fingerprint(self.task)
        example = analysis_contract(self.task)['numeric_statement']['answer_shape_example'][0]
        self.assertTrue(example['format_only'])
        self.assertFalse(example['automatic_adoption'])
        self.assertEqual(numeric_segment_shape_errors(example['answer_item']['numeric_segments'], ['answer']), [])
        quantity = example['answer_item']['numeric_segments']['answer'][1]
        self.assertEqual(set(quantity), {'source', 'ref', 'path', 'format', 'digits'})
        self.assertEqual(fingerprint(self.task), before)

    def test_example_quantity_uses_actual_question_reference_and_checked_raw_number(self):
        contract = analysis_contract(self.task)
        example = contract['numeric_statement']['answer_shape_example'][0]
        item = dict(copy.deepcopy(example['answer_item']), question_ids=[example['question_id']])
        bound = bind_numeric_statement(self.task, item, ['answer'], item['refs'], item['calculation_refs'])
        self.assertTrue(bound['fields']['answer'])
        self.assertIn(item['numeric_segments']['answer'][1], contract['by_question'][example['question_id']]['numeric_quantity_references'])

    def test_qualitative_only_research_never_gets_fake_quantity_example(self):
        self.task['evidence'] = [item for item in self.task['evidence'] if item.get('value') is None]
        self.assertTrue(self.task['evidence'])
        self.assertEqual(analysis_contract(self.task)['numeric_statement']['answer_shape_example'], [])

    def test_extra_numeric_segment_fields_are_still_rejected_not_coerced(self):
        example = analysis_contract(self.task)['numeric_statement']['answer_shape_example'][0]
        item = dict(copy.deepcopy(example['answer_item']), question_ids=[example['question_id']])
        item['numeric_segments']['answer'][1]['type'] = 'number'
        with self.assertRaises(ContractError):
            bind_numeric_statement(self.task, item, ['answer'], item['refs'], item['calculation_refs'])

    def test_shape_example_does_not_satisfy_all_evidence_obligations(self):
        example = analysis_contract(self.task)['numeric_statement']['answer_shape_example'][0]
        question = next(q for q in self.task['questions'] if q['id'] == example['question_id'])
        refs = example['answer_item']['refs']
        self.assertEqual(len(refs), 1)
        cited = [item for item in self.task['evidence'] if item['id'] in refs]
        missing = missing_evidence_requirements(question, cited)
        self.assertEqual(len(missing), 2)
        self.assertEqual(question['status'], '未回答')


if __name__ == '__main__': unittest.main()
