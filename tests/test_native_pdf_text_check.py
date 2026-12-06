"""Read existing native PDFs; glyph equivalence cannot excuse lost content."""
import hashlib
import json
from pathlib import Path
import sys
import unittest
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.accept_native_hidden_print import pdf_text_key


class NativePDFTextCheck(unittest.TestCase):
    def test_font_radicals_and_wrapped_text_are_equivalent(self):
        self.assertEqual(pdf_text_key('核⼼结论\n⻛险⻅顶增⻓'), pdf_text_key('核心结论 风险见顶增长'))

    def test_missing_text_different_numbers_or_units_do_not_match(self):
        for actual in ('87%', '87%以上', '87%以下', '87个百分点', '87.0%'):
            with self.subTest(actual=actual):
                self.assertNotEqual(pdf_text_key(actual), pdf_text_key('87%以上，Q1扩张100%'))

    def test_frozen_native_pdf_retains_all_21_client_blocks(self):
        # Native WebKit exports and client text from native-hidden-print-riyayuta.
        output = ROOT / 'tests/fixtures/native-print'
        digests = {
            'client-blocks.json': 'fcc11ccdb7507bccb013370518cdf3f4f95845856ba6e43397bc7c021f7eb31b',
            'closed-reader.pdf': '11961fe2c1c12b983be4380252dbf56675a9e206c6438865a712b9ec8a91dedc',
            'open-reader.pdf': 'ff54b728d127500e594f5b501da1bff3f353f8dc6f26f42367d48bfd307b8383',
        }
        for name, digest in digests.items():
            self.assertEqual(hashlib.sha256((output / name).read_bytes()).hexdigest(), digest, name)
        blocks = json.loads((output / 'client-blocks.json').read_text())
        self.assertEqual(len(blocks), 21)
        for name in ('closed-reader', 'open-reader'):
            reader = PdfReader(output / (name + '.pdf'))
            self.assertEqual(len(reader.pages), 1)
            text = pdf_text_key(''.join(page.extract_text() or '' for page in reader.pages))
            for block in blocks:
                with self.subTest(output=name, block=block):
                    self.assertIn(pdf_text_key(block), text)


if __name__ == '__main__':
    unittest.main()
