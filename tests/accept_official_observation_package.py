"""Retained exchange NAV and CSI weights in the actual App and independent Skill.

Research prose is an authored replay control. No provider/model request is made,
and the source files, historical studies and production Store remain unchanged.
"""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tests import ROOT
from researchhelper.etf_sources import parse_snapshot
from researchhelper.index_sources import parse_csi_workbook
from tests.accept_financial_subject_package import run as run_replay

SOURCES=[ROOT/'tests/fixtures/sse-510300-pcf-20261021.json',
         ROOT/'result/acceptance/csi-official-files-k3mznoa2/000300closeweight.xls']
nav_bytes,weight_bytes=(path.read_bytes() for path in SOURCES)
INPUTS=[dict(operation='etf_pcf',parameters=dict(ts_code='510300.SH'),
    snapshot=parse_snapshot(nav_bytes,'510300.SH','2026-10-27T00:00:00+08:00')),
    dict(operation='index_file',parameters=dict(catalog_id='retained-index-directory',entry_id='retained-weights',as_of=None),
        snapshot=dict(code=0,index_code='000300.SH',role='weights',
            parsed=parse_csi_workbook(weight_bytes,'000300.SH','weights'),
            original_base64=base64.b64encode(weight_bytes).decode(),original_sha256=hashlib.sha256(weight_bytes).hexdigest()))]
EXPECTED=dict(count=300,first=INPUTS[1]['snapshot']['parsed']['members'][0],last=INPUTS[1]['snapshot']['parsed']['members'][-1])
PROPOSAL=dict(title='ETF净值与指数权重观察',
    conclusion='基金单位净值与指数成分权重分别提供估值基准和组合暴露信息，观察日不同，不能直接拼成收益或套利判断。',
    logics=[dict(title='净值基准',analysis='按实际估值日观察单位净值，清单公告日不替代净值所属日；单个净值不能说明基金优劣。',data_refs=['D1']),
            dict(title='成分分布',analysis='完整成分权重用于识别集中程度和分散范围，沿用原始权重，不为使合计等于百分之百重新归一化。',data_refs=['D'+str(index) for index in range(2,302)]),
            dict(title='观察窗口',analysis='净值与成分截面分别按各自日期解释，后续价格变化仍需同日、同份额及费用条件，不能从不同日期的截面推导实现收益。',data_refs=['D1','D2','D301'])],
    risks=['指数文件和基金净值是留存观察，不代表当前持仓、实时净值或未来收益。'])


def seed(archive,task,good=True):
    from copy import deepcopy
    from researchhelper.contracts import fingerprint
    records=[]
    for value in INPUTS:
        value=deepcopy(value)
        records.append(dict(id='saved-'+value['operation'],kind='api',source='official',operation=value['operation'],
            task_id=task['id'],research_version=task['version'],status='成功待核验' if good else '返回结构异常',
            parameters=value['parameters'],snapshot=value['snapshot'],hash=fingerprint(value['snapshot']),
            request_hash=fingerprint(dict(source='official',operation=value['operation'],parameters=value['parameters'])),
            fixture_origin='retained_official_public_response'))
    task.update(synthetic=True,source_records=records)
    return archive.save(task)


def check_task(task,good=True):
    from decimal import Decimal
    from researchhelper.contracts import fingerprint
    assert task.get('delivery'),task.get('error')
    assert task['ledger']['used']['model_calls']==task['ledger']['used']['data_requests']==0
    facts=task['draft_report']['facts'];calculations=task['draft_report']['calculations']
    assert len(facts)==(301 if good else 0) and not calculations
    if good:
        nav=facts[0];weights=facts[1:]
        assert (nav['code'],nav['period'],nav['raw_value'],nav['unit'])==('510300.SH','2026-10-21','4.1856','元')
        assert len(weights)==300 and {row['period'] for row in weights}=={'2026-10-19'}
        assert sum(Decimal(str(row['raw_value'])) for row in weights)==Decimal('100.001')
        assert weights[0]['locator']==dict(member=0,field='weight')
        assert weights[-1]['locator']==dict(member=299,field='weight')
    for record in task['source_records']:assert fingerprint(record['snapshot'])==record['hash']
    return dict(facts=len(facts),calculations=len(calculations),originals=len(task['source_records']),report_saved=True)


def check_report(text,profile,good=True):
    import hashlib,json
    from lxml import html
    tree=html.document_fromstring(text);document=json.loads(tree.get_element_by_id('rh-publication-document').text)
    assert document['template']['id']=='report-'+profile
    assert len(document['dataset']['rows'])==(301 if good else 0)
    charts=[block for block in document['blocks'] if block['kind']=='chart']
    if good:
        assert charts
        if profile=='standard':assert len(tree.xpath('//main//tbody/tr'))<60
    return dict(rows=len(document['dataset']['rows']),charts=len(charts),
        dataset_sha256=hashlib.sha256(json.dumps(document['dataset'],ensure_ascii=False,sort_keys=True).encode()).hexdigest())


def frontend_fixture(index_code='000300.SH'):
    from researchhelper.contracts import fingerprint
    from researchhelper.draft_sources import observations,VERSION
    task=dict(id='official-browser-replay',version=1,input_hash='fixture',cutoff='2026-11-04T20:00:00+08:00',
        source_records=[],materials=[],draft_source_reader_version=VERSION)
    class Archive:
        def save(self,value):return value
    seed(Archive(),task)
    if index_code=='000852.SH':
        parsed=parse_csi_workbook((ROOT/'data/diagnostics/csi-cross-index-20261023/000852/weights.xls').read_bytes(),index_code,'weights',version=2)
        record=task['source_records'][1]
        record['snapshot'].update(index_code=index_code,parsed=parsed)
        record['hash']=fingerprint(record['snapshot'])
    task['draft_report']=dict(facts=observations(task))
    return task


def review_native_pdf(raw):
    import hashlib,io
    from pypdf import PdfReader
    from tests.accept_native_hidden_print import pdf_text_key
    pdf=PdfReader(io.BytesIO(raw));assert 1<=len(pdf.pages)<=2
    for page in pdf.pages:
        assert abs(float(page.mediabox.width)-595.28)<2 and abs(float(page.mediabox.height)-841.89)<2
    text=pdf_text_key(''.join(page.extract_text() or '' for page in pdf.pages))
    top=sorted(INPUTS[1]['snapshot']['parsed']['members'],key=lambda row:row['weight'],reverse=True)[:15]
    assert all(pdf_text_key(row['name']) in text for row in top)
    return dict(status='passed',pages=len(pdf.pages),a4=True,all_fifteen_labels_present=True,sha256=hashlib.sha256(raw).hexdigest())


def check_native_pdf(client,task_id,output):
    import base64,hashlib
    exported=client.call('/api/export',dict(task_id=task_id,profile='standard',format='pdf'))
    raw=base64.b64decode(exported['content_base64'],validate=True)
    assert hashlib.sha256(raw).hexdigest()==exported['sha256']
    (output/'native-standard.pdf').write_bytes(raw)
    review=review_native_pdf(raw)
    current=client.call('/api/tasks/'+task_id)
    assert current['ledger']['used']['model_calls']==current['ledger']['used']['data_requests']==0
    return review


CONFIGURATION=dict(output_folder='official-observation-ui-20261104',
    task_options=dict(question='留存回放：核对510300.SH净值与000300.SH成分权重',entry='混合',objects=['510300.SH','000300.SH'],research_mode='current'),
    proposal=PROPOSAL,seed=seed,check_task=check_task,check_report=check_report,
    worker_globals=dict(INPUTS=INPUTS),after_app=check_native_pdf,browser_script='tests/accept_official_source_browser.mjs',browser_options=dict(expected=EXPECTED))

if __name__=='__main__':
    before={path:hashlib.sha256(path.read_bytes()).hexdigest() for path in SOURCES}
    try:run_replay(CONFIGURATION)
    finally:assert all(hashlib.sha256(path.read_bytes()).hexdigest()==value for path,value in before.items())
