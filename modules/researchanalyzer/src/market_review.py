"""Reproduce a bounded price/turnover study, independently of the displayed status.

This receipt covers observations, calculations, and the conditions in a saved
answer. It never validates a future outcome or approves an investment action.
"""
from decimal import Decimal
from fractions import Fraction
import re

from .contracts import fingerprint
from .draft_analysis import (ACTIVITY_SESSIONS, PRICE_MOMENTUM, PRICE_OCCUPANCY, PRICE_PERSISTENCE,
                             REFERENCE_SESSIONS, STOCK_ACTIVITY, analyze)
from .market_calendar import (coded_market_review, conversational_market_review,
                              daily_quote_review, market_question_body, market_study_enabled, plain_market_target,
                              resolved_market_label, stock_activity_scope, stock_range_scope)


# Only an explicit observational or conditional question can be closed by this
# method. Other requests still receive the available research and its charts.
_REVIEW_TERMS = re.compile(
    r'请问|请|帮我|给我|我想|看看|看一下|看下|研究|分析|判断|说明|解读|一下|'
    r'最近|近期|近来|这段时间|后续|后市|行情|走势|股价|表现|量价关系|量价|'
    r'成交额|成交金额|成交量|成交支撑|成交配合|放量|缩量|支撑|压力位|阻力|'
    r'有什么|有没有|是否有|怎么样|怎么看|如何|投资机会|交易机会|机会|风险|'
    r'失效条件|成立条件|关注条件|策略逻辑|生成报告|形成报告|'
    r'的|和|与|以及|及|并|[，。、？；！,;?!\s]')


def _covers_question(task, window, logics):
    from .event_market import _TRAILING_TREND
    from .publication_content import requested_strategy_count, without_trailing_strategy_count
    from .stock_names import market_lookup, market_subject

    question, = task['questions']
    if (not question.get('required') or question.get('dependencies') or question.get('evidence_needs')
            or question.get('method_needs') or task.get('data_need_specs') or task.get('calculation_specs')
            or task.get('requested_theses') or task.get('materials') or task.get('pending_materials')
            or task.get('intent') != '综合研究' or window.get('benchmarks')):
        return False
    text = question['question']
    count = requested_strategy_count(text)
    if count and len(logics) != count:
        return False
    if conversational_market_review(task):
        text = market_question_body(text, task=task)
    text = without_trailing_strategy_count(text)
    target = plain_market_target(task) if coded_market_review(task) else None
    if subject := market_subject(task):
        if market_lookup(task, subject)['code'] != window['code']:
            return False
        if target == subject.get('literal', subject['name']):
            return True
        text = re.sub(r'(?:A股\s*)?' + re.escape(subject['name']), '', text, count=1)
    else:
        code = window['code']
        # The reply itself must supply the code. Do not use an earlier answer
        # or a different task's candidate list as proof of a company name.
        if code not in text:
            return False
        if target == code:
            return True
        if label := resolved_market_label(task, code):
            text = text.replace(label, code, 1)
        text = re.sub(r'(?:A股\s*)?' + re.escape(code), '', text, count=1)
    rest = _TRAILING_TREND.sub('', text, count=1)
    return not _REVIEW_TERMS.sub('', rest)


def _daily_panel(review, window, facts):
    fields = {f['field']: f for f in review['fields']}
    if set(fields) != {'close', *window['liquidity']} or not fields['close']['unit_known']:
        return None
    start, end, _ = window['interval']
    if any(not f['expected'] or f['expected'] != f['observed'] or not f['consistent_basis']
           or f['missing_dates'] or f['conflict_dates'] or f['start'] != start.isoformat()
           or f['end'] != end.isoformat() for f in fields.values()):
        return None
    by_id = {r['id']: r for r in facts}
    refs = [ref for f in fields.values() for ref in f['data_refs']]
    if len(refs) != len(facts) or len(set(refs)) != len(refs) or by_id.keys() != set(refs):
        return None
    if len({(r['artifact_id'], r['locator']['table'], r['series_basis']) for r in facts}) != 1:
        return None
    panel = {key: sorted((by_id[i] for i in f['data_refs']), key=lambda r: r['period'])
             for key, f in fields.items()}
    days = [row['period'] for row in panel['close']]
    expected = ('港元', 'HKD') if window['code'].endswith('.HK') else ('元', 'RMB')
    if (len(days) < 2 * ACTIVITY_SESSIONS or days[-1] != end.isoformat()
            or any([r['period'] for r in rows] != days or len({r['unit'] for r in rows}) != 1
                   for rows in panel.values())
            or any((r['unit'], r.get('currency')) != expected for r in panel['close'])):
        return None
    return panel


def _values(rows):
    return [Fraction(Decimal(str(row['raw_value']))) for row in rows]


def _matches_change(calc, rows, expected):
    # Fractions derived directly from cells catch wrong bases and switched
    # periods even if the renderer and the original calculation agree.
    actual = Fraction(Decimal(calc['exact']))
    return (calc['data_refs'] == [r['id'] for r in rows]
            and abs(actual - expected) <= max(abs(expected), 1) / 10**30)


def _recheck_signals(panel, logics, results):
    cited = {ref for logic in logics for ref in logic['calculation_refs']}
    calculations = [c for c in results if c['id'] in cited]
    if len(calculations) != len(cited) or any(c['financial_approval'] or c['conditional_equal_scale']
                                                for c in calculations):
        return None
    kind = PRICE_MOMENTUM if set(panel) == {'close'} else STOCK_ACTIVITY
    activity = [c for c in calculations if c.get('comparison_kind') == kind]
    components = {c['component']: c for c in activity}
    if set(components) != set(panel) or len(activity) != len(panel):
        return None
    n = ACTIVITY_SESSIONS
    closes = panel['close']
    price = [c for c in calculations if c['method'] in (PRICE_PERSISTENCE, PRICE_OCCUPANCY)]
    period = [c for c in calculations if not c.get('comparison_kind') and c['method'] == 'raw_change_v1']
    if len(period) > 1 or len(calculations) != len(activity) + len(price) + len(period):
        return None
    if period:
        bounds = [closes[0], closes[-1]]
        first, last = _values(bounds)
        if first <= 0 or not _matches_change(period[0], bounds, 100 * (last / first - 1)):
            return None
    endpoints = [closes[-n-1], closes[-1]]
    start, end = _values(endpoints)
    if start <= 0 or not _matches_change(components['close'], endpoints, 100 * (end / start - 1)):
        return None
    for key in panel.keys() - {'close'}:
        rows = panel[key][-(REFERENCE_SESSIONS + n):]
        raw = _values(rows)
        if min(raw) <= 0:
            return None
        change = (sum(raw[-n:]) / n) / (sum(raw[:-n]) / (len(raw)-n)) - 1
        if not _matches_change(components[key], rows, 100 * change):
            return None

    if not price:
        if len(logics) != 1:
            return None
        return 'momentum' if kind == PRICE_MOMENTUM else 'activity'
    if len(price) != 1 or len(closes) < 2 * REFERENCE_SESSIONS:
        return None
    evidence = price[0]
    history = closes[-2 * REFERENCE_SESSIONS:]
    values = _values(history)
    basis = values[:REFERENCE_SESSIONS]
    low, high = min(basis), max(basis)
    position = ['below' if p < low else 'above' if p > high else 'inside' for p in values[REFERENCE_SESSIONS:]]
    side = position[-1]
    if (high <= low or position[-n:] != [side] * n or position.count(side) <= REFERENCE_SESSIONS // 2
            or position.count(side) != evidence['value'] or evidence['component'] != side
            or evidence['data_refs'] != [r['id'] for r in history]):
        return None
    return side


def verified_market_study_answer(task, draft):
    """Only mark the bounded study answered. The draft keeps its review state."""
    from .draft_sources import observations
    from .drafts import normalize_report, source_binding
    from .planning import input_fingerprint

    review = draft.get('daily_quote_review')
    if (not review or review['literal'] or not market_study_enabled(task)
            or task.get('run_mode') not in ('direct', 'host', 'local_draft')
            or draft.get('origin') != 'data_outline' or draft.get('organization') != 'research'
            or draft.get('readout_gaps') or task.get('gaps') or len(task['questions']) != 1
            or task['input_hash'] != input_fingerprint(task) or draft.get('source_binding') != source_binding(task)):
        return None
    logics = draft.get('logics', [])
    window = stock_range_scope(task) if review['code'].endswith('.HK') else stock_activity_scope(task)
    if (not window or not logics or not _covers_question(task, window, logics)
            or not all(l.get('stock_window_readout') and l.get('analysis') and l.get('detail_analysis')
                       and l.get('status') == '待验证' for l in logics)
            or not draft.get('risks') or not draft.get('conclusion')):
        return None
    facts = observations(task)
    if (fingerprint(facts) != fingerprint(draft.get('facts'))
            or fingerprint(review) != fingerprint(daily_quote_review(task, facts))):
        return None
    panel = _daily_panel(review, window, facts)
    if not panel:
        return None
    calculations = analyze(task, facts)['results']
    if fingerprint(calculations) != fingerprint(draft.get('calculations')):
        return None
    expected = normalize_report({}, task, facts, retained_data_only=task['run_mode'] == 'local_draft')
    if any(expected.get(key) != draft.get(key) for key in (
            'title', 'conclusion', 'organization', 'logics', 'quantity_links', 'risks')):
        return None
    signal = _recheck_signals(panel, logics, calculations)
    if not signal:
        return None
    return dict(scope='conditional_market_study', task_id=task['id'], research_version=task['version'],
                input_hash=task['input_hash'], question_id=review['question_id'], code=review['code'],
                review_hash=fingerprint(review), observations_hash=fingerprint(facts), signal=signal,
                data_refs=list(dict.fromkeys(ref for logic in logics for ref in logic['data_refs'])),
                calculation_refs=list(dict.fromkeys(ref for logic in logics for ref in logic['calculation_refs'])),
                financial_approval=False, forecast_verified=False)
