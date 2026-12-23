"""Issuer-specific original choices and partial iFinD catalogue responses."""
from copy import deepcopy
import json
import socket
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from tests import ROOT
from tests.test_independent_official_sources import CN_ISSUER, CN_ROW, HK_ISSUER, HK_ROW, cn_raw, hk_raw, params
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, fingerprint
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import (EvidenceCollector, IFIND_REPORT_FIELDS, _filing_catalog,
    data_request_contract, snapshot_record, validate_filing_original_request)
from researchhelper.official_sources import validate_request


def ifind_query(code):
    return dict(codes=code, functionpara={}, beginrDate='2026-10-01', endrDate='2026-10-17',
                outputpara=','.join(key+':Y' for key in IFIND_REPORT_FIELDS))


def ifind_row(code='600519.SH', name='合成发行人甲', **changes):
    row = dict(thscode=code, secName=name, seq='selected', ctime=None, reportDate='2026-10-15',
               reportTitle='季度报告', pdfURL='https://static.cninfo.com.cn/finalpage/2026-10-15/1225000001.PDF')
    return dict(row, **changes)


def original_tool(task, source):
    return next(tool for tool in data_request_contract(task)['tools']
                if tool['source']==source and tool['operation'] in ('filing_original','release_original'))


@pytest.fixture
def setup(tmp_path):
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('No network')):
        agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True)
        try:
            task = agent.create('核对600519.SH、000001.SZ及0700.HK的公告目录',
                objects=['600519.SH','000001.SZ','0700.HK'], cutoff='2026-10-17T18:00:00+08:00')
            yield task
        finally:
            agent.close_runtime()


def test_partial_snapshot_retains_valid_rows_at_exact_original_positions(setup):
    task = setup
    first, third = ifind_row(), ifind_row(seq='second')
    invalid_table = {'table': {key: [value] for key, value in ifind_row(seq='not-selected').items()}}
    invalid_table['table']['reportTitle'] = []
    raw = {'errorcode':0, 'tables':[first, {'seq':'bad'}, third, invalid_table]}
    record = snapshot_record(task, 'ifind', 'report_query', ifind_query(first['thscode']), raw)
    task['source_records'].append(record)
    assert record['status']=='成功待核验' and record['catalog_status']=='部分成功待核验'
    assert record['snapshot']==raw and record['hash']==fingerprint(raw)
    coverage=record['catalog_coverage']
    assert coverage['invalid_location_count']==2 and coverage['returned_rows']==2
    assert [issue['row_locator'] for issue in coverage['invalid_locations']]==[['tables',1],['tables',3]]
    tool = original_tool(task, 'ifind')
    assert tool['candidate_coverage']['invalid_catalogue_locations']==2
    for choice, position in zip(tool['available_selections'], (0,2), strict=True):
        entry = validate_filing_original_request(task, choice)
        assert entry['catalog_ref']['row_locator']==['tables',position]
        assert entry['catalog_ref']['original_fields']==raw['tables'][position]
        assert entry['published_at'] is None
    legacy = deepcopy(record)
    legacy.pop('catalog_read_version')
    assert _filing_catalog(task, legacy)['status']=='返回结构异常'
    assert _filing_catalog(task, legacy)['catalog_entries']==[]


@pytest.mark.parametrize('duplicate', [
    {'seq':'selected'},
    {'table':{'seq':['selected'], 'reportTitle':[]}},
    ifind_row(seq='selected'),
])
def test_ambiguous_identifier_is_excluded_without_losing_independent_candidate(setup, duplicate):
    task = setup
    raw = {'errorcode':0, 'data':[ifind_row(), duplicate, ifind_row(seq='independent')]}
    record = snapshot_record(task, 'ifind', 'report_query', ifind_query('600519.SH'), raw)
    task['source_records'].append(record)
    assert [entry['source_id'] for entry in record['catalog_entries']]==['independent']
    with pytest.raises(ContractError):
        validate_filing_original_request(task, dict(catalog_id=record['id'], source_id='selected'))
    assert validate_filing_original_request(task, dict(catalog_id=record['id'], source_id='independent'))


def test_same_title_remains_selectable_by_issuer_in_both_tool_families(setup):
    task = setup
    collector = EvidenceCollector(offline=False)
    for code,name in [('600519.SH','合成发行人甲'),('000001.SZ','合成发行人乙')]:
        raw = {'errorcode':0,'data':[ifind_row(code,name)]}
        task['source_records'].append(snapshot_record(task,'ifind','report_query',ifind_query(code),raw))
    details = original_tool(task, 'ifind')['selection_details']
    assert {row['title'] for row in details}=={'季度报告'}
    assert {row['issuer_code'] for row in details}=={'600519.SH','000001.SZ'}
    assert len(details)==2
    for row in details:
        assert validate_filing_original_request(task,row['parameters'])['issuer']==row['issuer_code']

    catalogues = [('cninfo', CN_ISSUER, cn_raw([dict(CN_ROW, announcementTitle='季度报告')])),
                  ('hkex', HK_ISSUER, hk_raw([dict(HK_ROW, TITLE='季度报告')]))]
    for channel,issuer,raw in catalogues:
        with patch('researchhelper.source_transport.official_announcement',side_effect=[issuer,raw]):
            task['source_records'].append(collector.external(task,'official','release_catalog',params(channel),{}))
    details = original_tool(task, 'official')['selection_details']
    assert {row['title'] for row in details}=={'季度报告'}
    assert {row['issuer_code'] for row in details}=={'600519.SH','0700.HK'}
    assert len(details)==2
    for row in details:
        selected = validate_request(task, 'release_original', row['parameters'])
        assert (row['channel'], row['issuer_code'], row['listed_date'], row['listed_at'])==(
            selected['channel'], selected['code'], selected['listed_date'], selected['listed_at'])
        assert selected['published_at'] is None


def run_announcement_draft(folder, resources, original_bytes, *, broken_target=False, owner=None):
    """Replay the App's first-draft path with synthetic catalogue and model replies."""
    from types import SimpleNamespace
    from researchhelper.contracts import canonical
    from researchhelper.evidence import filing_record

    requests = []
    phases = []
    other, target = '600519.SH', '000001.SZ'

    def transport(task, source, operation, parameters, credentials):
        assert source=='ifind' and not credentials
        if operation=='get_limit_policy':
            raise ContractError('离线测试无账号策略请求')
        requests.append((operation, deepcopy(parameters)))
        if operation=='report_query':
            code = parameters['codes']
            rows = [ifind_row(code, name='合成发行人甲' if code==other else '合成发行人乙')]
            if code==target:
                rows.append({'seq':'selected' if broken_target else 'incomplete'})
            return snapshot_record(task, source, operation, parameters, {'errorcode':0,'data':rows})
        assert operation=='filing_original'
        directory = validate_filing_original_request(task, parameters)
        assert directory['issuer']==target
        record = filing_record(task, directory, '合成公告.pdf', original_bytes)
        record.update(operation=operation, parameters=deepcopy(parameters), status='成功待核验',
            request_hash=fingerprint(dict(source=source,operation=operation,parameters=parameters)))
        assert record['stages']['parse']=='已解析'
        return record

    def reply(task, messages, *, phase, **options):
        phases.append(phase)
        question_ids = [task['questions'][0]['id']]
        if phase=='draft_plan':
            if not requests:
                actions = [dict(id='catalogue_'+code[:6], source='ifind', operation='report_query',
                    parameters=ifind_query(code), question_ids=question_ids) for code in (other,target)]
            elif not any(operation=='filing_original' for operation,_ in requests):
                payload = json.loads(messages[-1]['content'])
                tool = next(item for item in payload['data_request_contract']['tools']
                            if item['operation']=='filing_original')
                selected = [item for item in tool['selection_details'] if item['issuer_code']==target]
                actions = [dict(id='chosen_original', source='ifind', operation='filing_original',
                    parameters=row['parameters'], question_ids=question_ids,
                    selection_reason='核对平安银行所选公告正文的披露内容。') for row in selected]
            else:
                actions = []
            return canonical(dict(data_requests=actions))
        assert phase=='draft_report'
        selected = [row['id'] for row in task['source_records'] if row['kind']=='filing']
        return canonical(dict(title='两家公司公告核对',
            conclusion='本次按证券代码区分同名公告。',
            logics=[dict(title='所选公告', analysis='公告目录用于定位所选材料。',
                source_refs=selected)],
            risks=['目录覆盖和首发时间仍待核对。']))

    archive = ResearchArchive(folder)
    agent = ResearchAgent(archive, resources, offline=False, model=SimpleNamespace(reason=reply),
        source_credentials={}, require_argument_support=True, draft_first=True)
    agent.collector.external = transport
    try:
        task = agent.create('区分贵州茅台600519.SH和平安银行000001.SZ的同名季度公告，仅在能唯一定位时查平安银行原文。',
            entry='事件', objects=[other,target], research_mode='current',
            limits=dict(model_calls=4,data_requests=12,seconds=600))
        task['synthetic']=True
        if owner is not None:
            task['owner_account']=owner
        archive.save(task)
        task=agent.start(task['id'])
        assert task.get('delivery'), (task.get('error'), phases, requests)
        assert task['ledger']['used']['data_requests']==0
        return dict(task=task,paper=archive.report(task['id'],task['version']),phases=phases,requests=requests)
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('broken_target', [False, True])
def test_first_draft_reads_only_selected_issuer_and_preserves_partial_report(tmp_path, broken_target):
    from tests.test_filing_acquisition_offline import synthetic_pdf
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('No network')):
        result = run_announcement_draft(tmp_path, ROOT, synthetic_pdf(), broken_target=broken_target)
    task = result['task']
    assert task['entry']=='事件'
    assert [operation for operation,_ in result['requests']]==(
        ['report_query','report_query'] if broken_target else ['report_query','report_query','filing_original'])
    assert [row['directory']['issuer'] for row in task['source_records'] if row['kind']=='filing']==(
        [] if broken_target else ['000001.SZ'])
    assert not task['draft_acquisition_coverage']['blocks_report']
    assert '两家公司公告核对' in result['paper']['html']


DIRECT_DIRECTORY_QUESTION = '只用iFinD列出510300.SH从2026年7月1日至10月22日的公告目录，不下载PDF。'


@pytest.mark.parametrize(('case', 'public_state'), [
    ('unavailable', 'complete'), ('partial', 'complete'), ('first_page', 'partial'),
    ('cached_resume', 'complete'), ('offline_resume', 'complete'), ('local_finish', 'complete'),
    ('offline_partial', 'partial'), ('compound_skill', 'complete'), ('compound_ifind', 'complete'),
    ('confirmed_auth_failure', 'complete'), ('unknown_transport', None),
    ('primary_returned', None), ('confirmed_empty', None),
    ('ifind_only', None), ('no_official', None), ('legacy', None),
])
def test_ordinary_directory_uses_one_permitted_public_page(tmp_path, case, public_state):
    from core.session import Session
    from researchhelper.announcement_sources import DIRECTORY_FALLBACK_POLICY
    from researchhelper.planning import input_fingerprint
    from tests.market_observation_fixtures import simulated_ifind_response

    network_case = case in ('confirmed_auth_failure', 'unknown_transport')
    compound = case in ('compound_skill', 'compound_ifind')
    credentials = {'ifind': {'access_token': 'fixture-access'}} if network_case or case == 'compound_ifind' else {}
    session = Session(tmp_path, allow_network=True, source_credentials=credentials)
    agent, archive = session.agent, session.archive
    question = '列一下600519.SH在2026年10月1日至10月17日的公告目录。不下载PDF。'
    if case == 'ifind_only':
        question = '只用iFinD' + question
    elif case == 'no_official':
        question += '不使用巨潮资讯。'
    elif compound:
        question = question.replace('。不下载PDF。', '；查询600519.SH在2026年10月15日的收盘价。不下载PDF。')
    calls = []
    actual = agent.collector.external
    resumable = case in ('cached_resume', 'offline_resume', 'offline_partial', 'local_finish')

    def supply(task, source, operation, parameters, credentials):
        if source == 'official':
            if compound and operation == 'stock_daily_quotes':
                calls.append(operation)
                raise ContractError('受控行情来源不可用')
            assert operation == 'release_catalog'
            return actual(task, source, operation, parameters, credentials)
        assert source == 'ifind'
        calls.append(operation)
        if network_case:
            return actual(task, source, operation, parameters, credentials)
        if operation == 'report_query' and case in ('primary_returned', 'confirmed_empty', 'partial'):
            rows = [] if case == 'confirmed_empty' else [ifind_row()]
            if case == 'partial':
                rows.append({'seq': 'truncated'})
            return simulated_ifind_response(task, operation, parameters, dict(errorcode=0, tables=rows))
        raise ContractError('受控数据来源不可用')

    def official(task, parameters, phase, started, timeout, event, **kwargs):
        assert parameters['code'] == '600519.SH' and parameters['channel'] == 'cninfo'
        assert (parameters['start_date'], parameters['end_date'], parameters['page']) == ('2026-10-01', '2026-10-17', '1')
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        calls.append(phase)
        if phase == 'lookup':
            return CN_ISSUER
        assert phase == 'catalogue'
        if resumable:
            agent.cancel(task['id'])
        count = 30 if case in ('first_page', 'offline_partial') else 2
        rows = [dict(CN_ROW, announcementId=f'cn{i}', announcementTitle=f'公告{i}',
                     adjunctUrl=f'finalpage/2026-10-15/122500{i:04d}.PDF') for i in range(count)]
        return json.dumps(dict(announcements=rows, totalAnnouncement=31 if count == 30 else 2,
                               totalpages=2 if count == 30 else 1, hasMore=count == 30)).encode()

    def ifind_http(task, request, timeout, event):
        assert network_case and event['operation'] == 'report_query'
        if case == 'confirmed_auth_failure':
            raise HTTPError(request.full_url, 401, 'Fixture authentication rejection', {}, None)
        raise TimeoutError('Fixture lost response')

    try:
        task = session.create(question)
        if case == 'legacy':
            task.pop(DIRECTORY_FALLBACK_POLICY)
            task['input_hash'] = input_fingerprint(task)
            archive.save(task)
        with (patch.object(socket.socket, 'connect', side_effect=AssertionError('No network')),
              patch.object(agent.collector, 'external', side_effect=supply),
              patch.object(agent.collector, '_http_json', side_effect=ifind_http),
              patch('researchhelper.source_transport.official_announcement', side_effect=official)):
            final = session.draft(task['id']) if compound else agent.start(task['id'])
            if resumable:
                assert final['status'] == '已取消'
                cancelled_dispatches = deepcopy(final['ledger']['dispatches'])
                if case == 'cached_resume':
                    final = agent.start(task['id'])
                else:
                    agent.close_runtime()
                    resumed = (Session(tmp_path, allow_network=True, source_credentials={})
                               if case == 'local_finish' else Session(tmp_path))
                    try:
                        with patch.object(resumed.agent.collector, 'external', side_effect=AssertionError('Retained only')) as sender:
                            final = (resumed.finish_draft(task['id']) if case == 'local_finish'
                                     else resumed.resume(task['id']))
                        sender.assert_not_called()
                    finally:
                        resumed.agent.close_runtime()
                assert final['ledger']['dispatches'] == cancelled_dispatches
        assert final['delivery'] and final['ledger']['used']['model_calls'] == 0
        assert calls.count('report_query') == 1
        draft = final['draft_report']
        directory = draft['filing_directories'][0] if compound else draft['filing_directory']
        if public_state is None:
            assert calls == ['report_query'] and 'official' not in directory
            expected = {'primary_returned': 'returned', 'confirmed_empty': 'empty'}
            assert directory['status'] == expected.get(case, 'unavailable')
        else:
            assert calls[:3] == ['report_query', 'lookup', 'catalogue'] and calls.count('catalogue') == 1
            assert directory['official']['complete'] is (public_state == 'complete')
            assert len(directory['official']['rows']) == (2 if public_state == 'complete' else 30)
            assert directory['status'] == ('returned' if public_state == 'complete' else 'partial')
            if compound:
                expected = ['cmd_history_quotation'] if case == 'compound_ifind' else []
                assert calls[3:] == [*expected, 'stock_daily_quotes']
                assert final['status'] == '部分完成' and not draft['facts']
                assert any('行情' in gap or '来源不可用' in gap for gap in final['gaps'])
            elif public_state == 'complete':
                assert final['status'] == '已完成' and not final['gaps']
                assert final['questions'][0]['provenance_integrity']['financial_approval'] is False
                if resumable:
                    reference, = final['questions'][0]['provenance_records']
                    assert reference['response_recovery']['dispatch_batch'] == 1
                    assert reference['response_recovery']['recovered_batch'] == 2
            if compound or case in ('unavailable', 'confirmed_auth_failure', 'cached_resume', 'offline_resume', 'local_finish'):
                resolved, = final['resolved_gap_records']
                assert resolved['resolution']['source_refs'] == directory['official']['source_refs']
            if case in ('first_page', 'offline_partial'):
                assert directory['official']['gap'] == '第2页尚未取得。'
                assert '巨潮资讯本次查到30条。第2页尚未取得。' in draft['conclusion']
                assert final['status'] == '部分完成'
    finally:
        agent.close_runtime()


def test_ordinary_directory_fallback_selects_the_registered_publisher(tmp_path):
    from core.session import Session
    from researchhelper.announcement_sources import directory_query
    from researchhelper.evidence import filing_directory_scope

    session = Session(tmp_path, allow_network=True)
    try:
        for code, name in [('510300.SH', 'sse_fund'), ('159919.SZ', 'cninfo_fund'), ('0700.HK', 'hkex'), ('600519.SH', 'cninfo')]:
            task = session.create(f'列一下{code}在2026年10月1日至10月17日的公告目录。')
            query = directory_query(task, filing_directory_scope(task), primary_status='unavailable')
            assert query['channel'] == name
        restricted = session.create('列一下510300.SH在2026年10月1日至10月17日的公告目录。不使用上交所。')
        scope = filing_directory_scope(restricted)
        assert scope is not None
        assert directory_query(restricted, scope, primary_status='unavailable') is None
    finally:
        session.agent.close_runtime()


@pytest.mark.parametrize('scenario', [
    'covered', 'hkex', 'supplier_denied', 'budget', 'inconsistent', 'duplicate', 'ifind_only', 'no_official', 'resume',
    'single_page_count_unset', 'single_page_totals_conflict',
])
def test_exhaustive_directory_keeps_pages_and_coverage_bound_to_one_query(tmp_path, scenario):
    from researchhelper.draft_workflow import direct_readout
    from researchhelper.provenance import validate_query_answer
    from tests.market_observation_fixtures import simulated_ifind_response

    archive = ResearchArchive(tmp_path)
    agent = ResearchAgent(archive, ROOT, offline=False, draft_first=True, isolate_sources=True)
    code = '0700.HK' if scenario == 'hkex' else '600519.SH'
    question = f'查齐{code}从2026年10月1日至10月17日的公告目录，不下载PDF。'
    if scenario == 'ifind_only':
        question = '只用iFinD' + question
    elif scenario == 'no_official':
        question += '不使用巨潮资讯。'
    calls = []
    raw_transport = agent.collector.external
    single_page = scenario in ('single_page_count_unset', 'single_page_totals_conflict')

    def supply(current, source, operation, parameters, credentials):
        if source == 'official':
            assert operation == 'release_catalog'
            return raw_transport(current, source, operation, parameters, credentials)
        assert operation == 'report_query'
        calls.append(('ifind', None))
        if scenario == 'supplier_denied' or single_page:
            raise ContractError('受控iFinD权限错误')
        return simulated_ifind_response(current, operation, parameters,
                                        dict(errorcode=0, tables=[ifind_row(code=code)]))

    def official(current, parameters, phase, started, timeout, event, **options):
        assert (parameters['code'], parameters['start_date'], parameters['end_date']) == (
            code, '2026-10-01', '2026-10-17')
        page = int(parameters['page'])
        calls.append((phase, page))
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        if phase == 'lookup':
            return HK_ISSUER if scenario == 'hkex' else CN_ISSUER
        assert phase == 'catalogue'
        if scenario == 'hkex':
            assert parameters['channel'] == 'hkex'
            rows = [dict(HK_ROW, NEWS_ID=f'hk{i}', TITLE=f'公告{i}',
                         FILE_LINK=f'/listedco/listconews/sehk/2026/1015/20261015{i:05d}_c.pdf')
                    for i in range(100 if page == 1 else 101)]
            return json.dumps(dict(result=json.dumps(rows), recordCnt=101, hasNextRow=page == 1)).encode()
        indexes = range(2 if single_page else 30) if page == 1 else (30,)
        if scenario == 'duplicate' and page == 2:
            indexes = (29,)
        rows = [dict(CN_ROW, announcementId=f'cn{i}', announcementTitle=f'公告{i}',
                     adjunctUrl=f'finalpage/2026-10-15/122500{i:04d}.PDF') for i in indexes]
        if single_page:
            total_records = 3 if scenario == 'single_page_totals_conflict' else 2
            return json.dumps(dict(announcements=rows, totalAnnouncement=2, totalRecordNum=total_records,
                                   totalpages=0, hasMore=False)).encode()
        total = 32 if page == 2 and scenario == 'inconsistent' else 31
        if scenario == 'resume' and page == 1:
            agent.cancel(current['id'])
        return json.dumps(dict(announcements=rows, totalAnnouncement=total, totalpages=2,
                               hasMore=page == 1)).encode()

    limit = 3 if scenario == 'budget' else 8
    try:
        task = agent.create(question, research_mode='current', limits=dict(model_calls=3, data_requests=limit, seconds=300))
        assert direct_readout(task)[0] == 'filing_directory'
        with (patch.object(socket.socket, 'connect', side_effect=AssertionError('No network')),
              patch.object(agent.collector, 'external', side_effect=supply),
              patch('researchhelper.source_transport.official_announcement', side_effect=official)):
            done = agent.start(task['id'])
            if scenario == 'resume':
                assert done['status'] == '已取消'
                assert done['ledger']['used']['data_requests'] == 3
                done = agent.start(task['id'])
        assert done.get('delivery'), done.get('error')
        directory = done['draft_report']['filing_directory']
        assert done['ledger']['used']['model_calls'] == 0
        report = archive.report(task['id'], done['version'])
        if scenario in ('ifind_only', 'no_official'):
            assert calls == [('ifind', None)]
            assert directory['status'] == 'partial' and directory['official'] is None
            assert '完整覆盖尚未核实' in report['html']
            return
        assert calls == [('ifind', None), ('lookup', 1), ('catalogue', 1)] + (
            [] if scenario == 'budget' or single_page else [('catalogue', 2)])
        coverage = directory['official']
        expected_rows = 2 if single_page else 101 if scenario == 'hkex' else 30 if scenario in ('budget', 'duplicate') else 31
        assert len(coverage['rows']) == expected_rows
        assert ('披露易' if scenario == 'hkex' else '巨潮资讯') in report['html']
        if scenario == 'budget':
            assert coverage['gap'] == '第2页尚未取得。' and not coverage['complete']
        elif scenario in ('inconsistent', 'single_page_totals_conflict'):
            assert '不一致' in coverage['gap'] and not coverage['complete']
        elif scenario == 'duplicate':
            assert '重复' in coverage['gap'] and not coverage['complete']
        else:
            assert directory['status'] == 'returned' and coverage['complete']
            assert f'{expected_rows}条' in report['html']
            assert validate_query_answer(done, done['questions'][0])['receipt']['financial_approval'] is False
        if scenario == 'resume':
            from researchhelper.draft_workflow import _record_directory_answer

            assert done['status'] == '已完成'
            tampered = deepcopy(done)
            recovered = next(row for row in tampered['source_records'] if row.get('response_recovery'))
            recovered['response_recovery']['checkpoint_id'] = 'unrelated-response'
            assert len(coverage['source_refs']) == 2 and directory['source_ref']
            _record_directory_answer(tampered, directory)
            assert tampered['questions'][0]['status'] == '未回答'
            assert 'provenance_integrity' not in tampered['questions'][0]
        if scenario == 'single_page_count_unset':
            assert '巨潮资讯共查到2条' in done['draft_report']['conclusion']
            assert 'iFinD' not in done['draft_report']['conclusion']
        if not coverage['complete']:
            assert directory['status'] == 'partial'
    finally:
        agent.close_runtime()


def test_interrupted_directory_delivery_reuses_the_retained_response(tmp_path):
    from core.session import Session
    from tests.market_observation_fixtures import append_simulated_ifind_response
    from researchhelper import draft_workflow

    fixture = json.loads((ROOT/'tests/fixtures/ifind-etf-filing-catalogue.json').read_text())
    archive = ResearchArchive(tmp_path/'store')
    agent = ResearchAgent(archive, ROOT, offline=True, draft_first=True)
    session = Session.__new__(Session)
    session.agent, session.archive = agent, archive
    advance = draft_workflow._phase

    def interrupted(engine, task, node_id, status):
        if (node_id, status) == ('compose', '运行中'):
            raise ContractError('受控中断于出稿之前')
        return advance(engine, task, node_id, status)

    try:
        task = agent.create(DIRECT_DIRECTORY_QUESTION, research_mode='current')
        append_simulated_ifind_response(task, 'report_query', fixture['request'], fixture['response'])
        archive.save(task)
        with (patch.object(agent.collector, 'external', side_effect=AssertionError('No new dispatch')),
              patch.object(draft_workflow, '_phase', side_effect=interrupted)):
            stopped = agent.start(task['id'])
        assert stopped['status'] == '失败' and not stopped.get('delivery')
        with patch.object(agent.collector, 'external', side_effect=AssertionError('No new dispatch')):
            recovered = session.finish_draft(task['id'])
        assert recovered['status'] == '已完成' and recovered['version'] == task['version']
        assert recovered['run_mode'] == 'local_draft'
        assert len(recovered['draft_report']['filing_directory']['rows']) == 36
        assert recovered['ledger']['dispatches'] == stopped['ledger']['dispatches']
        assert recovered['ledger']['used']['model_calls'] == 0
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('outcome', ['returned', 'empty', 'partial', 'unavailable', 'offline'])
def test_direct_directory_formats_the_actual_metadata_without_a_model(tmp_path, outcome):
    from lxml import html
    from core.session import Session
    from researchhelper.contracts import charge, now
    from researchhelper.evidence import _record_current_acquisition
    from researchhelper.provenance import validate_query_answer

    fixture = json.loads((ROOT/'tests/fixtures/ifind-etf-filing-catalogue.json').read_text())
    archive = ResearchArchive(tmp_path/'store')
    agent = ResearchAgent(archive, ROOT, offline=outcome=='offline', require_argument_support=True, draft_first=True)
    session = Session.__new__(Session)
    session.archive, session.agent = archive, agent
    calls = []

    def supply(task, source, operation, parameters, _credentials):
        calls.append((source, operation))
        assert (source, operation, parameters) == ('ifind', 'report_query', fixture['request'])
        charge(task['ledger'], 'data_requests')
        if outcome == 'unavailable':
            raise ContractError('受控取数失败')
        if outcome == 'empty':
            payload = dict(errorcode=0, tables=[])
        else:
            payload = deepcopy(fixture['response'])
            if outcome == 'partial':
                payload['tables'].extend([{'seq': 'truncated'}, ifind_row(code='600519.SH', seq='other-issuer')])
        record = snapshot_record(task, source, operation, parameters, payload)
        event = dict(kind='data_requests', source=source, operation=operation, status='成功', time=now(),
            batch=task['batch'], fingerprint=record['request_hash'], transport_isolated=True,
            network_request_started=True, network_worker_reaped=True, synthetic_test_double=True)
        task['ledger']['dispatches'].append(event)
        return _record_current_acquisition(task, record, event)

    try:
        task = agent.create(DIRECT_DIRECTORY_QUESTION, research_mode='current')
        assert task['questions'][0]['kind'] == 'fact'
        assert agent.can_run_without_model(task)
        with (patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden')),
              patch.object(agent.collector, 'external', side_effect=supply)):
            done = session.draft(task['id']) if outcome == 'returned' else agent.start(task['id'])
        assert done.get('delivery'), done.get('error')
        assert calls == ([] if outcome == 'offline' else [('ifind', 'report_query')])
        assert done['ledger']['used']['model_calls'] == 0
        complete = outcome in ('returned', 'empty')
        assert done['status'] == ('已完成' if complete else '部分完成')
        assert next(node['status'] for node in done['nodes'] if node['id'] == 'evidence') == (
            '成功' if complete else '部分成功')
        question, = done['questions']
        assert question['status'] == ('已回答' if complete else '未回答')
        if complete:
            assert validate_query_answer(done, question)['receipt']['financial_approval'] is False
        draft = done['draft_report']
        assert not draft['facts'] and not draft['calculations'] and not done['theses']
        directory = draft['filing_directory']
        assert directory['status'] == ('unavailable' if outcome == 'offline' else outcome)
        assert directory['rejected'] == (2 if outcome == 'partial' else 0)
        report = archive.report(task['id'], done['version'])
        tree = html.document_fromstring(report['html'])
        table = tree.xpath('//section[@id="filing-directory"]//tbody/tr')
        if outcome in ('returned','partial'):
            columns = fixture['response']['tables'][0]['table']
            expected = sorted(zip(columns['reportDate'], columns['reportTitle'], map(str,columns['seq']), strict=True),
                              key=lambda row: row[0], reverse=True)
            assert [(row['date'],row['title'],row['source_id']) for row in directory['rows']] == expected
            assert [(row[1].text_content(),row[0].text_content()) for row in table] == [(day,title) for day,title,_ in expected]
            assert '36条可核对记录' in draft['conclusion']
        else:
            assert not directory['rows'] and not table
            assert ('本次返回为空' in draft['conclusion']) == (outcome == 'empty')
            assert ('暂未取得' in draft['conclusion']) == (outcome in ('unavailable','offline'))
    finally:
        agent.close_runtime()


@pytest.mark.parametrize('question', [
    DIRECT_DIRECTORY_QUESTION + '并分析公告对下一交易日的影响。',
    DIRECT_DIRECTORY_QUESTION.replace('只用iFinD', '仅用披露易'),
    DIRECT_DIRECTORY_QUESTION.replace('510300.SH', '510300.SH和510500.SH'),
    DIRECT_DIRECTORY_QUESTION.replace('10月22日', '2099年1月1日'),
    DIRECT_DIRECTORY_QUESTION.replace('公告目录', '公告正文和财务数据'),
])
def test_direct_directory_does_not_drop_other_research_requirements(tmp_path, question):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, require_argument_support=True, draft_first=True)
    try:
        task = agent.create(question, research_mode='current')
        assert task['questions'][0]['kind'] == 'investment'
        assert not agent.can_run_without_model(task)
    finally:
        agent.close_runtime()
