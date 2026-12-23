"""Replay navigation from shipped bytecode and independent Skill, without APIs.

The frozen Python modules run in an isolated QA interpreter; the self-contained
App backend separately serves the saved reports and its actual web workspace.
Neither step claims a real provider/model or foreground native research run.
"""
import hashlib
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from tests.browser_acceptance import NODE
from tests import ROOT
from tests.test_draft_discovery_navigation import retained_inputs,run_navigation_case
from tests.accept_native_workbench_render import RenderRuntime
sys.path.insert(0,str(ROOT/'packaging'))
from accept_current import AppClient
from build_current import verify_current_build

WORKER=r'''
import hashlib,importlib.abc,importlib.util,json,socket,sys
from pathlib import Path
mode,codepath,store,resources,destination=sys.argv[1:]
resources=Path(resources)
finder=None
if mode=='app_frozen':
    from PyInstaller.archive.readers import CArchiveReader
    archive=CArchiveReader(codepath)
    pyz=archive.open_embedded_archive(next(name for name in archive.toc if name.endswith('.pyz')))
    class FrozenResearchModules(importlib.abc.MetaPathFinder,importlib.abc.Loader):
        loaded=[]
        def find_spec(self,name,path=None,target=None):
            if name!='researchhelper' and not name.startswith('researchhelper.'):return None
            if name not in pyz.toc:raise ModuleNotFoundError('No fallback for missing packaged module: '+name)
            return importlib.util.spec_from_loader(name,self,is_package=pyz.toc[name][0]==1)
        def create_module(self,spec):return None
        def exec_module(self,module):
            module_path=Path(codepath).parent/'_internal'/Path(*module.__name__.split('.'))
            package=module.__spec__.submodule_search_locations is not None
            module.__file__=str(module_path/'__init__.py' if package else module_path.with_suffix('.py'))
            if package:module.__path__=[]
            self.loaded.append(module.__name__);exec(pyz.extract(module.__name__),module.__dict__)
    finder=FrozenResearchModules();sys.meta_path.insert(0,finder)
else:
    sys.path.insert(0,codepath)
socket.socket.connect=lambda *args,**kwargs:(_ for _ in ()).throw(AssertionError('No network in retained replay'))
socket.socket.connect_ex=socket.socket.connect
from lxml import html
from researchhelper.artifact_exporter import export_report
from researchhelper.draft_sources import VERSION
from researchhelper.object_discovery import retained_discovery_results
assert VERSION==14
result={}
for name,index,query_only,failed in [('industry',0,False,False),('chain',1,False,False),('query_only',0,True,False),('price_unavailable',0,False,True)]:
    replay=run_navigation_case(Path(store),resources,[INPUTS[index],INPUTS[2],INPUTS[3]],query_only=query_only,failed_quote=failed)
    task=replay['task'];facts=task['draft_report']['facts'];coverage=task['draft_acquisition_coverage']
    assert replay['phases']==(['draft_plan','draft_report'] if query_only else ['draft_plan','draft_plan','draft_report'])
    assert replay['operations']==(['get_limit_policy','smart_stock_picking'] if query_only else ['get_limit_policy','smart_stock_picking','cmd_history_quotation'])
    assert len(facts)==(0 if query_only or failed else 16)
    discovery=retained_discovery_results(task)[0]
    assert discovery['row_count']==(48 if index==0 else 50) and not discovery['industry_membership_verified']
    assert not coverage['blocks_report'] and coverage['completed_discovery_request_ids']==['candidates']
    assert all(row['hash']==__import__('researchhelper.contracts',fromlist=['fingerprint']).fingerprint(row['snapshot']) for row in task['source_records'])
    documents={}
    for profile in ('standard','detailed'):
        exported=export_report(replay['paper']['content'],resources,Path(destination).parent/(mode+'-reports'),profile=profile)
        tree=html.document_fromstring(Path(exported['path']).read_text());document=json.loads(tree.get_element_by_id('rh-publication-document').text)
        assert len(document['dataset']['rows'])==len(facts)
        charts=sum(block['kind']=='chart' for block in document['blocks'])
        assert not facts or charts>=1
        assert 'Controlled unavailable price response' not in tree.xpath('//main')[0].text_content()
        documents[profile]=dict(rows=len(facts),charts=charts,dataset_sha256=hashlib.sha256(json.dumps(document['dataset'],ensure_ascii=False,sort_keys=True).encode()).hexdigest())
    result[name]=dict(task_id=task['id'],reader_version=VERSION,candidate_rows=discovery['row_count'],facts=len(facts),
        phases=replay['phases'],simulated_model_budget=task['ledger']['used']['model_calls'],
        simulated_data_budget=task['ledger']['used']['data_requests'],operations=replay['operations'],
        query_complete=True,report_saved=True,blocks_report=False,reports=documents,
        discovery_source=discovery['artifact_id'],original_first_candidate=discovery['candidates'][0]['name'],
        original_hashes=[row['hash'] for row in task['source_records']])
Path(destination).write_text(json.dumps(dict(cases=result,loaded_frozen_modules=finder.loaded if finder else []),ensure_ascii=False,indent=2))
'''


WORKER_SETUP=WORKER.partition('from lxml import html\n')[0]

def run(configuration=None):
    configuration=configuration or {}
    runner=configuration.get('runner',run_navigation_case)
    inputs=configuration['inputs'] if 'inputs' in configuration else retained_inputs()
    worker_body=configuration.get('worker',WORKER)
    selected=Path(os.environ['RESEARCHHELPER_CURRENT_RECEIPT']).resolve();candidate=verify_current_build(selected,ROOT)
    parent=ROOT/'result/acceptance'/configuration.get('output_folder','discovery-navigation-20261105');parent.mkdir(parents=True,exist_ok=True)
    resume=os.environ.get('RESEARCHHELPER_NAVIGATION_REPLAY_RESUME')
    output=Path(resume) if resume else Path(tempfile.mkdtemp(prefix='package-',dir=parent))
    assert output.is_absolute() and output==output.resolve() and output.parent==parent and output.name.startswith('package-')
    record=dict(status='running',candidate=str(selected),model_calls=0,real_data_requests=0,
        production_store_touched=False,native_window_opened=False,real_model_quality_verified=False,
        replay_scope='Frozen Python modules in QA interpreter; actual bundled backend report service; independent read-only Skill')
    if resume:
        prior=json.loads((output/'receipt.json').read_text())
        assert prior['status']=='failed' and prior['candidate']==str(selected) and prior['service_stopped'] and prior['mount_detached']
        assert prior.get('app_frozen') and prior.get('skill') and prior.get('skill_installation_readonly')
        if not (output/'initial-receipt.json').exists():
            (output/'initial-receipt.json').write_text(json.dumps(prior,ensure_ascii=False,indent=2)+'\n')
        record.update({key:prior[key] for key in ('app_frozen','skill','skill_installation_readonly')})
        record['completed_replay_reused']=True
    runtime=RenderRuntime(output,record,candidate_path=selected,discard_temporary_store=True)
    try:
        base=runtime.start()
        if resume:
            client=AppClient.__new__(AppClient);client.base,client.cookie,client.token=base.rstrip('/'),'',''
            client.token=client.call('/api/auth/status')['token']
            client.call('/api/auth/login',dict(account='admin',password='66666666',remember=False))
            client.bootstrap=client.call('/api/bootstrap');client.token=client.bootstrap['token']
            assert client.bootstrap['offline']
        else:client=AppClient(base)
        bundle=runtime.mount/'ResearchHelper.app';resources=bundle/'Contents/Resources'
        executable=resources/'backend/researchhelper-server/researchhelper-server'
        if not resume:
            with tempfile.TemporaryDirectory(prefix='worker-',dir=output) as temp:
                workspace=Path(temp);installation=workspace/'installation'
                with zipfile.ZipFile(candidate['artifacts']['skill']['path']) as archive:archive.extractall(installation)
                before={str(p.relative_to(installation)):hashlib.sha256(p.read_bytes()).hexdigest() for p in installation.rglob('*') if p.is_file()}
                checker=configuration.get('worker_report_check')
                checker_source=inspect.getsource(checker)+'\n' if checker else ''
                checker_alias=checker.__name__ if checker else 'None'
                worker=workspace/'replay.py';worker.write_text('INPUTS='+repr(inputs)+'\n'+inspect.getsource(runner)+'\n'+checker_source+'\nWORKER_REPORT_CHECK='+checker_alias+'\n'+worker_body)
                for mode,codepath,store,assets in [('app_frozen',executable,output/'store',resources),('skill',installation/'researchhelper',workspace/'project/data/researchhelper',installation/'researchhelper')]:
                    policy='(version 1)(allow default)(deny network*)(deny file-write* (subpath '+json.dumps(str(installation))+'))'
                    for path in (ROOT/'core',ROOT/'modules',ROOT/'products',ROOT/'tests',ROOT/'.skills',(Path.home() / 'Desktop/OptionHelper'),(Path.home() / 'Desktop/DataFetcher'),Path.home()/'Library/Application Support/ResearchHelper'):
                        policy+='(deny file-read* file-write* (subpath '+json.dumps(str(path))+'))'
                    destination=output/(mode+'.json')
                    completed=subprocess.run(['/usr/bin/sandbox-exec','-p',policy,sys.executable,'-I','-B',str(worker),mode,str(codepath),str(store),str(assets),str(destination)],cwd=workspace,capture_output=True,text=True,timeout=80)
                    (output/(mode+'.log')).write_text(completed.stdout+completed.stderr)
                    assert completed.returncode==0,'Inspect '+mode+'.log'
                    record[mode]=json.loads(destination.read_text())
                after={str(p.relative_to(installation)):hashlib.sha256(p.read_bytes()).hexdigest() for p in installation.rglob('*') if p.is_file()}
                assert before==after;record['skill_installation_readonly']=True
        actual,skill=record['app_frozen']['cases'],record['skill']['cases']
        for name in actual:
            for key in actual[name]:
                if key not in ('task_id','discovery_source'):assert actual[name][key]==skill[name][key],(name,key)
        assert len(record['app_frozen']['loaded_frozen_modules'])>40
        from researchhelper.archive import ResearchArchive
        saved=ResearchArchive(output/'store').list()
        assert {task['id'] for task in saved}=={value['task_id'] for value in actual.values()}
        assert all(task.get('synthetic') is True and task.get('owner_account') in (None,'admin') for task in saved)
        unassigned=sum(not task.get('owner_account') for task in saved)
        if unassigned:
            claimed=client.call('/api/archive/claim-legacy',dict(confirm=True))
            assert claimed['claimed']==unassigned
        record['private_replay_ownership_bound']=True
        case=actual[configuration.get('browser_case','industry')];task=client.call('/api/tasks/'+case['task_id']);assert task['delivery'] and len(task['draft_report']['facts'])==case['facts']
        for profile in ('standard','detailed'):
            text=client.call('/api/tasks/'+task['id']+'/report?profile='+profile,text=True)
            assert '<main' in text and configuration.get('required_report_text','独立行情观察') in text
        browser=subprocess.run([str(NODE),str(ROOT/configuration.get('browser_script','tests/accept_discovery_navigation_browser.mjs'))],input=json.dumps(dict(base=base,cookie=client.cookie,output=str(output),**configuration.get('browser_options',{}),**case)),capture_output=True,text=True,timeout=90)
        (output/'browser.log').write_text(browser.stdout+browser.stderr);assert browser.returncode==0,'Inspect browser.log'
        record['browser']=json.loads((output/'browser.json').read_text())
        record.update(status='passed',app_skill_same_results=True,repository_imports_denied=True,
            frozen_core_replayed=True,bundled_backend_report_served=True)
    except BaseException as error:
        record.update(status='failed',error=str(error),error_type=type(error).__name__)
        raise
    finally:
        runtime.stop();(output/'receipt.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(dict(status=record['status'],receipt=str(output/'receipt.json')),ensure_ascii=False))


if __name__=='__main__':run()
