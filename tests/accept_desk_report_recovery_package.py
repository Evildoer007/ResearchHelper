"""Report-page local save through the actual DMG backend, with no live research.

The first HTTP failure is deliberately fulfilled by the browser harness. The
source companion separately injects a real local archive failure; do not confuse
these two scopes or claim a physical storage fault in the packaged backend.
"""
from pathlib import Path
from unittest.mock import patch
import json, os, subprocess, sys, tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'packaging')]
from core.bootstrap import configure_imports
configure_imports()
from accept_current import AppClient
from tests.browser_acceptance import NODE
from tests.accept_native_workbench_render import RenderRuntime
from researchhelper.engine import ResearchAgent
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import fingerprint

PAPER=dict(title='保存恢复验收',report_scope='fact',conclusion='仅验证已有正文的本地保存。',
    logics=[dict(title='已保留正文',analysis='正文在保存失败后仍应保留。')])

def run(output=None):
    if output is None:
        parent=ROOT/'result/acceptance/report-save-entry-package';parent.mkdir(exist_ok=True)
        output=Path(tempfile.mkdtemp(prefix='package-',dir=parent))
    else:
        output=Path(output).resolve();output.mkdir(parents=True,exist_ok=False)
    selected=Path(os.environ['RESEARCHHELPER_CURRENT_RECEIPT']).resolve()
    record=dict(status='failed',candidate=str(selected),real_model_calls=0,real_supplier_calls=0,
        production_store_touched=False,native_window_opened=False,headless=True,
        seeded_content_origin='source_kernel_controlled_render_failure',
        first_retry_failure='browser_fulfilled_http_500_not_a_packaged_storage_fault')
    runtime=RenderRuntime(output,record,candidate_path=selected,discard_temporary_store=True)
    try:
        base=runtime.start();client=AppClient(base)
        task=client.call('/api/tasks',dict(question='合成验收：恢复已有报告保存',research_mode='current'))
        archive=ResearchArchive(output/'store')
        seed=ResearchAgent(archive,ROOT,offline=True,require_argument_support=True,draft_first=True)
        try:
            task['synthetic']=True;archive.save(task)
            with patch('researchhelper.reports.render',side_effect=OSError('Controlled initial rendering failure')):
                failed=seed.start(task['id'],host_result=dict(data_requests=[],draft_report=PAPER))
            assert failed['status']=='失败' and failed.get('pending_content') and not failed.get('pending_html')
            original=fingerprint(failed['pending_content'])
        finally:seed.close_runtime()
        options=dict(base=client.base,cookie=client.cookie,task_id=task['id'],output=str(output),simulateTransportFailure=True)
        browser=subprocess.run([NODE,str(ROOT/'tests/accept_desk_report_recovery.mjs')],input=json.dumps(options),
            text=True,capture_output=True,cwd=ROOT,timeout=120)
        (output/'browser.log').write_text(browser.stdout+'\n'+browser.stderr)
        assert browser.returncode==0,'Inspect browser.log'
        checked=json.loads((output/'browser.json').read_text());assert checked['status']=='passed'
        final=client.call('/api/tasks/'+task['id']);report=archive.report(task['id'],1)
        assert fingerprint(report['content'])==original
        assert final['ledger']['used']['model_calls']==final['ledger']['used']['data_requests']==0
        assert all(final[key]==failed[key] for key in ('id','version','batch','cutoff','input_hash'))
        assert not final.get('pending_content') and not final.get('pending_html')
        assert len(archive.delivery_versions(task['id']))==1
        record.update(status='scoped_passed',checks=len(checked['checks']),content_preserved=True,
            zero_research_calls=True,task_identity_preserved=True,one_delivery_saved=True)
    except BaseException as error:
        record['error']=str(error);raise
    finally:
        runtime.stop();(output/'receipt.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(status=record['status'],checks=record['checks'],receipt=str(output/'receipt.json'))))

if __name__=='__main__':run()
