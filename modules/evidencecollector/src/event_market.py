"""Source and local-session alignment for cash index event windows."""

from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
import json
import re
from urllib.parse import urlencode
from urllib.request import Request
from zoneinfo import ZoneInfo

from .contracts import ContractError, DOCUMENT_CONTENT_INTENT, unique_json_object, fingerprint
from .https_transport import open_verified_https


POLICY = 'draft_hk_event_market_version'
READING_POLICY = 'draft_event_reading_version'
MARKET_EXCLUSION_VERSION = 4
MARKET_IDENTITY_VERSION = 5
SECURITY_WINDOW_VERSION = 6
EVENT_CLAUSE_VERSION = 7
PRICE_TREND_VERSION = 8
HK_LISTED_VERSION = 9
EVENT_ARGUMENT_VERSION = 10
HOLIDAY_WINDOW_VERSION = 11
MAINLAND_STOCK_VERSION = 12
NAMED_BENCHMARK_VERSION = 13
CASH_SESSION_READOUT_VERSION = 14
CASH_CLOSE_LEVEL_VERSION = 15
CASH_SUBJECT_REFERENCE_VERSION = 16
HK_LISTED_TREND_VERSION = 17
PUBLISHED_EVENT_SESSIONS_VERSION = 18
READING_VERSION = PUBLISHED_EVENT_SESSIONS_VERSION
_EVENT_SESSION_SEARCH_DAYS = 14
HK_LISTED_MARKET = 'hong_kong_listed'
HK_PERIOD_BASIS = '香港当地交易日'
HK_CURRENCIES = {'HKD': ('港元', 'GHB'), 'CNY': ('人民币元', 'RMB')}
_FIRST_SESSION = r'首个(?:交易日|交易窗口|收盘窗口)|第一个交易日|下一交易日'
_SPOKEN_FIRST_SESSION = r'(?:开市|复市|恢复交易|开始交易)(?:后的?)?第[一1](?:个)?(?:交易)?天|交易首日'
_LOCAL_FIRST_SESSION = re.compile(_FIRST_SESSION + '|' + _SPOKEN_FIRST_SESSION
    + r'|(?:首个|第[一1]个|下一个?)(?:本地|当地)(?:交易日|交易窗口|收盘窗口)')
_CASH_FIRST_SESSION = re.compile(_LOCAL_FIRST_SESSION.pattern
    + r'|(?<!上市)首日(?=(?:的)?(?:收盘|日线|涨跌))|第1个交易日|下一可交易日')
_OTHER_PRICE_WINDOW = re.compile(
    r'(?:过去|最近|近|此前|未来|接下来|会后|议息后|事件后)[一二两三四五六七八九十百0-9]+个?(?:交易日|日|天|周|星期|月|季度|季|年)'
    r'|第[二三四五六七八九十2-9][一二三四五六七八九十0-9]*个?(?:本地|当地)?交易日|本周|本月|本季')
_PRICE_TREND = re.compile(r'收盘(?:价|点位)?|日线|价格|走势|涨跌(?:幅)?')
_CASH_PAIR_REFERENCE = re.compile(r'两地|两市|两个市场|两边(?:市场|股价)')
_POLICY_PAIR_CONTEXT = re.compile(r'(?:FOMC|美联储|议息|利率决议).*?对(?P<subjects>.+?)(?:的)?(?:影响|冲击|传导)', re.I)
_OTHER_TREND_METRIC = re.compile(
    r'净值|总回报|(?<!未)(?<!不)复权|成交|换手|估值|盈利|持仓|股息|盘中|分时|分钟|波动率|归因|未来|预测')
_HK_QUOTE_CURRENCY = re.compile(
    r'(?:(?:按|用|以)(港元|港币|人民币|美元|原币|原始币种|HKD|CNY|RMB|USD)(?:计价|口径)?)'
    r'|(?:(港元|港币|人民币|美元|原币|原始币种|HKD|CNY|RMB|USD)(?:计价|口径|收盘))', re.I)
_FOREIGN_MAINLAND_PRICES = re.compile(
    r'(?:按|用|以)\s*(?:美元|USD)(?:计价|口径|收盘)'
    r'|(?:统一(?:换算|折算)?|换算|折算)(?:按|用|以|到|为|成|至)?\s*(?:港元|港币|HKD|美元|USD)'
    r'|(?:A股|沪深个股)\s*(?:按|用|以)\s*(?:港元|港币|HKD|美元|USD)', re.I)
_HK_EXPLICIT_BENCHMARK = re.compile(
    r'恒生科技指数|港股科技指数|HSTECH\.HI|恒生指数|恒指|HSI\.HI|港股大盘|香港大盘', re.I)
_TRAILING_TREND = re.compile(
    r'(?:过去|最近|近)(?P<count>[零〇一二两三四五六七八九十百0-9]+)个?(?P<unit>交易日|日|天|周|星期|月|季度|季|年)')
_TREND_LIMIT_DAYS = 366
TREND_RETURN = 'event_trend_close_return'
FOLLOW_THROUGH_RETURN = 'event_follow_through_return'
MARKET_PRICE_RETURNS = ('event_close_return', TREND_RETURN, FOLLOW_THROUGH_RETURN)


OPERATION = 'hsi_close_history'
PUBLISHER = '恒生指数公司'
MAINLAND_POLICY = 'draft_mainland_event_market_version'
MAINLAND_OPERATION = 'mainland_index_close_history'
INDEXES = {
    'HSTECH.HI': ('02083.00', 'Hang Seng TECH Index', '恒生科技指数'),
    'HSI.HI': ('00001.00', 'Hang Seng Index', '恒生指数'),
}
INDEX_CODE_PATTERN = r'(?:HSTECH|HSI)\.HI'
MAINLAND_INDEXES = {
    '399975.SZ': ('中证全指证券公司指数',
                  r'中证全指证券公司|证券公司指数|(?:A股|境内|内地)\s*券商|券商(?:板块|行业|指数)|399975(?:\.SZ)?'),
    '000300.SH': ('沪深300指数', r'沪深300(?!\s*(?:ETF|基金))|000300\.SH'),
    '000001.SH': ('上证综指', r'上证综指|上证综合指数|上证指数|沪指|000001\.SH'),
}
INDEX_NAMES = {**{code: entry[2] for code, entry in INDEXES.items()},
               **{code: entry[0] for code, entry in MAINLAND_INDEXES.items()}}
MAINLAND_PERIOD_BASIS = '境内当地交易日'
PERIOD_BASIS = {**dict.fromkeys(INDEXES, HK_PERIOD_BASIS), **dict.fromkeys(MAINLAND_INDEXES, MAINLAND_PERIOD_BASIS)}
URL = ('https://www.hsi.com.hk/api/wsit-hsi-ddoc-ea-public-website-proxy'
       '/v1/product-data/pub/indexes/metadata/v2')
MAX_RESPONSE_BYTES = 300_000
CHINA_TIME = ZoneInfo('Asia/Shanghai')
_NO_QUOTES = re.compile(r'(?:不|别|无需|不要)(?:查|看|取|获取|做|使用|比较|对照)?(?:行情|收盘(?:数据|表现)?|市场数据)|'
                        r'(?:仅|只)(?:解释|分析)(?:政策)?(?:机制|传导)')
_NO_BENCHMARK = re.compile(r'(?:不|别|无需|不要)(?:与|用|比较|对照|使用)*(?:大盘|市场基准)')
_NAMED_BENCHMARK = re.compile(
    r'(?:以|用)(?P<as_subject>.{1,40}?)(?:作为|为|作)(?:比较|市场|对照|业绩)?(?:基准|对照)'
    r'|(?:相对于?|相较于?|相比于?)(?P<relative_subject>.{1,40}?)(?=的?(?:未复权|收盘|涨跌|表现|首个|第一个)|$)')
_NEGATED_BENCHMARK = re.compile(r'(?:不(?:要|必|再|用|应|能|需|宜)?|别|无需|无须|勿|排除|禁止)(?:再|把)?$')
_CASH_LABEL_QUALIFIER = re.compile(
    r'策略|传导|归因|风险|预测|估值|市盈|市净|期权|波动|成交|资金|持仓|财报|财务|净值|盈利|利率|总回报|'
    r'投资|买入|卖出|公告|原因|解释|研究|分析|谁|为什么|是否|相对|基准|汇率|盘中|因子|杠杆|'
    r'收盘|涨跌|首日|交易日|回测|换手|溢价|分红|股息|指数成分|目标价|折价|因果|市场份额|'
    r'利润|收入|营收|现金流|成本|应收|存货|周转|回撤|赔率|(?:ROE|EPS|NAV)(?![A-Z])', re.I)
_CASH_SESSION_WORDS = re.compile(
    r'相较于|相对于|相比于|相较|相对|相比|作为|同一交易窗口|同一个交易窗口|同一窗口|同窗|同一交易日|相对强弱|'
    r'上一交易日|前一交易日|前一个交易日|交易日前|事件前|议息前|会前|前一日|前一天|'
    r'未复权|不复权|市场表现|各自表现|相对表现|收盘价格|收盘点位|收盘价|收盘|日线|行情|价格|'
    r'涨跌幅|涨跌|涨幅|跌幅|表现|走势|点位|变动|变化|百分点|'
    r'第一个收盘|议息后|发布后|会后|交易日|两个市场|同一市场|跨市场|市场|两地|两者|各自|分别|同期|当日|当天|'
    r'用作对照|对照基准|比较基准|市场基准|作为基准|基准|指数|ETF|基金|日报|'
    r'较前一日|较前一天|从前一日|结论|标准报告|详细报告|标准版|详细版|两版|研究报告|报告|'
    r'帮我|麻烦|请|先|仅|只|分别|统一|给出|算出|计算|测算|生成|出具|整理|写一份|写出|写|一份|'
    r'看一下|查一下|核对|统计|查询|查看|分析|比较|对比|对照|列出|列明|列示|提取|获取|'
    r'怎么样|怎么走|是多少|多少|如何|什么|有何|以及|同时|另外|再|并|逐|和|与|及|分别|'
    r'后|从|至|到|跟|较|比|以|用|作|为|的|于|看|按|有|了|也|吗|[\s，,、。；;：:！？?!（）()]', re.I)
_CASH_TREND_DATE = re.compile(r'(?:\d{4}[年./-]\d{1,2}[月./-]\d{1,2}日?)')
_CASH_REQUEST_PREFIX = re.compile(r'^(?:请(?:帮我|你)?|帮我|麻烦|先|仅|只)+')
_EVENT_CLOSE_LEVEL = re.compile(
    r'收盘(?:价格|价(?!格)|点位|读数)(?!\s*的?\s*(?:涨跌|涨幅|跌幅|变动|变化|走势|收益率))')
_EVENT_PREVIOUS_CLOSE = re.compile(r'(?:上|前)[一1](?:个)?(?:本地|当地)?交易日|(?:议息|决议|声明发布|会)前')
_EVENT_LEVEL_CURRENCY = {'港元': '港元', '港币': '港元', 'HKD': '港元', '美元': '美元', 'USD': '美元'}
_TRADING_PLACES = {'mainland': r'A股|沪深|境内|内地', 'hong_kong': r'港股|香港'}
_MAINLAND_BROKER = re.compile(
    r'中证全指证券公司|(?:A股|境内|内地)(?:股票)?(?:市场)?的?\s*(?:券商|证券公司指数)'
    r'|(?<![A-Za-z0-9])399975(?:\.SZ)?(?![A-Za-z0-9.])', re.I)
_HONG_KONG_MARKET = re.compile(r'港股|香港(?:市场|股市|券商)')

# A named restriction applies to that venue or index. Keep generic "不查行情"
# intact so a standalone instruction can still disable all cash-price requests.
_MARKET_TARGETS = {
    'technology': (r'港股科技(?:指数)?|恒生科技(?:指数)?|HSTECH\.HI', ('HSTECH.HI',)),
    'hang_seng': (r'恒生指数|恒指|HSI\.HI', ('HSI.HI',)),
    'brokers': ('(?:' + MAINLAND_INDEXES['399975.SZ'][1] + r')(?:指数)?', ('399975.SZ',)),
    'csi300': ('(?:' + MAINLAND_INDEXES['000300.SH'][1] + r')(?:指数)?', ('000300.SH',)),
    'shanghai': (MAINLAND_INDEXES['000001.SH'][1], ('000001.SH',)),
    'hong_kong': (r'港股(?:市场)?|香港(?:股市|市场)', tuple(INDEXES)),
    'mainland': (r'A股(?:市场)?|(?:境内|内地)(?:股市|市场)', tuple(MAINLAND_INDEXES)),
}
_TARGET = re.compile('|'.join(f'(?P<{key}>{pattern})' for key, (pattern, _) in _MARKET_TARGETS.items()), re.I)
_FUND_TYPE = r'(?:ETF(?:联接(?:基金)?|基金)?|交易型开放式(?:指数)?基金|指数基金)'
_FUND_MENTION = re.compile(_FUND_TYPE, re.I)
_INDEX_FUND_NAME = re.compile(
    r'(?:港股科技|恒生科技|恒生指数|恒指|沪深300|上证(?:综指|综合指数|指数)|沪指|'
    r'(?:中证全指)?证券公司|(?:A股|境内|内地)?券商)(?:指数)?\s*' + _FUND_TYPE, re.I)
_FUND_NAME_SUFFIX = re.compile(
    r'(?:(?!以及|和|与|及|或|对照|对比|比较|基准|分别|收盘|走势|表现|研究|分析|首个)'
    r'[\u4e00-\u9fffA-Za-z0-9· \t]){0,20}' + _FUND_TYPE, re.I)
_CODE_AFTER_FUND = re.compile(r'\s*(?:[（(，,]\s*)?(?:(?:的)?代码(?:为|是)?\s*[：:]?\s*)?')
_CODE_BEFORE_FUND = re.compile(r'\s*(?:[）)（(]\s*)?[^，,。；;！？!?:：、和与及]{0,20}')
_EXCLUDED_SECURITY_CLAUSE = re.compile(r'^(?:本轮|本次|请|暂|先)*(?:别|不|无需|无须|排除|剔除|跳过|忽略)')
_TARGET_NAME = '(?:' + '|'.join(f'(?:{pattern})' for pattern, _ in _MARKET_TARGETS.values()) + ')'
_TARGET_LIST = rf'(?P<targets>{_TARGET_NAME}(?:\s*(?:以及|和|与|及|、)\s*{_TARGET_NAME})*)'
_DIRECTIVE_END = r'(?=\s*(?:$|[，,、。；;！？!?\n]|但|再|同时|另))'
_MARKET_ACTION = r'(?:查询|查看|获取|核对|比较|对照|关注|使用|分析|查|看|取|用)'
_QUALITATIVE_ONLY = r'(?:仅|只)(?:解释|分析|给出|给|讨论|说明)(?:政策)?(?:机制|传导)(?:逻辑|机制)?'
_SKIP_MARKET = re.compile(
    rf'(?:排除|跳过|不含|(?:不要|不用|无需|不必){_MARKET_ACTION}?|(?:不再|不|别){_MARKET_ACTION})'
    rf'\s*{_TARGET_LIST}(?:的?(?:(?P<other>估值|盈利|基本面)|(?:任何|所有|全部)?(?:行情|市场数据|数据)|收盘(?:数据|表现|价)?))?'
    r'(?:(?:作为|作)(?:市场)?基准)?' + _DIRECTIVE_END, re.I)
_MARKET_WITHOUT_QUOTES = re.compile(
    rf'{_TARGET_LIST}\s*[：:]?\s*(?:方面)?(?:(?P<mechanism>{_QUALITATIVE_ONLY})|{_NO_QUOTES.pattern})' + _DIRECTIVE_END, re.I)


def event_market_selection(task, question=None):
    if question is None:
        question = _market_question(task)
    excluded = set()
    if not event_reading_enabled(task) or task[READING_POLICY] < MARKET_EXCLUSION_VERSION:
        return question, excluded

    def remove(match):
        if not match.groupdict().get('other'):
            for item in _TARGET.finditer(match['targets']):
                excluded.update(_MARKET_TARGETS[item.lastgroup][1])
        return ' '

    question = _SKIP_MARKET.sub(remove, question)
    return _MARKET_WITHOUT_QUOTES.sub(remove, question), excluded


def event_reading_enabled(task):
    version = task.get(READING_POLICY)
    return type(version) is int and 1 <= version <= READING_VERSION


def event_close_levels_enabled(task):
    return event_reading_enabled(task) and task[READING_POLICY] >= CASH_CLOSE_LEVEL_VERSION


def verified_event_sessions_enabled(task):
    return event_reading_enabled(task) and task[READING_POLICY] >= 2


def security_windows_enabled(task):
    return event_reading_enabled(task) and task[READING_POLICY] >= SECURITY_WINDOW_VERSION


def _first_session_pattern(task):
    return _CASH_FIRST_SESSION if task.get(READING_POLICY, 0) >= CASH_SESSION_READOUT_VERSION else _LOCAL_FIRST_SESSION


def asks_first_event_session(task):
    if event_reading_enabled(task) and task[READING_POLICY] >= EVENT_CLAUSE_VERSION:
        question, _ = event_market_selection(task)
        return any(_first_session_pattern(task).search(clause) for clause in _active_event_clauses(question))
    text = task.get('question', '')
    return bool(re.search(_FIRST_SESSION, text)
                or event_reading_enabled(task) and re.search(_SPOKEN_FIRST_SESSION, text))


def _market_question(task):
    from .draft_sources import _unquoted_local_scope
    from .subject_scope import scope_question

    question = _unquoted_local_scope(scope_question(task))
    return question


def event_mechanism_subjects(task):
    """A market-specific explanation is a separate obligation from a close window."""
    if not event_reading_enabled(task) or task[READING_POLICY] < MARKET_EXCLUSION_VERSION:
        return []
    question = _market_question(task)
    return list(dict.fromkeys(match['targets'] for match in _MARKET_WITHOUT_QUOTES.finditer(question)
                              if match['mechanism']))


def _hong_kong_codes(task, question):
    from .evidence import declared_security_codes
    from .subject_scope import subject_allowed

    tech = bool(re.search(r'港股科技|恒生科技|HSTECH\.HI', question, re.I))
    broad = bool(re.search(r'恒生指数|恒指|HSI\.HI', question, re.I))
    if not (tech or broad or '港股' in question):
        return []
    if not (tech or broad) and any(code.endswith('.HK') for code in declared_security_codes(task)):
        return []
    no_benchmark = _NO_BENCHMARK.search(question) or re.search(
        r'(?:不|别|无需|不要)(?:与|用|比较|对照|使用)*(?:恒生指数|恒指)', question)
    selected = ['HSTECH.HI'] if tech else []
    if not tech or not no_benchmark:
        selected.append('HSI.HI')
    return [code for code in selected
            if subject_allowed(task, code) and subject_allowed(task, INDEX_NAMES[code])]


def _mainland_codes(task, question):
    from .evidence import declared_security_codes
    from .subject_scope import subject_allowed

    if task.get(MAINLAND_POLICY) != 1:
        return []
    current_identity = event_reading_enabled(task) and task[READING_POLICY] >= MARKET_IDENTITY_VERSION
    sector, baseline = '399975.SZ', '000300.SH'
    if not current_identity and '港股' in question and not re.search(r'A股|沪深|境内|内地|上证|399975|中证', question, re.I):
        return []
    selected = [code for code, (_, alias) in MAINLAND_INDEXES.items() if re.search(alias, question, re.I)]
    if current_identity:
        named_broker = _MAINLAND_BROKER.search(question)
        if named_broker and sector not in selected:
            selected.insert(0, sector)
        # Generic broker wording may refer to Hong Kong even if a separate
        # mainland benchmark is explicit. Registered broad indexes stand alone.
        if not named_broker and _HONG_KONG_MARKET.search(question) and sector in selected:
            selected.remove(sector)
    if (not selected and re.search(r'A股(?:市场|大盘|整体)(?!.*(?:单一|个股))', question, re.I)
            and not any(code.endswith(('.SH', '.SZ')) for code in declared_security_codes(task))):
        selected.append(baseline)
    if (sector in selected and not set(selected).intersection({'000001.SH', baseline}) and not _NO_BENCHMARK.search(question)
            and re.search(r'大盘|市场基准|宽基|相对表现', question)):
        selected.append(baseline)
    return [code for code in selected if subject_allowed(task, code) and subject_allowed(task, INDEX_NAMES[code])]


def _active_event_clauses(question):
    from .subject_scope import research_request_clauses

    return [clause for clause in research_request_clauses(question) if not _EXCLUDED_SECURITY_CLAUSE.match(clause)]


def _split_event_price_windows(task, question):
    """Keep a separately requested performance period out of the event close window."""
    if not event_reading_enabled(task) or task[READING_POLICY] < EVENT_CLAUSE_VERSION:
        return question, []
    clauses = _active_event_clauses(question)
    first_session = _first_session_pattern(task)
    if not any(first_session.search(clause) for clause in clauses):
        return question, []
    event, separate = [], []
    for clause in clauses:
        is_separate = (not first_session.search(clause) and (_OTHER_PRICE_WINDOW.search(clause)
                       or price_trends_enabled(task) and _stated_trend_period(clause))
                       and re.search(r'收盘|涨跌|走势|价格|行情|收益|表现', clause))
        (separate if is_separate else event).append(clause)
    return ('。'.join(event), separate) if separate else (question, [])


def separate_event_price_questions(task):
    question, _ = event_market_selection(task)
    return _split_event_price_windows(task, question)[1]


def price_trends_enabled(task):
    return event_reading_enabled(task) and task[READING_POLICY] >= PRICE_TREND_VERSION


def hk_listed_enabled(task):
    return event_reading_enabled(task) and task[READING_POLICY] >= HK_LISTED_VERSION


def holiday_windows_enabled(task):
    return event_reading_enabled(task) and task[READING_POLICY] >= HOLIDAY_WINDOW_VERSION


def event_arguments_enabled(task):
    return event_reading_enabled(task) and task[READING_POLICY] >= EVENT_ARGUMENT_VERSION


def hk_listed_code(code):
    if not isinstance(code, str) or not re.fullmatch(r'\d{4,5}\.HK', code):
        return None
    number = int(code.split('.')[0])
    return f'{number:05d}.HK' if number else None


def _hk_quote_currency(question, *, default='HKD'):
    aliases = dict.fromkeys(('港元', '港币', 'HKD'), 'HKD') | dict.fromkeys(('人民币', 'CNY', 'RMB'), 'CNY')
    selected = {aliases.get((match[1] or match[2]).upper()) for match in _HK_QUOTE_CURRENCY.finditer(question)}
    return next(iter(selected)) if len(selected) == 1 else default if not selected else None


def _stated_trend_period(clause):
    from .market_calendar import stated_day_intervals

    return [(first, last) for _, _, first, last in stated_day_intervals(clause) if first < last]


def _trend_start(last, count, unit):
    if unit in ('月', '季', '季度', '年'):
        months = count * {'月': 1, '季': 3, '季度': 3, '年': 12}[unit]
        year, month = divmod(last.year * 12 + last.month - 1 - months, 12)
        month += 1
        return date(year, month, min(last.day, monthrange(year, month)[1]))
    days = count * 7 if unit in ('周', '星期') else count
    return last - timedelta(days=days)


def _trend_bounds(task, clause, *, hong_kong, anchor_mainland_session=False):
    from .hkex_schedule import enabled as hkex_schedule_enabled, latest_completed_day as latest_hkex_day
    from .market_series import daily_market_as_of
    from .numeric_integrity import _number

    cutoff = datetime.fromisoformat(task['cutoff']).astimezone(CHINA_TIME)
    close = time(16, 15) if hong_kong else time(15, 10)
    completed = (latest_hkex_day(task, delay_minutes=5) if hong_kong and hkex_schedule_enabled(task)
                 else cutoff.date() - timedelta(days=cutoff.time() < close))
    last = min(completed, date.fromisoformat(daily_market_as_of(task)))
    periods = _stated_trend_period(clause)
    trailing = list(_TRAILING_TREND.finditer(clause))
    sessions = 0
    if len(periods) == 1 and not trailing:
        first, end = periods[0]
    elif len(trailing) == 1 and not periods:
        if anchor_mainland_session and not hong_kong:
            from .mainland_schedule import latest_possible_session
            last = latest_possible_session(task, last - timedelta(days=29), last)
            if last is None:
                return None
        count = int(_number(trailing[0]['count']))
        unit = trailing[0]['unit']
        if not 0 < count <= _TREND_LIMIT_DAYS:
            return None
        end = last
        if unit == '交易日':
            sessions = count
            first = end - timedelta(days=min(_TREND_LIMIT_DAYS, 2 * count + 10))
        else:
            first = _trend_start(end, count, unit)
    else:
        return None
    return (first.isoformat(), end.isoformat(), sessions) if first < end <= last and (end-first).days <= _TREND_LIMIT_DAYS else None


def _trend_codes(task, clause, excluded):
    from .evidence import security_code_mentions
    from .subject_scope import subject_allowed

    if _unbound_fund(task, clause):
        return []
    explicit = security_code_mentions(clause, encoding=task.get('security_declaration_encoding', 1))
    index_text = _event_index_question(task, clause)
    indices = [_MARKET_TARGETS[item.lastgroup][1][0] for item in _TARGET.finditer(index_text)
               if item.lastgroup not in ('hong_kong', 'mainland')]
    if hk_listed_enabled(task):
        explicit = [hk_listed_code(code) or code for code in explicit]
        if any(hk_listed_code(code) for code in explicit) and not _HK_EXPLICIT_BENCHMARK.search(index_text):
            indices = [code for code in indices if code not in INDEXES]
    codes = [*explicit, *indices]
    if any(event_close_unit(code) is None and not (hk_listed_enabled(task) and hk_listed_code(code)) for code in codes):
        return []
    return [code for code in dict.fromkeys(codes) if code not in excluded and subject_allowed(task, code)
            and subject_allowed(task, INDEX_NAMES.get(code, code))]


def _mainland_stock_codes(task, codes):
    from .mainland_quotes import registered_stock_code

    if (not event_reading_enabled(task) or task[READING_POLICY] < MAINLAND_STOCK_VERSION
            or task.get('research_mode') != 'current'):
        return []
    return [code for code in codes if registered_stock_code(code)]


def price_trend_scopes(task):
    """Derive each daily-close request from its own literal subject and period."""
    from .official_sources import research_fomc_rate_request

    if (not price_trends_enabled(task) or task.get('intent') == DOCUMENT_CONTENT_INTENT
            or not research_fomc_rate_request(task)):
        return []
    question, excluded = event_market_selection(task)
    if _NO_QUOTES.search(question) or re.search(_QUALITATIVE_ONLY, question):
        return []
    scopes = []
    for clause in separate_event_price_questions(task):
        if not _PRICE_TREND.search(clause) or _OTHER_TREND_METRIC.search(clause):
            continue
        codes = _trend_codes(task, clause, excluded)
        groups = {'mainland': [code for code in codes if code.endswith(('.SH', '.SZ'))],
                  'hong_kong': [code for code in codes if code in INDEXES],
                  HK_LISTED_MARKET: [code for code in codes if hk_listed_enabled(task) and hk_listed_code(code)]}
        currency = _hk_quote_currency(clause, default=_hk_quote_currency(question))
        windows = {market: _trend_bounds(task, clause, hong_kong=market != 'mainland')
                   for market, selected in groups.items() if selected}
        stock_codes = _mainland_stock_codes(task, groups['mainland'])
        if stock_codes and _FOREIGN_MAINLAND_PRICES.search(clause):
            windows['mainland'] = None
        for market, bounds in windows.items():
            if bounds and (market != HK_LISTED_MARKET or currency):
                start, end, sessions = bounds
                scope = dict(codes=groups[market], start=start, end=end, sessions=sessions, market=market,
                             clause=clause, complete_scope=all(windows.values()) and (not groups[HK_LISTED_MARKET] or bool(currency)))
                if market == HK_LISTED_MARKET:
                    scope['currency'] = currency
                    if currency == 'HKD' and task[READING_POLICY] >= HK_LISTED_TREND_VERSION:
                        scope['hk_listed_trend'] = True
                elif market == 'mainland' and stock_codes:
                    scope['stock_codes'] = stock_codes
                scopes.append(dict(scope, key=fingerprint(scope)[:20]))
    return scopes


def _event_security_clauses(task, question):
    if not security_windows_enabled(task):
        return []
    first = (_first_session_pattern(task) if task[READING_POLICY] >= EVENT_CLAUSE_VERSION
             else re.compile(_FIRST_SESSION + '|' + _SPOKEN_FIRST_SESSION))
    first_session = asks_first_event_session(task)
    return [clause for clause in _active_event_clauses(question) if first.search(clause) or first_session and (
        re.search(r'^(?:请)?(?:核对|查看|看|比较|对照|分析|查).*(?:收盘|涨跌|走势)', clause)
        or task[READING_POLICY] >= NAMED_BENCHMARK_VERSION and _NAMED_BENCHMARK.search(clause))]


def event_close_unit(code, currency=None, *, scope=None):
    from .market_series import series_family

    if code in INDEX_NAMES:
        return '点'
    if hk_listed_code(code) and currency in HK_CURRENCIES:
        return HK_CURRENCIES[currency][0]
    if scope and code in scope.get('stock_codes', ()):
        return '元/股'
    return {'ETF': '元/份', '个股': '元'}.get(series_family(code))


def unresolved_event_fund(task):
    """An ETF name may refer to multiple listings; a price index is not a fallback."""
    question, _ = event_market_selection(task)
    if _NO_QUOTES.search(question) or re.search(_QUALITATIVE_ONLY, question):
        return False
    question, _ = _split_event_price_windows(task, question)
    return any(_unbound_fund(task, clause) for clause in _event_security_clauses(task, question))


def _unbound_fund(task, clause):
    from .evidence import security_code_matches

    codes = [(match.start(1), match.end(1)) for match in security_code_matches(
        clause, encoding=task.get('security_declaration_encoding', 1))
        if event_close_unit(match[1]) == '元/份' or match[1].endswith('.HK')]
    return any(not any((left >= fund.end() and _CODE_AFTER_FUND.fullmatch(clause[fund.end():left]))
                       or (right <= fund.start() and _CODE_BEFORE_FUND.fullmatch(clause[right:fund.start()]))
                       for left, right in codes) for fund in _FUND_MENTION.finditer(clause))


def _event_index_question(task, question):
    if not security_windows_enabled(task):
        return question
    if task[READING_POLICY] < EVENT_CLAUSE_VERSION:
        return _INDEX_FUND_NAME.sub(' ', question)
    # A venue or benchmark inside a fund's own name does not request the index.
    return _TARGET.sub(lambda match: ' ' if _FUND_NAME_SUFFIX.match(question, match.end()) else match[0], question)


def _referenced_event_security_codes(task, question, quote_clauses, excluded):
    """Resolve a first-session reference to a pair already named in the event question."""
    from .evidence import security_code_mentions
    from .subject_scope import subject_allowed

    if task[READING_POLICY] < CASH_SUBJECT_REFERENCE_VERSION:
        return []
    encoding = task.get('security_declaration_encoding', 1)
    candidates = set()
    for clause in _active_event_clauses(question):
        if (clause in quote_clauses and _CASH_PAIR_REFERENCE.search(clause)
                and _first_session_pattern(task).search(clause) and _PRICE_TREND.search(clause)
                and not _OTHER_TREND_METRIC.search(clause) and not stated_index_mentions(clause)):
            return list(next(iter(candidates))) if len(candidates) == 1 else []
        if not (context := _POLICY_PAIR_CONTEXT.search(clause)):
            continue
        subjects = context['subjects']
        codes = list(dict.fromkeys(hk_listed_code(code) or code for code in security_code_mentions(subjects, encoding=encoding)))
        if (len(codes) == 2 and not stated_index_mentions(subjects)
                and all(code not in excluded and subject_allowed(task, code) for code in codes)
                and sum(event_close_unit(code) in ('元/份', '元') for code in codes) == 1
                and sum(hk_listed_code(code) is not None for code in codes) == 1):
            candidates.add(tuple(sorted(codes)))
    return []


def requested_markets(task):
    """Return cash-market targets independently of when the event occurred."""
    question, excluded = event_market_selection(task)
    if (_NO_QUOTES.search(question) or event_reading_enabled(task) and task[READING_POLICY] >= MARKET_EXCLUSION_VERSION
            and re.search(_QUALITATIVE_ONLY, question)):
        return {}
    question, _ = _split_event_price_windows(task, question)
    index_question = _event_index_question(task, question)
    selections = {'hong_kong': _hong_kong_codes(task, index_question) if task.get(POLICY) == 1 else [],
                  'mainland': _mainland_codes(task, index_question)}
    if clauses := _event_security_clauses(task, question):
        from .evidence import security_code_mentions
        from .subject_scope import subject_allowed

        stated = list(dict.fromkeys(code for clause in clauses for code in security_code_mentions(
            clause, encoding=task.get('security_declaration_encoding', 1))))
        securities = [code for code in stated if subject_allowed(task, code)] if stated else (
            _referenced_event_security_codes(task, question, clauses, excluded))
        if task.get(MAINLAND_POLICY) == 1:
            selections['mainland'] = [*(code for code in securities if event_close_unit(code) in ('元/份', '元')),
                                      *selections['mainland']]
        if hk_listed_enabled(task) and task.get(POLICY) == 1:
            listed = list(dict.fromkeys(key for code in securities if (key := hk_listed_code(code))))
            if listed:
                selections[HK_LISTED_MARKET] = listed
                selections['hong_kong'] = list(dict.fromkeys(
                    'HSTECH.HI' if re.search(r'科技|^HSTECH', match[0], re.I) else 'HSI.HI'
                    for match in _HK_EXPLICIT_BENCHMARK.finditer(index_question)))
                selections['hong_kong'] = [code for code in selections['hong_kong']
                                           if subject_allowed(task, code) and subject_allowed(task, INDEX_NAMES[code])]
    return {market: selected for market, codes in selections.items()
            if (selected := [code for code in codes if code not in excluded])}


def stated_index_mentions(text):
    """Recognize named cash indexes without treating a fund as its benchmark."""
    return [(match.start(), _MARKET_TARGETS[match.lastgroup][1][0]) for match in _TARGET.finditer(text)
            if match.lastgroup not in ('hong_kong', 'mainland') and not _FUND_NAME_SUFFIX.match(text, match.end())]


def named_event_benchmarks(task, markets=None):
    """Resolve explicit benchmarks within the first-session question and its selected subjects."""
    from .evidence import security_code_matches

    if (not event_reading_enabled(task) or task[READING_POLICY] < NAMED_BENCHMARK_VERSION
            or not asks_first_event_session(task)):
        return []
    if markets is None:
        markets = requested_markets(task)
    if not markets:
        return []
    venues = {code: (MAINLAND_PERIOD_BASIS if market == 'mainland' else HK_PERIOD_BASIS)
              for market, codes in markets.items() for code in codes}
    question, _ = event_market_selection(task)
    question, _ = _split_event_price_windows(task, question)

    def mentions(text):
        marks = [(match.start(1), match[1].upper()) for match in security_code_matches(
            text, encoding=task.get('security_declaration_encoding', 1))]
        marks.extend(stated_index_mentions(text))
        return list(dict.fromkeys(code for _, item in sorted(marks)
                                  if (code := hk_listed_code(item) or item) in venues))

    instructions = []
    for clause in _active_event_clauses(question):
        comparators = []
        for match in _NAMED_BENCHMARK.finditer(clause):
            if _NEGATED_BENCHMARK.search(clause[:match.start()]):
                continue
            codes = mentions(match['as_subject'] or match['relative_subject'])
            if len(codes) == 1 and codes[0] not in comparators:
                comparators.append(codes[0])
        if comparators:
            instructions.append((comparators, mentions(clause)))
    benchmark_codes = {code for comparators, _ in instructions for code in comparators}
    implicit_targets = [code for code in mentions(question) if code not in benchmark_codes]
    pairs = []
    for comparators, subjects in instructions:
        explicit_targets = [code for code in subjects if code not in comparators]
        for benchmark in comparators:
            if len(comparators) == 1 and explicit_targets:
                targets = explicit_targets
            else:
                candidates = explicit_targets or implicit_targets
                targets = [code for code in candidates if venues[code] == venues[benchmark]]
            pairs.extend((target, benchmark) for target in targets or [None])
    return list(dict.fromkeys(pairs))


def requested_event_close_levels(task, markets):
    """Identify literal price levels separately from changes in those prices."""
    from .evidence import security_code_mentions

    if not event_close_levels_enabled(task) or not asks_first_event_session(task):
        return {}
    ordered = dict.fromkeys(code for codes in markets.values() for code in codes)
    question, _ = event_market_selection(task)
    question, _ = _split_event_price_windows(task, question)
    levels = {}
    for clause in _active_event_clauses(question):
        if not _EVENT_CLOSE_LEVEL.search(clause) or _NO_QUOTES.search(clause):
            continue
        codes = {hk_listed_code(code) or code for code in security_code_mentions(
            clause, encoding=task.get('security_declaration_encoding', 1))}
        codes.update(code for match in _TARGET.finditer(clause) for code in _MARKET_TARGETS[match.lastgroup][1]
                     if not _FUND_NAME_SUFFIX.match(clause, match.end()))
        prior = bool(_EVENT_PREVIOUS_CLOSE.search(clause))
        current = not prior or bool(_first_session_pattern(task).search(clause))
        for code in ordered:
            if codes and code not in codes:
                continue
            scope = levels.setdefault(code, set())
            if prior:
                scope.add('before')
            if current:
                scope.add('after')
            if re.search(r'涨跌|涨幅|跌幅', clause):
                scope.add('change')
    return levels


def event_mainland_conversion(task, markets):
    """A foreign-currency request cannot be satisfied by a local quote."""
    from .evidence import security_code_mentions

    if not event_close_levels_enabled(task) or 'mainland' not in markets:
        return None
    question, _ = event_market_selection(task)
    question, _ = _split_event_price_windows(task, question)
    for clause in _active_event_clauses(question):
        codes = set(security_code_mentions(clause, encoding=task.get('security_declaration_encoding', 1)))
        mainland = codes.intersection(markets['mainland']) or any(
            match.lastgroup in ('brokers', 'csi300', 'shanghai', 'mainland') for match in _TARGET.finditer(clause))
        hong_kong = any(hk_listed_code(code) for code in codes) or any(
            match.lastgroup in ('hong_kong', 'technology', 'hang_seng') for match in _TARGET.finditer(clause))
        if hong_kong and not mainland and not re.search(r'统一|两地|两者|全部', clause):
            continue
        for match in _HK_QUOTE_CURRENCY.finditer(clause):
            currency = (match[1] or match[2]).upper()
            if currency in _EVENT_LEVEL_CURRENCY:
                return _EVENT_LEVEL_CURRENCY[currency]
        if _FOREIGN_MAINLAND_PRICES.search(clause):
            return '美元' if re.search(r'美元|USD', clause, re.I) else '港元'
    return None


def cash_session_question_covered(task):
    """Allow a direct report only when every clause fits a registered price readout."""
    from .draft_sources import _NO_PDF, without_fed_website_directive
    from .evidence import security_code_matches
    from .official_sources import fomc_meeting_references
    from .subject_scope import without_security_display_labels
    from .treasury_rates import is_treasury_readout_clause, requested_series as requested_treasury_series

    questions = task.get('questions', ())
    if (not event_reading_enabled(task) or task[READING_POLICY] < CASH_SESSION_READOUT_VERSION
            or task.get('research_mode') != 'current' or task.get('question_origin') != 'default' or len(questions) != 1
            or not questions[0].get('required') or any(questions[0].get(key) for key in ('answer_scope', 'evidence_needs', 'method_needs'))
            or any(task.get(key) for key in ('materials', 'pending_materials', 'calculation_specs'))
            or not asks_first_event_session(task) or unresolved_event_fund(task) or event_mechanism_subjects(task)):
        return False
    markets = requested_markets(task)
    if not markets or event_mainland_conversion(task, markets):
        return False
    question, _ = event_market_selection(task)
    question = without_fed_website_directive(task, _NO_PDF.sub('', question))
    if not _PRICE_TREND.search(question):
        return False
    main_question, trends = _split_event_price_windows(task, question)
    if (('mainland' in markets and _FOREIGN_MAINLAND_PRICES.search(main_question))
            or (HK_LISTED_MARKET in markets and not _hk_quote_currency(main_question))):
        return False
    trend_scopes = price_trend_scopes(task) if trends else []
    if (set(trends) != {scope['clause'] for scope in trend_scopes if scope['complete_scope']}
            or any(re.search(r'相对|相比|相较|基准', clause) for clause in trends)):
        return False
    venues = {('mainland' if market == 'mainland' else 'hong_kong') for market in markets}
    benchmarks = named_event_benchmarks(task, markets)
    if any(code is None for code, _ in benchmarks):
        return False
    if _NAMED_BENCHMARK.search(main_question) and not benchmarks:
        return False
    codes = {code for selected in markets.values() for code in selected}
    codes.update(code for scope in trend_scopes for code in scope['codes'])
    encoding = task.get('security_declaration_encoding', 1)
    treasury_series = requested_treasury_series(task)
    allow_previous_treasury_session = task[READING_POLICY] >= PUBLISHED_EVENT_SESSIONS_VERSION
    for clause in _active_event_clauses(question):
        trend_clause = clause in trends
        if treasury_series and is_treasury_readout_clause(clause, allow_previous_session=allow_previous_treasury_session):
            continue
        if re.search(r'两地|两个市场|跨市场', clause) and len(venues) < 2:
            return False
        actual_codes = {match[1] for match in security_code_matches(clause, encoding=encoding)}
        if any((hk_listed_code(code) or code) not in codes for code in actual_codes):
            return False
        if actual_codes and not (_PRICE_TREND.search(clause) or _NAMED_BENCHMARK.search(clause)):
            return False
        meeting_spans = sorted({match.span() for match in fomc_meeting_references(clause)}, reverse=True)
        for start, end in meeting_spans:
            clause = clause[:start] + ' ' + clause[end:]
        clause = _CASH_REQUEST_PREFIX.sub('', _HK_QUOTE_CURRENCY.sub('', clause).strip())
        if actual_codes:
            if event_close_levels_enabled(task):
                clause = re.sub(r'^分别\s*(?=核对|比较|查询|对照|列出)', '', clause)
            clause = without_security_display_labels(clause, bare_codes=actual_codes, additional_qualifiers=_CASH_LABEL_QUALIFIER)
        tokens = list(security_code_matches(clause, encoding=encoding))
        for token in reversed(tokens):
            start, end = token.span()
            clause = clause[:start] + ' ' + clause[end:]
        clause = _TARGET.sub(lambda match: ' ' if match.lastgroup not in ('mainland', 'hong_kong')
                             and _MARKET_TARGETS[match.lastgroup][1][0] in codes else match[0], clause)
        for venue in venues:
            clause = re.sub(_TRADING_PLACES[venue], ' ', clause, flags=re.I)
        if trend_clause:
            clause = _TRAILING_TREND.sub('', _CASH_TREND_DATE.sub('', clause))
        clause = _CASH_FIRST_SESSION.sub('', clause)
        if _CASH_SESSION_WORDS.sub('', clause):
            return False
    return True


def policy_release_time(task):
    from .evidence import current_original_reference
    from .official_sources import (fomc_rate_dates, fomc_rate_statement, fomc_statement_release_clock,
                                   research_fomc_rate_request)
    from .source_catalogue import official_record_label

    if not (request := research_fomc_rate_request(task)):
        return None
    dates = fomc_rate_dates(task, request)
    if not dates:
        return None
    clocks = set()
    sources = task.get('source_records', ())
    for record in sources:
        snapshot = record.get('snapshot', {})
        origin = snapshot.get('official_origin', {})
        if (origin.get('path_date_hint') != dates[-1] or official_record_label(record, sources) != '美联储'
                or not current_original_reference(task, record)):
            continue
        parts = snapshot['parts']
        statement = fomc_rate_statement(record, parts)
        if statement and (clock := fomc_statement_release_clock(record, statement, parts)):
            clocks.add(clock['scheduled_at'])
    return datetime.fromisoformat(clocks.pop()).astimezone(CHINA_TIME) if len(clocks) == 1 else None


def market_scopes(task):
    """Anchor each exchange's window to the same statement and its own cash sessions."""
    from .hkex_schedule import enabled as hkex_schedule_enabled, latest_completed_day as latest_hkex_day

    markets = requested_markets(task)
    if not markets or (release := policy_release_time(task)) is None:
        return {}
    cutoff = datetime.fromisoformat(task['cutoff']).astimezone(CHINA_TIME)
    # Only overnight release times are aligned automatically. Date-only closes
    # cannot serve as both the pre- and post-release price for a daytime event.
    if release.time() >= time(9) or release >= cutoff:
        return {}
    day = release.date()
    search_days = _EVENT_SESSION_SEARCH_DAYS if holiday_windows_enabled(task) else 4
    scopes = {}
    for market, codes in markets.items():
        close = time(15, 10) if market == 'mainland' else time(16, 15)
        latest = (latest_hkex_day(task, delay_minutes=5) if market != 'mainland' and hkex_schedule_enabled(task)
                  else cutoff.date() - timedelta(days=cutoff.time() < close))
        end = min(latest, day + timedelta(days=search_days))
        if end >= day:
            scope = dict(codes=codes, session_day=day.isoformat(), start=(day-timedelta(days=search_days)).isoformat(), end=end.isoformat())
            if market == HK_LISTED_MARKET:
                question, _ = event_market_selection(task)
                primary, _ = _split_event_price_windows(task, question)
                if not (currency := _hk_quote_currency(primary)):
                    continue
                scope['currency'] = currency
            elif market == 'hong_kong' and hk_listed_enabled(task):
                scope['verify_hk_index_calendar'] = True
            elif market == 'mainland' and (stock_codes := _mainland_stock_codes(task, codes)):
                question, _ = event_market_selection(task)
                primary, _ = _split_event_price_windows(task, question)
                if _FOREIGN_MAINLAND_PRICES.search(primary):
                    continue
                scope['stock_codes'] = stock_codes
            scopes[market] = scope
    return scopes


def market_scope(task):
    return market_scopes(task).get('hong_kong')


def price_request_scopes(task, market):
    primary = market_scopes(task).get(market)
    scopes = [*([primary] if primary else []), *(scope for scope in price_trend_scopes(task) if scope['market'] == market)]
    if market == HK_LISTED_MARKET:
        from .hkex_quotes import close_windows
        from .market_calendar import hk_dated_close_scope

        if dated := hk_dated_close_scope(task):
            scopes.append(dated)
        scopes.extend(close_windows(task))
    return scopes


def _codes(value):
    if (not isinstance(value, list) or not value or len(value) > len(INDEXES)
            or any(not isinstance(code, str) or code not in INDEXES for code in value)
            or len(set(value)) != len(value)):
        raise ContractError('恒生指数公司请求的价格指数未登记或重复')
    return value


def close_history_url(codes):
    query = urlencode(dict(data='valueHistoryPub', language='en-hk',
                           indexCodes=','.join(INDEXES[code][0] for code in _codes(codes))))
    return URL+'?'+query


def request_parameters(scope):
    return {key: scope[key] for key in ('codes', 'start', 'end')}


def request_shape(task):
    return dict(qualified_id_for_lookup_only='official.'+OPERATION, source='official', operation=OPERATION,
                parameter_keys=['codes', 'start', 'end'], numeric_fields=['close'], credential_required=False,
                available_parameter_sets=[request_parameters(scope) for scope in price_request_scopes(task, 'hong_kong')],
                selection_rule='按各子问题登记的指数和收盘窗口取数；事件首日须先核对声明时点。')


def validate_request(task, parameters):
    if not any(parameters == request_parameters(scope) for scope in price_request_scopes(task, 'hong_kong')):
        raise ContractError('恒生收盘历史须匹配已登记的指数与收盘窗口')


def mainland_parameters(scope, code):
    return dict(ts_code=code, start=scope['start'], end=scope['end'])


def event_etf_codes(scope):
    return [code for code in scope['codes'] if event_close_unit(code) == '元/份'] if scope else []


def mainland_request_shape(task):
    return dict(qualified_id_for_lookup_only='official.'+MAINLAND_OPERATION, source='official',
                operation=MAINLAND_OPERATION, parameter_keys=['ts_code', 'start', 'end'],
                numeric_fields=['close'], credential_required=False,
                available_parameter_sets=[mainland_parameters(scope, code) for scope in price_request_scopes(task, 'mainland')
                                          for code in scope['codes'] if code in MAINLAND_INDEXES],
                selection_rule='按各子问题登记的境内价格指数和各自窗口取数。')


def validate_mainland_request(task, parameters):
    if not any(parameters == mainland_parameters(scope, code) for scope in price_request_scopes(task, 'mainland')
               for code in scope['codes'] if code in MAINLAND_INDEXES):
        raise ContractError('境内指数收盘历史须匹配已登记的窗口和研究指数')


def mainland_endpoint(code):
    if not isinstance(code, str) or code not in MAINLAND_INDEXES:
        raise ContractError('境内价格指数未登记')
    number, exchange = code.split('.')
    if exchange == 'SH':
        url = 'https://yunhq.sse.com.cn:32042/v1/sh1/dayk/'+number+'?'+urlencode(
            dict(select='date,close', begin=-200, end=-1))
        return url, 'https://www.sse.com.cn/market/price/trends/', '上海证券交易所'
    url = 'https://www.szse.cn/api/market/ssjjhq/getHistoryData?'+urlencode(
        dict(marketId=1, code=number, cycleType=32))
    return url, 'https://www.szse.cn/market/trend/index.html?code='+number, '深圳证券交易所'


def parse_mainland_history(raw, ts_code, start, end):
    """Keep exchange row positions and never mix index closes with NAV or returns."""
    mainland_endpoint(ts_code)
    try:
        payload = json.loads(raw, object_pairs_hook=unique_json_object, parse_float=Decimal)
    except (ValueError, UnicodeError) as error:
        raise ContractError('境内指数历史响应无法解析') from error
    number, exchange = ts_code.split('.')
    if not isinstance(payload, dict):
        raise ContractError('境内指数历史响应结构不符')
    if exchange == 'SH':
        reported, rows, width, price_column = payload.get('code'), payload.get('kline'), 2, 1
    else:
        data = payload.get('data')
        if payload.get('code') != '0' or not isinstance(data, dict):
            raise ContractError('深交所指数历史未返回成功结果')
        reported, rows, width, price_column = data.get('code'), data.get('picupdata'), 9, 2
    if reported != number or not isinstance(rows, list) or not 1 <= len(rows) <= 300:
        raise ContractError('指数代码或日收盘序列不符')
    previous, result = '', []
    for offset, fields in enumerate(rows):
        if not isinstance(fields, list) or len(fields) != width:
            raise ContractError('境内指数日行情的列数不符')
        token, close = str(fields[0]), str(fields[price_column])
        if re.fullmatch(r'[0-9]{8}', token):
            token = token[:4]+'-'+token[4:6]+'-'+token[6:]
        try:
            dated = date.fromisoformat(token).isoformat() == token
        except ValueError:
            dated = False
        if not dated or token <= previous or not re.fullmatch(r'\d{1,9}(?:\.\d{1,8})?', close) or Decimal(close) <= 0:
            raise ContractError('境内指数历史含日期、顺序或点位异常')
        previous = token
        if start <= token <= end:
            result.append(dict(code=ts_code, date=token, close=close, table=0, row=offset))
    return result


def validated_mainland_history(snapshot, parameters):
    url, _, _ = mainland_endpoint(parameters['ts_code'])
    raw = snapshot['original_text'].encode('utf-8')
    if (not raw or len(raw) > MAX_RESPONSE_BYTES or snapshot.get('url') != url
            or sha256(raw).hexdigest() != snapshot.get('original_sha256')):
        raise ContractError('境内指数历史的地址或原始字节已改变')
    rows = parse_mainland_history(raw, **parameters)
    if rows != snapshot.get('rows'):
        raise ContractError('境内指数历史的留存读数与原始响应不符')
    return rows


def download_mainland_snapshot(parameters, timeout):
    url, referer, _ = mainland_endpoint(parameters['ts_code'])
    request = Request(url, headers={'Accept': 'application/json', 'Accept-Encoding': 'identity', 'Referer': referer})
    with open_verified_https(request, timeout=timeout, follow_redirects=False) as response:
        if response.headers.get_content_type() not in ('application/json', 'text/plain'):
            raise ContractError('境内指数日行情响应类型不符')
        raw = response.read(MAX_RESPONSE_BYTES+1)
    if not raw or len(raw) > MAX_RESPONSE_BYTES:
        raise ContractError('境内指数日行情响应超出登记长度')
    text = raw.decode('utf-8')
    return dict(url=url, original_text=text, original_sha256=sha256(raw).hexdigest(),
                rows=parse_mainland_history(text, **parameters))


def ifind_parameters(scope):
    from .evidence import IFIND_QUOTE_FUNCTION

    function = dict(IFIND_QUOTE_FUNCTION)
    if currency := scope.get('currency'):
        function['Currency'] = HK_CURRENCIES[currency][1]
    return dict(codes=','.join(scope['codes']), indicators='close', startdate=scope['start'],
                enddate=scope['end'], functionpara=function)


def policy_price_queries(task):
    if not price_trends_enabled(task):
        return []
    return [ifind_parameters(scope) for scope in (*market_scopes(task).values(), *price_trend_scopes(task))]


def record_matches_price_scope(record, scope):
    from .etf_trading import DAILY
    from .hkex_quotes import OPERATION as HKEX_CLOSE, SIMPLIFIED_SITE
    from .mainland_quotes import STOCK_DAILY

    parameters = record.get('parameters')
    origin = record.get('source'), record.get('operation')
    if origin == ('ifind', 'cmd_history_quotation'):
        return parameters == ifind_parameters(scope)
    if origin == ('official', OPERATION):
        return all(code in INDEXES for code in scope['codes']) and parameters == request_parameters(scope)
    if origin == ('official', MAINLAND_OPERATION):
        return any(parameters == mainland_parameters(scope, code) for code in scope['codes'] if code in MAINLAND_INDEXES)
    if origin == ('official', STOCK_DAILY):
        return any(parameters == {'ts_code': code} for code in scope.get('stock_codes', ()))
    if origin == ('official', HKEX_CLOSE):
        if not isinstance(parameters, dict) or 'edition' in parameters and parameters['edition'] != SIMPLIFIED_SITE:
            return False
        parameters = {key: value for key, value in parameters.items() if key != 'edition'}
        if set(parameters) != {'day', 'currency', 'codes'}:
            return False
        if scope.get('hk_close_window') or scope.get('hk_listed_trend'):
            return (scope['currency'] == 'HKD' and parameters['currency'] == 'HKD'
                    and isinstance(parameters['day'], str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', parameters['day'])
                    and scope['start'] <= parameters['day'] <= scope['end'] and isinstance(parameters['codes'], list)
                    and bool(parameters['codes']) and all(code in scope['codes'] for code in parameters['codes'])
                    and len(set(parameters['codes'])) == len(parameters['codes']))
        if scope.get('dated_close'):
            return (isinstance(parameters, dict) and parameters.get('day') == scope['start']
                    and parameters.get('currency') == scope['currency'] and isinstance(parameters.get('codes'), list)
                    and bool(parameters['codes']) and set(parameters['codes']) <= set(scope['codes']))
        return (bool(scope.get('session_day')) and bool(scope.get('currency')) and isinstance(parameters, dict)
                and parameters.get('codes') == scope['codes'] and parameters.get('currency') == scope['currency']
                and scope['start'] <= parameters.get('day', '') <= scope['end'])
    return origin == ('official', DAILY) and any(parameters == {'ts_code': code} for code in event_etf_codes(scope))


def price_trend_rows(scope, rows, calendars, *, task=None):
    """Select one independently retained price series per requested security."""
    from collections import defaultdict
    from .hkex_quotes import window_sessions as hkex_sessions
    from .market_calendar import verified_session_window

    series = defaultdict(lambda: defaultdict(dict))
    values = defaultdict(set)
    for row in rows:
        code, day = row['code'], row['period']
        if (scope['key'] not in row.get('event_trend_keys', ()) or code not in scope['codes']
                or row['field'] != 'close' or row['unit'] != event_close_unit(code, scope.get('currency'), scope=scope)
                or not scope['start'] <= day <= scope['end'] or row['value'] is None or row['value'] <= 0):
            continue
        values[code, day].add(Decimal(str(row['raw_value'])))
        series[code][row['artifact_id']].setdefault(day, row)
    result = {}
    start, end = map(date.fromisoformat, (scope['start'], scope['end']))
    for code, sources in series.items():
        expected = (hkex_sessions(task, code, start, end, calendars)
                    if scope.get('hk_listed_trend') and task is not None
                    else verified_session_window(code, start, end, calendars))
        dates = None if expected is None else [day.isoformat() for day in expected]
        sessions = scope['sessions']
        if dates is not None and sessions:
            dates = dates[-sessions:]
        options = []
        candidates = sources.values()
        if scope.get('hk_listed_trend'):
            # Exchange originals are issued per day. Combine equivalent, bound
            # HKD closes only, preferring iFinD when both agree on a date.
            combined = {}
            for by_day in candidates:
                for day, row in by_day.items():
                    if day not in combined or row['source'] == 'ifind':
                        combined[day] = row
            candidates = (combined,)
        for by_day in candidates:
            days = dates if dates is not None else sorted(by_day)
            if dates is None and sessions:
                days = days[-sessions:]
            admitted = [by_day[day] for day in days if day in by_day and len(values[code, day]) == 1]
            if not admitted:
                continue
            complete = (scope['complete_scope'] and dates is not None and len(admitted) == len(dates)
                        and (not sessions or len(dates) == sessions))
            options.append(dict(rows=admitted, complete=complete, calendar_verified=dates is not None))
        if options:
            result[code] = max(options, key=lambda option: (option['complete'], len(option['rows']),
                                                           option['rows'][0]['source'] == 'ifind'))
    return result


def freeze_price_trends(task):
    """Carry just the market receipts needed to draw the same series offline."""
    from .evidence import current_query_reference
    from .hkex_schedule import POLICY as HKEX_SCHEDULE
    from .market_calendar import CALENDAR_EVENT_FIELDS
    from .mainland_schedule import POLICY as MAINLAND_SCHEDULE

    scopes = price_trend_scopes(task)
    if not scopes:
        return None
    dispatches = task['ledger']['dispatches']
    events = {record['id']: {key: dispatches[record['acquisition']['dispatch_index']][key] for key in CALENDAR_EVENT_FIELDS}
              for record in task['source_records'] if any(record_matches_price_scope(record, scope) for scope in scopes)
              and current_query_reference(task, record)}
    replay = dict(scopes=scopes, events=events, created_at=task['created_at'], research_mode=task['research_mode'],
                  task_id=task['id'], research_version=task['version'], input_hash=task['input_hash'], cutoff=task['cutoff'])
    if MAINLAND_SCHEDULE in task and any(scope.get('stock_codes') for scope in scopes):
        replay[MAINLAND_SCHEDULE] = task[MAINLAND_SCHEDULE]
    if HKEX_SCHEDULE in task and any(scope.get('hk_listed_trend') for scope in scopes):
        replay[HKEX_SCHEDULE] = task[HKEX_SCHEDULE]
    return replay


def replay_price_trends(content, facts):
    """Read the same original rows and calendar before admitting a continuous chart."""
    from .hkex_schedule import POLICY as HKEX_SCHEDULE
    from .market_calendar import replay_calendar_windows
    from .mainland_schedule import POLICY as MAINLAND_SCHEDULE

    replay = content.get('event_price_trends')
    binding = ('task_id', 'research_version', 'input_hash', 'cutoff')
    if not isinstance(replay, dict) or any(replay.get(key) != content.get(key) for key in binding):
        return {}
    try:
        calendars = replay_calendar_windows(content)
        task = dict(id=content['task_id'], version=content['research_version'], cutoff=content['cutoff'],
                    intent=content.get('intent'), created_at=replay['created_at'], research_mode=replay['research_mode'])
        for policy in (MAINLAND_SCHEDULE, HKEX_SCHEDULE):
            if policy in replay:
                task[policy] = replay[policy]
        sources = content.get('source_records', ())
        result = {}
        for scope in replay['scopes']:
            if scope['key'] != fingerprint({key: value for key, value in scope.items() if key != 'key'})[:20]:
                continue
            original = set()
            for record in sources:
                if (event := replay['events'].get(record['id'])) is None or not record_matches_price_scope(record, scope):
                    continue
                task['ledger'] = dict(dispatches=[event])
                detached = dict(record, acquisition=dict(record['acquisition'], dispatch_index=0))
                original.update((record['id'], row['code'], row['date'], row['close'], row['table'], row['row'])
                                for row in retained_rows(task, detached, scope, calendars=calendars))
            verified = [row for row in facts if (row['artifact_id'], row['code'], row['period'], row['raw_value'],
                        row['locator'].get('table'), row['locator'].get('row')) in original
                        and row['value'] == float(Decimal(row['raw_value']))]
            result.update({(scope['key'], code): selection['rows']
                           for code, selection in price_trend_rows(scope, verified, calendars, task=task).items()
                           if selection['complete']})
        return result
    except (ContractError, KeyError, TypeError, ValueError, AttributeError):
        return {}


_EVENT_REPLAY_POLICIES = (POLICY, MAINLAND_POLICY, READING_POLICY, 'draft_first_version',
    'official_channels_version', 'official_policy_channels_version', 'official_catalogue_pagination_version',
    'market_calendar_coverage_version', 'draft_source_reader_version', 'market_observation_selection_version',
    'security_declaration_encoding', 'plan_version', 'draft_parallel_study_version', 'official_fed_website_scope_version',
    'mainland_securities_schedule_version', 'hkex_securities_schedule_version',
    'draft_stated_latest_version', 'draft_nav_source_scope_version')


def freeze_event_market_replay(task):
    """Retain the dispatches used to interpret event closes in exported reports."""
    from .evidence import current_original_reference, current_query_reference
    from .market_calendar import CALENDAR_EVENT_FIELDS, retained_calendars
    from .source_catalogue import official_record_label

    if not event_arguments_enabled(task) or not (scopes := market_scopes(task)):
        return None
    price_scopes = [*scopes.values(), *price_trend_scopes(task)]
    calendars = {record['id'] for record, _ in retained_calendars(task)}
    dispatches = task['ledger']['dispatches']
    events = {}
    records = task['source_records']
    for row in records:
        origin = row.get('source'), row.get('operation')
        statement = (origin == ('official', 'release_original') and official_record_label(row, records) == '美联储'
                     and current_original_reference(task, row))
        price = any(record_matches_price_scope(row, scope) for scope in price_scopes)
        if not (statement or row['id'] in calendars or price and current_query_reference(task, row)):
            continue
        download = row.get('download_receipt') if statement else None
        receipt = download or row['acquisition']
        event = dispatches[receipt['dispatch_index']]
        fields = set(CALENDAR_EVENT_FIELDS)
        if statement:
            fields.add('response_original_hash')
        if download:
            fields.update(('download_receipt', 'time'))
        if fields <= event.keys():
            events[row['id']] = {key: event[key] for key in fields}
    if not events:
        return None
    return dict(version=1, task_id=task['id'], research_version=task['version'], input_hash=task['input_hash'],
                cutoff=task['cutoff'], created_at=task['created_at'], research_mode=task['research_mode'],
                policies={key: task[key] for key in _EVENT_REPLAY_POLICIES if key in task}, events=events)


def replay_event_market_calculations(content, facts):
    """Replay narrative prices against the frozen release, calendar and quote receipts."""
    from collections import Counter

    from .draft_analysis import EVENT_MARKET_SPREAD, analyze
    from .draft_sources import observations
    from .market_calendar import CALENDAR_EVENT_FIELDS
    from .official_sources import verified_catalogue

    replay = content.get('event_market_replay')
    bindings = ('task_id', 'research_version', 'input_hash', 'cutoff')
    if (not event_arguments_enabled(content) or not isinstance(replay, dict) or replay.get('version') != 1
            or any(replay.get(key) != content.get(key) for key in bindings)):
        return []
    try:
        task = {key: content[key] for key in ('cutoff', 'input_hash', 'question', 'questions', 'entry', 'intent', 'objects',
                'question_origin', 'subject_scope') if key in content}
        task.update({key: replay['policies'][key] for key in _EVENT_REPLAY_POLICIES if key in replay['policies']})
        task.update(id=content['task_id'], version=content['research_version'], research_mode=replay['research_mode'],
                    created_at=replay['created_at'], source_records=[], ledger={'dispatches': []})
        records = content['source_records']
        counts = Counter(row['id'] for row in records)
        for row in records:
            if counts[row['id']] != 1:
                continue
            if ((row.get('source'), row.get('operation')) == ('official', 'release_catalog')
                    and row.get('parameters', {}).get('channel') == 'fed_fomc'):
                if verified_catalogue(task, row) is not None:
                    task['source_records'].append(row)
                continue
            event = replay['events'].get(row['id'])
            if not isinstance(event, dict):
                continue
            event_fields = set(CALENDAR_EVENT_FIELDS)
            download = row.get('download_receipt')
            if (row.get('source'), row.get('operation')) == ('official', 'release_original'):
                event_fields.add('response_original_hash')
                if download:
                    event_fields.update(('download_receipt', 'time'))
            if set(event) != event_fields or (event['source'], event['operation']) != (row['source'], row['operation']):
                continue
            dispatches = task['ledger']['dispatches']
            if download:
                if event['download_receipt'] != download:
                    continue
                receipt = dict(download, dispatch_index=len(dispatches))
                detached = dict(row, download_receipt=receipt)
                event = dict(event, download_receipt=receipt)
            elif isinstance(row.get('acquisition'), dict):
                detached = dict(row, acquisition=dict(row['acquisition'], dispatch_index=len(dispatches)))
            else:
                continue
            task['source_records'].append(detached)
            dispatches.append(event)
        keys = ('artifact_id', 'source', 'source_operation', 'code', 'field', 'period', 'raw_value', 'value', 'unit',
                'currency', 'period_basis', 'series_basis', 'locator', 'event_trend_keys', 'event_close_window')

        def identity(row):
            return fingerprint({key: row.get(key) for key in keys})

        verified = {identity(row) for row in observations(task) if row['field'] == 'close'}
        accepted = [row for row in facts if row['field'] == 'close' and identity(row) in verified]
        return [row for row in analyze(task, accepted)['results']
                if row.get('comparison_kind') in (*MARKET_PRICE_RETURNS, EVENT_MARKET_SPREAD)]
    except (ContractError, KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
        return []


def parse_close_history(raw, codes, start, end):
    """Read exact prices, retaining row offsets in the official JSON."""
    try:
        payload = json.loads(raw, object_pairs_hook=unique_json_object)
    except (ValueError, UnicodeError) as error:
        raise ContractError('恒生历史行情响应无法解析') from error
    expected = {INDEXES[code][0]: code for code in _codes(codes)}
    if (not isinstance(payload, dict) or type(payload.get('code')) not in (str, int)
            or str(payload['code']) != '0' or not isinstance(payload.get('data'), list)):
        raise ContractError('恒生历史行情未返回有效业务结果')
    series, seen = [], set()
    for table, item in enumerate(payload['data']):
        code = expected.get(item.get('indexCode')) if isinstance(item, dict) else None
        if code in seen or not code or item.get('indexName') != INDEXES[code][1]:
            raise ContractError('恒生历史行情指数身份不匹配')
        seen.add(code)
        history = item.get('valueHistory')
        if not isinstance(history, list) or not history:
            raise ContractError('恒生历史行情缺少实际收盘序列')
        last = ''
        for offset, row in enumerate(history):
            day = row.get('date') if isinstance(row, dict) else None
            value = row.get('close') if isinstance(row, dict) else None
            if (not isinstance(day, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day)
                    or day <= last or not isinstance(value, str) or not re.fullmatch(r'\d{1,9}(?:\.\d{1,8})?', value)
                    or Decimal(value) <= 0):
                raise ContractError('恒生历史行情日期、点位或顺序不符')
            try:
                date.fromisoformat(day)
            except ValueError as error:
                raise ContractError('恒生历史行情交易日期无效') from error
            last = day
            if start <= day <= end:
                series.append(dict(code=code, date=day, close=value, table=table, row=offset))
    return series


def download_snapshot(codes, timeout):
    url = close_history_url(codes)
    request = Request(url, headers={'Accept': 'application/json', 'Accept-Encoding': 'identity'})
    with open_verified_https(request, timeout=timeout, follow_redirects=False) as response:
        if response.headers.get_content_type() != 'application/json':
            raise ContractError('恒生历史行情响应类型不符')
        raw = response.read(MAX_RESPONSE_BYTES+1)
    if not raw or len(raw) > MAX_RESPONSE_BYTES:
        raise ContractError('恒生历史行情响应超出登记长度')
    return dict(url=url, original_text=raw.decode('utf-8'), original_sha256=sha256(raw).hexdigest())


def retained_rows(task, record, scope, *, calendars=None):
    from .evidence import current_query_reference
    from .mainland_schedule import possible_session_day

    if not scope or not current_query_reference(task, record):
        return []
    if scope.get('latest_close') and (record['source'] != 'official'
                                     or scope['question_id'] not in record.get('question_ids', ())):
        return []
    if scope.get('hk_close_window') or scope.get('hk_listed_trend'):
        from .hkex_quotes import window_sessions
        from .market_calendar import hk_close_available_at_cutoff, retained_calendars

        if scope.get('hk_close_window') and scope['question_id'] not in record.get('question_ids', ()):
            return []
        if calendars is None:
            calendars = retained_calendars(task)
        sessions = window_sessions(task, scope['codes'][0], date.fromisoformat(scope['start']),
                                   date.fromisoformat(scope['end']), calendars, limit=scope.get('sessions', 0))
        dates = None if sessions is None else {day.isoformat() for day in sessions}
        return [cell for cell in _price_snapshot_rows(record, scope)
                if hk_close_available_at_cutoff(task, cell['date']) and (dates is None or cell['date'] in dates)]
    if scope.get('dated_close'):
        from .market_calendar import hk_close_available_at_cutoff, retained_calendars, verified_session_window

        day = date.fromisoformat(scope['start'])
        sessions = verified_session_window(scope['codes'][0], day, day, retained_calendars(task))
        if (not hk_close_available_at_cutoff(task, scope['start']) or sessions == ()
                or record['source'] == 'ifind' and sessions != (day,)):
            return []
    rows = _price_snapshot_rows(record, scope)
    stock_codes = scope.get('stock_codes', ())
    if not stock_codes:
        return rows
    endpoints = None
    if scope.get('session_day'):
        from .market_calendar import retained_calendars

        calendars = retained_calendars(task)
        endpoints = {code: _event_endpoints(scope, code, calendars, task=task) or () for code in stock_codes}
    return [row for row in rows if row['code'] not in stock_codes
            or (possible_session_day(task, date.fromisoformat(row['date']))
                and (endpoints is None or row['date'] in endpoints[row['code']]))]


def _price_snapshot_rows(record, scope):
    from .hkex_quotes import OPERATION as HKEX_CLOSE, validated_snapshot as validated_hkex
    from .mainland_quotes import STOCK_DAILY, parse_daily_snapshot, verified_quote_rows

    try:
        parameters, snapshot = record['parameters'], record['snapshot']
        if (record['source'], record.get('operation')) == ('official', HKEX_CLOSE):
            return validated_hkex(snapshot, parameters) if record_matches_price_scope(record, scope) else []
        if record['source'] == 'ifind':
            if parameters != ifind_parameters(scope) or str(snapshot.get('errorcode')) != '0':
                return []
            result = []
            currency = scope.get('currency')
            stock_codes = scope.get('stock_codes', ())
            stock_currency_valid = not stock_codes or _ifind_response_currency(snapshot.get('inputParams'), 'CNY')
            window = bool(scope.get('hk_close_window') or scope.get('hk_listed_trend'))
            if currency and not _ifind_response_currency(snapshot.get('inputParams'), currency, nested=window):
                return []
            for index, table in enumerate(snapshot.get('tables', [])):
                code = table.get('thscode')
                if currency:
                    code = hk_listed_code(code)
                    if scope.get('dated_close') and not any(
                        isinstance(meta, dict) and any(key.casefold() in ('currency', 'quotecurrency') and value
                            for key, value in meta.items()) for meta in (table, snapshot.get('inputParams'))):
                        continue
                    if not _ifind_response_currency(table, currency, nested=window):
                        continue
                if code in stock_codes and (not stock_currency_valid or not _ifind_response_currency(table, 'CNY')):
                    continue
                days, prices = table.get('time'), table.get('table', {}).get('close')
                if (code not in scope['codes'] or not isinstance(days, list) or not isinstance(prices, list)
                        or len(days) != len(prices)):
                    continue
                for offset, (day, price) in enumerate(zip(days, prices, strict=True)):
                    if (isinstance(day, str) and scope['start'] <= day <= scope['end']
                            and date.fromisoformat(day).isoformat() == day and type(price) in (int, float, str)
                            and re.fullmatch(r'\d{1,9}(?:\.\d{1,8})?', str(price)) and Decimal(str(price)) > 0):
                        cell = dict(code=code, date=day, close=str(price), table=index, row=offset)
                        result.append(dict(cell, currency=currency) if currency else cell)
            if scope.get('dated_close') or window:
                from collections import Counter

                counts = Counter((cell['code'], cell['date']) for cell in result)
                return [cell for cell in result if counts[cell['code'], cell['date']] == 1]
            return result
        if record.get('operation') == MAINLAND_OPERATION:
            if parameters not in [mainland_parameters(scope, code) for code in scope['codes'] if code in MAINLAND_INDEXES]:
                return []
            return validated_mainland_history(snapshot, parameters)
        if (record['source'], record.get('operation')) == ('official', STOCK_DAILY):
            if not record_matches_price_scope(record, scope):
                return []
            code = parameters['ts_code']
            rows = verified_quote_rows(record, STOCK_DAILY, code, parse_daily_snapshot)
            return [dict(code=code, date=row['day'], close=row['close'], table=0, row=row['row'])
                    for row in rows if scope['start'] <= row['day'] <= scope['end'] and Decimal(row['turnover']) > 0]
        from .etf_trading import DAILY, _validated_rows

        if (record['source'], record.get('operation')) == ('official', DAILY):
            code = parameters.get('ts_code')
            if code not in event_etf_codes(scope) or parameters != {'ts_code': code}:
                return []
            return [dict(code=code, date=row['day'], close=row['close'], table=0, row=row['row'])
                    for row in _validated_rows(record, DAILY, code) if scope['start'] <= row['day'] <= scope['end']]
        if parameters != request_parameters(scope) or record.get('operation') != OPERATION:
            return []
        raw = snapshot['original_text'].encode('utf-8')
        if (len(raw) > MAX_RESPONSE_BYTES or sha256(raw).hexdigest() != snapshot['original_sha256']
                or snapshot['url'] != close_history_url(parameters['codes'])):
            return []
        return parse_close_history(raw, **parameters)
    except (ContractError, KeyError, AttributeError, TypeError, ValueError):
        return []


def frozen_hk_close_refs(content, facts):
    """Verify linked Hong Kong closes against the frozen request and its original cell."""
    from collections import Counter

    from .hkex_quotes import OPERATION as HKEX_CLOSE, close_windows, latest_close_scopes, window_sessions
    from .market_calendar import (hk_close_available_at_cutoff, hk_dated_close_scope, replay_calendar_windows,
                                  retained_calendars)

    rows = [row for row in facts if row.get('hk_dated_close') is True
            or row.get('hk_close_window') is True or row.get('source_operation') == HKEX_CLOSE]
    if not rows:
        return set()
    dated = hk_dated_close_scope(content)
    scopes = [dated] if dated else close_windows(content)
    scopes.extend(latest_close_scopes(content, for_report=True))
    if not scopes:
        return set()
    calendars = (retained_calendars(content) if 'ledger' in content else replay_calendar_windows(content))
    windows = []
    for scope in scopes:
        if scope.get('hk_close_window'):
            sessions = window_sessions(content, scope['codes'][0], date.fromisoformat(scope['start']),
                                       date.fromisoformat(scope['end']), calendars)
            days = None if sessions is None else {day.isoformat() for day in sessions}
        else:
            days = {scope['start']} if hk_close_available_at_cutoff(content, scope['start']) else set()
        windows.append((scope, days))
    records = content.get('source_records', [])
    counts = Counter(record['id'] for record in records)
    facts_per_id = Counter(row['id'] for row in facts)
    facts_by_record = {}
    for row in rows:
        facts_by_record.setdefault(row['artifact_id'], []).append(row)
    verified = set()
    for record in records:
        ref = record['id']
        source, operation = record.get('source'), record.get('operation')
        if (ref not in facts_by_record or (source, operation) not in (('ifind', 'cmd_history_quotation'), ('official', HKEX_CLOSE))
                or counts[ref] != 1 or record.get('task_id') != content['task_id']
                or record.get('research_version') != content['research_version'] or record.get('retained_from_version')):
            continue
        receipt = record.get('acquisition') or {}
        snapshot_hash = fingerprint(record['snapshot'])
        if (record.get('hash') != snapshot_hash or record.get('snapshot_hash', snapshot_hash) != snapshot_hash
                or receipt.get('snapshot_hash') != snapshot_hash or receipt.get('task_id') != content['task_id']
                or receipt.get('research_version') != content['research_version']
                or record.get('request_hash') != receipt.get('request_hash')
                or receipt.get('request_hash') != fingerprint({k:record[k] for k in ('source', 'operation', 'parameters')})):
            continue
        for scope, dates in windows:
            if ((scope.get('latest_close') and source != 'official')
                    or (scope.get('question_id') and scope['question_id'] not in record.get('question_ids', ()))
                    or not record_matches_price_scope(record, scope)):
                continue
            currency = scope['currency']
            unit, parameter = HK_CURRENCIES[currency]
            for cell in _price_snapshot_rows(record, scope):
                if ((dates is not None and cell['date'] not in dates)
                        or not hk_close_available_at_cutoff(content, cell['date']) or currency != cell['currency']):
                    continue
                locator = dict(table=cell['table'], row=cell['row'], field='close')
                unit_ref = dict(artifact_id=ref, snapshot_hash=snapshot_hash)
                if source == 'official':
                    unit_ref.update(kind='literal_source', locator=dict(locator, field='currency'))
                else:
                    unit_ref.update(kind='registered_field', family='price', currency_parameter=parameter,
                                    locator=dict(parameter='functionpara.Currency'))
                for row in facts_by_record[ref]:
                    if (facts_per_id[row['id']] == 1 and row.get('source') == source
                            and row.get('source_operation') == operation and row.get('code') == cell['code']
                            and row.get('field') == 'close' and row.get('period') == cell['date']
                            and row.get('currency') == ('RMB' if currency == 'CNY' else currency) and row.get('unit') == unit
                            and row.get('unit_reference') == unit_ref and row.get('locator') == locator
                            and row.get('raw_value') == cell['close'] and row.get('value') == float(cell['close'])):
                        verified.add(row['id'])
    return verified


def _ifind_response_currency(metadata, currency, *, nested=False):
    if not isinstance(metadata, dict):
        return True
    aliases = {'HKD': ('HKD', 'GHB', '港元', '港币'), 'CNY': ('CNY', 'RMB', '人民币', '人民币元')}
    options = [metadata]
    if nested:
        options.extend(value for key, value in metadata.items()
                       if key.casefold() == 'functionpara' and isinstance(value, dict))
    return all(isinstance(value, str) and value.upper() in aliases[currency] for option in options
               for key, value in option.items()
               if key.casefold() in ('currency', 'quotecurrency') and value is not None and value != '')


def frozen_hong_kong_returns(content, event_day, facts):
    """Verify old report returns from same-task official closes and an exact event day."""
    from collections import Counter
    from .draft_analysis import execute

    records = [row for row in content.get('source_records', [])
               if row.get('source') == 'official' and row.get('operation') == OPERATION
               and row.get('task_id') == content['task_id'] and row.get('research_version') == content['research_version']
               and not row.get('retained_from_version')]
    if len(records) != 1:
        return {}
    record, = records
    parameters, snapshot = record['parameters'], record['snapshot']
    try:
        raw = snapshot['original_text'].encode('utf-8')
        if (len(raw) > MAX_RESPONSE_BYTES or sha256(raw).hexdigest() != snapshot['original_sha256']
                or snapshot['url'] != close_history_url(parameters['codes'])
                or fingerprint(snapshot) != record.get('snapshot_hash', record.get('hash'))):
            return {}
        original = {(row['code'], row['date']): Decimal(row['close']) for row in parse_close_history(raw, **parameters)}
        days = ((event_day - timedelta(days=1)).isoformat(), event_day.isoformat())
        labels = {key: value[2] for key, value in INDEXES.items()}
        items = [item for item in content['draft']['calculations'] if item.get('comparison_kind') == 'event_close_return'
                 and item.get('code') in labels]
        counts = Counter(item['code'] for item in items)
        verified = {}
        for item in items:
            code = item['code']
            if (counts[code] != 1 or item.get('financial_approval') is not False
                    or (item.get('window_start'), item.get('window_end')) != days):
                continue
            rows = [facts.get(ref) for ref in item['data_refs']]
            if len(rows) != 2 or any(not row or row.get('artifact_id') != record['id'] or row.get('code') != code
                    or row.get('period') != day or row.get('field') != 'close' or (code, day) not in original
                    or Decimal(str(row.get('raw_value'))) != original[code, day] for row, day in zip(rows, days)):
                continue
            inputs = dict(a=rows[0]['raw_value'], b=rows[1]['raw_value'])
            replay = execute('raw_change_v1', inputs)
            if (item['method'] == 'raw_change_v1' and item['inputs'] == inputs and item['unit'] == '%'
                    and all(item.get(key) == replay[key] for key in ('display', 'value', 'exact'))):
                verified[item['id']] = dict(item, rows=rows)
        return verified
    except (KeyError, TypeError, ValueError, ArithmeticError, ContractError):
        return {}


def _surrounding_sessions(days, anchor):
    before = next((day for day in reversed(days) if day < anchor), None)
    after = next((day for day in days if day >= anchor), None)
    return (before.isoformat(), after.isoformat()) if before and after else None


def _published_event_days(task, market, start, end):
    if not (task and event_reading_enabled(task) and task[READING_POLICY] >= PUBLISHED_EVENT_SESSIONS_VERSION):
        return None
    from .draft_sources import fed_website_only, validate_stated_source
    from .market_calendar import MARKETS

    if fed_website_only(task):
        return None
    try:
        validate_stated_source(task, 'official')
    except ContractError:
        return None
    if market == MARKETS['HK']:
        from .hkex_schedule import scheduled_sessions
    elif market in (MARKETS['SH'], MARKETS['SZ']):
        from .mainland_schedule import scheduled_sessions
    else:
        return None
    return scheduled_sessions(task, start, end)


def _event_session_window(scope, code, calendars, *, task=None):
    """Resolve the pair from an independent calendar, then a published schedule."""
    from .market_calendar import MARKETS, calendar_market, verified_session_window

    anchor = date.fromisoformat(scope['session_day'])
    start, end = (date.fromisoformat(scope[key]) for key in ('start', 'end'))
    market = (calendar_market(code) if scope.get('currency') or scope.get('verify_hk_index_calendar') else
              MARKETS.get(code.rsplit('.', 1)[-1]))
    windows = [(record, response) for record, response in calendars if record['parameters']['marketcode'] == market]
    if any(record['parameters']['startdate'] <= scope['start'] and record['parameters']['enddate'] >= scope['end']
           for record, _ in windows):
        days = verified_session_window(code, start, end, windows)
        return (_surrounding_sessions(days, anchor) if days is not None else None), False
    days = _published_event_days(task, market, start, end)
    if days is not None:
        if pair := _surrounding_sessions(days, anchor):
            for record, response in windows:
                left, right = record['parameters']['startdate'], record['parameters']['enddate']
                if (tuple(day for day in response['dates'] if pair[0] <= day <= pair[1])
                        != tuple(day for day in pair if left <= day <= right)):
                    return None, False
        return pair, bool(pair)
    if task and code in scope.get('stock_codes', ()):
        from .mainland_schedule import latest_possible_session, possible_session_day

        before = latest_possible_session(task, start, anchor - timedelta(days=1))
        candidates = (anchor + timedelta(days=offset) for offset in range((end - anchor).days + 1))
        after = next((day for day in candidates if possible_session_day(task, day)), None)
        if not before or not after:
            return None, False
        proposed = (before.isoformat(), after.isoformat())
    else:
        proposed = ((anchor - timedelta(days=1)).isoformat(), anchor.isoformat())
    if any(record['parameters']['startdate'] <= day <= record['parameters']['enddate'] and day not in response['dates']
           for record, response in windows for day in proposed):
        return None, False
    return proposed, False


def _event_endpoints(scope, code, calendars, *, task=None):
    return _event_session_window(scope, code, calendars, task=task)[0]


def event_schedule_proof(task, scope, code, before, after, calendars):
    """Cite the dated schedule used for a verified return during a closure."""
    if (not event_reading_enabled(task) or task[READING_POLICY] < PUBLISHED_EVENT_SESSIONS_VERSION
            or date.fromisoformat(after) - date.fromisoformat(before) <= timedelta(days=1)):
        return None
    from .market_calendar import published_schedule_notices

    pair, published = _event_session_window(scope, code, calendars, task=task)
    if published and pair == (before, after) and (notices := published_schedule_notices(code, before, after)):
        return dict(kind='published_exchange_schedule', notices=notices, source_refs=[])
    return None


def matched_sessions(scope, rows, *, task=None, calendars=None):
    """Keep matching observed sessions, without estimating missing prices."""
    if not scope:
        return {}
    from .hkex_quotes import OPERATION as HKEX_CLOSE

    check = task is not None and verified_event_sessions_enabled(task)
    expected = {}
    if check:
        if calendars is None:
            from .market_calendar import retained_calendars

            calendars = retained_calendars(task)
        expected = {code: _event_endpoints(scope, code, calendars, task=task) for code in scope['codes']}
    sources = {}
    for row in rows:
        if (row.get('code') not in scope['codes'] or row.get('field') != 'close'
                or row.get('event_trend_keys') and not row.get('event_close_window')
                or row.get('unit') != event_close_unit(row['code'], scope.get('currency'), scope=scope)
                or row.get('source') not in ('ifind', 'official') or not scope['start'] <= row['period'] <= scope['end']
                or row.get('value') is None or row['value'] <= 0):
            continue
        basis = (row['series_basis'] if scope.get('currency') and row.get('source_operation') == HKEX_CLOSE
                 else row['artifact_id'])
        sessions = sources.setdefault((row['code'], row['source'], basis), {})
        existing = sessions.setdefault(row['period'], row)
        if existing and existing['value'] != row['value']:
            sessions[row['period']] = None
    options = {}
    for (code, source, _), days in sources.items():
        if check:
            endpoints = expected[code]
            if not endpoints:
                continue
            before, after = endpoints
        else:
            if not all(days.values()):
                continue
            before = max((day for day in days if day < scope['session_day']), default='')
            after = min((day for day in days if day >= scope['session_day']), default='')
        if days.get(before) and days.get(after):
            options.setdefault((code, source), []).append((before, after, days))
    def unique_pair(code, source):
        variants = options.get((code, source), [])
        if len({(a, b, days[a]['raw_value'], days[b]['raw_value']) for a, b, days in variants}) == 1:
            return variants[0]
        return None

    if all(code.endswith(('.SH', '.SZ')) for code in scope['codes']):
        # Different target indexes may have different exchange publishers.
        # A comparison still requires matching local dates in the readout.
        result = {}
        for code in scope['codes']:
            pairs = [pair for source in ('ifind', 'official') if (pair := unique_pair(code, source))]
            if pairs:
                # Recover a nearer session if one publisher missed a row.
                result[code] = max(pairs, key=lambda pair: (-date.fromisoformat(pair[1]).toordinal(), pair[0]))
        return result
    chosen = {}
    for source in ('ifind', 'official'):
        matches = {}
        for code in scope['codes']:
            if pair := unique_pair(code, source):
                matches[code] = pair
        if len(matches) == len(scope['codes']) and len({(a, b) for a, b, _ in matches.values()}) == 1:
            return matches
        if len(matches) > len(chosen):
            chosen = matches
    # In a partially covered request, keep the target readout. A benchmark
    # with different endpoints can remain in the evidence without a spread.
    return chosen
