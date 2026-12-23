"""Hong Kong listed closes and the HKEX Main Board quotation sheets."""

from base64 import b64decode, b64encode
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
import gzip
from hashlib import sha256
from html import unescape
from io import BytesIO
import re
from urllib.request import Request

from .contracts import ContractError
from .https_transport import open_verified_https


OPERATION = 'hkex_mainboard_day_close'
WINDOW_POLICY = 'hk_listed_close_window_version'
PUBLISHER = '香港交易所主板日报'
CATALOGUE = 'https://www.hkex.com.hk/eng/stat/smstat/dayquot/qtn.asp'
SIMPLIFIED_SITE = 'simplified_site'
_SIMPLIFIED_BASE = 'https://sc.hkex.com.hk/TuniS/'
MAX_DOCUMENT_BYTES = 32 * 1024 * 1024
MAX_COMPRESSED_BYTES = 8 * 1024 * 1024
MAX_REVIEW_GAP_DAYS = 5
_QUOTATIONS = b'<a name = "quotations">QUOTATIONS</a>'
_NEXT_SECTION = b'<a name = "sales_all">SALES RECORDS FOR ALL STOCKS</a>'
_TRADE_ROW = re.compile(rb'^\s*\*?\s*(\d{1,5})\s+(.+?)\s+(HKD|CNY|USD)\s+(.*)$')
_NUMBER = re.compile(rb'\d{1,9}(?:\.\d{1,8})?')
_MONTHS = b'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split()
_CNY_CLOSE = re.compile(r'人民币(?:元)?(?:计价的?)?(?:每日|逐日)?收盘价|收盘价(?:以|用|按|[（(])人民币')
_HKD_CLOSE = re.compile(r'港元|港币|(?<![A-Za-z])HKD(?![A-Za-z])', re.I)
_OTHER_WINDOW_BASIS = re.compile(r'美元|(?<![A-Za-z])USD(?![A-Za-z])|(?:折算|换算)(?:为|成|到)', re.I)


def source_url(day, edition=None):
    try:
        value = date.fromisoformat(day)
        if value.isoformat() != day or not 2000 <= value.year <= 2099:
            raise ValueError
    except (TypeError, ValueError) as error:
        raise ContractError('香港交易所行情须使用明确的交易日') from error
    path = f'www.hkex.com.hk/eng/stat/smstat/dayquot/d{value:%y%m%d}e.htm'
    if edition == SIMPLIFIED_SITE:
        return _SIMPLIFIED_BASE + path
    if edition is not None:
        raise ContractError('港交所日报站点未登记')
    return 'https://' + path


def latest_close_scopes(task, *, for_report=False):
    """Select the appropriate HKEX issue for each explicit recent close."""
    from .draft_sources import _latest_ifind_unavailable, local_sources_only, validate_stated_source
    from .event_market import _hk_quote_currency
    from .market_calendar import (HK_DATED_CLOSE_VERSION, QUOTE_ENDPOINT_POLICY, calendar_market,
                                  replay_calendar_windows, retained_calendars, verified_session_window)
    from .market_series import stated_latest_close_readouts, stated_latest_cutoff

    if (task.get(QUOTE_ENDPOINT_POLICY) != HK_DATED_CLOSE_VERSION or '.HK' not in task.get('question', '').upper()
            or local_sources_only(task) or task.get('materials') or task.get('pending_materials')
            or _hk_quote_currency(task['question']) != 'HKD'):
        return []
    try:
        validate_stated_source(task, 'official')
    except ContractError:
        return []
    calendars = replay_calendar_windows(task) if for_report else retained_calendars(task)
    scopes = []
    for query in stated_latest_close_readouts(task, for_report=for_report):
        codes = list(query['codes'])
        question = query['question_id']
        if (not all(re.fullmatch(r'(?!00000)[0-9]{5}\.HK', code) for code in codes)
                or not (for_report or _latest_ifind_unavailable(task, question))):
            continue
        day = stated_latest_cutoff(task, codes[0], 'close')
        covering_starts = [date.fromisoformat(record['parameters']['startdate']) for record, _ in calendars
                           if record['parameters']['marketcode'] == calendar_market(codes[0])
                           and record['parameters']['startdate'] <= day <= record['parameters']['enddate']]
        if covering_starts:
            limit = date.fromisoformat(day)
            first = max(min(covering_starts), limit-timedelta(days=query.get('requested_lookback_days', 30)-1))
            days = verified_session_window(codes[0], first, limit, calendars)
            if not days:
                continue
            day = days[-1].isoformat()
        scopes.append(dict(codes=codes, start=day, end=day, dated_close=True, latest_close=True,
                           currency='HKD', question_id=question))
    return scopes


def close_windows(task):
    """Use the same subject and metric binding as other stated close windows."""
    from .draft_sources import _unquoted_local_scope
    from .evidence import declared_security_codes
    from .event_market import hk_listed_code
    from .market_calendar import stated_close_intervals
    from .subject_scope import scope_question, subject_key

    if task.get(WINDOW_POLICY) != 1:
        return []
    declared = declared_security_codes(task)
    labels = {subject_key(code).upper(): listed for code in declared
              if (listed := hk_listed_code(code))}
    if not labels:
        return []
    texts = {question['id']: _unquoted_local_scope(scope_question(task) if question['question'] == task['question']
                                                  else question['question'])
             for question in task.get('questions', ())}
    groups = defaultdict(set)
    for code, windows in stated_close_intervals(task, explicit=True).items():
        if code not in labels:
            continue
        for first, last, ident in windows:
            cny = bool(_CNY_CLOSE.search(texts[ident]))
            unambiguous = not cny or len(labels) == len(declared) and not _HKD_CLOSE.search(texts[ident])
            if first < last and unambiguous and not _OTHER_WINDOW_BASIS.search(texts[ident]):
                currency = 'CNY' if cny else 'HKD'
                groups[ident, first.isoformat(), last.isoformat(), currency].add(labels[code])
    return [dict(question_id=ident, start=first, end=last, currency=currency,
                 codes=sorted(codes), hk_close_window=True)
            for (ident, first, last, currency), codes in sorted(groups.items())]


def window_sessions(task, code, first, last, calendars, *, limit=0):
    from .hkex_schedule import scheduled_sessions
    from .market_calendar import hk_close_available_at_cutoff, verified_session_window

    dates = verified_session_window(code, first, last, calendars)
    if dates is None:
        dates = scheduled_sessions(task, first, last)
    else:
        dates = tuple(day for day in dates if hk_close_available_at_cutoff(task, day))
    return dates[-limit:] if dates and limit else dates


def window_downloads(task):
    from .market_calendar import trailing_stock_window

    # A broad price review uses the batch feed. Daily exchange sheets can
    # fill isolated gaps, not replace a failed quarter with dozens of calls.
    review = trailing_stock_window(task)
    for scope in close_windows(task):
        missing = missing_window_downloads(task, scope)
        if review and review['code'] in scope['codes']:
            missing = list(missing)
            if len(missing) > MAX_REVIEW_GAP_DAYS:
                continue
        for parameters in missing:
            yield scope['question_id'], parameters


def missing_window_downloads(task, scope):
    """Ask the exchange only for the admitted local sessions still missing their price."""
    from .event_market import retained_rows
    from .market_calendar import retained_calendars

    if scope['currency'] != 'HKD':
        return
    calendars = retained_calendars(task)
    days = window_sessions(task, scope['codes'][0], date.fromisoformat(scope['start']),
                           date.fromisoformat(scope['end']), calendars, limit=scope.get('sessions', 0))
    if not days:
        return
    present = defaultdict(set)
    for record in task.get('source_records', ()):
        if (record.get('source'), record.get('operation')) not in (
                ('ifind', 'cmd_history_quotation'), ('official', OPERATION)):
            continue
        for row in retained_rows(task, record, scope, calendars=calendars):
            present[row['date']].add(row['code'])
    for day in days:
        key = day.isoformat()
        if missing := sorted(set(scope['codes']) - present[key]):
            yield dict(codes=missing, day=key, currency='HKD')


def trend_windows(task):
    from .event_market import price_trend_scopes

    return [scope for scope in price_trend_scopes(task) if scope.get('hk_listed_trend')]


def available_requests(task, *, include_trends=False):
    from .event_market import HK_LISTED_MARKET, _event_endpoints, market_scopes, retained_rows
    from .market_calendar import hk_close_available_at_cutoff, hk_dated_close_scope, retained_calendars, verified_session_window

    if dated := hk_dated_close_scope(task):
        day = date.fromisoformat(dated['start'])
        if (not hk_close_available_at_cutoff(task, dated['start'])
                or verified_session_window(dated['codes'][0], day, day, retained_calendars(task)) == ()):
            return []
        preferred = {cell['code'] for record in task.get('source_records', ())
                     if (record.get('source'), record.get('operation')) == ('ifind', 'cmd_history_quotation')
                     for cell in retained_rows(task, record, dated)}
        missing = [code for code in dated['codes'] if code not in preferred]
        return [dict(codes=missing, day=dated['start'], currency=dated['currency'])] if missing else []
    scope = market_scopes(task).get(HK_LISTED_MARKET)
    if scope:
        days = _event_endpoints(scope, scope['codes'][0], retained_calendars(task), task=task)
        requests = [dict(codes=scope['codes'], day=day, currency=scope['currency']) for day in (days or ())]
    else:
        requests = [parameters for _, parameters in window_downloads(task)]
    for latest in latest_close_scopes(task):
        parameters = dict(codes=latest['codes'], day=latest['start'], currency=latest['currency'])
        if parameters not in requests:
            requests.append(parameters)
    if include_trends:
        for trend in trend_windows(task):
            requests.extend(params for params in missing_window_downloads(task, trend) if params not in requests)
    return requests


def alternate_parameters(task, parameters):
    from .draft_sources import _unquoted_local_scope
    from .subject_scope import scope_question

    text = _unquoted_local_scope(scope_question(task))
    if re.search(r'(?:(?:只|仅)(?:限|用|取|查询|访问|使用|从)*(?:(?:港交所|HKEX)?英文站|www\.hkex\.com\.hk)|'
                 r'(?:不用|不查|禁止使用)(?:港交所|HKEX)?简体站)', text, re.I):
        return None
    return dict(parameters, edition=SIMPLIFIED_SITE)


def validate_request(task, parameters):
    from .event_market import record_matches_price_scope
    from .market_calendar import retained_calendars

    if 'edition' in parameters:
        primary = {key: value for key, value in parameters.items() if key != 'edition'}
        if parameters != alternate_parameters(task, primary):
            raise ContractError('港交所日报站点未登记')
        parameters = primary
    request = dict(source='official', operation=OPERATION, parameters=parameters)
    for scope in [*close_windows(task), *trend_windows(task)]:
        if scope['currency'] == 'HKD' and record_matches_price_scope(request, scope):
            day = date.fromisoformat(parameters['day'])
            dates = window_sessions(task, scope['codes'][0], date.fromisoformat(scope['start']),
                                    date.fromisoformat(scope['end']), retained_calendars(task),
                                    limit=scope.get('sessions', 0))
            if dates is not None and day in dates:
                return
    if parameters not in available_requests(task):
        raise ContractError('香港交易所日报须匹配本题已声明的证券、币种和查询日期')


def _traded(value):
    return re.fullmatch(rb'(?:[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*)', value) is not None


def _rows(raw, day, codes, currency):
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise ContractError('香港交易所日报超过登记长度')
    when = date.fromisoformat(day)
    header, marker, quotations = raw.partition(_QUOTATIONS)
    zero = b'0?' if when.day < 10 else b''
    date_text = rb'DATE:\s+%s%d %s %d \(' % (zero, when.day, _MONTHS[when.month-1], when.year)
    if (not marker or len(header) > 16000 or not re.search(date_text, header)
            or b'MAIN BOARD AND TRADING ONLY STOCKS' not in header
            or b'THE STOCK EXCHANGE OF HONG KONG LIMITED' not in header):
        raise ContractError('香港交易所日报市场、日期或行情栏目不符')
    table, boundary, _ = quotations.partition(_NEXT_SECTION)
    if not boundary or not re.search(rb'CUR\s+PRV\.CLO\./\s+ASK/\s+HIGH/\s+SHARES TRADED/\s+.*?CLOSING', table[:500], re.S):
        raise ContractError('香港交易所日报收盘列结构不符')
    lines = table.splitlines()
    selected = {}
    for index, line in enumerate(lines[:-1]):
        row = _TRADE_ROW.fullmatch(line)
        if not row:
            continue
        code = f'{int(row[1]):05d}.HK'
        if code not in codes:
            continue
        if code in selected:
            raise ContractError('同一证券在香港交易所日报重复出现')
        selected[code] = None
        if row[3].decode() != currency:
            continue
        leading, following = row[4].split(), lines[index+1].split()
        if (len(leading) != 4 or len(following) != 4 or not _traded(leading[-1]) or not _traded(following[-1])
                or not _NUMBER.fullmatch(following[0]) or not float(following[0]) > 0
                or not lines[index+1].startswith(b' ' * 10)):
            continue  # A suspended or non-traded stock does not supply a valid close.
        selected[code] = dict(code=code, date=day, close=following[0].decode(), currency=currency, table=0, row=index+1,
                              name=unescape(row[2].decode('iso-8859-1')).strip())
    return [selected[code] for code in codes if selected.get(code)]


def snapshot_from_original(raw, parameters):
    day, codes, currency = (parameters[key] for key in ('day', 'codes', 'currency'))
    rows = _rows(raw, day, codes, currency)
    compressed = gzip.compress(raw, compresslevel=5, mtime=0)
    if len(compressed) > MAX_COMPRESSED_BYTES:
        raise ContractError('香港交易所日报归档超过登记长度')
    return dict(url=source_url(day, parameters.get('edition')), day=day, original_sha256=sha256(raw).hexdigest(),
                original_gzip=b64encode(compressed).decode('ascii'), rows=rows)


@lru_cache(maxsize=4)
def _original_rows(encoded, digest, day, codes, currency):
    if len(encoded) > (MAX_COMPRESSED_BYTES + 2) // 3 * 4:
        raise ContractError('香港交易所日报归档超过登记长度')
    compressed = b64decode(encoded, validate=True)
    with gzip.GzipFile(fileobj=BytesIO(compressed)) as source:
        raw = source.read(MAX_DOCUMENT_BYTES+1)
    if len(raw) > MAX_DOCUMENT_BYTES or sha256(raw).hexdigest() != digest:
        raise ContractError('香港交易所日报原件校验失败')
    return tuple(_rows(raw, day, codes, currency))


def validated_snapshot(snapshot, parameters):
    try:
        day = parameters['day']
        if snapshot['url'] != source_url(day, parameters.get('edition')) or snapshot['day'] != day:
            raise ValueError
        rows = list(_original_rows(snapshot['original_gzip'], snapshot['original_sha256'], day,
                                   tuple(parameters['codes']), parameters['currency']))
        if rows != snapshot['rows']:
            raise ValueError
        return [dict(row) for row in rows]
    except (ValueError, KeyError, TypeError, OSError, EOFError) as error:
        raise ContractError('香港交易所日报收盘摘录不能在同一原件复核') from error


def download(parameters, timeout):
    request = Request(source_url(parameters['day'], parameters.get('edition')),
                      headers={'Accept': 'text/html', 'Accept-Encoding': 'identity'})
    with open_verified_https(request, timeout=timeout, follow_redirects=False) as response:
        if response.headers.get_content_type() != 'text/html':
            raise ContractError('香港交易所日报响应格式不符')
        raw = response.read(MAX_DOCUMENT_BYTES+1)
    return snapshot_from_original(raw, parameters)
