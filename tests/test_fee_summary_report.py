"""Render an offline report assembled from two synthetic fee disclosures."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests import ROOT
from tests.fee_disclosure_fixture import FUNDS, fee_task, read_fee_task
from tests.test_argument_support_workflow import assessed
from researchhelper import argument_support, output_schema, visual
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import candidate_evidence
from researchhelper.layout import default_resource_root
from researchhelper.planning import input_fingerprint
from researchhelper.report_designer import read_presentation_document
from researchhelper.reports import render, compose, METHOD_NOTATION
from researchhelper.source_reader import validate_read_specs
from researchhelper.visual import research_figures

METHOD = 'management_custody_fee_summary_v1'


def selected_fee_rates(task, bundle):
    views = bundle['views']
    prompt = output_schema.fee_original_prompt(dict(untrusted_sources=views), task)
    sources = []
    for source in prompt['source_choices']:
        offered = source['fee_candidates']
        period = next(item['reference'] for item in offered['periods']
                      if item['value'] == '2026年1月1日至2026年6月30日')
        need = source['question_requirements']['q1'][0]['id']
        rates = [dict(id=source['source_ref']+'_'+metric, object=source['object_binding']['value'],
                      rate_reference=next(item['reference'] for item in offered['rates'] if item['metric'] == metric),
                      fund_reference=offered['funds'][0]['reference'], share_reference=offered['shares'][0]['reference'],
                      period_reference=period, question_ids=['q1'], need_links=[dict(question_id='q1', need_ids=[need])])
                 for metric in ('management_fee', 'custody_fee')]
        sources.append(dict(source_ref=source['source_ref'], rates=rates))
    wire = dict(version=2, binding_ref=prompt['fee_binding_ref'], sources=sources)
    schema = output_schema.fee_original_output_schema(task, views)
    specs = output_schema.decode_fee_original_output(wire, schema, (task, views))['evidence_specs']
    validate_read_specs(task, specs, bundle)
    return specs


class FeeSummaryReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        task = fee_task(legacy_wire_version=2)
        task['questions'][0]['method_needs'] = [METHOD]
        with TemporaryDirectory(prefix='rh-fee-summary-') as folder, patch(
                'socket.socket.connect', side_effect=AssertionError('Offline fee report')):
            agent = ResearchAgent(ResearchArchive(folder), ROOT, offline=True, require_argument_support=True)
            try:
                agent._adopt_method_knowledge(task)
                task['input_hash'] = input_fingerprint(task)
                bundle = read_fee_task(task)
                task.setdefault('reasoning_state', {})['reading'] = {'bundle': bundle}
                records = {record['id']: record for record in task['source_records']}
                for spec in selected_fee_rates(task, bundle):
                    candidate = candidate_evidence(task, records[spec['artifact_id']], spec)
                    assert candidate['source_check'] == '通过'
                    assessed_item = agent.analyzer.assess(task, candidate, spec['review'], task['source_records'])
                    assert assessed_item['applicability_check'] == '通过', assessed_item.get('rejection')
                    task['evidence'].append(assessed_item)
                bindings = {(item['object'], item['calculation_context']['metric']): item['id'] for item in task['evidence']}
                inputs = {f'{part}_{side}': bindings[fund, f'{part}_fee']
                          for side, fund in zip(('a', 'b'), FUNDS, strict=True)
                          for part in ('management', 'custody')}
                parameters = dict(unit='%/年', period=task['evidence'][0]['period'])
                agent._calculate_spec(task, dict(id='fee_summary', method=METHOD, inputs=inputs,
                                                 parameters=parameters, question_ids=['q1']))
                assert len(task['calculations']) == 1, task['gaps']
                answer = dict(answer='两只合成基金的管理费率相同，托管费率差异决定了费用合计之差。',
                              refs=list(inputs.values()), calculation_refs=['fee_summary'])
                proposal = dict(answers={'q1': answer}, theses=[])
                _, review = assessed(task, proposal)
                task['argument_support_reviews'] = [argument_support.make_record(task, proposal, review, actor='host')]
                agent._answer_questions(task, ['q1'], proposal, {})
                assert task['questions'][0]['status'] == '已回答', task['gaps']
                cls.content = compose(task)
            finally:
                agent.close_runtime()
        origin = getattr(visual,'__frozen_origin__',None)
        cls.resources = (Path(origin.split('!/PYZ.pyz/',1)[0]).parents[2]
                         if origin else default_resource_root())
        cls.page = render(cls.content, cls.resources)

    def figure(self):
        figures = research_figures(self.content)
        self.assertEqual(len(figures),1)
        return next(iter(figures.values()))

    def test_registered_summary_method_has_one_chart_in_a_synthetic_report(self):
        figure = self.figure()
        self.assertTrue(self.content['synthetic'])
        self.assertIn('合成验收', self.content['scope'])
        self.assertEqual(figure['presentation'],'chart')
        self.assertEqual(figure['categories'],['管理费','托管费','两项合计'])

    def test_components_retain_their_own_original_bindings(self):
        figure = self.figure()
        calculation = self.content['calculations'][0]
        keys = ('management_a','custody_a','management_b','custody_b')
        self.assertEqual([row['ref'] for row in figure['rows'][:4]],
                         [calculation['input_bindings'][key] for key in keys])
        self.assertEqual([row['value'] for row in figure['rows'][:4]],
                         [calculation['inputs'][key] for key in keys])
        self.assertEqual([row['value'] for row in figure['rows'][:4]], [0.15, 0.05, 0.15, 0.10])

    def test_totals_are_actual_outputs_not_source_disclosures(self):
        figure = self.figure()
        output = self.content['calculations'][0]['output']
        self.assertEqual([row['value'] for row in figure['rows'][4:]], [output['total_a'],output['total_b']])
        self.assertEqual([row['ref'] for row in figure['rows'][4:]], [None,None])
        self.assertEqual(figure['result_value'],output['value'])
        self.assertEqual(figure['result_unit'],'百分点/年')
        self.assertAlmostEqual(output['total_a'], 0.20)
        self.assertAlmostEqual(output['total_b'], 0.25)
        self.assertAlmostEqual(output['value'], -0.05)

    def test_groups_do_not_mix_two_funds_or_add_difference_to_rate_axis(self):
        figure = self.figure()
        self.assertEqual([group['indices'] for group in figure['groups']],[[0,1,4],[2,3,5]])
        self.assertEqual(len(figure['rows']),6)
        self.assertEqual(figure['unit'],'%/年')

    def test_render_is_self_contained_with_no_client_accordions(self):
        page = self.page
        tree, _ = read_presentation_document(page)
        grouped = tree.xpath('.//main//*[@class="chart chart-grouped"]')
        self.assertEqual(len(grouped), 1)
        self.assertIn('合成基金', ''.join(tree.find('.//main').itertext()))
        self.assertTrue('echarts.init' in page, 'Report is missing chart initialization')
        self.assertTrue('Licensed to the Apache Software Foundation' in page, 'Report is missing offline ECharts')
        self.assertEqual(len(tree.findall('.//script[@src]')), 0)
        self.assertEqual(len(tree.findall('.//details')), 0)

    def test_calculated_tooltip_and_math_remain_distinct_from_original_numbers(self):
        page = self.page
        self.assertTrue("row.ref?'原值：':'计算值：'" in page, 'Chart tooltip must distinguish computed values')
        self.assertTrue('<msub><mi>T</mi><mi>A</mi></msub>' in page, 'Report is missing the total formula')
        self.assertIn('合计不是原件直接披露值',METHOD_NOTATION['management_custody_fee_summary_v1'][2])

    def test_render_does_not_rewrite_content_or_invent_history(self):
        before = copy.deepcopy(self.content)
        page = render(self.content,self.resources)
        self.assertEqual(before,self.content)
        _, document = read_presentation_document(page)
        charts = list(document['visual_sources'].values())
        self.assertEqual([chart['kind'] for chart in charts], ['bar'])
        self.assertEqual(charts[0]['auto_visual']['scheme'], 'grouped_bar')
        self.assertEqual(charts[0]['rows'], self.figure()['rows'])

    def test_modified_frozen_total_is_rejected_before_render(self):
        # A renderer checks frozen-content integrity, not a newly fabricated
        # hash or a rerun of financial/source approval against old material.
        content = copy.deepcopy(self.content)
        content['calculations'][0]['output']['total_a'] = .9
        with self.assertRaisesRegex(ContractError,'冻结报告内容已变化'):
            render(content,self.resources)


if __name__=='__main__': unittest.main()
