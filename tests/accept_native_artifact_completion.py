"""Exercise native save, WebKit feedback and normal exit in an isolated app."""
import importlib.util
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory, mkdtemp
from threading import Thread


ROOT = Path(__file__).resolve().parents[1]


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/artifact-export.js':
            body = (ROOT / 'products/app/frontend/ui/artifact-export.js').read_bytes()
            mime = 'text/javascript'
        else:
            body = b'<!doctype html><html><body>Isolated save fixture</body></html>'
            mime = 'text/html'
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def compile_probe(name, options, directory):
    executable = directory / name
    command = ['xcrun', 'swiftc', '-parse-as-library', '-D', 'RESEARCHHELPER_NATIVE_UI_TEST',
               *options, str(ROOT / 'products/app/desktop/macos/ResearchHelperApp.swift'),
               str(ROOT / f'packaging/tests/{name}.swift'), '-o', str(executable)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=180, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr[:6000])
    return str(executable)


def run():
    acceptance = ROOT / 'result/acceptance'
    acceptance.mkdir(parents=True, exist_ok=True)
    output = Path(mkdtemp(prefix='native-artifact-completion-', dir=acceptance))
    builder_spec = importlib.util.spec_from_file_location('rh_native_builder', ROOT / 'packaging/app/build_app.py')
    builder = importlib.util.module_from_spec(builder_spec)
    builder_spec.loader.exec_module(builder)
    with TemporaryDirectory(prefix='probe-work-', dir=output) as folder:
        work = Path(folder)
        builder.OUTPUT = work
        options = builder.swift_options()
        save_probe = compile_probe('native_artifact_completion', options, work)
        quit_probe = compile_probe('native_quit', options, work)
        with ThreadingHTTPServer(('127.0.0.1', 0), Page) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f'http://127.0.0.1:{server.server_port}/'
                answer = subprocess.run([save_probe, url, str(work)], capture_output=True,
                                        text=True, timeout=60, check=False)
            finally:
                server.shutdown()
                worker.join(timeout=2)
        if answer.returncode:
            raise RuntimeError((answer.stdout + '\n' + answer.stderr)[-6000:])
        receipt = json.loads((work / 'native-save-receipt.json').read_text())
        assert receipt['status'] == 'passed'
        exports = output / 'confirmed-exports'
        exports.mkdir()
        receipt['quit'] = []
        for arguments in ([], ['deadline'], [str(exports)]):
            result = subprocess.run([quit_probe, *arguments], capture_output=True,
                                    text=True, timeout=15, check=True)
            record = json.loads(result.stdout.strip())
            if record['status'] != 'passed':
                raise RuntimeError(f'Native quit failed: {record}')
            receipt['quit'].append(record)
    (output / 'receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': receipt['status'], 'checks': len(receipt['checks']),
                      'quit_checks': len(receipt['quit']), 'receipt': str(output / 'receipt.json'),
                      'model_calls': 0, 'data_requests': 0}, ensure_ascii=False))


if __name__ == '__main__':
    run()
