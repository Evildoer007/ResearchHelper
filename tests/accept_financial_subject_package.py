"""Actual DMG and independent Skill replay the same synthetic financial originals.

This checks packaged reading, arithmetic and report saving. It never calls a
provider or model and never writes a production Store or a frozen real report.
"""
import hashlib
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

from lxml import html
from tests.browser_acceptance import NODE
from tests import ROOT
from tests.accept_native_workbench_render import RenderRuntime
sys.path.insert(0,str(ROOT/'packaging'))
from accept_current import AppClient
from build_current import verify_current_build

PROPOSAL=dict(title='合成验收：年度经营观察',conclusion='分开观察盈利与现金兑现，同口径数据用于比较变化。',
    logics=[dict(title='盈利变化',analysis='比较两期收入及报表净利润，识别增长差异。',data_refs=['D1','D2','D4','D5']),
            dict(title='现金兑现',analysis='比较经营现金流的变化，不以利润变化替代现金流归因。',data_refs=['D3','D6']),
            dict(title='后续验证',analysis='结合收入、利润与现金流，跟踪经营变化能否持续。',data_refs=['D4','D5','D6'])],
    risks=['年度原值不代表未来变化。'])


def seed(archive, task, good=True):
    from researchhelper.contracts import fingerprint
    records=[]
    fields=['ths_revenue_stock','ths_np_stock','ths_ncf_from_oa_stock']
    for period,values in [('20241231',[100,10,20]),('20251231',[120,12,18])]:
        parameters=dict(codes='600519.SH',indipara=[dict(indicator=field,indiparams=[period,'1']) for field in fields])
        tables=[dict(thscode='000001.SZ',table={field:[987654321] for field in fields})]
        if good:
            tables.append(dict(thscode='600519.SH',table={field:[value] for field,value in zip(fields,values)}))
        response=dict(errorcode=0,tables=tables)
        records.append(dict(id='saved-'+period,kind='api',source='ifind',operation='basic_data_service',
            task_id=task['id'],research_version=task['version'],status='成功待核验',
            parameters=parameters,snapshot=response,hash=fingerprint(response),
            request_hash=fingerprint(dict(source='ifind',operation='basic_data_service',parameters=parameters)),
            fixture_origin='synthetic_retained_financial_rows'))
    task.update(synthetic=True,source_records=records)
    return archive.save(task)


def check_task(task, good=True):
    from researchhelper.contracts import fingerprint
    from researchhelper.draft_sources import source_context,writing_context,VERSION
    assert task.get('delivery'),task.get('error')
    assert task['draft_source_reader_version']==task['draft_report']['source_reader_version']==VERSION
    assert task['ledger']['used']['model_calls']==task['ledger']['used']['data_requests']==0
    facts=task['draft_report']['facts'];calculations=task['draft_report']['calculations']
    assert len(facts)==(6 if good else 0)
    assert {row['code'] for row in facts}==({'600519.SH'} if good else set())
    assert len(calculations)==(7 if good else 0)
    if good:
        assert [row['display'] for row in calculations if row['method']=='raw_change_v1']==['20.00','20.00','-10.00']
        assert all(set(row['data_refs'])<={fact['id'] for fact in facts} for row in calculations)
    assert len(task['draft_source_issues'])==2
    assert all(row.get('partial') for row in task['draft_source_issues'])
    assert '987654321' in json.dumps(task['source_records'])
    for record in task['source_records']:assert fingerprint(record['snapshot'])==record['hash']
    for context in (source_context(task),writing_context(task,facts)):
        encoded=json.dumps(context,ensure_ascii=False)
        assert '987654321' not in encoded and '000001.SZ' not in encoded
    return dict(facts=len(facts),calculations=len(calculations),originals=len(task['source_records']),
        partial_sources=len(task['draft_source_issues']),report_saved=True,originals_preserved=True)


def check_report(text, profile, good=True):
    tree=html.document_fromstring(text)
    document=json.loads(tree.get_element_by_id('rh-publication-document').text)
    assert document['template']['id']=='report-'+profile
    assert len(document['dataset']['rows'])==(6 if good else 0)
    assert '987654321' not in json.dumps(document['dataset'])
    main=tree.xpath('//main')[0].text_content()
    if profile=='standard':
        assert '987654321' not in main
        assert '财务记录与请求标的' not in main
    charts=[block for block in document['blocks'] if block['kind']=='chart']
    if good:assert len(charts)>=3
    return dict(rows=len(document['dataset']['rows']),charts=len(charts),
        dataset_sha256=hashlib.sha256(json.dumps(document['dataset'],ensure_ascii=False,sort_keys=True).encode()).hexdigest())


WORKER='''
import json,socket,sys
from pathlib import Path
from lxml import html
installation,project,output=map(Path,sys.argv[1:])
sys.path.insert(0,str(installation))
from core.session import Session
socket.socket.connect=lambda *args,**kwargs:(_ for _ in ()).throw(AssertionError('No network'))
socket.socket.connect_ex=socket.socket.connect
session=Session(project)
result={}
try:
 for name,good in [('mixed',True),('missing',False)]:
  task=session.create(**TASK_OPTIONS)
  parent_state=None
  if FOLLOWUP_CASE:
   task['synthetic']=True;session.archive.save(task)
   task=session.draft(task['id'],report=FOLLOWUP_CASE['parent_report'],data_requests=[])
   assert task.get('delivery'),task.get('error')
   parent_id=task['id'];parent_version=task['version']
   parent_state=(session.archive.get(parent_id),session.archive.report(parent_id,parent_version))
   task=session.follow_up(parent_id,FOLLOWUP_CASE['message'])
   assert task['status']=='待开始' and not task['source_records'] and not task['evidence']
  if LOCAL_DELIVERY_RECOVERY:
   seed(session.archive,task,good,resources=session.agent.resources)
   task=session.retry_save(task['id'])
  else:
   seed(session.archive,task,good)
   task=session.draft(task['id'],report=PROPOSAL,data_requests=[])
  result[name]=dict(task=check_task(task,good),reports={})
  for profile in ('standard','detailed'):
   text=session.export(task['id'],profile=profile).read_text()
   result[name]['reports'][profile]=check_report(text,profile,good)
  if parent_state is not None:
   assert (session.archive.get(parent_id),session.archive.report(parent_id,parent_version))==parent_state
   result[name]['parent_unchanged']=True
 output.write_text(json.dumps(result,ensure_ascii=False,indent=2))
finally:session.agent.close_runtime()
'''


def run(configuration=None):
    configuration=configuration or {}
    task_options=configuration.get('task_options',dict(question='合成验收：比较600519.SH年度经营变化',entry='个股',objects=['600519.SH'],research_mode='current'))
    proposal=configuration.get('proposal',PROPOSAL)
    seed_case=configuration.get('seed',seed)
    check_case=configuration.get('check_task',check_task)
    check_document=configuration.get('check_report',check_report)
    followup=configuration.get('followup')
    recovery=configuration.get('local_delivery_recovery',False)
    if not isinstance(recovery,bool) or (recovery and followup):
        raise ValueError('Delivery recovery requires its own bounded replay case')
    if followup is not None:
        assert isinstance(followup,dict) and set(followup)=={'message','parent_report'}
    selected=Path(os.environ['RESEARCHHELPER_CURRENT_RECEIPT']).resolve()
    candidate=verify_current_build(selected,ROOT)
    parent=ROOT/'result/acceptance'/configuration.get('output_folder','financial-subject-scope-20261104')
    parent.mkdir(parents=True,exist_ok=True)
    resume=configuration.get('resume_output')
    if resume:
        output=Path(resume)
        assert output.is_absolute() and output==output.resolve() and output.parent==parent and output.name.startswith('package-')
        prior_record=json.loads((output/'receipt.json').read_text())
        assert prior_record['candidate']==str(selected) and prior_record['status']=='failed'
        assert prior_record['service_stopped'] is True and prior_record['mount_detached'] is True
        ids=configuration.get('resume_task_ids')
        assert isinstance(ids,dict) and set(ids)=={'mixed','missing'} and len(set(ids.values()))==2
        for name in ('receipt.json','browser.json','browser.log'):
            (output/('initial-'+name)).write_bytes((output/name).read_bytes())
    else:output=Path(tempfile.mkdtemp(prefix='package-',dir=parent))
    record=dict(status='running',candidate=str(selected),synthetic_source_replay=True,
        real_acquisition_verified=False,real_model_quality_verified=False,
        model_calls=0,real_data_requests=0,production_store_touched=False,native_window_opened=False)
    runtime=RenderRuntime(output,record,candidate_path=selected,discard_temporary_store=True)
    try:
        base=runtime.start()
        if resume:
            client=AppClient.__new__(AppClient);client.base,client.cookie,client.token=base.rstrip('/'),'',''
            client.token=client.call('/api/auth/status')['token']
            client.call('/api/auth/login',{'account':'admin','password':'66666666','remember':False})
            client.bootstrap=client.call('/api/bootstrap');client.token=client.bootstrap['token']
            assert client.bootstrap['offline'] and {row['id'] for row in client.bootstrap['tasks']}==set(ids.values())
            assert all(row.get('synthetic') is True and row.get('delivery') for row in client.bootstrap['tasks'])
            record.update(app_research_reused=True,initial_harness_failure=str(output/'initial-receipt.json'))
        else:client=AppClient(base)
        from researchhelper.archive import ResearchArchive
        execution={key:client.bootstrap['execution'][key] for key in ('mode','policy_version')}
        record['app']={}
        browser_task=None
        def deliver(task,paper):
            if recovery:
                client.call('/api/tasks/'+task['id']+'/retry-save',{})
            else:
                client.call('/api/tasks/'+task['id']+'/start',dict(expected_execution=execution,
                    host_result=dict(data_requests=[],draft_report=paper)))
            deadline=time.monotonic()+25
            while time.monotonic()<deadline:
                task=client.call('/api/tasks/'+task['id'])
                if task.get('delivery'):return task
                if task['status'] not in ('运行中','待开始'):raise RuntimeError(str(task.get('error') or task['status']))
                time.sleep(.05)
            raise RuntimeError('Report was not saved within the bounded replay window')
        for name,good in [('mixed',True),('missing',False)]:
            task=client.call('/api/tasks/'+ids[name]) if resume else client.call('/api/tasks',task_options)
            archive=ResearchArchive(output/'store');parent_state=None
            if followup:
                task['synthetic']=True;archive.save(task)
                task=deliver(task,followup['parent_report'])
                parent_id=task['id'];parent_version=task['version']
                parent_state=(archive.get(parent_id),archive.report(parent_id,parent_version))
                task=client.call('/api/tasks/'+parent_id+'/messages',dict(message=followup['message'],start=False))
                assert task['status']=='待开始' and not task['source_records'] and not task['evidence']
            if resume:
                assert task.get('delivery') and task.get('synthetic') is True
            elif recovery:
                seed_case(archive,task,good,resources=ROOT)
                if good:
                    replay=subprocess.run([str(NODE),str(ROOT/configuration['recovery_browser'])],
                        input=json.dumps(dict(base=client.base,cookie=client.cookie,task_id=task['id'],output=str(output),**configuration.get('recovery_browser_options',{}))),
                        capture_output=True,text=True,timeout=40)
                    (output/'recovery-browser.log').write_text(replay.stdout+replay.stderr)
                    assert replay.returncode==0,'Inspect recovery-browser.log'
                    record['recovery_browser']=json.loads((output/'recovery-browser.json').read_text())
                    task=client.call('/api/tasks/'+task['id'])
                else:
                    task=deliver(task,proposal)
            else:
                seed_case(archive,task,good)
                task=deliver(task,proposal)
            if good:browser_task=task['id']
            record['app'][name]=dict(task=check_case(task,good),reports={})
            for profile in ('standard','detailed'):
                text=client.call('/api/tasks/'+task['id']+'/report?profile='+profile,text=True)
                (output/('app-'+name+'-'+profile+'.html')).write_text(text)
                record['app'][name]['reports'][profile]=check_document(text,profile,good)
            if parent_state is not None:
                assert (archive.get(parent_id),archive.report(parent_id,parent_version))==parent_state
                record['app'][name]['parent_unchanged']=True
        browser=subprocess.run([str(NODE),str(ROOT/configuration.get('browser_script','tests/accept_financial_subject_browser.mjs'))],
            input=json.dumps(dict(base=client.base,cookie=client.cookie,task_id=browser_task,output=str(output),**configuration.get('browser_options',{}))),
            capture_output=True,text=True,timeout=90)
        (output/'browser.log').write_text(browser.stdout+browser.stderr)
        assert browser.returncode==0,'Inspect browser.log'
        record['browser']=json.loads((output/'browser.json').read_text())
        with tempfile.TemporaryDirectory(prefix='skill-',dir=output) as folder:
            workspace=Path(folder);installation=workspace/'installation'
            with zipfile.ZipFile(candidate['artifacts']['skill']['path']) as archive:archive.extractall(installation)
            before={str(path.relative_to(installation)):hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in installation.rglob('*') if path.is_file()}
            worker=workspace/'worker.py';worker.write_text('import hashlib\nPROPOSAL='+repr(proposal)+'\nTASK_OPTIONS='+repr(task_options)+'\nFOLLOWUP_CASE='+repr(followup)+'\nLOCAL_DELIVERY_RECOVERY='+repr(recovery)+'\n'+
                '\n'.join(name+'='+repr(value) for name,value in configuration.get('worker_globals',{}).items())+'\n'+
                '\n'.join(inspect.getsource(function) for function in (seed_case,check_case,check_document))+'\n'+
                '\n'.join(alias+'='+function.__name__ for alias,function in
                    (('seed',seed_case),('check_task',check_case),('check_report',check_document)))+WORKER)
            policy='(version 1)(allow default)(deny network*)(deny file-write* (subpath '+json.dumps(str(installation))+'))'
            for path in (ROOT/'core',ROOT/'modules',ROOT/'products',ROOT/'tests',ROOT/'.skills',
                         (Path.home() / 'Desktop/OptionHelper'),(Path.home() / 'Desktop/DataFetcher'),
                         Path.home()/'Library/Application Support/ResearchHelper'):
                policy+='(deny file-read* file-write* (subpath '+json.dumps(str(path))+'))'
            completed=subprocess.run(['/usr/bin/sandbox-exec','-p',policy,sys.executable,'-I','-B',str(worker),
                str(installation/'researchhelper'),str(workspace/'project'),str(output/'skill-result.json')],
                cwd=workspace,capture_output=True,text=True,timeout=60)
            (output/'skill-worker.log').write_text(completed.stdout+completed.stderr)
            assert completed.returncode==0,'Inspect skill-worker.log'
            after={str(path.relative_to(installation)):hashlib.sha256(path.read_bytes()).hexdigest()
                   for path in installation.rglob('*') if path.is_file()}
            assert before==after
            record['skill']=json.loads((output/'skill-result.json').read_text())
        assert record['app']==record['skill']
        if configuration.get('after_app'):
            record['native_export']=configuration['after_app'](client,browser_task,output)
        record.update(status='passed',app_skill_same_results=True,skill_installation_readonly=True,
            shared_products_and_repository_imports_denied=True)
    except BaseException as error:
        record.update(status='failed',error=str(error),error_type=type(error).__name__)
        raise
    finally:
        runtime.stop()
        (output/'receipt.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(dict(status=record['status'],receipt=str(output/'receipt.json')),ensure_ascii=False))


if __name__=='__main__':run()
