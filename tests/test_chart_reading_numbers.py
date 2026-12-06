"""Static exports share the browser's reading rules, not its former rounding errors."""
from copy import deepcopy
from io import BytesIO
import gzip,json,os
from pathlib import Path
import unittest
from pypdf import PdfReader
from researchhelper.publication_graphics import chart_pdf,reading_number

ROOT=Path(__file__).resolve().parents[1]

class ChartReadingNumbersTests(unittest.TestCase):
    def test_shared_independent_vectors(self):
        rows=json.loads((ROOT/'tests/fixtures/chart-reading-numbers.json').read_text())
        for row in rows:
            with self.subTest(value=row['value'],digits=row['digits']):
                self.assertEqual(reading_number(row['value'],row['digits']),row['expected'])

    def test_actual_static_chart_uses_half_up_and_preserves_the_original(self):
        spec=dict(auto_visual=dict(scheme='lollipop',data=dict(labels=['验收值'],values=[1.125],unit='元',numberDigits=2)))
        before=deepcopy(spec)
        pdf=PdfReader(BytesIO(chart_pdf(spec)));text=''.join(''.join(page.extract_text().split()) for page in pdf.pages)
        self.assertIn('1.13元',text);self.assertNotIn('1.12元',text)
        self.assertEqual(spec,before)

    def test_nonzero_static_label_and_real_zero_remain_distinct(self):
        spec=dict(auto_visual=dict(scheme='lollipop',data=dict(labels=['负值','零'],values=[-1e-9,0],unit='%',numberDigits=6)))
        before=deepcopy(spec)
        text=''.join(''.join(page.extract_text().split()) for page in PdfReader(BytesIO(chart_pdf(spec))).pages)
        self.assertIn('-1e-9%',text);self.assertIn('0%',text);self.assertNotIn('-0%',text)
        self.assertEqual(spec,before)

    def test_existing_scaled_unit_does_not_modify_a_frozen_amount(self):
        spec=dict(auto_visual=dict(scheme='lollipop',data=dict(labels=['营业收入'],values=[276916580],unit='千元')))
        before=deepcopy(spec)
        text=''.join(''.join(page.extract_text().split()) for page in PdfReader(BytesIO(chart_pdf(spec))).pages)
        self.assertIn('千元',text);self.assertIn('276.92',text);self.assertEqual(spec,before)

    def test_draft_reflow_exposes_reader_identity_without_changing_content(self):
        from lxml import html
        from researchhelper.report_designer import design
        from researchhelper.reports import READER_VERSION
        fixture=ROOT/'tests/fixtures/report-compaction.json.gz'
        content=json.loads(gzip.decompress(fixture.read_bytes()))
        before=deepcopy(content);resources=Path(os.environ.get('RESEARCHHELPER_TEST_RESOURCES',ROOT))
        for profile in ['standard','detailed']:
            with self.subTest(profile=profile):
                page=design(content,resources,profile=profile)['html']
                self.assertEqual(html.document_fromstring(page).get('data-reader-version'),READER_VERSION)
                self.assertEqual(content,before)
