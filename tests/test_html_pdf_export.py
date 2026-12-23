"""The exact saved HTML is printed in an isolated, invisible worker."""
from pathlib import Path
import hashlib,io,json,subprocess,tempfile,unittest
from unittest.mock import patch
from types import SimpleNamespace
from tests import ROOT
from researchhelper.contracts import ContractError
from researchhelper.html_pdf import _normalize_quartz_xref, _searchable_cmap, render_saved_html


class HTMLPDFExportTests(unittest.TestCase):
    def test_copy_text_uses_only_singleton_glyphs_backed_by_original_characters(self):
        mapping = b'<1111><1111><2f00>\n<22><2edb>\n<3333><3335><2f00>\n<4444><4444><0025>'
        self.assertEqual(_searchable_cmap(mapping, '策略逻辑一 风险提示'.encode()),
                         b'<1111><1111><4e00>\n<22><98ce>\n<3333><3335><2f00>\n<4444><4444><0025>')
        for source in ('只有无关文字', '⼀一⻛风'):
            self.assertEqual(_searchable_cmap(mapping, source.encode()), mapping)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.worker=self.root/'app/tools/ResearchHelperHTMLPDF'
        self.worker.parent.mkdir(parents=True);self.worker.write_bytes(b'owned native worker fixture');self.worker.chmod(0o444)
        self.source=self.root/'report.html';self.source.write_text('<main>保留的报告</main>')
        self.raw=self.source.read_bytes();self.sha=hashlib.sha256(self.raw).hexdigest()
        self.state=dict(status='saved',engine='webkit',foreground_opened=False,system_panels_shown=False,physical_job_sent=False)

    def render(self):return render_saved_html(self.source,expected_sha256=self.sha,resources=self.root)

    def success(self,arguments,**options):
        self.arguments=arguments
        print_source = Path(arguments[1])
        self.assertEqual(print_source.parent, Path(arguments[0]).parent)
        self.assertNotEqual(print_source, self.source)
        self.assertEqual(print_source.read_bytes(), self.raw)
        self.assertEqual(options['timeout'],40)
        self.assertNotEqual(Path(arguments[0]),self.worker)
        Path(arguments[2]).write_bytes(b'%PDF-'+b'x'*1200)
        return SimpleNamespace(returncode=0,stdout=json.dumps(self.state),stderr="")

    def test_uses_exact_html_and_private_executable_copy_without_changing_installation(self):
        before=self.worker.stat()
        with patch('researchhelper.html_pdf.subprocess.run',side_effect=self.success):data=self.render()
        self.assertTrue(data.startswith(b'%PDF-'));self.assertEqual(self.source.read_bytes(),self.raw)
        self.assertEqual(self.worker.stat().st_mode,before.st_mode);self.assertEqual(self.worker.read_bytes(),b'owned native worker fixture')
        self.assertFalse(Path(self.arguments[0]).parent.exists())

    def test_changed_html_is_rejected_before_starting_worker(self):
        self.source.write_text('changed')
        with patch('researchhelper.html_pdf.subprocess.run') as run,self.assertRaises(ContractError):self.render()
        run.assert_not_called()

    def test_concurrent_html_change_cannot_be_recorded_as_the_original_pdf(self):
        def changed(arguments,**options):
            result=self.success(arguments,**options);self.source.write_text('changed during conversion');return result
        with patch('researchhelper.html_pdf.subprocess.run',side_effect=changed),self.assertRaises(ContractError):self.render()
        self.assertFalse(Path(self.arguments[0]).parent.exists())

    def test_worker_input_remains_verified_while_the_saved_source_changes(self):
        def read_copy(arguments, **options):
            self.source.write_bytes(b'Content of a different report')
            try:
                return self.success(arguments, **options)
            finally:
                self.source.write_bytes(self.raw)

        with patch('researchhelper.html_pdf.subprocess.run', side_effect=read_copy):
            self.assertTrue(self.render().startswith(b'%PDF-'))
        self.assertFalse(Path(self.arguments[1]).exists())

    def test_non_object_worker_receipt_is_a_report_conversion_failure(self):
        def empty_receipt(arguments, **options):
            result = self.success(arguments, **options)
            result.stdout = '[]'
            return result

        with patch('researchhelper.html_pdf.subprocess.run', side_effect=empty_receipt):
            with self.assertRaisesRegex(ContractError, '可导出同一报告的HTML'):
                self.render()

    def test_worker_failure_or_unrequested_ui_does_not_produce_a_success(self):
        for change in ('failure','foreground_opened','system_panels_shown','physical_job_sent','engine'):
            state=dict(self.state)
            def invalid(arguments,**options):
                result=self.success(arguments,**options)
                if change=='failure':result.returncode=1
                elif change=='engine':state['engine']='other'
                else:state[change]=True
                result.stdout=json.dumps(state);return result
            with self.subTest(change=change),patch('researchhelper.html_pdf.subprocess.run',side_effect=invalid),self.assertRaises(ContractError):self.render()
            self.assertEqual(self.source.read_bytes(),self.raw)

    def test_missing_or_linked_renderer_is_not_silently_replaced_by_a_new_layout(self):
        data=self.worker.read_bytes();self.worker.unlink()
        for linked in (False,True):
            if linked:
                other=self.root/'other';other.write_bytes(data);self.worker.symlink_to(other)
            with patch('researchhelper.html_pdf.subprocess.run') as run,self.assertRaises(ContractError):self.render()
            run.assert_not_called();self.assertEqual(self.source.read_bytes(),self.raw)

    def test_timeout_leaves_the_html_and_removes_temporary_worker(self):
        with patch('researchhelper.html_pdf.subprocess.run',side_effect=subprocess.TimeoutExpired('worker',40)),self.assertRaises(ContractError):self.render()
        self.assertEqual(self.source.read_bytes(),self.raw);self.assertEqual(list(self.root.glob('.pdf-render-*')),[])


class DeveloperRendererCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();(self.root/'products/app/frontend').mkdir(parents=True)
        self.source=self.root/'modules/artifactexporter/assets/macos/HTMLPDF.swift';self.source.parent.mkdir(parents=True);self.source.write_text('current worker source')
        self.worker=self.root/'result/native-tools/ResearchHelperHTMLPDF';self.worker.parent.mkdir(parents=True);self.worker.write_bytes(b'current binary')
        self.meta=self.worker.parent/'renderer.json';self.meta.write_text(json.dumps(dict(sha256=hashlib.sha256(self.worker.read_bytes()).hexdigest(),source_sha256=hashlib.sha256(self.source.read_bytes()).hexdigest())))

    def test_only_matching_binary_and_source_can_supply_developer_pdf(self):
        from researchhelper.html_pdf import renderer_path
        self.assertEqual(renderer_path(self.root),self.worker)
        for change in ('binary','source','metadata'):
            with self.subTest(change=change):
                target={'binary':self.worker,'source':self.source,'metadata':self.meta}[change];original=target.read_bytes();target.write_bytes(b'changed')
                with self.assertRaises(ContractError):renderer_path(self.root)
                target.write_bytes(original)

    def candidate(self):
        import zipfile
        archive=self.root/'skill.zip';binary=b'updated worker';manifest={'files':{'app/tools/ResearchHelperHTMLPDF':hashlib.sha256(binary).hexdigest()}}
        with zipfile.ZipFile(archive,'w') as package:
            package.writestr('researchhelper/manifest.json',json.dumps(manifest));package.writestr('researchhelper/app/tools/ResearchHelperHTMLPDF',binary)
        return dict(platform='macos',artifacts=dict(skill=dict(path=str(archive),sha256=hashlib.sha256(archive.read_bytes()).hexdigest())),source_hashes={'modules/artifactexporter/assets/macos/HTMLPDF.swift':hashlib.sha256(self.source.read_bytes()).hexdigest()})

    def test_build_updates_managed_cache_from_the_recorded_skill(self):
        import sys
        sys.path.insert(0,str(ROOT/'packaging'))
        from build_current import cache_native_renderer
        candidate=self.candidate();result=cache_native_renderer(candidate,self.root,self.root/'candidate.json')
        self.assertEqual(result['status'],'updated');self.assertEqual(self.worker.read_bytes(),b'updated worker')
        from researchhelper.html_pdf import renderer_path
        self.assertEqual(renderer_path(self.root),self.worker)
        self.assertEqual(json.loads(self.meta.read_text())['source_sha256'],candidate['source_hashes']['modules/artifactexporter/assets/macos/HTMLPDF.swift'])

    def test_user_changes_and_changed_source_are_preserved(self):
        import sys
        sys.path.insert(0,str(ROOT/'packaging'))
        from build_current import cache_native_renderer
        candidate=self.candidate();self.worker.write_bytes(b'user change')
        self.assertEqual(cache_native_renderer(candidate,self.root,self.root/'candidate.json')['status'],'preserved_modified_cache')
        self.assertEqual(self.worker.read_bytes(),b'user change')
        self.worker.write_bytes(b'current binary');self.source.write_text('new source')
        with self.assertRaises(RuntimeError):cache_native_renderer(candidate,self.root,self.root/'candidate.json')
        self.assertEqual(self.worker.read_bytes(),b'current binary')


import os,shutil,threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

@unittest.skipUnless(os.environ.get('RESEARCHHELPER_NATIVE_PDF')=='1','Requires the explicitly built macOS worker')
class NativeHTMLPDFTests(unittest.TestCase):
    def test_chinese_copy_and_search_match_the_actual_text_without_normalization(self):
        from pypdf import PdfReader
        words = ['光大证券', '金融创新业务总部', '策略逻辑一', '策略逻辑二', '风险提示',
                 '人民币', '现金转化', '净利润', '2026-11-24', '12.85%']
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'report.html'
            path.write_text('<!doctype html><meta charset="utf-8"><style>body{font:14px "PingFang SC"}</style>'
                            '<main><h2>风险提示</h2>' + ''.join(f'<p>{word}</p>' for word in words) + '</main>')
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            pdf = render_saved_html(path, expected_sha256=digest, resources=ROOT)
            reader = PdfReader(io.BytesIO(pdf), strict=True)
            text = ''.join(page.extract_text() for page in reader.pages)
            for word in words:
                self.assertIn(word, text)
            self.assertEqual(text.count('风险提示'), 2)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def test_archived_source_footer_prints_with_the_final_reading(self):
        from unicodedata import normalize
        from pypdf import PdfReader
        from researchhelper.report_designer import STYLE, TEMPLATE_SCRIPT

        bootstrap = ('/* Offline print-only table groups. Original rows and reading DOM stay intact. */'
                     'window.RHTablePrint={prepare(){}};')
        script = TEMPLATE_SCRIPT.replace('__PAPER_FIGURES__', '[]')
        from itertools import product
        for prefix, workpaper_source in product(('来源', '示例来源'), ('ExchangeDaily', 'Independent filing')):
            with self.subTest(prefix=prefix, workpaper_source=workpaper_source), tempfile.TemporaryDirectory() as temp:
                path = Path(temp)/'report.html'
                path.write_text(f'''<!doctype html><html><head><meta charset="utf-8"><style>
                    body {{ margin:0;font:14px/1.4 sans-serif }}
                    .report-source-line {{border-top:1px solid #bbb;padding-top:3px}}
                    [hidden] {{display:none!important}}
                    {STYLE}</style></head><body class="rh-publication" data-report-variant="detailed">
                    <main><div style="height:1034px">EARLIER RESEARCH</div>
                    <section class="strategy"><div class="logic-detail">
                    <div class="calculation-reading publication-detail-unit"><h3>Calculation</h3>
                    <p>FINAL OBSERVATION 1532.88</p></div>
                    <div class="publication-detail-unit"><h3>原始来源</h3><p>{workpaper_source}</p></div>
                    </div></section><div class="paper-supporting"></div>
                    <footer class="report-source-line"><p>{prefix}：<a href="https://www.sse.com.cn/">ExchangeDaily</a>
                    <a href="#complete-report-data">ReaderControl</a></p></footer></main>
                    <script>{bootstrap}</script><script>{script}</script>
                    <script id="rh-publication-document" type="application/json">{{}}</script></body></html>''')
                frozen = path.read_bytes()
                pdf = PdfReader(io.BytesIO(render_saved_html(path, expected_sha256=hashlib.sha256(frozen).hexdigest(),
                                                            resources=ROOT)))
                text = [normalize('NFKC', page.extract_text()) for page in pdf.pages]
                self.assertIn('FINAL OBSERVATION 1532.88', text[-1])
                self.assertEqual(''.join(text).count('ExchangeDaily'), 1)
                self.assertIn('ExchangeDaily', text[-1])
                self.assertIn(prefix, ''.join(text[-1].split()))
                self.assertNotIn('ReaderControl', ''.join(text))
                if workpaper_source != 'ExchangeDaily':
                    self.assertIn(workpaper_source, text[-1])
                annotations = [ref.get_object() for ref in pdf.pages[-1].get('/Annots', [])]
                links = [link['/A']['/URI'] for link in annotations
                         if '/A' in link and '/URI' in link['/A']]
                self.assertIn('https://www.sse.com.cn/', links)
                self.assertEqual(path.read_bytes(), frozen)

    def test_risk_heading_keeps_opening_lines_while_long_risk_can_split(self):
        from researchhelper.report_designer import RISK_PRINT_STYLE
        from pypdf import PdfReader

        for profile in ('standard', 'detailed'):
            for old_html, height in ((True, 1035), (False, 400)):
                with self.subTest(profile=profile, old_html=old_html), tempfile.TemporaryDirectory() as temp:
                    style = '' if old_html else RISK_PRINT_STYLE
                    text = 'RISKOPEN ' + 'An observation may change. ' * 490 + 'RISKEND'
                    path = Path(temp)/'report.html'
                    path.write_text(f"""<!doctype html><html><head><style>
                        body {{ margin:0;font:14px/1.4 sans-serif }} main {{ width:196mm }}
                        h2 {{ display:flex;font-size:16px;line-height:1.4;margin:0 0 5px }}
                        #risk ul {{ margin:5px 0 }} #risk li {{ break-inside:avoid }}
                        {style}</style></head><body class="rh-publication" data-report-variant="{profile}">
                        <main><div style="height:{height}px">PRIOR</div><section id="risk"><h2>RISKTITLE</h2>
                        <ul><li>{text}</li></ul></section></main>
                        <script id="rh-publication-document" type="application/json">{{}}</script></body></html>""")
                    frozen = path.read_bytes()
                    pdf = render_saved_html(path, expected_sha256=hashlib.sha256(frozen).hexdigest(), resources=ROOT)
                    self.assertEqual(frozen, path.read_bytes())
                    pages = [p.extract_text() for p in PdfReader(io.BytesIO(pdf), strict=True).pages]
                    title = [i for i,p in enumerate(pages) if 'RISKTITLE' in p]
                    self.assertEqual(title, [i for i,p in enumerate(pages) if 'RISKOPEN' in p])
                    self.assertEqual(title, [1 if old_html else 0])
                    self.assertLess(title[0], len(pages)-1)
                    self.assertIn('RISKEND', pages[-1])
                    self.assertIn(''.join(text.split()), ''.join(''.join(pages).split()))

    def test_detailed_observations_leave_room_for_risk_and_source(self):
        from lxml import html
        from pypdf import PdfReader
        from researchhelper.report_designer import DETAILED_PRINT_STYLE, STYLE, TEMPLATE_SCRIPT

        assets = ROOT / 'modules/visualrenderer/assets'
        scaffold = html.document_fromstring((assets / 'report.html').read_text())
        paper_style = scaffold.xpath('//style[@data-paper-scaffold]')[0].text
        pagination = (assets / 'table-pagination.js').read_text()
        chart_script = TEMPLATE_SCRIPT.replace('__PAPER_FIGURES__', '[]')
        rows = ''.join(
            f'<tr><td>OBSERVATION-{number:02d}</td><td>Original value {number}</td></tr>'
            for number in range(40)
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            worker = root / 'app/tools/ResearchHelperHTMLPDF'
            worker.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / 'result/native-tools/ResearchHelperHTMLPDF', worker)
            worker.chmod(0o444)
            source = root / 'report.html'
            source.write_text(f"""<!doctype html><meta charset="utf-8">
<style>{paper_style}{STYLE}{DETAILED_PRINT_STYLE}</style>
<body class="rh-publication" data-report-variant="detailed"><main>
<div class="paper-supporting"><section id="data"><h2>OBSERVATIONS</h2>
<div class="report-data-scroll"><table><thead><tr><th>RECORD</th><th>VALUE</th></tr></thead>
<tbody>{rows}</tbody></table></div></section></div>
<section id="risk" style="min-height:168px"><h2>RISK NOTE</h2><p>Research limitations</p></section>
<footer class="report-source-line">SOURCE NOTE</footer>
</main><script>{pagination}</script><script>{chart_script}</script></body>""")
            artifact = render_saved_html(source, expected_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                                         resources=root)
            pdf = root / 'report.pdf'
            pdf.write_bytes(artifact)
            pages = PdfReader(pdf).pages
            self.assertEqual(len(pages), 1)
            text = pages[0].extract_text()
            for number in range(40):
                self.assertIn(f'OBSERVATION-{number:02d}', text)
            self.assertIn('RISK NOTE', text)
            self.assertIn('SOURCE NOTE', text)

    def test_long_table_keeps_every_row_and_repeats_headers_in_native_pdf(self):
        from researchhelper.report_designer import STYLE,TEMPLATE_SCRIPT
        from pypdf import PdfReader
        from io import BytesIO
        import re
        pagination=(ROOT/'modules/visualrenderer/assets/table-pagination.js').read_text()
        from lxml import html
        scaffold=html.document_fromstring((ROOT/'modules/visualrenderer/assets/report.html').read_text()).xpath('//style[@data-paper-scaffold]')[0].text
        for preceding_height in (0,520):
            with self.subTest(preceding_height=preceding_height),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary).resolve();worker=root/'app/tools/ResearchHelperHTMLPDF';worker.parent.mkdir(parents=True)
                shutil.copyfile(ROOT/'result/native-tools/ResearchHelperHTMLPDF',worker);worker.chmod(0o444)
                rows=''.join('<tr><td>ROW%03dEND</td><td>%s</td></tr>'%(i,'Long observation '+str(i)) for i in range(95))
                source=root/'report.html'
                source.write_text('<!doctype html><meta charset="utf-8"><style>'+scaffold+STYLE+'</style><body class="rh-publication" data-report-variant="detailed"><main><div style="height:'+str(preceding_height)+'px"></div><table><thead><tr><th>RECORDCODE</th><th>OBSERVATION</th></tr></thead><tbody>'+rows+'</tbody></table></main><script>'+pagination+'</script><script>'+TEMPLATE_SCRIPT.replace('__PAPER_FIGURES__','[]')+'</script></body>')
                frozen=source.read_bytes();data=render_saved_html(source,expected_sha256=hashlib.sha256(frozen).hexdigest(),resources=root)
                pdf=root/'report.pdf';pdf.write_bytes(data)
                from lxml import etree
                bbox=etree.fromstring(subprocess.check_output(['/opt/homebrew/bin/pdftotext','-bbox',str(pdf),'-'],stderr=subprocess.DEVNULL))
                pages=bbox.xpath('//*[local-name()="page"]');seen=[];data_pages=0
                for page in pages:
                    words=sorted(page.xpath('.//*[local-name()="word"]'),key=lambda word:(float(word.get('yMin')),float(word.get('xMin'))))
                    records=[word for word in words if re.fullmatch(r'ROW\d{3}END',word.text or '')]
                    seen.extend(int(word.text[3:6]) for word in records)
                    if records:
                        data_pages+=1
                        for label in ('RECORDCODE','OBSERVATION'):
                            header=next((word for word in words if word.text==label),None)
                            self.assertIsNotNone(header);self.assertLess(float(header.get('yMax')),float(records[0].get('yMin')))
                self.assertGreater(data_pages,1);self.assertEqual(seen,list(range(95)));self.assertLessEqual(len(pages),4)
                self.assertEqual(source.read_bytes(),frozen)

    def test_readonly_installation_and_http_websocket_requests_stay_offline(self):
        requests=[]
        class Canary(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path);self.send_response(200);self.end_headers();self.wfile.write(b'remote must not load')
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Canary);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary).resolve();worker=root/'app/tools/ResearchHelperHTMLPDF';worker.parent.mkdir(parents=True)
                shutil.copyfile(ROOT/'result/native-tools/ResearchHelperHTMLPDF',worker);worker.chmod(0o444);before=worker.stat()
                source=root/'report.html';source.write_text('<!doctype html><meta charset="utf-8"><main>离线报告</main><script>fetch("http://127.0.0.1:'+str(server.server_port)+'/http").catch(()=>{});new WebSocket("ws://127.0.0.1:'+str(server.server_port)+'/websocket");</script>')
                frozen=source.read_bytes();data=render_saved_html(source,expected_sha256=hashlib.sha256(frozen).hexdigest(),resources=root)
                self.assertTrue(data.startswith(b'%PDF-'));self.assertEqual(requests,[])
                self.assertEqual(source.read_bytes(),frozen);self.assertEqual(worker.stat().st_mode,before.st_mode)
                self.assertEqual(list(root.glob('.pdf-render-*')),[])
        finally:server.shutdown();server.server_close();thread.join(timeout=3)
        self.assertFalse(thread.is_alive())

class QuartzReferenceTableTests(unittest.TestCase):
    """Synthetic fixed-width table with a real, reachable URI annotation."""

    @staticmethod
    def example(*, missing=True, referred=False, occupied=False, invalid_stream=False, extra_slots=False):
        bodies = [
            b'<< /Type /Catalog /Pages 2 0 R >>',
            b'<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Annots [6 0 R] >>',
            b'(existing object)' if occupied else None,
            b'<< /Producer (macOS Version 15.7.8 Quartz PDFContext) >>',
            b'<< /Type /Annot /Subtype /Link /Rect [1 1 15 15] /A << /S /URI /URI (https://example.invalid/) >> >>']
        if extra_slots:
            bodies.extend([None, b'(retained object)', None])
        if invalid_stream:
            bodies.append(b'<< /Length 3 /Filter /FlateDecode >>\nstream\nabc\nendstream')
        if referred:
            bodies[0] = b'<< /Type /Catalog /Pages 2 0 R /Extra 4 % PDF comment\n0 R >>'
        data = bytearray(b'%PDF-1.3\n')
        entries = [b'0000000000 65535 f \n']
        for number, body in enumerate(bodies, 1):
            offset = len(data)
            if body is not None:
                header = (b'004 % alternative header\n00 obj\n' if number == 4 and occupied == 'alternative'
                          else f'{number} 0 obj\n'.encode())
                data.extend(header + body + b'\nendobj\n')
            if number == 4 or body is None:
                entries.append(b'0000000000 00000 n \n' if missing else b'0000000000 00001 f \n')
            else:
                entries.append(f'{offset:010d} 00000 n \n'.encode())
        if not missing:
            entries[0] = b'0000000004 65535 f \n'
        start = len(data)
        return (bytes(data) + f'xref\n0 {len(entries)}\n'.encode() + b''.join(entries)
                + f'trailer\n<< /Size {len(entries)} '.encode() + b'/Root 1 0 R /Info 5 0 R /ID [<01><02>] >>\n'
                + f'startxref\n{start}\n%%EOF\n'.encode())

    def test_verified_worker_repairs_only_the_free_chain_and_preserves_the_link(self):
        from pypdf import PdfReader
        raw = self.example()
        with patch('researchhelper.html_pdf.sys.platform', 'darwin'), patch('researchhelper.html_pdf.subprocess.run') as verify:
            normalized = _normalize_quartz_xref(raw, Path('/private/worker'))
            verify.assert_called_once_with(['/usr/bin/codesign', '--verify', '--strict', '/private/worker'],
                                           check=True, capture_output=True, timeout=5)
            self.assertEqual(normalized, self.example(missing=False))
            self.assertIs(_normalize_quartz_xref(normalized, Path('/private/worker')), normalized)
            self.assertEqual(verify.call_count, 1)
        for data in (raw, normalized):
            page = PdfReader(io.BytesIO(data), strict=True).pages[0]
            self.assertEqual(list(page.mediabox), [0, 0, 595, 842])
            self.assertEqual(page['/Annots'][0].get_object()['/A']['/URI'], 'https://example.invalid/')

    def test_multiple_quartz_gaps_form_one_free_list_and_preserve_every_live_offset(self):
        from pypdf import PdfReader
        raw = self.example(extra_slots=True)
        with patch('researchhelper.html_pdf.sys.platform', 'darwin'), patch('researchhelper.html_pdf.subprocess.run') as verify:
            fixed = _normalize_quartz_xref(raw, Path('/private/worker'))
            verify.assert_called_once()
            self.assertIs(_normalize_quartz_xref(fixed, Path('/private/worker')), fixed)
        self.assertEqual(len(fixed), len(raw))
        original, table = raw.split(b'xref\n0 10\n')
        entries = table.split(b'trailer\n')[0].splitlines(keepends=True)
        entries[0] = b'0000000004 65535 f \n'
        entries[4] = b'0000000007 00001 f \n'
        entries[7] = b'0000000009 00001 f \n'
        entries[9] = b'0000000000 00001 f \n'
        self.assertEqual(fixed, original + b'xref\n0 10\n' + b''.join(entries) + table[len(entries)*20:])
        page = PdfReader(io.BytesIO(fixed), strict=True).pages[0]
        self.assertEqual(page['/Annots'][0].get_object()['/A']['/URI'], 'https://example.invalid/')

    def test_one_referenced_gap_prevents_any_partial_repair(self):
        raw = self.example(extra_slots=True).replace(b'/ID [', b'/Extra 009 % reserved\n00 R /ID [')
        with patch('researchhelper.html_pdf.sys.platform', 'darwin'), patch('researchhelper.html_pdf.subprocess.run') as verify:
            self.assertIs(_normalize_quartz_xref(raw, Path('/private/worker')), raw)
            verify.assert_not_called()

    def test_damage_and_unsupported_layouts_stay_unchanged(self):
        raw = self.example()
        start = raw.index(b'xref\n0 7\n')
        offset = start + len(b'xref\n0 7\n') + 20
        cases = [self.example(referred=True), self.example(occupied=True), raw[:-7],
                 raw[:offset] + b'0000000001' + raw[offset+10:],
                 raw.replace(b'/Root 1 0 R', b'/Prev 0 /Root 1 0 R'),
                 raw.replace(b'/ID [', b'/ByteRange [0 1 2 3] /ID ['),
                 raw.replace(b'Quartz PDFContext', b'Other  PDFContext'),
                 raw.replace(b'65535 f ', b'00001 f '),
                 # Even a disconnected object with an unusual header rules out repair.
                 self.example(occupied='alternative'), self.example(invalid_stream=True)]
        with patch('researchhelper.html_pdf.sys.platform', 'darwin'), patch('researchhelper.html_pdf.subprocess.run') as check:
            for data in cases:
                with self.subTest(sha256=hashlib.sha256(data).hexdigest()):
                    self.assertIs(_normalize_quartz_xref(data, Path('/private/worker')), data)
            check.assert_not_called()
        with patch('researchhelper.html_pdf.sys.platform', 'darwin'), patch('researchhelper.html_pdf.subprocess.run',
                side_effect=subprocess.CalledProcessError(1, 'codesign')):
            self.assertIs(_normalize_quartz_xref(raw, Path('/private/worker')), raw)
        with patch('researchhelper.html_pdf.sys.platform', 'win32'), patch('researchhelper.html_pdf.subprocess.run') as check:
            self.assertIs(_normalize_quartz_xref(raw, Path('/private/worker')), raw)
            check.assert_not_called()


if __name__=='__main__':unittest.main()
