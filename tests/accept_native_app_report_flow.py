"""Launch the signed DMG or installed App and operate its UI through accessibility.

Independent tests only: fresh Store, private preferences, owned-process controls,
no production installation, no shared SDK, no JavaScript or response injection.
The first diagnostic pass opens/login/observes and closes without research.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import re
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / 'packaging/tests/native_app_accessibility.swift'


class NativeSessionUnavailable(RuntimeError):
    """An external desktop state, never evidence of a broken App."""


class ActualNativeApp:
    def __init__(self, output, record, candidate, *, installed=False):
        self.output, self.record, self.candidate = output, record, candidate
        self.process = self.log = self.mount = self.binary = None
        self.attached = False
        self.installed = installed
        self.bundle = None
        self.previous_pid = 0
        self.owned_backend_pids = set()
        self.downloads_marker = 'ResearchHelper-QA-' + uuid4().hex[:12]

    def control(self, command, *arguments, check=True):
        values = [str(self.binary), command]
        if command not in ('trusted', 'frontmost', 'session'):
            values.append(str(self.process.pid))
        checked = subprocess.run(values + list(arguments), capture_output=True, text=True, timeout=15)
        result = json.loads(checked.stdout)
        if check and result.get('desktop_unavailable') is True:
            raise NativeSessionUnavailable('macOS交互桌面不可用；未发送输入。')
        if check and checked.returncode:
            label = result.get('selector', arguments[0] if arguments and command in ('press','set','focus','click','open-folder','value') else '')
            code = ' AX'+str(result['code']) if 'code' in result else ''
            raise RuntimeError('native control: ' + result.get('error', command) + ': ' + label + code)
        return result

    def require_interactive_console(self):
        state = self.control('session')
        self.record['desktop_session'] = state
        if state.get('interactive_console') is not True:
            self.record['native_input_unavailable'] = True
            raise NativeSessionUnavailable('macOS交互桌面不可用；锁屏或用户切换时不启动原生验收、不发送输入。')
        return state

    def build_accessibility_probe(self):
        spec = importlib.util.spec_from_file_location('rh_ax_build_options', ROOT / 'packaging/app/build_app.py')
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        probe_directory = self.output / 'compile'
        probe_directory.mkdir()
        binary = probe_directory / 'native-app-accessibility'
        log = self.output / 'compiler.log'
        try:
            with tempfile.TemporaryDirectory(prefix='swift-build-', dir=probe_directory) as workspace, log.open('w') as stream:
                builder.OUTPUT = Path(workspace)
                command = ['xcrun', 'swiftc', *builder.swift_options(), str(PROBE),
                           '-framework', 'AppKit', '-framework', 'ApplicationServices', '-o', str(binary)]
                builder.run_logged(command, cwd=ROOT, stdout=stream, timeout=builder.SWIFT_COMPILE_TIMEOUT_SECONDS)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
            raise RuntimeError(f'Accessibility helper compilation failed. See {log}') from error
        return binary

    def prepare(self, *, probe=None):
        self.binary = self.build_accessibility_probe() if probe is None else probe.resolve(strict=True)
        if self.control('trusted')['trusted'] is not True:
            raise RuntimeError('Accessibility unavailable; no permission popup or global-input fallback')
        self.require_interactive_console()
        self.previous_pid = self.control('frontmost')['pid']
        if self.installed:
            bundle = Path('/Applications/ResearchHelper.app')
            running = subprocess.check_output(['/bin/ps', '-ww', '-axo', 'comm='], text=True).splitlines()
            if str(bundle / 'Contents/MacOS/ResearchHelper') in running:
                raise NativeSessionUnavailable('ResearchHelper已有打开的实例，保留当前用户窗口。')
        else:
            self.mount = self.output / 'mount'
            self.mount.mkdir()
            subprocess.run(['/usr/bin/hdiutil', 'attach', self.candidate['artifacts']['dmg']['path'],
                            '-readonly', '-nobrowse', '-mountpoint', str(self.mount)],
                           check=True, capture_output=True, timeout=30)
            self.attached = True
            bundle = self.mount / 'ResearchHelper.app'
        if self.installed:
            sys.path.insert(0, str(ROOT / 'packaging/app/macos'))
            from install_app import recorded_manifest, verify_bundle
            manifest = recorded_manifest(Path(self.candidate['payload']) / 'candidate.json')
            verify_bundle(bundle, manifest)
        else:
            sys.path.insert(0, str(ROOT / 'maintenance'))
            from candidate_acceptance import verify_mounted_bundle
            verify_mounted_bundle(bundle, self.candidate)
        subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(bundle)],
                       check=True, capture_output=True, timeout=30)
        self.bundle = bundle

    def launch(self):
        self.require_interactive_console()
        # Network denial is appropriate for the backend-only test harness, not
        # its AppKit/WebKit parent and OS services. Native snapshots and file
        # panels must run under the installed App's GUI policy. Financial
        # dispatch remains locked by the private execution policy until the
        # explicitly chosen live case; no supplier credentials are installed.
        policy = '(version 1)(allow default)'
        self.record['normal_native_gui_services_allowed'] = True
        for path in (ROOT / 'core', ROOT / 'modules', ROOT / 'products', Path('/opt/anaconda3'),
                     (Path.home() / 'Desktop/OptionHelper'), (Path.home() / 'Desktop/DataFetcher'),
                     (Path.home() / 'Library/Application Support/ResearchHelper')):
            policy += '(deny file-read* file-write* (subpath ' + json.dumps(str(path)) + '))'
        policy += '(deny file-write* (subpath ' + json.dumps(str(Path.home() / 'Downloads')) + '))'
        installed = json.dumps('/Applications/ResearchHelper.app')
        policy += '(deny file-write* (subpath ' + installed + '))'
        if not self.installed:
            policy += '(deny file-read* (subpath ' + installed + '))'
        preferences = self.output / 'private-preferences'
        preferences.mkdir(exist_ok=True)
        (preferences / 'Downloads' / self.downloads_marker).mkdir(parents=True, exist_ok=True)
        self.log = (self.output / 'native-launch.log').open('a')
        environment = {'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8',
            'RESEARCHHELPER_STORE': str(self.output / 'store'), 'CFFIXED_USER_HOME': str(preferences),
            'PYTHONDONTWRITEBYTECODE': '1'}
        executable = self.bundle / 'Contents/MacOS/ResearchHelper'
        if not executable.is_file():
            raise RuntimeError('Expected actual native App launcher absent')
        self.process = subprocess.Popen(['/usr/bin/sandbox-exec', '-p', policy, str(executable)],
            cwd=self.output, env=environment, stdout=self.log, stderr=self.log)
        self.record.update(actual_packaged_launcher=True, recompiled_shell=False,
                           production_paths_denied=True, script_injected=False, global_input_posted=False)

    def remember_backend_children(self):
        table = subprocess.check_output(['/bin/ps', '-axo', 'pid=,ppid='], text=True)
        pairs = [tuple(map(int, line.split())) for line in table.splitlines()]
        owned = {self.process.pid}
        while True:
            expanded = owned | {pid for pid, parent in pairs if parent in owned}
            if expanded == owned:
                break
            owned = expanded
        self.owned_backend_pids.update(owned - {self.process.pid})
        return owned

    def backend_url(self):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            # Record children even when the listener never becomes available.
            owned = self.remember_backend_children()
            checked = subprocess.run(['/usr/sbin/lsof', '-n', '-P', '-a', '-p', ','.join(map(str, owned)),
                                      '-iTCP', '-sTCP:LISTEN', '-Fn'], capture_output=True, text=True, timeout=8)
            ports = re.findall(r'^n127\.0\.0\.1:(\d+)$', checked.stdout, flags=re.M)
            if len(set(ports)) == 1:
                return 'http://127.0.0.1:' + ports[0] + '/'
            time.sleep(.3)
        raise RuntimeError('Could not locate the owned packaged backend loopback listener')

    def observe(self, label, data=None):
        if data is None:
            data = self.control('snapshot')
        (self.output / (label + '.json')).write_text(json.dumps(data, ensure_ascii=False, indent=2))
        return data

    def _snapshot_while_running(self, selector):
        """A slow WebKit read can be repeated. Input and button actions cannot."""
        try:
            return self.control('snapshot')
        except subprocess.TimeoutExpired:
            if self.process.poll() is not None:
                raise RuntimeError('Actual native App exited before ' + selector) from None
            return None

    def wait_control(self, selector, timeout=30):
        deadline = time.monotonic() + timeout
        data = None
        while time.monotonic() < deadline:
            snapshot = self._snapshot_while_running(selector)
            if snapshot is None:
                continue
            data = snapshot
            if any((any(selector[1:] in item[key] for key in ('id', 'title', 'description')) if selector.startswith('~')
                    else selector in (item['id'], item['title'], item['description'])) and item['enabled']
                   for item in data['items']):
                return data
            if self.process.poll() is not None:
                raise RuntimeError('Actual native App exited before ' + selector)
            time.sleep(.5)
        if data is not None:
            self.observe('failed-' + ('login' if selector == '登录' else 'workspace'), data)
        raise RuntimeError('Actual App control unavailable: ' + selector)

    def login(self):
        """Wait for a restored workspace or the whole usable WebKit form."""
        deadline = time.monotonic() + 35
        submitted = False
        state = None
        while time.monotonic() < deadline:
            snapshot = self._snapshot_while_running('workspace')
            if snapshot is None:
                continue
            state = snapshot
            enabled = [item for item in state['items'] if item.get('enabled', True)]
            buttons = {item[key] for item in enabled if 'AXPress' in item['actions']
                       for key in ('title', 'description')}
            if {'ResChat', 'ResDesk'} <= buttons:
                return state
            fields = {item[key] for item in enabled if item['role'] == 'AXTextField'
                      for key in ('title', 'description')}
            if not submitted and '登录' in buttons and {'账号', '密码'} <= fields:
                # WebKit can rebuild its accessibility tree during the splash
                # transition. Only a missing field is safe to locate again.
                try:
                    self.control('set', '账号', 'admin')
                    self.control('set', '密码', '66666666')
                except RuntimeError as exc:
                    if not str(exc).startswith('native control: input unavailable:'):
                        raise
                else:
                    self.control('press', '登录')
                    submitted = True
            time.sleep(.3)
        if state:
            self.observe('startup-unavailable', state)
        raise RuntimeError('Native startup did not reach the research workspace')

    def press(self, label):
        self.wait_control(label)
        self.control('press', label)

    def capture(self, label, *, frontmost=False):
        self.require_interactive_console()
        import ctypes
        library = ctypes.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
        library.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        if not library.CGPreflightScreenCaptureAccess():
            self.record['window_capture_unavailable'] = True
            return
        windows = [item for item in self.control('snapshot')['windows'] if item['layer'] == 0]
        if not windows:
            return
        window_id = (windows[0] if frontmost else max(windows, key=lambda item: item['bounds'].get('Width', 0)))['id']
        destination = self.output / (label + '.png')
        checked = subprocess.run(['/usr/sbin/screencapture', '-x', '-l', str(window_id), str(destination)],
                                 capture_output=True, timeout=10)
        if checked.returncode == 0 and destination.exists():
            self.record.setdefault('screens', []).append(str(destination))

    def select_report_thread(self, task, *, sidebar_title=None):
        """Find a saved version even when the sidebar changed after export."""
        path = f"/api/tasks/{task['id']}/report/{task['delivery']['version']}"
        state = self.control('snapshot')
        if any(item.get('report_path') == path and item['role'] == 'AXLink'
               and 'AXPress' in item['actions'] and item['enabled'] for item in state['items']):
            return
        title = sidebar_title or task['delivery'].get('title') or task['question'][:18]
        self.press('~' + title)
        # open_report also matches the exact versioned link before pressing it.

    def open_report_window(self, prefix, task):
        """Confirm the actual WebKit heading and version without a service request."""
        delivery = task['delivery']
        path = '/api/tasks/' + task['id'] + '/report/' + str(delivery['version'])
        title = delivery.get('title') or (task.get('draft_report') or {}).get('title') or '研究报告'
        kind = '草稿，' if delivery.get('kind') == 'research_draft' else ''
        label = f'预览，{title}，{kind}版本{delivery["version"]}'
        self.wait_control(label)
        self.control('press-report', path, label)
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            state = self.control('snapshot')
            if (any(item.get('report_path') == path and item['role'] == 'AXWebArea' for item in state['items'])
                    and any(item['role'] == 'AXHeading' and title in (
                        item['title'], item['description'], item.get('value')) for item in state['items'])):
                break
            time.sleep(.35)
        else:
            self.observe(prefix + '-report-unavailable')
            raise RuntimeError('Saved report did not open in actual App WebKit')
        self.observe(prefix + '-report', state)
        self.record[prefix + '_report_path'] = path
        self.capture(prefix + '-report', frontmost=True)
        return path

    def open_report(self, prefix, client, task):
        path = self.open_report_window(prefix, task)
        report = client.request(path.lstrip('/') + '?profile=standard', html=True)
        (self.output / (prefix + '-report.html')).write_text(report)
        self.record[prefix + '_report_sha256'] = hashlib.sha256(report.encode()).hexdigest()
        self.record[prefix + '_report_frozen'] = True
        return report

    def save_panel_file(self, prefix, target):
        """Save the suggested filename in an isolated directory, then collect it."""
        target = Path(target)
        if target.parent.resolve() != self.output.resolve():
            raise RuntimeError('Native save target must stay in the private acceptance folder')
        downloads = self.output / 'private-preferences' / 'Downloads'
        if not downloads.is_dir() or downloads.resolve() != downloads.absolute():
            raise RuntimeError('Isolated Downloads folder unavailable')
        if target.exists() or target.is_symlink():
            raise RuntimeError('Native export target already exists; do not overwrite acceptance evidence')

        def is_private_location(panel):
            items = panel['items']
            if any(item.get('id') == 'GoToWindow' for item in items):
                return False
            folder = any(item.get('id') == 'where popup' and item.get('value') == downloads.name for item in items)
            marker = any(self.downloads_marker in (item.get('title'), item.get('description'), item.get('value'))
                         for item in items)
            return folder and marker

        panel = self.wait_control('saveAsNameTextField')
        if not is_private_location(panel):
            disclosure = 'NS_OPEN_SAVE_DISCLOSURE_TRIANGLE'
            deadline = time.monotonic() + 5
            requested_expansion = False
            while time.monotonic() < deadline:
                if not requested_expansion and any(
                    item.get('id') == disclosure
                    and any(label in item.get('description', '').casefold() for label in ('show more', '显示更多'))
                    for item in panel['items']
                ):
                    self.control('press', disclosure, check=False)
                    requested_expansion = True
                panel = self.control('snapshot')
                if is_private_location(panel):
                    break
                time.sleep(.2)
        if not is_private_location(panel):
            raise RuntimeError('Native panel did not show the private Downloads marker')
        self.observe(prefix + '-save-panel', panel)
        selected = self.wait_control('OKButton')
        if not is_private_location(selected):
            raise RuntimeError('Native panel changed away from the verified private Downloads folder')
        fields = [item.get('value') for item in selected['items'] if item['id'] == 'saveAsNameTextField']
        filename = fields[0] if len(fields) == 1 else None
        if not filename or filename.startswith('.') or Path(filename).name != filename or '\x00' in filename:
            raise RuntimeError('Native panel did not show a safe suggested export filename')
        suffix = target.suffix.lower()
        if not filename.lower().endswith(suffix):
            filename += suffix
        selected_file = downloads / filename
        if selected_file.exists() or selected_file.is_symlink():
            raise RuntimeError('Native export target already exists; do not overwrite acceptance evidence')
        self.observe(prefix + '-save-location', selected)
        try:
            self.control('press', 'OKButton')
        except RuntimeError as error:
            # AppKit can destroy its Save control after writing, before AXPress
            # returns. Do not press it twice; the file and exact-content check
            # below must still prove completion, or this acceptance fails.
            if str(error) != 'native control: press: OKButton AX-25204':
                raise
            self.record['native_save_action_response_lost'] = True
        self.record.update(native_panel_input='isolated_default_downloads_and_filename',
                           native_panel_private_directory_verified=True,
                           native_panel_keyboard_global_events=False)
        deadline = time.monotonic() + 12
        while not selected_file.exists() and time.monotonic() < deadline:
            time.sleep(.2)
        if not selected_file.is_file() or selected_file.is_symlink():
            raise RuntimeError('Native save panel did not write into the isolated Downloads folder')
        # Publish the verified native output without overwriting a file that
        # appeared while the save panel was open.
        os.link(selected_file, target, follow_symlinks=False)
        selected_file.unlink()
        return target

    def export_report(self, prefix, report):
        target = self.output / (prefix + '-export.html')
        if target.exists():
            raise RuntimeError('Native export target already exists; do not overwrite acceptance evidence')
        self.control('activate')
        self.press('导出')
        self.press('HTML')
        self.save_panel_file(prefix, target)
        exported = target.read_bytes()
        if exported != report.encode('utf-8'):
            raise RuntimeError('Native save panel did not export the exact frozen report to the private folder')
        self.record[prefix + '_native_export_sha256'] = hashlib.sha256(exported).hexdigest()

    def close(self):
        restore_previous=False
        if self.process and self.binary and self.binary.exists():
            try:restore_previous=self.control('frontmost')['pid']==self.process.pid
            except (subprocess.SubprocessError,ValueError,KeyError):pass
        if self.process:
            self.remember_backend_children()
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        executable = self.bundle / 'Contents/Resources/backend/researchhelper-server/researchhelper-server' if self.bundle else None
        for pid in self.owned_backend_pids:
            # PyInstaller has a bootloader and a child. Preserve ownership
            # captured before quitting; after a forced UI exit the child may
            # be reparented to launchd. Validate its exact mounted binary again.
            checked = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'comm='],
                                     capture_output=True, text=True, timeout=5)
            if checked.stdout.strip() == str(executable):
                os.kill(pid, 15)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            living = []
            for pid in self.owned_backend_pids:
                checked = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'comm='],
                                         capture_output=True, text=True, timeout=5)
                if checked.stdout.strip() == str(executable):
                    living.append(pid)
            if not living:
                break
            time.sleep(.2)
        if living:
            raise RuntimeError('Owned bundled backend has not stopped; no unrelated process is terminated')
        if self.log:
            self.log.close()
            self.log = None
        if restore_previous and self.previous_pid and self.binary and self.binary.exists():
            subprocess.run([str(self.binary), 'activate', str(self.previous_pid)],
                           capture_output=True, timeout=10)
        self.record['owned_app_stopped'] = not self.process or self.process.poll() is not None
        self.record['owned_backends_stopped'] = True

    def stop(self):
        self.close()
        if self.attached:
            subprocess.run(['/usr/bin/hdiutil', 'detach', str(self.mount)],
                           check=True, capture_output=True, timeout=30)
            self.attached = False
        self.record['mount_detached'] = not self.attached


def run():
    if os.environ.get('RESEARCHHELPER_ALLOW_VISIBLE_ACCEPTANCE') != '1':
        raise RuntimeError('This independent actual-App test requires current visible-window authorization')
    selected = Path(os.environ['RESEARCHHELPER_CURRENT_RECEIPT']).resolve()
    sys.path.insert(0, str(ROOT / 'packaging'))
    from build_current import verify_current_build
    candidate = verify_current_build(selected, ROOT)
    output = Path(tempfile.mkdtemp(prefix='actual-native-report-flow-', dir=ROOT / 'result/acceptance'))
    installed = os.environ.get('RESEARCHHELPER_NATIVE_INSTALLED') == '1'
    record = {'status': 'executing', 'candidate': str(selected), 'checks': [],
              'installed': installed, 'production_store_touched': False, 'model_calls': 0,
              'real_data_requests': 0, 'full_real_research_verified': False,
              'probe_sha256': hashlib.sha256(PROBE.read_bytes()).hexdigest()}
    app = ActualNativeApp(output, record, candidate, installed=installed)
    client = configuration = settings = None
    protected = {}
    task = None
    try:
        app.prepare()
        app.launch()
        login = app.wait_control('登录')
        record['native_window_opened'] = bool(login['windows'])
        app.observe('login')
        app.login()
        app.observe('workspace')
        record['checks'].append('actual signed App launched and logged in through accessibility')
        record['status'] = 'diagnostic_passed'
        if os.environ.get('RESEARCHHELPER_NATIVE_FLOW') in ('offline_report', 'live_report'):
            from tests.accept_current_live_document_reading import PrivateAppClient
            client = PrivateAppClient(app.backend_url())
            boot = client.request('api/bootstrap')
            assert not boot['tasks'] and boot['execution']['mode'] == 'offline'
            app.press('账户与设置，admin')
            app.press('设置中心')
            app.press('存储与导出')
            app.press('合成案例')
            example = next(item for item in boot['cases'] if item['id'] == 'etf')
            app.press('~' + example['title'])
            app.press('发送研究问题')
            deadline = time.monotonic() + 25
            task = None
            while time.monotonic() < deadline:
                tasks = client.request('api/bootstrap')['tasks']
                if tasks and tasks[0]['status'] in ('已完成', '部分完成', '失败', '已取消'):
                    task = tasks[0]
                    break
                time.sleep(.4)
            assert task and task['synthetic'] and task['fixture'] == 'etf'
            record['offline_research_status'] = task['status']
            record['offline_error'] = task.get('error')
            record['offline_gaps'] = task.get('gaps')
            assert task['status'] == '已完成' and task['delivery'], task.get('error') or task.get('gaps')
            record['offline_task_id'] = task['id']
            record['offline_ledger'] = task['ledger']
            record['checks'].append('actual UI selected and ran the labelled offline ETF case')
            report = app.open_report('offline', client, task)
            app.control('close-report', record['offline_report_path'])
            app.press('ResDesk')
            app.press('研究报告')
            app.wait_control('~完整研究报告')
            app.export_report('offline-standard', report)
            app.press('详细报告')
            detail_path = record['offline_report_path'].lstrip('/') + '?profile=detailed'
            detail = client.request(detail_path, html=True)
            assert report != detail
            app.export_report('offline-detailed', detail)
            record['checks'].append('actual native report opened and both frozen HTML editions exported')
            app.control('quit')
            assert app.process.wait(timeout=20) == 0
            record['normal_menu_exit'] = True
            app.close()
            client = None
            app.launch()
            app.login()
            client = PrivateAppClient(app.backend_url())
            reopened = client.request('api/tasks/' + task['id'])
            assert reopened['ledger'] == task['ledger'] and reopened['delivery'] == task['delivery']
            assert client.request('api/tasks/' + task['id'] + '/report', html=True) == report
            assert client.request(detail_path, html=True) == detail
            app.wait_control('详细报告')
            app.press('ResChat')
            app.select_report_thread(reopened, sidebar_title=example['title'])
            app.open_report('restart', client, reopened)
            record['checks'].append('actual App restart preserved the frozen report and budget ledger')
            app.control('quit')
            assert app.process.wait(timeout=20) == 0
            record['normal_exit_after_restart'] = True
            record['status'] = 'offline_report_passed'
        if os.environ.get('RESEARCHHELPER_NATIVE_FLOW') == 'live_report':
            from tests.accept_current_live_document_reading import PRODUCTION, eligible_configuration, file_identity
            sys.path.insert(0, str(ROOT / 'core'))
            from bootstrap import configure_imports
            configure_imports()
            from researchhelper.model import ModelSettings
            protected = {name: file_identity(PRODUCTION / name) for name in
                         ('model-settings.json', 'source-settings.json', 'execution-policy.json')}
            configuration = eligible_configuration(ModelSettings(PRODUCTION).read(private=True))
            settings = ModelSettings(output / 'store')
            client.request('api/settings/model', configuration)
            client.request('api/settings/execution', {'enabled': True, 'confirm': True})
            app.close()
            client = None
            app.launch()
            app.login()
            client = PrivateAppClient(app.backend_url())
            app.press('新建任务')
            app.press('新任务范围与预算')
            app.press('运行预算')
            app.control('set', '数据请求上限', '1')
            app.control('set', '模型调用上限', '5')
            app.control('set', '执行秒数上限', '240')
            app.press('保存设置')
            app.press('关闭')
            question = ('仅解释ETF市场成交价格、基金单位净值和总回报这三个通用概念的区别与用途边界。'
                        '不研究具体基金，不获取行情，不作历史判断，不计算收益，不给买卖建议。')
            app.control('set', '任务要求', question)
            app.press('发送研究问题')
            record['actual_ui_live_question'] = question
            record['model_endpoint_changed'] = False
            record['independent_financial_quality'] = False
            record['max_real_model_calls'] = 4
            deadline = time.monotonic() + 255
            task = None
            while time.monotonic() < deadline:
                current = next((item for item in client.request('api/bootstrap')['tasks']
                                if item['question'] == question and not item['synthetic']), None)
                if current:
                    task = current
                    if current['status'] in ('已完成', '部分完成', '失败', '已取消'):
                        break
                time.sleep(.7)
            assert task and task['question'] == question
            record.update(live_task_id=task['id'], live_research_status=task['status'],
                          live_ledger=task['ledger'], model_calls=task['ledger']['used']['model_calls'],
                          real_data_requests=task['ledger']['used']['data_requests'],
                          live_question_statuses=[{'question': item['question'], 'status': item['status']}
                                                 for item in task['questions']])
            assert 0 < record['model_calls'] <= 4 and record['real_data_requests'] == 0
            app.observe('live-result')
            app.capture('live-result')
            record['live_gaps'] = task.get('gaps')
            record['live_error'] = task.get('error')
            assert task['status'] == '已完成' and task['delivery'], 'Actual UI model research did not fully complete'
            assert all(item['status'] == '已回答' for item in task['questions'] if item['required'])
            report = app.open_report('live', client, task)
            app.export_report('live', report)
            record['checks'].append('ordinary question submitted through actual App used real configured model and delivered')
            record['status'] = 'scoped_passed'
        verify_current_build(selected, ROOT)
    except NativeSessionUnavailable as error:
        record.update(status='not_run_desktop_unavailable', error=str(error))
    except Exception as error:
        record.update(status='failed', error=str(error))
    finally:
        if settings:
            try:
                if client:
                    client.request('api/settings/execution', {'enabled': False, 'confirm': True})
                    client.request('api/settings/model', dict(configuration, api_key='', clear_key=True))
                settings.save(dict(configuration, api_key='', clear_key=True))
                record['probe_credentials_removed'] = not list((output / 'store/credentials').glob('*.secret'))
                from tests.accept_current_live_document_reading import PRODUCTION, file_identity
                record['production_configuration_unchanged'] = all(file_identity(PRODUCTION / name) == value
                                                                    for name, value in protected.items())
            except Exception:
                record.update(status='failed', credential_cleanup_failed=True)
        try:
            app.stop()
        except Exception as error:
            record.update(status='failed', cleanup_error=str(error))
        (output / 'receipt.json').write_text(json.dumps(record, ensure_ascii=False, indent=2))
    print(json.dumps({'status': record['status'], 'receipt': str(output / 'receipt.json'),
                      'error': record.get('error')}, ensure_ascii=False))
    return record


if __name__ == '__main__':
    raise SystemExit(0 if run()['status'] in ('diagnostic_passed', 'offline_report_passed', 'scoped_passed') else 1)
