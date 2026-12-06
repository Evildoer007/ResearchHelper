"""Exercise the packaged backend with a disposable ResearchHelper Store."""
from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import os
import queue
import re
import subprocess
from tempfile import TemporaryDirectory
import threading
from urllib.parse import urlsplit


# Probe paths are retained relative to the two actual temporary roots so the
# receipt remains verifiable after the installer test directory is removed.
LAUNCH_PATHS = {'backend': 'Resources/backend/researchhelper-server/researchhelper-server.exe',
                'store': '独立档案 Store', 'webview_profile': '独立档案 Store/webview2'}
WEBVIEW_VERSION = re.compile(r'[0-9]+(?:\.[0-9]+){3}(?: [A-Za-z]+)?')


def verify_installed_launch(installed, workspace):
    installed = Path(installed).resolve()
    backend = installed / 'Resources/backend/researchhelper-server/researchhelper-server.exe'
    if not backend.is_file():
        raise RuntimeError('临时安装目录缺少研究服务')
    with TemporaryDirectory(prefix='native-launch-', dir=workspace) as folder:
        store = Path(folder).resolve() / '独立档案 Store'
        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith(('RESEARCHHELPER_', 'WEBVIEW2_'))}
        environment['RESEARCHHELPER_STORE'] = str(store)
        result = subprocess.run([str(installed / 'ResearchHelper.exe'), '--check-webview2', '--launch-paths'],
                                cwd=folder, env=environment, capture_output=True, check=True,
                                encoding='utf-8', errors='replace', timeout=30)
        expected = {'backend': backend, 'store': store, 'webview_profile': store / 'webview2'}
        try:
            record = json.loads(result.stdout)
            version = record['runtime_version']
            if (not isinstance(version, str) or not WEBVIEW_VERSION.fullmatch(version)
                    or any(Path(record[key]) != value for key, value in expected.items())):
                raise ValueError
        except (KeyError, TypeError, ValueError) as error:
            raise RuntimeError('安装后的原生程序未返回有效的WebView2版本或隔离启动路径') from error
        paths = {key: Path(record[key]).relative_to(installed if key == 'backend' else folder).as_posix()
                 for key in expected}
        if store.exists():
            raise RuntimeError('原生启动配置检查意外创建了研究档案')
    return {'runtime_version': version, 'relative_paths': paths, 'installed_backend_path_verified': True,
            'isolated_profile_path_verified': True, 'native_window_opened': False}


def _ready_url(lines):
    try:
        ready = json.loads(lines.get(timeout=30))
        url = urlsplit(ready['url'])
        if (ready.get('ready') is not True or url.scheme != 'http' or url.hostname != '127.0.0.1'
                or not url.port or url.username is not None or url.password is not None
                or url.path not in ('', '/') or url.query or url.fragment):
            raise ValueError
    except (queue.Empty, KeyError, TypeError, ValueError) as error:
        raise RuntimeError('包内服务未返回有效回环就绪状态') from error
    return ready['url'].rstrip('/')


def _stop_backend(process):
    """Use the desktop pipe first, then reap an unresponsive verification process."""
    try:
        process.stdin.close()
    except OSError:
        pass
    try:
        return process.wait(timeout=8) == 0
    except subprocess.TimeoutExpired:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                           capture_output=True, check=False, timeout=20)
        else:
            process.kill()
        process.wait(timeout=10)
        return False


@contextmanager
def _running_backend(executable, workspace, environment, log):
    with log.open('w', encoding='utf-8') as errors:
        process = subprocess.Popen([str(executable)], cwd=workspace, env=environment,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True, encoding='utf-8',
            errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        lines = queue.Queue()

        def read_stdout():
            lines.put(process.stdout.readline(65536))
            for _ in process.stdout:
                pass

        reader = threading.Thread(target=read_stdout, daemon=True)
        reader.start()
        try:
            yield _ready_url(lines)
        finally:
            graceful = _stop_backend(process)
            reader.join(timeout=2)
            if not reader.is_alive():
                process.stdout.close()
    if not graceful or reader.is_alive():
        raise RuntimeError('临时安装物的后端未正常退出')


def _saved_reports(client, reports):
    from accept_current import PROFILES, archived_html_sha256, document

    saved = []
    for case in reports:
        task_id = case['task_id']
        route = '/api/tasks/' + task_id
        task = client.call(route)
        delivery = task.get('delivery')
        if not delivery or task.get('batch_settling') or task['version'] != delivery['version']:
            raise RuntimeError('离线案例缺少已保存报告：' + case['case'])
        report_route = route + '/report/' + str(delivery['version'])
        hashes = {'original': archived_html_sha256(client, task_id, delivery)}
        for name in PROFILES:
            html = client.call(report_route + '?profile=' + name, text=True)
            if document(html, name).get('content_hash') != delivery['digest']:
                raise RuntimeError('安装物报告版次与已保存摘要不同：' + case['case'])
            hashes[name] = hashlib.sha256(html.encode('utf-8')).hexdigest()
        saved.append({'case': case['case'], 'task_id': task_id, 'status': task['status'],
                      'version': delivery['version'], 'digest': delivery['digest'],
                      'used': task['ledger']['used'], 'html_sha256': hashes})
    return saved


def verify_backend(executable, resources, workspace, *, reports=False):
    from accept_current import AppClient, accept_app_reports

    workspace = Path(workspace)
    if not Path(executable).is_file() or not Path(resources).is_dir():
        raise RuntimeError('缺少包内服务或报告资源目录')
    workspace.mkdir(parents=True, exist_ok=False)
    environment = {key: value for key,value in os.environ.items()
                   if not key.upper().startswith('RESEARCHHELPER_') and key.upper() not in ('PYTHONPATH', 'PYTHONHOME')}
    environment.update(RESEARCHHELPER_DESKTOP_LIFETIME='stdin',
                       PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    outcome = {'history_cases': 6, 'offline': True, 'production_store_touched': False,
               'native_window_opened': False, 'model_calls': 0, 'real_data_requests': 0}
    with TemporaryDirectory(prefix='store-', dir=workspace) as store:
        environment['RESEARCHHELPER_STORE'] = str(Path(store) / 'research')
        with _running_backend(executable, workspace, environment, workspace / 'backend-stderr.txt') as base:
            client = AppClient(base)
            if client.bootstrap['offline'] is not True or len(client.bootstrap['history']) != outcome['history_cases']:
                raise RuntimeError('安装物离线状态或独立Store检查未通过')
            if 'echarts' not in client.call('/reports/semi.html', text=True):
                raise RuntimeError('安装物缺少离线报告资源')
            if reports:
                outcome['reports'] = accept_app_reports(base, client=client, capture_delivery=True)
                original = _saved_reports(client, outcome['reports'])
        if reports:
            task_ids = [item['task_id'] for item in original]
            with _running_backend(executable, workspace, environment, workspace / 'backend-restart-stderr.txt') as base:
                reopened = _saved_reports(AppClient(base, expected_task_ids=task_ids), outcome['reports'])
                if reopened != original:
                    raise RuntimeError('临时安装物重启后报告版本、内容或用量发生变化')
            outcome['cold_restart_verified'] = True
            outcome['saved_reports'] = original
            outcome['reopened_reports'] = reopened
    return dict(outcome, backend_stopped=True, graceful_shutdown=True, temporary_store_removed=True)


def verify_installed_reports(executable, resources, skill_archive, workspace, root):
    """Check real output from the installed backend and the matching Skill ZIP."""
    from accept_current import accept_skill_reports, verify_report_parity
    from source_snapshot import digest

    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=False)
    app = verify_backend(executable, resources, workspace / 'backend', reports=True)
    app_reports = app.pop('reports')
    archive = {'path': str(skill_archive), 'sha256': digest(skill_archive)}
    with TemporaryDirectory(prefix='skill-', dir=workspace) as folder:
        skill = accept_skill_reports({'platform': 'windows', 'artifacts': {'skill': archive}}, root, Path(folder))
    verify_report_parity(app_reports, skill)
    return app, {'version': 1, 'status': 'passed', 'dataset_parity': True, 'skill_sha256': archive['sha256'],
                 'app_reports': app_reports, 'skill_reports': skill, 'fixtures_only': True}

def verify_installed_receipt(app, reports):
    launch = app.get('installed_launch')
    if (not isinstance(launch, dict) or not isinstance(launch.get('runtime_version'), str)
            or not WEBVIEW_VERSION.fullmatch(launch['runtime_version'])
            or launch.get('relative_paths') != LAUNCH_PATHS or launch.get('native_window_opened') is not False
            or launch.get('installed_backend_path_verified') is not True
            or launch.get('isolated_profile_path_verified') is not True):
        raise RuntimeError('Windows安装物缺少有效的WebView2版本或隔离启动路径回执')
    checks = app.get('backend_checks')
    installed = checks[-1] if isinstance(checks, list) and checks else None
    if (not isinstance(installed, dict) or installed.get('cold_restart_verified') is not True
            or installed.get('graceful_shutdown') is not True):
        raise RuntimeError('Windows安装物缺少正常退出及报告重开验收')
    saved = installed.get('saved_reports')
    reopened = installed.get('reopened_reports')
    # JSON comparison distinguishes booleans from numbers in task versions and usage.
    if (not isinstance(saved, list) or len(saved) != len(reports)
            or json.dumps(saved, sort_keys=True) != json.dumps(reopened, sort_keys=True)):
        raise RuntimeError('Windows重开任务与重启前的报告记录不一致')
    by_case = {row['case']: row for row in reports}
    task_ids = set()
    for row in saved:
        case = row.get('case') if isinstance(row, dict) else None
        if not isinstance(case, str) or case not in by_case:
            raise RuntimeError('Windows重开案例重复或与导出案例不一致')
        exported = by_case.pop(case)
        task_id = row.get('task_id')
        used = row.get('used')
        hashes = row.get('html_sha256')
        if (not isinstance(task_id, str) or not task_id or task_id in task_ids or task_id != exported.get('task_id')
                or row.get('status') != '已完成' or type(row.get('version')) is not int or row['version'] < 1
                or not isinstance(row.get('digest'), str) or not re.fullmatch(r'[0-9a-f]{64}', row['digest'])
                or not isinstance(used, dict) or any(type(used.get(key)) is not int or used[key] != 0
                                                      for key in ('model_calls', 'data_requests'))
                or type(used.get('seconds')) not in (float, int) or not math.isfinite(used['seconds']) or used['seconds'] < 0):
            raise RuntimeError('Windows重开任务缺少有效的状态、版号、报告摘要或离线用量')
        task_ids.add(task_id)
        expected = {item['profile']: item['sha256'] for item in exported['exports'] if item['format'] == 'html'}
        if (not isinstance(hashes, dict) or set(hashes) != {'original', *expected}
                or not isinstance(hashes['original'], str) or not re.fullmatch(r'[0-9a-f]{64}', hashes['original'])
                or any(hashes[name] != value for name, value in expected.items())):
            raise RuntimeError('Windows重开报告与同一任务的两版HTML导出摘要不一致')
        identity = {key: row[key] for key in ('status', 'version', 'digest', 'used')}
        identity['original_html_sha256'] = hashes['original']
        if json.dumps(identity, sort_keys=True) != json.dumps(exported.get('delivery_snapshot'), sort_keys=True):
            raise RuntimeError('Windows重开任务的原始HTML、报告版次或用量与导出时不一致')
