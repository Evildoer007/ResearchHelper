"""Exchange daily quote transport and provenance for mainland close readings."""

from base64 import b64decode, b64encode
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
import time
from urllib.parse import urlencode, urlsplit

from .contracts import ContractError, market_date, unique_json_object


ETF_DAILY = 'etf_daily_quotes'
STOCK_DAILY = 'stock_daily_quotes'
ETF_LATEST_POLICY = 'official_etf_latest_close_version'
STOCK_LATEST_POLICY = 'official_stock_latest_close_version'
WINDOW_POLICY = 'official_mainland_close_window_version'
DATED_POLICY = 'official_mainland_dated_close_version'
STOCK_CELL_KIND = 'exchange_stock_close_cell'
REGISTRY = {'official.' + STOCK_DAILY: dict(version=1, kind='A股日收盘价', fields={}, raw_only=False)}
DAILY_OPERATIONS = (ETF_DAILY, STOCK_DAILY)
_ETF_CODE = re.compile(r'(?:5[0-9]{5}\.SH|15[0-9]{4}\.SZ)')
_STOCK_CODE = re.compile(
    r'(?:(?:600|601|603|605|688)\d{3}\.SH|'
    r'(?!000000)(?:(?:000|002|003|300|301)\d{3}|001[2-9]\d{2})\.SZ)')
_QUOTATION_NUMBER = re.compile(
    r'[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?|'
    r'(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)')
_LIMIT = 1024 * 1024


def registered_stock_code(code):
    return isinstance(code, str) and _STOCK_CODE.fullmatch(code) is not None


def dated_closes_enabled(task):
    return type(task.get(DATED_POLICY)) is int and task[DATED_POLICY] == 1 and task.get('research_mode') == 'current'


def close_windows(task):
    """Select only the explicitly requested, unadjusted mainland close ranges."""
    from .draft_sources import _unquoted_local_scope
    from .evidence import declared_security_codes
    from .event_market import _FOREIGN_MAINLAND_PRICES
    from .market_calendar import stated_close_intervals, stated_close_returns
    from .market_series import series_family
    from .subject_scope import scope_question

    if type(task.get(WINDOW_POLICY)) is not int or task[WINDOW_POLICY] != 1 or task.get('research_mode') != 'current':
        return []
    codes = declared_security_codes(task)
    operations = {code: STOCK_DAILY for code in codes if registered_stock_code(code)}
    operations.update({code: ETF_DAILY for code in codes if _ETF_CODE.fullmatch(code) and series_family(code) == 'ETF'})
    if not operations:
        return []
    excluded = {question['id'] for question in task.get('questions', ()) if _FOREIGN_MAINLAND_PRICES.search(
        _unquoted_local_scope(scope_question(task) if question['question'] == task['question'] else question['question']))}
    dated = dated_closes_enabled(task)
    returns = stated_close_returns(task) if dated else set()
    windows = []
    for code, intervals in sorted(stated_close_intervals(task, explicit=True).items()):
        if code not in operations:
            continue
        for first, last, ident in sorted(intervals):
            if ident in excluded or first == last and not dated:
                continue
            scope = dict(code=code, operation=operations[code], question_id=ident,
                         start=first.isoformat(), end=last.isoformat())
            if first == last and (code, first, ident) in returns:
                scope['previous_close'] = True
            windows.append(scope)
    return windows


def window_previous_day(task, scope, calendars):
    if not scope.get('previous_close'):
        return None
    from .market_calendar import close_return_previous_session

    resolved = close_return_previous_session(scope['code'], date.fromisoformat(scope['end']), calendars, task=task)
    return resolved[0][0] if resolved else None


def window_sessions(task, code, first, last, calendars):
    from .mainland_schedule import possible_session_day, scheduled_sessions
    from .market_calendar import mainland_close_available_at_cutoff, verified_session_window

    days = verified_session_window(code, first, last, calendars)
    if days is None:
        days = scheduled_sessions(task, first, last)
    if first == last and dated_closes_enabled(task):
        if not possible_session_day(task, first):
            return ()
        if not mainland_close_available_at_cutoff(task, first.isoformat()):
            return None
    if days is None:
        return None
    return tuple(day for day in days if possible_session_day(task, day)
                 and mainland_close_available_at_cutoff(task, day.isoformat()))


def official_window_matches(record, windows):
    params = record.get('parameters') or {}
    code = params.get('ts_code')
    if record.get('source') != 'official' or params != {'ts_code': code}:
        return []
    linked = record.get('question_ids', ())
    return [scope for scope in windows if scope['code'] == code and scope['operation'] == record.get('operation')
            and scope['question_id'] in linked]


def ifind_window_matches(record, windows, *, task=None, calendars=()):
    from .evidence import IFIND_QUOTE_FUNCTION

    if (record.get('source'), record.get('operation')) != ('ifind', 'cmd_history_quotation'):
        return []
    params = record.get('parameters') or {}
    codes, fields, first, last = (params.get(key) for key in ('codes', 'indicators', 'startdate', 'enddate'))
    if (params.get('functionpara') != IFIND_QUOTE_FUNCTION or not all(isinstance(value, str)
            for value in (codes, fields, first, last)) or 'close' not in fields.split(',')):
        return []
    codes = set(codes.split(','))
    linked = record.get('question_ids', ())
    return [scope for scope in windows if scope['code'] in codes and scope['question_id'] in linked
            and ((window_previous_day(task, scope, calendars) if task is not None else None) or scope['start']) <= last
            and first <= scope['end']]


def window_requests(task, windows):
    """Use at most one exchange snapshot per security, after checking existing readings."""
    from .draft_sources import observations, validate_stated_source
    from .evidence import current_query_reference
    from .market_calendar import mainland_close_available_at_cutoff, retained_calendars

    if not windows:
        return []
    try:
        validate_stated_source(task, 'official')
    except ContractError:
        return []
    facts = observations(task)
    records = {row['id']: row for row in task.get('source_records', ())}
    calendars = retained_calendars(task)
    requests = {}
    for scope in windows:
        code, ident, operation = (scope[key] for key in ('code', 'question_id', 'operation'))
        first, last = (date.fromisoformat(scope[key]) for key in ('start', 'end'))
        if first == last and not mainland_close_available_at_cutoff(task, scope['end']):
            continue
        days = window_sessions(task, code, first, last, calendars)
        needed = {day.isoformat() for day in days} if days is not None else {scope['start'], scope['end']}
        if needed and (previous := window_previous_day(task, scope, calendars)):
            needed.add(previous)
        observed = {row['period'] for row in facts if row['code'] == code and row.get('mainland_close_window')
                    and row.get('value') is not None and ident in records[row['artifact_id']].get('question_ids', ())}
        if not needed - observed or any(
                official_window_matches(record, [scope]) and current_query_reference(task, record)
                for record in records.values()):
            continue
        request = requests.setdefault((code, operation), dict(id=operation+'_'+code.replace('.', '_'),
            source='official', operation=operation, parameters={'ts_code': code}, question_ids=[],
            selection_reason='从上市交易所取得本题区间内缺少的收盘读数。'))
        if ident not in request['question_ids']:
            request['question_ids'].append(ident)
    return list(requests.values())


def window_close_unit(row):
    """Expose a common comparison unit while each source keeps its recorded unit."""
    if not row.get('mainland_close_window') or row.get('field') != 'close':
        return None
    if row.get('source') == 'official':
        return row['unit']
    return '元/份' if _ETF_CODE.fullmatch(row['code']) else '元/股'


def daily_endpoint(operation, code):
    """Resolve only approved cash-market codes to the registered exchange."""
    pattern = {ETF_DAILY: _ETF_CODE, STOCK_DAILY: _STOCK_CODE}.get(operation)
    if not pattern or not isinstance(code, str) or not pattern.fullmatch(code):
        raise ContractError('交易所行情须使用已登记的同类证券代码')
    number, market = code.split('.')
    if market == 'SH':
        url = f'https://yunhq.sse.com.cn:32042/v1/sh1/dayk/{number}?' + urlencode(
            {'select': 'date,close,amount', 'begin': '-100', 'end': '-1'})
        return url, 'https://www.sse.com.cn/market/price/trends/', 'application/json'
    url = 'https://www.szse.cn/api/market/ssjjhq/getHistoryData?' + urlencode(
        dict(marketId=1, code=number, cycleType=32))
    return url, 'https://www.szse.cn/market/trend/index.html?code=' + number, 'application/json'


def quote_day(value):
    text = str(value)
    if re.fullmatch(r'[0-9]{8}', text):
        text = text[:4] + '-' + text[4:6] + '-' + text[6:]
    try:
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', text) or market_date(text) != text:
            raise ValueError
    except (ContractError, ValueError) as error:
        raise ContractError('交易所日度资料含无效日期') from error
    return text


def positive_quote(raw, *, allow_zero=False):
    try:
        text = str(raw).strip()
        if len(text) > 64 or not _QUOTATION_NUMBER.fullmatch(text):
            raise ValueError
        value = Decimal(text.replace(',', ''))
        if (not value.is_finite() or value.as_tuple().exponent < -32 or not 0 <= value <= Decimal('1e14')
                or not value and not allow_zero):
            raise ValueError
        return format(value, 'f')
    except (InvalidOperation, ValueError) as error:
        raise ContractError('交易所日度资料数值或单位不符') from error


def _daily_records(raw, code):
    try:
        data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_json_object, parse_float=Decimal)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ContractError('交易所日行情无法读取') from error
    if not isinstance(data, dict):
        raise ContractError('交易所日行情没有登记的对象结构')
    if code.endswith('.SH'):
        if data.get('code') != code[:6] or not isinstance(data.get('kline'), list):
            raise ContractError('上交所日行情代码或时间序列不符')
        rows = data['kline']
        if any(not isinstance(row, list) or len(row) != 3 for row in rows):
            raise ContractError('上交所日行情未返回请求的三列')
        return rows
    table = data.get('data')
    if (data.get('code') != '0' or not isinstance(table, dict) or table.get('code') != code[:6]
            or not isinstance(table.get('picupdata'), list)):
        raise ContractError('深交所日行情代码或时间序列不符')
    rows = table['picupdata']
    if any(not isinstance(row, list) or len(row) != 9 for row in rows):
        raise ContractError('深交所日行情未返回登记的九列')
    # The official SZSE K-line frontend reads close from column 2 and amount from column 8.
    return [(row[0], row[2], row[8]) for row in rows]


def quote_snapshot(operation, code, raw, url, documentation, entries):
    if not entries or len(entries) > 300 or len({row['day'] for row in entries}) != len(entries):
        raise ContractError('交易所日度原表为空、超限或日期重复')
    return dict(code=code, operation=operation, url=url, documentation=documentation,
                response_sha256=sha256(raw).hexdigest(), original_base64=b64encode(raw).decode('ascii'), rows=entries)


def parse_daily_snapshot(operation, code, raw):
    url, documentation, _ = daily_endpoint(operation, code)
    entries = []
    for index, (day, close, amount) in enumerate(_daily_records(raw, code)):
        turnover = positive_quote(amount, allow_zero=True)
        no_stock_trade = operation == STOCK_DAILY and Decimal(turnover) == 0
        price = (None if no_stock_trade and close in (None, '', '--') else
                 positive_quote(close, allow_zero=no_stock_trade))
        entries.append(dict(day=quote_day(day), close=price, turnover=turnover, row=index))
    return quote_snapshot(operation, code, raw, url, documentation, entries)


def verified_quote_rows(record, operation, code, parse):
    try:
        snapshot = record['snapshot']
        encoded = snapshot['original_base64']
        if len(encoded) > (_LIMIT+2) // 3 * 4:
            return ()
        raw = b64decode(encoded, validate=True)
        if len(raw) > _LIMIT or snapshot != parse(operation, code, raw):
            return ()
    except (ContractError, KeyError, TypeError, ValueError):
        return ()
    return snapshot['rows']


def read_exchange_bytes(url, referer, mime, timeout):
    from .evidence import _PublicFilingConnection

    parsed = urlsplit(url)
    deadline = time.monotonic() + timeout
    conn = _PublicFilingConnection(parsed.hostname, port=parsed.port or 443, timeout=timeout, use_local_proxy=True)
    try:
        conn.request('GET', parsed.path + '?' + parsed.query, headers={
            'Accept': mime, 'Referer': referer, 'Accept-Encoding': 'identity'})
        response = conn.getresponse()
        received_type = response.getheader('Content-Type', '').partition(';')[0].strip().lower()
        allowed = (mime, 'text/plain') if mime == 'application/json' else (mime,)
        if response.status != 200 or received_type not in allowed:
            raise ContractError('交易所日度资料未返回登记格式')
        length = response.getheader('Content-Length')
        if length and (not length.isdigit() or int(length) > _LIMIT):
            raise ContractError('交易所日度资料响应长度异常')
        raw = bytearray()
        while time.monotonic() < deadline:
            if conn.sock is not None:
                conn.sock.settimeout(max(0.001, deadline - time.monotonic()))
            piece = response.read1(min(65536, _LIMIT + 1 - len(raw)))
            if not piece:
                if length and len(raw) != int(length):
                    raise ContractError('交易所日度资料接收不完整')
                return bytes(raw)
            raw.extend(piece)
            if len(raw) > _LIMIT:
                raise ContractError('交易所日度资料超限')
        raise ContractError('交易所日度资料读取超时')
    finally:
        conn.close()


def download_stock(code, timeout):
    url, referer, mime = daily_endpoint(STOCK_DAILY, code)
    return parse_daily_snapshot(STOCK_DAILY, code, read_exchange_bytes(url, referer, mime, timeout))


def latest_close_scopes(task, *, for_report=False):
    """Resolve each requested stock or ETF close independently of other metrics."""
    from .draft_sources import _latest_ifind_unavailable, local_sources_only, validate_stated_source
    from .mainland_schedule import latest_possible_session
    from .market_series import series_family, stated_latest_close_readouts, stated_latest_cutoff

    etf_enabled = type(task.get(ETF_LATEST_POLICY)) is int and task[ETF_LATEST_POLICY] == 1
    stock_enabled = type(task.get(STOCK_LATEST_POLICY)) is int and task[STOCK_LATEST_POLICY] == 1
    if not (etf_enabled or stock_enabled) or task.get('research_mode') != 'current' or local_sources_only(task):
        return []
    try:
        validate_stated_source(task, 'official')
    except ContractError:
        return []
    scopes = []
    for query in stated_latest_close_readouts(task, for_report=for_report):
        operations = {}
        for code in query.get('codes', ()):
            if etf_enabled and series_family(code) == 'ETF' and _ETF_CODE.fullmatch(code):
                operations[code] = ETF_DAILY
            elif stock_enabled and registered_stock_code(code):
                operations[code] = STOCK_DAILY
        question = query['question_id']
        if not operations or not (for_report or _latest_ifind_unavailable(task, question)):
            continue
        end = date.fromisoformat(stated_latest_cutoff(task, next(iter(operations)), 'close'))
        start = end - timedelta(days=query.get('requested_lookback_days', 30) - 1)
        if possible := latest_possible_session(task, start, end):
            scopes.append(dict(operations=operations, start=start.isoformat(), end=end.isoformat(),
                               possible_session=possible.isoformat(), question_id=question,
                               query_codes=tuple(query['codes'])))
    return scopes


def validate_stock_request(task, parameters):
    from .draft_sources import local_sources_only, validate_stated_source
    from .event_market import price_request_scopes

    if not isinstance(parameters, dict) or set(parameters) != {'ts_code'} or local_sources_only(task):
        raise ContractError('个股行情须指定本轮问题中的完整代码')
    code = parameters['ts_code']
    endpoint = daily_endpoint(STOCK_DAILY, code)
    validate_stated_source(task, 'official')
    if any(scope['operations'].get(code) == STOCK_DAILY for scope in latest_close_scopes(task)):
        return endpoint
    if any(code in scope.get('stock_codes', ()) for scope in price_request_scopes(task, 'mainland')):
        return endpoint
    if any(scope['code'] == code and scope['operation'] == STOCK_DAILY for scope in close_windows(task)):
        return endpoint
    raise ContractError('本轮未授权该股票日行情请求')


def latest_close_cell(task, record, scopes):
    """Select the last completed day with positive turnover from the original bytes."""
    from .mainland_schedule import possible_session_day

    operation = record.get('operation')
    if record.get('source') != 'official' or operation not in DAILY_OPERATIONS:
        return None
    parameters = record.get('parameters') or {}
    code = parameters.get('ts_code')
    if parameters != {'ts_code': code}:
        return None
    windows = [(scope['start'], scope['possible_session']) for scope in scopes
               if scope['operations'].get(code) == operation
               and scope['question_id'] in (record.get('question_ids') or ())]
    if not windows:
        return None
    row = max((item for item in verified_quote_rows(record, operation, code, parse_daily_snapshot)
               if Decimal(item['turnover']) > 0 and possible_session_day(task, date.fromisoformat(item['day']))
               and any(first <= item['day'] <= last for first, last in windows)),
              key=lambda item: item['day'], default=None)
    if row is None:
        return None
    return _quoted_cell(record, code, operation, row)


def _quoted_cell(record, code, operation, row):
    locator = dict(table=0, row=row['row'], field='close')
    if operation == STOCK_DAILY:
        locator['kind'] = STOCK_CELL_KIND
    return dict(code=code, period=row['day'], raw_value=row['close'], value=float(row['close']),
                unit='元/股' if operation == STOCK_DAILY else '元/份', locator=locator,
                unit_reference=dict(kind='registered_field', registry='official.' + operation,
                                    artifact_id=record['id'], snapshot_hash=record['hash'], locator=locator))


def window_close_cells(task, record, windows, calendars=()):
    from .mainland_schedule import possible_session_day
    from .market_calendar import mainland_close_available_at_cutoff

    scopes = official_window_matches(record, windows)
    if not scopes:
        return []
    operation, code = scopes[0]['operation'], scopes[0]['code']
    predecessors = {day: scope['end'] for scope in scopes if (day := window_previous_day(task, scope, calendars))}
    cells = []
    for row in verified_quote_rows(record, operation, code, parse_daily_snapshot):
        day = row['day']
        if (row['close'] is None or Decimal(row['turnover']) <= 0
                or not possible_session_day(task, date.fromisoformat(day))
                or not mainland_close_available_at_cutoff(task, day)):
            continue
        if any(scope['start'] <= day <= scope['end'] for scope in scopes):
            cells.append(_quoted_cell(record, code, operation, row))
        elif day in predecessors:
            cells.append(dict(_quoted_cell(record, code, operation, row), previous_close_for=predecessors[day]))
    return cells


def freeze_quote_replay(task, operations):
    from .evidence import current_query_reference
    from .market_calendar import CALENDAR_EVENT_FIELDS

    dispatches = task['ledger']['dispatches']
    return dict(created_at=task['created_at'], events={
        record['id']: {key: dispatches[record['acquisition']['dispatch_index']][key] for key in CALENDAR_EVENT_FIELDS}
        for record in task['source_records'] if record.get('source') == 'official'
        and record.get('operation') in operations and current_query_reference(task, record)})


def frozen_mainland_close_refs(content, facts):
    """Rebind each report link to its captured dispatch and original quote cell."""
    from .evidence import current_query_reference
    from .market_calendar import CALENDAR_EVENT_FIELDS, replay_calendar_windows

    latest = latest_close_scopes(content, for_report=True)
    windows = close_windows(content)
    if not latest and not windows:
        return set()
    records = content.get('source_records', ())
    calendars = replay_calendar_windows(content) if dated_closes_enabled(content) else ()
    source_counts = Counter(row['id'] for row in records)
    fact_counts = Counter(row['id'] for row in facts)
    verified = set()
    for record in records:
        operation = record.get('operation')
        if (source_counts[record['id']] != 1 or record.get('retained_from_version')
                or record.get('source') != 'official' or operation not in DAILY_OPERATIONS):
            continue
        replay = content.get('stock_close_replay' if operation == STOCK_DAILY else 'etf_trading_replay')
        if (not isinstance(replay, dict) or not isinstance(replay.get('events'), dict)
                or not isinstance(replay.get('created_at'), str)):
            continue
        event = replay['events'].get(record['id'])
        receipt = record.get('acquisition')
        if (not isinstance(event, dict) or set(event) != set(CALENDAR_EVENT_FIELDS)
                or (event['source'], event['operation']) != ('official', operation) or not isinstance(receipt, dict)):
            continue
        task = dict(id=content['task_id'], version=content['research_version'], intent=content['intent'],
                    research_mode='current', created_at=replay['created_at'], ledger=dict(dispatches=[event]))
        if not current_query_reference(task, dict(record, acquisition=dict(receipt, dispatch_index=0))):
            continue
        cells = {cell['period']: cell for cell in window_close_cells(content, record, windows, calendars)}
        point = latest_close_cell(content, record, latest)
        for row in facts:
            if (fact_counts[row['id']] != 1 or row['artifact_id'] != record['id'] or row['field'] != 'close'
                    or row.get('source_operation') != operation):
                continue
            cell = cells.get(row['period']) if row.get('mainland_close_window') else point
            if cell and all(row.get(key) == value for key, value in cell.items()):
                verified.add(row['id'])
    return verified


frozen_latest_close_refs = frozen_mainland_close_refs
