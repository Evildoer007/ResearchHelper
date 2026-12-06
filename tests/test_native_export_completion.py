"""An ambiguous AXPress may finish a save; only the exact file proves it."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests.accept_native_app_report_flow import ActualNativeApp


class NativeExportCompletionTests(unittest.TestCase):
    def app(self, output, *, written='frozen report', error=None, location='Downloads'):
        output = output.resolve()
        downloads = output / 'private-preferences' / 'Downloads'
        downloads.mkdir(parents=True)
        app = ActualNativeApp(output, {}, {})
        state = {'items': [{'id': 'saveAsNameTextField', 'value': '研究报告.html'},
                           {'id': 'where popup', 'value': location},
                           {'id': 'AXRow', 'title': app.downloads_marker}]}
        (downloads / app.downloads_marker).mkdir()
        app.wait_control = Mock(return_value=state)
        app.observe = Mock()
        def control(command, *arguments):
            if command == 'snapshot':
                return state
            if (command, *arguments) != ('press', 'OKButton'):
                return {}
            if written is not None:
                (downloads / '研究报告.html').write_text(written)
            if error:
                raise RuntimeError(error)
            return {'ok': True}
        app.control = Mock(side_effect=control)
        app.press = Mock()
        return app

    def test_exact_file_completes_once_when_ax_response_is_lost(self):
        with tempfile.TemporaryDirectory() as folder:
            app = self.app(Path(folder), error='native control: press: OKButton AX-25204')
            app.export_report('test', 'frozen report')
            self.assertTrue(app.record['native_save_action_response_lost'])
            self.assertIn('test_native_export_sha256', app.record)
            self.assertEqual(sum(call.args == ('press', 'OKButton') for call in app.control.call_args_list), 1)

    def test_wrong_file_is_not_accepted_after_an_ambiguous_save(self):
        with tempfile.TemporaryDirectory() as folder:
            app = self.app(Path(folder), written='different', error='native control: press: OKButton AX-25204')
            with self.assertRaisesRegex(RuntimeError, 'exact frozen report'):
                app.export_report('test', 'frozen report')
            self.assertNotIn('test_native_export_sha256', app.record)
            self.assertEqual(sum(call.args == ('press', 'OKButton') for call in app.control.call_args_list), 1)

    def test_ambiguous_save_rejects_changed_line_endings(self):
        with tempfile.TemporaryDirectory() as folder:
            app = self.app(Path(folder), written='report\r\n', error='native control: press: OKButton AX-25204')
            with self.assertRaisesRegex(RuntimeError, 'exact frozen report'):
                app.export_report('test', 'report\n')
            self.assertNotIn('test_native_export_sha256', app.record)

    def test_no_file_still_fails_and_never_repeats_save(self):
        with tempfile.TemporaryDirectory() as folder:
            app = self.app(Path(folder), written=None, error='native control: press: OKButton AX-25204')
            ticks = iter(range(100))
            with patch('tests.accept_native_app_report_flow.time.monotonic', side_effect=lambda: next(ticks)), \
                 patch('tests.accept_native_app_report_flow.time.sleep'):
                with self.assertRaisesRegex(RuntimeError, 'did not write into'):
                    app.export_report('test', 'frozen report')
            self.assertEqual(sum(call.args == ('press', 'OKButton') for call in app.control.call_args_list), 1)

    def test_other_accessibility_failures_are_not_swallowed(self):
        with tempfile.TemporaryDirectory() as folder:
            app = self.app(Path(folder), error='native control: press: OKButton AX-25205')
            with self.assertRaisesRegex(RuntimeError, 'AX-25205'):
                app.export_report('test', 'frozen report')
            self.assertNotIn('native_save_action_response_lost', app.record)

    def test_normal_save_keeps_its_existing_completion_check(self):
        with tempfile.TemporaryDirectory() as folder:
            app = self.app(Path(folder))
            app.export_report('test', 'frozen report')
            self.assertNotIn('native_save_action_response_lost', app.record)
            self.assertIn('test_native_export_sha256', app.record)
            self.assertFalse(app.record['native_panel_keyboard_global_events'])
            self.assertEqual(app.record['native_panel_input'], 'isolated_default_downloads_and_filename')
            self.assertEqual((app.output / 'test-export.html').read_text(), 'frozen report')
            self.assertFalse(any(call.args[0] == 'set' for call in app.control.call_args_list))

    def test_suggested_filename_cannot_replace_an_existing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            app = self.app(Path(folder))
            existing = app.output / 'private-preferences' / 'Downloads' / '研究报告.html'
            existing.write_text('previously saved')
            with self.assertRaisesRegex(RuntimeError, 'already exists'):
                app.export_report('test', 'frozen report')
            self.assertEqual(existing.read_text(), 'previously saved')
            self.assertEqual([call.args for call in app.control.call_args_list], [('activate',)])

    def test_unexpected_save_location_is_rejected_without_typing_or_saving(self):
        with tempfile.TemporaryDirectory() as folder:
            app = self.app(Path(folder), location='Desktop')
            with patch('tests.accept_native_app_report_flow.time.monotonic', side_effect=[0, 1, 6]), \
                 patch('tests.accept_native_app_report_flow.time.sleep'):
                with self.assertRaisesRegex(RuntimeError, 'did not show the private Downloads marker'):
                    app.export_report('test', 'frozen report')
            self.assertEqual([call.args for call in app.control.call_args_list], [('activate',), ('snapshot',)])


if __name__ == '__main__':
    unittest.main()
