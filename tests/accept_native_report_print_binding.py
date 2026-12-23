"""Offline native File menu with actual App HTML and panel-free AppKit PDFs."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

from tests.browser_acceptance import NODE
from tests import ROOT
from tests.accept_native_hidden_print import pdf_text_key
from tests.accept_native_workbench_render import RenderRuntime
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import context, fingerprint

sys.path.insert(0, str(ROOT/'packaging'))
from accept_current import AppClient


ORIGINAL = '首次研究的冻结结论'
REVISED = '更新研究的新结论'
TESTS = ROOT/'packaging/tests'
SHELL = ROOT/'products/app/desktop/macos/ResearchHelperApp.swift'
FORWARD_HEADERS = {'content-type','content-security-policy','cache-control','x-content-type-options','referrer-policy',
                   'location','x-researchhelper-report'}
EMPTY_ERROR = b'<!doctype html><title>Fixture error page</title><main><h1>Missing edition marker</h1></main>'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def execution_identity(client):
    return {key:client.bootstrap['execution'][key] for key in ('mode','policy_version')}


def wait_for_report(client, ident, version):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        task = client.call('/api/tasks/'+ident)
        if (task.get('delivery') or {}).get('version') == version:
            assert task['ledger']['used']['model_calls']==task['ledger']['used']['data_requests']==0
            return task
        assert task['status'] in ('待开始','运行中'), task.get('error')
        time.sleep(0.05)
    raise RuntimeError('Offline case did not reach the archive')


def load_case(client, name):
    created = client.call('/api/cases', {'id':name})
    client.call('/api/tasks/'+created['id']+'/start', {'expected_execution':execution_identity(client)})
    return wait_for_report(client, created['id'], 1)


def make_two_editions(client, archive):
    cutoff = (datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()
    task = client.call('/api/tasks', dict(question='核对归档版本的实际打印', research_mode='historical', cutoff=cutoff))
    task['synthetic'] = True
    task['messages'][0]['synthetic'] = True
    archive.save(task)
    def send(version, action, title):
        report = dict(title=title, conclusion=title, report_scope='mechanism',
            logics=[dict(title='样本口径和适用范围',
                analysis='先固定观测窗口，再比较同一批研究对象，保留原始依据与适用条件。')])
        client.call('/api/tasks/'+version['id']+'/'+action,
            dict(expected_task=context(version), expected_execution=execution_identity(client),
                 host_result=dict(data_requests=[], draft_report=report)))
    send(task, 'start', ORIGINAL)
    first = wait_for_report(client, task['id'], 1)
    old = archive.report(task['id'], 1)
    send(first, 'update', REVISED)
    return wait_for_report(client, task['id'], 2), old


def print_test_forwarder(base, cookie, target, substitutions, output, observed):
    origin = urlsplit(base)
    assert origin.hostname == '127.0.0.1' and origin.port
    fault = output/'fault.txt'

    class PrintWorkbench(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, headers, body):
            self.send_response(status)
            for key,value in headers:
                self.send_header(key,value)
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):
                pass

        def do_POST(self):
            # Navigation saves account-local view preferences. Keep research
            # writes blocked while exercising the actual preference store.
            if self.path == '/api/workspace-draft':
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 2_000_000:
                    self.respond(400, [], b'')
                    return
                observed['draft_responses'].append(self.forward(self.rfile.read(size)))
                return
            observed['writes'].append(self.path)
            self.respond(405,[],b'')

        def do_GET(self):
            if not self.path.startswith('/') or self.path.startswith('//'):
                self.respond(400,[],b'')
                return
            mode = fault.read_text().strip() if fault.exists() else 'normal'
            substitution = substitutions.get(mode)
            if substitution and self.path == substitution[0]:
                self.record_fault(mode)
                self.forward(replacement=substitution[1])
                return
            if self.path==target and mode=='wrong-document':
                self.record_fault(mode)
                self.forward(replacement=EMPTY_ERROR)
                return
            if self.path==target and mode=='wrong-route':
                self.record_fault(mode)
                self.respond(302,[('Location',target.replace('standard','detailed')),('Cache-Control','no-store')],b'')
                return
            if self.path==target and mode=='slow-document':
                self.record_fault(mode)
                time.sleep(0.8)
            self.forward()

        def record_fault(self, mode):
            observed['faults'].append(mode)
            (output/'fault-hit.txt').write_text(mode)

        def forward(self, body=None, *, replacement=None):
            headers={'Cookie':cookie}
            for name in ('X-ResearchHelper-View', 'X-ResearchHelper-Token', 'X-ResearchHelper-Report-Preview', 'Content-Type'):
                if self.headers.get(name):
                    headers[name] = self.headers[name]
            connection=HTTPConnection(origin.hostname,origin.port,timeout=20)
            try:
                connection.request(self.command,self.path,body=body,headers=headers)
                response=connection.getresponse()
                content=response.read()
                self.respond(response.status,[(key,value) for key,value in response.getheaders()
                    if key.lower() in FORWARD_HEADERS],content if replacement is None else replacement)
                return response.status
            finally:
                connection.close()

    return ThreadingHTTPServer(('127.0.0.1',0), PrintWorkbench)


def verify_pdfs(output, expected_titles):
    from PIL import Image, ImageChops
    from pypdf import PdfReader

    result={}
    for name, title in expected_titles.items():
        path=output/(name+'.pdf')
        pages=PdfReader(path).pages
        text=pdf_text_key(''.join(page.extract_text() or '' for page in pages))
        assert pdf_text_key(title) in text, (name,title)
        assert len(text)>110
        assert all(abs(float(page.mediabox.width)-595.28)<1 and abs(float(page.mediabox.height)-841.89)<1 for page in pages)
        if name=='version-two':
            assert pdf_text_key(ORIGINAL) not in text
        subprocess.run(['pdftoppm','-r','105','-png',str(path),str(output/name)],
            check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=60)
        result[name]=dict(pages=len(pages),bytes=path.stat().st_size,sha256=sha(path),title_present=True,body_characters=len(text))
    with Image.open(output/'custom-1.png') as left, Image.open(output/'default-1.png') as right:
        difference=ImageChops.difference(left.convert('RGB'),right.convert('RGB'))
        assert difference.getbbox()
        pixels = difference.get_flattened_data() if hasattr(difference, 'get_flattened_data') else difference.getdata()
        difference_pixels=sum(pixel!=(0,0,0) for pixel in pixels)
        assert difference_pixels>1000
    return result,difference_pixels


def run(candidate=None, *, output=None, pdf_marker=None):
    acceptance = (ROOT/'result/acceptance').resolve()
    if output is None:
        output = Path(tempfile.mkdtemp(prefix='native-report-print-', dir=acceptance))
    else:
        output = Path(output).resolve()
        if not output.is_relative_to(acceptance):
            raise ValueError('Acceptance output must be inside the ResearchHelper project')
        output.mkdir()
    record=dict(status='failed',candidate=str(candidate) if candidate else None,
        model_calls=0,real_data_requests=0,production_store_touched=False,native_window_opened=False)
    runtime=RenderRuntime(output,record,candidate_path=candidate,discard_temporary_store=True)
    server=worker=None
    observed=dict(faults=[],writes=[],draft_responses=[])
    try:
        base=runtime.start()
        client=AppClient(base)
        archive=ResearchArchive(output/'store')
        updated,first=make_two_editions(client,archive)
        etf=load_case(client,'etf')
        valuation=load_case(client,'value')
        snapshot={task['id']:fingerprint(archive.get(task['id'])) for task in (updated,etf,valuation)}
        frozen=archive.report(etf['id'],1)
        chart_report=archive.report(valuation['id'],1)
        target='/api/tasks/'+etf['id']+'/report/1?profile=standard'
        chart_title=chart_report['content']['title']
        # Inline comparisons also carry the generic binding script. Check the
        # actual figures before using a fixture to exercise chart overrides.
        from lxml import html
        fees=html.fromstring(client.call(target,text=True))
        chart=html.fromstring(client.call('/api/tasks/'+valuation['id']+'/report/1?profile=standard',text=True))
        assert fees.xpath('//main//figure[@data-presentation="inline"]')
        assert not fees.xpath('//main//figure[@data-presentation="chart"]')
        assert chart.xpath('//main//figure[@data-presentation="chart"]') and chart.xpath('//*[@id="rh-publication-document"]')
        update='/api/tasks/'+updated['id']+'/report/'
        substitutions={
            'wrong-profile':(target,client.call(target.replace('standard','detailed'),text=True).encode()),
            'wrong-edition':(update+'2?profile=detailed',client.call(update+'1?profile=detailed',text=True).encode()),
        }
        server=print_test_forwarder(base,client.cookie,target,substitutions,output,observed)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        builder_path=ROOT/'packaging/app/build_app.py'
        spec=importlib.util.spec_from_file_location('print_probe_builder',builder_path)
        builder=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        sources=[SHELL,TESTS/'native_hidden_print.swift',TESTS/'native_print_workspace.swift']
        source_hashes={str(path.relative_to(ROOT)):sha(path) for path in sources}
        if candidate:
            manifest=json.loads(Path(candidate).read_text())
            assert source_hashes[str(SHELL.relative_to(ROOT))]==manifest['source_hashes'][str(SHELL.relative_to(ROOT))]
        with tempfile.TemporaryDirectory(prefix='compile-',dir=output) as temporary:
            builder.OUTPUT=Path(temporary)
            binary=Path(temporary)/'rh-native-print-workspace-probe'
            command=['xcrun','swiftc','-parse-as-library','-DRESEARCHHELPER_NATIVE_UI_TEST','-DRESEARCHHELPER_WORKSPACE_PRINT_TEST',
                *builder.swift_options(),*map(str,sources),'-framework','AppKit','-framework','WebKit','-o',str(binary)]
            compiled=subprocess.run(command,cwd=ROOT,text=True,capture_output=True,timeout=120)
            (output/'compiler.log').write_text(compiled.stdout+compiled.stderr)
            assert compiled.returncode==0,'Native test did not compile'
            if pdf_marker:
                mark=subprocess.run([str(NODE),str(pdf_marker),'--operation-kind','create','--expected-output-count','5','--output-format','pdf'],
                    cwd=output,text=True,capture_output=True,timeout=20)
                (output/'artifact-operation.log').write_text(mark.stdout+mark.stderr)
                assert mark.returncode==0,'PDF operation marker failed'
            policy='(version 1)(allow default)(deny network-outbound)(allow network-outbound (remote ip "localhost:*"))'
            for denied in (Path.home()/'Library/Application Support/ResearchHelper',(Path.home() / 'Desktop/OptionHelper'),
                           (Path.home() / 'Desktop/DataFetcher')):
                policy+='(deny file-read* file-write* (subpath '+json.dumps(str(denied))+'))'
            printed=subprocess.run(['/usr/bin/sandbox-exec','-p',policy,str(binary),'http://127.0.0.1:'+str(server.server_port)+'/',
                str(output),etf['id'],updated['id'],valuation['id']],cwd=output,text=True,capture_output=True,timeout=150)
            (output/'native.log').write_text(printed.stdout+'\n'+printed.stderr)
            assert printed.stdout.strip(),'Native probe did not start; see native.log'
            record['native']=json.loads(printed.stdout)
            assert printed.returncode==0 and record['native']['status']=='passed',record['native'].get('error')
        assert set(observed['faults'])=={'wrong-document','wrong-route','wrong-profile','wrong-edition','slow-document'} and observed['writes']==[]
        assert observed['draft_responses'] and all(status == 200 for status in observed['draft_responses'])
        assert archive.workspace_draft('admin')['revision'] > 0
        assert snapshot=={ident:fingerprint(archive.get(ident)) for ident in snapshot}
        assert archive.report(etf['id'],1)==frozen and archive.report(updated['id'],1)==first
        assert archive.report(valuation['id'],1)==chart_report
        from pypdf import PdfReader
        reader = output/'reader.pdf'
        assert len(''.join(page.extract_text() for page in PdfReader(reader).pages)) > 110
        pdfs,changed=verify_pdfs(output,dict(fees=frozen['content']['title'],custom=chart_title,
                                            default=chart_title,**{'version-two':REVISED}))
        pdfs['reader'] = dict(bytes=reader.stat().st_size,sha256=sha(reader))
        assert source_hashes=={str(path.relative_to(ROOT)):sha(path) for path in sources}
        record.update(status='scoped_passed',source_hashes=source_hashes,pdfs=pdfs,chart_style_raster_pixels_changed=changed,
            checks=len(record['native']['checks']),actual_workbench_loaded=True,pdf_operation_marker_passed=bool(pdf_marker),
            direct_appkit_print_capture=True,
            frozen_report_and_task_unchanged=True)
    except BaseException as error:
        record['error']=str(error)
        raise
    finally:
        if server:
            server.shutdown()
            server.server_close()
            worker.join(timeout=3)
        runtime.stop()
        record.update(control_test_fixture_hits=observed['faults'],workbench_writes=observed['writes'],
                      workspace_draft_responses=observed['draft_responses'])
        record['test_forwarder_closed']=worker is None or not worker.is_alive()
        receipt=output/'receipt.json'
        receipt.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
    return dict(status=record['status'],candidate=record['candidate'],checks=record['checks'],receipt=str(receipt))


if __name__=='__main__':
    selected=os.environ.get('RESEARCHHELPER_CURRENT_RECEIPT')
    print(json.dumps(run(Path(selected) if selected else None, output=os.environ.get('RESEARCHHELPER_PRINT_QA_OUTPUT'),
                         pdf_marker=os.environ.get('RESEARCHHELPER_PDF_OPERATION_MARKER'))))
