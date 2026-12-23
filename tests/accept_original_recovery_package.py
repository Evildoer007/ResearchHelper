"""Actual offline App and independent Skill recovery, report freeze and restart.

Transport receipts are explicitly synthetic. The real download/parser boundary,
shared engine, archive, HTTP handlers and packaged exports run without suppliers.
"""
import base64
import copy
import gzip
import hashlib
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def dataset(text, profile):
    from lxml import html
    tree = html.document_fromstring(text)
    data = json.loads(tree.get_element_by_id('rh-publication-document').text)
    assert data['profile'] == profile and tree.xpath('//main')
    return hashlib.sha256(json.dumps(data['dataset'], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def spec_for(task, record, label):
    from researchhelper.evidence import current_original_reference
    parts = record['snapshot'].get('material', record['snapshot'])['parts']
    if label == 'official-html':
        observed = next(row for row in parts if '数据观测日期' in row['text'])
        value = next(row for row in parts if '12.5%' in row['text'])
        extra = dict(value=12.5, raw_value=12.5, raw_token='12.5', raw_unit='%', conversion_factor=1)
        period, unit, obj, quote = '2026-09-30', '%', '合成样本指标', value['text']
        date_quote = observed['text']
    else:
        observed = value = parts[0]
        extra = {}
        period, unit, obj, quote = '2026-06-30', '不适用', '510300.SH', '2026 年第 2 季度报告'
        date_quote = '2026 年6 ⽉30 ⽇'
    return dict(id='recovered_fact', artifact_id=record['id'], object=obj, text=quote, period=period,
        nature='已实现事实', unit=unit, published_at=None, availability=current_original_reference(task, record),
        publication=dict(at=None, basis_ref=None, precision='未知', timezone='未知', certainty='未知',
                         basis='首次公开时间未知，仅核对合成样本当前版本'),
        record_locator=dict(part=value['locator'], period_part=observed['locator'], period_quote=date_quote),
        question_ids=['q1'], review=dict(question_ids=['q1'], allowed_natures=['已实现事实'],
            conditions=['仅核对本原件及明确观测日期'],
            reason='原件、主体、页段和观测日期对应', temporal_use='current_version'), **extra)


def host_for(task, record, label):
    return dict(evidence_specs=[spec_for(task, record, label)], data_requests=[], calculations=[], theses=[],
        answers={'q1': dict(answer='已核对原件中的资料及所属期间。', refs=['recovered_fact'],
                            counter_refs=[], calculation_refs=[])})


def check_recovery(before, after, label):
    from researchhelper.evidence import current_original_reference
    record = after['source_records'][-1]
    expected = ('official', 'release_original') if label == 'official-html' else ('ifind', 'filing_original')
    assert (record.get('source'), record.get('operation')) == expected
    assert record['status'] == '成功待核验' and after['ledger'] == before['ledger']
    reference = current_original_reference(after, record)
    assert reference and not reference['historical_availability_approved'] and not reference['event_causality_approved']
    assert reference['obtained_at'] == before['ledger']['dispatches'][-1]['download_receipt']['obtained_at']
    assert record['data_need_ids'] == ['source_for_q1'] and record['question_ids'] == ['q1']
    return record


def check_delivery(before, delivered, current, reports):
    assert delivered.get('delivery'), (delivered['status'], delivered.get('error'), delivered.get('gaps'))
    assert len(delivered['evidence']) == 1, dict(status=delivered['status'], gaps=delivered.get('gaps'),
        rejected=[{key:row.get(key) for key in ('id','rejection','source_check','applicability_check')} for row in delivered.get('rejected_evidence',[])])
    item = delivered['evidence'][0]
    assert item['source_check'] == item['applicability_check'] == '通过'
    assert item['artifact']['id'] == current['id']
    assert all(delivered['ledger']['used'][key] == before['ledger']['used'][key] for key in ('model_calls', 'data_requests'))
    return dict(status=delivered['status'], evidence=1, original_sha256=current['download_receipt']['original_hash'],
        obtained_at=current['obtained_at'], dataset_hashes={p:dataset(text,p) for p,text in reports.items()},
        new_model_calls=0, new_data_requests=0, frozen_digest=delivered['delivery']['digest'])


def restore_raw(archive, fixture):
    task = copy.deepcopy(fixture['task'])
    task['revision'] = 0
    archive.save(task)
    retained = fixture.get('retained_originals', [dict(original=fixture['original'], payload=fixture['payload'])])
    for item in retained:
        raw = item['original']
        identity = archive.retain_original(task, raw['kind'], raw['name'],
            base64.b64decode(item['payload'], validate=True), raw.get('directory'))
        assert identity == raw['id']
    return task, fixture['original']['id']


def skill_worker(installation, project, fixture_path):
    sys.path.insert(0, installation)
    from core.session import Session
    from researchhelper.contracts import fingerprint
    fixtures = json.loads(gzip.decompress(Path(fixture_path).read_bytes()))
    session = Session(project)
    results = {}
    try:
        for label, fixture in fixtures.items():
            task, original_id = restore_raw(session.archive, fixture)
            recovered = session.retry_original(task['id'], original_id)
            current = check_recovery(task, recovered, label)
            result = session.run(task['id'], **host_for(recovered, current, label))
            reports = {p:session.export(task['id'],profile=p).read_text() for p in ('standard','detailed')}
            results[label] = check_delivery(task, result, current, reports)
            repeated = session.retry_original(task['id'], original_id)
            assert fingerprint(repeated) == fingerprint(result) and not repeated.get('pending_source_records')
            results[label]['frozen_retry_unchanged'] = True
        session.agent.close_runtime()
        session = Session(project)
        for label, fixture in fixtures.items():
            current = session.status(fixture['task']['id'])
            assert current['delivery']['digest'] == results[label]['frozen_digest']
            for profile in ('standard','detailed'):
                assert dataset(session.export(current['id'],profile=profile).read_text(),profile) == results[label]['dataset_hashes'][profile]
        print(json.dumps(results,ensure_ascii=False),flush=True)
    finally:
        session.agent.close_runtime()


def make_fixtures():
    from tests.test_original_download_recovery import OriginalDownloadRecoveryTests
    result = {}
    for label in ('ifind-interrupted','ifind-limited','official-html'):
        case = OriginalDownloadRecoveryTests('test_download_receipt_survives_archive_reload_before_retry')
        case.setUp()
        try:
            task, ident = case.failed_official() if label == 'official-html' else case.failed_ifind(limited=label=='ifind-limited')
            receipt = task['ledger']['dispatches'][-1]['download_receipt']
            need = dict(id='source_for_q1', source=receipt['source'], operation=receipt['operation'],
                parameters=receipt['parameters'], question_ids=['q1'], selection_reason='核对合成原件的内容与所属日期')
            task['draft_source_attempts'] = [dict(binding=dict(task_id=task['id'], research_version=task['version'],
                input_hash=task['input_hash']), encoded=need, status='未取得')]
            raw, payload = case.agent.archive.original(task, ident)
            originals = []
            for item in case.agent.archive.retained_originals(task):
                metadata, content = case.agent.archive.original(task, item['id'])
                originals.append(dict(original=metadata, payload=base64.b64encode(content).decode()))
            result[label] = dict(task=task, original=raw, payload=base64.b64encode(payload).decode(),
                                 retained_originals=originals, synthetic_transport=True)
        finally:
            case.doCleanups()
    return result


def start_installed(runtime, selected):
    from tests.accept_native_workbench_render import OFFLINE_APP_SERVER_SANDBOX
    from install_app import recorded_manifest, signature, verify_bundle
    app = Path('/Applications/ResearchHelper.app')
    signature(app)
    verify_bundle(app, recorded_manifest(selected))
    runtime.record.update(backend_mode='installed_app', signature_verified=True, bundled_backend_isolated=True)
    policy = OFFLINE_APP_SERVER_SANDBOX
    for path in (ROOT/'core', ROOT/'modules', ROOT/'products', ROOT/'.skills', ROOT.parent/'OptionHelper',
                 ROOT.parent/'DataFetcher', Path('/opt/anaconda3'), Path.home()/'Library/Application Support/ResearchHelper'):
        policy += '(deny file-read* file-write* (subpath '+json.dumps(str(path))+'))'
    runtime.errors = (runtime.output/'backend.log').open('w')
    binary = app/'Contents/Resources/backend/researchhelper-server/researchhelper-server'
    runtime.process = subprocess.Popen(['/usr/bin/sandbox-exec','-p',policy,str(binary)], cwd=runtime.output,
        env=dict(PATH='/usr/bin:/bin', LANG='en_US.UTF-8', RESEARCHHELPER_STORE=str(runtime.output/'store'),
                 PYTHONDONTWRITEBYTECODE='1'), stdout=subprocess.PIPE, stderr=runtime.errors)
    with selectors.DefaultSelector() as selector:
        selector.register(runtime.process.stdout,selectors.EVENT_READ)
        assert selector.select(timeout=20)
        return json.loads(runtime.process.stdout.readline())['url']


def run(selected, output, *, installed=False):
    sys.path[:0] = [str(ROOT),str(ROOT/'packaging'),str(ROOT/'packaging/app/macos')]
    from core.bootstrap import configure_imports
    configure_imports()
    from accept_current import AppClient
    from build_current import verify_current_build
    from researchhelper.archive import ResearchArchive
    from researchhelper.contracts import fingerprint
    from tests.accept_native_workbench_render import RenderRuntime
    selected, output = Path(selected).resolve(), Path(output).resolve()
    output.mkdir(parents=True,exist_ok=True)
    candidate = verify_current_build(selected,ROOT)
    fixture_path = output/'fixtures.json.gz'
    if not fixture_path.exists():
        fixture_path.write_bytes(gzip.compress(json.dumps(make_fixtures(),ensure_ascii=False).encode(),mtime=0))
    fixtures = json.loads(gzip.decompress(fixture_path.read_bytes()))
    record = dict(status='failed',candidate=str(selected),installed_backend=installed,model_calls=0,
        real_data_requests=0,synthetic_transport=True,production_store_touched=False,native_window_opened=False)
    try:
        with tempfile.TemporaryDirectory(prefix='recovery-package-',dir=output) as work:
            work = Path(work); app_out=work/'app';app_out.mkdir()
            runtime = RenderRuntime(app_out,record,candidate_path=selected)
            try:
                base = start_installed(runtime,selected) if installed else runtime.start()
                client = AppClient(base);archive=ResearchArchive(app_out/'store');record['app']={}
                for label, fixture in fixtures.items():
                    fixture=copy.deepcopy(fixture);fixture['task']['owner_account']='admin'
                    task, original_id = restore_raw(archive,fixture)
                    route='/api/tasks/'+task['id']
                    if label == 'official-html':
                        pending = client.call(route).get('retained_originals', [])
                        assert original_id in {row['id'] for row in pending}
                        assert 'nbs-catalogue-page-0.html' not in {row['name'] for row in pending}
                    recovered=client.call(route+'/retry-original',dict(original_id=original_id))
                    assert not recovered.get('retained_originals'), 'Only genuinely unparsed originals should remain pending'
                    current=check_recovery(task,recovered,label)
                    mode={key:client.bootstrap['execution'][key] for key in ('mode','policy_version')}
                    client.call(route+'/start',dict(expected_execution=mode,host_result=host_for(recovered,current,label)))
                    until=time.monotonic()+45
                    while True:
                        result=client.call(route)
                        if result.get('delivery'):break
                        assert result['status']=='运行中' and time.monotonic()<until,(result['status'],result.get('error'))
                        time.sleep(.05)
                    reports={p:client.call(route+'/report?profile='+p,text=True) for p in ('standard','detailed')}
                    record['app'][label]=check_delivery(task,result,current,reports)
                    repeated=client.call(route+'/retry-original',dict(original_id=original_id))
                    assert fingerprint(repeated)==fingerprint(result) and not repeated.get('pending_source_records')
                    assert original_id not in {row['id'] for row in archive.retained_originals(repeated,pending_only=True)}
                    record['app'][label]['frozen_retry_unchanged']=True
            finally:
                runtime.stop()
            restarted = RenderRuntime(app_out, record, candidate_path=selected)
            try:
                base = start_installed(restarted, selected) if installed else restarted.start()
                resumed = AppClient.__new__(AppClient)
                resumed.base, resumed.cookie, resumed.token = base.rstrip('/'), '', ''
                resumed.token = resumed.call('/api/auth/status')['token']
                resumed.call('/api/auth/login', dict(account='admin', password='66666666', remember=False))
                for label, fixture in fixtures.items():
                    route = '/api/tasks/' + fixture['task']['id']
                    task = resumed.call(route)
                    assert task['delivery']['digest'] == record['app'][label]['frozen_digest']
                    assert all(task['ledger']['used'][key] == fixture['task']['ledger']['used'][key]
                               for key in ('model_calls', 'data_requests'))
                    for profile in ('standard', 'detailed'):
                        assert dataset(resumed.call(route+'/report?profile='+profile, text=True), profile) == record['app'][label]['dataset_hashes'][profile]
                record['app_restarted_without_new_calls'] = True
            finally:
                restarted.stop()
            if not installed:
                with zipfile.ZipFile(candidate['artifacts']['skill']['path']) as package:
                    package.extractall(work/'installation')
                installation=work/'installation/researchhelper'
                inventory={str(p.relative_to(installation)):hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in installation.rglob('*') if p.is_file()}
                worker=work/'worker.py';worker.write_bytes(Path(__file__).read_bytes())
                local_fixture=work/'fixture.json.gz';shutil.copyfile(fixture_path,local_fixture)
                policy='(version 1)(allow default)(deny network*)(deny file-write* (subpath '+json.dumps(str(installation))+'))'
                for path in (ROOT/'core',ROOT/'modules',ROOT/'products',ROOT/'tests',ROOT/'.skills',
                             ROOT.parent/'OptionHelper',ROOT.parent/'DataFetcher',Path.home()/'Library/Application Support/ResearchHelper'):
                    policy+='(deny file-read* file-write* (subpath '+json.dumps(str(path))+'))'
                process=subprocess.run(['/usr/bin/sandbox-exec','-p',policy,sys.executable,'-I','-B',str(worker),
                    'skill',str(installation),str(work/'project'),str(local_fixture)],cwd=work,
                    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'),capture_output=True,text=True,timeout=100)
                (output/'skill.log').write_text(process.stdout+process.stderr)
                assert process.returncode==0,'Inspect skill.log'
                record['skill']=json.loads(process.stdout)
                assert inventory=={str(p.relative_to(installation)):hashlib.sha256(p.read_bytes()).hexdigest()
                                   for p in installation.rglob('*') if p.is_file()}
                for label in fixtures:
                    assert record['app'][label]['dataset_hashes']==record['skill'][label]['dataset_hashes']
                record['skill_installation_readonly']=True
            record['status']='passed'
    finally:
        path=output/('installed-recovery.json' if installed else 'package-recovery.json')
        path.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(status=record['status'],receipt=str(path)),ensure_ascii=False),flush=True)
    return record


if __name__=='__main__' and len(sys.argv)>1 and sys.argv[1]=='skill':
    skill_worker(*sys.argv[2:])
