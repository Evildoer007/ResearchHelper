"""Versioned accounting guidance is not financial evidence or approval."""
import copy
import hashlib
import unicodedata

import pdfplumber
import unittest

from tests import ROOT
from tests.argument_review_fixture import financial_review_fixture
from tests.test_argument_support_workflow import assessed
from researchhelper import argument_support
from researchhelper.reports import calculation_notation, compose
from tests.financial_presentation_fixture import load_review_task
from tests.test_financial_value_reference import archived_financial_original
from researchhelper.argument_support import review_messages, review_request
from researchhelper.contracts import ContractError, canonical, fingerprint
from researchhelper.knowledge import RETAINED_VERSIONS, ResearchKnowledge, extraction_guidance
from researchhelper.planning import input_fingerprint
from researchhelper.reasoning import analysis_contract

PRIOR = {
    ('rh_k_cash_profit', 1): 'f650751afc1c63ca533fd94535bdb83db510ea0b935bef8ea57018f2f9f5425c',
    ('rh_k_net_margin', 1): '438ae50e5d0709f92f869544c5fcab82fd2b879a51d0f8d65c7f46acd1260e35',
    ('rh_k_cash_profit_ratio', 1): '89fc76c787afafd7824ca54040535bfe6602b9361c4f7e0ec03e7e442e9babf1',
    ('rh_k_net_margin', 2): 'dc2664bf3f0d28a7e1b43db4d11c32dda95be98f282e5e71de6571709dd23e22',
    ('rh_k_cash_profit_ratio', 2): '85cd4f3840ff6a39f2de40b3dd9c31ef5048ca0da0e8b34694178a307dc607b6',
}


class CashflowReasoningRevisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.review_task = load_review_task()
        cls.v3_package = archived_financial_original()[0]['task']['knowledge']

    def setUp(self):
        self.authority = ResearchKnowledge()
        self.package = self.authority.read('个股', '盈利质量及经营现金流与净利润',
            methods=('net_profit_margin_v1', 'operating_cash_profit_ratio_v1'))

    def test_all_published_prior_versions_are_byte_identical(self):
        for key, expected in PRIOR.items():
            with self.subTest(key=key):
                self.assertEqual(fingerprint(RETAINED_VERSIONS[key]), expected)
        self.authority.validate_package(self.v3_package)
        self.assertEqual(self.v3_package['index']['rh_k_cash_profit'], 2)

    def test_current_methods_resolve_one_coherent_dependency_revision(self):
        self.authority.validate_package(self.package)
        self.assertEqual(self.package['index']['rh_k_cash_profit'], 2)
        self.assertEqual(len(self.package['entries']), len(self.package['index']))
        for method, ident in (('net_profit_margin_v1','rh_k_net_margin'),
                              ('operating_cash_profit_ratio_v1','rh_k_cash_profit_ratio')):
            current = next(entry for entry in self.v3_package['entries'] if entry['id'] == ident)
            prior = copy.deepcopy(RETAINED_VERSIONS[(ident, 2)])
            self.assertEqual(current['version'], 3)
            self.assertEqual(self.authority.method_binding(self.v3_package, method)['knowledge_version'], 3)
            self.assertEqual(self.authority.method_binding(self.v3_package, method)['amount_units'],
                             ['元','万元','百万元'])
            for key in ('version','previous_version','revision_reason','dependencies'):
                prior.pop(key)
            compared = {key:value for key,value in current.items()
                        if key not in ('version','previous_version','revision_reason','dependencies')}
            self.assertEqual(compared, prior)
            self.assertEqual(current['dependencies'][0]['version'], 2)
            latest = self.authority.method_binding(self.package, method)
            self.assertEqual(latest['knowledge_version'], 4)
            self.assertEqual(latest['amount_units'], ['元','千元','万元','百万元','千万元','亿元'])
            self.assertEqual(RETAINED_VERSIONS[(ident, 4)]['dependencies'], current['dependencies'])

    def test_knowledge_tampering_is_rejected_not_auto_adopted(self):
        modified = copy.deepcopy(self.package)
        mechanism = next(item for item in modified['entries'] if item['id']=='rh_k_cash_profit')
        mechanism['reasoning_checks'].clear()
        with self.assertRaises(ContractError):
            self.authority.validate_package(modified)

    def test_source_reading_receives_locked_checks_but_not_facts(self):
        task = self.review_task
        self.assertEqual(input_fingerprint(task), task['input_hash'])
        before = canonical(task)
        guidance = extraction_guidance(task)
        mechanism = next(item for item in guidance['entries'] if item['id']=='rh_k_cash_profit')
        self.assertEqual(mechanism['version'], 2)
        self.assertEqual(mechanism['entry_hash'], fingerprint(RETAINED_VERSIONS[('rh_k_cash_profit', 2)]))
        self.assertFalse(guidance['financial_approval'])
        self.assertFalse(guidance['automatic_need_coverage'])
        self.assertEqual(canonical(task), before)
        self.assertNotIn('贵州茅台', canonical(guidance))
        self.assertNotIn('70,690', canonical(guidance))

    def test_independent_reviewer_receives_same_complete_locked_mechanism(self):
        task = self.review_task
        self.assertEqual(input_fingerprint(task), task['input_hash'])
        before = canonical(task)
        # A real retained proposal is required; an empty body must remain
        # invalid rather than weakening the review boundary for this test.
        proposal = copy.deepcopy(task['argument_support_reviews'][-1]['proposal'])
        request = review_request(task, proposal)
        self.assertEqual(request['knowledge'], task['knowledge']['entries'])
        mechanism = next(item for item in request['knowledge'] if item['id']=='rh_k_cash_profit')
        self.assertEqual(mechanism, RETAINED_VERSIONS[('rh_k_cash_profit', 2)])
        self.assertTrue(mechanism['reasoning_checks'])
        self.assertIn('reasoning_checks', canonical(review_messages(request)))
        self.assertEqual(canonical(task), before)

    def test_no_cashflow_knowledge_for_unrelated_etf_question(self):
        package = self.authority.read('ETF', '比较基金管理费率及跟踪指数')
        self.assertNotIn('rh_k_cash_profit',package['index'])
        self.assertNotIn('rh_k_net_margin',package['index'])
        self.assertNotIn('rh_k_cash_profit_ratio',package['index'])

    def test_analysis_contract_projects_exact_locked_checks_without_new_obligations(self):
        task = self.review_task
        self.assertEqual(input_fingerprint(task), task['input_hash'])
        before = canonical(task)
        contract = analysis_contract(task)
        guide = contract['client_writing']['knowledge_checks']
        self.assertFalse(guide['automatic_approval'])
        self.assertFalse(guide['automatic_scope_expansion'])
        self.assertEqual(set(contract['by_question']), {item['id'] for item in task['questions']})
        for item in guide['entries']:
            locked = RETAINED_VERSIONS[(item['id'],item['version'])]
            self.assertEqual(item['entry_hash'],fingerprint(locked))
            self.assertEqual(item['checks'],locked['reasoning_checks'])
        self.assertEqual(canonical(task),before)

    def test_legacy_analysis_does_not_silently_gain_new_knowledge_checks(self):
        # A version-locked compatibility control using the published entries.
        # No prior study, financial conclusions or approvals are imported.
        task = copy.deepcopy(archived_financial_original()[0]['task'])
        versions = [('rh_k_fact', 1), ('rh_k_cash_profit', 1), ('rh_k_net_margin', 2), ('rh_k_cash_profit_ratio', 2)]
        task['knowledge'] = dict(entries=[copy.deepcopy(RETAINED_VERSIONS[key]) for key in versions],
                                 index=dict(versions))
        self.authority.validate_package(task['knowledge'])
        task['input_hash'] = input_fingerprint(task)
        before = canonical(task)
        self.assertNotIn('knowledge_checks', analysis_contract(task)['client_writing'])
        self.assertEqual(canonical(task), before)

    def test_concept_references_do_not_claim_first_publication(self):
        entry = RETAINED_VERSIONS[('rh_k_cash_profit', 2)]
        for reference in [entry['source_reference']] + entry['additional_source_references']:
            self.assertIsNone(reference['publication_date'])
            self.assertTrue(reference['sections'])
            self.assertTrue(reference['url'].startswith('https://'))
        self.assertEqual(entry['knowledge_role'], 'general_principle')
        self.assertNotIn('implementation', entry)

    def test_math_layout_success_does_not_override_semantic_rejection(self):
        task, content = financial_review_fixture()
        self.assertEqual(task['status'], '已完成')
        formulas = [calculation_notation(row)[1] for row in content['calculations']]
        self.assertEqual(len(formulas), 2)
        # Offline Chromium print of the two registered formulas. The page includes
        # the digest of the original MathML so both operands and layout are bound.
        sample = ROOT / 'tests/fixtures/synthetic-cashflow-formulas.pdf'
        original_sha = hashlib.sha256(sample.read_bytes()).hexdigest()
        self.assertEqual(original_sha, '9c752bac7098c16fbf8a4563dbcc5242d5f9747eaa68ad17bad6ce3f5bdff05e')
        with pdfplumber.open(sample) as pdf:
            page, = pdf.pages
            words = page.extract_words()
        self.assertIn(fingerprint(formulas), [w['text'] for w in words])
        tokens = {}
        for w in words:
            tokens.setdefault(unicodedata.normalize('NFKC', w['text']), []).append(w)
        self.assertEqual(len(tokens['NP']), 2)
        self.assertEqual(len(tokens['100%']), 2)
        for numerator, denominator in ((tokens['NP'][0], tokens['R'][0]), (tokens['CFO'][0], tokens['NP'][1])):
            self.assertLess(numerator['bottom'], denominator['top'])
            self.assertLess(max(numerator['x0'], denominator['x0']), min(numerator['x1'], denominator['x1']))

        # Same finished synthetic financial task, three explicitly simulated
        # adverse findings. Its original answers and calculations stay frozen.
        task['argument_support_contract'] = argument_support.VERSION
        proposal = task['host_result']
        _, approved = assessed(task, proposal)
        task['argument_support_reviews'] = [argument_support.make_record(task, proposal, approved, actor='host')]
        self.assertTrue(approved['supported'])
        self.assertEqual(len(compose(task)['calculations']), 2)
        rejected = {'thesis:0.title', 'thesis:0.investment_meaning', 'thesis:0.limitation'}
        wire, result = assessed(task, proposal, rejected)
        findings = {r['target_id'] for r in wire['reviews'] if r['segments'][0]['verdict'] == 'insufficient'}
        self.assertEqual(findings, rejected)
        record = argument_support.make_record(task, proposal, result, actor='host')
        task['argument_support_reviews'] = [record]
        self.assertFalse(record['result']['supported'])
        before = fingerprint(task)
        with self.assertRaisesRegex(ContractError, '报告论点未通过当前依据的论证复核'):
            compose(task)
        self.assertEqual(fingerprint(task), before)
        self.assertEqual(hashlib.sha256(sample.read_bytes()).hexdigest(), original_sha)
