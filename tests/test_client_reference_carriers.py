"""Frozen report links and clean client limits, exercised without provider calls."""
import copy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from lxml import html

from tests import ROOT
from tests.financial_presentation_fixture import load_content
from tests.fundamental_reasoning_chain_fixture import prepare_chain
from researchhelper.archive import ResearchArchive
from researchhelper.engine import ResearchAgent
from researchhelper.reports import render


class ClientReferenceCarrierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = load_content()

    def setUp(self):
        self.content = copy.deepcopy(self.original)

    def test_same_carrier_citations_all_remain_in_linked_record(self):
        tree = html.fromstring(render(self.content, ROOT))
        groups = tree.xpath('//main//a[contains(@href, "-source-")]/@href')
        self.assertTrue(groups, '同一载体的多条引用在主文聚合')
        by_id = {item['id']: item for item in self.content['evidence']}
        grouped = []
        for link in groups:
            record = tree.get_element_by_id(link[1:])
            refs = record.xpath('.//a[starts-with(@href, "#ev-")]/@href')
            grouped.append(refs)
            carrier_ids = {(by_id[ref[4:]]['artifact']['id'], by_id[ref[4:]]['snapshot_hash']) for ref in refs}
            self.assertEqual(len(carrier_ids), 1)
            self.assertEqual(len(refs), len(set(refs)))
        self.assertTrue(any(len(refs) > 1 for refs in grouped))
        for ref in {ref for refs in grouped if len(refs) > 1 for ref in refs}:
            self.assertFalse(tree.xpath('//main//a[@href=$ref][starts-with(normalize-space(.), "证据")]', ref=ref))
        for item in self.content['evidence']:
            target = 'ev-' + item['id']
            self.assertEqual(len(tree.xpath('//*[@id=$target]', target=target)), 1)
            self.assertTrue(tree.xpath('//a[@href=$ref]', ref='#' + target))

    def test_client_limits_keep_each_pending_question_not_raw_dispatch_logs(self):
        with TemporaryDirectory(prefix='rh-client-limits-') as folder, patch(
                'socket.socket.connect', side_effect=AssertionError('Offline report fixture')):
            agent = ResearchAgent(ResearchArchive(folder), ROOT, offline=True)
            try:
                task, proposal = prepare_chain(agent, omit='overdue')
                final = agent.start(task['id'], proposal)
                self.assertEqual(final['status'], '部分完成')
                report = agent.archive.report(final['id'], final['version'])
            finally:
                agent.close_runtime()
        tree = html.fromstring(report['html'])
        main, = tree.xpath('//main')
        client = main.text_content()
        self.assertIn('不能替代完整投资判断', client)
        self.assertIn('研究限制', client)
        self.assertNotIn('dr_filing_', client)
        link, = main.xpath('.//a[@href="#research-run-diagnostics"]/@href')
        record = tree.get_element_by_id(link[1:]).text_content()
        pending = [q for q in report['content']['questions'] if q['status'] != '已回答']
        self.assertEqual({q['kind'] for q in pending}, {'mechanism', 'investment'})
        for question in pending:
            self.assertIn(question['question'], record)
        self.assertTrue(report['content']['limitations'])
        for message in report['content']['limitations']:
            self.assertIn(message, record)

    def test_no_accordion_or_frozen_content_mutation(self):
        paper = render(self.content, ROOT)
        self.assertFalse(html.fromstring(paper).xpath('//details'))
        self.assertEqual(self.content, self.original)
        self.assertEqual(load_content(), self.original)

    def test_actual_observation_and_calculation_ids_unchanged(self):
        tree = html.fromstring(render(self.content, ROOT))
        self.assertTrue(self.content['calculations'])
        self.assertTrue(self.content['evidence'])
        for item in self.content['calculations']:
            self.assertTrue(tree.xpath('//*[@id=$target]', target=item['id']))
        for item in self.content['evidence']:
            self.assertTrue(tree.xpath('//*[@id=$target]', target='ev-' + item['id']))


if __name__=='__main__':unittest.main()
