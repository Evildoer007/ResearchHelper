"""Independent six-case extraction checks; keep prior failures unchanged."""
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import unittest
from zipfile import ZipFile
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.native_pdf_text import pdf_text_key

COLLECTION = ROOT / 'tests/fixtures/native-print/collection.zip'
COLLECTION_SHA256 = 'ea9618be876b217eb74c9cf795a6f1b88f857268c5a556fb16b167d7fb9ab725'


class NativePDFCollectionText(unittest.TestCase):
    def test_only_observed_glyph_variants_are_equivalent(self):
        self.assertEqual(pdf_text_key('业务部⻔、⻝品、⺟公司、⻰头'),
                         pdf_text_key('业务部门、食品、母公司、龙头'))

    def test_financial_content_cannot_be_normalized_away(self):
        expected = pdf_text_key('2026年7月上涨15.39%，母公司营业收入30亿元，未构成投资建议。')
        for text in ('2026年7月下跌15.39%，母公司营业收入30亿元，未构成投资建议。',
                     '2026年7月上涨15.3%，母公司营业收入30亿元，未构成投资建议。',
                     '2026年7月上涨15.39%，母公司营业收入30亿港元，未构成投资建议。',
                     '2026年7月上涨15.39%，母公司营业收入30亿元。'):
            with self.subTest(text=text):
                self.assertNotEqual(pdf_text_key(text), expected)

    def test_all_client_blocks_in_both_variants_of_six_papers(self):
        current = os.environ.get('RESEARCHHELPER_PRINT_COLLECTION')
        if current:
            output = Path(current).resolve()
            self.assertTrue(output.is_relative_to(ROOT / 'result/acceptance'))
            self.check_collection(lambda name: (output / name).read_bytes())
            return
        raw = COLLECTION.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), COLLECTION_SHA256)
        with ZipFile(BytesIO(raw)) as fixture:
            self.check_collection(fixture.read)

    def check_collection(self, read):
        receipt = json.loads(read('receipt.json'))
        self.assertEqual(set(receipt['cases']), {'semi', 'ipo', 'broker', 'consumer', 'medicine', 'internet'})
        for key, case in receipt['cases'].items():
            blocks = json.loads(read(f'{key}/client-blocks.json'))
            self.assertTrue(blocks and all(block.strip() for block in blocks), key)
            self.assertEqual(len(blocks), case['complete_client_blocks_preserved'])
            texts = []
            for variant in ('closed-reader', 'open-reader'):
                pdf = PdfReader(BytesIO(read(f'{key}/{variant}.pdf')))
                self.assertEqual(len(pdf.pages), 1)
                page = pdf.pages[0]
                self.assertAlmostEqual(float(page.mediabox.width), 595.28, delta=1)
                self.assertAlmostEqual(float(page.mediabox.height), 841.89, delta=1)
                text = pdf_text_key(page.extract_text() or '')
                texts.append(text)
                for block in blocks:
                    with self.subTest(case=key, variant=variant, block=block):
                        self.assertIn(pdf_text_key(block), text)
            self.assertEqual(texts[0], texts[1], key)


if __name__ == '__main__':
    unittest.main()
