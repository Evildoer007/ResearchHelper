"""Plan and check investable hypotheses without another model call."""
import re
from difflib import SequenceMatcher

POLICY = 'opportunity_review_version'
_REQUEST = re.compile(r'投资(?:机会|价值|逻辑|策略|判断)|策略逻辑|交易机会|获利|盈利机会|收益来源|行情判断|后市|值得(?:投资|买入)|能否跑赢')
_COUNT = re.compile(r'(?<!\d)([1-6一二两三四五六])\s*[条个种]\s*(?:相互)?(?:独立的?)?(?:投资|策略|交易|获利|逻辑)')
_COUNTS = dict(zip('一二两三四五六', (1, 2, 2, 3, 4, 5, 6)))

# Methods contribute competing explanations, never company facts or price targets.
_DRIVERS = {
    'industry.bank': ('贷款和存款重定价如何改变净息差', '信用成本上行或资本补充能否抵消利差改善'),
    'industry.broker': ('成交额、佣金率如何传到经常性收益', '自营公允价值变动是否掩盖主业变化'),
    'industry.consumer': ('终端动销和回款能否印证收入改善', '渠道补库、促销或收付款错位能否解释表观增长'),
    'industry.drug': ('获批后支付准入和放量能否上调现金流预期', '授权首付款和里程碑收入能否持续'),
    'industry.chip': ('去库存后订单、利用率能否改善单位成本', '价格下行、扩产折旧或提前备货能否抵消改善'),
    'ETF': ('标的指数的驱动能否由基金持仓承接', '溢价回落、汇率、跟踪偏离能否抵消收益'),
    '跨市场': ('事件通过利率、汇率或订单传给哪一端', '是否存在时区错配或共同因子，哪一端可能已经定价'),
    '行业': ('价格、销量与成本变化向产业链哪一环转移利润', '样本集中度和扩产能否改变利润分配'),
    '宏观': ('数据偏离预期后，贴现率或盈利路径如何变化', '基数和修订能否解释意外，政策是否已经定价'),
    '事件': ('新增事实相对事前信息改变了什么', '披露时间和其他同期事件是否允许区分影响'),
    '个股': ('现金兑现或盈利变化如何影响估值', '一次性损益、基数或市场整体波动能否解释差异'),
    '指数': ('权重板块和盈利预期是否支持重估', '少数权重拉动与广泛改善能否区分'),
}


def requested(task):
    if task.get(POLICY) != 1 or task.get('intent') not in ('综合研究', '发现投资机会', '比较对象', '验证观点'):
        return False
    from .research_methods import _NEGATED_REQUEST
    from .subject_scope import scope_question

    text = _NEGATED_REQUEST.sub(' ', scope_question(task))
    return bool(_REQUEST.search(text) or task.get('intent') == '发现投资机会')


def opportunity_plan(task):
    """Make the active method and a concrete disconfirming test available to both hosts."""
    if not requested(task):
        return None
    from .research_methods import method_guidance
    from .subject_scope import scope_question

    text = scope_question(task)
    methods = method_guidance(task)
    subject = task.get('entry')
    if methods:
        family = methods[0]['id'].partition('.')[0]
        subject = {'stock': '个股', 'etf': 'ETF', 'industry': '行业', 'cross': '跨市场', 'macro': '宏观',
                   'index': '指数', 'event': '事件'}.get(family, subject)
    lenses = [ref['id'] for ref in methods if ref['id'] in _DRIVERS]
    if not lenses:
        lenses = [subject] if subject in _DRIVERS else []
    count = _COUNT.search(text)
    return dict(
        preferred_count=int(_COUNTS.get(count[1], count[1])) if count else None,
        tests=[dict(driver=_DRIVERS[key][0], rival=_DRIVERS[key][1]) for key in lenses],
        priority_inputs=[dict(method=row['id'], inputs=row['evidence'][:3]) for row in reversed(methods)],
        evidence=['优先核对能改变判断的经营或事件事实及可比基期', '核对价格反应。相对判断另需同期基准',
                  '优先补能证伪主因的缺项；无一致预期或估值证据时，将市场定价写成假设'],
        rule='按不同获利来源组织。相同驱动的多个数据合写。数量服从证据，不为凑数另造论点。')


def evidence_tests(task, facts, calculations):
    """Pair registered changes by issuer and both fiscal dates. Never infer price causality."""
    if not requested(task):
        return []
    from .tinyshare_sources import analysis_field

    groups = {}
    index = {fact['id']: fact for fact in facts}
    roles = {'ths_ncf_from_oa_stock': 'cash', 'ths_np_atoopc_stock': 'profit',
             'sse_common_profit': 'common', 'sse_adjusted_profit': 'adjusted',
             'ths_revenue_stock': 'sales', 'ths_operating_cost_stock': 'cost'}
    for row in calculations:
        refs = row.get('data_refs', ())
        if (row.get('method') != 'raw_change_v1' or row.get('conditional_equal_scale')
                or row.get('unit') != '%' or len(refs) != 2 or not all(ref in index for ref in refs)):
            continue
        left, right = [index[ref] for ref in refs]
        role = roles.get(analysis_field(left))
        if (not role or analysis_field(left) != analysis_field(right)
                or any(left.get(k) != right.get(k) for k in ('code', 'unit', 'series_basis', 'currency'))
                or not left.get('code') or not left.get('period') or not right.get('period')):
            continue
        key = (left['code'], left['period'], right['period'], left.get('currency'), left.get('artifact_id'),
               right.get('artifact_id'))
        groups.setdefault(key, {}).setdefault(role, []).append(row)
    pairs = [('cash', 'profit', '回款节奏与盈利的差异是否来自营运资本占用'),
             ('cash', 'common', '现金回收是否跟上盈利，经营现金流与普通股股东净利润口径不同，不计算覆盖率'),
             ('common', 'adjusted', '剔除非经常项目后盈利变化是否持续，不将两数之差直接认定为非经常损益'),
             ('sales', 'cost', '收入与成本增速差是否支持毛利率变化，不能据此拆分销量与单价')]
    result = []
    for (code, start, end, *_), series in groups.items():
        for a, b, question in pairs:
            if len(series.get(a, ())) != 1 or len(series.get(b, ())) != 1:
                continue
            first, second = series[a][0], series[b][0]
            x, y = first['value'], second['value']
            if x is None or y is None:
                continue
            relation = '方向相反' if x * y < 0 else '前者增速较快' if x > y else '前者增速较慢' if x < y else '增速相同'
            result.append(dict(code=code, periods=[start, end], calculation_refs=[first['id'], second['id']],
                               relation=relation, question=question))
    return result


def priced_study_scope(task, finance=None):
    """Identify a closed financial comparison with a specified price window before fetching."""
    if (not requested(task) or task.get('research_mode') != 'current' or task.get('materials')
            or task.get('update_from') or task.get('parent') or len(task.get('questions', ())) != 1):
        return None
    from .evidence import declared_security_codes
    from .financial_sources import stated_financial_input_scope
    from .mainland_quotes import close_windows
    from .subject_scope import scope_question

    text = scope_question(task)
    if re.search(r'公告|政策|同业|同行|相对|跑赢|基准|跨市场|大盘|最新|最近|市盈|市净|估值水平|股息|分红|成交|复权收益|行业数据|订单|产销|汇率|(?i:\bpe\b|\bpb\b)', text):
        return None
    if finance is None:
        finance = stated_financial_input_scope(task)
    windows = close_windows(task)
    if not finance or len(windows) != 1 or len(declared_security_codes(task)) != 1:
        return None
    window, = windows
    if window['start'] == window['end'] or len({cell[2] for cell in finance['cells']}) < 2:
        return None
    return finance, window


def priced_study_ready(task, facts):
    """Skip paid planning only after all required facts and price endpoints are present."""
    from .draft_sources import _financial_cell_address

    scope = priced_study_scope(task)
    if scope is None:
        return False
    finance, window = scope
    sources = {row['id']: row for row in task['source_records']}
    observed = {_financial_cell_address(task, fact, sources.get(fact['artifact_id']), include_alternatives=True)
                for fact in facts if fact.get('value') is not None}
    if not finance['cells'] <= observed:
        return False
    by_day = {}
    for row in facts:
        if (row.get('code') == window['code'] and row.get('mainland_close_window')
                and row.get('field') == 'close' and row.get('value') is not None
                and window['start'] <= row['period'] <= window['end']):
            by_day.setdefault(row['period'], set()).add(row['value'])
    return (window['start'] in by_day and window['end'] in by_day
            and all(len(values) == 1 for values in by_day.values()))


def _compact(text):
    return re.sub(r'[\W\d_]', '', text.casefold())


def _similar(a, b):
    return bool(a and b and (a == b or min(len(a), len(b)) >= 12 and
                SequenceMatcher(None, a[:480], b[:480], autojunk=False).ratio() >= .9))


def assess(task, draft):
    """Check each claim against this version's retained evidence. No investment verdict."""
    if not requested(task):
        return None
    ids = {row['id'] for row in draft['facts'] if row.get('value') is not None}
    inputs = {row['id']: set(row.get('data_refs', ())) for row in draft['calculations']}
    originals = {row['id'] for row in task.get('source_records', ()) if row.get('operation') != 'get_limit_policy'}
    checks, seen = [], []
    for index, logic in enumerate(draft['logics'], 1):
        refs = set(logic.get('data_refs', ()))
        for ref in logic.get('calculation_refs', ()):
            refs.update(inputs.get(ref, ()))
        anchors = (refs & ids) - set(logic.get('off_scope_data_refs', ()))
        argument = logic.get('argument') or {}
        body = logic.get('analysis', '')
        reasoning = argument.get('reasoning') or body
        premise = argument.get('condition') or body
        payoff = logic.get('implication', '')
        risk = logic.get('risk', '')
        findings = []
        if not anchors and not originals.intersection(logic.get('source_refs', ())):
            findings.append('补充能支持该判断的原始观察或公告。')
        if logic.get('reference_notes') or logic.get('off_scope_data_refs'):
            findings.append('复查证据与该论点的主体、时点及口径。')
        if not re.search('定价|反映|预期|计入|低估|高估|折价|溢价|消化|隐含|估值|重估', body + payoff):
            findings.append('解释现价可能反映了什么，以及判断与其差异。')
        if not re.search('若|如果|随[着后]|一旦|当|待|取决于|前提|确认|触发|直至|只有|兑现', premise + payoff):
            findings.append('明确可观察的催化或参与条件。')
        if (not re.search('股价|价格|上涨|下跌|上行|下行|跑赢|超额|收益|回报|获利|修复|重估|价差|反弹|重定价|走强|回升|回落', reasoning + payoff)
                or len(_compact(reasoning)) < 12 or _similar(_compact(reasoning), _compact(argument.get('evidence', '')))):
            findings.append('说明新信息通过什么机制改变价格或相对回报。')
        if len(_compact(risk)) < 8 or risk.strip() in ('市场波动风险', '注意风险', '投资有风险'):
            findings.append('给出能够推翻判断的具体观察。')
        driver = _compact(reasoning)
        for number, other, prior in seen:
            if _similar(driver, other) and (anchors == prior or len(driver) >= 30):
                findings.append(f'与第{number}条驱动高度相似，复查是否存在独立收益来源。')
                break
        seen.append((index, driver, anchors))
        checks.append(dict(ordinal=index, data_refs=sorted(anchors), issues=findings))
    return dict(version=1, logics=checks, extra_model_calls=0)
