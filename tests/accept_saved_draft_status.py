"""Read two normally saved, synthetic drafts through a private App service.

Fixture preparation uses the public offline engine in the same temporary Store.
The browser only selects and reads tasks. It never starts a study or changes a
canonical task; actual model and supplier transports are forbidden.
"""
from pathlib import Path
import hashlib
import json
import os
import socket
import subprocess
from unittest.mock import patch

from tests.browser_acceptance import NODE
from tests import ROOT
from tests.accept_native_workbench_render import RenderRuntime


def run(output, *, candidate_path=None):
    from core.bootstrap import configure_imports
    configure_imports()
    from researchhelper.archive import ResearchArchive
    from researchhelper.contracts import fingerprint
    from researchhelper.engine import ResearchAgent

    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    record = dict(status='failed', headless=True, native_window_opened=False,
        production_store_touched=False, real_model_calls=0, real_supplier_calls=0,
        research_started_by_browser=False, synthetic_offline_drafts=2)
    runtime = RenderRuntime(output, record, candidate_path=candidate_path,
        discard_temporary_store=True)
    archive = ResearchArchive(output/'store')
    agent = ResearchAgent(archive, ROOT, offline=True, draft_first=True)
    originals = {}
    try:
        with patch.object(socket.socket, 'connect', side_effect=AssertionError('No external fixture calls')):
            for role in ('admin', 'sales'):
                task = agent.create('离线核对报告保存状态', research_mode='current')
                task.update(owner_account=role, synthetic=True)
                archive.save(task)
                task = agent.start(task['id'], host_result=dict(data_requests=[],
                    draft_report=dict(title='报告保存状态', conclusion='本文仅用于本地界面验收。',
                        logics=[dict(title='保存与研究状态',
                            analysis='已保存正文与研究核验状态分别记录，保存成功不等于核验完成。')],
                        risks=['这是合成验收内容，不是投资研究。'])))
                assert task['status']=='部分完成' and task['delivery']['kind']=='research_draft', task.get('error')
                assert task['ledger']['used']['model_calls']==task['ledger']['used']['data_requests']==0
                original = archive.report(task['id'], task['version'])
                assert hashlib.sha256(original['html'].encode()).hexdigest()==task['delivery']['html_sha256']
                originals[role] = dict(task_id=task['id'], canonical_sha256=fingerprint(task),
                    html_sha256=task['delivery']['html_sha256'], delivery=task['delivery'])
        agent.close_runtime()
        base = runtime.start()
        environment = dict(os.environ, RESEARCHHELPER_PACKAGE_URL=base,
            RESEARCHHELPER_ACCEPTANCE_DIR=str(output),
            RESEARCHHELPER_STATUS_TASKS=json.dumps({role:value['task_id'] for role,value in originals.items()}),
            RESEARCHHELPER_STATUS_ASSET_HASHES=json.dumps({
                str(file.relative_to(ROOT)): hashlib.sha256(file.read_bytes()).hexdigest()
                for file in (ROOT/'products/app/frontend'/name for name in
                    ('workspace.js', 'ui/research-data.js', 'ui/research-process.js'))
            }))
        command = [str(NODE),
            str(ROOT/'tests/accept_saved_draft_status.mjs')]
        call = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=300)
        (output/'browser.log').write_text(call.stdout+'\n'+call.stderr)
        if call.returncode:
            raise RuntimeError('Saved draft browser checks failed; see '+str(output/'browser.log'))
        browser = json.loads((output/'browser.json').read_text())
        assert browser['status']=='scoped_passed'
        for value in originals.values():
            task = archive.get(value['task_id'])
            assert fingerprint(task)==value['canonical_sha256'], 'Browser changed canonical research'
            original = archive.report(task['id'], task['version'])
            assert hashlib.sha256(original['html'].encode()).hexdigest()==value['html_sha256']
        record.update(status='scoped_passed', checks=len(browser['checks']), cases=len(browser['cases']),
            task_and_saved_html_unchanged=True, fixtures=originals)
    except BaseException as error:
        record['error']=str(error)
        raise
    finally:
        agent.close_runtime()
        runtime.stop()
        (output/'receipt.json').write_text(json.dumps(record, ensure_ascii=False, indent=2)+'\n')
    result = dict(status=record['status'], checks=record['checks'], cases=record['cases'],
        receipt=str(output/'receipt.json'))
    print(json.dumps(result))
    return result
