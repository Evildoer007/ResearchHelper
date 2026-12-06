"""Replay retained official HTML and test the resulting frozen policy report."""
import base64
import copy
import gzip
import hashlib
from html.parser import HTMLParser
import json
import tempfile
import unittest
from unittest.mock import patch

from core.session import Session
from tests import ROOT
from tests.test_argument_support_workflow import assessed
from researchhelper.evidence import EvidenceCollector, current_original_reference
from researchhelper.official_sources import release_choices
from researchhelper.reports import report_heading
from researchhelper.visual import render, statement_paragraphs


SOURCE = ROOT / 'tests/fixtures/retained-fomc-december-2025.json.gz'
DATE = '2025-12-10'
PAGE = f'https://www.federalreserve.gov/newsevents/pressreleases/monetary{DATE.replace("-", "")}a.htm'
EXPECTED_HASHES = {
    'catalogue': '3522a163a606d3f6627257bc62f2d51adb2819557806f8b6981936a16200a321',
    'statement': 'e2f4f92426601e6a6cbe08353443b495a32379094635d165914476506dad52fd',
}
DECISION = 'fed_decision'
REPEATED = 'fed_decision_reused'


def freeze_policy_report(project, archived):
    bodies = {key: base64.b64decode(value, validate=True) for key, value in json.loads(gzip.decompress(archived)).items()}
    assert {key: hashlib.sha256(body).hexdigest() for key, body in bodies.items()} == EXPECTED_HASHES
    session = Session(project)
    try:
        task = session.create('核对美联储公开声明中政策理由、经济描述、利率决定、后续判断与表决文字。仅整理原文已经刊载的内容。',
                              entry='混合', questions=[dict(id='q1', question='原文披露了哪些重点？', kind='fact')])
        collector = EvidenceCollector(offline=False)

        def retained(_task, url, _started, _timeout, event, **_kwargs):
            event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
            if url == PAGE:
                return bodies['statement']
            assert url == 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm'
            return bodies['catalogue']

        with patch('socket.socket.connect', side_effect=AssertionError('No real network')), \
                patch('researchhelper.source_transport.official_html', side_effect=retained):
            catalogue = collector.external(task,'official','release_catalog',dict(channel='fed_fomc',page='0'),{})
            task['source_records'].append(catalogue)
            selected = next(row for row in release_choices(task) if row['title'] == f'FOMC声明 {DATE}')
            original = collector.external(task,'official','release_original',
                                          {key:selected[key] for key in ('catalog_id','release_id')},{})
            task['source_records'].append(original)
            parts = original['snapshot']['parts']
            day = next(part for part in parts if part['text'] == 'December 10, 2025')
            passages = {
                'fed_activity': 'Available indicators', 'fed_objective': 'The Committee seeks',
                DECISION: 'In support of its goals', 'fed_stance': 'In assessing',
                'fed_votes': 'Voting for the monetary', REPEATED: 'In support of its goals',
            }
            specs = []
            for ident, marker in passages.items():
                part = next(part for part in parts if part['text'].startswith(marker))
                specs.append(dict(id=ident, artifact_id=original['id'], object='美联储', text=part['text'],
                    period=DATE, nature='已实现事实', unit='不适用', published_at=None, question_ids=['q1'],
                    record_locator=dict(part=part['locator'], period_part=day['locator'], period_quote=day['text']),
                    availability=current_original_reference(task, original),
                    publication=dict(at=None, basis_ref=None, precision='未知', timezone='未知', certainty='未知',
                                     basis='仅核对留存原文版本'),
                    review=dict(question_ids=['q1'], allowed_natures=['已实现事实'], conditions=['核对原文'],
                                reason='留存的官方声明适用于文字核对', temporal_use='current_version')))
            refs = list(passages)
            segments = [{'text':'政策声明包括以下内容。'}, *({'quote_ref': ref} for ref in refs[:-1]),
                        {'text':'再次引用政策决定。'}, {'quote_ref':REPEATED}]
            answers = {'q1':dict(refs=refs, calculation_refs=[], numeric_segments={'answer':segments})}
            session.archive.save(task)
            checkpoint = session.run(task['id'], answers=answers, evidence_specs=specs, defer_delivery=True)
            assert {row['id'] for row in checkpoint['evidence']} == set(refs), checkpoint.get('rejected_evidence')
            verdict, _ = assessed(checkpoint, dict(answers=answers, theses=[]))
            session.review_arguments(task['id'], verdict)
            delivered = session.deliver(task['id'])
        assert delivered['questions'][0]['status'] == '已回答', delivered.get('gaps')
        assert delivered['ledger']['used']['model_calls'] == 0
        return session.archive.report(task['id'], delivered['version'])['content']
    finally:
        session.agent.close_runtime()


class PaperMarkup(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.main = False
        self.links = []
        self.text = []
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        if tag == 'main':
            self.main = True
        if self.main and tag == 'a':
            self.links.append(dict(attrs))

    def handle_endtag(self, tag):
        if tag == 'main':
            self.main = False

    def handle_data(self, value):
        if self.main:
            self.text.append(value)


class PolicyReportPolishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = SOURCE.read_bytes()
        with tempfile.TemporaryDirectory(prefix='rh-retained-fomc-') as project:
            cls.frozen = json.dumps(freeze_policy_report(project, cls.original), ensure_ascii=False)

    def setUp(self):
        self.content = json.loads(self.frozen)
        self.fallback_title = report_heading(dict(self.content, evidence=[]))
        self.question = self.content['questions'][0]

    def tearDown(self):
        self.assertEqual(SOURCE.read_bytes(), self.original)

    def test_heading_uses_the_single_adopted_official_document_not_the_entry_name(self):
        title = report_heading(self.content)
        self.assertIn('FOMC', title)
        self.assertIn(DATE, title)
        self.assertNotEqual(title, self.fallback_title)

    def test_explicit_short_user_title_remains_authoritative(self):
        self.content['title'] = '用户指定标题'
        self.assertEqual(report_heading(self.content), '用户指定标题')

    def test_unknown_or_mixed_source_cannot_supply_an_official_heading(self):
        self.content['evidence'][0]['source'] = 'unknown'
        self.assertEqual(report_heading(self.content), self.fallback_title)

    def test_first_literal_quote_is_source_linked_and_not_rewritten(self):
        markup = ''.join(statement_paragraphs(self.question, 'answer', self.content))
        links = PaperMarkup('<main>' + markup + '</main>').links
        quoted = [link for link in links if link.get('class') == 'source-quotation']
        self.assertEqual(len(quoted), 5)
        self.assertTrue(all(link['href'].startswith('#ev-') for link in quoted))
        self.assertTrue(all(link['aria-haspopup'] == 'dialog' for link in quoted))

    def test_exact_same_carrier_is_cited_again_without_reprinting_the_paragraph(self):
        markup = ''.join(statement_paragraphs(self.question, 'answer', self.content))
        paper = PaperMarkup('<main>' + markup + '</main>')
        self.assertEqual(sum(link.get('class') == 'source-quotation-repeat' for link in paper.links), 1)
        policy = next(item['text'] for item in self.content['evidence'] if item['id'] == DECISION)
        self.assertEqual(''.join(paper.text).count(policy), 1)
        self.assertEqual(self.question['answer'].count(policy), 2)

    def test_different_carriers_with_same_words_are_not_collapsed(self):
        duplicate = next(item for item in self.content['evidence'] if item['id'] == REPEATED)
        duplicate['artifact_id'] = 'a_different_carrier'
        markup = ''.join(statement_paragraphs(self.question, 'answer', self.content))
        links = PaperMarkup('<main>' + markup + '</main>').links
        self.assertEqual(sum(link.get('class') == 'source-quotation-repeat' for link in links), 0)

    def test_unbound_or_legacy_text_is_not_subject_to_quote_presentation(self):
        self.content.pop('verbatim_evidence_segments_version')
        markup = ''.join(statement_paragraphs(self.question, 'answer', self.content))
        self.assertNotIn('source-quotation', markup)

    def test_full_report_groups_one_carrier_and_uses_the_actual_publisher(self):
        original = copy.deepcopy(self.content)
        page = render(self.content, ROOT)
        self.assertEqual(self.content, original)
        paper = PaperMarkup(page)
        body = ''.join(paper.text)
        self.assertIn('来源：美联储', body)
        self.assertNotIn('来源：official', body)
        self.assertEqual(sum(link.get('href') == '#references-q1-source-1' for link in paper.links), 1)
        self.assertTrue('同一原始载体' in page)
        self.assertTrue(self.question['answer'] in self.content['questions'][0]['answer'])

    def test_publisher_label_does_not_trust_hostname_substrings(self):
        from researchhelper.reports import source_publisher_label
        item = copy.deepcopy(self.content['evidence'][0])
        item['artifact']['snapshot']['official_origin']['url'] = 'https://www.federalreserve.gov.evil.invalid/test'
        self.assertEqual(source_publisher_label(item), '官方原文')
        self.assertEqual(source_publisher_label(dict(source='ifind')), 'iFinD')

    def test_frozen_report_hash_stays_identical_after_presentation(self):
        before = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
        render(self.content, ROOT)
        self.assertEqual(hashlib.sha256(SOURCE.read_bytes()).hexdigest(), before)

    def test_unbound_artifact_or_noncanonical_url_cannot_supply_a_heading(self):
        for key, value in (('artifact_id', 'foreign_original'), ('snapshot_hash', 'changed')):
            content = copy.deepcopy(self.content)
            content['evidence'][0][key] = value
            self.assertEqual(report_heading(content), self.fallback_title)
        for url in (PAGE.replace('www.federalreserve.gov','www.federalreserve.gov.evil.invalid'), PAGE+'?token=untrusted'):
            content = copy.deepcopy(self.content)
            content['evidence'][0]['artifact']['snapshot']['official_origin']['url'] = url
            self.assertEqual(report_heading(content), self.fallback_title)

    def test_altered_directory_title_with_a_canonical_url_cannot_supply_heading(self):
        for item in self.content['evidence']:
            item['artifact']['snapshot']['official_origin']['title'] = '其他会议决议'
        self.assertEqual(report_heading(self.content), self.fallback_title)

    def test_unique_words_and_numbers_are_preserved_exactly(self):
        bindings = self.question['numeric_integrity']['fields']['answer']['bindings']
        repeated = next(item for item in bindings if item['ref'] == REPEATED)
        start, end = repeated['span']
        expected = self.question['answer'][:start] + '原文' + self.question['answer'][end:]
        markup = ''.join(statement_paragraphs(self.question, 'answer', self.content))
        self.assertEqual(''.join(PaperMarkup('<main>' + markup + '</main>').text), expected)

    def test_changed_text_hash_or_source_location_does_not_remove_a_passage(self):
        self.question['numeric_integrity']['fields']['answer']['text_hash'] = 'changed'
        markup = ''.join(statement_paragraphs(self.question, 'answer', self.content))
        self.assertNotIn('source-quotation', markup)
        self.assertEqual(''.join(PaperMarkup('<main>' + markup + '</main>').text), self.question['answer'])
        self.content = json.loads(self.frozen)
        duplicate = next(item for item in self.content['evidence'] if item['id'] == REPEATED)
        duplicate['record_locator']['part'] = 'another_location'
        markup = ''.join(statement_paragraphs(self.content['questions'][0], 'answer', self.content))
        self.assertNotIn('source-quotation-repeat', markup)
