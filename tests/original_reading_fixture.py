"""Frozen financial and synthetic fund originals for offline source-reading tests."""
from copy import deepcopy
from functools import lru_cache
import gzip
import hashlib
from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests import ROOT
from researchhelper.archive import ResearchArchive
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import EvidenceCollector, IFIND_REPORT_FIELDS
from researchhelper.model_presentation import restore
from researchhelper.planning import input_fingerprint
from researchhelper.source_reader import binding, read


FUND_CODES = ('510300.SH', '159919.SZ', '510500.SH', '159915.SZ')
TRACKING = ('以标的指数沪深300为跟踪对象。', '本基金跟踪沪深300。',
            '标的指数为中证500。', '标的指数是创业板指数。')


@lru_cache(maxsize=1)
def _retained_financial_original():
    raw = (ROOT / 'tests/fixtures/financial-original.json.gz').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == '64e6a11743e89d97445d48792b0f883f8fadf6abcf87d70ffc7b8401261ad9dc'
    return json.loads(gzip.decompress(raw))


def load_retained_financial_original():
    """Give each test an independent copy of the verified source package."""
    return deepcopy(_retained_financial_original())


def retained_financial_task(**policy_versions):
    """Replay the same original and selection with the requested policy flags."""
    retained = _retained_financial_original()
    task = deepcopy(retained['task'])
    for policy, version in policy_versions.items():
        if version is None:
            task.pop(policy, None)
        else:
            task[policy] = version
    task['input_hash'] = input_fingerprint(task)
    original = retained['reading']
    with patch('socket.socket.connect', side_effect=AssertionError('Offline original replay')):
        bundle = read(task, deepcopy(original['selection']), binding(task), original['artifact_ids'])
    task['reasoning_state']['reading'] = {'bundle': bundle}
    return task


def extraction_gateway_payload(messages):
    """Inspect the actual gateway's regular or compact JSON body."""
    document = json.loads(messages[-1]['content'])
    if document.get('format') == 'researchhelper.table_input':
        return restore(document)
    return document


def _document(index, *, dense):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas

    code = FUND_CODES[index]
    sections = [
        f'合成基金定期材料{code}，仅供离线测试。\n'
        f'基金代码：{code}\n交易代码：{code[:6]}\n'
        '报告期2026年1月1日至2026年6月30日。\n发布日期2026年7月21日。',
        f'投资标的\n{TRACKING[index]}\n'
        '风险提示：指数成份调整期间可能扩大跟踪偏离。',
        '管理费按前一日基金资产净值的0.15%年费率计提。\n'
        '托管费按前一日基金资产净值的0.05%年费率计提。',
    ]
    if dense:
        sectors = ('制造业', '金融业', '消费品', '公用事业', '信息技术')
        for group, heading in enumerate(sectors, 1):
            lines = [f'{heading}持仓明细，单位人民币元。']
            for position in range(1, 33):
                value = 950000 + index * 15000 + group * 4400 - position * 930
                weight = f'{1 + (value % 80) / 100:.2f}'
                shares = 12000 + group * 220 - position * 68
                lines.append(f'模拟证券{position}，持有{shares:,}股，期末公允价值{value:,}元，'
                             f'占基金净资产{weight}%。'
                             '同一发行人持仓合并列示，盘后估值调整计入当期基金净资产。')
            sections.append('\n'.join(lines))
    stream = BytesIO()
    font = 'STSong-Light'
    pdfmetrics.registerFont(UnicodeCIDFont(font))
    paper = canvas.Canvas(stream, pagesize=(1000, 800), invariant=1)
    for section in sections:
        paper.setFont(font, 12)
        for index, line in enumerate(section.splitlines()):
            paper.drawString(30, 760 - index * 19, line)
        paper.showPage()
    paper.save()
    return stream.getvalue()


def _attach_filings(task, codes, *, dense):
    rows = {code: dict(reportDate='2026-07-21', thscode=code, secName=f'合成基金{index+1}',
        ctime=None, reportTitle='合成样本半年度报告', seq='reading_'+code[:6],
        pdfURL=f'https://static.cninfo.com.cn/finalpage/synthetic-reading-{code[:6]}.pdf')
        for index, code in enumerate(codes)}
    documents = {row['pdfURL']:_document(index, dense=dense)
                 for index, row in enumerate(rows.values())}
    params = dict(functionpara={}, beginrDate='2026-07-01', endrDate='2026-07-31',
                  outputpara=','.join(field+':Y' for field in IFIND_REPORT_FIELDS))
    collector = EvidenceCollector(offline=False)

    def catalogue(current, request, timeout, event):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        return dict(errorcode=0, tables=[deepcopy(rows[json.loads(request.data)['codes']])])

    def download(current, url, timeout, event, source_id=None):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        return documents[url]

    with (patch.object(collector, '_http_json', side_effect=catalogue),
          patch.object(collector, '_download_original', side_effect=download)):
        for code, row in rows.items():
            links = dict(question_ids=[question['id'] for question in task['questions']])
            directory = collector.external(task, 'ifind', 'report_query', dict(params, codes=code),
                                           {'access_token':'OFFLINE_TEST'})
            task['source_records'].append(dict(directory, **links))
            original = collector.external(task, 'ifind', 'filing_original',
                dict(catalog_id=directory['id'], source_id=row['seq']), {})
            task['source_records'].append(dict(original, **links))


@lru_cache(maxsize=2)
def _task(dense):
    with TemporaryDirectory(prefix='rh-reading-test-') as folder, patch(
            'socket.socket.connect', side_effect=AssertionError('Offline source-reading fixture')):
        agent = ResearchAgent(ResearchArchive(folder), ROOT, offline=True, require_argument_support=True)
        try:
            codes = FUND_CODES if dense else FUND_CODES[:2]
            question = f'核对合成样本{"、".join(codes)}的ETF跟踪标的指数与费率。'
            questions = [dict(id='index', kind='comparison', question='这些ETF跟踪哪些标的指数？',
                evidence_needs=['逐份确认基金代码与跟踪标的指数'])]
            if dense:
                questions.append(dict(id='fee', kind='comparison', question='比较上半年管理费与托管费。',
                    evidence_needs=['管理费年费率', '托管费年费率', '费用的共同计提基础', '列示报告期及交易代码'],
                    method_needs=['fee_difference_v2']))
            with patch('researchhelper.engine.now', return_value='2026-08-01T18:00:00+08:00'):
                task = agent.create(question, entry='ETF', objects=list(codes), research_mode='current',
                                    questions=questions)
            task['synthetic'] = True
            agent._adopt_method_knowledge(task)
            _attach_filings(task, codes, dense=dense)
            return task
        finally:
            agent.close_runtime()


def original_task(*, dense=False, concept_reading=False, concept_navigation=True):
    task = deepcopy(_task(dense))
    # This suite covers the bundled-original selector of saved tasks. Newer
    # per-original requests use a different transport, tested separately.
    task.pop('independent_original_selections_version', None)
    if not concept_reading:
        task.pop('original_concept_reading_version', None)
    if not concept_navigation:
        task.pop('original_concept_navigation_version', None)
    task['input_hash'] = input_fingerprint(task)
    records = [record for record in task['source_records'] if record['kind']=='filing']
    requests = [dict(artifact_id=record['id'], snapshot_hash=record['hash'], queries=[],
        parts=[dict(part=part['locator'], start=0, end=len(part['text']))
               for part in record['snapshot']['material']['parts']],
        question_ids=[question['id'] for question in task['questions']], reason='逐段核对原文与期间')
        for record in records]
    task.setdefault('reasoning_state', {})['reading'] = {
        'bundle': read(task, requests, binding(task), [record['id'] for record in records]),
    }
    return task
