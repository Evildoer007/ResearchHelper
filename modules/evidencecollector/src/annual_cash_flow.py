"""Comparative annual cash flow from the issuer's consolidated statements."""

from collections import defaultdict
import re

from .contracts import ContractError, market_date
from .financial_data import compact, monetary_cell
from .pdf_material import TABLE_VERSION

POLICY = 'annual_cash_attribution_version'
REVENUE_ATTRIBUTION_VERSION = 2
COMPOUND_VERSION = 3
VERSION = COMPOUND_VERSION
SUPPORTED_VERSIONS = (1, REVENUE_ATTRIBUTION_VERSION, COMPOUND_VERSION)
BASIS = '同份年报上年同期可比列'
DEPOSITS = 'filing.stock_client_deposits'
INTERBANK = 'filing.stock_interbank_placement'
REVENUE_COMPONENTS = {
    '主营业务': ('filing.stock_main_revenue', '主营业务收入'),
    '其他业务': ('filing.stock_other_revenue', '其他业务收入'),
}
CASH_LINES = {
    DEPOSITS: ('客户存款和同业存放款项净增加额', 1),
    INTERBANK: ('存放中央银行和同业款项净增加额', -1),
}
_CHANGE_QUESTION = re.compile(r'为什么|为何|归因|原因|拆解|解释|驱动|由何')
_CASH_QUESTION = re.compile(r'现金流|现金回流|收现')
_MORE_RESEARCH = re.compile(r'投资建议|投资机会|买入|卖出|估值|PE\b|股价|行情|预测|后市|行业|同行|对标', re.I)
_DETAILED_REVENUE_QUESTION = re.compile(r'分产品|分部|分地区|分渠道|分销售模式|按(?:产品|渠道|地区)')
_OTHER_LOOKUPS = re.compile(r'收盘|开盘|涨跌幅|净值|折溢价|成交[量额]|盘中|市盈率|市净率|PB\b', re.I)
_REVENUE_QUESTION = re.compile(r'营收|(?:营业)?收入')
_RELATIVE_CHANGE = re.compile(r'背离|分化|差异|不同|不一致|不匹配|不同步')
_REVENUE_EXPLANATION = re.compile(r'营业收入(?:变动|变化|下降|增长)?(?:的)?原因(?:说明)?[:：](?P<reason>[^。]{5,180}。)')
_AMOUNT_UNIT = re.compile(r'(?:金额)?单位[:：](?:人民币)?(亿元|百万元|万元|千元|元)[，,]?币种[:：]人民币(?:元)?')
_MANAGEMENT = re.compile(r'经营活动产生的现金流量净额(?:减少|下降|增加|上升|增长|变动)(?:的)?主要(?:是|系|由于|原因为)[^。]{5,180}。')
_REVENUE_NOTE = re.compile(r'(?:[\d(（)）.．、]+)?营业收入[和与及、]营业成本(?:情况)?')
_NOTES_HEADING = re.compile(r'(?:[一二三四五六七八九十\d]+[、.．])?'
                            r'(?P<scope>合并|母公司)(?:财务)?报表(?:主要)?(?:项目)?(?:注释|附注)')


def _asks_for_revenue_explanation(question):
    """Distinguish a second causal question from using revenue as the benchmark."""
    return any(
        _CHANGE_QUESTION.search(clause) and (
            re.search(r'分别|各自', clause)
            or not _RELATIVE_CHANGE.search(clause)
            and (_REVENUE_QUESTION.search(clause) or not _CASH_QUESTION.search(clause)))
        for clause in re.split(r'[，,。；;？！!?\n]', question)
    )


def study_scope(task, *, clause=None):
    from .announcement_sources import _NO_OFFICIAL
    from .draft_sources import _unquoted_local_scope, local_sources_only, pdf_download_disabled, validate_stated_source
    from .financial_sources import stated_financial_requests
    from .market_series import _latest_clauses
    from .stock_quality import CASH, REVENUE
    from .subject_scope import scope_question

    version = task.get(POLICY)
    if (version not in SUPPORTED_VERSIONS or task.get('research_mode') != 'current'
            or task.get('intent') not in ('综合研究', '解释变化', '验证观点')
            or clause is not None and version != COMPOUND_VERSION
            or local_sources_only(task) or pdf_download_disabled(task)):
        return None
    question = _unquoted_local_scope(scope_question(task))
    exclusions = {match['source'] for match in _NO_OFFICIAL.finditer(question)}
    if version == COMPOUND_VERSION:
        if clause is not None:
            question, clauses = clause, [clause]
        else:
            clauses = _latest_clauses(question, valuation=True)
            selected = [part for part in clauses if _CASH_QUESTION.search(part) and _CHANGE_QUESTION.search(part)]
            if len(selected) == 1:
                question, = selected
    else:
        clauses = [value for value in re.split(r'[。；;？！!?\n]', question) if value.strip()]
    if (any(term.startswith(('官方', '巨潮')) for term in exclusions)
            or not (_CASH_QUESTION.search(question) and _CHANGE_QUESTION.search(question))):
        return None
    try:
        validate_stated_source(task, 'official')
    except ContractError:
        return None
    requested = stated_financial_requests(task, clause=question)
    subjects = {row['codes'] for row in requested}
    if len(subjects) != 1 or any(row['statement_type'] != '1' for row in requested):
        return None
    code, = subjects
    if not re.fullmatch(r'(?:6\d{5}\.SH|[03]\d{5}\.SZ)', code):
        return None
    periods = sorted({row['report_period'] for row in requested})
    if (len(periods) != 2 or not all(day.endswith('1231') for day in periods)
            or int(periods[1][:4]) - int(periods[0][:4]) != 1
            or {row['report_period'] for row in requested if CASH in row['indicators']} != set(periods)):
        return None
    required = {row['id'] for row in task['questions'] if row.get('required', True)}
    questions = list(dict.fromkeys(ident for row in requested for ident in row['question_ids'] if ident in required))
    if not questions:
        return None
    year = int(periods[-1][:4])
    start = f'{year + 1}-01-01'
    cutoff = market_date(task['cutoff'])
    if cutoff < start:
        return None
    fields = {field for row in requested for field in row['indicators']}
    whole_question = (len(required) == len(clauses) == 1
                      and fields <= {REVENUE, CASH} and not _MORE_RESEARCH.search(question))
    if version >= REVENUE_ATTRIBUTION_VERSION and _DETAILED_REVENUE_QUESTION.search(question):
        whole_question = False
    if version == COMPOUND_VERSION and (_OTHER_LOOKUPS.search(question)
            or task.get('materials') or task.get('pending_materials') or task.get('calculation_specs')):
        whole_question = False
    return dict(annual_cash=True, code=code, year=year, periods=[p[:4] + '-12-31' for p in periods],
                start=start, end=min(cutoff, f'{year + 1}-12-31'), question_id=questions[0],
                name=code, filing_allowed=True, explicit_public_source=False,
                whole_question=whole_question, revenue_requested=REVENUE in fields, attribution_version=version,
                revenue_explanation_requested=(version >= REVENUE_ATTRIBUTION_VERSION and REVENUE in fields
                                               and _asks_for_revenue_explanation(question)))


def filing_title(title, year):
    return isinstance(title, str) and re.search(
        rf'(?:^|[:：])[^:：]{{0,48}}?{year}\s*年\s*年度报告(?:全文)?$', title.strip()) is not None


def _annual_header(line, year):
    return re.fullmatch(rf'项目(?:附注)?{year}年(?:度)?{year - 1}年(?:度)?', compact(line))


def _annual_table(parts, year, caption):
    """Use one physical table anchor and any layout-proved continuation pages."""
    pages = {part['locator']: part for part in parts if not part.get('pdf_table')}
    tables = [part for part in parts if part.get('pdf_table', {}).get('version') == TABLE_VERSION
              and part['pdf_table'].get('geometry_only') is True]
    candidates = []
    for table in tables:
        layout = table['pdf_table']
        page = pages.get(f'第{layout["page"]}页')
        if not page:
            continue
        lines = page['text'].splitlines()
        heads = [i for i, line in enumerate(lines) if compact(line) == caption]
        if len(heads) != 1:
            continue
        heading, = heads
        section = lines[heading + 1:heading + 9]
        before = next((i for i, line in enumerate(section) if _annual_header(line, year)), None)
        if before is None:
            continue
        heading_lines = section[:before]
        units = [(line, m[1]) for line in heading_lines if (m := _AMOUNT_UNIT.fullmatch(compact(line)))]
        if len(units) != 1:
            continue
        duration = next((line for line in heading_lines if re.fullmatch(
            rf'{year}年0?1(?:月)?(?:[-—–－至])(?:{year}年)?12月', compact(line))), None)
        if duration is None:
            continue
        first_rows = table['text'].splitlines()
        if not first_rows or not _annual_header(first_rows[0], year) or layout['group'] != table['locator']:
            continue
        header = first_rows[0].split('\t')
        if len(header) not in (3, 4) or compact(header[0]) != '项目':
            continue
        attached = [part for part in tables if part['pdf_table'].get('group') == layout['group']]
        attached.sort(key=lambda part: part['pdf_table']['page'])
        if [part['pdf_table']['page'] for part in attached] != list(range(layout['page'], layout['page'] + len(attached))):
            continue
        unit_line, scale = units[0]
        basis = dict(kind='stock_quality_filing_cell', part=table['locator'],
                     table_header=first_rows[0], header_part=table['locator'], statement='合并报表',
                     statement_basis=dict(part=page['locator'], quote=lines[heading]),
                     period_basis=dict(part=page['locator'], quote=section[before]),
                     unit_basis=dict(part=page['locator'], quote=unit_line, scale=scale))
        candidates.append((attached, len(header), basis))
    return candidates[0] if len(candidates) == 1 else None


def _table_rows(table):
    tables, width, basis = table
    for part in tables:
        ambiguous = set(part['pdf_table'].get('ambiguous_rows', ()))
        for index, quote in enumerate(part['text'].splitlines()):
            cells = quote.split('\t')
            label = compact(cells[0]).removeprefix('其中：').removeprefix('其中:')
            tokens = cells[-2:] if len(cells) == width and index not in ambiguous else ()
            yield label, tokens, dict(basis, part=part['locator'], quote=quote)


def _management_explanation(parts):
    seen = []
    for part in parts[:70]:
        if part.get('pdf_table'):
            continue
        lines = part['text'].splitlines()
        for start, first in enumerate(lines):
            if not compact(first).startswith('经营活动产生的现金流量净额'):
                continue
            for end in range(start + 1, min(start + 4, len(lines) + 1)):
                quote = '\n'.join(lines[start:end])
                if _MANAGEMENT.fullmatch(compact(quote)):
                    seen.append(dict(part=part['locator'], quote=quote))
                    break
    return seen[0] if len(seen) == 1 else None


def _amount_unit(lines, scale):
    declarations = [(line, match[1]) for line in lines if (match := _AMOUNT_UNIT.fullmatch(compact(line)))]
    if len(declarations) == 1 and declarations[0][1] == scale:
        return declarations[0][0]
    return None


def _consolidated_note_pages(parts):
    numbered = [(int(match[1]), part) for part in parts if not part.get('pdf_table')
                and (match := re.fullmatch(r'第(\d+)页', part['locator']))]
    scope, proof = None, None
    result = {}
    for number, page in sorted(numbered, key=lambda item: item[0]):
        headings = [(match['scope'], line) for line in page['text'].splitlines()
                    if (match := _NOTES_HEADING.fullmatch(compact(line)))]
        if headings:
            scope, quote = headings[-1]
            proof = dict(part=page['locator'], quote=quote)
        if scope == '合并' and len(headings) <= 1:
            result[number] = (page, proof)
    return result


def _revenue_breakdown(parts, revenue):
    """Reconcile both columns of the disjoint revenue breakdown to the statement."""
    _, totals, basis = revenue
    scale = basis['unit_basis']['scale']
    pages = _consolidated_note_pages(parts)
    candidates = []
    for table in parts:
        layout = table.get('pdf_table', {})
        if layout.get('version') != TABLE_VERSION or not layout.get('geometry_only'):
            continue
        lines = table['text'].splitlines()
        headers = ('项目本期发生额上期发生额', '收入成本收入成本')
        if len(lines) != 5 or tuple(map(compact, lines[:2])) != headers:
            continue
        scoped = pages.get(layout['page'])
        if not scoped:
            continue
        page, scope_note = scoped
        page_lines = page['text'].splitlines()
        occurrences = [index for index, line in enumerate(page_lines) if compact(line) == headers[0]]
        if len(occurrences) != 1:
            continue
        header = occurrences[0]
        if header+1 == len(page_lines) or compact(page_lines[header+1]) != headers[1]:
            continue
        context = page_lines[max(0, header-6):header]
        headings = [line for line in context if _REVENUE_NOTE.fullmatch(compact(line))]
        unit = _amount_unit(context, scale)
        if not headings or not unit:
            continue
        amounts = {}
        for index, quote in enumerate(lines[2:], 2):
            cells = quote.split('\t')
            label = compact(cells[0])
            if (len(cells) != 5 or index in layout.get('ambiguous_rows', ())
                    or label in amounts or label not in {*REVENUE_COMPONENTS, '合计'}):
                break
            tokens = [cells[1], cells[3]]
            try:
                values = [monetary_cell(token) for token in tokens]
            except ContractError:
                break
            locator = dict(basis, part=table['locator'], quote=quote, header_part=table['locator'],
                table_header='\n'.join(lines[:2]), statement='合并报表附注',
                statement_basis=dict(part=page['locator'], quote=headings[-1], references=[scope_note]),
                unit_basis=dict(part=page['locator'], quote=unit, scale=scale))
            amounts[label] = tokens, values, locator
        if (amounts.keys() == {*REVENUE_COMPONENTS, '合计'} and amounts['合计'][1] == totals
                and all(sum(amounts[name][1][i] for name in REVENUE_COMPONENTS) == total
                        for i, total in enumerate(totals))):
            candidates.append({field: amounts[name] for name, (field, _) in REVENUE_COMPONENTS.items()})
    return candidates[0] if len(candidates) == 1 else {}


def _revenue_commentary(parts, revenue):
    """Use issuer commentary only beside a two-period table that matches revenue."""
    _, totals, basis = revenue
    scale = basis['unit_basis']['scale']
    pages = {part['locator']: part for part in parts if not part.get('pdf_table')}
    candidates = []
    for table in parts:
        layout = table.get('pdf_table', {})
        if layout.get('version') != TABLE_VERSION or not layout.get('geometry_only'):
            continue
        rows = table['text'].splitlines()
        if not rows or not re.fullmatch(r'科目本期数上年同期数变动比例[（(]%[）)]', compact(rows[0])):
            continue
        page = pages.get(f'第{layout["page"]}页')
        if not page:
            continue
        page_lines = page['text'].splitlines()
        header = [i for i, line in enumerate(page_lines) if compact(line) == compact(rows[0])]
        if len(header) != 1:
            continue
        context = page_lines[max(0, header[0]-5):header[0]]
        if (not any('利润表及现金流量表相关科目变动分析表' in compact(line) for line in context)
                or not _amount_unit(context, scale)):
            continue
        matches = [(i, row.split('\t')) for i, row in enumerate(rows[1:], 1)
                   if compact(row.split('\t')[0]) == '营业收入']
        if len(matches) != 1:
            continue
        index, cells = matches[0]
        if len(cells) != 4 or index in layout.get('ambiguous_rows', ()):
            continue
        try:
            if [monetary_cell(cell) for cell in cells[1:3]] != totals:
                continue
        except ContractError:
            continue
        for start, line in enumerate(page_lines[header[0]+1:], header[0]+1):
            if not compact(line).startswith('营业收入'):
                continue
            for end in range(start+1, min(start+4, len(page_lines)+1)):
                quote = '\n'.join(page_lines[start:end])
                if _REVENUE_EXPLANATION.fullmatch(compact(quote)):
                    candidates.append(dict(part=page['locator'], quote=quote))
                    break
    return candidates[0] if len(candidates) == 1 else None


def material_cells(snapshot, scope, labels):
    from .stock_quality import CASH, CASH_IN, CASH_OUT, PURCHASE_PAYMENTS, RECEIPTS, REVENUE

    material = snapshot.get('material', snapshot)
    code = snapshot.get('official_origin', {}).get('code')
    if material.get('status') != '已解析' or not code:
        return []
    parts = material['parts']
    selected = defaultdict(list)

    def collect(fields, table, *, cash=False):
        if table is None:
            return
        operating, outflows = not cash, False
        for label, tokens, locator in _table_rows(table):
            if cash and '经营活动产生的现金流量' in label and label.endswith(('：', ':')):
                operating = True
            if cash and '投资活动产生的现金流量' in label:
                break
            if operating and (field := fields.get(label)) and tokens:
                if field in CASH_LINES and outflows != (CASH_LINES[field][1] == -1):
                    continue
                try:
                    amounts = [monetary_cell(token) for token in tokens]
                except ContractError:
                    continue
                selected[field].append((tokens, amounts, locator))
            if label == '经营活动现金流入小计':
                outflows = True

    if scope.get('revenue_requested', True):
        collect({'营业收入': REVENUE}, _annual_table(parts, scope['year'], '合并利润表'))
    cash_fields = {'经营活动产生的现金流量净额': CASH, '经营活动现金流入小计': CASH_IN,
                   '经营活动现金流出小计': CASH_OUT, labels[RECEIPTS]: RECEIPTS,
                   labels[PURCHASE_PAYMENTS]: PURCHASE_PAYMENTS,
                   **{name: field for field, (name, _) in CASH_LINES.items()}}
    collect(cash_fields, _annual_table(parts, scope['year'], '合并现金流量表'), cash=True)
    unique = {field: rows[0] for field, rows in selected.items() if len(rows) == 1}
    if scope.get('attribution_version') in (REVENUE_ATTRIBUTION_VERSION, COMPOUND_VERSION) and REVENUE in unique:
        revenue = unique[REVENUE]
        unique.update(_revenue_breakdown(parts, revenue))
        if explanation := _revenue_commentary(parts, revenue):
            tokens, amounts, locator = revenue
            unique[REVENUE] = tokens, amounts, dict(locator, management_explanation=explanation)
    totals = [unique.get(field) for field in (CASH_IN, CASH_OUT, CASH)]
    reconciled = all(totals) and all(inflow - outflow == net for inflow, outflow, net in
                                   zip(*(entry[1] for entry in totals), strict=True))
    fields = [REVENUE, CASH, *(field for field, _ in REVENUE_COMPONENTS.values())]
    if reconciled:
        fields.extend(field for field in cash_fields.values() if field != CASH)
    result = []
    for field in fields:
        if field not in unique:
            continue
        tokens, amounts, locator = unique[field]
        if field == CASH and (note := _management_explanation(parts)):
            locator = dict(locator, management_explanation=note)
        scale = locator['unit_basis']['scale']
        for column, period, raw, value in zip(('本报告期', '上年同期'), reversed(scope['periods']), tokens, amounts, strict=True):
            result.append(dict(code=code, field=field, label=labels[field], period=period, raw=str(value),
                               unit='人民币' + scale, locator=dict(locator, raw_token=raw, column=column)))
    return result
