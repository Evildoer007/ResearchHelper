"""Bind index ranking, arithmetic and report links to a publisher's XLS."""
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
import json
import socket
import struct
from unittest.mock import Mock, patch

from lxml import html
import pytest

from core.session import Session
from tests import ROOT
from tests.market_observation_fixtures import INDEX_OHLC, read_captures, simulated_ifind_response
from tests.test_csi_official_source import CATALOGUE, FILE
from tests.test_financial_market_readout import scoped_retained_reply
from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError, charge, fingerprint
from researchhelper.draft_analysis import WEIGHT_TOTAL_METHOD, registered_methods
from researchhelper.draft_sources import observations, source_context, validate_stated_source, writing_context
from researchhelper.draft_workflow import direct_readout
from researchhelper.engine import ResearchAgent
from researchhelper.index_sources import (DRAFT_WEIGHT_REFRESH_VERSION, csi_catalogue_contents, direct_weight_scope,
                                          parse_csi_workbook, stated_weight_requests, stated_weight_scope,
                                          stated_weight_sheet, stated_weight_scopes)
from researchhelper.report_designer import render_html


QUESTION = '核对沪深300指数000300.SH在2026年10月19日的前五大成分权重和合计。'
EXPECTED = [('600519.SH', 3.486), ('300308.SZ', 3.101), ('300750.SZ', 2.973),
            ('601318.SH', 2.318), ('600036.SH', 2.243)]
QUOTE_QUESTION = '核对000300.SH在2026-10-30的收盘点位'
CUTOFF = '2026-11-16T21:00:00+08:00'


def index_response(selected, raw, event):
    catalogue = selected['role'] == 'catalog'
    event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
    result = dict(original_base64=b64encode(raw).decode(), original_sha256=sha256(raw).hexdigest(),
                  url=selected['url'], response_headers={'Content-Type':
                      'application/json' if catalogue else 'application/vnd.ms-excel'})
    if catalogue:
        parsed = csi_catalogue_contents(raw, selected['index_code'])
        result.update(entries=parsed['entries'], catalogue_issues=parsed['issues'])
    else:
        result['parsed'] = parse_csi_workbook(raw, selected['index_code'], 'weights', version=2)
    return result


def retained_weight_and_quote_inputs():
    calendar = json.loads((ROOT/'tests/fixtures/ifind-sse-calendar-202610.json').read_text())
    assert fingerprint(calendar['response'])==calendar['provenance']['snapshot_sha256']
    return dict(catalogue=CATALOGUE.read_bytes(), weights=FILE.read_bytes(),
                quotes=read_captures(INDEX_OHLC.read_bytes(), grouped=False), calendar=calendar)


def replay_weight_and_quote(agent, submit, inputs, *, mode='complete', owner=None):
    """Use actual retained source bytes through the ordinary direct report entry."""
    weight_question, quote_question = QUESTION.rstrip('。'), QUOTE_QUESTION
    if mode == 'latest':
        weight_question = weight_question.replace('在2026年10月19日的', '最新一期')
        quote_question = quote_question.replace('000300.SH', '000016.SH')
    elif mode == 'weight_wrong_day':
        weight_question = weight_question.replace('19日', '20日')
    elif mode == 'two_ranks':
        weight_question = weight_question.replace('前五', '前三')+'；'+weight_question
    elif mode == 'two_indices':
        weight_question += '；核对中证500指数000905.SH最新一期前五大成分权重和合计'
    elif mode == 'same_day':
        quote_question = '核对同日收盘点位'
    question = weight_question+'；'+quote_question+'。'
    if mode == 'ifind_only':
        question += '只用iFinD。'
    with patch('researchhelper.engine.now', return_value=CUTOFF):
        task = agent.create(question,research_mode='current',owner_account=owner)
    task['synthetic'] = True
    agent.archive.save(task)
    route, scope = direct_readout(task)
    assert route == 'compound' and scope['weights'] == stated_weight_scopes(task)
    assert len(scope['weights']) == (2 if mode in ('two_ranks', 'two_indices') else 1)
    assert len(scope['points']) == 1
    [(quote_code, quote_day, measure)] = scope['points']
    assert measure == 'close'
    assert quote_day == ('2026-10-19' if mode == 'same_day' else '2026-10-30')
    assert scope['weights'][0]['day'] == (None if mode=='latest' else
                                          '2026-10-20' if mode=='weight_wrong_day' else '2026-10-19')
    calls = []
    original = agent.collector.external

    def recorded_reply(task, source, operation, parameters, credentials):
        if source == 'official':
            return original(task, source, operation, parameters, credentials)
        if (source, operation) == ('ifind','get_trade_dates'):
            calls.append((source, operation, parameters['marketcode'], parameters['enddate']))
            try:
                reply = scoped_retained_reply(({}, inputs['quotes'], inputs['calendar']), operation, parameters)
            except ContractError:
                charge(task['ledger'], 'data_requests')
                raise
            return simulated_ifind_response(task, operation, parameters, reply)
        assert (source, operation) == ('ifind','cmd_history_quotation')
        capture = inputs['quotes']
        assert parameters == dict(capture['parameters'], codes=quote_code, startdate=quote_day,
                                  enddate=quote_day, indicators='close')
        calls.append((source, operation, quote_code, quote_day))
        if mode == 'quote_unavailable':
            charge(task['ledger'], 'data_requests')
            raise ContractError('本次回放无行情响应。')
        row = next(row for row in capture['snapshot']['tables'] if row['thscode']==quote_code)
        selected = [index for index, date in enumerate(row['time']) if date==quote_day]
        reply = dict(errorcode=0,tables=[dict(thscode=quote_code,time=[row['time'][i] for i in selected],
            table=dict(close=[row['table']['close'][i] for i in selected]))])
        return simulated_ifind_response(task, operation, parameters, reply)

    def workbook(task, selected, started, timeout, event, **options):
        role = selected['role']
        calls.append(('official',role,selected['index_code'],selected.get('as_of')))
        if selected['index_code'] != '000300.SH':
            assert selected['index_code']=='000905.SH' and mode=='two_indices' and role=='catalog'
            raise ContractError('本次回放无中证500的官方目录。')
        return index_response(selected, inputs['catalogue' if role=='catalog' else 'weights'], event)

    with (patch.object(socket.socket,'connect',side_effect=AssertionError('Replay uses retained responses')),
          patch.object(agent.collector,'external',side_effect=recorded_reply),
          patch('researchhelper.source_transport.official_index',side_effect=workbook)):
        result = submit(task['id'])
    assert result.get('delivery'), result.get('error')
    assert result['ledger']['used']['model_calls'] == 0 and result['run_mode'] == 'direct'
    assert len(set(calls)) == len(calls)
    return result,agent.archive.report(task['id'],result['version']),calls


@pytest.mark.parametrize('mode',['complete','latest','weight_wrong_day','quote_unavailable',
                                 'ifind_only','two_ranks','two_indices','same_day'])
def test_compound_weight_and_quote_deliver_each_requested_slice(tmp_path, mode):
    session = Session(tmp_path, allow_network=True, source_credentials={})

    def submit(ident):
        assert session.tools(ident,scope='acquisition')['direct_report'] == 'draft(task_id)'
        return session.draft(ident)

    try:
        inputs = retained_weight_and_quote_inputs()
        task, report, calls = replay_weight_and_quote(session.agent, submit, inputs, mode=mode)
        draft = report['content']['draft']
        facts = draft['facts']
        weights = [row for row in facts if row['field']=='weight']
        market = [row for row in facts if row['field']=='close']
        totals = [row for row in draft['calculations'] if row['method']==WEIGHT_TOTAL_METHOD]
        has_weights = mode not in ('ifind_only','weight_wrong_day')
        has_quote = mode not in ('quote_unavailable','same_day')
        assert [(row['code'],row['value']) for row in weights] == (EXPECTED if has_weights else [])
        assert all(row['period']=='2026-10-19' for row in weights)
        if has_quote:
            quote, = market
            expected_code = '000016.SH' if mode=='latest' else '000300.SH'
            selected = next(row for row in inputs['quotes']['snapshot']['tables'] if row['thscode']==expected_code)
            index = selected['time'].index('2026-10-30')
            assert (quote['code'], quote['period'], quote['raw_value']) == (
                expected_code,'2026-10-30',selected['table']['close'][index])
        else:
            assert not market
        count_totals = [len(row['data_refs']) for row in totals]
        expected_totals = {3:'9.56%', 5:'14.121%'}
        assert count_totals == ([3,5] if mode=='two_ranks' else [5] if has_weights else [])
        assert sum(source=='official' and operation=='weights' for source,operation,_,_ in calls) == (mode!='ifind_only')
        for profile in ('standard','detailed'):
            page = html.document_fromstring(render_html(report['content'],ROOT,profile=profile))
            main = page.xpath('//main')[0].text_content()
            linked = {row.text_content():row.get('href')[1:] for row in page.get_element_by_id('summary').xpath(
                './/a[@class="quantity-link"]')}
            for count in count_totals:
                label = expected_totals[count]
                assert label in linked, main
                assert len(page.get_element_by_id(linked[label]).xpath('.//tr[@data-observation-id]')) == count
            if has_quote:
                assert '2026-10-30' in main and any(str(quote['raw_value'])==value.replace(',','') for value in linked)
            else:
                assert '收盘点位' in main and ('未取得' in main or '暂无' in main)
            if mode=='weight_wrong_day':
                assert '未取得沪深300在2026-10-20的成分权重原表' in main
            if mode=='ifind_only':
                assert '限定的数据来源' in main and '14.121%' not in main
            if mode=='two_indices':
                assert '未取得中证500成分权重原表' in main
            if has_weights:
                assert '成分权重' in main
    finally:
        session.agent.close_runtime()


@pytest.mark.parametrize('extra', ['解释权重变化如何导致点位表现','预测下一季度走势'])
def test_compound_weight_scope_keeps_research_needs_out_of_direct_report(tmp_path, extra):
    agent = ResearchAgent(ResearchArchive(tmp_path),ROOT,offline=True,draft_first=True)
    try:
        task = agent.create(QUESTION.rstrip('。')+'；'+QUOTE_QUESTION+'；'+extra,research_mode='current')
        assert not direct_readout(task)
        assert stated_weight_scope(task)['day'] == '2026-10-19'
    finally:
        agent.close_runtime()


def test_compound_weights_do_not_reinterpret_legacy_scope(tmp_path):
    agent = ResearchAgent(ResearchArchive(tmp_path),ROOT,offline=True,draft_first=True)
    try:
        with patch('researchhelper.index_sources.DRAFT_WEIGHT_VERSION',DRAFT_WEIGHT_REFRESH_VERSION):
            task = agent.create(QUESTION.rstrip('。')+'；'+QUOTE_QUESTION,research_mode='current')
        assert not direct_readout(task) and not stated_weight_scopes(task)
    finally:
        agent.close_runtime()


def test_recent_quote_can_refer_to_an_explicit_weight_index(tmp_path):
    agent = ResearchAgent(ResearchArchive(tmp_path),ROOT,offline=True,draft_first=True)
    try:
        task = agent.create(QUESTION.rstrip('。')+'；再核对该指数的最新可用收盘点位。',research_mode='current')
        route, scope = direct_readout(task)
        assert route == 'compound' and scope['latest'] and scope['weights'][0]['code'] == '000300.SH'
    finally:
        agent.close_runtime()


def attach_weight_file(agent, task, *, code='000300.SH', file=FILE, altered=False):
    raw = file.read_bytes()
    parsed = parse_csi_workbook(raw, code, 'weights', version=2)
    if altered:
        parsed['members'][0]['weight'] = 999
    snapshot = dict(code=0, index_code=code, role='weights', parsed=parsed,
                    original_base64=b64encode(raw).decode(), original_sha256=sha256(raw).hexdigest())
    signature = dict(source='official',operation='index_file',
                     parameters=dict(catalog_id='retained-catalogue',entry_id='retained-weights',as_of=None))
    record = dict(**signature,id='retained-index-weights',kind='api',task_id=task['id'],
                  research_version=task['version'],status='成功待核验',snapshot=snapshot,hash=fingerprint(snapshot),
                  request_hash=fingerprint(signature),question_ids=['q1'],data_need_ids=['index-weights'])
    task['source_records'].append(record)
    return agent.archive.save(task)


@pytest.mark.parametrize('case', ['rank', 'latest', 'undated', 'restricted', 'wrong-date', 'altered', 'full'])
def test_exact_weight_readout_and_source_links(tmp_path, case):
    question = QUESTION if case != 'full' else '核对2026-10-19沪深300000300.SH成分权重及合计。'
    if case == 'wrong-date':
        question = question.replace('19日', '20日')
    elif case in ('latest','undated'):
        period = '最新' if case == 'latest' else ''
        question = question.replace('在2026年10月19日的', period)
    elif case == 'restricted':
        question = '仅用iFinD'+question
    ranks = {'rank','latest','undated'}
    with patch.object(socket.socket,'connect',side_effect=AssertionError('Use retained original only')):
        agent = ResearchAgent(ResearchArchive(tmp_path),ROOT,offline=True,draft_first=True)
        try:
            task = agent.create('本轮不联网，'+question,research_mode='current')
            task = attach_weight_file(agent,task,altered=case=='altered')
            preserved = deepcopy(task['source_records'])
            facts = observations(task)
            available = 5 if case in ranks else 300 if case == 'full' else 0
            assert len(facts) == available
            if case in ranks:
                assert [(row['code'],row['value']) for row in facts] == EXPECTED
            context, = source_context(task, limit=200000)
            if case=='restricted':
                assert not context['content'] and 'iFinD' in context['excluded_reason']
            else:
                wire = json.loads(context['content'])
                assert len(wire['members']) == available
                if case in {'latest','undated'}:
                    assert wire['requested_day'] is None and wire['observation_date']=='2026-10-19'
            assert bool(writing_context(task, facts)['observations']) == bool(available)

            done = agent.start(task['id'])
            assert done['delivery'] and done['source_records'] == preserved
            assert done['ledger']['used']['model_calls'] == done['ledger']['used']['data_requests'] == 0
            content = agent.export(task['id'])['content']
            expected_total = '14.121%' if case in ranks else '100.001%' if case=='full' else ''
            for profile in ('standard','detailed'):
                page = html.document_fromstring(render_html(content,ROOT,profile=profile))
                summary = page.get_element_by_id('summary')
                links = summary.xpath('.//a[@class="quantity-link"]')
                assert [link.text_content() for link in links] == ([expected_total] if available else [])
                wire = json.loads(page.get_element_by_id('rh-publication-document').text)
                assert len(wire['dataset']['rows']) == available
                if available:
                    target = page.get_element_by_id(links[0].get('href')[1:])
                    assert len(target.xpath('.//tr[@data-observation-id]')) == available
                    assert target.xpath('.//*[local-name()="math"]')
                    if case in ranks:
                        assert [len(block['spec']['data_refs']) for block in wire['blocks'] if block['kind']=='chart']==[5]
                else:
                    assert '未取得' in summary.text_content() and '成分权重' in summary.text_content()
                    if case=='restricted':
                        assert '限定的数据来源' in summary.text_content()
                    assert not [block for block in wire['blocks'] if block['kind']=='chart']
            calculations = content['draft']['calculations']
            if available:
                result, = calculations
                assert result['method']==WEIGHT_TOTAL_METHOD and result['display']+'%'==expected_total
                assert len(result['data_refs'])==available
            else:
                assert not calculations
        finally:
            agent.close_runtime()


@pytest.mark.parametrize('mode',['specified','mismatch','latest','restricted'])
def test_direct_question_uses_registered_index_file_without_model(tmp_path, mode):
    ops = []

    def replay(task, selected, started, timeout, event, **kwargs):
        raw = CATALOGUE.read_bytes() if selected['role']=='catalog' else FILE.read_bytes()
        ops.append((selected['role'],selected.get('as_of')))
        return index_response(selected, raw, event)

    with patch.object(socket.socket,'connect',side_effect=AssertionError('No external transport')), \
            patch('researchhelper.source_transport.official_index',side_effect=replay):
        model = Mock()
        model.reason.side_effect = AssertionError('An exact weight readout needs no model calls')
        agent = ResearchAgent(ResearchArchive(tmp_path),ROOT,offline=False,draft_first=True,model=model)
        try:
            question, day = QUESTION, '2026-10-19'
            if mode == 'mismatch':
                question, day = question.replace('19日','20日'), '2026-10-20'
            elif mode == 'latest':
                question, day = question.replace('在2026年10月19日的','最新'), None
            elif mode == 'restricted':
                question = '仅用iFinD'+question
            task = agent.create(question,research_mode='current')
            assert direct_weight_scope(task)['day']==day
            assert direct_weight_scope(agent.create(question+'再分析未来回报。',research_mode='current')) is None
            assert WEIGHT_TOTAL_METHOD not in {row['id'] for row in registered_methods()}
            assert WEIGHT_TOTAL_METHOD in {row['id'] for row in registered_methods(task)}
            done = agent.start(task['id'])
            assert done['delivery'], done.get('error')
            assert ops==([] if mode=='restricted' else [('catalog',None),('weights',day)])
            assert done['ledger']['used']['model_calls']==0
            model.reason.assert_not_called()
            calculated = done['draft_report']['calculations']
            if mode in ('specified','latest'):
                assert calculated[0]['display']=='14.121'
                assert '2026-10-19' in done['draft_report']['conclusion']
            elif mode == 'restricted':
                assert not calculated and '限定的数据来源' in done['draft_report']['conclusion']
            else:
                assert not calculated and '2026-10-20' in done['draft_report']['conclusion']
        finally:
            agent.close_runtime()


@pytest.mark.parametrize('case', ['newer', 'same', 'older', 'conflict', 'file_failure',
                                  'catalogue_failure', 'previous_gap', 'fixed_day'])
def test_active_weight_update_fetches_current_original_and_freezes_prior_report(tmp_path, case):
    workbook = FILE.read_bytes()
    revised = workbook
    if case in ('newer', 'older', 'conflict'):
        # Keep the workbook layout and exercise the real XLS parser. These bytes
        # only simulate changes in a publisher response and never leave the test.
        day = {'newer': b'20261022', 'older': b'20261018', 'conflict': b'20261019'}[case]
        assert workbook.count(b'20261019') == workbook.count(struct.pack('<d', 3.486)) == 1
        revised = workbook.replace(b'20261019', day).replace(struct.pack('<d', 3.486), struct.pack('<d', 3.686))
    calls = []

    def replay(task, selected, started, timeout, event, **kwargs):
        version, role = task['version'], selected['role']
        calls.append((version, role, selected.get('as_of')))
        if ((case == 'catalogue_failure' and (version, role) == (2, 'catalog'))
                or (case == 'file_failure' and (version, role) == (2, 'weights'))
                or (case == 'previous_gap' and (version, role) == (1, 'weights'))):
            raise ContractError('模拟目录或原表暂未返回')
        raw = CATALOGUE.read_bytes() if role == 'catalog' else workbook if version == 1 else revised
        return index_response(selected, raw, event)

    model = Mock()
    model.reason.side_effect = AssertionError('The weight readout must not call a model')
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('No external transport')), \
            patch('researchhelper.source_transport.official_index', side_effect=replay):
        agent = ResearchAgent(ResearchArchive(tmp_path),ROOT,offline=False,draft_first=True,model=model)
        try:
            question = QUESTION if case == 'fixed_day' else QUESTION.replace('在2026年10月19日的','最新')
            task = agent.create(question, research_mode='current')
            first = agent.start(task['id'])
            assert first.get('delivery'), first.get('error')
            original = agent.export(task['id'], 1)
            updated = agent.update(task['id'])
            assert updated.get('delivery'), updated.get('error')
            assert updated['ledger']['used']['model_calls'] == 0
            assert agent.export(task['id'], 1)['html'] == original['html']
            assert agent.export(task['id'], 1)['content'] == original['content']
            latest_calls = [(role, day) for version, role, day in calls if version == 2]
            expected_calls = [] if case == 'fixed_day' else [('catalog', None)]
            if case not in ('fixed_day', 'catalogue_failure'):
                expected_calls.append(('weights', None))
            assert latest_calls == expected_calls
            assert updated['ledger']['used']['data_requests'] == len(expected_calls)
            sheet = stated_weight_sheet(updated)
            draft = updated['draft_report']
            if case not in ('file_failure', 'catalogue_failure'):
                assert not stated_weight_requests(updated, direct_weight_scope(updated))
            if case == 'conflict':
                assert sheet['reason'] == 'versions' and not draft['calculations']
                assert '版本待核对' in draft['conclusion']
                return
            day, total = ('2026-10-22', '14.321%') if case == 'newer' else ('2026-10-19', '14.121%')
            assert sheet['day'] == day
            assert all(row['artifact_id'] == sheet['source_ref'] for row in draft['facts'])
            assert total in draft['conclusion']
            old_source = next((row['id'] for row in first['source_records'] if row['operation'] == 'index_file'), None)
            used_old = case in ('fixed_day', 'older', 'file_failure', 'catalogue_failure')
            assert (sheet['source_ref'] == old_source) == used_old
            saved = agent.export(task['id'], 2)
            for profile in ('standard', 'detailed'):
                tree = html.document_fromstring(render_html(saved['content'], ROOT, profile=profile))
                link, = tree.xpath('//section[@id="summary"]//a[@class="quantity-link"]')
                assert link.text_content() == total
                panel = tree.get_element_by_id(link.get('href')[1:])
                assert len(panel.xpath('.//tr[@data-observation-id]')) == 5
                assert day in panel.text_content()
                assert ('沿用第1版留存的'+day in tree.find('.//main').text_content()) == (used_old and case != 'fixed_day')
            model.reason.assert_not_called()
        finally:
            agent.close_runtime()


def test_source_limit_recognizes_inline_instruction_and_skips_quoted_example():
    from researchhelper.market_series import STATED_LATEST_POLICY, STATED_LATEST_VERSION

    task = {STATED_LATEST_POLICY:STATED_LATEST_VERSION,
            'question':'仅用iFinD数据核对沪深300最新前五大成分。'}
    with pytest.raises(ContractError, match='仅使用iFinD'):
        validate_stated_source(task,'official')
    validate_stated_source(task,'ifind')
    validate_stated_source(dict(task, question='样例“仅用iFinD数据核对成分”。此项查询可采用官方原表。'), 'official')


def test_latest_sheet_uses_newest_valid_observation_and_does_not_hide_a_conflict(tmp_path):
    from researchhelper import index_sources

    agent = ResearchAgent(ResearchArchive(tmp_path),ROOT,offline=True,draft_first=True)
    try:
        with patch('researchhelper.engine.now',return_value='2026-10-24T08:00:00+00:00'):
            task = agent.create('核对沪深300最新前五大成分权重和合计。',research_mode='current')
        task = attach_weight_file(agent,task)
        original, = task['source_records']
        controlled = {}
        original_parser = index_sources._draft_weight_binary_parse

        def simulated_sheet(ident, day):
            # A controlled parse result exercises the choice of date and
            # file identity. The actual publisher workbook is unchanged.
            row = deepcopy(original)
            raw = ident.encode()
            row['id'] = ident
            snapshot = row['snapshot']
            snapshot['original_base64'] = b64encode(raw).decode()
            snapshot['original_sha256'] = sha256(raw).hexdigest()
            parsed = snapshot['parsed']
            parsed['observation_date'] = day
            for member in parsed['members']:
                member['observation_date'] = day
            controlled[raw] = parsed
            row['hash'] = fingerprint(snapshot)
            return row

        def parse(raw, code, version):
            return controlled.get(raw) if raw in controlled else original_parser(raw,code,version)

        task['source_records'].extend([simulated_sheet('valid-newer','2026-10-22'),
                                       simulated_sheet('future','2026-10-25')])
        with patch.object(index_sources,'_draft_weight_binary_parse',side_effect=parse):
            picked = stated_weight_sheet(task)
            assert picked['day']=='2026-10-22' and picked['source_ref']=='valid-newer'
            assert len(picked['rows'])==5
            task['source_records'].append(simulated_sheet('newer-other-version','2026-10-22'))
            conflict = stated_weight_sheet(task)
            assert conflict['day']=='2026-10-22' and conflict['reason']=='versions'
            assert not conflict['rows']
    finally:
        agent.close_runtime()
