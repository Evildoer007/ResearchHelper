"""Public exchange ETF turnover, unadjusted closes, and published NAV."""
from collections import defaultdict
from datetime import datetime, time as clock, timedelta
from decimal import Decimal
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from .contracts import ContractError
from .mainland_quotes import (ETF_DAILY as DAILY, ETF_LATEST_POLICY as LATEST_CLOSE_POLICY,
                              daily_endpoint, frozen_latest_close_refs, latest_close_scopes,
                              parse_daily_snapshot, positive_quote, quote_day, quote_snapshot,
                              read_exchange_bytes, verified_quote_rows)

POLICY = 'official_etf_trading_version'
NAV_HISTORY = 'etf_nav_history'
REGISTRY = {
    'official.'+DAILY: dict(version=1, kind='ETF日成交与收盘价', fields={}, raw_only=False),
    'official.'+NAV_HISTORY: dict(version=1, kind='深交所ETF单位净值', fields={}, raw_only=False),
}
TURNOVER = 'etf_exchange_turnover'
CLOSE = 'etf_exchange_close'
NAV = 'etf_exchange_nav'
CELL_KIND = 'exchange_etf_trading_cell'
FIELDS = {TURNOVER: ('成交额', '元'), CLOSE: ('未复权收盘价', '元/份'), NAV: ('单位净值', '元/份')}
AVERAGE = 'etf_daily_turnover_mean_v1'
_CODE = re.compile(r'(?:5[0-9]{5}\.SH|15[0-9]{4}\.SZ)')
TURNOVER_WORDS = re.compile(r'日均成交额|成交金额|成交额|成交活跃度|交投活跃度|流动性')
PREMIUM_WORDS = re.compile(r'收盘折溢价率?|折溢价率?|折价率|溢价率')
EXECUTION_WORDS = re.compile(r'大额(?:成交|交易|买单|订单|执行)?|执行(?:能力|条件|成本|风险)|'
                             r'盘口|买卖价差|滑点|冲击成本|报价深度|可成交')
_WINDOW = re.compile(r'(?:近|过去|最近|前)\s*(?P<n>[0-9]{1,3}|十|二十|三十)\s*个?\s*(?:共同|可比)?交易日')
_CALENDAR_WINDOW = re.compile(r'上半年|下半年|上季度|下季度|年初|今年以来|年内|\d{4}年|'
                              r'(?:近|过去|最近|前)[0-9一二三四五六七八九十半]+个?(?:周|个月|月|季|日|天|年)')
_TICKET = re.compile(r'(?<![0-9.])([0-9]+(?:\.[0-9]{1,4})?)\s*(亿元|万元|元|亿|万)(?=\s*(?:的)?(?:买单|卖单|委托|订单|买入|卖出|交易|下单))')
_TZ = ZoneInfo('Asia/Shanghai')


def trading_terms(task, question):
    if task.get(POLICY) != 1:
        return None
    turnover, premium, execution = (bool(pattern.search(question))
                                    for pattern in (TURNOVER_WORDS, PREMIUM_WORDS, EXECUTION_WORDS))
    if not (turnover or premium or execution):
        return None
    counts = {int(text) if text.isdigit() else {'十': 10, '二十': 20, '三十': 30}[text]
              for text in _WINDOW.findall(question)}
    # Multiple explicitly requested lookback lengths need separate measurements.
    if len(counts) > 1 or any(not 1 <= count <= 200 for count in counts):
        return None
    amount = set()
    if execution:
        for number, unit in _TICKET.findall(question):
            value = Decimal(number) * (100000000 if unit.startswith('亿') else 10000 if unit.startswith('万') else 1)
            if 0 < value <= 1000000000000:
                amount.add(format(value.normalize(), 'f'))
    exact_dates = re.findall(r'\d{4}-\d{2}-\d{2}', question)
    explicit_window = ((turnover or execution) and not counts
                       and (_CALENDAR_WINDOW.search(question) or len(exact_dates) >= 2))
    return dict(turnover=turnover or execution, premium=premium or execution, execution=execution,
                sessions=next(iter(counts), 10), ticket=next(iter(amount)) if len(amount) == 1 else None,
                unresolved_window=bool(explicit_window))


def eligible_close_day(cutoff):
    local = datetime.fromisoformat(cutoff).astimezone(_TZ)
    return (local.date() - timedelta(days=local.time() < clock(15))).isoformat()


def endpoint(operation, code):
    if not isinstance(code, str) or _CODE.fullmatch(code) is None:
        raise ContractError('ETF行情须指定沪深上市基金完整代码')
    number, market = code.split('.')
    if operation == DAILY:
        return daily_endpoint(operation, code)
    if operation == NAV_HISTORY and market == 'SZ':
        url = 'https://www.szse.cn/api/report/ShowReport?'+urlencode(
            dict(SHOWTYPE='xls', CATALOGID='1785_child', TABKEY='tab1', txtDm=number))
        return url, 'https://www.szse.cn/market/product/list/etfList/index.html', 'application/vnd.ms-excel'
    raise ContractError('该市场的ETF交易资料接口未登记')


def validate_request(task, operation, parameters):
    from .draft_sources import local_sources_only, validate_stated_source
    from .etf_comparison import comparison_scope
    from .event_market import event_etf_codes, price_request_scopes
    from .mainland_quotes import close_windows

    if not isinstance(parameters, dict) or set(parameters) != {'ts_code'} or local_sources_only(task):
        raise ContractError('ETF行情请求须指定当前问题中的一只基金')
    scope = comparison_scope(task)
    code = parameters['ts_code']
    fund_comparison = (scope and scope.get('trading') and code in scope['codes']
                       and (operation != NAV_HISTORY or scope['trading']['premium']))
    event_quote = operation == DAILY and any(code in event_etf_codes(scope)
                                             for scope in price_request_scopes(task, 'mainland'))
    latest = (operation == DAILY and not (fund_comparison or event_quote)
              and any(scope['operations'].get(code) == DAILY for scope in latest_close_scopes(task)))
    range_quote = operation == DAILY and any(scope['code'] == code and scope['operation'] == DAILY
                                             for scope in close_windows(task))
    if not (fund_comparison or event_quote or latest or range_quote):
        raise ContractError('本轮未授权该ETF交易资料请求')
    validate_stated_source(task, 'official')
    return endpoint(operation, code)


def trading_requests(task, scope):
    if not scope.get('trading'):
        return []
    from .draft_sources import local_sources_only, validate_stated_source

    if local_sources_only(task):
        return []
    try:
        validate_stated_source(task, 'official')
    except ContractError:
        return []
    requests = []
    question_id = scope.get('question_id', task['questions'][0]['id'])
    for code in scope['codes']:
        operations = [DAILY]
        if scope['trading']['premium']:
            operations.append('etf_pcf' if code.endswith('.SH') else NAV_HISTORY)
        for operation in operations:
            if not any(row.get('source') == 'official' and row.get('operation') == operation
                       and row.get('parameters') == {'ts_code': code} for row in task.get('source_records', ())):
                requests.append(dict(id=operation+'_'+code.replace('.', '_'), source='official',
                     operation=operation, parameters={'ts_code': code}, question_ids=[question_id],
                     selection_reason='核对同日的交易所成交、收盘价和适用单位净值。'))
    return requests


def _nav_records(code, raw):
    from xlrd import XLRDError, open_workbook

    try:
        workbook = open_workbook(file_contents=raw, on_demand=True)
        try:
            sheet = workbook.sheet_by_index(0)
            if (not 1 <= sheet.nrows <= 100 or sheet.ncols != 4
                    or sheet.row_values(0) != ['净值日期', '基金代码', '基金简称', '单位基金净值(元)']):
                raise ContractError('深交所单位净值表头或行数不符')
            rows = [sheet.row_values(index) for index in range(1, sheet.nrows)]
            if any(row[1] != code[:6] for row in rows):
                raise ContractError('深交所单位净值基金代码不符')
            return [(day, value) for day, _, _, value in rows]
        finally:
            workbook.release_resources()
    except (XLRDError, OSError, KeyError, IndexError) as error:
        raise ContractError('深交所单位净值原表无法读取') from error


def parse_snapshot(operation, code, raw):
    if operation == DAILY:
        return parse_daily_snapshot(operation, code, raw)
    url, documentation, _ = endpoint(operation, code)
    entries = [dict(day=quote_day(day), nav=positive_quote(nav), row=index)
               for index, (day, nav) in enumerate(_nav_records(code, raw), start=1)]
    return quote_snapshot(operation, code, raw, url, documentation, entries)


def _validated_rows(record, operation, code):
    return verified_quote_rows(record, operation, code, parse_snapshot)


def download(operation, code, timeout):
    url, referer, mime = endpoint(operation, code)
    return parse_snapshot(operation, code, read_exchange_bytes(url, referer, mime, timeout))


def source_cells(task, scope):
    from .evidence import current_query_reference, current_snapshot_reference
    from .etf_sources import validate_snapshot

    quotes, navs = defaultdict(dict), defaultdict(dict)
    closing = eligible_close_day(task['cutoff'])
    for record in task['source_records']:
        if record.get('source') != 'official':
            continue
        operation = record.get('operation')
        code = record.get('parameters', {}).get('ts_code')
        if code not in scope['codes']:
            continue
        if operation in (DAILY, NAV_HISTORY) and current_query_reference(task, record):
            for row in _validated_rows(record, operation, code):
                if row['day'] <= closing:
                    (quotes if operation == DAILY else navs)[code][row['day']] = (record, row)
        elif operation == 'etf_pcf' and current_snapshot_reference(task, record):
            try:
                snapshot = validate_snapshot(record, task['cutoff'])
                row, = snapshot['data']
            except (ContractError, ValueError):
                continue
            if row['trade_date'] <= closing:
                navs[code][row['trade_date']] = (record, dict(day=row['trade_date'], row=0, nav=row['unit_nav']))
    codes = scope['codes']
    terms = scope['trading']
    common_days = sorted(set.intersection(*(set(quotes[code]) for code in codes))) if codes else []
    turnover_days = common_days[-terms['sessions']:] or None
    if terms['premium']:
        valuation_days = [day for day in common_days if all(day in navs[code] for code in codes)]
        premium_day = valuation_days[-1] if valuation_days else None
    else:
        premium_day = None
    names = {row['code']: row['name'] for row in scope.get('resolved', ())}
    cells = []
    for code in codes:
        selected = set(turnover_days or sorted(quotes[code])[-terms['sessions']:]) if terms['turnover'] else set()
        for day in sorted(selected):
            record, row = quotes[code][day]
            cells.append((record, code, names.get(code, code), TURNOVER, day, row['turnover'], row['row']))
        if premium_day:
            quote, row = quotes[code][premium_day]
            nav, value = navs[code][premium_day]
            cells.extend(((quote, code, names.get(code, code), CLOSE, premium_day, row['close'], row['row']),
                          (nav, code, names.get(code, code), NAV, premium_day, value['nav'], value['row'])))
    return cells
