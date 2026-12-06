"""Literature counts are not fund shares; financial quantities stay bound."""
from unittest.mock import patch
import unittest

from tests import test_verbatim_evidence_segments as quote_fixture
from researchhelper.engine import ResearchAgent
from researchhelper.contracts import ContractError, fingerprint
from researchhelper.numeric_integrity import _statement_quantities,_segments
from researchhelper.planning import input_fingerprint
from researchhelper.reasoning import analysis_numeric_review


class DocumentExcerptCountTests(unittest.TestCase):
    def test_explicit_derived_document_nouns_are_not_financial_units(self):
        for text in ('两份摘录均给出基准','三份引文','两份实际读取的引用片段','两份中期报告'):
            self.assertEqual(_statement_quantities(text,dict(nonfinancial_count_grammar_version=2)),[])

    def test_financial_quantities_next_to_excerpts_and_ambiguous_fund_nouns_remain_bound(self):
        task=dict(nonfinancial_count_grammar_version=2)
        for text in ('持有两份基金','两份摘录基金','两份摘录 基金','买入100份ETF'):
            self.assertTrue(_statement_quantities(text,task))
        values=_statement_quantities('两份摘录记载费率0.15%，100份ETF价值500元。',task)
        self.assertEqual([v['unit'] for v in values],['%','份','元'])
        with self.assertRaises(ContractError):_segments([dict(text='两份摘录记载费率0.15%。')],{},task)

    def test_legacy_and_boolean_policies_keep_the_previous_excerpt_classification(self):
        for version in (None,0,1,True,False,3,2.0):
            task={} if version is None else dict(nonfinancial_count_grammar_version=version)
            self.assertTrue(_statement_quantities('两份摘录',task))

    def test_excerpt_count_cannot_reuse_a_quote_review_bound_to_an_earlier_policy(self):
        # Issue the synthetic source and semantic review under the earlier input policy.
        create = ResearchAgent.create
        def create_legacy(agent, *args, **kwargs):
            task = create(agent, *args, **kwargs)
            task['nonfinancial_count_grammar_version'] = 1
            task['input_hash'] = input_fingerprint(task)
            return task

        fixture = quote_fixture.VerbatimEvidenceSegmentTests()
        self.addCleanup(fixture.doCleanups)
        with patch.object(ResearchAgent, 'create', create_legacy):
            fixture.setUp()
        old = fixture.task
        ref = fixture.evidence['id']
        plain = dict(text='两份摘录中载明：')
        segments = [plain, dict(quote_ref=ref)]
        def proposal(parts):
            return dict(answers={'q1':dict(refs=[ref], numeric_segments={'answer':parts})}, theses=[])

        before = fingerprint(old)
        self.assertTrue(analysis_numeric_review(old, proposal(segments[1:]))['accepted'])
        self.assertEqual(analysis_numeric_review(old, proposal(segments))['question_failures'][0]['code'],
                         'unbound_numeric_prose')
        task = dict(old, nonfinancial_count_grammar_version=2)
        task['input_hash'] = input_fingerprint(task)
        self.assertTrue(analysis_numeric_review(task, proposal([plain]))['accepted'])
        result = analysis_numeric_review(task, proposal(segments))
        self.assertFalse(result['accepted'])
        self.assertEqual(result['question_failures'][0]['code'], 'numeric_or_reference_binding_rejected')
        self.assertFalse(result['approval'])
        self.assertNotEqual(task['input_hash'], old['input_hash'])
        self.assertEqual(fingerprint(old), before)
