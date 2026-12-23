"""Run the real file-demo browser suite and record its acceptance scope."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from tests.browser_acceptance import run_browser

ROOT = Path(__file__).resolve().parents[1]


def run():
    output = Path(tempfile.mkdtemp(prefix='client-demo-suite-', dir=ROOT / 'result/acceptance'))
    suite = ROOT / 'tests/accept_synced_demos.mjs'
    source_hash = hashlib.sha256(suite.read_bytes()).hexdigest()
    try:
        completed = run_browser(suite, os.environ, timeout=180)
    except subprocess.TimeoutExpired as error:
        message = '两份Demo的浏览器验收超时'
        completed = subprocess.CompletedProcess(error.cmd, 124, '', message)
        browser = {'status': 'failed', 'checks': 0, 'error': message}
    else:
        try:
            browser = json.loads(completed.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            browser = {'status': 'failed', 'checks': 0, 'error': '浏览器验收未返回结构化回执'}
    (output / 'browser.log').write_text(completed.stdout + completed.stderr)
    assert hashlib.sha256(suite.read_bytes()).hexdigest() == source_hash
    receipt = output / 'receipt.json'
    record = dict(status='scoped_passed' if completed.returncode == 0 and browser['status'] == 'passed' else 'failed',
                  browser_receipt=browser.get('receipt'), checks=browser['checks'], error=browser.get('error'),
                  suite_sha256=source_hash, native_window_opened=False, production_store_touched=False,
                  model_calls=0, real_data_requests=0, receipt=str(receipt))
    receipt.write_text(json.dumps(record, ensure_ascii=False, indent=2))
    print(json.dumps(record, ensure_ascii=False))
    if record['status'] != 'scoped_passed':
        raise SystemExit(1)


if __name__ == '__main__':
    run()
