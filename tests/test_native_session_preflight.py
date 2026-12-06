"""A locked desktop must not launch Apps, dispatch UI input or look like failure."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
import tempfile
from unittest.mock import Mock, call, patch

from tests.accept_native_app_report_flow import ActualNativeApp,NativeSessionUnavailable


class NativeSessionPreflightTests(unittest.TestCase):
    def app(self,state):
        app=ActualNativeApp(Path('/unused'),{}, {})
        app.control=Mock(return_value=state)
        return app

    def test_interactive_console_permits_preflight(self):
        state=dict(session_available=True,screen_locked=False,on_console=True,interactive_console=True)
        app=self.app(state)
        self.assertEqual(app.require_interactive_console(),state)
        self.assertNotIn('native_input_unavailable',app.record)

    def test_locked_or_unknown_state_never_launches_app(self):
        for state in ({'screen_locked':True,'interactive_console':False},
                      {'on_console':False,'interactive_console':False}, {},
                      {'interactive_console':1},{'interactive_console':'true'}):
            with self.subTest(state=state):
                app=self.app(state)
                with patch('tests.accept_native_app_report_flow.subprocess.Popen') as process:
                    with self.assertRaises(NativeSessionUnavailable):app.launch()
                process.assert_not_called()
                self.assertTrue(app.record['native_input_unavailable'])
                self.assertEqual(app.record['desktop_session'],state)
                self.assertNotIn('actual_packaged_launcher',app.record)

    def test_locked_state_prevents_window_capture(self):
        app=self.app({'interactive_console':False})
        with patch('tests.accept_native_app_report_flow.subprocess.run') as command:
            with self.assertRaises(NativeSessionUnavailable):app.capture('unavailable')
        command.assert_not_called()

    def test_screen_lock_between_controls_is_not_an_app_failure(self):
        app=ActualNativeApp(Path('/unused'),{}, {})
        app.binary=Path('/unused/controller');app.process=SimpleNamespace(pid=123)
        response=SimpleNamespace(stdout=json.dumps({'desktop_unavailable':True}),returncode=1)
        with patch('tests.accept_native_app_report_flow.subprocess.run',return_value=response):
            with self.assertRaises(NativeSessionUnavailable):app.control('press','发送研究问题')

    def test_session_query_has_no_owned_pid_requirement(self):
        app=ActualNativeApp(Path('/unused'),{}, {})
        app.binary=Path('/unused/controller')
        response=SimpleNamespace(stdout=json.dumps({'interactive_console':False}),returncode=0)
        with patch('tests.accept_native_app_report_flow.subprocess.run',return_value=response) as command:
            self.assertEqual(app.control('session'),{'interactive_console':False})
        self.assertEqual(command.call_args.args[0],['/unused/controller','session'])

    def test_listener_timeout_still_tracks_owned_backend_processes(self):
        app = ActualNativeApp(Path('/unused'), {}, {})
        app.process = SimpleNamespace(pid=123)
        module = 'tests.accept_native_app_report_flow'
        with (patch(module+'.subprocess.check_output', return_value='123 1\n124 123\n125 124\n900 1\n'),
              patch(module+'.subprocess.run', return_value=SimpleNamespace(stdout='')),
              patch(module+'.time.monotonic', side_effect=[0, 1, 21]),
              patch(module+'.time.sleep')):
            with self.assertRaisesRegex(RuntimeError, 'packaged backend loopback listener'):
                app.backend_url()
        self.assertEqual(app.owned_backend_pids, {124, 125})


    def test_native_export_refuses_to_overwrite_existing_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            output=Path(temporary);target=output/'native-export.html'
            target.write_text('original frozen evidence')
            app=ActualNativeApp(output,{},{});app.control=Mock()
            with self.assertRaisesRegex(RuntimeError,'already exists'):
                app.export_report('native','different report')
            app.control.assert_not_called()
            self.assertEqual(target.read_text(),'original frozen evidence')

    def isolated_export_app(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        output = Path(folder.name).resolve()
        downloads = output / 'private-preferences' / 'Downloads'
        downloads.mkdir(parents=True)
        app = ActualNativeApp(output, {}, {})
        app.press = Mock()
        app.control = Mock()
        app.observe = Mock()
        return app, downloads

    def assert_location_rejected(self, app, downloads, items):
        panel = {'items': items}
        app.wait_control = Mock(return_value=panel)
        app.control.return_value = panel
        with patch('tests.accept_native_app_report_flow.time.monotonic', side_effect=[0, 1, 6]), \
             patch('tests.accept_native_app_report_flow.time.sleep'):
            with self.assertRaisesRegex(RuntimeError, 'did not show the private Downloads marker'):
                app.export_report('native', 'frozen report')
        app.wait_control.assert_called_once_with('saveAsNameTextField')
        self.assertEqual(app.control.call_args_list, [call('activate'), call('snapshot')])
        self.assertFalse((app.output / 'native-export.html').exists())
        self.assertEqual(list(downloads.iterdir()), [])

    def test_native_export_never_saves_to_unconfirmed_directory(self):
        app, downloads = self.isolated_export_app()
        self.assert_location_rejected(app, downloads, [
            {'id': 'where popup', 'value': 'Documents'},
            {'id': 'AXRow', 'title': app.downloads_marker},
        ])

    def test_downloads_name_alone_cannot_identify_private_directory(self):
        app, downloads = self.isolated_export_app()
        self.assert_location_rejected(app, downloads, [{'id': 'where popup', 'value': downloads.name}])

    def test_native_export_does_not_accept_an_open_path_sheet_as_a_location(self):
        app, downloads = self.isolated_export_app()
        self.assert_location_rejected(app, downloads, [
            {'id': 'where popup', 'value': downloads.name},
            {'id': 'AXRow', 'title': app.downloads_marker},
            {'id': 'GoToWindow'},
        ])

    def test_native_export_rechecks_location_before_pressing_save(self):
        for change in ('folder', 'marker', 'open sheet'):
            with self.subTest(change=change):
                app, downloads = self.isolated_export_app()
                folder = {'id': 'where popup', 'value': downloads.name}
                marker = {'id': 'AXRow', 'title': app.downloads_marker}
                changed = {
                    'folder': [{'id': 'where popup', 'value': 'Documents'}, marker],
                    'marker': [folder],
                    'open sheet': [folder, marker, {'id': 'GoToWindow'}],
                }[change]
                changed.append({'id': 'saveAsNameTextField', 'value': 'native-export.html'})
                app.wait_control = Mock(side_effect=[{'items': [folder, marker]}, {'items': changed}])
                with self.assertRaisesRegex(RuntimeError, 'changed away from the verified private Downloads'):
                    app.export_report('native', 'frozen report')
                self.assertEqual(app.wait_control.call_args_list, [call('saveAsNameTextField'), call('OKButton')])
                self.assertEqual(app.control.call_args_list, [call('activate')])
                self.assertFalse((app.output / 'native-export.html').exists())
                self.assertEqual(list(downloads.iterdir()), [])


if __name__=='__main__':unittest.main()
