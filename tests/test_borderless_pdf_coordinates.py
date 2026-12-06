"""Coordinate tests use the full public CITIC Securities 2026 interim filing.

The fixture preserves the exact PDF bytes from archived task rh_2cd94d22ab4e4712a0000027e8776977
and the source binding required to replay it. Parsed text and geometry are
reproduced from the original, and review/workflow state is not reused.
"""
import base64
import copy
from functools import lru_cache
import gzip
import hashlib
from io import BytesIO
import json
import unittest

import pdfplumber

from tests import ROOT
from researchhelper.pdf_material import aligned_statement_part

BROKERAGE_FIXTURE = ROOT / 'tests/fixtures/brokerage-borderless-original.json.gz'
FIXTURE_SHA256 = '29f6a762f0239e48b46e53efbd4237e6001c47212b73e207fa1db3550c18b1fc'
ORIGINAL_SHA256 = 'df83d43874a9173a3100e4f5296be06e877ed4107b98aabdb2b2f120f5f30fc7'


@lru_cache(maxsize=1)
def _brokerage_original():
    """Verify the full 280-page retained CITIC Securities filing before replay."""
    compressed = BROKERAGE_FIXTURE.read_bytes()
    assert hashlib.sha256(compressed).hexdigest() == FIXTURE_SHA256
    archive = json.loads(gzip.decompress(compressed))
    assert (archive['schema'], archive['version']) == ('researchhelper.borderless-pdf-fixture', 1)
    task = archive['task']
    material = next(record['snapshot']['material'] for record in task['source_records']
                    if record['operation'] == 'filing_original')
    original = base64.b64decode(material['original_base64'], validate=True)
    assert hashlib.sha256(original).hexdigest() == ORIGINAL_SHA256 == archive['provenance']['original_sha256']
    return task, original


def load_brokerage_original():
    task, original = _brokerage_original()
    return copy.deepcopy(task), original


class BorderlessCoordinatesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, original = load_brokerage_original()
        with pdfplumber.open(BytesIO(original)) as document:
            assert len(document.pages) == 280
            cls.pages = [dict(page=number, width=page.width, height=page.height,
                words=page.extract_words(x_tolerance=1, y_tolerance=2, keep_blank_chars=False))
                for number, page in enumerate(document.pages[114:116], 115)]

    def part(self, page=None):
        page = self.pages[0] if page is None else page
        return aligned_statement_part(page['words'], page['width'], page['height'], page['page'])

    def test_actual_current_period_revenue_keeps_both_amounts_and_note_column(self):
        part = self.part()
        self.assertIsNotNone(part)
        row = next(line.split('\t') for line in part['text'].splitlines() if '一、营业收入' in line)
        self.assertEqual(row, ['一、营业收入', '', '49,691,932,907.10', '33,127,176,031.34'])
        self.assertEqual(part['pdf_table']['period_columns'], {'2':part['pdf_table']['period_caption']})
        self.assertEqual(part['pdf_table']['period_caption'].replace(' ', ''), '2026年1月1日至6月30日止期间')
        self.assertNotIn('column_bounds', part['pdf_table'])  # No fictitious physical rules.

    def test_actual_total_profit_is_not_relabelled_as_parent_attributable_profit(self):
        part = self.part(self.pages[1])
        rows = [line.split('\t') for line in part['text'].splitlines()]
        total = next(row for row in rows if row[0] == '五、净利润')
        parent = next(row for row in rows if row[0] == '归属于母公司股东的净利润')
        self.assertEqual(total[2], '23,887,522,068.03')
        self.assertEqual(parent[2], '23,343,231,403.68')

    def test_original_word_coordinates_and_strings_are_preserved(self):
        part = self.part()
        fields = ('text', 'x0', 'x1', 'top', 'bottom')
        words = {tuple(word[field] for field in fields) for word in self.pages[0]['words']}
        for cells in part['pdf_table']['word_cells'].values():
            for cell in cells:
                for word in cell:
                    self.assertIn(tuple(word[field] for field in fields), words)
        self.assertEqual(hashlib.sha256(BROKERAGE_FIXTURE.read_bytes()).hexdigest(), FIXTURE_SHA256)

    def test_duplicate_year_headers_are_ambiguous_not_resolved_by_order(self):
        page = copy.deepcopy(self.pages[0])
        for word in page['words']:
            if word['text'] == '2025':
                word['text'] = '2026'
        self.assertIsNone(self.part(page))

    def test_missing_period_caption_cannot_infer_half_year_from_report_name(self):
        page = copy.deepcopy(self.pages[0])
        page['words'] = [w for w in page['words'] if not 110 <= w['top'] <= 120]
        self.assertIsNone(self.part(page))

    def test_overlapping_numeric_words_are_not_merged_or_summed(self):
        page = copy.deepcopy(self.pages[0])
        page['words'].append(copy.deepcopy(next(w for w in page['words'] if w['text']=='49,691,932,907.10')))
        self.assertIsNone(self.part(page))

    def test_wrapped_parent_profit_prefix_is_not_lost(self):
        page = copy.deepcopy(self.pages[1])
        word = next(w for w in page['words'] if w['text']=='五、净利润')
        word['text'] = '净利润'
        prefix = dict(word, text='归属于母公司股东的', x1=word['x0']+90,
                      top=word['top']-16, bottom=word['bottom']-16)
        page['words'].append(prefix)
        part = self.part(page)
        self.assertIsNotNone(part)
        row = next(line.split('\t') for line in part['text'].splitlines() if '23,887,522,068.03' in line)
        self.assertEqual(row[0], '归属于母公司股东的 净利润')
