"""A compact opt-in UI view must not alter the canonical task or originals."""
import copy
import http.client
import importlib
import json
import unittest
from unittest.mock import patch

fixtures = importlib.import_module((__package__ + '.' if __package__ else '') + 'test_task_read_snapshot')


class WorkspaceTaskViewTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.TaskReadSnapshotTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.task = self.fixture.task
        self.snapshot = {'name': '隔离原件', 'text': '原件仅用于界面体积检查。' * 32768}
        self.task.update(source_records=[dict(id='source_fixture', kind='api', source='isolated',
            operation='read_view_fixture', snapshot=copy.deepcopy(self.snapshot))],
            evidence=[dict(id='evidence_fixture', artifact_id='source_fixture',
                artifact=dict(id='source_fixture', kind='api', snapshot=copy.deepcopy(self.snapshot)),
                snapshot=copy.deepcopy(self.snapshot), text='保留实际摘录', value=12, unit='元',
                record_locator={'field': 'fixture'}, source_check='待核验', applicability_check='待核验')],
            pending_content={'text': '冻结正文不得被删改。' * 32768})
        self.fixture.server.agent.archive.save(self.task)
        self.route = self.fixture.route

    def request(self, *, view='workspace-v1', cookie=True, path=None, payload=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.fixture.server.server_port, timeout=5)
        headers = {'Content-Type': 'application/json'}
        if view is not None:
            headers['X-ResearchHelper-View'] = view
        if cookie:
            headers['Cookie'] = self.fixture.cookie
        if payload is not None:
            _, status, _ = self.fixture.request('/api/auth/status')
            headers['X-ResearchHelper-Token'] = status['token']
        try:
            connection.request('POST' if payload is not None else 'GET', path or self.route,
                body=json.dumps(payload) if payload is not None else None, headers=headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_legacy_call_still_returns_complete_canonical_data(self):
        status, task = self.request(view=None)
        self.assertEqual(status, 200)
        self.assertEqual(task, self.task)

    def test_workspace_opt_in_removes_only_duplicate_snapshots_and_frozen_content(self):
        status, task = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(task.get('workspace_view_version'), 1)
        self.assertTrue(task.get('has_pending_content'))
        self.assertNotIn('pending_content', task)
        self.assertNotIn('snapshot', task['evidence'][0])
        self.assertNotIn('snapshot', task['evidence'][0]['artifact'])
        self.assertEqual(task['evidence'][0]['text'], '保留实际摘录')
        self.assertEqual(task['evidence'][0]['value'], 12)
        self.assertEqual(task['evidence'][0]['source_check'], '待核验')

    def test_original_record_is_complete_for_source_viewer(self):
        _, task = self.request()
        self.assertEqual(task['source_records'], self.task['source_records'])
        self.assertEqual(task['evidence'][0]['record_locator'], {'field': 'fixture'})

    def test_view_preserves_integer_precision_without_changing_backup_types(self):
        maximum = (1 << 53) - 1
        large = 10_000_000_000_000_003
        values = [maximum, -maximum, large, -large, 4.125, True, None]
        self.task['source_records'][0]['snapshot']['values'] = values
        self.task['evidence'][0]['value'] = large
        self.task['draft_report'] = {'facts': [{'raw_value': large, 'value': -large}]}
        self.task['calculations'] = [{'output': {'value': -large}}]
        self.fixture.server.agent.archive.save(self.task)
        _, workspace = self.request()
        self.assertEqual(workspace['source_records'][0]['snapshot']['values'],
            [maximum, -maximum, str(large), str(-large), 4.125, True, None])
        self.assertEqual(workspace['evidence'][0]['value'], str(large))
        self.assertEqual(workspace['draft_report']['facts'][0],
            {'raw_value': str(large), 'value': str(-large)})
        self.assertEqual(workspace['calculations'][0]['output']['value'], str(-large))
        _, canonical = self.request(view=None)
        self.assertEqual(canonical, self.task)
        self.assertIs(type(canonical['source_records'][0]['snapshot']['values'][2]), int)

    def test_xls_view_only_exposes_verified_public_cells(self):
        from researchhelper.nfra_bank_statistics import FIELD, OPERATION
        from researchhelper.service import workspace_task_view

        task = copy.deepcopy(self.task)
        common = dict(source='official', operation=OPERATION)
        directory = dict(common, id='directory', parameters=dict(stage='directory'))
        details = dict(common, id='details', parameters=dict(stage='details', directory_id='directory'))
        workbook = dict(common, id='table', parameters=dict(stage='table', details_id='details'),
                        snapshot=dict(original_base64='not-sent', original_sha256='a' * 64))
        task['source_records'] = [directory, details, workbook]
        task['verified_workbook_cells'] = {'forged': 'not a source'}
        # Synthetic parser result isolates projection from the independently
        # verified directory, attachment and XLS parsing implementation.
        row = dict(period='2026-09-30', raw='1.41300', locator=dict(
            kind=FIELD, sheet='商业银行季度', row=31, column=4, raw_ratio='0.01413'))
        with patch('researchhelper.nfra_bank_statistics.retained_cells', return_value=(row,)) as read:
            view = workspace_task_view(task)
            read.assert_called_once_with(task, workbook)
            self.assertEqual(view['verified_workbook_cells'], {
                'table': dict(original_sha256='a' * 64, cells=[dict(
                    field=FIELD, sheet='商业银行季度', row=31, column=4, period='2026-09-30',
                    raw_ratio='0.01413', raw_value='1.41300', unit='%')])})
            self.assertNotIn('original_base64', json.dumps(view))
            self.assertIn('original_base64', workbook['snapshot'])
            for record in (directory, details, workbook):
                with self.subTest(ambiguous=record['id']):
                    copy_task = dict(task, materials=[record])
                    self.assertNotIn('verified_workbook_cells', workspace_task_view(copy_task))
            self.assertEqual(read.call_count, 1)
        # The synthetic source has no genuine acquisition receipt.
        self.assertNotIn('verified_workbook_cells', workspace_task_view(task))
        with patch('researchhelper.nfra_bank_statistics.retained_cells', side_effect=ValueError('damaged workbook')):
            self.assertNotIn('verified_workbook_cells', workspace_task_view(task))

    def test_hkex_view_checks_original_without_sending_the_daily_report(self):
        from researchhelper.contracts import fingerprint, now
        from researchhelper.evidence import _record_current_acquisition, current_query_reference
        from researchhelper.hkex_quotes import OPERATION, snapshot_from_original
        from researchhelper.service import workspace_task_view
        from tests.test_retained_event_and_industry_readouts import hkex_report_fixture

        day = '2026-10-29'
        parameters = dict(day=day, codes=['00700.HK'], currency='HKD')
        raw = hkex_report_fixture(day, [
            '700 TENCENT HKD 387.60 378.00 389.00 1500',
            '           377.60 377.40 377.00 580,000',
        ])
        original = snapshot_from_original(raw, parameters)
        ask = dict(source='official', operation=OPERATION, parameters=parameters)
        record = dict(ask, id='hkex-fixture', kind='api', obtained_at=now(), status='成功待核验',
                      request_hash=fingerprint(ask), hash=fingerprint(original), snapshot=original,
                      task_id=self.task['id'], research_version=self.task['version'])
        event = dict(kind='data_requests', source='official', operation=OPERATION, status='成功',
                     batch=self.task['batch'], fingerprint=record['request_hash'],
                     transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        self.task.update(research_mode='current', source_records=[record], evidence=[],
                         verified_hkex_quote_hashes={'forged': 'e' * 64})
        self.task['ledger']['dispatches'].append(event)
        _record_current_acquisition(self.task, record, event)
        self.assertIsNotNone(current_query_reference(self.task, record))
        archive = self.fixture.server.agent.archive
        archive.save(self.task)
        stored = archive.get(self.task['id'])
        status, projected = self.request()
        self.assertEqual(status, 200)
        proof = {record['id']: original['original_sha256']}
        self.assertEqual(projected['verified_hkex_quote_hashes'], proof)
        self.assertEqual(projected['source_records'][0]['snapshot']['rows'], original['rows'])
        self.assertNotIn('original_gzip', json.dumps(projected))
        self.assertEqual(self.request(view=None)[1]['source_records'][0]['snapshot'], original)
        status, backup = self.request(path=self.route + '/backup')
        self.assertEqual(status, 200)
        self.assertEqual(backup['tasks'][0]['source_records'][0]['snapshot'], original)
        self.assertEqual(archive.get(self.task['id']), stored)

        self.assertNotIn('verified_hkex_quote_hashes', workspace_task_view(dict(stored, materials=[record])))
        changed = copy.deepcopy(stored)
        damaged = changed['source_records'][0]
        damaged['snapshot']['rows'][0]['close'] = '388.00'
        rebound_hash = fingerprint(damaged['snapshot'])
        damaged['hash'] = damaged['acquisition']['snapshot_hash'] = rebound_hash
        changed['ledger']['dispatches'][0]['response_snapshot_hash'] = rebound_hash
        self.assertIsNotNone(current_query_reference(changed, damaged))
        self.assertNotIn('verified_hkex_quote_hashes', workspace_task_view(changed))

    def test_view_does_not_mutate_the_authorized_snapshot_or_store(self):
        archive = self.fixture.server.agent.archive
        snapshot = copy.deepcopy(self.task)
        with patch.object(archive, 'get', return_value=snapshot) as read, \
                patch.object(archive, 'save', side_effect=AssertionError('View wrote task')):
            status, _ = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(snapshot, self.task)
        self.assertEqual(archive.get(self.task['id']), self.task)

    def test_view_preserves_task_context_revision_and_research_ledger(self):
        _, task = self.request()
        for field in ('id', 'version', 'batch', 'cutoff', 'input_hash', 'revision', 'ledger'):
            self.assertEqual(task[field], self.task[field])

    def test_missing_original_keeps_the_only_retained_snapshot(self):
        self.task['source_records'] = []
        self.fixture.server.agent.archive.save(self.task)
        _, task = self.request()
        self.assertEqual(task['evidence'][0]['snapshot'], self.snapshot)
        self.assertEqual(task['evidence'][0]['artifact']['snapshot'], self.snapshot)

    def test_different_snapshot_is_not_silently_replaced_by_original(self):
        self.task['evidence'][0]['snapshot'] = {'text': '不同内容仍保留供诊断'}
        self.fixture.server.agent.archive.save(self.task)
        _, task = self.request()
        self.assertEqual(task['evidence'][0]['snapshot'], {'text': '不同内容仍保留供诊断'})

    def test_unauthenticated_or_foreign_tasks_remain_inaccessible(self):
        self.assertEqual(self.request(cookie=False)[0], 401)
        self.task['owner_account'] = 'sales'
        self.fixture.server.agent.archive.save(self.task)
        status, result = self.request()
        self.assertEqual(status, 403)
        self.assertNotIn('evidence', result)

    def test_unknown_workspace_view_is_not_silently_accepted(self):
        self.assertEqual(self.request(view='workspace-v999')[0], 400)

    def test_bootstrap_uses_the_same_opt_in_view(self):
        status, boot = self.request(path='/api/bootstrap')
        self.assertEqual(status, 200)
        task = next(item for item in boot['tasks'] if item['id'] == self.task['id'])
        self.assertEqual(task.get('workspace_view_version'), 1)
        self.assertNotIn('pending_content', task)

    def test_bootstrap_summary_excludes_sources_and_detail_read_stays_complete(self):
        original=copy.deepcopy(self.task)
        status,boot=self.request(view='workspace-v2',path='/api/bootstrap')
        self.assertEqual(status,200)
        summary=next(item for item in boot['tasks'] if item['id']==self.task['id'])
        self.assertEqual(summary['workspace_summary_version'],1)
        for field in ('source_records','materials','evidence','calculations','questions',
                      'reasoning_state','pending_content','draft_submissions','messages'):
            self.assertNotIn(field,summary)
        self.assertEqual(summary['revision'],original['revision'])
        self.assertEqual(summary['status'],original['status'])
        self.assertLess(len(json.dumps(summary)),2000)
        _,detail=self.request()
        self.assertNotIn('workspace_summary_version',detail)
        self.assertEqual(detail['source_records'],original['source_records'])
        self.assertEqual(self.fixture.server.agent.archive.get(self.task['id']),original)

    def test_legacy_bootstrap_still_returns_the_complete_task(self):
        status,boot=self.request(view=None,path='/api/bootstrap')
        self.assertEqual(status,200)
        task=next(item for item in boot['tasks'] if item['id']==self.task['id'])
        self.assertNotIn('workspace_summary_version',task)
        self.assertEqual(task['source_records'],self.task['source_records'])
        self.assertEqual(task['pending_content'],self.task['pending_content'])

    def test_bootstrap_summary_does_not_open_originals_or_resolve_identities(self):
        with patch.object(self.fixture.server.agent.archive,'retained_originals',side_effect=AssertionError('Details only')), \
             patch('researchhelper.service.identity_resolutions',side_effect=AssertionError('Details only')):
            status,boot=self.request(view='workspace-v2',path='/api/bootstrap')
        self.assertEqual(status,200)
        self.assertTrue(boot['tasks'])

    def test_summary_keeps_round_count_and_display_metadata_without_proof_payloads(self):
        from researchhelper.service import workspace_task_summary
        task=copy.deepcopy(self.task)
        task.update(thread_id='thread-fixture',messages=[{'role':'user','content':'A'}]*3,
            delivery={'version':1,'digest':'frozen','html_sha256':'frozen-html','content':{'large':'do not send'}},
            nodes=[dict(id='evidence',title='取证',status='运行中',large_snapshot=self.snapshot)])
        before=copy.deepcopy(task);summary=workspace_task_summary(task)
        self.assertEqual(summary['message_count'],3)
        self.assertEqual(summary['thread_id'],'thread-fixture')
        self.assertEqual(summary['delivery'],dict(version=1,digest='frozen',html_sha256='frozen-html'))
        self.assertEqual(summary['nodes'],[dict(id='evidence',title='取证',status='运行中')])
        self.assertEqual(task,before)

    def test_unreadable_optional_lists_do_not_hide_the_rest_of_the_task_catalogue(self):
        from researchhelper.service import workspace_task_summary
        task=dict(self.task,messages=None,nodes=[None,42])
        summary=workspace_task_summary(task)
        self.assertEqual(summary['id'],task['id'])
        self.assertEqual(summary['message_count'],0)
        self.assertEqual(summary['nodes'],[])
        self.assertIsNone(task['messages'])

    def test_summary_bootstrap_reads_no_complete_archives_after_save(self):
        archive=self.fixture.server.agent.archive
        with patch.object(archive,'list',side_effect=AssertionError('Task list must use saved headers')), \
             patch('researchhelper.archive.decode_body',side_effect=AssertionError('Opening details is separate')):
            status,boot=self.request(view='workspace-v2',path='/api/bootstrap')
        self.assertEqual(status,200)
        self.assertIn(self.task['id'],[row['id'] for row in boot['tasks']])

    def test_bootstrap_summary_keeps_the_account_boundary(self):
        foreign=self.fixture.server.agent.create('另一个账户的任务')
        foreign['owner_account']='sales'
        self.fixture.server.agent.archive.save(foreign)
        for view in ('workspace-v2','workspace-v1',None):
            with self.subTest(view=view):
                status,boot=self.request(view=view,path='/api/bootstrap')
                self.assertEqual(status,200)
                self.assertIn(self.task['id'],[item['id'] for item in boot['tasks']])
                self.assertNotIn(foreign['id'],[item['id'] for item in boot['tasks']])

    def test_task_index_is_account_scoped_and_never_reads_full_tasks(self):
        archive = self.fixture.server.agent.archive
        other = self.fixture.server.agent.create('另一个账户的任务')
        other['owner_account'] = 'sales'
        archive.save(other)
        path = '/api/task-index'
        self.assertIn(self.request(path=path, cookie=False)[0], (401, 403))
        with patch('researchhelper.archive.decode_body', side_effect=AssertionError('Full task read')), \
             patch.object(archive, 'latest_delivery_versions', return_value={self.task['id']: 1, other['id']: 1}):
            status, index = self.request(path=path, view=None)
        self.assertEqual(status, 200)
        self.assertEqual(set(index), {'account', 'role', 'tasks', 'task_presentations', 'saved_report_versions'})
        self.assertEqual(index['account'], 'admin')
        self.assertEqual(index['saved_report_versions'], {self.task['id']: 1})
        self.assertNotIn(other['id'], json.dumps(index))
        row, = index['tasks']
        self.assertEqual(row['id'], self.task['id'])
        self.assertEqual(row['workspace_summary_version'], 1)
        self.assertTrue({'source_records', 'evidence', 'pending_content', 'materials'}.isdisjoint(row))

    def test_previous_workspace_bootstrap_keeps_its_full_compact_contract(self):
        status,boot=self.request(view='workspace-v1',path='/api/bootstrap')
        self.assertEqual(status,200)
        task=next(item for item in boot['tasks'] if item['id']==self.task['id'])
        self.assertEqual(task['workspace_view_version'],1)
        self.assertNotIn('workspace_summary_version',task)
        self.assertEqual(task['source_records'],self.task['source_records'])
        self.assertNotIn('pending_content',task)

    def test_new_workspace_detail_read_remains_complete(self):
        status,task=self.request(view='workspace-v2')
        self.assertEqual(status,200)
        self.assertNotIn('workspace_summary_version',task)
        self.assertEqual(task['source_records'],self.task['source_records'])
        self.assertEqual(task['questions'],self.task['questions'])

    def test_created_task_response_uses_view_without_starting_research(self):
        status, task = self.request(path='/api/tasks', payload={'question': '另一个隔离视图任务'})
        self.assertEqual(status, 200)
        self.assertEqual(task.get('workspace_view_version'), 1)
        self.assertEqual(task['status'], '待开始')
        self.assertFalse(task.get('has_pending_content'))
        self.assertEqual(task['ledger']['used']['model_calls'], 0)
        self.assertEqual(task['ledger']['used']['data_requests'], 0)

    def test_synthetic_response_shrinks_without_deleting_original(self):
        _, task = self.request()
        raw = len(json.dumps(self.task, ensure_ascii=False).encode())
        view = len(json.dumps(task, ensure_ascii=False).encode())
        self.assertLess(view, raw * .5)
        self.assertEqual(task['source_records'][0]['snapshot'], self.snapshot)
