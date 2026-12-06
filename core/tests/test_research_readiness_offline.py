"""Independent first-use checks. Real loopback HTTP, no external requests."""

import base64
import json
import unittest
from unittest.mock import patch

from tests import test_runtime_policy_offline as runtime_fixture
from researchhelper.credentials import LocalSecretStore
from researchhelper.settings import DataSettings


class ResearchReadinessTests(runtime_fixture.RuntimePolicyTests):
    # Run only these new cases explicitly; do not repeat the inherited matrix.
    def test_empty_and_partial_configuration_are_not_ready(self):
        self.assertEqual(self.bootstrap()['research_readiness'], {'model_configured': False, 'data_credentials_available': True})
        endpoint = runtime_fixture.MODEL['endpoint']
        for fields in ({'endpoint': endpoint}, {'endpoint': endpoint, 'model': 'fixture'},
                       {'endpoint': endpoint, 'model': '', 'api_key': 'fabricated-credential'}):
            self.assertEqual(self.call('/api/settings/model', fields, self.admin)[0], 200)
            self.assertFalse(self.bootstrap()['research_readiness']['model_configured'])
        self.assertEqual(self.server.agent.archive.list(), [])

    def test_saved_model_is_ready_but_does_not_enable_or_call_services(self):
        self.save_model()
        self.assertEqual(self.call('/api/settings/data', runtime_fixture.SOURCES, self.admin)[0], 200)
        boot = self.bootstrap()
        self.assertTrue(boot['research_readiness']['model_configured'])
        self.assertEqual(boot['execution']['mode'], 'offline')
        self.assertEqual(self.server.agent.archive.list(), [])
        self.assertEqual(self.external_attempts, [])

    def test_sales_gets_only_readiness_and_cannot_change_settings(self):
        self.save_model()
        self.assertEqual(self.call('/api/settings/data', runtime_fixture.SOURCES, self.admin)[0], 200)
        boot = self.bootstrap(self.sales)
        self.assertEqual(boot['research_readiness'], {'model_configured': True, 'data_credentials_available': True})
        self.assertEqual(boot['model_settings'], {})
        self.assertEqual(boot['source_settings'], {})
        for value in runtime_fixture.MODEL.values():
            self.assertNotIn(value, str(boot))
        for route in ('model', 'data', 'execution'):
            self.assertEqual(self.call('/api/settings/' + route, {}, self.sales)[0], 403)

    def test_cleared_key_updates_readiness_for_both_roles(self):
        self.save_model()
        status, _, _ = self.call('/api/settings/model', {'clear_key': True}, self.admin)
        self.assertEqual(status, 200)
        for cookie in (self.admin, self.sales):
            self.assertFalse(self.bootstrap(cookie)['research_readiness']['model_configured'])
        self.assertEqual(self.server.agent.archive.list(), [])

    def test_admin_sees_expiry_hint_without_resolving_credentials_on_bootstrap(self):
        claims = b'{"user":{"refreshTokenExpiredTime":"2000-01-01 00:00:00","id":"private-fixture"}}'
        refresh = 'fixture.' + base64.b64encode(claims).decode() + '.signed'
        status, flags, _ = self.call('/api/settings/data', {'ifind': {'refresh_token': refresh}}, self.admin)
        self.assertEqual(status, 200)
        expected = {'has_access_token': False, 'has_refresh_token': True, 'refresh_token_expired': True}
        self.assertEqual(flags['ifind'], expected)
        with patch.object(LocalSecretStore, 'resolve', side_effect=AssertionError('Public reads may not resolve secrets')):
            self.assertEqual(self.bootstrap()['source_settings']['ifind'], expected)
            self.assertEqual(self.bootstrap(self.sales)['source_settings'], {})

    def test_unreadable_source_secrets_allow_independent_save_and_lookup(self):
        from tests.market_observation_fixtures import ETF_CLOSES, read_captures

        settings = DataSettings(self.folder.name)
        settings.save(runtime_fixture.SOURCES)
        original = json.loads(settings.path.read_bytes())
        missing = [('ifind', 'refresh_token'), ('tinyshare', 'token')]
        for source, field in missing:
            settings.secrets.path(original[source][field], source + '-' + field).unlink()
        self.restart(configurable=True)
        boot = self.bootstrap()
        self.assertFalse(boot['research_readiness']['data_credentials_available'])
        self.assertEqual(boot['source_settings']['ifind']['unreadable_fields'], ['refresh_token'])
        self.assertEqual(boot['source_settings']['tinyshare']['unreadable_fields'], ['token'])
        self.assertEqual(self.bootstrap(self.sales)['source_settings'], {})

        replacement = 'replacement-access-fixture'
        status, flags, _ = self.call('/api/settings/data', {'ifind': {'access_token': replacement}}, self.admin)
        self.assertEqual(status, 200, flags)
        self.assertEqual(flags['ifind']['unreadable_fields'], ['refresh_token'])
        current = json.loads(settings.path.read_bytes())
        self.assertTrue(all(current[source][field] == original[source][field] for source, field in missing))
        self.assertNotEqual(current['ifind']['access_token'], original['ifind']['access_token'])
        self.assertNotIn(replacement, json.dumps(flags))
        self.assertEqual(self.call('/api/settings/execution', {'enabled':True, 'confirm':True}, self.admin)[0], 200)

        code, day = '510300.SH', '2026-10-21'
        snapshot = read_captures(ETF_CLOSES.read_bytes(), grouped=False)['snapshot']
        table = snapshot['tables'][0]
        close = table['table']['close'][table['time'].index(day)]

        def retained_response(task, request, timeout, event):
            self.assertEqual(request.get_header('Access_token'), replacement)
            event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
            if request.full_url.endswith('/get_trade_dates'):
                return dict(errorcode=0, tables=dict(time=[day]))
            self.assertTrue(request.full_url.endswith('/cmd_history_quotation'))
            self.assertEqual(json.loads(request.data)['codes'], code)
            return dict(snapshot, tables=[dict(thscode=code, time=[day], table=dict(close=[close]))])

        status, task, _ = self.call('/api/tasks',
            {'question':f'核对{code}在{day}的收盘价。', 'entry':'ETF', 'research_mode':'current'}, self.admin)
        self.assertEqual(status, 200, task)
        with patch.object(self.server.agent.collector, '_http_json', side_effect=retained_response) as provider:
            status, output, _ = self.call(f'/api/tasks/{task["id"]}/start',
                                          {'expected_execution':self.expected_execution()}, self.admin)
            self.assertEqual(status, 200, output)
            worker = self.server.agent.workers.get(task['id'])
            if worker is not None:
                worker.join(5)
                self.assertFalse(worker.is_alive())
        result = self.server.agent.archive.get(task['id'])
        self.assertTrue(result.get('delivery'), result.get('error'))
        self.assertEqual(result['ledger']['used']['model_calls'], 0)
        self.assertEqual(result['ledger']['used']['data_requests'], provider.call_count)
        self.assertEqual([(row['period'], row['raw_value']) for row in result['draft_report']['facts']], [(day, close)])


NEW_CASES = ('test_empty_and_partial_configuration_are_not_ready',
             'test_saved_model_is_ready_but_does_not_enable_or_call_services',
             'test_sales_gets_only_readiness_and_cannot_change_settings',
             'test_cleared_key_updates_readiness_for_both_roles',
             'test_admin_sees_expiry_hint_without_resolving_credentials_on_bootstrap',
             'test_unreadable_source_secrets_allow_independent_save_and_lookup')


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(ResearchReadinessTests(name) for name in NEW_CASES)


if __name__ == '__main__':
    unittest.main()
