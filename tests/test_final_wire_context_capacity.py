"""Size the actual batch wire with one retained and one synthetic original."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.original_reading_fixture import (_attach_filings, extraction_gateway_payload,
    load_retained_financial_original)
from tests.probe_etf_extraction_context import payload_for
from researchhelper.contracts import canonical, ContractError
from researchhelper.output_schema import original_batch_prompt, original_batch_output_schema, provider_request_schema, ORIGINAL_BATCH_PROTOCOL
from researchhelper.planning import input_fingerprint
from researchhelper.reasoning import model_object, validate_model_context_capacity, MAX_CONTEXT_CHARACTERS
from researchhelper.source_reader import binding, read


class FinalWireContextCapacityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        retained = load_retained_financial_original()
        cls.task = retained['task']
        cls.task['synthetic'] = True
        cls.task['input_hash'] = input_fingerprint(cls.task)
        requests = retained['reading']['selection']
        directory = next(record for record in cls.task['source_records'] if record['operation'] == 'report_query')
        with patch('socket.socket.connect', side_effect=AssertionError('Offline context capacity')):
            _attach_filings(cls.task, (directory['parameters']['codes'],), dense=True)
            control = cls.task['source_records'][-1]
            requests.append(dict(artifact_id=control['id'], snapshot_hash=control['hash'], queries=[],
                parts=[dict(part=part['locator'], start=0, end=len(part['text']))
                       for part in control['snapshot']['material']['parts']],
                question_ids=['q1'], reason='合成密集原件容量对照'))
            bundle = read(cls.task, requests, binding(cls.task), [request['artifact_id'] for request in requests])
        cls.task['reasoning_state']['reading'] = {'bundle': bundle}
        cls.payload = payload_for(cls.task)
        cls.presented = original_batch_prompt(cls.payload, cls.task)
        cls.schema = original_batch_output_schema(cls.task, cls.payload['untrusted_sources'])

    def test_raw_internal_contract_is_large_but_lossless_final_wire_fits(self):
        self.assertEqual(MAX_CONTEXT_CHARACTERS, 160000)
        self.assertGreater(len(canonical(self.payload)), MAX_CONTEXT_CHARACTERS)
        wire = provider_request_schema(self.task, self.schema, ORIGINAL_BATCH_PROTOCOL)
        self.assertLessEqual(len(canonical(self.presented))+len(canonical(wire)), MAX_CONTEXT_CHARACTERS)
        self.assertEqual(len(self.payload['untrusted_sources']), 2)
        self.assertEqual(self.presented['source_reading'], self.payload['source_reading'])
        self.assertEqual(self.presented['questions'], self.payload['questions'])
        for original, projected in zip(self.payload['untrusted_sources'], self.presented['untrusted_sources'], strict=True):
            self.assertEqual(original['id'], projected['id'])
            self.assertEqual(original['snapshot_hash'], projected['snapshot_hash'])
            for source_part, wire_part in zip(original['parts'], projected['parts'], strict=True):
                self.assertEqual(source_part['text'], ''.join(text for _, text in wire_part['quote_choices']))
        validate_model_context_capacity(self.task, canonical(self.presented), self.schema, ORIGINAL_BATCH_PROTOCOL)

    def model(self, captured):
        def capture(task, messages, views):
            captured.append((messages, views))
            # Compare the exact logical protocol after the production table codec.
            self.assertEqual(canonical(extraction_gateway_payload(messages)), canonical(self.presented))
            validate_model_context_capacity(task, messages[-1]['content'], self.schema, ORIGINAL_BATCH_PROTOCOL)
            self.assertEqual(views, self.payload['untrusted_sources'])
            raise RuntimeError('final_wire_capture_only')
        return SimpleNamespace(supports_structured_analysis=lambda: True, supports_financial_references=lambda: True,
            reason_structured_extraction=capture, reason_structured_financial_references=capture,
            reason_structured_original_batch=capture)

    def test_real_gateway_reaches_both_originals_without_changing_task_or_limits(self):
        captured = []
        before = canonical(self.task), canonical(self.payload)
        with self.assertRaisesRegex(RuntimeError, 'final_wire_capture_only'):
            model_object(self.model(captured), self.task, 'extract', self.payload, {'evidence_specs'})
        self.assertEqual(len(captured), 1)
        self.assertEqual((canonical(self.task), canonical(self.payload)), before)
        self.assertEqual(self.task['ledger']['limits'], dict(data_requests=100, model_calls=8, seconds=600))

    def test_actual_oversized_wire_is_rejected_before_any_dispatch(self):
        captured = []
        payload = copy.deepcopy(self.payload)
        payload['source_reading']['limitations'].append('容量测试'*MAX_CONTEXT_CHARACTERS)
        with self.assertRaisesRegex(ContractError, '上下文上限'):
            model_object(self.model(captured), self.task, 'extract', payload, {'evidence_specs'})
        self.assertEqual(captured, [])

    def test_ordinary_body_exact_boundary_and_overflow(self):
        validate_model_context_capacity({}, 'x'*MAX_CONTEXT_CHARACTERS)
        with self.assertRaises(ContractError):
            validate_model_context_capacity({}, 'x'*(MAX_CONTEXT_CHARACTERS+1))

    def test_real_provider_schema_is_counted_at_exact_boundary(self):
        schema = dict(type='object', properties=dict(value=dict(type='string')), required=['value'], additionalProperties=False)
        size = len(canonical(provider_request_schema({}, schema, 'capacity_fixture')))
        validate_model_context_capacity({}, 'x'*(MAX_CONTEXT_CHARACTERS-size), schema, 'capacity_fixture')
        with self.assertRaises(ContractError):
            validate_model_context_capacity({}, 'x'*(MAX_CONTEXT_CHARACTERS-size+1), schema, 'capacity_fixture')
