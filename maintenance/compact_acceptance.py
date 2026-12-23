"""Compact one closed live QA workspace without changing its research result.

Customer reports and the original receipt stay readable. The exact task export
and private test Store are compressed and verified before redundant raw copies
are removed. Production research, current packages and unknown files are not
cleanup targets.
"""
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

from .retire_closed_test_stores import referenced_cases

ROOT = Path(__file__).resolve().parents[1]
CLOSED = {'已完成', '部分完成', '失败', '已取消'}


def require_unreferenced_case(directory, root):
    if referenced_cases(root, (directory.name,)):
        raise ValueError('验收目录仍被回归引用，保留原路径')


_RESTORE = ('从task.json.gz读取pending_content，使用UTF-8、ensure_ascii=False、'
            'sort_keys=True和indent=2写出JSON，不追加换行。')


def _report_chunks(content):
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, indent=2)
    for part in encoder.iterencode(content):
        yield part.encode('utf-8')


def _embedded_report(task):
    content = task.get('pending_content')
    if not isinstance(content, dict):
        return None, None
    checksum = hashlib.sha256()
    for chunk in _report_chunks(content):
        checksum.update(chunk)
    return content, checksum.hexdigest()


def read_embedded_report(directory):
    """Read a deduplicated QA report without writing another copy to disk."""
    directory = Path(directory)
    mapping, archive = directory/'report-storage.json', directory/'task.json.gz'
    if any(p.is_symlink() or not p.is_file() for p in (mapping, archive)):
        raise ValueError('缺少验收报告映射或原任务存档')
    info = json.loads(mapping.read_bytes())
    expected = info.get('sha256')
    if (info.get('report_stored_in') != archive.name or info.get('key') != 'pending_content'
            or not isinstance(expected, dict) or not expected.get('report.json')
            or digest(archive, compressed=True) != expected.get('task.json')):
        raise ValueError('验收报告映射与原任务存档不一致')
    with gzip.open(archive, 'rb') as source:
        task = json.load(source)
    content, checksum = _embedded_report(task)
    if task.get('status') != info.get('research_status') or checksum != expected['report.json']:
        raise ValueError('无法从验收任务逐字恢复报告')
    return content


def _unused_export(path):
    opened = subprocess.run(['/usr/sbin/lsof', '-nP', '--', str(path)], capture_output=True, timeout=15)
    if opened.returncode not in (0, 1) or opened.stdout.strip():
        raise ValueError('导出文件仍被进程使用，未清理')


def _stage_exports(directory, staged, record):
    """Stage exact JSON bytes. Only a report recoverable from the verified task may be omitted."""
    task, report = directory/'task.json', directory/'report.json'
    targets = ('task.json.gz', 'report.json.gz', 'report-storage.json')
    if any(os.path.lexists(directory/name) for name in targets):
        raise ValueError('不覆盖已有的导出存档或恢复映射')
    files = [task] + ([report] if os.path.lexists(report) else [])
    hashes = {}
    for source in files:
        if source.is_symlink() or not source.is_file():
            raise ValueError('验收导出须为普通文件')
        _unused_export(source)
        hashes[source.name] = digest(source)
    for source in files:
        packed = staged/(source.name+'.gz')
        with source.open('rb') as incoming, gzip.open(packed, 'wb', compresslevel=6) as outgoing:
            shutil.copyfileobj(incoming, outgoing)
        if digest(packed, compressed=True) != hashes[source.name]:
            raise ValueError('压缩后导出与原值不一致，未清理')
        if source != task:
            continue
        with gzip.open(packed, 'rb') as stream:
            snapshot = json.load(stream)
        status = snapshot.get('status')
        if (not record.get('task_id') or snapshot.get('id') != record['task_id'] or status not in CLOSED
                or status != record.get('research_status', status)):
            raise ValueError('导出不是本次已关闭任务')
        if 'report.json' in hashes and _embedded_report(snapshot)[1] == hashes['report.json']:
            mapping = dict(research_status=status, report_stored_in=packed.name, key='pending_content',
                           sha256=hashes, restore=_RESTORE)
            (staged/'report-storage.json').write_text(json.dumps(mapping, ensure_ascii=False, indent=2))
            break
        del snapshot
    return hashes, [name for name in targets if (staged/name).exists()]


def _publish_exports(directory, staged, hashes, targets, protected):
    # Commit the complete restore path before removing either input.
    for name, expected in {**protected, **hashes}.items():
        source = directory/name
        if name in hashes:
            _unused_export(source)
        if source.is_symlink() or not source.is_file() or digest(source) != expected:
            raise ValueError('验收文件发生变化，保留原件')
    for name in targets:
        os.link(staged/name, directory/name)
    for name in hashes:
        (directory/name).unlink()


def _restore_note(targets):
    if 'report-storage.json' in targets:
        return 'task.json.gz保留完整任务。报告与原件逐字节一致，可用read_embedded_report读取。' + _RESTORE
    return '对应的json.gz解压可逐字恢复原始JSON。'


def compact_closed_exports(directory, *, root=ROOT):
    """Compress verified closed JSON exports without touching a busy Store.

    A failed source-freeze check remains a failure. Byte-preserving export
    compression does not upgrade it, and never reads or removes the database.
    """
    root,directory=Path(root).resolve(),Path(directory)
    if (not directory.is_absolute() or directory.is_symlink() or directory.resolve()!=directory
            or directory.parent!=root/'result/acceptance'
            or not directory.name.startswith(('one-sentence-research-','autonomous-data-phase-'))):
        raise ValueError('仅压缩本项目已关闭验收的导出文件')
    require_unreferenced_case(directory, root)
    receipt=directory/'receipt.json'
    if receipt.is_symlink():raise ValueError('验收回执不是普通文件')
    record=json.loads(receipt.read_text())
    if record.get('production_unchanged') is not True or record.get('status') in ('running','preparing','executing'):
        raise ValueError('验收尚未关闭，未压缩导出')
    closed=(record.get('owned_runtime_closed') is True if directory.name.startswith('autonomous-data-phase-')
            else all(record.get(k) is True for k in ('service_stopped','browser_stopped',
                'temporary_credentials_cleared','temporary_execution_policy_disabled')))
    if not closed:raise ValueError('验收运行进程未确认回收')
    summary_path = directory/'export-compaction.json'
    if os.path.lexists(summary_path):
        raise ValueError('不覆盖既有导出压缩回执')
    protected = {p.name: digest(p) for p in (receipt, directory/'report.html') if p.is_file()}
    with tempfile.TemporaryDirectory(prefix='.compact-exports-', dir=directory) as temporary:
        staged = Path(temporary)
        hashes, targets = _stage_exports(directory, staged, record)
        before = sum((directory/name).stat().st_size for name in hashes)
        require_unreferenced_case(directory, root)
        _publish_exports(directory, staged, hashes, targets, protected)
    after = sum((directory/name).stat().st_size for name in targets)
    result = dict(status='closed_exports_compressed_verified', original_files_sha256=hashes,
                  before_bytes=before, compressed_bytes=after, saved_bytes=before-after,
                  store_touched=False, study_reopened=False, original_acceptance_status=record['status'],
                  restoration=_restore_note(targets))
    summary_path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def require_unused_store(store, root):
    if not store.exists():
        return
    if not store.is_dir() or store.stat().st_dev != root.stat().st_dev:
        raise ValueError('测试库不是本卷普通目录，未清理')
    opened = subprocess.run(['/usr/sbin/lsof', '+D', str(store)],
        capture_output=True, timeout=15)
    if opened.returncode not in (0, 1) or opened.stdout.strip():
        raise ValueError('测试库仍被进程使用，未清理')


def digest(path, *, compressed=False):
    value = hashlib.sha256()
    opener = gzip.open if compressed else open
    with opener(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            value.update(chunk)
    return value.hexdigest()


def compact_case(directory, *, root=ROOT):
    root, directory = Path(root).resolve(), Path(directory)
    if (not directory.is_absolute() or directory.is_symlink() or directory.resolve() != directory
            or directory.parent != root/'result/acceptance'
            or not directory.name.startswith('one-sentence-research-')):
        raise ValueError('仅压缩本项目独立验收任务，不处理生产库或任意目录')
    require_unreferenced_case(directory, root)
    if any(path.is_symlink() for path in directory.rglob('*')):
        raise ValueError('验收目录包含软链接，未清理')
    receipt = directory/'receipt.json'
    record = json.loads(receipt.read_text())
    required = ('service_stopped', 'browser_stopped', 'mount_detached',
        'temporary_credentials_cleared', 'temporary_execution_policy_disabled', 'production_unchanged')
    if (record.get('status') != 'collected_for_independent_review'
            or record.get('research_status') not in CLOSED
            or any(record.get(key) is not True for key in required)
            or 'temporary Store is empty' not in record.get('browser', {}).get('checks', [])):
        raise ValueError('仅处理已关闭、已回收且明确从空白测试库发起的验收')
    if any((directory/'store').rglob('*.secret')):
        raise ValueError('临时凭据尚未清除，未归档')
    require_unused_store(directory/'store', root)
    store_archive = directory/'test-store.zip'
    if store_archive.exists() or (directory/'compaction.json').exists():
        raise ValueError('不覆盖既有压缩记录')
    kept = {name:digest(directory/name) for name in ('receipt.json','report.html','browser-receipt.json')
            if (directory/name).is_file()}
    with tempfile.TemporaryDirectory(prefix='.compact-', dir=directory) as temporary:
        temporary = Path(temporary)
        export_hashes, targets = _stage_exports(directory, temporary, record)
        before = sum((directory/name).stat().st_size for name in export_hashes)
        removed = list(export_hashes)
        store = directory/'store'
        files = sorted(path for path in store.rglob('*') if path.is_file()) if store.is_dir() else []
        hashes = {path.relative_to(store).as_posix():digest(path) for path in files}
        if files:
            packed_store = temporary/'test-store.zip'
            with zipfile.ZipFile(packed_store, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as package:
                for path in files:
                    package.write(path, path.relative_to(store).as_posix())
            with zipfile.ZipFile(packed_store) as package:
                if package.testzip() is not None or set(package.namelist()) != set(hashes):
                    raise ValueError('临时库归档不完整，未清理')
                for name, value in hashes.items():
                    if hashlib.sha256(package.read(name)).hexdigest() != value or digest(store/name) != value:
                        raise ValueError('临时库发生变化，未清理')
        require_unreferenced_case(directory, root)
        if files:
            os.link(packed_store, store_archive)
        _publish_exports(directory, temporary, export_hashes, targets, kept)
        if files:
            if (any(path.is_symlink() for path in store.rglob('*'))
                    or {path.relative_to(store).as_posix() for path in store.rglob('*') if path.is_file()} != set(hashes)
                    or any(digest(store/name) != value for name,value in hashes.items())):
                raise ValueError('压缩期间测试库发生变化，保留原库与已校验归档')
            require_unused_store(store, root)
            before += sum(path.stat().st_size for path in files)
            shutil.rmtree(store)
            removed.append('store')
        screenshot = directory/'reschat.png'
        if screenshot.is_file():
            before += screenshot.stat().st_size
            screenshot.unlink()
            removed.append('reschat.png')
    if any(digest(directory/name) != value for name,value in kept.items()):
        raise ValueError('保留的报告或原回执发生变化')
    after = sum((directory/name).stat().st_size for name in targets)
    if files:
        after += store_archive.stat().st_size
    summary = dict(status='compacted_verified', task_id=record['task_id'], research_status=record['research_status'],
        original_task_sha256=export_hashes['task.json'], preserved_files=kept, removed_raw_copies=removed,
        original_report_sha256=export_hashes.get('report.json'),
        before_bytes=before, compressed_bytes=after, saved_bytes=before-after,
        research_reopened=False, report_rewritten=False, financial_quality_accepted=False,
        restoration=_restore_note(targets) + ('test-store.zip可恢复本次测试库。' if files else ''))
    (directory/'compaction.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def compact_data_phase(directory, *, root=ROOT):
    """Archive a closed independent data-phase test, preserving its failures."""
    root,directory=Path(root).resolve(),Path(directory)
    if (not directory.is_absolute() or directory.is_symlink() or directory.resolve()!=directory
            or directory.parent!=root/'result/acceptance' or not directory.name.startswith('autonomous-data-phase-')):
        raise ValueError('仅处理本项目明确的独立取数验收')
    require_unreferenced_case(directory, root)
    if any(path.is_symlink() for path in directory.rglob('*')):
        raise ValueError('测试目录含链接，未清理')
    receipt=json.loads((directory/'receipt.json').read_text())
    task_path=directory/'task.json';task=json.loads(task_path.read_text())
    if (receipt.get('scope')!='autonomous_source_kernel_data_phase' or receipt.get('status')=='running'
            or any(receipt.get(key) is not True for key in ('owned_runtime_closed','production_unchanged','source_unchanged'))
            or receipt.get('supplied_plan') is not False or receipt.get('supplied_evidence') is not False
            or task.get('status') not in CLOSED or task.get('id')!=receipt.get('task_id')
            or task['status']!=receipt.get('task_status')):
        raise ValueError('不是已关闭并已回收的独立取数验收')
    store=directory/'store';archive=directory/'raw-qa.zip';summary_path=directory/'compaction.json'
    if archive.exists() or summary_path.exists() or any(store.rglob('*.secret')):
        raise ValueError('不覆盖归档，也不归档未清除的凭据')
    require_unused_store(store,root)
    files=[task_path]+sorted(path for path in store.rglob('*') if path.is_file())
    hashes={path.relative_to(directory).as_posix():digest(path) for path in files}
    before=sum(path.stat().st_size for path in files)
    protected={path:digest(path) for path in directory.glob('*.json') if path!=task_path}
    with tempfile.TemporaryDirectory(prefix='.compact-data-',dir=directory) as temporary:
        packed=Path(temporary)/'raw-qa.zip'
        with zipfile.ZipFile(packed,'w',zipfile.ZIP_LZMA) as package:
            for path in files:package.write(path,path.relative_to(directory).as_posix())
        with zipfile.ZipFile(packed) as package:
            if package.testzip() is not None or set(package.namelist())!=set(hashes):
                raise ValueError('取数验收归档不完整')
            if any(hashlib.sha256(package.read(name)).hexdigest()!=value for name,value in hashes.items()):
                raise ValueError('取数验收压缩前后不一致')
        if (any(path.is_symlink() for path in store.rglob('*'))
                or {'task.json'}|{path.relative_to(directory).as_posix() for path in store.rglob('*') if path.is_file()}!=set(hashes)
                or any(digest(directory/name)!=value for name,value in hashes.items())):
            raise ValueError('取数测试库发生变化，保留原件')
        require_unused_store(store,root)
        require_unreferenced_case(directory, root)
        os.replace(packed,archive)
        if store.exists():shutil.rmtree(store)
        task_path.unlink()
    if any(digest(path)!=value for path,value in protected.items()):raise ValueError('原验收摘要发生变化')
    summary=dict(status='compacted_verified',task_id=task['id'],task_status=task['status'],
        files_sha256=hashes,archive_sha256=digest(archive),before_bytes=before,
        compressed_bytes=archive.stat().st_size,saved_bytes=before-archive.stat().st_size,
        financial_approval=False,study_reopened=False,restoration='raw-qa.zip解压可恢复原始task.json与本次测试库。')
    summary_path.write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    return summary
