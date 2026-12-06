"""Build ordering, failed acceptance, isolation and actual offline report flow."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json,os,sys,threading,unittest
from tests import ROOT
sys.path.insert(0,str(ROOT/'packaging'))
import build_current as delivery
import accept_current as acceptance

class BuildThenAcceptTests(unittest.TestCase):
    def test_build_then_accept_then_update_skill(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);payload=root/'result/build-candidates/current';payload.mkdir(parents=True)
            report=root/'acceptance.json';report.write_text('{}');events=[]
            def build(*args,**kwargs):
                self.assertFalse(kwargs['install_skill']);events.append('build');return {'payload':str(payload)}
            def accept(*args):events.append('accept');return {'status':'scoped_passed','receipt':str(report)}
            def install(*args):events.append('skill');return {'status':'installed'}
            with patch.object(delivery,'build_current',side_effect=build),patch.object(acceptance,'accept_current',side_effect=accept),patch.object(delivery,'update_project_skill',side_effect=install),patch.object(delivery,'verify_current_build',return_value={'status':'built_local_candidate'}):
                result=delivery.build_and_accept(root)
            self.assertEqual(events,['build','accept','skill']);self.assertEqual(result['postbuild_acceptance']['status'],'scoped_passed')
    def test_acceptance_failure_never_updates_skill(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            with patch.object(delivery,'build_current',return_value={'payload':str(root)}),patch.object(acceptance,'accept_current',side_effect=RuntimeError('report failed')),patch.object(delivery,'update_project_skill') as install:
                with self.assertRaisesRegex(RuntimeError,'report failed'):delivery.build_and_accept(root)
                install.assert_not_called()
    def test_package_failure_closes_runtime_and_preserves_failed_receipt(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);(root/'result/acceptance').mkdir(parents=True);selected=root/'result/build-candidates/current/candidate.json';selected.parent.mkdir(parents=True)
            candidate={'platform':'macos','manifest_sha256':'a','payload':str(selected.parent)};stopped=[]
            class FakeRuntime:
                def __init__(self,workspace,record):self.mount=workspace
                def start(self):return 'http://127.0.0.1:1/'
                def stop(self):stopped.append(True)
            prior=os.environ.get('RESEARCHHELPER_CURRENT_RECEIPT')
            with patch.object(acceptance,'verify_current_build',return_value=candidate),patch('tests.accept_native_workbench_render.RenderRuntime',FakeRuntime),patch.object(acceptance,'accept_package',side_effect=RuntimeError('bad package')),patch.object(acceptance,'accept_app_reports') as app,patch.object(acceptance,'accept_skill_reports') as skill:
                with self.assertRaisesRegex(RuntimeError,'bad package'):acceptance.accept_current(selected,root)
                app.assert_not_called();skill.assert_not_called()
            self.assertEqual(stopped,[True]);self.assertEqual(os.environ.get('RESEARCHHELPER_CURRENT_RECEIPT'),prior)
            receipt=next((root/'result/acceptance').glob('postbuild-*/receipt.json'));self.assertEqual(json.loads(receipt.read_text())['status'],'failed')
    def test_isolated_python_resolves_this_checkout_acceptance_modules(self):
        import subprocess
        program = (f"import sys,importlib.util;sys.path.insert(0,{str(ROOT / 'packaging')!r});"
                   "import build_current;"
                   f"assert importlib.util.find_spec('tests.accept_native_workbench_render').origin=={str(ROOT / 'tests/accept_native_workbench_render.py')!r}")
        subprocess.run([sys.executable,'-I','-B','-c',program],check=True,capture_output=True,text=True,timeout=15)
    def test_unknown_or_empty_report_document_is_rejected(self):
        for source in ('<main></main>','<main></main><main></main>'):
            with self.assertRaises(RuntimeError):acceptance.document(source,'standard')
    def test_skill_worker_is_valid_python_and_uses_shipped_cases(self):
        compile(acceptance.SKILL_WORKER,'skill-acceptance-worker','exec')
        self.assertNotIn('one-sentence-research',acceptance.SKILL_WORKER)
        self.assertNotIn('DataSettings',acceptance.SKILL_WORKER)
    def test_all_app_cases_and_formats_with_an_isolated_offline_service(self):
        from io import BytesIO
        from pypdf import PdfReader
        from researchhelper import artifact_exporter
        from researchhelper.service import make_server
        from source_snapshot import digest

        with TemporaryDirectory() as folder:
            server=make_server(Path(folder)/'store',ROOT,offline=True,authentication=True,runtime_configurable=True,preset_accounts=True)
            worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            try:
                documents=Path(folder)/'html'
                base = 'http://127.0.0.1:' + str(server.server_port)
                client = acceptance.AppClient(base)
                rows=acceptance.accept_app_reports(base, documents, client=client, capture_delivery=True)
                self.assertEqual([r['case'] for r in rows],list(acceptance.CASES));self.assertTrue(all(len(r['exports'])==10 for r in rows))
                self.assertTrue(all(set(row['profile_dataset_sha256']) == set(acceptance.PROFILES) for row in rows))
                acceptance.verify_report_parity(rows, rows)
                for row in rows:
                    snapshot = row['delivery_snapshot']
                    route = f'/api/tasks/{row["task_id"]}'
                    frozen = client.call(route)['delivery']
                    original = client.call(f'{route}/report/{snapshot["version"]}', raw=True)
                    self.assertEqual(snapshot['original_html_sha256'], sha256(original).hexdigest())
                    self.assertEqual(snapshot['original_html_sha256'], frozen['html_sha256'])
                source=documents/'etf.html'
                with patch.object(artifact_exporter, 'sys', SimpleNamespace(platform='win32')):
                    pdf, frozen=artifact_exporter.convert_saved_html(source, 'pdf', expected_sha256=digest(source))
                self.assertEqual(frozen['conversion_engine'], 'reportlab')
                self.assertEqual(acceptance.dataset_hash(frozen), rows[1]['profile_dataset_sha256']['standard'])
                self.assertGreater(len(PdfReader(BytesIO(pdf)).pages), 0)
            finally:
                server.shutdown();server.server_close();worker.join(timeout=3)
            self.assertFalse(worker.is_alive())

    def test_windows_release_binds_both_report_profiles_and_the_same_skill(self):
        from build_all import verify_release_binding
        from shared_payload import runtime_identity
        from source_snapshot import digest

        identity = runtime_identity(ROOT)
        matrix = [dict(case=case, task_id='fixture-' + case, dataset_sha256='a' * 64,
            profile_dataset_sha256={'standard':'b' * 64,'detailed':'a' * 64},
            exports=[dict(profile=profile,format=format,bytes=1,sha256='c' * 64)
                     for profile in acceptance.PROFILES for format in acceptance.FORMATS])
            for case in acceptance.CASES]
        saved = []
        for index, row in enumerate(matrix):
            identity_fields = dict(status='已完成', version=1, digest=str(index + 1) * 64,
                                   used=dict(model_calls=0, data_requests=0, seconds=0.25))
            row['delivery_snapshot'] = dict(deepcopy(identity_fields), original_html_sha256='f' * 64)
            html = {item['profile']: item['sha256'] for item in row['exports'] if item['format'] == 'html'}
            saved.append(dict(case=row['case'], task_id=row['task_id'], **identity_fields,
                              html_sha256=dict(original='f' * 64, **html)))
        app = dict(runtime=identity,version=identity['version'],platform='windows',architecture='x64',
            installer_sha256='d' * 64,installer_verified=True,webview2_prerequisite_verified=True,
            installed_launch=dict(runtime_version='135.0.1.2', native_window_opened=False,
                installed_backend_path_verified=True, isolated_profile_path_verified=True,
                relative_paths=dict(backend='Resources/backend/researchhelper-server/researchhelper-server.exe',
                                    store='独立档案 Store', webview_profile='独立档案 Store/webview2')),
            backend_checks=[dict(cold_restart_verified=True, graceful_shutdown=True,
                                 saved_reports=deepcopy(saved), reopened_reports=deepcopy(saved))],
            report_acceptance=dict(version=1,status='passed',dataset_parity=True,fixtures_only=True,
                app_reports=deepcopy(matrix),skill_reports=deepcopy(matrix),skill_sha256='e' * 64))
        with TemporaryDirectory() as folder:
            payload = Path(folder).resolve()
            release = dict(runtime=identity,version=identity['version'],platform='windows',architecture='x64',
                artifacts={'setup': {'sha256':'d' * 64},'skill': {'sha256':'e' * 64}},component_manifests={})

            def bind(component, content):
                file = payload / (component+'.json')
                file.write_text(json.dumps(content))
                release['component_manifests'][component] = dict(path=str(file),sha256=digest(file))

            for component in ('skill','demo'):
                bind(component,dict(runtime=identity,version=identity['version']))
            bind('app',app)
            verify_release_binding(release,payload,'windows',source_root=ROOT)

            for problem in ('missing','other-skill','standard-only-difference','missing-csv',
                            'missing-restart','different-reopened-task'):
                with self.subTest(problem=problem):
                    modified = deepcopy(app)
                    reports = modified['report_acceptance']
                    if problem == 'missing':
                        modified.pop('report_acceptance')
                    elif problem == 'other-skill':
                        reports['skill_sha256'] = 'f' * 64
                    elif problem == 'standard-only-difference':
                        reports['skill_reports'][0]['profile_dataset_sha256']['standard'] = 'f' * 64
                    elif problem == 'missing-csv':
                        reports['app_reports'][1]['exports'].pop()
                    elif problem == 'missing-restart':
                        modified.pop('backend_checks')
                    else:
                        modified['backend_checks'][0]['reopened_reports'][0]['task_id'] = 'other-task'
                    bind('app',modified)
                    with self.assertRaises(RuntimeError):
                        verify_release_binding(release,payload,'windows',source_root=ROOT)

            def rejected(modified):
                bind('app', modified)
                with self.assertRaises(RuntimeError):
                    verify_release_binding(release, payload, 'windows', source_root=ROOT)

            for field, value in (('runtime_version', 'unknown'), ('relative_paths', {}), ('native_window_opened', True)):
                with self.subTest(probe=field):
                    modified = deepcopy(app)
                    modified['installed_launch'][field] = value
                    rejected(modified)
            modified = deepcopy(app)
            del modified['installed_launch']
            rejected(modified)

            for field, value in (('status', '待开始'), ('version', 2), ('digest', '0' * 64),
                                 ('used', dict(model_calls=0, data_requests=0, seconds=1.25)),
                                 ('html_sha256', dict(original='f' * 64, standard='a' * 64, detailed='c' * 64))):
                with self.subTest(report=field):
                    modified = deepcopy(app)
                    evidence = modified['backend_checks'][0]
                    evidence['reopened_reports'][0][field] = value
                    rejected(modified)
                    # Even a consistent pair must agree with the independently read export.
                    evidence['saved_reports'][0][field] = value
                    rejected(modified)
            modified = deepcopy(app)
            del modified['backend_checks'][0]['saved_reports']
            rejected(modified)
            modified = deepcopy(app)
            modified['backend_checks'][0]['reopened_reports'][0]['html_sha256']['original'] = '0' * 64
            rejected(modified)
            modified['backend_checks'][0]['saved_reports'][0]['html_sha256']['original'] = '0' * 64
            rejected(modified)
            modified = deepcopy(app)
            del modified['report_acceptance']['app_reports'][0]['delivery_snapshot']['original_html_sha256']
            rejected(modified)

if __name__=='__main__':unittest.main()
