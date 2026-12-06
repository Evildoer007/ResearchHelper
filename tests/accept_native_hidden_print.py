"""Actual WebKit/AppKit printing of frozen candidate HTML, without panels."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from PIL import Image, ImageChops, ImageDraw
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.accept_native_workbench_render import RenderRuntime
from tests.accept_current_live_document_reading import PrivateAppClient

from tests.native_pdf_text import pdf_text_key as collection_text_key


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pdf_text_key(value):
    return collection_text_key(value.replace('⺠', '民'))


def inspect_case(folder):
    from pypdf import PdfReader
    blocks = json.loads((folder / 'client-blocks.json').read_text())
    assert blocks and all(block.strip() for block in blocks)
    texts = []
    for variant in ('closed-reader', 'open-reader'):
        pdf = folder / (variant + '.pdf')
        reader = PdfReader(pdf)
        assert len(reader.pages) == 1, f'{pdf.name}: {len(reader.pages)} pages'
        page = reader.pages[0]
        assert abs(float(page.mediabox.width) - 595.28) < 1 and abs(float(page.mediabox.height) - 841.89) < 1
        text = pdf_text_key(page.extract_text())
        missing = [block for block in blocks if pdf_text_key(block) not in text]
        assert not missing, f'{pdf.name} lost client blocks: {missing}'
        texts.append(text)
        subprocess.run(['pdftoppm', '-r', '120', '-singlefile', '-png', str(pdf), str(folder / variant)],
                       check=True, capture_output=True, timeout=60)
    assert texts[0] == texts[1]
    with Image.open(folder / 'closed-reader.png') as closed, Image.open(folder / 'open-reader.png') as opened:
        assert ImageChops.difference(closed, opened).getbbox() is None, 'PDF appearance differs with inspector open'
    return dict(complete_client_blocks_preserved=len(blocks), pages={'closed-reader': 1, 'open-reader': 1},
                a4_portrait=True, identical_renderings=True, popup_does_not_change_printed_text=True)


def contact_sheet(output, keys):
    sheet = Image.new('RGB', (1200, 1180), '#e5e7eb')
    labels = ImageDraw.Draw(sheet)
    for index, key in enumerate(keys):
        x, y = (index % 3) * 400 + 5, (index // 3) * 590 + 8
        with Image.open(output / key / 'closed-reader.png') as page:
            page.thumbnail((390, 550))
            sheet.paste(page, (x, y + 22))
        labels.text((x + 5, y), key, fill='#202020')
    sheet.save(output / 'contact-sheet.png')


def run():
    source_mode = os.environ.get('RESEARCHHELPER_PRINT_SOURCE_ONLY') == '1'
    selected = Path(os.environ['RESEARCHHELPER_CURRENT_RECEIPT']).resolve() if not source_mode else None
    sys.path.insert(0, str(ROOT / 'packaging'))
    from build_current import verify_current_build
    candidate = verify_current_build(selected, ROOT, check_downloads=False) if selected else None
    output = Path(tempfile.mkdtemp(prefix='native-print-collection-', dir=ROOT / 'result/acceptance'))
    record = dict(status='failed', candidate=str(selected) if selected else None, model_calls=0, provider_calls=0,
        foreground_opened=False, production_store_touched=False, physical_job_sent=False,
        cases={}, interactive_print_panel_accepted=False, compiled_native_controller_not_installed_binary=True)
    runtime = RenderRuntime(output, record)
    server = worker = None
    try:
        previous_selected = os.environ.pop('RESEARCHHELPER_CURRENT_RECEIPT', None) if source_mode else None
        try:
            base = runtime.start()
        finally:
            if previous_selected is not None:
                os.environ['RESEARCHHELPER_CURRENT_RECEIPT'] = previous_selected
        client = PrivateAppClient(base)
        assert client.request('api/bootstrap')['execution']['mode'] == 'offline'
        reports = {}
        keys = ('semi', 'ipo', 'broker', 'consumer', 'medicine', 'internet')
        for key in keys:
            folder = output / key
            folder.mkdir()
            route = 'reports/' + key + '.html'
            raw = client.request(route, html=True).encode()
            reports['/' + route] = raw
            (folder / 'candidate-report.html').write_bytes(raw)
            record['cases'][key] = dict(route=route, actual_candidate_report_sha256=hashlib.sha256(raw).hexdigest())

        class FrozenReport(BaseHTTPRequestHandler):
            def do_GET(self):
                raw = reports.get(self.path)
                if raw is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *values):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), FrozenReport)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        spec = importlib.util.spec_from_file_location('print_native_builder', ROOT / 'packaging/app/build_app.py')
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        files = [ROOT / 'products/app/desktop/macos/ResearchHelperApp.swift',
            ROOT / 'packaging/tests/native_hidden_print.swift']
        record['native_sources'] = {str(file.relative_to(ROOT)): digest(file) for file in files}
        with tempfile.TemporaryDirectory(prefix='compile-', dir=output) as directory:
            builder.OUTPUT = Path(directory)
            binary = Path(directory) / 'native-hidden-print'
            result = subprocess.run(['xcrun', 'swiftc', '-parse-as-library', '-DRESEARCHHELPER_NATIVE_UI_TEST',
                *builder.swift_options(), *(str(file) for file in files), '-framework', 'AppKit',
                '-framework', 'WebKit', '-o', str(binary)], capture_output=True, text=True, timeout=120)
            (output / 'compiler.log').write_text(result.stdout + result.stderr)
            assert result.returncode == 0, 'Native helper compilation failed'
            if candidate:
                source = str(files[0].relative_to(ROOT))
                assert record['native_sources'][source] == candidate['source_hashes'][source]
            for key, case in record['cases'].items():
                folder = output / key
                result = subprocess.run([str(binary), f'http://127.0.0.1:{server.server_port}/', str(folder), case['route']],
                    cwd=folder, capture_output=True, text=True, timeout=150)
                (folder / 'native.log').write_text(result.stdout + result.stderr)
                case['native'] = json.loads(result.stdout)
                assert result.returncode == 0 and case['native']['status'] == 'passed', (key, case['native'].get('error'))
            for key, case in record['cases'].items():
                case.update(inspect_case(output / key))
            contact_sheet(output, keys)
        assert all(digest(file) == record['native_sources'][str(file.relative_to(ROOT))] for file in files)
        if selected:
            assert verify_current_build(selected, ROOT, check_downloads=False) == candidate
        record.update(status='pdf_generated_pending_visual_review', actual_saved_report_unchanged=True,
                      print_operations=sum(case['native']['print_operations'] for case in record['cases'].values()))
    except Exception as error:
        record['error'] = str(error)
    finally:
        if server:
            server.shutdown()
            server.server_close()
            worker.join(timeout=3)
        runtime.stop()
        record['fixture_server_stopped'] = worker is None or not worker.is_alive()
        record['compile_workspace_removed'] = not any(output.glob('compile-*'))
        receipt = output / 'receipt.json'
        receipt.write_text(json.dumps(record, ensure_ascii=False, indent=2))
    print(json.dumps(dict(status=record['status'], receipt=str(receipt), error=record.get('error')), ensure_ascii=False))
    return record


if __name__ == '__main__':
    raise SystemExit(0 if run()['status'] == 'pdf_generated_pending_visual_review' else 1)
