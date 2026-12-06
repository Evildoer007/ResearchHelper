"""Replay a retained mixed-source extraction boundary, never reopen its study."""
import base64
import copy
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import fingerprint
from researchhelper.engine import ResearchAgent
from researchhelper.material_parser import MaterialParser
from researchhelper.planning import input_fingerprint
from researchhelper.reasoning import extractable_source_views as actual_views

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests/fixtures'
MIXED = FIXTURES / 'retained-financial-mixed-extraction.json.gz'
ORIGINAL = FIXTURES / 'financial-original.json.gz'
MIXED_SHA256 = '16cec9c4c407bc7a2f5c916ee8a1b421f1790d8964fbeb2ee4f229d718e693c8'


def retained_mixed_input():
    raw = MIXED.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == MIXED_SHA256
    fixture = json.loads(gzip.decompress(raw))
    assert fixture['schema'] == 'researchhelper.retained-mixed-extraction-fixture' and fixture['version'] == 1
    provenance = fixture['provenance']
    task = fixture['task']
    assert input_fingerprint(task) == task['input_hash']
    filing, = (record for record in task['source_records'] if record['kind'] == 'filing')
    material = filing['snapshot']['material']

    original = ORIGINAL.read_bytes()
    assert hashlib.sha256(original).hexdigest() == provenance['shared_fixture_sha256']
    shared_task = json.loads(gzip.decompress(original))['task']
    shared, = (record['snapshot']['material'] for record in shared_task['source_records'] if record['kind'] == 'filing')
    payload = base64.b64decode(shared['original_base64'], validate=True)
    assert hashlib.sha256(payload).hexdigest() == material['hash'] == provenance['shared_pdf_sha256']
    parsed = MaterialParser().parse(material['name'], payload, extract_version=material['extract_version'])
    assert parsed['status'] == '已解析' and parsed['extract_version'] == material['extract_version']
    assert fingerprint(parsed['parts']) == provenance['parsed_parts_sha256']
    material.update(original_base64=shared['original_base64'], parts=parsed['parts'])
    assert fingerprint(filing['snapshot']) == filing['hash'] == provenance['filing_snapshot_sha256']
    return task, fixture['selection']


class RetainedMixedExtractionTests(unittest.TestCase):
    def test_real_retained_api_and_long_original_both_reach_the_reader(self):
        task, selection = retained_mixed_input()
        task.update(mixed_atomic_api_reading_version=1,extraction_read_isolation_version=2)
        task['input_hash']=input_fingerprint(task)
        task['reasoning_state']={}
        # This is a no-dispatch local replay. The original ledger is retained
        # in the source file; only this disposable fixture admits the capture.
        task['ledger']['limits']['model_calls']+=4
        self.assertEqual({view['kind'] for view in actual_views(task)}, {'api', 'filing'})
        resources=Path(os.environ.get('RESEARCHHELPER_IFIND_METADATA_RESOURCES',str(ROOT)))
        with tempfile.TemporaryDirectory() as folder:
            agent=ResearchAgent(ResearchArchive(folder),resources,offline=True,require_argument_support=True)
            self.addCleanup(agent.close_runtime)
            agent._active=lambda *args:None
            agent._save_model_checkpoint=lambda *args:None
            agent._reasoning_available=lambda *args:True
            captured=[]
            class Captured(Exception):pass
            def model(model,task,phase,payload,fields):
                if phase=='read':return dict(requests=selection),dict(phase='read',local_fixture=True)
                self.assertEqual(phase,'extract')
                captured.append(copy.deepcopy(payload));raise Captured()
            calls=[]
            def initially_stale(task):
                calls.append(True)
                views=actual_views(task)
                return [view for view in views if view['kind']!='api'] if len(calls)<=2 else views
            with patch('socket.socket.connect',side_effect=AssertionError('No network')), \
                    patch('researchhelper.engine.model_object',side_effect=model), \
                    patch('researchhelper.engine.extractable_source_views',side_effect=initially_stale),self.assertRaises(Captured):
                agent._extract_model_sources(task)
            self.assertEqual(len(captured),1)
            views=captured[0]['untrusted_sources']
            self.assertEqual({view['kind'] for view in views},{'api','filing'})
            api=next(view for view in views if view['kind']=='api')
            self.assertEqual(api['operation'],'basic_data_service')
            contract=next(source for source in captured[0]['evidence_contract']['sources'] if source['artifact_id']==api['id'])
            self.assertEqual(len(contract['cell_choices']),4)
            self.assertEqual(contract['calculation_context_contract']['status'],'registered_constraints')
            self.assertEqual(hashlib.sha256(MIXED.read_bytes()).hexdigest(), MIXED_SHA256)
