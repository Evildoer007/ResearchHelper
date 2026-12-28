"""Bind directory deliveries as strictly as installer files."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import zipfile
from source_snapshot import digest


DEMO_DELTA = 'researchhelper.demo-delta.v1'


def inventory_hash(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def directory_record(directory):
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise RuntimeError('Directory delivery is absent or is a symlink')
    files = {}
    for path in sorted(directory.rglob('*')):
        if path.is_symlink():
            raise RuntimeError('Directory delivery cannot contain symlinks')
        if path.is_file():
            files[path.relative_to(directory).as_posix()] = digest(path)
    if not files or 'manifest.json' not in files:
        raise RuntimeError('Directory delivery needs its own manifest')
    return {'path': str(directory), 'files': files, 'sha256': inventory_hash(files)}


def _demo_base(payload, name):
    """Only a named release file under the project's own demo can supply bytes."""
    rel = PurePosixPath(name)
    if (not rel.parts or rel.is_absolute() or rel.as_posix() != name or '..' in rel.parts
            or '\\' in name or ':' in name or payload.resolve() != payload
            or payload.parent.name != 'build-candidates' or payload.parent.parent.name != 'result'):
        raise RuntimeError('demo文件路径不属于本次构建')
    path = payload.parents[2] / 'demo' / name
    if path.resolve() != path or path.is_symlink():
        raise RuntimeError('demo文件路径不能经过链接')
    return path


def freeze_demo_delta(source, payload):
    """Store each changed blob once. Never write to the two live demo folders."""
    record = directory_record(source)
    archive = payload / 'demo-delta.zip'
    written = set()
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, expected in record['files'].items():
            if name == 'manifest.json' or expected in written:
                continue
            base = _demo_base(payload, name)
            if base.is_file() and digest(base) == expected:
                continue
            bundle.write(source / name, expected)
            written.add(expected)
    return dict(record, path=str(archive), layout=DEMO_DELTA, archive_sha256=digest(archive))


def _delta_member(record, name, bundle):
    payload = Path(record['path']).parent
    expected = record['files'][name]
    base = _demo_base(payload, name)
    if expected in bundle.namelist():
        data = bundle.read(expected)
    else:
        path = payload / 'demo-manifest.json' if name == 'manifest.json' else base
        if not path.is_file() or path.is_symlink():
            raise RuntimeError('demo缺少已登记文件：' + name)
        data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError('demo文件与本次清单不符：' + name)
    return data


def demo_member(record, name):
    """Read the frozen file for the sync staging area, never extract archive paths."""
    with zipfile.ZipFile(record['path']) as bundle:
        return _delta_member(record, name, bundle)


def _verify_delta(record, payload):
    path = Path(record['path'])
    files = record['files']
    if (path != payload / 'demo-delta.zip' or path.is_symlink() or not path.is_file()
            or 'manifest.json' not in files or inventory_hash(files) != record['sha256']
            or digest(path) != record['archive_sha256']):
        raise RuntimeError('demo差异包或文件清单已变化')
    with zipfile.ZipFile(path) as bundle:
        names = bundle.namelist()
        if len(set(names)) != len(names) or not set(names) <= set(files.values()):
            raise RuntimeError('demo差异包含重复或未登记的文件')
        for name in files:
            _delta_member(record, name, bundle)
    return record


def verify_directory(record, payload):
    path = Path(record['path'])
    payload = Path(payload).resolve()
    if record.get('layout') == DEMO_DELTA:
        return _verify_delta(record, payload)
    if not path.resolve().is_relative_to(payload) or path.resolve() == payload:
        raise RuntimeError('Directory delivery leaves candidate payload')
    actual = directory_record(path)
    if actual['files'] != record['files'] or actual['sha256'] != record['sha256']:
        raise RuntimeError('Directory delivery does not match its complete inventory')
    return actual
