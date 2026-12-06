"""Retained iFinD bytes with explicitly simulated, same-task dispatch receipts."""

import copy
import gzip
import json
import tempfile

from tests import ROOT
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import charge, fingerprint, now
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import (
    _record_current_acquisition,
    api_value_reference,
    current_snapshot_reference,
    snapshot_record,
)

ETF_CLOSES = ROOT / 'tests/fixtures/ifind-etf-closes.json.gz'
ETF_UNIT_NAV_AND_SHARES = ROOT / 'tests/fixtures/ifind-etf-unit-nav-and-shares.json'
INDEX_CAPTURES = ROOT / 'tests/fixtures/ifind-index-members-and-quotes.json.gz'
INDEX_OHLC = ROOT / 'tests/fixtures/ifind-index-ohlc.json.gz'
FIXED_FINANCIAL_RESPONSES = ROOT / 'tests/fixtures/ifind-fixed-financial-responses.json.gz'


def read_captures(raw, *, grouped):
    data = json.loads(gzip.decompress(raw))
    for capture in data.values() if grouped else (data,):
        if fingerprint(capture['snapshot']) != capture['response_sha256']:
            raise AssertionError('Retained iFinD response hash changed')
    return data


def retained_etf_nav():
    record = json.loads(ETF_UNIT_NAV_AND_SHARES.read_text())
    request = {key: record[key] for key in ('source', 'operation', 'parameters')}
    assert fingerprint(request) == record['provenance']['request_sha256']
    assert fingerprint(record['snapshot']) == record['provenance']['snapshot_sha256']
    return record


def scoped_etf_nav_reply(record, parameters):
    begin, end = parameters['startdate'], parameters['enddate']
    held = record['parameters']
    assert held['startdate'] <= begin <= end <= held['enddate']
    assert parameters['codes'] == held['codes'] and parameters['functionpara'] == held['functionpara']
    table, = record['snapshot']['tables']
    fields = [item['indicator'] for item in parameters['indipara']]
    assert all(item in held['indipara'] for item in parameters['indipara'])
    selected = [i for i, day in enumerate(table['time']) if begin <= day <= end]
    return dict(errorcode=0, tables=[dict(thscode=table['thscode'], time=[table['time'][i] for i in selected],
        table={field: [table['table'][field][i] for i in selected] for field in fields})])


def simulated_ifind_response(task, operation, parameters, snapshot):
    record = snapshot_record(task, 'ifind', operation, copy.deepcopy(parameters), copy.deepcopy(snapshot))
    event = dict(kind='data_requests', source='ifind', operation=operation, status='成功',
                 batch=task['batch'], fingerprint=record['request_hash'], time=now(),
                 transport_isolated=True, network_request_started=True, network_worker_reaped=True,
                 synthetic_test_double=True)
    charge(task['ledger'], 'data_requests')
    task['ledger']['dispatches'].append(event)
    return _record_current_acquisition(task, record, event)


def append_simulated_ifind_response(task, operation, parameters, snapshot):
    record = simulated_ifind_response(task, operation, parameters, snapshot)
    task['source_records'].append(record)
    return record


def append_index_member_replay(task, samples):
    member_list, prices = (samples[key] for key in ('members', 'prices'))
    day, code = '2026-10-16', '600519.SH'
    table = next(row for row in prices['snapshot']['tables'] if row['thscode'] == code)
    close = table['table']['close'][table['time'].index(day)]
    append_simulated_ifind_response(task, 'data_pool', member_list['parameters'], member_list['snapshot'])
    # Project one exact original cell into the single-security follow-up shape.
    parameters = dict(prices['parameters'], codes=code, startdate=day, enddate=day)
    snapshot = dict(errorcode=0, tables=[dict(thscode=code, time=[day], table=dict(close=[close]))])
    return append_simulated_ifind_response(task, 'cmd_history_quotation', parameters, snapshot)


def etf_close_replay(capture, question='核对沪深300ETF510300.SH从2026年9月22日至10月22日的收盘价。'):
    with tempfile.TemporaryDirectory(prefix='rh-retained-etf-') as directory:
        agent = ResearchAgent(ResearchArchive(directory), ROOT, offline=True, require_argument_support=True)
        try:
            task = agent.create(question, entry='ETF', research_mode='current')
        finally:
            agent.close_runtime()
    record = append_simulated_ifind_response(task, 'cmd_history_quotation', capture['parameters'], capture['snapshot'])
    if record['hash'] != capture['response_sha256']:
        raise AssertionError('Replaying ETF prices changed the retained response')
    return task, record


def close_price_proposals(task, record):
    question_ids = [task['questions'][0]['id']]
    availability = current_snapshot_reference(task, record)
    value_reference = api_value_reference(record)
    table = record['snapshot']['tables'][0]
    return [dict(id=f'close_{position + 1}', artifact_id=record['id'], object=table['thscode'],
                 record_locator=dict(table=0, row=position, field='close'), nature='已实现事实',
                 question_ids=question_ids, availability=availability,
                 api_value_reference=value_reference, published_at=None,
                 publication=dict(at=None, basis_ref=None, precision='未知', timezone='未知', certainty='未知',
                                  basis='行情响应的观测日期不能证明首次公开日期'),
                 review=dict(question_ids=question_ids, allowed_natures=['已实现事实'],
                             conditions=['仅适用于留存行情的明确标的及交易日'],
                             reason='核对该交易日的实际收盘价'))
            for position in range(len(table['time']))]
