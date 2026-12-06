"""Read-only regression for a real borderless report, without any provider."""
import copy
import socket
import unittest
from unittest.mock import patch

from tests.test_borderless_financial_cells import brokerage_financial_task
from researchhelper.contracts import ContractError
from researchhelper.output_schema import (
    decode_original_batch, financial_reference_output_schema,
    original_batch_output_schema, original_batch_prompt,
)
from researchhelper.planning import input_fingerprint
from researchhelper.reasoning import evidence_contract, validate_model_specs
from researchhelper.source_reader import binding, read, validate_read_specs


class BorderlessFinancialQuoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Replay the legacy parser that leaves unruled statements as prose.
        cls.fixture_task, record, _ = brokerage_financial_task('pdf-tables-2')
        question = copy.deepcopy(cls.fixture_task['questions'][0])
        question.update(id='q3', question='核对报告中披露的经营风险。', evidence_needs=['报告中的经营风险提示'])
        cls.fixture_task['questions'].append(question)
        cls.fixture_task['financial_quote_fallback_version'] = 1
        cls.fixture_task['input_hash'] = input_fingerprint(cls.fixture_task)
        request = dict(artifact_id=record['id'], snapshot_hash=record['snapshot_hash'],
            queries=['风险', '2026年6月30日', '合并利润表', '营业收入'], parts=[],
            reason='边界检查：旧版原件保留可引用正文', question_ids=[q['id'] for q in cls.fixture_task['questions']])
        cls.bundle = read(cls.fixture_task, [request], binding(cls.fixture_task), [record['id']], reader_version=3)
        cls.views = cls.bundle['views']
        cls.payload = dict(untrusted_sources=cls.views,
                          evidence_contract=evidence_contract(cls.fixture_task, cls.views))
        cls.schema = original_batch_output_schema(cls.fixture_task, cls.views)
        cls.presented = original_batch_prompt(cls.payload, cls.fixture_task)

    def setUp(self):
        self.task = copy.deepcopy(self.fixture_task)
        guard = patch.object(socket.socket, 'connect', side_effect=AssertionError('No network'))
        guard.start()
        self.addCleanup(guard.stop)

    def wire(self):
        choice = self.presented['source_choices'][0]
        view = self.presented['untrusted_sources'][0]
        source = self.payload['evidence_contract']['sources'][0]
        quote = next(ref for part in view['parts'] for ref, text in part['quote_choices']
                     if '风险' in text)
        anchor = next(a['index'] for a in view['observation_anchors'] if a['date'] == '2026-06-30')
        return dict(version=1, binding_ref=self.presented['batch_binding_ref'], sources=[dict(
            source_ref=choice['source_ref'], selection=dict(binding_ref=choice['binding']['binding_ref'],
                text_quotes=[dict(id='borderless_risk_quote', object=source['object_binding']['value'],
                    nature='已实现事实', question_ids=['q3'], quote_reference=quote,
                    observation_anchor=anchor, review=dict(scope='current_original_descriptive_only',
                        need_links=[dict(question_id='q3', need_ids=['n1'])]))]))])

    def test_actual_report_has_no_typed_financial_selector(self):
        self.assertIsNone(financial_reference_output_schema(self.task, self.views))
        self.assertEqual([c['selection_kind'] for c in self.presented['source_choices']], ['qualitative'])

    def test_all_read_characters_survive_without_reconstructing_a_table(self):
        for before, after in zip(self.views[0]['parts'], self.presented['untrusted_sources'][0]['parts']):
            self.assertEqual(before['text'], ''.join(text for _, text in after['quote_choices']))
        self.assertNotIn('financial_table_cells', self.payload['evidence_contract']['sources'][0])

    def test_decoded_prose_is_literal_and_has_no_calculation_input(self):
        specs = decode_original_batch(self.wire(), self.schema, (self.task, self.views))['evidence_specs']
        validate_model_specs(self.task, specs)
        validate_read_specs(self.task, specs, self.bundle)
        for item in specs:
            self.assertIn('风险', item['text'])
            self.assertEqual(item['unit'], '不适用')
            self.assertTrue(all(key not in item for key in ('value', 'raw_value', 'calculation_context')))
        self.assertTrue(any(q.get('method_needs') for q in self.task['questions']))
        self.assertFalse(self.task['evidence'])

    def test_old_tasks_do_not_change_protocol(self):
        self.task.pop('financial_quote_fallback_version')
        self.assertIsNone(original_batch_output_schema(self.task, self.views))

    def test_foreign_binding_is_rejected_not_repaired(self):
        wire = self.wire()
        wire['binding_ref'] = 'foreign'
        with self.assertRaises(ContractError):
            decode_original_batch(wire, self.schema, (self.task, self.views))

    def test_new_policy_participates_in_input_fingerprint(self):
        before = input_fingerprint(self.task)
        self.task.pop('financial_quote_fallback_version')
        self.assertNotEqual(input_fingerprint(self.task), before)
