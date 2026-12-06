"""Offline ETF report checks with retained official NAV and dated close data.

Uses the retained official NAV and the existing synthetic close fixture. Both
inputs must pass their real codecs and validators before calculation/report.
"""
import copy
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lxml import html

try:
    from . import test_sse_etf_price_context as fixtures
except ImportError:
    import test_sse_etf_price_context as fixtures

from researchhelper.archive import ResearchArchive
from researchhelper.draft_sources import stated_window_requests
from researchhelper.engine import ResearchAgent
from researchhelper.contracts import METHOD_REGISTRY
from researchhelper.output_schema import (original_span_output_schema,structured_json_completion,
    ORIGINAL_SPAN_PROTOCOL)
from researchhelper.reasoning import extractable_source_views
from researchhelper.source_reader import read,binding,validate_read_specs
from researchhelper.evidence import EvidenceCollector, extract_material, material_record
from researchhelper.report_designer import render_html
from researchhelper import argument_support
from tests.market_observation_fixtures import ETF_CLOSES, append_simulated_ifind_response, read_captures

ROOT=Path(__file__).resolve().parents[1]
METHOD='etf_daily_nav_premium_v1'


class SSENavDeliveryChainTests(unittest.TestCase):
    def setUp(self):
        self.control=fixtures.SSEETFPcfPriceContextTests()
        self.control.setUp();self.addCleanup(self.control.doCleanups)
        folder=tempfile.TemporaryDirectory(prefix='rh-nav-chain-');self.addCleanup(folder.cleanup)
        self.resources=Path(os.environ.get('RESEARCHHELPER_SSE_ETF_RESOURCES',str(ROOT)))
        self.archive=ResearchArchive(folder.name)
        self.agent=ResearchAgent(self.archive,self.resources,offline=True,require_argument_support=True)
        self.addCleanup(self.agent.close_runtime)
        self.task=copy.deepcopy(self.control.task);self.task['revision']=0
        self.agent._adopt_method_knowledge(self.task)
        self.archive.save(self.task)

    def selections(self):
        task=self.task;views=extractable_source_views(task)
        schema=original_span_output_schema(task,views)
        wire=fixtures.literal(schema);wire['selections']=[]
        for kind in ('unit_nav','close'):
            source=self.control.nav if kind=='unit_nav' else self.control.price
            ref='source_'+str(next(i for i,v in enumerate(views,1) if v['id']==source['id']))
            options=[v for v in schema['properties']['selections']['items']['anyOf']
                if v['properties']['source_ref']['enum']==[ref]]
            variant=next((v for v in options if v['properties'].get('additional_contexts',{})
                .get('items',{}).get('anyOf')),options[0])
            item=fixtures.literal(variant)
            shape=variant['properties']['selection']['properties']['evidence_specs']['items']['anyOf'][0]
            chosen=fixtures.literal(shape)
            chosen['api_cell_selections']=[shape['properties']['api_cell_selections']['items']['enum'][0]]
            if 'question_ids' in chosen:chosen['question_ids']=['q1']
            review=chosen['review']
            if 'question_ids' in review:review['question_ids']=['q1']
            if 'allowed_natures' in review:review['allowed_natures']=['已实现事实']
            if 'conditions' in review:review['conditions']=['仅本次同日原值比较，不证明历史可得、实时套利或投资收益。']
            if 'reason' in review:review['reason']='离线显式选择控制，依次核验原值、时点与金融口径。'
            item['selection']['evidence_specs']=[chosen]
            if kind=='close':
                item['additional_contexts']=[fixtures.literal(
                    variant['properties']['additional_contexts']['items']['anyOf'][0])]
            wire['selections'].append(item)
        return json.loads(structured_json_completion(json.dumps(wire),schema,
            protocol=ORIGINAL_SPAN_PROTOCOL,context=(task,views)))['evidence_specs']

    def proposal(self):
        specs=self.selections()
        nav,price=(next(x for x in specs if x['artifact_id']==source['id'])
            for source in (self.control.nav,self.control.price))
        return dict(evidence=[],evidence_specs=specs,data_requests=[],
            calculations=[dict(id='daily_nav_check',method=METHOD,
                inputs=dict(nav=nav['id'],price=price['id']),question_ids=['q1'],assumptions={},
                parameters=dict(METHOD_REGISTRY[METHOD]['parameters'],valuation_date='2026-10-21'))],
            answers=dict(q1=dict(numeric_segments=dict(answer=[
                dict(text='离线受控样例的同日单位净值为'),
                dict(source='evidence',ref=nav['id'],path='value',format='signed',digits=4),
                dict(text='元，示例收盘价为'),
                dict(source='evidence',ref=price['id'],path='value',format='signed',digits=4),
                dict(text='元。二者比较不证明可实现套利或投资收益。')]),
                refs=[nav['id'],price['id']],calculation_refs=['daily_nav_check'])),
            theses=[],judgment_reviews=[])

    def reading_bundle(self,artifact_ids=None):
        payload='离线读取控制原件，不提供金融判断。'.encode()
        material=material_record(self.task,extract_material('reading-control.txt',payload),payload)
        self.task['materials'].append(material)
        self.archive.save(self.task)
        request=dict(artifact_id=material['id'],snapshot_hash=material.get('snapshot_hash',material['hash']),queries=['离线读取'],parts=[],
            reason='核对实际读取来源，不批准金融事实。',question_ids=['q1'])
        return read(self.task,[request],binding(self.task),artifact_ids=artifact_ids)

    def test_selected_api_cells_reach_checkpoint_calculation_save_and_export(self):
        proposal=self.proposal()
        bundle=self.reading_bundle()
        validate_read_specs(self.task,proposal['evidence_specs'],bundle)
        result=self.agent.start(self.task['id'],proposal,defer_delivery=True)
        self.assertTrue(result.get('host_checkpoint'),result['gaps'])
        self.assertEqual(len(result['evidence']),2,result['gaps'])
        self.assertEqual(len(result['calculations']),1,result['gaps'])
        calculation=result['calculations'][0]
        expected=(Decimal('4.18')/Decimal('4.1856')-1)*100
        self.assertLess(abs(Decimal(str(calculation['output']['value']))-expected),Decimal('0.0000000001'))
        request=self.agent.argument_review_inputs(self.task['id'])['request']
        refs=['evidence:'+x['id'] for x in result['evidence']]+['calculation:'+calculation['id']]
        review=dict(version=argument_support.VERSION,review_hash=request['review_hash'],
            questions=[dict(question_id='q1',status='answered',missing_evidence=[],reason='仅验证离线受控链路。')],
            reviews=[dict(target_id=t['id'],segments=[dict(text=t['text'],verdict='supported',
                basis_refs=refs,explanation='仅验证同日原值与计算，不批准套利或收益判断。')]) for t in request['targets']])
        self.agent.submit_argument_review(self.task['id'],review)
        done=self.agent.start(self.task['id'])
        self.assertEqual(done['status'],'已完成',done['gaps'])
        report=self.agent.export(done['id'])
        self.assertEqual(len(report['content']['calculations']),1)
        self.assertNotIn('<details',report['html'])
        from lxml import html as dom
        tree=dom.document_fromstring(report['html'])
        document=json.loads(tree.get_element_by_id('rh-publication-document').text)
        figures=[row['spec'] for row in document['blocks'] if row['kind']=='chart']
        self.assertEqual(figures,[])
        reading, = tree.xpath('//main//figure[@data-presentation="inline"]//p[@class="measured-reading"]')
        self.assertEqual(len(reading.xpath('.//span[@data-observation-id]')),2)
        self.assertEqual(set(reading.xpath('.//span/@data-observation-id')),set(report['content']['calculations'][0]['input_refs']))
        self.assertNotIn('元元',tree.find('.//main').text_content())
        self.assertEqual(done['ledger']['used']['model_calls'],0)
        reopened=ResearchAgent(self.archive,self.resources,offline=True,require_argument_support=True)
        try:self.assertEqual(reopened.export(done['id']),report)
        finally:reopened.close_runtime()
        destination=os.environ.get('RESEARCHHELPER_NAV_CHAIN_EXPORT')
        if destination:
            Path(destination).write_text(report['html'],encoding='utf-8')
            Path(destination).with_suffix('.json').write_text(json.dumps(report['content'],ensure_ascii=False),encoding='utf-8')


class NamedETFDayReadoutTests(unittest.TestCase):
    def setUp(self):
        guard = patch('socket.socket.connect', side_effect=AssertionError('No provider calls'))
        guard.start()
        self.addCleanup(guard.stop)
        folder = tempfile.TemporaryDirectory(prefix='rh-named-etf-day-')
        self.addCleanup(folder.cleanup)
        self.agent = ResearchAgent(ResearchArchive(folder.name), ROOT, offline=True, draft_first=True,
                                   require_argument_support=True)
        self.addCleanup(self.agent.close_runtime)

    def run_retained(self, question):
        task = self.agent.create('本轮不联网。' + question, entry='ETF', research_mode='current')
        capture = read_captures(ETF_CLOSES.read_bytes(), grouped=False)
        price = append_simulated_ifind_response(task, 'cmd_history_quotation', capture['parameters'], capture['snapshot'])
        price.update(question_ids=['q1'], data_need_ids=['retained_close'])
        collector = EvidenceCollector(offline=False)
        collector.original_keeper = self.agent.archive.retain_original

        def retained_nav(task, code, started, timeout, event, **kwargs):
            self.assertEqual(code, '510300.SH')
            event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
            return (ROOT / 'tests/fixtures/sse-510300-pcf-20261021.json').read_bytes()

        with patch('researchhelper.source_transport.official_etf', side_effect=retained_nav):
            nav = collector.external(task, 'official', 'etf_pcf', {'ts_code': '510300.SH'}, {})
        task['source_records'].append(dict(nav, question_ids=['q1'], data_need_ids=['retained_nav']))
        saved = self.agent.archive.save(task)
        result = self.agent.start(task['id'])
        self.assertTrue(result.get('delivery'), result.get('error'))
        self.assertEqual(result['source_records'], saved['source_records'])
        self.assertEqual(result['ledger']['used']['model_calls'], 0)
        self.assertEqual(result['ledger']['used']['data_requests'], 2)
        return result, self.agent.archive.report(task['id'], 1)['content']

    def test_named_sources_keep_the_single_requested_date(self):
        question = '核对2026年10月21日510300.SH的iFinD收盘价和上交所申赎清单的官方单位净值。'
        task = self.agent.create(question, entry='ETF', research_mode='current')
        self.assertEqual([(row['source'], row['operation'], row['parameters'].get('startdate'))
                          for row in stated_window_requests(task)],
                         [('ifind', 'cmd_history_quotation', '2026-10-21'), ('official', 'etf_pcf', None)])
        result, _ = self.run_retained(question)
        report = result['draft_report']
        self.assertEqual([(row['period'], row['raw_value']) for row in report['facts']],
                         [('2026-10-21', 4.185), ('2026-10-21', '4.1856')])
        self.assertFalse(report['calculations'])
        self.assertNotIn('9-22', report['conclusion'])

    def test_same_day_rate_links_both_originals_and_does_not_fill_another_day(self):
        question = ('分别核对2026年10月21日和2026年10月22日510300.SH的收盘价、'
                    '上交所申赎清单单位净值及各自的收盘折溢价率。')
        result, content = self.run_retained(question)
        report = result['draft_report']
        calculation, = report['calculations']
        self.assertEqual((calculation['method'], calculation['period'], calculation['display']),
                         (METHOD, '2026-10-21', '-0.0143'))
        self.assertAlmostEqual(calculation['value'], float((Decimal('4.185') / Decimal('4.1856') - 1) * 100))
        self.assertTrue(any('2026-10-22' in note and '折溢价率暂缺' in note for note in report['reader_notes']))
        for profile in ('standard', 'detailed'):
            with self.subTest(profile=profile):
                page = html.document_fromstring(render_html(content, ROOT, profile=profile))
                link, = [link for link in page.get_element_by_id('summary').xpath('.//a[@class="quantity-link"]')
                          if '-0.0143' in link.text_content()]
                target = page.get_element_by_id(link.get('href')[1:])
                text = target.text_content()
                self.assertTrue(all(value in text for value in ('4.185', '4.1856', '2026-10-21')))
                self.assertEqual(len(target.xpath('.//tr[@data-observation-id]')), 2)


if __name__=='__main__':
    unittest.main()
