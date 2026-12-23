"""Retained iFinD captures and separate synthetic inputs for offline contract tests."""

import copy
import gzip
import hashlib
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
CPI_ARCHIVE = ROOT / 'tests/fixtures/ifind-cpi-20261023.json.gz'


def retained_cpi_run(raw=None):
    """Read the original task and receipt without the acceptance directory."""
    payload = CPI_ARCHIVE.read_bytes() if raw is None else raw
    originals = json.loads(gzip.decompress(payload))
    digests = {
        'task': 'fcbc646897807e154d4ac7fa17e734b4ca2b3616b9231e77489fe242618f43f5',
        'receipt': 'b8ae71a7d52320a786fccad67809771ec819ebee4b3503c750cce84c6281e2fa',
    }
    assert set(originals) == set(digests)
    for name, expected in digests.items():
        assert hashlib.sha256(originals[name].encode()).hexdigest() == expected, name
    task, receipt = (json.loads(originals[name]) for name in ('task', 'receipt'))
    assert task['id'] == receipt['task_id']
    return task, receipt


def read_captures(raw, *, grouped):
    data = json.loads(gzip.decompress(raw))
    for capture in data.values() if grouped else (data,):
        if fingerprint(capture['snapshot']) != capture['response_sha256']:
            raise AssertionError('Retained iFinD response hash changed')
    return data


def industry_sample_inputs():
    """Only the two source snapshots needed for a financial sample replay."""
    with gzip.open(ROOT / 'tests/fixtures/complete-financial-content.json.gz', 'rt') as source:
        records = json.load(source)['source_records']
    result = []
    for operation in ('get_limit_policy', 'smart_stock_picking'):
        record, = (row for row in records if row['operation'] == operation)
        if fingerprint(record['snapshot']) != record['hash']:
            raise AssertionError(f'Retained {operation} response hash changed')
        result.append({key: record[key] for key in ('operation', 'parameters', 'snapshot')})
    return result


def simulated_two_day_ohlc(*codes):
    """Deterministic bars for testing routing and fact counts, never a retained quote."""
    from researchhelper.evidence import IFIND_QUOTE_FUNCTION

    dates = ['2026-10-29', '2026-10-30']
    tables = []
    for index, code in enumerate(codes, 1):
        base = 10 * index
        prices = dict(open=[base, base+1], high=[base+2, base+3],
                      low=[base-1, base], close=[base+1, base+2])
        tables.append(dict(thscode=code, time=dates, table=prices))
    params = dict(codes=','.join(codes), indicators='open,high,low,close',
                  startdate=dates[0], enddate=dates[1], functionpara=dict(IFIND_QUOTE_FUNCTION))
    return dict(operation='cmd_history_quotation', parameters=params, snapshot=dict(errorcode=0, tables=tables))


def retained_limit_policy():
    captures = read_captures(FIXED_FINANCIAL_RESPONSES.read_bytes(), grouped=True)
    return captures['get_limit_policy:']['snapshot']


def retained_etf_nav():
    record = json.loads(ETF_UNIT_NAV_AND_SHARES.read_text())
    request = {key: record[key] for key in ('source', 'operation', 'parameters')}
    assert fingerprint(request) == record['provenance']['request_sha256']
    assert fingerprint(record['snapshot']) == record['provenance']['snapshot_sha256']
    return record


def retained_etf_week():
    """The Oct 12-16 slice of the checked-in iFinD NAV and shares response."""
    capture = retained_etf_nav()
    params = dict(capture['parameters'], startdate='2026-10-12', enddate='2026-10-16')
    return params, scoped_etf_nav_reply(capture, params)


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
