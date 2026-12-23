"""Check composer selection against a private source service or an exact DMG."""
from pathlib import Path
import hashlib,json,os,subprocess,sys,tempfile
from tests.browser_acceptance import NODE
from tests import ROOT
from tests.accept_native_workbench_render import RenderRuntime

def run(output=None, *, candidate_path=None, browser_program='accept_pending_material_selection.mjs'):
    output=Path(output) if output else Path(tempfile.mkdtemp(prefix='pending-material-ui-',dir=ROOT/'result/acceptance'))
    output.mkdir(exist_ok=True,parents=True)
    browser_script=(ROOT/'tests'/browser_program).resolve()
    assert browser_script.parent==ROOT/'tests' and browser_script.suffix=='.mjs' and browser_script.is_file()
    selected=candidate_path or os.environ.get('RESEARCHHELPER_CURRENT_RECEIPT')
    record=dict(status='failed',browser_program=browser_script.name,browser_sha256=hashlib.sha256(browser_script.read_bytes()).hexdigest(),headless=True,native_window_opened=False,production_store_touched=False,real_model_calls=0,real_supplier_calls=0,research_started=False)
    runtime=RenderRuntime(output,record,candidate_path=selected,discard_temporary_store=True)
    try:
        base=runtime.start()
        environment=dict(os.environ,RESEARCHHELPER_PACKAGE_URL=base,RESEARCHHELPER_ACCEPTANCE_DIR=str(output))
        call=subprocess.run([str(NODE),str(browser_script)],env=environment,capture_output=True,text=True,timeout=300)
        (output/'browser.log').write_text(call.stdout+'\n'+call.stderr)
        if call.returncode:raise RuntimeError('Browser acceptance checks failed; see '+str(output/'browser.log'))
        browser=json.loads((output/'browser.json').read_text());assert browser['status']=='scoped_passed'
        record.update(status='scoped_passed',checks=len(browser['checks']),cases=len(browser['cases']))
    except BaseException as error:
        record['error']=str(error);raise
    finally:
        runtime.stop();(output/'receipt.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
    value=dict(status=record['status'],checks=record['checks'],cases=record['cases'],receipt=str(output/'receipt.json'))
    print(json.dumps(value));return value

if __name__=='__main__':run()
