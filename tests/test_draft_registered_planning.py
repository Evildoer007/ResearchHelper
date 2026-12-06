"""Draft/App planning uses the same registered compiler as formal acquisition.

No production Store, paid endpoint or supplier transport. Existing tests stay
unchanged; invalid wire selections are rejected before any provider dispatch.
"""
import copy
from pathlib import Path
import json
import socket
import tempfile
import unittest
from urllib.error import HTTPError
from types import SimpleNamespace
from unittest.mock import patch

from tests import ROOT
from researchhelper.archive import ResearchArchive
from researchhelper.engine import ResearchAgent
from researchhelper.draft_workflow import _plan, _planning_description, _acquire
from researchhelper.evidence import data_request_contract, validate_market_request
from researchhelper.market_series import validate_series_request, SERIES_FAMILIES, series_settings
from researchhelper.output_schema import (acquisition_output_schema, decode_acquisition_output,
    provider_request_schema, ACQUISITION_PROTOCOL, SERIES_PARAMETER_BINDING)
from researchhelper.model import ModelService, ModelSettings
from researchhelper.contracts import ContractError, canonical, charge


def request(task,code,field):
    return dict(id='selected_series',source='ifind',operation='date_sequence',
        parameters=dict(codes=code,startdate='2026-10-28',enddate='2026-10-28',
            functionpara=series_settings(task,code),indipara=[dict(indicator=field)]),
        question_ids=[task['questions'][0]['id']],selection_reason='用户明确要求的已登记指标')


class RegisteredModel(ModelService):
    """Keep the actual structured method, replace only the paid transport."""
    def __init__(self,selected):self.selected=selected;self.calls=[]
    def supports_structured_analysis(self):return True
    def reason(self,task,messages,**options):
        self.calls.append(options)
        assert options['phase']=='acquire'
        schema=options['output_schema'];description=options['schema_context']
        assert schema==acquisition_output_schema(task,description)
        payload=json.loads(messages[1]['content'])
        assert all('example' not in tool for tool in payload['data_request_contract']['tools'])
        wire=dict(version=1,binding_ref=payload['binding_ref'],data_requests=self.selected,stop_reason='')
        charge(task['ledger'],'model_calls')
        return canonical(decode_acquisition_output(wire,schema,description))


class DraftRegisteredPlanningTests(unittest.TestCase):
    def setUp(self):
        self.network=patch.object(socket.socket,'connect',side_effect=AssertionError('No paid calls'))
        self.network.start();self.addCleanup(self.network.stop)
        self.folder=tempfile.TemporaryDirectory(prefix='rh-registered-plan-');self.addCleanup(self.folder.cleanup)
        self.agent=ResearchAgent(ResearchArchive(self.folder.name),ROOT,offline=True,require_argument_support=True)
        self.addCleanup(self.agent.close_runtime)
        self.task=self.agent.create('比较600519.SH、510300.SH与000300.SH的登记指标',entry='混合',
            objects=['600519.SH','510300.SH','000300.SH'],research_mode='current',
            limits=dict(data_requests=12,model_calls=2,seconds=180))

    def schema(self):
        tools=data_request_contract(self.task,first_report=True)
        tools['tools']=[tool for tool in tools['tools'] if tool['source'] in ('ifind','official')]
        return _planning_description(self.task,tools)

    def test_draft_dispatches_one_registered_acquisition_and_keeps_delivery_reserve(self):
        model=RegisteredModel([request(self.task,'600519.SH','ths_pe_ttm_stock')]);self.agent.model=model
        selected=_plan(self.agent,self.task,1)
        self.assertEqual(len(model.calls),1)
        self.assertEqual(model.calls[0]['output_protocol'],ACQUISITION_PROTOCOL)
        self.assertEqual(self.task['ledger']['used']['model_calls'],1)
        self.assertEqual(self.task['ledger']['reserve']['model_calls'],1)
        self.assertEqual(selected[0]['parameters']['indipara'],[dict(indicator='ths_pe_ttm_stock',indiparams=['','100'])])
        validate_series_request(self.task,'date_sequence',selected[0]['parameters'])

    def test_planner_can_select_a_registered_optional_question(self):
        task = self.agent.create('核对贵州茅台600519.SH估值。', research_mode='current', questions=[
            dict(id='issuer', kind='fact', question='核对贵州茅台600519.SH估值。'),
            dict(id='valuation', kind='fact', question='可选核对贵州茅台600519.SH市盈率。', required=False),
        ])
        proposed = dict(request(task, '600519.SH', 'ths_pe_ttm_stock'), question_ids=['valuation'])
        model = RegisteredModel([proposed])
        selected = _plan(SimpleNamespace(model=model), task, 1)
        self.assertFalse(task['questions'][1]['required'])
        self.assertEqual([row['question_ids'] for row in selected], [['valuation']])
        self.assertEqual(task['ledger']['used']['model_calls'], 1)

    def test_app_replans_an_independent_official_request_after_ifind_rejects_access(self):
        from tests.test_macro_demand_bulletins import mocked_bulletins

        self.agent.draft_first = True
        self.agent.offline = self.agent.collector.offline = False
        self.agent.source_credentials = {'ifind': {'access_token': 'synthetic-only'}}
        task = self.agent.create('结合中国居民消费变化分析贵州茅台600519.SH基本面与估值。', research_mode='current')
        offered = []

        def reply(task, messages, *, phase, delivery=False, **options):
            charge(task['ledger'], 'model_calls', delivery=delivery)
            if phase != 'draft_plan':
                return canonical(dict(title='贵州茅台基本面与居民消费', conclusion='分别核对公司与居民消费资料。', logics=[]))
            tools = json.loads(messages[-1]['content'])['data_request_contract']['tools']
            offered.append({(tool['source'], tool['operation']) for tool in tools})
            if len(offered) == 1:
                requests = [request(task, '600519.SH', 'ths_pe_ttm_stock')]
            elif len(offered) == 2:
                requests = [dict(id='consumer_catalogue', source='official', operation='release_catalog',
                    parameters=dict(channel='nbs_release', page='0'), question_ids=[task['questions'][0]['id']],
                    selection_reason='独立核对国家统计局公布的居民消费资料。')]
            else:
                requests = []
            return canonical(dict(data_requests=requests))

        self.agent.model = SimpleNamespace(reason=reply)
        rejection = HTTPError('https://fixture.invalid', 401, '', {}, None)
        with (patch.object(self.agent.collector, '_http_json', side_effect=rejection) as ifind,
              patch('researchhelper.source_transport.official_html', side_effect=mocked_bulletins()) as official):
            result = self.agent.start(task['id'])
        self.assertIn(('ifind', 'date_sequence'), offered[0])
        self.assertTrue(offered[1] and all(source == 'official' for source, _ in offered[1]))
        ifind.assert_called_once()
        official.assert_called_once()
        self.assertTrue(result.get('delivery'), result.get('draft_notices'))
        self.assertEqual(result['ledger']['used']['data_requests'], 2)
        self.assertTrue(any(row['source'] == 'official' and row['operation'] == 'release_catalog'
                            for row in result['source_records']))

    def test_app_403_preserves_an_independent_question_and_rejects_cross_question_fallback(self):
        from tests.test_macro_demand_bulletins import mocked_bulletins

        self.agent.draft_first = True
        self.agent.offline = self.agent.collector.offline = False
        self.agent.source_credentials = {'ifind': {'access_token': 'synthetic-only'}}
        for independent_in_first_plan in (False, True):
            with self.subTest(independent_in_first_plan=independent_in_first_plan):
                task = self.agent.create('独立研究居民消费数据并分析贵州茅台600519.SH估值。',
                    research_mode='current', questions=[
                        dict(id='issuer', kind='fact', question='查询贵州茅台600519.SH市盈率。'),
                        dict(id='consumption', kind='fact', question='核对国家统计局公布的居民消费统计。'),
                    ])
                plans = []
                independent = dict(id='consumer_catalogue', source='official', operation='release_catalog',
                    parameters=dict(channel='nbs_release', page='0'), question_ids=['consumption'],
                    selection_reason='核对国家统计局公布的居民消费资料。')
                unauthorized = dict(independent, id='wrong_question', question_ids=['issuer'])

                def reply(task, messages, *, phase, delivery=False, **options):
                    charge(task['ledger'], 'model_calls', delivery=delivery)
                    if phase != 'draft_plan':
                        return canonical(dict(title='贵州茅台估值与居民消费', conclusion='分别核对两项资料。', logics=[]))
                    tools = json.loads(messages[-1]['content'])['data_request_contract']['tools']
                    plans.append(tools)
                    if len(plans) == 1:
                        selected = [request(task, '600519.SH', 'ths_pe_ttm_stock')]
                        if independent_in_first_plan:
                            selected.extend([unauthorized, independent])
                    elif len(plans) == 2 and not independent_in_first_plan:
                        selected = [unauthorized, independent]
                    else:
                        selected = []
                    return canonical(dict(data_requests=selected))

                self.agent.model = SimpleNamespace(reason=reply)
                rejection = HTTPError('https://fixture.invalid', 403, '', {}, None)
                with (patch.object(self.agent.collector, '_http_json', side_effect=rejection) as ifind,
                      patch('researchhelper.source_transport.official_html', side_effect=mocked_bulletins()) as official):
                    result = self.agent.start(task['id'])
                self.assertIn('ifind', {tool['source'] for tool in plans[0]})
                for tools in plans[1:]:
                    self.assertTrue(tools)
                    self.assertTrue(all(tool['source'] == 'official' and tool['question_ids'] == ['consumption']
                                        for tool in tools))
                if not independent_in_first_plan:
                    self.assertGreaterEqual(len(plans), 2)
                ifind.assert_called_once()
                official.assert_called_once()
                self.assertTrue(result.get('delivery'), result.get('draft_notices'))
                self.assertEqual(result['ledger']['used']['data_requests'], 2)
                event = next(event for event in result['ledger']['dispatches'] if event.get('http_status') == 403)
                from researchhelper.acquisition import can_replan_after_rejection, initial_planning_sources
                from researchhelper.reasoning import permission_rejection_scope, supplement_request_blocked
                self.assertEqual(permission_rejection_scope(result, event), {'issuer'})
                self.assertTrue(supplement_request_blocked(result, 'official', ['issuer']))
                self.assertFalse(supplement_request_blocked(result, 'official', ['consumption']))
                originals = [row for row in result['source_records'] if row['source'] == 'official']
                self.assertEqual([row['question_ids'] for row in originals], [['consumption']])
                foreign = copy.deepcopy(result)
                foreign['source_attempts'][event['fingerprint']]['permission_scope']['input_hash'] = 'foreign-input'
                self.assertIsNone(permission_rejection_scope(foreign, event))
                self.assertTrue(supplement_request_blocked(foreign, 'official', ['consumption']))
                optional = copy.deepcopy(result)
                optional['questions'][1]['required'] = False
                credentials = self.agent.source_credentials['ifind']
                self.assertEqual(initial_planning_sources(optional, credentials), {'official': ['consumption']})
                self.assertFalse(can_replan_after_rejection(optional,
                    {'ifind': ['issuer', 'consumption'], 'official': ['issuer', 'consumption']}, 0, credentials))

    def test_one_sentence_code_needs_no_explicit_object_form(self):
        task=self.agent.create('研究贵州茅台600519.SH并取得PE(TTM)',research_mode='current')
        model=RegisteredModel([request(task,'600519.SH','ths_pe_ttm_stock')])
        selected=_plan(SimpleNamespace(model=model),task,1)
        validate_series_request(task,'date_sequence',selected[0]['parameters'])
        self.assertEqual(selected[0]['parameters']['codes'],'600519.SH')
        self.assertEqual(task['ledger']['used']['model_calls'],1)

    def test_explicit_tinyshare_never_enables_another_source_or_overrides_a_restriction(self):
        from researchhelper.acquisition import initial_planning_sources

        self.agent.draft_first = True
        ifind = {'access_token': 'offline-ifind'}
        tinyshare = {'token': 'offline-tinyshare'}
        for question, expected in (
            ('只使用Tinyshare核对600519.SH的收盘行情。', {'tinyshare'}),
            ('仅用iFinD核对600519.SH，不要使用Tinyshare。', {'ifind'}),
            ('核对600519.SH的收盘行情，材料里提到“使用Tinyshare”。', {'ifind', 'official'}),
        ):
            with self.subTest(question=question):
                task = self.agent.create(question, research_mode='current')
                self.assertEqual(set(initial_planning_sources(task, ifind, tinyshare)), expected)
                self.assertNotIn('tinyshare', initial_planning_sources(task, ifind, {}))

    def test_all_registered_families_compile_their_locked_parameter_values(self):
        for family,code in [('个股','600519.SH'),('ETF','510300.SH'),('指数','000300.SH')]:
            for field,args in SERIES_FAMILIES[family].items():
                task=copy.deepcopy(self.task);model=RegisteredModel([request(task,code,field)])
                selected=_plan(SimpleNamespace(model=model),task,1)
                self.assertEqual(selected[0]['parameters']['indipara'][0]['indiparams'],args)
                validate_series_request(task,'date_sequence',selected[0]['parameters'])

    def test_scalar_map_empty_and_extra_argument_forms_cannot_reach_supplier(self):
        description,schema,_=self.schema();good=request(self.task,'600519.SH','ths_pe_ttm_stock')
        for bad in ('ths_pe_ttm_stock',{'indicator':'ths_pe_ttm_stock'},[],None,
                    [dict(indicator='ths_pe_ttm_stock',indiparams=[])],
                    [dict(indicator='invented_pe')]):
            proposal=copy.deepcopy(good);proposal['parameters']['indipara']=bad
            wire=dict(version=1,binding_ref=schema['properties']['binding_ref']['enum'][0],data_requests=[proposal],stop_reason='')
            with self.assertRaises(ContractError):decode_acquisition_output(wire,schema,description)
        self.assertEqual(self.task['ledger']['used']['data_requests'],0)

    def test_wrong_task_binding_or_question_never_becomes_a_request(self):
        description,schema,_=self.schema();good=request(self.task,'600519.SH','ths_pe_ttm_stock')
        for binding,question in [('different_task',good['question_ids']),
                                 (schema['properties']['binding_ref']['enum'][0],['other_question'])]:
            proposal=copy.deepcopy(good);proposal['question_ids']=question
            wire=dict(version=1,binding_ref=binding,data_requests=[proposal],stop_reason='')
            with self.assertRaises(ContractError):decode_acquisition_output(wire,schema,description)

    def test_wire_has_no_internal_compiler_keywords_and_prompt_does_not_repeat_examples(self):
        description,schema,prompt=self.schema();before=canonical(description)
        provider=provider_request_schema(self.task,schema,ACQUISITION_PROTOCOL)
        self.assertTrue(SERIES_PARAMETER_BINDING in canonical(schema))
        self.assertTrue(SERIES_PARAMETER_BINDING not in canonical(provider))
        self.assertTrue(all('example' not in tool and 'parameter_keys' not in tool for tool in prompt['tools']))
        self.assertEqual(canonical(description),before)

    def test_grouped_metadata_is_lossless_and_keeps_the_wire_schema(self):
        tools=data_request_contract(self.task,first_report=True)
        tools['tools']=[t for t in tools['tools'] if t['source'] in ('ifind','official')]
        before=canonical(tools)
        description,schema,prompt=_planning_description(self.task,tools)
        from researchhelper.output_schema import acquisition_output_schema
        self.assertEqual(schema,acquisition_output_schema(self.task,dict(data_request_contract=tools)))
        self.assertEqual(canonical(description['data_request_contract']),before)
        for original,projected in zip(tools['tools'],prompt['tools']):
            restored=copy.deepcopy(projected)
            if 'field_definition_groups' in restored:
                restored['field_definitions']={field:group['definition'] for group in restored.pop('field_definition_groups') for field in group['fields']}
                self.assertEqual(restored['field_definitions'],original['field_definitions'])
            grouped=restored.get('registered_financial_contexts')
            if isinstance(grouped,dict):
                restored['registered_financial_contexts']=[dict(grouped['shared'],**row) for row in grouped['items']]
                self.assertEqual(restored['registered_financial_contexts'],original['registered_financial_contexts'])
            if original.get('request_description')==original.get('capability_roadmap',{}).get('guidance') and original.get('request_description'):
                self.assertNotIn('request_description',projected)
                self.assertIn(original['request_description'],canonical(projected))
        self.assertEqual(canonical(tools),before)
        # Compare the exact previous presentation, not an unrelated baseline.
        excluded={'example','examples','parameter_keys','metadata_parameter_schema','fixed_parameters',
            'fixed_parameters_by_mode','parameter_shapes','parameter_options','family_shapes','field_parameters'}
        previous=dict(copy.deepcopy(tools),tools=[{k:v for k,v in t.items() if k not in excluded} for t in tools['tools']])
        self.assertLess(len(canonical(prompt)),len(canonical(previous)))
        self.assertEqual([(t['source'],t['operation']) for t in prompt['tools']],[(t['source'],t['operation']) for t in tools['tools']])

    def test_distinct_field_and_scope_definitions_are_not_merged(self):
        from researchhelper.draft_workflow import _group_planning_metadata
        tool=dict(field_definitions={'a':[dict(type='cumulative')],'b':[dict(type='cumulative')],
             'c':[dict(type='point_in_time',unit='shares')]},registered_financial_contexts=[
             dict(indicator='a',applicable_codes=['600519.SH'],applicable_periods=['20260630'],financial_approval=False),
             dict(indicator='b',applicable_codes=['000001.SZ'],applicable_periods=['20241231'],financial_approval=False)])
        original=copy.deepcopy(tool);projected=_group_planning_metadata(copy.deepcopy(tool))
        if 'field_definition_groups' in projected:
            restored={field:group['definition'] for group in projected['field_definition_groups'] for field in group['fields']}
        else:restored=projected['field_definitions']
        self.assertEqual(restored,original['field_definitions'])
        contexts=projected['registered_financial_contexts']
        if isinstance(contexts,dict):contexts=[dict(contexts['shared'],**row) for row in contexts['items']]
        self.assertEqual(contexts,original['registered_financial_contexts'])

    def test_custom_non_structured_adapter_keeps_its_existing_json_channel(self):
        class Custom:
            def reason(inner,task,messages,**options):
                self.assertEqual(options['phase'],'draft_plan')
                return '{"data_requests":[]}'
        self.assertEqual(_plan(SimpleNamespace(model=Custom()),self.task,1),[])

    def test_actual_responses_transport_sends_one_schema_request_and_compiles_pe(self):
        description,schema,_=self.schema()
        wire=dict(version=1,binding_ref=schema['properties']['binding_ref']['enum'][0],
                  data_requests=[request(self.task,'600519.SH','ths_pe_ttm_stock')],stop_reason='')
        settings=ModelSettings(Path(self.folder.name)/'model')
        settings.save(dict(endpoint='https://api.deepseek.com/responses',model='deepseek-flash',
            api_key='UNIT_TEST_ONLY',reasoning_effort='low',extraction_mode='direct'))
        service=ModelService(settings,offline=False)
        payload=dict(object='response',status='completed',model='deepseek-flash',error=None,
            incomplete_details=None,output=[dict(type='message',role='assistant',status='completed',
                content=[dict(type='output_text',text=json.dumps(wire))])],
            usage=dict(input_tokens=10,output_tokens=30))
        with patch.object(service,'_request_bytes',return_value=json.dumps(payload).encode()) as transport:
            selected=_plan(SimpleNamespace(model=service),self.task,1)
        transport.assert_called_once()
        body=json.loads(transport.call_args.args[1].data)
        self.assertEqual(body['text']['format']['type'],'json_schema')
        self.assertTrue(body['text']['format']['strict'])
        self.assertNotIn('tools',body)
        self.assertEqual(self.task['ledger']['used']['model_calls'],1)
        self.assertEqual(selected[0]['parameters']['indipara'][0]['indiparams'],['','100'])
        validate_series_request(self.task,'date_sequence',selected[0]['parameters'])

    def test_name_or_macro_request_keeps_discovery_and_official_channels(self):
        task=self.agent.create('解释中国CPI变化',entry='混合',objects=['中国CPI'],research_mode='current')
        tools=data_request_contract(task)
        description,schema,prompt=_planning_description(task,tools)
        choices=schema['properties']['data_requests']['items']['anyOf']
        self.assertTrue(any(branch['properties']['source']['enum']==['official'] for branch in choices))
        self.assertEqual(description['data_request_contract']['callable_codes'],[])
        self.assertTrue(len(canonical(prompt))<len(canonical(tools)))

    def test_same_failed_transport_is_not_retried_in_the_same_batch(self):
        from researchhelper.contracts import charge
        attempted=[]
        request=dict(id='price',source='ifind',operation='cmd_history_quotation',parameters=dict(codes='600519.SH',
            indicators='close',startdate='2026-10-28',enddate='2026-10-28',functionpara=dict(Currency='RMB',CPS='1',Fill='Omit')))
        def acquire(task,requests,*,first_report=False):
            self.assertTrue(first_report)
            attempted.extend(copy.deepcopy(requests));charge(task['ledger'],'data_requests')
            raise ContractError('Synthetic failed supplier call')
        engine=SimpleNamespace(_check_run_control=lambda _:None,_acquire_sources=acquire)
        duplicate=dict(copy.deepcopy(request),id='same_request_another_name')
        changed=copy.deepcopy(request);changed['parameters']['enddate']='2026-10-29';changed['id']='new_window'
        with patch('researchhelper.draft_workflow._checkpoint'):
            _acquire(engine,self.task,[request,duplicate,changed])
        self.assertEqual(len(attempted),2)
        self.assertEqual(self.task['ledger']['used']['data_requests'],2)
        self.assertEqual([row['status'] for row in self.task['draft_source_attempts']],['未取得','已跳过重复失败请求','未取得'])
        # An explicit later batch is not silently treated as a same-run retry.
        self.task['batch']+=1
        with patch('researchhelper.draft_workflow._checkpoint'):_acquire(engine,self.task,[request])
        self.assertEqual(len(attempted),3)

    def test_fresh_discovery_is_followed_even_if_another_request_returned_numbers(self):
        self.task['ledger']['limits']['model_calls']=3
        from researchhelper.draft_workflow import _acquire_planned
        from researchhelper.contracts import fingerprint
        price=dict(id='price',source='ifind',operation='cmd_history_quotation',parameters=dict(codes='600519.SH',
            indicators='close',startdate='2026-10-28',enddate='2026-10-28',functionpara={}))
        metadata=dict(id='fields',source='ifind',operation='get_indicators',parameters=dict(indicators=['成本'],market='股票'))
        extra=dict(copy.deepcopy(price),id='open');extra['parameters']['indicators']='open'
        plans=[]
        def plan(engine,task,attempt):
            plans.append(attempt);charge(task['ledger'],'model_calls')
            return [price,metadata] if attempt==1 else [extra]
        def acquire(engine,task,requests):
            for request in requests:
                field=request['parameters'].get('indicators')
                snapshot=dict(errorcode=0,tables=[dict(thscode='600519.SH',time=['2026-10-28'],table={field:[100]})]) if isinstance(field,str) else dict(code=0,data=[])
                row=dict(id='source-'+request['id'],task_id=task['id'],research_version=task['version'],
                    source='ifind',operation=request['operation'],kind='api',status='成功待核验',parameters=request['parameters'],
                    data_need_ids=[request['id']],snapshot=snapshot,hash=fingerprint(snapshot))
                task['source_records'].append(row);task.setdefault('draft_source_attempts',[]).append(dict(proposed=copy.deepcopy(request),binding=dict(task_id=task['id'],research_version=task['version'],input_hash=task.get('input_hash'))))
        with patch('researchhelper.draft_workflow._plan',side_effect=plan),patch('researchhelper.draft_workflow._acquire',side_effect=acquire),patch('researchhelper.draft_workflow._checkpoint'):
            self.assertTrue(_acquire_planned(SimpleNamespace(),self.task))
        self.assertEqual(plans,[1,2]);self.assertEqual(self.task['draft_acquisition_coverage']['unresolved'],[])

    def test_failed_transport_without_new_information_does_not_spend_another_plan(self):
        self.task['ledger']['limits']['model_calls']=3
        from researchhelper.draft_workflow import _acquire_planned
        from researchhelper.contracts import fingerprint
        request=dict(id='failed',source='ifind',operation='cmd_history_quotation',parameters=dict(codes='600519.SH',indicators='close'))
        plans=[]
        def plan(engine,task,attempt):plans.append(attempt);charge(task['ledger'],'model_calls');return [request]
        def acquire(engine,task,requests):
            snapshot=dict(errorcode=-1)
            task['source_records'].append(dict(id='failed-response',task_id=task['id'],research_version=task['version'],
                source='ifind',operation=request['operation'],kind='api',status='业务失败',data_need_ids=['failed'],snapshot=snapshot,hash=fingerprint(snapshot)))
            task['draft_source_attempts']=[dict(proposed=request,binding=dict(task_id=task['id'],research_version=task['version'],input_hash=task.get('input_hash')))]
        with patch('researchhelper.draft_workflow._plan',side_effect=plan),patch('researchhelper.draft_workflow._acquire',side_effect=acquire),patch('researchhelper.draft_workflow._checkpoint'):
            self.assertTrue(_acquire_planned(SimpleNamespace(),self.task))
        self.assertEqual(plans,[1]);self.assertTrue(self.task['draft_acquisition_coverage']['unresolved'])
        self.assertFalse(self.task['draft_acquisition_coverage']['blocks_report'])

    def test_two_discovery_supplements_preserve_the_writing_reserve_and_checkpoint(self):
        from researchhelper.draft_workflow import _acquire_planned,_retained_plan
        from researchhelper.contracts import fingerprint
        self.task['ledger']['limits']['model_calls']=4
        chain=[dict(id='discover',source='ifind',operation='get_indicators',parameters=dict(indicators=['成本'],market='股票')),
               dict(id='parameters',source='ifind',operation='get_indicator_params',parameters=dict(indicator='field',func_name='基础函数')),
               dict(id='price',source='ifind',operation='cmd_history_quotation',parameters=dict(codes='600519.SH',
                    indicators='close',startdate='2026-10-28',enddate='2026-10-28',functionpara={}))]
        plans=[]
        def plan(engine,task,attempt):plans.append(attempt);charge(task['ledger'],'model_calls');return [chain[attempt-1]]
        def acquire(engine,task,requests):
            for request in requests:
                snapshot=dict(errorcode=0,tables=[dict(thscode='600519.SH',time=['2026-10-28'],table=dict(close=[100]))]) if request['operation']=='cmd_history_quotation' else dict(code=0,data=[])
                task['source_records'].append(dict(id='source-'+request['id'],task_id=task['id'],research_version=task['version'],
                    kind='api',source='ifind',operation=request['operation'],parameters=request['parameters'],status='成功待核验',
                    data_need_ids=[request['id']],snapshot=snapshot,hash=fingerprint(snapshot)))
                task.setdefault('draft_source_attempts',[]).append(dict(proposed=request,
                    binding=dict(task_id=task['id'],research_version=task['version'],input_hash=task.get('input_hash'))))
        with patch('researchhelper.draft_workflow._plan',side_effect=plan),patch('researchhelper.draft_workflow._acquire',side_effect=acquire),patch('researchhelper.draft_workflow._checkpoint'):
            self.assertTrue(_acquire_planned(SimpleNamespace(),self.task))
        self.assertEqual(plans,[1,2,3]);self.assertEqual(self.task['ledger']['used']['model_calls'],3)
        self.assertEqual(self.task['ledger']['reserve']['model_calls'],1)
        self.assertEqual(_retained_plan(self.task)['attempt'],3)
        self.assertEqual(self.task['draft_acquisition_coverage']['unresolved'],[])

    def test_failed_optional_request_is_recorded_without_discarding_the_next(self):
        accepted=[]
        good=dict(id='price',source='ifind',operation='cmd_history_quotation',parameters=dict(codes='600519.SH',
            indicators='close',startdate='2026-10-28',enddate='2026-10-28',functionpara=dict(Currency='RMB',CPS='1',Fill='Omit')))
        bad=copy.deepcopy(good);bad['parameters']['indicators']='not_registered'
        def acquire(task,requests,*,first_report=False):
            self.assertTrue(first_report)
            for item in requests:
                validate_market_request(task,'ifind','cmd_history_quotation',item['parameters'])
                accepted.append(item)
        engine=SimpleNamespace(_check_run_control=lambda _:None,_acquire_sources=acquire)
        before=canonical([bad,good])
        with patch('researchhelper.draft_workflow._checkpoint'):_acquire(engine,self.task,[bad,good])
        self.assertEqual(len(accepted),1)
        self.assertEqual([r['status'] for r in self.task['draft_source_attempts']],['参数未通过','已提交'])
        self.assertEqual(canonical([bad,good]),before)
        self.assertEqual(self.task['ledger']['used']['model_calls'],0)


if __name__=='__main__':unittest.main()
