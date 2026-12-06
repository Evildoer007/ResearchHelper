"""Verify a real offline report from one send and audit other dispatch attempts.

Use the real authenticated workspace, task API and material archive in a fresh
offline Store. Only the registered definition case executes past the dispatch
boundary. The remaining cases inspect the payload and attachment receipts.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from tests.accept_native_workbench_render import RenderRuntime
from tests.accept_default_app_need_driven_filings import protected_configuration
from tests.accept_default_app_online_research import archive_snapshot
from tests.accept_default_app_table_financial_research import QUESTION


ROOT = Path(__file__).resolve().parents[1]
NODE = Path('/Users/haoranxu/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')


def run():
    output = Path(tempfile.mkdtemp(prefix='reschat-submission-', dir=ROOT / 'result/acceptance'))
    before_config, before_archive = protected_configuration(), archive_snapshot()
    script = ROOT / 'tests/accept_reschat_submission.mjs'
    before_script = hashlib.sha256(script.read_bytes()).hexdigest()
    record = dict(status='failed', scope='reschat_send_and_offline_report',
                  model_calls=0, data_requests=0, native_window_opened=False,
                  production_store_touched=False, research_accepted=False,
                  bootstrap_mocked=False, facts_or_plan_injected=False,
                  browser=dict(checks=[], cases=[], offline_reports=0), viewports=[])
    try:
        for width, height in ((1440, 900), (390, 844)):
            folder = output / f'{width}x{height}'
            folder.mkdir()
            viewport = dict(width=width, height=height)
            record['viewports'].append(viewport)
            # Composer drafts persist per account across browser contexts.
            runtime = RenderRuntime(folder, viewport, discard_temporary_store=True)
            try:
                environment = dict(os.environ, RESEARCHHELPER_PACKAGE_URL=runtime.start(),
                    RESEARCHHELPER_ACCEPTANCE_DIR=str(folder), RESEARCHHELPER_SUBMISSION_QUESTION=QUESTION,
                    RESEARCHHELPER_SUBMISSION_VIEWPORTS=json.dumps([[width, height]]))
                completed = subprocess.run([str(NODE), str(script)], cwd=ROOT,
                    env=environment, capture_output=True, text=True, timeout=90)
                (folder/'browser.log').write_text(completed.stdout + completed.stderr)
                browser = json.loads((folder/'browser-receipt.json').read_text())
                if completed.returncode or browser['status'] != 'passed':
                    raise RuntimeError(browser.get('error') or 'ResChat浏览器检查失败')
                for key in ('checks','cases'):
                    record['browser'][key].extend(browser[key])
                record['browser']['offline_reports'] += browser['offlineReports']
            finally:
                runtime.stop()
        record['browser']['status'] = 'passed'
        record['status'] = 'scoped_passed'
    except Exception as error:
        record['error'] = str(error)
    finally:
        record.update(configuration_unchanged=before_config == protected_configuration(),
                      production_archive_unchanged=before_archive == archive_snapshot(),
                      test_script_unchanged=before_script == hashlib.sha256(script.read_bytes()).hexdigest())
        if not all(record[key] for key in ('configuration_unchanged',
                                          'production_archive_unchanged', 'test_script_unchanged')):
            record['status'] = 'failed'
        receipt = output / 'receipt.json'
        receipt.write_text(json.dumps(record, ensure_ascii=False, indent=2))
    print(json.dumps(dict(status=record['status'], receipt=str(receipt),
                          checks=len(record.get('browser', {}).get('checks', [])),
                          error=record.get('error')), ensure_ascii=False))
    if record['status'] != 'scoped_passed':
        raise SystemExit(1)
    return record


if __name__ == '__main__':
    run()
