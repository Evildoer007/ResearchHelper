"""Date-bound National Bureau of Statistics bulletins."""

import base64
from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from html import unescape
import re

from .contracts import ContractError, market_date, timepoint
from .html_material import extract_html

POLICY = 'official_monthly_statistics_version'
VERSION = 2
RETAIL_STUDY = 'retail_demand'
PRICE_READOUT = 'monthly_price_readout'
PRICE_READOUT_POLICY = 'official_monthly_price_readout_version'
PMI_RELEASE = 'dated_manufacturing_pmi'
PMI_FIELDS = ('manufacturing_pmi', 'pmi_production', 'pmi_new_orders')
CELL_KIND = 'nbs_monthly_bulletin_cell'
CHANNEL = 'nbs_release'
MAX_CATALOGUE_PAGE = 8
BASIS = '国家统计局当月同比'

PRICE = re.compile(r'国家统计局城市司[^，。]{0,32}解读(?P<year>20\d{2})年(?P<month>1[0-2]|[1-9])月份?CPI和PPI数据')
RETAIL = re.compile(r'(?P<year>20\d{2})年(?:1[—–－-])?(?P<month>1[0-2]|[1-9])月份?社会消费品零售总额(?:同比)?(?:增长|下降|持平).*')
PMI = re.compile(r'(?P<year>20\d{2})年(?P<month>1[0-2]|[1-9])月中国采购经理指数运行情况')
PMI_EVENT = re.compile(
    r'(?P<year>20\d{2})[年./-](?P<month>\d{1,2})[月./-](?P<day>\d{1,2})日?\s*(?:的)?\s*'
    r'国家统计局(?:官网)?(?:发布|公布)(?:的)?\s*(?P<period>\d{1,2})月(?:份)?'
    r'制造业(?:PMI|采购经理指数)', re.I)
PERIOD_READING = r'([+-]?\d+(?:\.\d+)?)'
CHANGE = (r'(?:由上月(?:上涨|增长|下降)\d+(?:\.\d+)?%转为|由上月持平转为)?'
          r'(?:(上涨|增长|下降|涨幅(?:回升|扩大|回落)至|降幅(?:收窄|扩大)至)' + PERIOD_READING + '%|(持平))')
FIELDS = {
    'cpi': ('CPI同比', '%'), 'core': ('核心CPI同比', '%'), 'ppi': ('PPI同比', '%'),
    'retail': ('社零名义同比', '%'), 'ex_auto': ('除汽车外社零名义同比', '%'),
    'goods': ('商品零售同比', '%'), 'catering': ('餐饮收入同比', '%'),
    'retail_amount': ('社会消费品零售总额', '亿元'), 'ex_auto_amount': ('除汽车外零售额', '亿元'),
    'goods_amount': ('商品零售额', '亿元'), 'catering_amount': ('餐饮收入', '亿元'),
    'ppi_up': ('涨价行业对PPI同比的拉动', '百分点'), 'ppi_down': ('降价行业对PPI同比的拖累', '百分点'),
    'manufacturing_pmi': ('制造业PMI', '%'), 'pmi_production': ('制造业生产指数', '%'),
    'pmi_new_orders': ('制造业新订单指数', '%'),
    'manufacturing_pmi_change': ('制造业PMI较上月', '百分点'),
    'pmi_production_change': ('生产指数较上月', '百分点'),
    'pmi_new_orders_change': ('新订单指数较上月', '百分点'),
}


# Direct delivery answers a closed set of questions. Every word in the
# original mandate must describe a supported measure, period, or operation.
_DEMAND_WORDS = re.compile(
    r'社会消费品零售总额|社会消费品零售|除汽车以外的消费品零售额|除汽车以外|除汽车外|'
    r'国内需求|消费需求|居民消费|社零|消费|内需|'
    r'名义同比|同比|增速|增长|下降|涨幅|贡献|回暖|复苏|改善|好转|增强|回升|转强|'
    r'转弱|放缓|拖累|支撑|变化|怎么样|如何|分化|现状|趋势|修复|表现|普遍|主要|哪里|哪些|'
    r'国家统计局|统计局|官方|公开|公布|发布|资料|数据|公报|研究报告|报告|'
    r'最近|近来|近期|过去|当前|现在|眼下|这几个月|最新|今年|月份|个月|近|'
    r'20[0-9]{2}年|[0-9]{1,2}月?|[一二两三四五六七八九十]个月|至|到|'
    r'中国|全国|我国|国内|验证|检验|是否|能否|意味着|说明|支持|反映|'
    r'帮我|麻烦|请|研究|分析|分别|比较|对比|观察|解释|核对|根据|依据|结合|参考|'
    r'一份|生成|给出|输出|撰写|简要|详细|标准版|详细版|写|用|按|看|'
    r'以及|同时|另外|并|再|与|和|及|从|在|对|的|了|吗|[\s，,、。；;：:！？?!（）()—–－-]')
_RETAIL_WORDS = re.compile(r'商品零售额?|餐饮收入|汽车消费|餐饮|汽车|占比')
_PRICE_WORDS = re.compile(
    r'工业生产者出厂价格指数|居民消费价格指数|核心CPI|CPI|PPI|核心|物价|通胀|价格|上涨|'
    r'涨价行业|降价行业|行业拉动|行业拖累', re.I)
_PRICE_READOUT_FIELDS = re.compile(
    r'(?P<core>核心\s*CPI)|(?P<cpi>居民消费价格指数(?:[（(]CPI[）)])?|(?<![A-Za-z])CPI(?![A-Za-z]))|'
    r'(?P<ppi>工业生产者出厂价格指数(?:[（(]PPI[）)])?|(?<![A-Za-z])PPI(?![A-Za-z]))', re.I)
_PRICE_READOUT_WORDS = re.compile(
    r'国家统计局|公开(?:发布|数据|资料)?|公布|发布|公告|数据|资料|当月|月度|同比增速|同比|'
    r'数值|读数|各是多少|分别是多少|是多少|多少|分别为|分别|列出|核对|查询|查看|'
    r'比较|对比|对照|变动|变化|个百分点|按|依据|根据|用|请|仅|只|中国|全国|'
    r'以及|和|与|及|的|为|是|了|吗|[\s，,、。！？?!：:（）()]')
_PREVIOUS_MONTH = re.compile(r'上(?:一?个)?月(?:份)?')
_RELEASE_MONTH = re.compile(
    r'(?:\d{1,2}月(?:份)?|上(?:一?个)?月(?:份)?)\s*(?:的)?\s*(?:(?:中国|我国)?国家统计局)?\s*(?:发布|公布)')


def _covered_demand_question(text, *, prices):
    measures = _PRICE_WORDS if prices else _RETAIL_WORDS
    offset = 0
    while offset < len(text):
        match = measures.match(text, offset) or _DEMAND_WORDS.match(text, offset)
        if match is None:
            return False
        offset = match.end()
    return True


def _retail_scope(task, text, question_id):
    """Resolve a literal range or the latest published single-month retail sample."""
    from .draft_sources import _unquoted_local_scope
    from .economic_sources import _stated_period_windows

    text = _unquoted_local_scope(text)
    if re.match(r'^\s*(?:请\s*)?(?:假设|假如|如果|假定|引用)', text):
        return None
    topic = re.search(r'国内(?:居民)?消费|(?:全国|中国|我国)消费|居民消费|社零|社会消费品零售|(?:最近|近期|当前)消费', text)
    effect = re.search(r'回暖|复苏|改善|转弱|放缓|拖累|支撑|变化|怎么样|如何|分化|现状|趋势|修复', text)
    if (task.get(POLICY) != VERSION or not topic or not effect
            or re.search(r'CPI|PPI|通胀|物价|实际消费|实际社零|行业配置|线上|旅游|汽车销量|只看|仅看', text, re.I)):
        return None
    cutoff = market_date(task['cutoff'])
    windows = _stated_period_windows(text.replace('今年', cutoff[:4]+'年'), cadence='month')
    if windows:
        if len(windows) != 1:
            return None
        (start, end), = windows
        months = (end.year-start.year)*12+end.month-start.month+1
        if (start.day != 1 or end.day != monthrange(end.year, end.month)[1] or not 2 <= months <= 4
                or start.year != end.year or start.month < 3 or end.strftime('%Y-%m') >= cutoff[:7]):
            return None
        periods = [f'{start.year:04d}-{month:02d}' for month in range(start.month, end.month+1)]
        return dict(study=RETAIL_STUDY, question_id=question_id, periods=periods, count=months)
    requested = re.search(r'(?:最近|近|过去)\s*([0-9]+|[一二两三四五六七八九十])\s*个?月', text)
    relative = text[:requested.start()] + text[requested.end():] if requested else text
    if (re.search(r'[0-9]{4}年|[0-9]{1,2}月|今年以来|本周|今天|本月截至|半(?:年|个月)|季度|(?:近|过去|最近)[^，。！？]{0,4}[周日天年]', relative)
            or not (requested or re.search(r'最近|近来|近期|当前|现在|眼下|这几个月|最新', text))):
        return None
    counts = {'2':2, '二':2, '两':2, '3':3, '三':3, '4':4, '四':4}
    if requested and requested[1] not in counts:
        return None
    count = counts[requested[1]] if requested else 3
    from .official_sources import release_choices

    latest = max((identity[1] for row in release_choices(task, with_details=True, html_only=True)
                  if row['channel'] == CHANNEL and (identity := release_identity(row['title']))
                  and row.get('path_date_hint', '9999-12-31') <= cutoff
                  and identity[0] == 'retail' and identity[1][-2:] >= '03' and identity[1] < cutoff[:7]),
                 default='')
    periods = []
    if latest:
        year, month = map(int, latest.split('-'))
        while len(periods) < count:
            if month >= 3:
                periods.append(f'{year:04d}-{month:02d}')
            year, month = (year-1, 12) if month == 1 else (year, month-1)
    return dict(study=RETAIL_STUDY, question_id=question_id, periods=list(reversed(periods)), count=count)


def _price_readout_scope(task, text, question_id):
    """A closed data lookup with an explicit publisher, metric, and observation month."""
    from .economic_sources import (_MONTH_LIST_ITEM, _mask_period_spans, _stated_period_request,
                                   _stated_period_windows)
    from .numeric_integrity import _draft_periods

    if (task.get(PRICE_READOUT_POLICY) != 1 or '国家统计局' not in text or '同比' not in text
            or _RELEASE_MONTH.search(text)):
        return None
    cutoff = date.fromisoformat(market_date(task['cutoff']))
    previous = cutoff.replace(day=1) - timedelta(days=1)
    dated = _PREVIOUS_MONTH.sub(f'{previous.year}年{previous.month}月', text)
    metrics = list(_PRICE_READOUT_FIELDS.finditer(dated))
    if not metrics:
        return None
    requested = _stated_period_request(dated, explicit_points=True)
    windows = (requested[1] if requested and requested[0] == 'M'
               else _stated_period_windows(dated, cadence='month') if not requested else [])
    if not windows:
        return None
    spans = []
    for start, end, period in _draft_periods(dated):
        if period.statistic == 'M':
            while item := _MONTH_LIST_ITEM.match(dated, end):
                end = item.end()
        spans.append((start, end))
    if len(spans) > 1 and any(spans[0][1] <= metric.start() < spans[-1][0] for metric in metrics):
        return None  # Interleaved metric and date clauses do not share one calendar scope.
    rest = _PRICE_READOUT_FIELDS.sub(' ', _mask_period_spans(dated, spans))
    if _PRICE_READOUT_WORDS.sub('', rest):
        return None
    periods = set()
    for first, last in windows:
        if (first.day != 1 or last.day != monthrange(last.year, last.month)[1]
                or last >= cutoff.replace(day=1)):
            return None
        start = first.year * 12 + first.month - 1
        end = last.year * 12 + last.month - 1
        for month_index in range(start, end + 1):
            year, month = divmod(month_index, 12)
            periods.add(f'{year:04d}-{month+1:02d}')
    fields = list(dict.fromkeys(match.lastgroup for match in metrics))
    return dict(study=PRICE_READOUT, question_id=question_id, periods=sorted(periods), fields=fields,
                explicit_public_source=True)


def study_scope(task):
    """Identify a dated domestic-demand hypothesis with the required readings."""
    from .draft_sources import historical_original_scope, local_scope_text, validate_stated_source
    from .economic_sources import _stated_period_windows
    from .draft_economic_scope import _series_name
    from .evidence import declared_security_codes
    from .publication_content import without_trailing_strategy_count

    if (task.get(POLICY) not in (1, VERSION) or task.get('draft_first_version') != 1
            or task.get('research_mode') != 'current' or task.get('entry') not in ('宏观', '混合')
            or task.get('intent') not in ('综合研究', '解释变化', '验证观点', '比较对象')
            or task.get('materials') or task.get('pending_materials') or task.get('calculation_specs')
            or historical_original_scope(task) or declared_security_codes(task)):
        return None
    questions = [row for row in task['questions'] if row['required']]
    if len(questions) != 1 or questions[0]['question'] != task['question']:
        return None
    question = questions[0]
    if any(question.get(key) for key in ('answer_scope', 'evidence_needs', 'method_needs', 'dependencies')):
        return None
    text = local_scope_text(task['question'])
    hypothesis = r'(?:内需|国内需求|消费需求|居民消费)(?!价格)[^。，；！？]{0,10}(?:改善|好转|回暖|复苏|增强|回升|转强)'
    if (_series_name(text).regions - {'中国'}
            or re.search(r'海外|境外|汇率|国债|收益率|股票|基金|估值|利润|交易|预测|回测|ETF|环比|实际社零|'
                         r'用iFinD|排除|不看|不查|不取|不要(?:考虑|用|看)|不用|仅看|只看|仅比较|只问|仅核对', text, re.I)):
        return None
    try:
        validate_stated_source(task, 'official')
    except ContractError:
        return None
    if price_readout := _price_readout_scope(task, text, question['id']):
        return price_readout
    if task.get('intent') == '比较对象':
        return None
    retail_text = without_trailing_strategy_count(text)
    if _covered_demand_question(retail_text, prices=False) and (retail := _retail_scope(task, retail_text, question['id'])):
        return retail
    if (not _covered_demand_question(text, prices=True) or not re.search(hypothesis, text)
            or not re.search(r'验证|检验|能否|是否|意味着|说明|支撑|支持', text)
            or not re.search(r'物价|通胀|CPI|PPI|价格', text, re.I)):
        return None
    explicit = text.replace('今年', market_date(task['cutoff'])[:4] + '年')
    windows = _stated_period_windows(explicit, cadence='month')
    if len(windows) != 1:
        return None
    (start, end), = windows
    months = (end.year - start.year) * 12 + end.month - start.month + 1
    if (start.day != 1 or end.day != monthrange(end.year, end.month)[1] or not 2 <= months <= 4
            or start.year != end.year or start.month < 3 or end.strftime('%Y-%m') >= market_date(task['cutoff'])[:7]):
        return None
    periods = [f'{start.year:04d}-{month:02d}' for month in range(start.month, end.month + 1)]
    return dict(question_id=question['id'], periods=periods,
                explicit_public_source=bool(re.search(r'(?:按|用|依据|根据|只查)\s*(?:国家)?统计局|公开数据|官方数据', text)))


def release_identity(title):
    """Resolve the observation period from the actual publisher's title."""
    for kind, pattern in (('price', PRICE), ('retail', RETAIL), (PMI_RELEASE, PMI)):
        if match := pattern.fullmatch(title):
            return kind, f'{match["year"]}-{int(match["month"]):02d}'
    return None


def dated_pmi_scope(task):
    """Select an explicit release day and the observation month independently."""
    from .draft_sources import _unquoted_local_scope, validate_stated_source

    if (task.get(POLICY) != VERSION or task.get('research_mode') != 'current'
            or task.get('intent') == '原件内容核对'):
        return None
    text = _unquoted_local_scope(task['question'])
    questions = [row for row in task['questions'] if row.get('required', True) and row['question'] == task['question']]
    if (len(questions) != 1 or re.match(r'^\s*(?:请\s*)?(?:假设|假如|如果|假定)', text)
            or re.search(r'(?:不要|不用|无需|不)\s*(?:查|取|引用|使用|下载)\s*(?:国家统计局|官方(?:原文|资料))', text)):
        return None
    matches = list(PMI_EVENT.finditer(text))
    if len(matches) != 1:
        return None
    match, = matches
    try:
        validate_stated_source(task, 'official')
        year, month, day, period = (int(match[key]) for key in ('year', 'month', 'day', 'period'))
        released = datetime(year, month, day).date()
    except (ContractError, ValueError):
        return None
    period_year = year - (period > month)
    if (not 1 <= period <= 12 or released.isoformat() > market_date(task['cutoff'])
            or (year-period_year)*12+month-period > 1):
        return None
    return dict(study=PMI_RELEASE, question_id=questions[0]['id'], release_day=released.isoformat(),
                periods=[f'{period_year:04d}-{period:02d}'])


def catalogue_request(page, scope):
    reason = {RETAIL_STUDY: '定位已公布的对应月份社零公报。',
              PRICE_READOUT: '定位所问统计月份的国家统计局价格公报。',
              PMI_RELEASE: '按披露日和统计月份定位制造业PMI发布原文。'}.get(
                  scope.get('study'), '查找对应统计月份的国家统计局价格解读和零售公报。')
    return dict(id=f'nbs_monthly_page_{page}', source='official', operation='release_catalog',
                parameters={'channel': CHANNEL, 'page': str(page)}, question_ids=[scope['question_id']], selection_reason=reason)


def _meta(parts, name):
    values = []
    for part in parts:
        if part.get('metadata_field', '').casefold() != name:
            continue
        match = re.search(r'''\bcontent\s*=\s*(["'])(.*?)\1''', part['text'], re.I)
        if match:
            values.append(unescape(match[2]).strip())
    return values[0] if len(values) == 1 else ''


def _verified_body(task, record, scope):
    from .official_sources import article_url, validate_original

    try:
        validate_original(task, record)
        snapshot = record['snapshot']
        origin = snapshot['official_origin']
        article_url(origin['url'], channel=CHANNEL)
        identity = release_identity(origin['title'])
        if identity is None or identity[1] not in scope['periods'] or snapshot['extract_version'] != 'html-2':
            return None
        payload = base64.b64decode(snapshot['original_base64'], validate=True)
        if sha256(payload).hexdigest() != snapshot['hash']:
            return None
        parts = extract_html(payload, extract_version='html-2')
        if parts != snapshot['parts'] or _meta(parts, 'articletitle') != origin['title']:
            return None
        clock = _meta(parts, 'pubdate').replace('/', '-')
        published = datetime.strptime(clock, '%Y-%m-%d %H:%M')
        period_valid = (scope.get('study') == PMI_RELEASE and published.date().isoformat() == scope.get('release_day')
                        if identity[0] == PMI_RELEASE else clock[:7] > identity[1])
        if (published.date().isoformat() != origin['path_date_hint'] or not period_valid
                or timepoint(published.isoformat() + '+08:00') > timepoint(task['cutoff'])):
            return None
        return (*identity, parts)
    except (ContractError, KeyError, TypeError, ValueError, UnicodeError):
        return None


def _match(parts, pattern, *, paragraph_prefix=None):
    """Accept identical desktop/mobile body copies, reject different readings."""
    copies = {}
    for index, part in enumerate(parts):
        if not part['locator'].startswith('段落') or (paragraph_prefix and not part['text'].startswith(paragraph_prefix)):
            continue
        for match in re.finditer(pattern, part['text']):
            copies.setdefault(match[0], (index, part, match))
    return next(iter(copies.values())) if len(copies) == 1 else None


def _cell(hit, group, field, *, direction=None, industry_count=None):
    index, part, match = hit
    label, unit = FIELDS[field]
    value = match[group].replace(',', '') if match[group] is not None else '0'  # 持平 explicitly denotes zero.
    if direction and (match[direction] or '').startswith(('下降', '降幅')):
        value = '-' + value
    if field == 'ppi_down':
        value = '-' + value
    locator = dict(kind=CELL_KIND, part_index=index, part=part['locator'], start=match.start(),
                   end=match.end(), quote=match[0], field=field)
    if industry_count:
        locator['number_of_industries'] = int(match[industry_count])
    return dict(field='nbs_' + field, label=label, raw=value, unit=unit, locator=locator)


def _prices(parts, month):
    # The introductory paragraph joins the three aggregate price readings.
    # Specific month, subject and rate bounds prevent adopting later sector figures.
    lead = f'{month}月份，'
    for field, pattern in (
            ('cpi', r'居民消费价格指数[（(]CPI[）)][^。；;]*?环比[^。]*?[；;，,]同比' + CHANGE),
            ('core', r'扣除食品和能源价格的核心\s*CPI\s*同比' + CHANGE),
            ('ppi', r'工业生产者出厂价格指数[（(]PPI[）)][^。；;]*?环比[^。]*?[；;，,]同比' + CHANGE)):
        if hit := _match(parts, pattern, paragraph_prefix=lead):
            yield _cell(hit, 2, field, direction=1)
    contributions = (
        ('ppi_up', r'(\d{1,2})个行业[^。；;]{0,42}?合计影响PPI同比上涨约?' + PERIOD_READING + '个百分点'),
        ('ppi_down', r'(\d{1,2})个行业[^。；;]{0,155}?合计(?:影响PPI同比下降|下拉PPI同比)约?' + PERIOD_READING + '个百分点'),
    )
    for field, pattern in contributions:
        if hit := _match(parts, pattern, paragraph_prefix='从同比看，全国PPI'):
            yield _cell(hit, 2, field, industry_count=1)


def _retail(parts, month, *, include_composition=False):
    # Read actual monthly values separately from the year-to-date headline.
    amount = r'([\d,]+(?:\.\d+)?)'
    pattern = (rf'(?<![\d—–－-]){month}月份[，,]社会消费品零售总额' + amount + r'亿元[，,]同比'
               + CHANGE + r'。其中[，,]除汽车以外的消费品零售额' + amount + r'亿元[，,](?:同比)?' + CHANGE)
    if hit := _match(parts, pattern):
        yield _cell(hit, 3, 'retail', direction=2)
        yield _cell(hit, 7, 'ex_auto', direction=6)
        if include_composition:
            yield _cell(hit, 1, 'retail_amount')
            yield _cell(hit, 5, 'ex_auto_amount')
    if not include_composition:
        return
    types = (rf'(?<![\d—–－-]){month}月份[，,]商品零售额' + amount + r'亿元[，,](?:同比)?' + CHANGE
             + r'[；;]餐饮收入' + amount + r'亿元[，,](?:同比)?' + CHANGE)
    if hit := _match(parts, types):
        yield _cell(hit, 3, 'goods', direction=2)
        yield _cell(hit, 7, 'catering', direction=6)
        yield _cell(hit, 1, 'goods_amount')
        yield _cell(hit, 5, 'catering_amount')


def bulletin_cells(task, record, scope):
    if not (bound := _verified_body(task, record, scope)):
        return ()
    category, period, parts = bound
    if scope.get('study') == PRICE_READOUT:
        if category != 'price':
            return ()
        accepted = {'nbs_' + field for field in scope['fields']}
        return [dict(cell, period=period, code='中国') for cell in _prices(parts, int(period[5:]))
                if cell['field'] in accepted]
    month = int(period[5:])
    if category == PMI_RELEASE:
        cells = _manufacturing_pmi(parts, month)
    elif category == 'price':
        cells = _prices(parts, month)
    else:
        cells = _retail(parts, month, include_composition=scope.get('study') == RETAIL_STUDY)
    return [dict(cell, period=period, code='中国') for cell in cells]


def _manufacturing_pmi(parts, month):
    headings = [index for index, part in enumerate(parts)
                if re.match(r'^[一二三四五六七八九十]+[、.．]\s*中国(?:非制造业|制造业|综合PMI)', part['text'].strip())]
    if not headings:
        return
    manufacturing = {}
    for start, end in zip(headings, [*headings[1:], len(parts)], strict=True):
        if '中国制造业采购经理指数' in parts[start]['text']:
            for index in range(start + 1, end):
                manufacturing[index] = parts[index]
    # Keep original part indexes even when the page repeats its mobile body.
    scoped_parts = [manufacturing.get(index, {'locator': ''}) for index in range(len(parts))]
    names = (rf'{month}月份[，,]\s*制造业采购经理指数[（(]PMI[）)]', '生产指数', '新订单指数')
    for field, name in zip(PMI_FIELDS, names, strict=True):
        expression = r'^' + name + r'\s*为\s*' + PERIOD_READING + r'%'
        if hit := _match(scoped_parts, expression):
            if Decimal(hit[2][1]) <= 100 and Decimal(hit[2][1]) >= 0:
                yield _cell(hit, 1, field)
        change = expression + r'[，,]\s*比上月(上升|下降)' + PERIOD_READING + r'个百分点'
        if hit := _match(scoped_parts, change):
            yield _cell(hit, 3, field + '_change', direction=2)


def pmi_release_context(task, scope):
    """Expose page-declared release metadata only after verifying the retained article."""
    candidates = []
    for record in task.get('source_records', ()):
        if (record.get('source'), record.get('operation')) != ('official', 'release_original'):
            continue
        bound = _verified_body(task, record, scope)
        if bound and bound[0] == PMI_RELEASE:
            origin = record['snapshot']['official_origin']
            timestamp = _meta(bound[2], 'pubdate').replace('/', '-')
            candidates.append(dict(source_ref=record['id'], title=origin['title'], url=origin['url'],
                                   reference_month=bound[1], displayed_release_time=timestamp + ' +08:00'))
    return candidates[0] if len(candidates) == 1 else None


def pmi_market_inputs_ready(task, scope):
    """Skip a paid acquisition plan only for the fully covered dated comparison."""
    from .draft_sources import observations
    from .market_calendar import retained_calendars, stated_close_intervals, verified_session_window
    from .subject_scope import subject_key

    windows = stated_close_intervals(task, explicit=True)
    if not windows or not _covered_pmi_market_question(task, windows) or not (release := pmi_release_context(task, scope)):
        return False
    facts = observations(task)
    fields = {row['field'] for row in facts if row['value'] is not None and row['artifact_id'] == release['source_ref']}
    if not {f'nbs_{field}' for field in PMI_FIELDS} <= fields:
        return False
    calendars = retained_calendars(task)
    prices = {}
    for row in facts:
        if row['field'] == 'close' and row['value'] is not None:
            key = subject_key(row['code']).upper(), row['period']
            prices.setdefault(key, set()).add((row['value'], row['series_basis']))
    for code, ranges in windows.items():
        for start, end, _ in ranges:
            sessions = verified_session_window(code, start, end, calendars)
            if not sessions or not all(len(prices.get((code, day.isoformat()), ())) == 1 for day in sessions):
                return False
    return True


_PMI_MARKET_DAY = re.compile(r'(?P<year>20\d{2})[年./-](?P<month>\d{1,2})[月./-](?P<day>\d{1,2})日?')
_PMI_MARKET_WORDS = re.compile(
    r'中国制造业采购经理指数|制造业采购经理指数|制造业PMI|采购经理指数|PMI|国家统计局(?:官网)?|'
    r'官方原文|公报|发布时间|披露时间|公布时间|生产指数|新订单指数|制造业|新订单|生产|'
    r'收盘价格|收盘点位|收盘价|收盘|首个交易日|第二个交易日|首日|次日|交易日|'
    r'每日|逐日|日度|各日|两日|区间|窗口|期间|两地|累计|涨跌幅|涨跌|涨幅|跌幅|'
    r'市场表现|市场反应|跨市场|表现|反应|事件|影响|传导机制|传导|其他解释|'
    r'替代解释|可验证|失效条件|反证条件|反证|条件|风险提示|风险|'
    r'可能|短期|相对强弱|各自|分别|直接归因|归因|能否|是否|说明|变化|发布(?:前后|前|后)?|'
    r'沪深|A股|港股|香港|内地|指数|ETF|基金|'
    r'给出|生成|输出|撰写|写清|写出|写成|一份|研究报告|详细版|标准版|报告|'
    r'帮我|麻烦|请|先|研究|分析|解读|核对|查询|查看|比较|对比|对照|列出|列明|列示|解释|'
    r'是多少|是什么|多少|怎么样|如何|以及|同时|另外|再|并|和|与|及|从|至|到|'
    r'按|依据|根据|对|的|在|于|看|逐|了|为|吗|[\s，,、。；;：:！？?!（）()~～—–－-]', re.I)


def _pmi_market_families(windows):
    families = set()
    for code in windows:
        if re.fullmatch(r'\d{6}\.(?:SH|SZ)', code):
            families.add('mainland')
        elif re.fullmatch(r'\d{4,5}\.HK', code):
            families.add('hong_kong')
        else:
            return []
    return [name for name in ('mainland', 'hong_kong') if name in families]


def _covered_pmi_market_question(task, windows):
    """A registered release-and-close study must account for the full request."""
    from .draft_sources import _unquoted_local_scope
    from .evidence import security_code_matches
    from .subject_scope import subject_key, without_security_display_labels

    text = PMI_EVENT.sub('', _unquoted_local_scope(task['question']), count=1)
    codes = {subject_key(code) for code in windows}
    encoding = task.get('security_declaration_encoding', 1)
    tokens = list(security_code_matches(text, encoding=encoding))
    if any(subject_key(token[1]) not in codes for token in tokens):
        return False
    try:
        dates = [date(*(int(match[key]) for key in ('year', 'month', 'day')))
                 for match in _PMI_MARKET_DAY.finditer(text)]
    except ValueError:
        return False
    if any(not any(start <= day <= end for ranges in windows.values() for start, end, _ in ranges)
           for day in dates):
        return False
    text = without_security_display_labels(text)
    for token in reversed(list(security_code_matches(text, encoding=encoding))):
        start, end = token.span()
        text = text[:start] + text[end:]
    markets = _pmi_market_families(windows)
    requested = {name for name, pattern in (('mainland', r'A股|内地|沪深'), ('hong_kong', r'港股|香港'))
                 if re.search(pattern, text, re.I)}
    if (not markets or requested.difference(markets)
            or len(markets) < 2 and re.search(r'跨市场|两地', text)):
        return False
    text = _PMI_MARKET_DAY.sub('', text)
    return not _PMI_MARKET_WORDS.sub('', text)


def pmi_quote_readout_scope(task, *, whole_question=True):
    """The bounded case uses a common closing window around a weekend release."""
    from .market_calendar import stated_close_intervals

    scope = dated_pmi_scope(task)
    text = task['question']
    if (not scope or datetime.fromisoformat(scope['release_day']).weekday() < 5
            or not all(word in text for word in ('首日', '次日', '收盘'))):
        return None
    windows = stated_close_intervals(task, explicit=True)
    ranges = {bounds for values in windows.values() for bounds in values}
    if len(ranges) != 1 or whole_question and not _covered_pmi_market_question(task, windows):
        return None
    (first, last, question), = ranges
    released = datetime.fromisoformat(scope['release_day']).date()
    if question == scope['question_id'] and first < released < last and (last-first).days <= 31:
        return dict(scope, codes=sorted(windows), markets=_pmi_market_families(windows),
                    start=first.isoformat(), end=last.isoformat())
    return None


def frozen_monthly_refs(content, facts):
    """Check each frozen reading against its bound release bytes."""
    retail = content.get('monthly_retail_scope')
    price = content.get('monthly_price_scope')
    if (retail is None) == (price is None):
        return set()
    scope, study = (retail, RETAIL_STUDY) if price is None else (price, PRICE_READOUT)
    if (content.get(POLICY) != VERSION or not isinstance(scope, dict) or scope.get('study') != study
            or not scope.get('periods') or (price is not None and content.get(PRICE_READOUT_POLICY) != 1)):
        return set()
    if price is not None and (not isinstance(price.get('fields'), list)
                              or any(field not in ('cpi', 'core', 'ppi') for field in price['fields'])):
        return set()
    task = dict(content, id=content['task_id'], version=content['research_version'])
    dispatch = content.get('monthly_catalogue_dispatch')
    if isinstance(dispatch, dict):
        task['ledger'] = {'dispatches': [dispatch]}
    verified = {}
    for record in content.get('source_records', []):
        if record.get('operation') == 'release_original':
            verified[record['id']] = {cell['field']: cell for cell in bulletin_cells(task, record, scope)}
    keys = ('field', 'period', 'unit', 'code', 'locator')
    refs = set()
    for row in facts:
        match = verified.get(row.get('artifact_id'), {}).get(row.get('field'))
        if (match and all(row.get(key) == match.get(key) for key in keys)
                and row.get('raw_value') == match['raw'] and row.get('value') == float(match['raw'])):
            refs.add(row['id'])
    return refs


def frozen_retail_refs(content, facts):
    return frozen_monthly_refs(content, facts) if 'monthly_retail_scope' in content else set()


def selected_series(facts):
    """Return one reading per field and month, omitting any conflict."""
    groups = {}
    for row in facts:
        locator = row.get('locator', {})
        field = row.get('field', '').removeprefix('nbs_')
        if locator.get('kind') != CELL_KIND or field not in FIELDS or (row['label'], row['unit']) != FIELDS[field]:
            continue
        groups.setdefault((field, row['period']), []).append(row)
    selected = {}
    for (field, period), rows in groups.items():
        values = {(Decimal(row['raw_value']), row['locator'].get('number_of_industries')) for row in rows}
        if len(values) == 1:
            selected.setdefault(field, {})[period] = rows[0]
    return selected
