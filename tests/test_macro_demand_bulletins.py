from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from lxml import html
import pytest

from researchhelper.archive import ResearchArchive
from researchhelper.contracts import ContractError
from researchhelper.draft_analysis import current_analysis
from researchhelper.draft_sources import observations
from researchhelper.draft_visuals import _calculation_dependencies, logic_figure_plan
from researchhelper.draft_workflow import direct_readout
from researchhelper.engine import ResearchAgent
from researchhelper.macro_readout import macro_demand_readout, verified_macro_answer
from researchhelper.monthly_statistics import PRICE_READOUT_POLICY, frozen_monthly_refs, frozen_retail_refs, study_scope
from researchhelper.official_sources import catalogue_url
from researchhelper.report_designer import design

ROOT = Path(__file__).resolve().parents[1]
CUTOFF = '2026-11-23T10:00:00+08:00'
QUESTION = '验证2026年8月至10月国内物价上涨是否反映内需普遍改善，用统计局公布的资料写一份研究报告。'
RETAIL_QUESTION = '最近国内消费回暖了吗？看社零、商品零售和餐饮，分析哪里在拖累，写一份研究报告。'
PRICE_COMPARISON = '依据国家统计局数据，比较2026年9月和10月CPI、核心CPI及PPI同比。'


def mocked_bulletins(*, omit=None, support=False, conflicting=False, composition=False, paginated=False,
                    latest_composition_rates=None):
    def article(title, date, paragraphs):
        body = ''.join('<p>'+p+'</p>' for p in paragraphs)
        return (f'<html><head><meta name="ArticleTitle" content="{title}"><meta name="PubDate" '
                f'content="{date.replace("-", "/")} 10:00"></head><body>{body}{body}</body></html>').encode()
    responses, links = {}, []
    for n, rates in enumerate((('0.8', '1.0', '3.8', '0.4', '2.5'), ('0.9', '1.0', '5.0', '1.1', '3.9'),
                               ('1.5', '1.4', '5.7', '2.0', '4.5') if support else ('0.7', '0.8', '5.7', '0.4', '2.5')), 8):
        cpi, core, ppi, retail, auto = rates
        price_day, retail_day = f'2026-{n+1:02d}-09', f'2026-{n+1:02d}-15'
        price_title = f'国家统计局城市司首席统计师解读2026年{n}月份CPI和PPI数据'
        retail_title = f'2026年1—{n}月份社会消费品零售总额增长7.8%'
        paragraphs = [f'{n}月份，居民消费价格指数（CPI）环比持平；同比上涨{cpi}%，'
                      f'涨幅比上月回落0.2个百分点；扣除食品和能源价格的核心CPI同比上涨{core}%。'
                      f'工业生产者出厂价格指数（PPI）环比上涨0.2%，同比上涨{ppi}%。',
                      f'从同比看，全国PPI上涨{ppi}%，上述9个行业合计影响PPI同比上涨约6.14个百分点。'
                      '5个行业合计影响PPI同比下降约0.60个百分点。']
        if conflicting and n == 10:
            paragraphs += [paragraphs[0].replace(f'核心CPI同比上涨{core}', '核心CPI同比上涨5.0')]
        total, non_auto, goods, dining, growth, dining_growth = {
            8: ('39,824', '36,545', '35,280', '4,544', '0.3', '1.1'),
            9: ('42,433', '38,792', '37,830', '4,603', '1.0', '2.1'),
            10: ('46,463', '43,162', '41,228', '5,235', '0.3', '0.7'),
        }[n]
        retail_body = [f'1—{n}月份，社会消费品零售总额270001亿元，同比增长7.8%。'
                       f'{n}月份，社会消费品零售总额{total}亿元，同比增长{retail}%。'
                       f'其中，除汽车以外的消费品零售额{non_auto}亿元，增长{auto}%。']
        if composition and not (conflicting and n == 10):
            if n == 10 and latest_composition_rates:
                growth, dining_growth = latest_composition_rates
            retail_body.append(f'按消费类型分，1—{n}月份，商品零售额800000亿元，同比增长8.9%；餐饮收入600000亿元，增长8.1%。'
                               f'{n}月份，商品零售额{goods}亿元，同比增长{growth}%；餐饮收入{dining}亿元，增长{dining_growth}%。')
        for kind, date, title, body in (
                ('price', price_day, price_title, paragraphs),
                ('retail', retail_day, retail_title, retail_body)):
            path = f'/sj/zxfb/{date[:7].replace("-", "")}/t{date.replace("-", "")}_{n*10+(kind=="retail")}.html'
            url = 'https://www.stats.gov.cn' + path
            links.append(f'<a href="{path}">{title}</a>')
            responses[url] = None if omit == (kind, n) else article(title, date, body)
    responses[catalogue_url('0')] = ('<html><body>'+''.join(links)+'</body></html>').encode()
    if paginated:
        pages = [links[2:], links[:1], links[:1], links[:1], links[1:2]]
        for page, entries in enumerate(pages):
            navigation = '<script>\ncreatePageHTML(5,0,"index","html");\n</script>' if page == 0 else ''
            responses[catalogue_url(str(page), maximum_page=4)] = (
                '<html><body>' + navigation + ''.join(entries) + '</body></html>').encode()

    def send(task, url, started, seconds, event, **kwargs):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        if responses[url] is None:
            raise ContractError('本次公报响应缺失')
        return responses[url]
    return send


@pytest.mark.parametrize('question,months,fields,missing', [
    ('按国家统计局公开数据，上个月CPI同比是多少？', ['2026-10'], ['cpi'], None),
    (PRICE_COMPARISON, ['2026-09', '2026-10'], ['cpi', 'core', 'ppi'], None),
    (PRICE_COMPARISON, ['2026-09', '2026-10'], ['cpi', 'core', 'ppi'], ('price', 9)),
])
def test_explicit_official_price_readout_uses_only_named_months_and_measures(tmp_path, question, months, fields, missing):
    archive = ResearchArchive(tmp_path)
    runtime = ResearchAgent(archive, ROOT, offline=False, draft_first=True)
    try:
        with (patch('researchhelper.engine.now', return_value=CUTOFF),
              patch('researchhelper.source_transport.official_html',
                    side_effect=mocked_bulletins(omit=missing)) as requests,
              patch('socket.socket.connect', side_effect=AssertionError('No external calls'))):
            task = runtime.create(question, research_mode='current')
            scope = direct_readout(task)[1]
            assert scope['periods'] == months and scope['fields'] == fields
            legacy = deepcopy(task)
            legacy.pop(PRICE_READOUT_POLICY)
            assert study_scope(legacy) is None
            result = runtime.start(task['id'])
        assert requests.call_count == len(months) + 1
        assert result['ledger']['used']['model_calls'] == 0
        assert result['status'] == ('部分完成' if missing else '已完成')
        used = observations(result)
        assert {(row['period'], row['field']) for row in used} == {
            (month, 'nbs_'+field) for month in months for field in fields if not missing or month != months[0]}
        assert ('macro_demand_answer' in result['questions'][0]) is not bool(missing)
        content = archive.report(task['id'], 1)['content']
        assert frozen_monthly_refs(content, used) == {row['id'] for row in used}
        computed = _calculation_dependencies(content).values()
        deltas = {row['label']: Decimal(row['exact']) for row in computed}
        assert deltas == ({'CPI同比变化': Decimal('-0.2'), '核心CPI同比变化': Decimal('-0.2'),
                           'PPI同比变化': Decimal('0.7')} if len(months) == 2 and not missing else {})
        assert not logic_figure_plan(content)
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(design(content, ROOT, profile=profile)['html'])
            shown = page.find('.//main').text_content()
            assert '2026年10月' in shown and 'CPI同比为0.7%' in shown
            assert '社零' not in shown and '7.8%' not in shown
            if len(months) == 2 and not missing:
                assert '2026年9月' in shown and 'PPI同比上升0.7个百分点' in shown
        invalid = deepcopy(content)
        invalid['monthly_price_scope']['periods'] = ['2026-08']
        assert frozen_monthly_refs(invalid, used) == set()
    finally:
        runtime.close_runtime()


@pytest.mark.parametrize('question', [
    '国家统计局上个月公布的CPI同比是多少？',
    '用国家统计局的数据，2026年10月CPI环比是多少？',
    '研究国家统计局2026年10月CPI同比变化对港股的影响。',
    PRICE_COMPARISON + '只用iFinD。',
    '按国家统计局数据，比较2026年9月CPI和10月PPI同比。',
    '按国家统计局数据，比较2026年9月CPI同比及2026年10月PPI同比。',
])
def test_official_price_readout_does_not_discard_unresolved_parts(tmp_path, question):
    runtime = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
    try:
        with patch('researchhelper.engine.now', return_value=CUTOFF):
            task = runtime.create(question, research_mode='current')
        assert study_scope(task) is None
    finally:
        runtime.close_runtime()


@pytest.mark.parametrize(('missing', 'support', 'conflicting'), [
    (None, False, False), (None, True, False), (('retail', 9), False, False), (None, False, True),
])
def test_macro_claim_is_evaluated_only_against_the_same_months(tmp_path, missing, support, conflicting):
    archive = ResearchArchive(tmp_path)
    runtime = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True)
    try:
        with (patch('researchhelper.engine.now', return_value=CUTOFF),
              patch('researchhelper.source_transport.official_html', side_effect=mocked_bulletins(
                  omit=missing, support=support, conflicting=conflicting)),
              patch('socket.socket.connect', side_effect=AssertionError('No external calls'))):
            task = runtime.create(QUESTION, entry='宏观', intent='验证观点', research_mode='current')
            assert direct_readout(task)[0] == 'macro_demand'
            result = runtime.start(task['id'])
        assert result['delivery'], result.get('error')
        assert result['ledger']['used']['data_requests'] == 7 and result['ledger']['used']['model_calls'] == 0
        report = archive.report(task['id'], 1)
        page = html.document_fromstring(design(report['content'], ROOT, profile='standard')['html'])
        shown = page.find('.//main').text_content()
        assert page.xpath('//dl[@class="paper-dateline"]/time/@datetime | //dl[@class="paper-dateline"]/dd/time/@datetime') == ['2026-08','2026-10']
        assert '7.8%' not in shown and '0.60个百分点' not in shown
        if missing or conflicting:
            assert result['status'] == '部分完成'
            assert '关键指标尚未取齐' in shown
        else:
            assert result['status'] == '已完成', (result['error'], result['gaps'])
            answer = result['questions'][0]['macro_demand_answer']
            assert answer == verified_macro_answer(result, result['draft_report'])
            assert answer['judgment'] == ('初步支持' if support else '缺乏同期支持')
            detailed = html.document_fromstring(design(report['content'], ROOT, profile='detailed')['html'])
            detail_text = detailed.find('.//main').text_content()
            assert all('非汽车商品零售同比' not in body for body in (shown, detail_text))
            assert '剔除汽车后的社零涵盖其他商品零售和餐饮收入' in detail_text
            assert '6.14个百分点' in shown and '0.6个百分点' in shown
            assert [chart['field'] for chart in logic_figure_plan(report['content'])] == ['cpi_core','retail_ex_auto']
            copied = deepcopy(result)
            one = next(row for row in copied['source_records'] if row['operation'] == 'release_original')
            one['snapshot']['parts'][0]['text'] += '篡改'
            assert not verified_macro_answer(copied, result['draft_report'])
            assert all(row['artifact_id'] != one['id'] for row in observations(copied))
    finally:
        runtime.close_runtime()


@pytest.mark.parametrize('question', [QUESTION + ' 对比美国真实销量。', QUESTION + ' 追加利率收益率。',
                                       QUESTION + '比较餐饮收入。', QUESTION + '并比较城镇调查失业率。', RETAIL_QUESTION + '再核对同期制造业PMI。',
                                       RETAIL_QUESTION + '并分析城镇居民人均可支配收入。',
                                       RETAIL_QUESTION.replace('和餐饮', '、社会融资规模和餐饮'),
                                       QUESTION + ' 只用iFinD。', QUESTION.replace('8月至10月', '1月至11月'),
                                       QUESTION.replace('国内物价', '德国物价'), QUESTION.replace('改善', '走弱')])
def test_uncovered_requirements_do_not_enter_the_deterministic_study(tmp_path, question):
    agent = ResearchAgent(ResearchArchive(tmp_path), ROOT, offline=True, draft_first=True)
    try:
        with patch('researchhelper.engine.now', return_value=CUTOFF):
            task = agent.create(question, research_mode='current')
        assert study_scope(task) is None
        for without_model in (True, False):
            route = direct_readout(task, policy_without_model=without_model)
            assert route is None or route[0] != 'macro_demand'
    finally:
        agent.close_runtime()


@pytest.mark.parametrize(('missing_types', 'paginated', 'logic_count'), [
    (False, True, None), (True, False, None), (False, False, 1), (False, False, 2), (False, False, 99),
])
def test_open_retail_from_latest_publications_and_attribution(tmp_path, missing_types, paginated, logic_count):
    archive = ResearchArchive(tmp_path)
    runtime = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True)
    try:
        with (patch('researchhelper.engine.now', return_value=CUTOFF),
              patch('researchhelper.source_transport.official_html', side_effect=mocked_bulletins(
                  composition=True, conflicting=missing_types, paginated=paginated)) as calls,
              patch('socket.socket.connect', side_effect=AssertionError('No external calls'))):
            question = RETAIL_QUESTION
            if logic_count is not None:
                count_label = {1: '一', 2: '两'}.get(logic_count, str(logic_count))
                question += f'请给出{count_label}条策略逻辑。'
            task = runtime.create(question, research_mode='current')
            assert direct_readout(task)[1]['periods'] == []
            result = runtime.start(task['id'])
        assert study_scope(result)['periods'] == ['2026-08', '2026-09', '2026-10']
        assert result['ledger']['used']['data_requests'] == calls.call_count == (8 if paginated else 4)
        assert result['ledger']['used']['model_calls'] == 0
        assert result['status'] == ('部分完成' if missing_types else '已完成')
        assert result['delivery']
        content = archive.report(task['id'], 1)['content']
        facts = content['draft']['facts']
        assert frozen_retail_refs(content, facts) == {row['id'] for row in facts}
        if paginated:
            changed = deepcopy(content)
            changed['monthly_catalogue_dispatch']['response_snapshot_hash'] = 'different'
            assert len(frozen_retail_refs(changed, facts)) == 16
            originals = [row for row in content['source_records'] if row['operation'] == 'release_original']
            addresses = {row['snapshot']['official_origin']['url'] for row in originals}
            detailed = html.document_fromstring(design(content, ROOT, profile='detailed')['html'])
            links = detailed.xpath('.//footer[@class="report-source-line"]//a[@rel="noopener noreferrer"]/@href')
            assert len(links) == len(addresses) == 3 and set(links) == addresses
        page = html.document_fromstring(design(content, ROOT, profile='standard')['html'])
        assert not page.xpath('.//footer[@class="report-source-line"]//a[starts-with(@href,"https://www.stats.gov.cn/")]')
        shown = page.find('.//main').text_content()
        assert all(word in shown for word in ('光大证券', '核心结论', '数据期间', '风险提示'))
        assert '非汽车消费放缓是10月增速回落的主要来源' in shown
        assert '两项名义增速同步放缓，变化也出现在非汽车消费中' in shown
        assert all(word not in shown for word in ('回暖', '本月回落', '最近两月'))
        if logic_count != 1:
            assert '社零同比增速回落' in shown
        merged_count = logic_count if logic_count in (1, 2) else None
        if merged_count is None:
            assert '汽车拖累与社零降温的来源' in shown
        else:
            # Recompose the same retained evidence with no layout preference.
            unmerged = macro_demand_readout(dict(result, question=RETAIL_QUESTION,
                questions=[dict(result['questions'][0], question=RETAIL_QUESTION)]), facts,
                current_analysis(result, facts)['results'])['sections']
            merged = content['draft']['logics']
            assert len(unmerged) == 3 and len(merged) == logic_count
            assert any(row['title'] == ('社零增速与消费结构' if logic_count == 1 else '商品、餐饮与汽车的贡献') for row in merged)
            for key in ('data_refs', 'source_refs', 'calculation_refs'):
                assert {ref for row in merged for ref in row[key]} == {ref for row in unmerged for ref in row[key]}
            assert merged[-1]['macro_retail_bridge']
        assert all(word not in shown for word in ('7.8%', '8.9%', '8.1%', '缺少', '尚未取齐', '研究草稿', '独立复核'))
        expected_figures = ['retail_change'] if logic_count == 1 else ['retail_ex_auto', 'retail_change']
        assert [chart['field'] for chart in logic_figure_plan(content)] == expected_figures
        replay = _calculation_dependencies(content)
        points = {(row['component'], row['period']): row['display'] for row in replay.values()
                  if row.get('comparison_kind') == 'nbs_retail_contribution'}
        assert points['汽车', '2026-10'] == '-1.9'
        if missing_types:
            assert '商品零售与餐饮的贡献' not in shown
            assert 'macro_demand_answer' not in result['questions'][0]
        else:
            answer = result['questions'][0]['macro_demand_answer']
            assert answer == verified_macro_answer(result, result['draft_report'])
            assert len(facts) == 24
            if merged_count is None:
                assert '商品零售与餐饮的贡献' in shown
            assert '商品零售同比由9月的1%降至10月的0.3%' in shown
            assert '餐饮收入同比由9月的2.1%降至10月的0.7%' in shown
            assert answer['judgment'] == '阶段性回升后回落'
            changed = deepcopy(content)
            fact = next(row for row in changed['draft']['facts'] if row['field'] == 'nbs_retail' and row['period'] == '2026-10')
            fact.update(raw_value='75', value=75.0)
            assert fact['id'] not in frozen_retail_refs(changed, changed['draft']['facts'])
            assert not logic_figure_plan(changed)
    finally:
        runtime.close_runtime()


def test_retail_reports_drag_and_support_when_components_move_in_opposite_directions(tmp_path):
    archive = ResearchArchive(tmp_path)
    runtime = ResearchAgent(archive, ROOT, offline=False, draft_first=True, require_argument_support=True)
    try:
        with (patch('researchhelper.engine.now', return_value=CUTOFF),
              patch('researchhelper.source_transport.official_html', side_effect=mocked_bulletins(
                  composition=True, latest_composition_rates=('-0.1', '4.6'))),
              patch('socket.socket.connect', side_effect=AssertionError('No external calls'))):
            task = runtime.create(RETAIL_QUESTION, research_mode='current')
            result = runtime.start(task['id'])
        content = archive.report(task['id'], 1)['content']
        assert result['ledger']['used']['model_calls'] == 0
        for profile in ('standard', 'detailed'):
            page = html.document_fromstring(design(content, ROOT, profile=profile)['html'])
            section, = page.xpath('.//section[@id="logic-2"]')
            text = section.text_content()
            assert '商品零售同比由9月的1%降至10月的-0.1%' in text
            assert '餐饮收入同比由9月的2.1%升至10月的4.6%' in text
            assert '商品零售拖累社零同比约0.1个百分点，餐饮拉动社零同比约0.5个百分点' in text
    finally:
        runtime.close_runtime()
