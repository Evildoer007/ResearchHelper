"""Eight fixed research entries through the packaged runtime and project Skill."""
from contextlib import closing
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

from tests.research_matrix_skill_fixture import CASE_EXPECTATIONS, verify_case
from researchhelper.contracts import fingerprint
from researchhelper.report_designer import read_presentation_document
from researchhelper.reports import READER_VERSION

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'packaging')]
from build_current import verify_current_build
from skill.install_project_skill import verify_installation


def verify_profiles(key, version, content_digest, pages):
    documents = {}
    for profile, page in pages.items():
        tree, document = read_presentation_document(page)
        assert tree.find('body').get('data-report-variant') == document['profile'] == profile, (key, profile)
        assert (tree.get('data-reader-version') == READER_VERSION
                and document['content_hash'] == content_digest), (key, profile, version)
        documents[profile] = document
    assert documents['standard']['dataset'] == documents['detailed']['dataset'], key
    return documents


def saved_delivery(database, task_id, version):
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as connection:
        row = connection.execute('SELECT content,html,digest FROM deliveries WHERE task_id=? AND version=?',
                                 (task_id, version)).fetchone()
    assert row is not None, (task_id, version)
    return row


def installed_skill_state(installation):
    manifest_hash = verify_installation(installation, preserve_empty_directories=True)
    directories = sorted(path.relative_to(installation).as_posix()
                         for path in installation.rglob('*') if path.is_dir())
    return manifest_hash, directories


def run(selected=None, *, runtime_class=None, output=None):
    if runtime_class is None:
        from tests.accept_native_workbench_render import RenderRuntime
        runtime_class = RenderRuntime
    selected = Path(selected or os.environ['RESEARCHHELPER_CURRENT_RECEIPT']).resolve()
    candidate = verify_current_build(selected, ROOT)
    installation = ROOT / '.skills/researchhelper'
    initial_skill_state = installed_skill_state(installation)
    assert initial_skill_state[0] == candidate['project_skill_installation']['manifest_sha256']
    acceptance = (ROOT / 'result/acceptance').resolve()
    if output is None:
        output = Path(tempfile.mkdtemp(prefix='current-research-matrix-', dir=acceptance))
    else:
        output = Path(output).resolve()
        if not output.is_relative_to(acceptance):
            raise ValueError('验收目录须在ResearchHelper内')
        output.mkdir()
    record = {'status': 'failed', 'candidate': str(selected), 'cases': {}, 'synthetic_only': True,
              'model_calls': 0, 'real_data_requests': 0, 'production_store_touched': False,
              'native_window_opened': False, 'independent_financial_quality': False}
    runtime = runtime_class(output, record)
    try:
        policy = '(version 1)(allow default)(deny network*)'
        policy += '(deny file-write* (subpath ' + json.dumps(str(installation)) + '))'
        for path in (ROOT / 'core', ROOT / 'modules', ROOT / 'products',
                     Path('/Users/haoranxu/Desktop/OptionHelper'), Path('/Users/haoranxu/Desktop/DataFetcher'),
                     Path('/Users/haoranxu/Library/Application Support/ResearchHelper')):
            policy += '(deny file-read* (subpath ' + json.dumps(str(path)) + '))'
        with tempfile.TemporaryDirectory(prefix='independent-skill-', dir=output) as temporary:
            project = Path(temporary)
            worker = subprocess.run(['/usr/bin/sandbox-exec', '-p', policy, sys.executable, '-I', '-B',
                                     str(ROOT / 'tests/research_matrix_skill_fixture.py'), str(installation), str(project)],
                                    cwd=project, env={'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8'},
                                    capture_output=True, text=True, timeout=40)
        record['temporary_skill_project_removed'] = not project.exists()
        (output / 'skill.log').write_text(worker.stdout + worker.stderr)
        assert worker.returncode == 0, worker.stderr[:1000]
        skill = json.loads(worker.stdout)
        assert skill['status'] == 'passed' and skill['installed_engine']
        assert installed_skill_state(installation) == initial_skill_state

        def connect():
            base = runtime.start().rstrip('/')
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            def request(route, payload=None, token=None, *, html=False):
                headers = {'Content-Type': 'application/json', 'Origin': base}
                if token:
                    headers['X-ResearchHelper-Token'] = token
                data = json.dumps(payload).encode() if payload is not None else None
                call = urllib.request.Request(base + route, data=data, headers=headers)
                with opener.open(call, timeout=10) as response:
                    raw = response.read()
                    if html:
                        assert response.headers.get_content_type() == 'text/html', route
                        return raw.decode('utf-8')
                    return json.loads(raw)
            token = request('/api/auth/status')['token']
            request('/api/auth/login', {'account': 'admin', 'password': '66666666'}, token)
            bootstrap = request('/api/bootstrap')
            assert bootstrap['offline'] is True and bootstrap['execution']['mode'] == 'offline'
            return request, token, bootstrap

        request, token, bootstrap = connect()
        database = output / 'store/researchhelper.sqlite3'
        assert bootstrap['tasks'] == []
        for key in CASE_EXPECTATIONS:
            task = request('/api/cases', {'id': key}, token)
            request('/api/tasks/' + task['id'] + '/start',
                    {'expected_execution': {name: bootstrap['execution'][name] for name in ('mode', 'policy_version')}}, token)
            deadline = time.monotonic() + 20
            final = request('/api/tasks/' + task['id'])
            while final['status'] == '运行中' and time.monotonic() < deadline:
                time.sleep(.04)
                final = request('/api/tasks/' + task['id'])
            assert final['status'] == '已完成', final.get('error')
            version = final['version']
            content_json, paper, content_digest = saved_delivery(database, task['id'], version)
            content = json.loads(content_json)
            projection = verify_case(key, final, content, paper)
            assert projection == skill['cases'][key]['projection'], key + ' App/Skill semantic mismatch'
            route = '/api/tasks/' + task['id'] + f'/report/{version}'
            pages = {'standard': request(route, html=True), 'detailed': request(route + '?profile=detailed', html=True)}
            assert pages['standard'] == paper
            assert pages['standard'] != pages['detailed'], key
            documents = verify_profiles(key, version, content_digest, pages)
            profiles = {}
            for profile, page in pages.items():
                assert fingerprint(documents[profile]['dataset']) == skill['cases'][key]['profiles'][profile], (key, profile)
                suffix = '' if profile == 'standard' else '-detailed'
                (output / f'{key}{suffix}.html').write_text(page, encoding='utf-8')
                profiles[profile] = hashlib.sha256(page.encode()).hexdigest()
            record['cases'][key] = {'task_id': task['id'], 'entry': content['entry'], 'intent': content['intent'],
                                    'status': final['status'], 'ledger': final['ledger'], 'content_digest': content_digest,
                                    'html_sha256': profiles['standard'], 'version': version, 'profiles': profiles,
                                    'app_skill_semantics_equal': True}
        runtime.stop()
        request, _, _ = connect()
        for case in record['cases'].values():
            restored = request('/api/tasks/' + case['task_id'])
            assert restored['status'] == case['status'] and restored['ledger'] == case['ledger']
            _, paper, content_digest = saved_delivery(database, case['task_id'], case['version'])
            assert content_digest == case['content_digest'] and hashlib.sha256(paper.encode()).hexdigest() == case['html_sha256']
            route = '/api/tasks/' + case['task_id'] + f"/report/{case['version']}"
            assert hashlib.sha256(request(route, html=True).encode()).hexdigest() == case['profiles']['standard']
            detailed = request(route + '?profile=detailed', html=True)
            assert hashlib.sha256(detailed.encode()).hexdigest() == case['profiles']['detailed']
        assert installed_skill_state(installation) == initial_skill_state
        assert verify_current_build(selected, ROOT) == candidate
        record.update(status='scoped_passed', installed_skill_unchanged=True, offline_restart_verified=True,
                      entries_verified=8, intents_verified=5)
    except Exception as error:
        record['error'] = str(error)
    finally:
        runtime.stop()
        store = output / 'store'
        if record['status'] == 'scoped_passed' and record.get('service_stopped') is True and store.is_dir():
            assert store.resolve() == store and not store.is_symlink()
            shutil.rmtree(store)
        record['temporary_research_removed'] = not store.exists()
        (output / 'receipt.json').write_text(json.dumps(record, ensure_ascii=False, indent=2))
    print(json.dumps({'status': record['status'], 'cases': len(record['cases']),
                      'receipt': str(output / 'receipt.json'), 'error': record.get('error')}, ensure_ascii=False))
    return record


if __name__ == '__main__':
    raise SystemExit(0 if run()['status'] == 'scoped_passed' else 1)
