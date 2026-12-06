"""Keep the retained financial passages and four question obligations within capacity."""
import json
import socket
import tempfile
import unittest
from unittest.mock import patch

from tests.original_reading_fixture import load_retained_financial_original
from tests.probe_etf_extraction_context import payload_for
from researchhelper.contracts import canonical
from researchhelper.model import ModelService,ModelSettings
from researchhelper.output_schema import financial_reference_prompt,financial_reference_output_schema
from researchhelper.planning import input_fingerprint
from researchhelper.reasoning import model_object,MAX_CONTEXT_CHARACTERS
from researchhelper.source_reader import binding, read


class PassageContextCapacityTests(unittest.TestCase):
    def setUp(self):
        retained = load_retained_financial_original()
        self.task = retained['task']
        # Use fresh question scopes to exercise the saved single-original wire.
        for flag in ('financial_quote_fallback_version', 'financial_selector_projection_version'):
            self.task.pop(flag, None)
        questions = (
            ('合并利润表中的收入指什么？', '合并营业收入所在章节'),
            ('现金流量调节表如何处理经营性应收？', '经营性应收项目的财务附注'),
            ('母公司注释能否解释合并报表？', '母公司和合并报表的页码与范围'),
        )
        self.task['questions'].extend(
            dict(id=f'q{index}', question=question, kind='fact', required=True,
                 group=f'q{index}', dependencies=[], evidence_needs=[need], method_needs=[])
            for index, (question, need) in enumerate(questions, 2)
        )
        # Keep dispatch indexes intact for the original receipts. Allow one simulated call.
        ledger = self.task['ledger']
        ledger['limits']['model_calls'] = ledger['used']['model_calls'] + ledger['reserve']['model_calls'] + 1
        self.task['input_hash'] = input_fingerprint(self.task)
        guard = patch.object(socket.socket, 'connect', side_effect=AssertionError('No network'))
        guard.start()
        self.addCleanup(guard.stop)
        original = retained['reading']
        bundle = read(self.task, original['selection'], binding(self.task), original['artifact_ids'])
        self.task['reasoning_state']['reading'] = {'bundle': bundle}
        self.payload = payload_for(self.task)

    def test_actual_four_questions_and_all_read_characters_fit_without_capacity_increase(self):
        self.assertEqual(len(self.task['questions']),4)
        self.assertEqual(MAX_CONTEXT_CHARACTERS,160000)
        projected=financial_reference_prompt(self.payload,self.task)
        schema=financial_reference_output_schema(self.task,self.payload['untrusted_sources'])
        self.assertLess(len(canonical(projected)),len(canonical(self.payload)))
        self.assertLess(len(canonical(projected))+len(canonical(schema)),MAX_CONTEXT_CHARACTERS)
        for before,after in zip(self.payload['untrusted_sources'],projected['untrusted_sources'],strict=True):
            for first,second in zip(before['parts'],after['parts'],strict=True):
                self.assertEqual(first['text'],''.join(text for _,text in second['quote_choices']))
        self.assertEqual(projected['questions'],self.payload['questions'])

    def test_normal_model_path_dispatches_once_after_context_compaction(self):
        temporary=tempfile.TemporaryDirectory(prefix='passage-capacity-')
        self.addCleanup(temporary.cleanup)
        settings=ModelSettings(temporary.name)
        settings.save(dict(endpoint='https://api.deepseek.com/responses',model='deepseek-flash',
            api_key='FAKE_CONTEXT_CAPACITY_KEY',reasoning_effort='low',extraction_mode='direct'))
        model=ModelService(settings,offline=False)
        projected=financial_reference_prompt(self.payload,self.task)
        schema=financial_reference_output_schema(self.task,self.payload['untrusted_sources'])
        wire=dict(version=schema['properties']['version']['enum'][0],
            source_reference=projected['financial_reference_binding'],
            current_version_only=True,financial_cells=[],text_quotes=[])
        response=dict(object='response',status='completed',error=None,incomplete_details=None,
            output=[dict(type='message',role='assistant',status='completed',content=[
                dict(type='output_text',text=json.dumps(wire))])],usage={})
        before=self.task['ledger']['used']['model_calls']
        with patch.object(model,'_request_bytes',return_value=json.dumps(response).encode()) as transport:
            output,receipt=model_object(model,self.task,'extract',self.payload,{'evidence_specs'})
        self.assertEqual(transport.call_count,1)
        self.assertEqual(self.task['ledger']['used']['model_calls'],before+1)
        self.assertEqual(output,{'evidence_specs':[]})  # Format-only mock, not financial approval.
        self.assertEqual(receipt['output_protocol'],'strict_financial_reference_v1')
        self.assertEqual(receipt['financial_selection_rules_version'],1)
        body=json.loads(transport.call_args.args[1].data)
        system=body['input'][0]['content']
        self.assertIn('question_id和need_ids两个键',system)
        self.assertNotIn('每项含id、artifact_id、object、record_locator、text',system)


if __name__=='__main__':unittest.main()
