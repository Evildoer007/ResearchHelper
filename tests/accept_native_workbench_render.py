"""Actual native WebKit snapshots with disposable accounts and offline research."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
OH = Path('/Users/haoranxu/Desktop/OptionHelper')
OFFLINE_APP_SERVER_SANDBOX = ('(version 1)(allow default)(deny network*)'
    '(allow network-bind (local ip "localhost:*"))'
    '(allow network-inbound (local ip "localhost:*"))')


def verify_shared_style(name, actual, reference):
    """Require the shared CSS with exact RH startup, artwork and layout adaptations.

    This comparison never removes arbitrary selectors or ignores animations
    generally. The inactive-WebKit fix is verified before reconstructing the
    unchanged upstream startup rules. The mark and dark tile URLs are exact brand
    substitutions. Chat spacing and width use the same 820px token; every
    other byte must still match OH.
    """
    adaptations=[]
    branding=[]
    layout=[]
    normalized=actual
    if name=='styles.css':
        replacements=[
            ('body.workspace-body:not(.workspace-body--initializing)::before { display: none; }\n\n',''),
            ('.workspace-shell[data-initializing="false"] {\n'
             '  /* Reading must remain visible when WebKit suspends an inactive timeline. */\n'
             '  visibility: visible;\n  opacity: 1;\n}',
             '.workspace-shell[data-initializing="false"] {\n'
             '  animation: workspace-shell-reveal .18s cubic-bezier(.16, 1, .3, 1) both;\n}\n\n'
             '@keyframes workspace-shell-reveal {\n  from { opacity: 0; }\n  to { opacity: 1; }\n}'),
            ('@media (prefers-reduced-motion: reduce) {\n'
             '  body.workspace-body::before {\n    transition: none;\n  }\n\n}',
             '@media (prefers-reduced-motion: reduce) {\n'
             '  body.workspace-body::before {\n    transition: none;\n  }\n\n'
             '  .workspace-shell[data-initializing="false"] {\n    animation: none;\n  }\n}')]
        for before,after in replacements:
            if normalized.count(before)!=1:
                raise RuntimeError('RH startup adaptation changed: '+name)
            normalized=normalized.replace(before,after,1)
        adaptations=['hide_completed_startup_mark','visible_inactive_webkit_shell','no_shell_reveal_timeline']
        if 'width: min(336px, 49vw);' in reference:
            for own, upstream in (
                    ('\n\n.login-splash[data-demo-startup] { z-index: 1100; }', ''),
                    ('width: min(367.127989px, 53.539457vw);', 'width: min(336px, 49vw);'),
                    ('html[data-theme="dark"] .login-splash__fallback-logo [id$="-word-research"],\n'
                     'html[data-theme="dark"] .login-splash__fallback-logo [id$="-word-helper"] { fill: #e8eaed; }\n\n', '')):
                if normalized.count(own) != 1:
                    raise RuntimeError('RH login artwork adaptation changed: ' + name)
                normalized=normalized.replace(own,upstream,1)
            branding=['researchhelper_wordmark_ratio','researchhelper_dark_wordmark']
            adaptations.append('demo_startup_stacking')
    artwork={
        'styles.css':('url("../brand.svg")','url("/app/assets/icons/optionhelper-mark.svg")','supplied_researchhelper_mark'),
        'theme-overrides.css':('content: url("../app-icon-dark.svg");','content: url("/capability/assets/icons/optionhelper-app-icon-tile-dark.svg");','supplied_researchhelper_dark_tile')}
    if name in artwork:
        own,upstream,identifier=artwork[name]
        if upstream in reference:
            if reference.count(upstream)!=1 or normalized.count(own)!=1 or upstream in normalized:
                raise RuntimeError('RH artwork adaptation changed: '+name)
            normalized=normalized.replace(own,upstream,1)
            branding.append(identifier)
    if name=='refinement.css' and normalized!=reference:
        if normalized.count('--conversation-column-max: 820px;')!=1:
            raise RuntimeError('RH Chat column width token changed: '+name)
        padding='  padding-inline: max(22px, calc((100% - var(--conversation-column-max)) / 2));'
        composer='''[data-mode="chat"] .assistant-region .composer {
  width: min(var(--conversation-column-max), calc(100% - 28px));
}'''
        for own,upstream in (
            (padding,'  padding-right: max(22px, calc((100% - 820px) / 2));\n'
                '  padding-left: max(22px, calc((100% - 820px) / 2));'),
            (composer,'[data-mode="chat"] .assistant-region .composer { width: min(820px, calc(100% - 28px)); }'),
        ):
            if normalized.count(own)!=1:
                raise RuntimeError('RH Chat width adaptation changed: '+name)
            normalized=normalized.replace(own,upstream,1)
        layout=['chat_column_uses_820px_token']
    portal_selectors = {
        'refinement.css': (':is(body, .workspace-rail) > .task-menu', ':is(body, .mobile-task-drawer) > .task-menu'),
        'theme-overrides.css': ('.workspace-rail > .task-menu .task-menu__action--danger',
                                '.mobile-task-drawer > .task-menu .task-menu__action--danger'),
    }
    if name in portal_selectors:
        own, upstream = portal_selectors[name]
        count = reference.count(upstream)
        if count:
            if normalized.count(own) != count:
                raise RuntimeError('RH mobile task menu portal adaptation changed: ' + name)
            normalized=normalized.replace(own,upstream)
            layout.append('mobile_menu_uses_researchhelper_rail')
    if normalized!=reference:
        raise RuntimeError('OH shared CSS drift outside reviewed RH adaptations: '+name)
    return dict(shared_rules_identical=True,raw_files_identical=actual==reference,
                startup_adaptations=adaptations,branding_adaptations=branding,layout_adaptations=layout)


def wait_for_bundled_service(process, error_log, *, timeout=20, max_bytes=4096):
    """Read one bounded readiness line without blocking on a partial write.

    Only the fixed loopback origin is accepted. Logs and protocol payloads may
    contain sensitive details, so failures point to the local log instead of
    echoing the raw line or stderr.
    """
    deadline=time.monotonic()+timeout
    buffered=bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0 or not selector.select(timeout=remaining):
                raise RuntimeError('Bundled service did not report readiness within the deadline; see '+str(error_log))
            chunk=os.read(process.stdout.fileno(),min(4096,max_bytes+1-len(buffered)))
            if not chunk:
                raise RuntimeError('Bundled service closed readiness output before reporting its origin; see '+str(error_log))
            buffered.extend(chunk)
            line,separator,_=buffered.partition(b'\n')
            if len(line)>max_bytes:
                raise RuntimeError('Bundled service readiness line exceeds the limit; see '+str(error_log))
            if not separator:continue
            try:
                message=json.loads(line)
                origin=message.get('url') if isinstance(message,dict) else None
                parsed=urlsplit(origin) if isinstance(origin,str) else None
                valid=bool(parsed and parsed.scheme=='http' and parsed.hostname=='127.0.0.1'
                    and parsed.port and 0<parsed.port<65536 and parsed.username is None and parsed.password is None
                    and parsed.path in ('','/') and not parsed.query and not parsed.fragment)
            except (ValueError,UnicodeError):
                valid=False
            if not valid:
                raise RuntimeError('Bundled service returned an invalid loopback readiness message; see '+str(error_log))
            return 'http://127.0.0.1:'+str(parsed.port)


class RenderRuntime:
    """Source mode or an explicitly selected read-only DMG; both use a fresh Store."""
    def __init__(self, output, record, *, candidate_path=None, discard_temporary_store=False):
        self.output, self.record = output, record
        self.candidate_path = candidate_path
        self.discard_temporary_store = discard_temporary_store
        self.store_owned = not (output / 'store').exists()
        self.service = self.worker = self.process = self.errors = self.mount_folder = None
        self.mount = None
        self.attached = False

    def verify_candidate(self, selected):
        from build_current import verify_current_build
        return verify_current_build(selected, ROOT, check_downloads=False)

    def start(self):
        selected = self.candidate_path or os.environ.get('RESEARCHHELPER_CURRENT_RECEIPT')
        if not selected:
            from core.bootstrap import configure_imports
            configure_imports()
            from researchhelper.service import make_server
            self.service = make_server(self.output / 'store', offline=True, authentication=True,
                                       preset_accounts=True, runtime_configurable=True)
            self.worker = threading.Thread(target=self.service.serve_forever, daemon=True)
            self.worker.start()
            self.record['backend_mode'] = 'development_source'
            return 'http://127.0.0.1:' + str(self.service.server_port) + '/'
        sys.path.insert(0, str(ROOT / 'packaging'))
        sys.path.insert(0, str(ROOT / 'maintenance'))
        from candidate_acceptance import verify_mounted_bundle
        candidate = self.verify_candidate(selected)
        self.record.update(candidate=str(Path(selected).resolve()), backend_mode='readonly_dmg',
                           installed=False, bundled_backend_isolated=True)
        self.mount_folder = tempfile.TemporaryDirectory(prefix='mount-', dir=self.output)
        self.mount = Path(self.mount_folder.name)
        subprocess.run(['/usr/bin/hdiutil', 'attach', candidate['artifacts']['dmg']['path'],
                        '-readonly', '-nobrowse', '-mountpoint', str(self.mount)],
                       check=True, capture_output=True, timeout=30)
        self.attached = True
        bundle = self.mount / 'ResearchHelper.app'
        verify_mounted_bundle(bundle, candidate)
        subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(bundle)],
                       check=True, capture_output=True, timeout=30)
        self.record['signature_verified'] = True
        policy = OFFLINE_APP_SERVER_SANDBOX
        for denied in [ROOT / 'core', ROOT / 'modules', ROOT / 'products', Path('/opt/anaconda3'), OH,
                       Path('/Users/haoranxu/Desktop/DataFetcher')]:
            policy += '(deny file-read* (subpath ' + json.dumps(str(denied)) + '))'
        executable = bundle / 'Contents/Resources/backend/researchhelper-server/researchhelper-server'
        self.errors = (self.output / 'backend.log').open('w')
        environment = {'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8',
                       'RESEARCHHELPER_STORE': str(self.output / 'store'),
                       'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONTZPATH': str(self.output / 'no-system-tzdata')}
        self.process = subprocess.Popen(['/usr/bin/sandbox-exec', '-p', policy, str(executable)],
                                        cwd=self.output, env=environment, stdout=subprocess.PIPE, stderr=self.errors)
        base=wait_for_bundled_service(self.process,self.output/'backend.log')
        return base+'/'

    def stop(self):
        if self.service:
            self.service.shutdown()
            self.service.server_close()
            self.worker.join(timeout=3)
            self.record['service_stopped'] = not self.worker.is_alive()
        if self.process:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            self.process.stdout.close()
            self.record['service_stopped'] = self.process.poll() is not None
        if self.errors:
            self.errors.close()
        if self.attached:
            subprocess.run(['/usr/bin/hdiutil', 'detach', str(self.mount)], check=True, capture_output=True, timeout=30)
            self.attached = False
        self.record['mount_detached'] = not self.attached
        if self.mount_folder:
            self.mount_folder.cleanup()
        # Opt in only for reproducible synthetic/host fixtures. Failed stores
        # and any store which predated this runtime remain available to inspect.
        store = self.output / 'store'
        if (self.discard_temporary_store and self.store_owned
                and self.record.get('status') in ('scoped_passed', 'passed')
                and self.record.get('service_stopped') is True):
            if store.is_dir() and not store.is_symlink() and store.resolve().parent == self.output.resolve():
                shutil.rmtree(store)
            self.record['temporary_research_removed'] = not store.exists()


def run():
    output = Path(tempfile.mkdtemp(prefix='native-render-', dir=ROOT / 'result/acceptance'))
    record = {'status': 'failed', 'native_window_opened': False, 'system_dialog_presented': False,
              'production_store_touched': False, 'model_calls': 0, 'real_data_requests': 0,
              'actual_webkit_pixels': False, 'system_titlebar_pixels': False,
              'compiled_native_controller': False,
              'finite_animations_finished_for_capture': True}
    runtime = RenderRuntime(output, record, discard_temporary_store=True)
    try:
        base = runtime.start()
        references = [OH / 'products/app/frontend/shared' / name for name in ('styles.css', 'refinement.css', 'theme-overrides.css', 'choice-controls.css')]
        references += [OH / 'products/app/frontend/optchat/index.html', OH / 'products/app/desktop/macos/OptionHelperApp.swift']
        record['oh_reference_hashes'] = {str(file): hashlib.sha256(file.read_bytes()).hexdigest() for file in references}
        record['shared_style_comparison']={file.name:verify_shared_style(file.name,
            (ROOT/'products/app/frontend/ui'/file.name).read_text(),file.read_text()) for file in references[:4]}
        files = [ROOT / 'products/app/desktop/macos/ResearchHelperApp.swift', ROOT / 'packaging/tests/native_workbench_render.swift']
        files += sorted(file for file in (ROOT / 'products/app/frontend').rglob('*') if file.is_file())
        record['source_hashes'] = {str(file.relative_to(ROOT)): hashlib.sha256(file.read_bytes()).hexdigest() for file in files}
        spec = importlib.util.spec_from_file_location('rh_native_builder', ROOT / 'packaging/app/build_app.py')
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        with tempfile.TemporaryDirectory(prefix='compile-', dir=output) as directory:
            builder.OUTPUT = Path(directory)
            binary = Path(directory) / 'native-render-probe'
            command = ['xcrun', 'swiftc', '-parse-as-library', '-DRESEARCHHELPER_NATIVE_UI_TEST', *builder.swift_options(),
                       str(files[0]), str(files[1]), '-framework', 'AppKit', '-framework', 'WebKit', '-o', str(binary)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=120)
            (output / 'compiler.log').write_text(result.stdout + result.stderr)
            if result.returncode:
                raise RuntimeError('Native render compilation failed; see compiler.log')
            record['compiled_native_controller']=True
            result = subprocess.run([str(binary), base, str(output)], capture_output=True, text=True, timeout=180)
            (output / 'probe.log').write_text(result.stdout + '\n' + result.stderr)
            record.update(json.loads(result.stdout))
            record['actual_webkit_pixels'] = bool(record.get('screens'))
            if result.returncode:
                raise RuntimeError(record.get('error', 'Native render failed'))
        if any(hashlib.sha256(Path(file).read_bytes()).hexdigest() != digest for file, digest in record['oh_reference_hashes'].items()):
            raise RuntimeError('OH reference changed during comparison')
        if any(hashlib.sha256((ROOT / file).read_bytes()).hexdigest() != digest for file, digest in record['source_hashes'].items()):
            raise RuntimeError('RH render source changed during comparison')
        if record.get('candidate'):
            from build_current import verify_current_build
            candidate = verify_current_build(record['candidate'], ROOT)
            for name, digest in candidate['source_hashes'].items():
                if name in record['source_hashes'] and record['source_hashes'][name] != digest:
                    raise RuntimeError('Native rendered source does not match candidate: ' + name)
    except Exception as error:
        record.update(status='failed', error=str(error))
    finally:
        try:
            runtime.stop()
        except Exception as error:
            record.update(status='failed', cleanup_error=str(error))
        record.update(compile_workspace_removed=not any(output.glob('compile-*')))
        (output / 'receipt.json').write_text(json.dumps(record, ensure_ascii=False, indent=2))
    print(json.dumps({'status': record['status'], 'checks': len(record.get('checks', [])), 'screens': len(record.get('screens', [])),
                      'receipt': str(output / 'receipt.json'), 'error': record.get('error')}, ensure_ascii=False))
    if record['status'] != 'passed':
        raise SystemExit(1)


if __name__ == '__main__':
    run()
