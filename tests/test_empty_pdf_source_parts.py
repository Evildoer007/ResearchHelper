"""A verified empty physical page is absence of text, not a forged excerpt."""
import base64
import copy
import gzip
from io import BytesIO
from pypdf import PdfReader, PdfWriter
import json
import unittest

from tests import ROOT
from researchhelper.contracts import ContractError
from researchhelper.evidence import filing_record
from researchhelper.financial_sources import financial_table_candidates
from researchhelper.reasoning import source_views

RETAINED = ROOT / 'tests/fixtures/financial-original.json.gz'


class EmptyPDFSourcePartsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = RETAINED.read_bytes()
        cls.task = json.loads(gzip.decompress(cls.original))['task']
        source = next(item for item in cls.task['source_records'] if item['kind'] == 'filing')
        data = base64.b64decode(source['snapshot']['material']['original_base64'], validate=True)
        reader = PdfReader(BytesIO(data))
        # Copy the retained income statement and append a genuinely blank page.
        # Register this modified PDF as a test filing with its own identity.
        writer = PdfWriter()
        for page in reader.pages[29:32]:
            writer.add_page(page)
        writer.add_blank_page()
        stream = BytesIO()
        writer.write(stream)
        directory = dict(issuer='离线测试', source='合成披露', source_id='blank-page-test',
            title='财务页与空白页测试', original_url='https://example.invalid/blank-page.pdf',
            published_at='2026-08-31T10:00:00+08:00', query_coverage={'fixture':True})
        cls.record = filing_record(cls.task, directory, 'blank-page.pdf', stream.getvalue())
        cls.task['source_records'] = [cls.record]
        cls.view = next(v for v in source_views(cls.task) if v['id']==cls.record['id'])

    @classmethod
    def tearDownClass(cls):
        assert RETAINED.read_bytes()==cls.original

    def test_physical_blank_pages_do_not_block_the_remaining_report(self):
        self.assertTrue(any(not p['text'] for p in self.view['parts']))
        result = financial_table_candidates(self.task,self.record,self.view)
        self.assertTrue(result['cells'])
        self.assertFalse(result['candidate_is_approval'] or result['absence_is_proof'])
        self.assertTrue(all(c['proposal_fields']['text'] for c in result['cells']))

    def test_clearing_a_nonempty_original_part_is_still_rejected(self):
        view = copy.deepcopy(self.view)
        next(p for p in view['parts'] if p['text'])['text']=''
        with self.assertRaises(ContractError):
            financial_table_candidates(self.task,self.record,view)

    def test_inventing_text_on_a_blank_page_is_still_rejected(self):
        view = copy.deepcopy(self.view)
        next(p for p in view['parts'] if not p['text'])['text']='伪造财务数字'
        with self.assertRaises(ContractError):
            financial_table_candidates(self.task,self.record,view)
