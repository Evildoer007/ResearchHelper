"""Read the Shanghai Stock Exchange's public XBRL performance overview."""
from collections import Counter
import hashlib
import json
import re
from urllib.parse import urlencode
from urllib.request import Request

from .contracts import ContractError, fingerprint, unique_json_object
from .https_transport import open_verified_https

POLICY = 'sse_financial_overview_version'
OPERATION = 'sse_financial_overview'
PUBLISHER = '上交所XBRL经营业绩概览'
UNIT = '万元'
PAGE = 'https://www.sse.com.cn/disclosure/listedinfo/listedcompanies/index_detail.shtml'
ENDPOINT = 'https://query.sse.com.cn/commonSoaQuery.do'
QUERY = 'COMMON_SSE_PL_XBRL_YJGL_XQ'
PERIODS = {'0630': '1000', '1231': '5000'}
FIELDS = {
    # S2020_0010 is 营业总收入 and may include a finance subsidiary's interest
    # income. The overview does not provide the separate 营业收入 line.
    'ths_ncf_from_oa_stock': ('S2090_0060', '经营现金流净额'),
    # Preserve the exchange's ordinary-share scope and the distinct adjusted measure.
    'sse_common_profit': ('S2090_0040', '归属于普通股股东的净利润'),
    'sse_adjusted_profit': ('S2090_0050', '扣非净利润'),
}
_CODE = re.compile(r'(?:600|601|603|605|688|689)\d{3}\.SH')
_PERIOD = re.compile(r'(?:19|20)\d{2}(?:0630|1231)')
_NUMBER = re.compile(r'-?(?:\d{1,3}(?:,\d{3})+|\d{1,16})(?:\.\d{1,8})?')
_MAX_BYTES = 96 * 1024


def _request_years(parameters):
    if not isinstance(parameters, dict) or set(parameters) != {'code', 'fields_by_period'}:
        raise ContractError('上交所财务概览须指定证券及报告期字段')
    code, scopes = parameters['code'], parameters['fields_by_period']
    if (not isinstance(code, str) or not _CODE.fullmatch(code)
            or not isinstance(scopes, dict) or not 1 <= len(scopes) <= 6
            or any(not isinstance(period, str) or not _PERIOD.fullmatch(period)
                   or not isinstance(fields, list) or not 1 <= len(fields) <= len(FIELDS)
                   or any(not isinstance(field, str) or field not in FIELDS for field in fields)
                   or fields != sorted(set(fields)) for period, fields in scopes.items())):
        raise ContractError('上交所财务概览仅接受已登记的沪市A股、半年或全年报告期和字段')
    years = sorted({int(period[:4]) for period in scopes})
    if years[-1] - years[0] > 2:
        raise ContractError('上交所财务概览单次核对最多连续三年的报告期')
    return range(years[-1], years[-1] - 4, -1)


def source_url(parameters):
    years = _request_years(parameters)
    return ENDPOINT + '?' + urlencode(dict(isPagination='false', sqlId=QUERY, stockId=parameters['code'][:6],
                                           reportYear=','.join(map(str, years))))


def source_page(code, period):
    return PAGE + '?' + urlencode(dict(COMPANY_CODE=code[:6], REPORT_PERIOD_ID=PERIODS[period[4:]],
                                       REPORT_YEAR=period[:4]))


def _overview_scope(task):
    from .announcement_sources import _NO_OFFICIAL
    from .draft_sources import (_FINANCIAL_ORIGINAL_ONLY, _NO_PDF, _unquoted_local_scope, direct_compound_scope,
                                local_sources_only, validate_stated_source)
    from .financial_sources import direct_financial_scope, stated_financial_input_scope

    question = _NO_PDF.sub('', _unquoted_local_scope(task['question']))
    if (task.get(POLICY) != 1 or task.get('research_mode') != 'current' or local_sources_only(task)
            or _NO_OFFICIAL.search(question) or _FINANCIAL_ORIGINAL_ONLY.search(question)):
        return None
    try:
        validate_stated_source(task, 'official')
    except ContractError:
        return None
    if scope := direct_financial_scope(task):
        return scope
    if (compound := direct_compound_scope(task)) and compound['financial']:
        return compound['financial']
    return stated_financial_input_scope(task)


def _supported(cell):
    code, field, period, statement = cell
    return statement == '1' and field in FIELDS and _CODE.fullmatch(code) and _PERIOD.fullmatch(period)


def _eligible_cells(task, scope):
    """Reuse accompanying earnings from the same response, never as iFinD field aliases."""
    from .opportunity import requested
    from .subject_scope import scope_question

    cells = set(scope['cells'])
    if not requested(task):
        return cells
    text = scope_question(task)
    if re.search(r'只(?:用|看|需|查|取|分析)|仅(?:限|用|看|需|查|取|分析)|(?:不|排除|忽略)[^，。；]{0,10}(?:盈利|净利|利润|扣非)', text):
        return cells
    for code, field, period, statement in tuple(cells):
        if field == 'ths_ncf_from_oa_stock' and statement == '1':
            cells.update((code, item, period, statement) for item in ('sse_common_profit', 'sse_adjusted_profit'))
    return cells


def validate_request(task, parameters):
    _request_years(parameters)
    scope = _overview_scope(task)
    cells = {(parameters['code'], field, period, '1')
             for period, fields in parameters['fields_by_period'].items() for field in fields}
    if not scope or not cells <= _eligible_cells(task, scope):
        raise ContractError('上交所财务概览仅核对本次明确要求的当前披露值')


def requests(task, scope, covered):
    """Plan a lookup for the remaining eligible cells, grouped by exchange query window."""
    scope_cells = scope.get('cells')
    if not scope_cells or not any(_supported(cell) for cell in scope_cells - covered):
        return []
    allowed = _overview_scope(task)
    if not allowed:
        return []
    pending = {}
    remainder = dict(scope, cells=(allowed['cells'] & scope_cells) - covered)
    for cell in sorted(_eligible_cells(task, remainder) - covered):
        if _supported(cell):
            code, field, period, _ = cell
            pending.setdefault(code, {}).setdefault(period, []).append(field)
    result = []
    for code, by_period in pending.items():
        while by_period:
            anchor = int(max(by_period)[:4])
            periods = sorted(period for period in by_period if int(period[:4]) >= anchor - 2)
            fields = {period: by_period.pop(period) for period in periods}
            purpose = ('同一份上交所经营业绩概览交叉核对经营现金流、普通股股东净利润与扣非净利润。'
                       if any('sse_common_profit' in items for items in fields.values())
                       else '按证券和报告期补取上交所公开的经营现金流净额。')
            result.append(dict(id=f'sse_financial_{code[:6]}_{anchor}', source='official', operation=OPERATION,
                parameters=dict(code=code, fields_by_period=fields), question_ids=scope['question_ids'],
                selection_reason=purpose))
    return result


def _original_cells(original, parameters):
    years = _request_years(parameters)
    try:
        payload = json.loads(original, object_pairs_hook=unique_json_object)
    except (ValueError, RecursionError) as error:
        raise ContractError('上交所财务概览未返回可读取的原始数据') from error
    if (not isinstance(payload, dict) or payload.get('sqlId') != QUERY
            or any(payload.get(key) for key in ('actionErrors', 'fieldErrors'))
            or not isinstance(rows := payload.get('result'), list) or len(rows) > len(years) * len(PERIODS)):
        raise ContractError('上交所财务概览返回结构不符')
    code = parameters['code']
    requested = parameters['fields_by_period']
    year_labels = {str(year) for year in years}
    results = {}
    for index, row in enumerate(rows):
        if (not isinstance(row, dict) or row.get('STOCK_ID') != code[:6]
                or row.get('REPORT_YEAR') not in year_labels):
            raise ContractError('上交所财务概览返回的证券或年度不符')
        for suffix, filing in PERIODS.items():
            period = row['REPORT_YEAR'] + suffix
            if row.get('REPORT_PERIOD_ID') != filing or period not in requested:
                continue
            if period in results:
                results[period] = []  # Duplicated periods have no unique original cell.
                break
            results[period] = []
            for field in requested[period]:
                key, _ = FIELDS[field]
                amount = row.get(key)
                if isinstance(amount, str) and len(amount) <= 32 and _NUMBER.fullmatch(amount):
                    results[period].append(dict(period=period, field=field, original_text=amount,
                                                value=amount.replace(',', ''), row=index, column=key))
    return [cell for period in sorted(results) for cell in results[period]]


def make_snapshot(raw, parameters):
    if len(raw) > _MAX_BYTES:
        raise ContractError('上交所财务概览返回超出范围')
    try:
        original = raw.decode('utf-8')
    except UnicodeError as error:
        raise ContractError('上交所财务概览编码不符') from error
    return dict(url=source_url(parameters), original_text=original, original_sha256=hashlib.sha256(raw).hexdigest(),
                cells=_original_cells(original, parameters))


def validated_snapshot(snapshot, parameters):
    if not isinstance(snapshot, dict) or not isinstance(original := snapshot.get('original_text'), str):
        raise ContractError('上交所财务概览缺少原始数据')
    if len(original) > _MAX_BYTES:
        raise ContractError('上交所财务概览原始数据超出范围')
    if snapshot != make_snapshot(original.encode('utf-8'), parameters):
        raise ContractError('上交所财务概览原值与留存响应不一致')
    return snapshot['cells']


def is_overview_flow(row):
    """Recognise registered income and cash-flow periods, never balance-sheet levels."""
    return (row.get('source_operation') == OPERATION and row.get('period_basis') == PUBLISHER
            and row.get('field') in FIELDS and _PERIOD.fullmatch(str(row.get('period'))) is not None
            and row.get('locator', {}).get('field') == FIELDS[row['field']][0])


def retained_cells(task, record):
    from .evidence import current_query_reference

    if not current_query_reference(task, record):
        return ()
    try:
        validate_request(task, record['parameters'])
        return validated_snapshot(record['snapshot'], record['parameters'])
    except (ContractError, KeyError, TypeError, ValueError):
        return ()


def cell_locator(cell):
    return dict(kind=OPERATION, table='result', row=cell['row'], field=cell['column'],
                original_text=cell['original_text'])


def freeze_replay(task):
    from .market_calendar import CALENDAR_EVENT_FIELDS

    events = {}
    for record in task.get('source_records', ()):
        if (record.get('source'), record.get('operation')) != ('official', OPERATION) or not retained_cells(task, record):
            continue
        index = record['acquisition']['dispatch_index']
        event = task['ledger']['dispatches'][index]
        events[record['id']] = dict(index=index, event={key: event[key] for key in CALENDAR_EVENT_FIELDS})
    if events:
        return dict(task_id=task['id'], research_version=task['version'], input_hash=task['input_hash'],
                    created_at=task['created_at'], events=events)
    return None


def verified_report_refs(content, facts):
    """Trace detached report numbers to the exact retained row, field and readout."""
    from .evidence import current_query_reference
    from .market_calendar import CALENDAR_EVENT_FIELDS

    replay = content.get('sse_financial_replay')
    if (content.get('research_mode') != 'current' or not isinstance(replay, dict)
            or not isinstance(events := replay.get('events'), dict)
            or any(replay.get(key) != content.get(key) for key in ('task_id', 'research_version', 'input_hash'))):
        return set()
    sources = content.get('source_records', [])
    source_counts = Counter(record.get('id') for record in sources)
    fact_counts = Counter(fact.get('id') for fact in facts)
    verified = set()
    for record in sources:
        ident = record.get('id')
        saved = events.get(ident)
        if source_counts[ident] != 1 or not isinstance(saved, dict):
            continue
        try:
            event = saved['event']
            receipt = record['acquisition']
            if (set(event) != set(CALENDAR_EVENT_FIELDS) or event['source'] != 'official'
                    or event['operation'] != OPERATION or (record['source'], record['operation']) != ('official', OPERATION)
                    or receipt['dispatch_index'] != saved['index']):
                continue
            task = dict(id=replay['task_id'], version=replay['research_version'], intent=content['intent'],
                        research_mode='current', created_at=replay['created_at'], ledger=dict(dispatches=[event]))
            if not current_query_reference(task, dict(record, acquisition=dict(receipt, dispatch_index=0))):
                continue
            params = record['parameters']
            cells = {(cell['period'], cell['field']): cell for cell in validated_snapshot(record['snapshot'], params)}
        except (ContractError, KeyError, TypeError, ValueError):
            continue
        for row in facts:
            if (row.get('artifact_id') != ident or fact_counts[row['id']] != 1
                    or row.get('source_operation') != OPERATION or row.get('code') != params['code']
                    or row.get('unit') != UNIT or row.get('raw_unit') != UNIT or row.get('currency') != 'RMB'):
                continue
            cell = cells.get((row['period'], row['field']))
            if (cell and row.get('locator') == cell_locator(cell) and row.get('raw_value') == cell['value']
                    and row.get('value') == float(cell['value'])):
                verified.add(row['id'])
    return verified


def has_legacy_revenue_mapping(content):
    return any(row.get('source_operation') == OPERATION
               and row.get('field') == 'ths_revenue_stock'
               and row.get('locator', {}).get('field') == 'S2020_0010'
               for row in (content.get('draft') or {}).get('facts', ()))


def download(parameters, timeout):
    url = source_url(parameters)
    page = source_page(parameters['code'], max(parameters['fields_by_period']))
    request = Request(url, headers={'Referer': page, 'Accept': 'application/json'})
    with open_verified_https(request, timeout=timeout, follow_redirects=False) as response:
        return make_snapshot(response.read(_MAX_BYTES + 1), parameters)
