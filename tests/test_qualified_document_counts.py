"""Qualified report counts are not fund shares; financial quantities stay bound."""
import tempfile
import unittest

from tests import ROOT
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, fingerprint
from researchhelper.engine import ResearchAgent
from researchhelper.numeric_integrity import _quantities, _statement_quantities, _segments, _legacy_bindings
from researchhelper.planning import input_fingerprint
from researchhelper.reasoning import analysis_numeric_review



class QualifiedDocumentCountTests(unittest.TestCase):
    def setUp(self):
        self.task = dict(nonfinancial_count_grammar_version=1)

    def test_explicit_qualified_document_nouns_are_not_financial_units(self):
        for text in ('两份最近可得正式报告','三份最新披露的年度报告','两份完整招股说明书',
                     '两份2026年中期报告','两份原始接口响应','三份已核验的原件'):
            with self.subTest(text=text):
                self.assertEqual(_statement_quantities(text,self.task),[])

    def test_bare_fund_shares_and_ambiguous_nouns_remain_quantities(self):
        for text in ('持有两份基金份额','买入100份ETF','两份最新净值','两份最近可得基金',
                     '100份正式报告基金','100份已核验文件股票'):
            with self.subTest(text=text):
                self.assertTrue(any(q['unit']=='份' for q in _statement_quantities(text,self.task)))

    def test_document_counts_do_not_hide_nearby_fees_money_or_shares(self):
        text='两份最近可得正式报告披露费率0.15%，买入100份基金需500元。'
        values=_statement_quantities(text,self.task)
        self.assertEqual([q['unit'] for q in values],['%','份','元'])
        self.assertEqual([str(q['value']) for q in values],['0.15','100','500'])

    def test_text_segments_and_legacy_prose_use_the_same_grammar(self):
        text='本次核对的两份最近可得正式报告均为中期报告。'
        self.assertEqual(_segments([dict(text=text)],{},self.task),(text,[]))
        self.assertEqual(_legacy_bindings(text,{},self.task),[])
        with self.assertRaises(ContractError):
            _segments([dict(text='两份正式报告披露费率0.15%。')],{},self.task)
        with self.assertRaises(ContractError):
            _segments([dict(text='费率0.15'),dict(text='%')],{},self.task)

    def test_old_policy_and_boolean_value_do_not_change_classification(self):
        text='两份最近可得正式报告'
        self.assertEqual(_statement_quantities(text,{}),_quantities(text))
        self.assertTrue(_quantities(text))
        self.assertEqual(_statement_quantities(text,dict(nonfinancial_count_grammar_version=True)),_quantities(text))


class QualifiedDocumentReviewTests(unittest.TestCase):
    def test_same_synthetic_proposal_changes_only_its_count_classification(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = ResearchAgent(ResearchArchive(directory), ROOT, offline=True, require_argument_support=True)
            try:
                old = agent.create('核对合成材料中的报告份数。', questions=[
                    dict(id='q1', kind='fact', question='核对披露材料的份数。')])
            finally:
                agent.close_runtime()
        old['synthetic'] = True
        old.pop('nonfinancial_count_grammar_version')
        old.pop('numeric_lookup_isolation_version')
        old['input_hash'] = input_fingerprint(old)
        text = '本次核对了两份最近可得正式报告。'
        proposal = dict(answers={'q1':dict(numeric_segments={'answer':[dict(text=text)]})}, theses=[])
        before = fingerprint([old, proposal])
        old_review = analysis_numeric_review(old, proposal)
        self.assertFalse(old_review['accepted'])
        self.assertEqual(old_review['question_failures'][0]['code'], 'unbound_numeric_prose')

        task = dict(old, nonfinancial_count_grammar_version=1, numeric_lookup_isolation_version=1)
        task['input_hash'] = input_fingerprint(task)
        new_review = analysis_numeric_review(task, proposal)
        self.assertTrue(new_review['accepted'], new_review)
        self.assertFalse(new_review['approval'])
        self.assertNotEqual(old['input_hash'],task['input_hash'])
        self.assertEqual(fingerprint([old, proposal]), before)
