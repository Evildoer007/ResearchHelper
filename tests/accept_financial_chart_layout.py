"""Read-only financial chart geometry using a durable frozen presentation sample."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from tests import ROOT
from tests.financial_presentation_fixture import SOURCE, load_content
from researchhelper.report_designer import design
from researchhelper.contracts import fingerprint

NODE=Path('/Users/haoranxu/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(frozen_html=None, content_path=None, *, profile='standard'):
    source=Path(content_path) if content_path else SOURCE
    protected={str(source):digest(source)}
    content=load_content(source)
    output=Path(tempfile.mkdtemp(prefix='financial-chart-layout-',dir=ROOT/'result/acceptance'))
    report=output/'report.html'
    if frozen_html is None:
        report.write_text(design(content,ROOT,profile=profile)['html'])
    else:
        frozen_html=Path(frozen_html)
        protected[str(frozen_html)]=digest(frozen_html)
        shutil.copyfile(frozen_html,report)
    manifest=dict(report=str(report),content=str(source),
        values=[item['value'] for item in content['evidence'] if type(item.get('value')) in (int,float)],
        content_hash=fingerprint(content),profile=profile,source_hashes=protected,
        render_mode='source' if frozen_html is None else 'frozen')
    (output/'input.json').write_text(json.dumps(manifest,ensure_ascii=False))
    completed=subprocess.run([str(NODE),str(ROOT/'tests/accept_financial_chart_layout.mjs')],
        cwd=ROOT,env=dict(os.environ,RESEARCHHELPER_CHART_REVIEW=str(output/'input.json')),
        capture_output=True,text=True,timeout=90)
    (output/'browser.log').write_text(completed.stdout+completed.stderr)
    browser=json.loads((output/'browser-receipt.json').read_text())
    unchanged=all(digest(path)==expected for path,expected in protected.items())
    record=dict(status='scoped_passed' if completed.returncode==0 and unchanged else 'failed',
        render_mode=manifest['render_mode'],browser=browser,source_hashes=protected,
        frozen_content_unchanged=unchanged,model_calls=0,data_requests=0,
        study_reopened=False,app_model_quality_accepted=False)
    target=output/'receipt.json';target.write_text(json.dumps(record,ensure_ascii=False,indent=2))
    print(json.dumps(dict(status=record['status'],receipt=str(target),failures=browser.get('failures'),
                         error=browser.get('error')),ensure_ascii=False),flush=True)
    return record


if __name__=='__main__':
    raise SystemExit(0 if run()['status']=='scoped_passed' else 1)
