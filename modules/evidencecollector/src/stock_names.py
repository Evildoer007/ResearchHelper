"""Bind a named stock review to a single current iFinD response.

A candidate authorizes a bounded market read. It is not a declared security,
a verified issuer identity, or permission to infer a listing history.
"""
from copy import deepcopy
import re

from .contracts import DOCUMENT_CONTENT_INTENT
from .subject_scope import scope_question, subject_allowed


_LEAD = re.compile(r'^(?:请问?|我想|想)?(?:帮我|给我)?(?:研究|分析|看看|看一下|了解|解读|判断|看下)?(?:一下)?')
_TOPIC = re.compile(r'行情|走势|股价|量价|表现|放量|缩量')
_NOT_SINGLE_NAME = re.compile(
    r'与|及|以及|对比|比较|分别|和|或者|对照|研究|分析|这只|那只|这家|上述|该股|前者|后者|'
    r'投资机会|公司|行业|市场|板块|产业|指数|基金|概念|组合|股票|标的|个股|证券代码|港股|美股|沪深|ETF|QDII', re.I)


def displayed_stock_code(task, target):
    """A user-supplied full code sets the quote scope. Its display label proves no identity."""
    from .event_market import hk_listed_code
    from .evidence import security_code_mentions
    from .market_calendar import hk_review_enabled
    from .market_series import series_family

    codes = security_code_mentions(task['question'], encoding=task.get('security_declaration_encoding', 1))
    if len(codes) != 1 or not subject_allowed(task, codes[0]):
        return None
    code = codes[0]
    if series_family(code) != '个股' and not (hk_review_enabled(task) and hk_listed_code(code) == code):
        return None
    label = re.fullmatch(r'([\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9·]{1,7}?)'
                         r'(?:' + re.escape(code) + r'|（' + re.escape(code) + r'）|\(' + re.escape(code) + r'\))',
                         target)
    if (not label or _NOT_SINGLE_NAME.search(label[1]) or not subject_allowed(task, label[1])
            or re.search(r'的|对|或|另|除|只|仅|预测|预期|估值|盈利|股价|业绩|收入|财务|净利|收益|目标|走势|行情|H股', label[1])
            or any(item not in (label[1], code) for item in task.get('objects', ()))):
        return None
    return code


def market_subject(task):
    """Read one issuer literal. Leave quoted, mixed and non-market requests to the planner."""
    from .draft_sources import _unquoted_local_scope, stated_access_restricted
    from .event_market import _TRAILING_TREND
    from .evidence import security_code_mentions
    from .market_calendar import (MARKET_BRIEF_POLICY, coded_market_review, _RECENT_MARKET,
                                  _brief_enabled, _market_review_fields, conversational_market_review,
                                  market_question_body, market_target_label, plain_market_target)
    from .market_series import _LATEST_NAME, series_family

    if (not _brief_enabled(task) or task[MARKET_BRIEF_POLICY] < 2
            or task.get('identity_candidate_lookup_version') != 2
            or task.get('research_mode') != 'current' or task.get('intent') == DOCUMENT_CONTENT_INTENT
            or task.get('materials') or task.get('pending_materials')):
        return None
    question = task.get('question', '')
    if not _TOPIC.search(question) or not re.search('近|过去|这段时间', question):
        return None
    required = [q for q in task.get('questions', ()) if q.get('required', True)]
    if (len(required) != 1 or required[0]['question'] != question
            or required[0].get('answer_scope') == 'general_definition'
            or security_code_mentions(question, encoding=task.get('security_declaration_encoding', 1))):
        return None
    text = _unquoted_local_scope(scope_question(task)).strip()
    # Remove the period only for locating the name, not for choosing the query dates.
    periods = list(_TRAILING_TREND.finditer(text))
    if len(periods) > 1 or not periods and not _RECENT_MARKET.search(text):
        return None
    brief = _TRAILING_TREND.sub('', text)
    if not _market_review_fields(task, brief) or stated_access_restricted(task, text, scoped_market=True):
        return None
    topic = _TOPIC.search(brief)
    if not topic or re.search(r'有何不同|有什么不同|谁更|哪只|孰优|分别|相比|相较|'
                              r'(?:走势|表现|行情)(?:与|和|以及|及)(?!成交|量价|放量|缩量|风险|机会|后续)', brief):
        return None
    prefix = brief[:topic.start()]
    if conversational_market_review(task):
        prefix = market_question_body(prefix, task=task)
    else:
        prefix = _LEAD.sub('', prefix).strip()
    prefix = _RECENT_MARKET.sub('', prefix).strip().strip('，,').strip()
    prefix = prefix.removeprefix('的').removesuffix('的').strip()
    target = market_target_label(task, prefix)
    number = None
    if coded_market_review(task):
        if re.search(r'H股|B股|美股|港股', target):
            return None
        partial = re.fullmatch(r'(.*?)(?:([0-9]{6})|（([0-9]{6})）|\(([0-9]{6})\))', target)
        if partial:
            number = partial[2] or partial[3] or partial[4]
            target = partial[1]
            literal = target.removeprefix('A股') + number
            if (literal != plain_market_target(task) or number not in question
                    or not any(series_family(number + suffix) == '个股' for suffix in ('.SH', '.SZ'))
                    or not subject_allowed(task, number)):
                return None
            if target in ('', 'A股'):
                if any(obj != number for obj in task.get('objects', ())):
                    return None
                return dict(name=number, market=target or None, question_id=required[0]['id'], mode='seccode')
    match = _LATEST_NAME.fullmatch(target)
    if not match or match['market'] == '港股':
        return None
    name = match['name']
    if (name not in text or _NOT_SINGLE_NAME.search(name) or not subject_allowed(task, name)
            or any(obj != name for obj in task.get('objects', ()))):
        return None
    subject = dict(name=name, market=match['market'], question_id=required[0]['id'])
    if number:
        subject.update(number=number, literal=literal)
    return subject


def simple_review_scope(task):
    """The local price/turnover analysis covers only a standalone market recap."""
    from .draft_sources import stated_access_restricted
    from .market_calendar import plain_market_target, stock_activity_scope, stock_range_scope

    target = plain_market_target(task)
    if (not target or task.get('intent') != '综合研究'
            or len(task.get('questions', ())) != 1 or task.get('requested_theses')
            or task.get('data_need_specs') or task.get('calculation_specs')
            or task.get('materials') or task.get('pending_materials')):
        return None
    question, = task['questions']
    if (not question.get('required') or question.get('dependencies') or question.get('method_needs')
            or question.get('evidence_needs') or stated_access_restricted(task, task['question'], scoped_market=True)):
        return None
    if subject := market_subject(task):
        return subject if subject.get('literal', subject['name']) == target else None
    window = stock_range_scope(task) if target.endswith('.HK') else stock_activity_scope(task)
    if window and not window['benchmarks'] and window['code'] == target:
        return window
    return None


def market_candidates(task, name, market, *, number=None):
    """Apply a market filter only if it was stated, before checking code support."""
    from .evidence import identity_candidates

    rows = [row for row in identity_candidates(task)
            if row['query'] == name and row['business_lookup_authorized']]
    codes = sorted({code for row in rows for code in row['codes']})
    matching = [code for code in codes if (not number or code.split('.')[0] == number)
                and (not market or code.endswith('.HK' if market == '港股' else ('.SH', '.SZ')))]
    selected = matching[0] if len(matching) == 1 and any(
        matching[0] in row['exact_lookup_codes'] for row in rows) else None
    return codes, matching, selected


def _number_resolutions(task, number):
    from .evidence import current_query_reference, identity_resolutions

    live_ids = {r['id'] for r in task.get('source_records', ()) if r.get('operation') == 'get_thscode'
                and r.get('source') == 'ifind' and current_query_reference(task, r)}
    return [r for r in identity_resolutions(task) if r.get('mode') == 'seccode' and r.get('query') == number
            and r['artifact_id'] in live_ids]


def market_lookup(task, subject):
    """Return one request or the outcome of the existing lookup, never a guessed code."""
    from .contracts import fingerprint
    from .evidence import IDENTITY_CANDIDATE_PROFILE, identity_candidates, identity_query_parameters
    from .market_series import series_family

    name = subject['name']
    by_number = subject.get('mode') == 'seccode'
    params = (identity_query_parameters('seccode', name) if by_number else
              identity_query_parameters('secname', name, IDENTITY_CANDIDATE_PROFILE))
    records = [r for r in task.get('source_records', ()) if r.get('source') == 'ifind'
               and r.get('operation') == 'get_thscode' and r.get('parameters') == params]
    if not records:
        request = dict(id='stock_market_name', source='ifind', operation='get_thscode', parameters=params,
                       question_ids=[subject['question_id']], selection_reason=(
                           '按原证券号码核对交易所及完整代码。' if by_number else '按原证券简称核对市场与代码。'))
        return dict(request=request, codes=[], code=None)
    if by_number:
        rows = _number_resolutions(task, name)
        codes = matching = sorted({code for row in rows for code in row['codes']})
        code = codes[0] if len(codes) == 1 and all(row['status'] == '代码映射已核验' for row in rows) else None
    else:
        codes, matching, code = market_candidates(task, name, subject['market'], number=subject.get('number'))
    if (not code or not code.endswith(('.SH', '.SZ')) or series_family(code) != '个股'
            or not subject_allowed(task, code)):
        code = None
    if not codes:
        # A changed or unreadable response cannot be treated as an empty search.
        empty = ({row['artifact_id'] for row in rows if row['status'] == '无匹配'} if by_number else
                 {row['artifact_id'] for row in identity_candidates(task) if row['query'] == name and not row['codes']})
        for record in records:
            if record.get('id') in empty:
                continue
            snapshot = record.get('snapshot')
            if (not isinstance(snapshot, dict) or snapshot.get('tables') != []
                    or record.get('hash') != fingerprint(snapshot) or record.get('task_id') != task['id']
                    or record.get('research_version') != task['version']):
                return dict(request=None, codes=[], code=None, unreadable=True)
    return dict(request=None, codes=matching, code=code, conflicting=bool(codes and not matching))


def pending_market_prompt(task):
    """The pending question belongs to this exact turn, not previous attempts."""
    if task.get('status') != '部分完成' or task.get('delivery'):
        return None
    return next((gap['message'] for gap in reversed(task.get('gap_records', ()))
                 if gap.get('category') == 'market_subject' and gap.get('task_id') == task['id']
                 and gap.get('research_version') == task['version'] and gap.get('message') in task['gaps']), None)


def selection_prompt(subject, lookup):
    from .event_market import hk_listed_code
    from .market_series import series_family

    name, codes = subject['name'], lookup['codes']
    if lookup.get('unreadable') or lookup.get('request'):
        return f'暂时无法核对{name}的交易代码。请在原问题中注明完整代码后重试。'
    if lookup.get('conflicting'):
        return f"{name}与{subject.get('number') or subject['market']}不匹配，请核对简称和代码后重新提问。"
    if codes:
        stocks = [code for code in codes if series_family(code) == '个股']
        hong_kong = [code for code in codes if hk_listed_code(code)]
        if hong_kong:
            shown = list(dict.fromkeys([*stocks[:1], *hong_kong[:1], *stocks[1:], *hong_kong[1:]]))[:6]
            options = [market for market, group in (('A股', stocks), ('港股', hong_kong)) if len(group) == 1]
            options.append('完整代码')
            return f"{name}查到{'、'.join(shown)}。请回复{'或'.join(options)}，继续原来的分析。"
        if len(stocks) == 1 and stocks[0] in codes[:6]:
            return f"{name}查到{'、'.join(codes[:6])}。研究{stocks[0]}请回复A股或完整代码。"
        if stocks:
            return f"{name}查到{'、'.join(codes[:6])}，请回复要研究的沪深A股完整代码。"
        return f'{name}未匹配到沪深A股，请核对市场和代码后重新提问。'
    return f'未能确认{name}的交易代码。请回复带.SH或.SZ的完整代码，继续原来的分析。'


_SELECTION = re.compile(
    r'(?:选择?|看|研究)?\s*([0-9]{6}(?:\.(?:SH|SZ))?|[0-9]{4,5}\.HK|A股|港股|沪市|深市)\s*[。！!]?', re.I)


def _chosen_stock(choice, candidates):
    """An abbreviated selection can narrow verified candidates, never invent one."""
    from .event_market import hk_listed_code
    from .market_series import series_family

    if choice == '港股' or choice.endswith('.HK'):
        # Preserve the provider spelling in the lookup. Use the exchange's
        # five-digit form only for the explicitly selected listing.
        listed = {code for candidate in candidates if (code := hk_listed_code(candidate))}
        if choice == '港股':
            return next(iter(listed)) if len(listed) == 1 else None
        code = hk_listed_code(choice)
        return code if code in listed else None
    if choice in ('A股', '沪市', '深市'):
        suffix = {'A股': ('.SH', '.SZ'), '沪市': '.SH', '深市': '.SZ'}[choice]
        matches = [c for c in candidates if c.endswith(suffix) and series_family(c) == '个股']
    else:
        matches = [c for c in candidates if choice in (c, c.partition('.')[0])]
    if len(matches) == 1 and series_family(matches[0]) == '个股':
        return matches[0]
    return None


def _replace_unresolved_subject(previous, subject, code):
    """A supplied full code replaces the unverified label, without asserting a mapping."""
    from .market_series import series_family

    if series_family(code) != '个股' or not simple_review_scope(previous):
        return None
    number = subject['name'] if subject.get('mode') == 'seccode' else subject.get('number')
    if number and code.partition('.')[0] != number:
        return None
    label = re.escape(subject['name'])
    if subject.get('number'):
        label += rf'\s*(?:{number}|（\s*{number}\s*）|\(\s*{number}\s*\))'
    question, count = re.subn(label, code, previous['question'])
    return question if count == 1 else None


def resolved_followup(previous, message):
    """Carry only the unanswered question into a fresh code-bound task."""
    from .planning import input_fingerprint

    selected = _SELECTION.fullmatch(message)
    if not selected or not pending_market_prompt(previous) or previous.get('input_hash') != input_fingerprint(previous):
        return None
    subject = market_subject(previous)
    if not subject:
        return None
    choice = selected[1].upper()
    lookup = market_lookup(previous, subject)
    if lookup['code'] or lookup.get('request') or lookup.get('unreadable') or lookup.get('conflicting'):
        return None
    if not lookup['codes']:
        question = _replace_unresolved_subject(previous, subject, choice) if subject_allowed(previous, choice) else None
        return question if question and len(question) <= 20000 else None
    code = _chosen_stock(choice, lookup['codes'])
    if not code or not subject_allowed(previous, code):
        return None
    if subject.get('mode') == 'seccode':
        question = previous['question'].replace(subject['name'], code, 1)
    elif subject.get('number'):
        question = previous['question'].replace(subject['number'], code, 1)
    else:
        question = previous['question'].replace(subject['name'], subject['name'] + '（' + code + '）', 1)
    return question if len(question) <= 20000 else None


_REPLAY_INPUTS = ('requested_theses', 'calculation_specs', 'data_need_specs', 'conversation_context')


def _lookup_policy(key):
    return key.endswith(('_version', '_encoding')) or key in ('knowledge_catalogue_revision', 'series_parameter_registry')


def freeze_lookup(task):
    """Keep the lookup proof, not a second name-to-code registry."""
    from .evidence import identity_candidates
    from .market_calendar import CALENDAR_EVENT_FIELDS
    from .planning import adopted_inputs

    subject = market_subject(task)
    if not subject or not market_lookup(task, subject)['code']:
        return None
    lookups = (_number_resolutions(task, subject['name']) if subject.get('mode') == 'seccode'
               else identity_candidates(task))
    ids = {row['artifact_id'] for row in lookups if row['query'] == subject['name']}
    events = {}
    for record in task['source_records']:
        if record['id'] in ids:
            index = record['acquisition']['dispatch_index']
            event = task['ledger']['dispatches'][index]
            events[record['id']] = dict(index=index, fields={k: event[k] for k in CALENDAR_EVENT_FIELDS})
    # Only the original fingerprint inputs can authorize replay. Never copy
    # credentials, private task state or a stored selection into the report.
    settings = {k: v for k, v in adopted_inputs(task).items() if _lookup_policy(k)}
    for key in _REPLAY_INPUTS:
        if key in task:
            settings[key] = task[key]
    return dict(created_at=task['created_at'], settings=deepcopy(settings), events=events)


def restore_lookup(content, task, events):
    """Replay the original name resolution with the same ledger and scope checks."""
    from .planning import input_fingerprint

    replay = content.get('market_name_replay')
    if not replay:
        return
    settings = replay['settings']
    view = dict(task, entry=content['entry'], reasoning_state=content.get('reasoning_state', {}))
    for key, value in settings.items():
        if _lookup_policy(key) or key in _REPLAY_INPUTS:
            view.setdefault(key, value)
    if input_fingerprint(view) != content['input_hash']:
        return
    verified = {}
    for row in task['source_records']:
        if row.get('source') != 'ifind' or row.get('operation') != 'get_thscode':
            continue
        proof = replay['events'].get(row['id'])
        if not proof or proof['index'] != row['acquisition']['dispatch_index'] or row['id'] in verified:
            return
        verified[row['id']] = proof['fields']
    if verified and verified.keys() == replay['events'].keys():
        task.update(view)
        task.setdefault('created_at', replay['created_at'])
        events.update(verified)
