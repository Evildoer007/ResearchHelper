"""Check the assertions hidden behind outdated fixed catalog-size tests."""

import unittest

from researchhelper.contracts import METHOD_REGISTRY
from researchhelper.knowledge import ENTRIES, ResearchKnowledge
from tests import test_earnings_cash_methods_offline as earnings
from tests import test_knowledge_market_interfaces_offline as interfaces


def assert_publication_scope(test, entry):
    if entry['id'] == 'rh_k_mortgage_repricing':
        test.assertEqual(entry['version'], 2)
        test.assertEqual(entry['publication_date'], '2024-11-07')
        test.assertEqual(entry['source_reference']['publication_date'], '2024-11-07')
        test.assertIn('2024-09-29', entry['source_reference']['source_version'])
        test.assertIn('首发时间未经核对', entry['publication_date_status'])
        test.assertIn('2024-11-01', entry['temporal_scope'])
    else:
        test.assertIsNone(entry['publication_date'])
        test.assertIn('未知', entry['publication_date_status'])
        test.assertIn('不是历史当时规则', entry['temporal_scope'])


class CurrentCatalogBoundaryTests(unittest.TestCase):
    def test_every_published_domain_definition_has_source_conditions_and_verification(self):
        entries = [item for item in ENTRIES if 'knowledge_role' in item]
        self.assertTrue({'rh_k_bank_interest_metrics', 'rh_k_bank_rate_repricing', 'rh_k_index_change'}.
                        issubset({item['id'] for item in entries}))
        for item in entries:
            with self.subTest(entry=item['id']):
                assert_publication_scope(self, item)
                self.assertEqual(item['access'], 'public')
                self.assertTrue(item['source_reference']['sections'])
                self.assertTrue(item['source_reference']['url'].startswith('https://'))
                self.assertTrue(item['conditions'] and item['counterexample'] and item['verification_indicators'])
                self.assertTrue(item['dependencies'])

    def test_dated_mortgage_source_does_not_replace_the_archived_entry(self):
        knowledge = ResearchKnowledge()
        older = next(entry for entry in knowledge.catalog(5) if entry['id'] == 'rh_k_mortgage_repricing')
        current = next(entry for entry in knowledge.catalog() if entry['id'] == 'rh_k_mortgage_repricing')
        self.assertEqual(older['version'], 1)
        self.assertEqual(older['publication_date'], '2024-09-29')
        self.assertEqual(current['previous_version'], 1)
        self.assertEqual(current['source_reference']['sections'], ['第一条', '第三条', '第四条'])

    def test_registered_earnings_methods_keep_dependencies_and_fee_definition(self):
        knowledge = ResearchKnowledge()
        for method in earnings.METHODS:
            package = knowledge.read('个股', '公司研究', methods=[method])
            self.assertIn(METHOD_REGISTRY[method]['knowledge_id'], package['index'])
            self.assertIn('rh_k_cash_profit', package['index'])
            self.assertTrue(knowledge.method_binding(package, method))
        self.assertIn(METHOD_REGISTRY['management_custody_fee_comparison_v1']['knowledge_id'],
                      {item['id'] for item in knowledge.catalog()})

    def test_app_catalog_does_not_approve_supplier_permissions_or_task_evidence(self):
        fixture = interfaces.KnowledgeMarketInterfacesTests()
        fixture.setUp();self.addCleanup(fixture.doCleanups)
        bootstrap = fixture.fixture.request('/api/bootstrap')[0]
        guides = bootstrap['research_guides']
        methods = dict(guides['questions'])
        self.assertCountEqual([title for title, _ in guides['questions']], [
            '投资机会如何形成', '个股业绩与现金流', '个股估值与可比公司',
            'ETF跟踪、交易与持仓', '指数贡献与市场宽度', '行业景气、估值与轮动',
            '产业链盈利传导', '公告、政策与事件窗口', '宏观读数与政策传导', '跨市场比较与传导',
        ])
        self.assertIn('推翻判断的事实', methods['投资机会如何形成'])
        self.assertIn('同一份额类别', methods['ETF跟踪、交易与持仓'])
        self.assertIn('香港开市前的声明', methods['跨市场比较与传导'])
        self.assertIn('## 风险提示', guides['report'])
        self.assertIn('## 风险与适用范围', guides['workpaper'])
        ids = {item['id'] for item in bootstrap['knowledge']}
        self.assertEqual(ids, {item['id'] for item in ResearchKnowledge().catalog()})
        self.assertTrue({'rh_k_cash_profit', 'rh_k_rate_transmission', 'rh_k_index_structure',
                         'rh_k_etf_exposure', 'rh_k_index_change', 'rh_k_bank_rate_repricing'} <= ids)
        self.assertEqual(bootstrap['field_registry']['tinyshare.daily_basic']['permission'], '未验收')
        task = fixture.app_task()
        self.assertEqual(task['status'], '部分完成', task.get('error'))
        self.assertIn('rh_k_cash_profit', task['knowledge']['index'])
        self.assertNotIn('rh_k_rate_transmission', task['knowledge']['index'])
        self.assertEqual(task['ledger']['used']['model_calls'], 0)
        self.assertFalse(task['evidence'] or task['theses'])


if __name__ == '__main__':
    unittest.main()
