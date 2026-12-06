"""Late executable bindings do not erase the immutable acquisition scope."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests.original_reading_fixture import load_retained_financial_original
from researchhelper.analyzer import ResearchAnalyzer
from researchhelper.contracts import fingerprint
from researchhelper.evidence import (candidate_evidence, current_original_reference,
    identity_resolutions, validate_current_snapshot)
from researchhelper.engine import ResearchAgent
from researchhelper.knowledge import ResearchKnowledge
from researchhelper.planning import input_fingerprint


class DerivedCalculationInputBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = load_retained_financial_original()
        task = fixture['task']
        task['calculation_specs'] = []
        task['reasoning_state'].pop('initial_calculation_binding')
        assert input_fingerprint(task) == task['input_hash']

        analyzer = ResearchAnalyzer()
        filing, = (record for record in task['source_records'] if record['kind'] == 'filing')
        with patch('socket.socket.connect', side_effect=AssertionError('Offline calculation replay')):
            for spec in fixture['financial_specs']:
                candidate = candidate_evidence(task, filing, spec)
                item = analyzer.assess(task, candidate, spec['review'], task['source_records'])
                assert (item['source_check'], item['applicability_check']) == ('通过', '通过')
                task['evidence'].append(item)
            cls.base = copy.deepcopy(task)
            agent = ResearchAgent.__new__(ResearchAgent)
            agent.knowledge = ResearchKnowledge()
            agent.model = SimpleNamespace()
            agent._save_model_checkpoint = Mock()
            agent._reasoning_available = Mock(return_value=False)
            agent._bind_initial_calculations(task)
            receipt = task['reasoning_state']['initial_calculation_binding']
            assert receipt['status'] == '已登记' and not receipt['receipt']['model_dispatched']
            for spec in task['calculation_specs']:
                agent._calculate_spec(task, spec)
        assert task['ledger'] == cls.base['ledger']
        cls.bound = task

    def setUp(self):
        self.task = copy.deepcopy(self.bound)

    def test_new_registered_bindings_keep_input_hash_and_identity_valid(self):
        self.assertEqual(input_fingerprint(self.task),self.task['input_hash'])
        self.assertEqual(identity_resolutions(self.task)[0]['status'],'代码映射已核验')
        record=next(record for record in self.task['source_records'] if record['kind']=='filing')
        original = current_original_reference(self.base, record)
        self.assertIsNotNone(original)
        self.assertEqual(current_original_reference(self.task, record), original)
        for item in self.task['evidence']:self.assertTrue(validate_current_snapshot(item,self.task))

    def test_verified_material_projection_remains_available_after_binding(self):
        payload=ResearchAgent._reasoning_evidence_payload(self.task)
        self.assertEqual(len(payload['evidence']),len(self.task['evidence']))
        self.assertEqual(len(self.task['calculations']),2)

    def test_modified_formula_cannot_hide_behind_registered_extension(self):
        self.task['calculation_specs'][0]['parameters']['currency']='USD'
        self.assertNotEqual(input_fingerprint(self.task),self.task['input_hash'])
        self.assertEqual(identity_resolutions(self.task)[0]['status'],'待核验')

    def test_changed_question_or_fake_base_hash_cannot_reuse_the_receipt(self):
        for change in ('question','base_hash'):
            task=copy.deepcopy(self.task)
            if change=='question':task['question']='另一个研究对象'
            else:task['reasoning_state']['initial_calculation_binding']['input_base_hash']='forged'
            self.assertNotEqual(input_fingerprint(task),task['input_hash'])

    def test_legacy_tasks_keep_the_original_fingerprint_algorithm(self):
        self.assertEqual(input_fingerprint(self.base),self.base['input_hash'])
