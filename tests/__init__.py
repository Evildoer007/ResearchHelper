"""Integration test namespace spanning the core, product and packaging suites."""
import gzip
import json
from pathlib import Path
from core.bootstrap import configure_imports

ROOT = configure_imports()
MACOS_APP_STORE = Path.home() / 'Library/Application Support/ResearchHelper/research-v1'
__path__ += [str(ROOT / folder) for folder in ('core/tests', 'products/app/tests', 'packaging/tests')]


def require_live_ifind_credentials(credentials=None, *, store=MACOS_APP_STORE):
    """Choose the same iFinD authentication route as the product."""
    from researchhelper.settings import DataSettings, ifind_credential_field

    if credentials is None:
        saved, _, _ = DataSettings(store).available_credentials(provider='ifind')
        credentials = saved['ifind']
    if isinstance(credentials, str):
        credentials = {'refresh_token': credentials}
    if not isinstance(credentials, dict) or set(credentials) - set(DataSettings.fields['ifind']):
        raise RuntimeError('iFinD验收凭据只支持Access Token或Refresh Token')
    tokens = {name: DataSettings._credential(credentials.get(name, '')) for name in DataSettings.fields['ifind']}
    selected = ifind_credential_field(tokens)
    if selected is not None:
        return {selected: tokens[selected]}
    if tokens['refresh_token']:
        raise RuntimeError('ResearchHelper的iFinD刷新令牌已过期，请保存可用的Refresh Token或Access Token')
    raise RuntimeError('本次真实iFinD验收需要ResearchHelper的Access Token或Refresh Token')


def retained_export_files(path: Path):
    """Resolve the physical files that must remain unchanged during a replay."""
    if path.is_file():
        return (path,)
    packed = path.with_suffix(path.suffix + '.gz')
    if packed.is_file():
        return (packed,)
    mapping = path.with_name('report-storage.json')
    if path.name == 'report.json' and mapping.is_file():
        return mapping, path.with_name('task.json.gz')
    raise FileNotFoundError(path)


def read_retained_json(path: Path):
    files = retained_export_files(path)
    if len(files) == 2:
        from maintenance.compact_acceptance import read_embedded_report
        return read_embedded_report(path.parent)
    return json.loads(_read_payload(files[0]))


def read_retained_export(path: Path):
    """Return original bytes, including the byte-verified report of a compacted case."""
    files = retained_export_files(path)
    if len(files) == 2:
        return json.dumps(read_retained_json(path), ensure_ascii=False, sort_keys=True, indent=2).encode()
    return _read_payload(files[0])


def _read_payload(source):
    if source.suffix == '.gz':
        with gzip.open(source, 'rb') as stream:
            return stream.read()
    return source.read_bytes()


def read_frozen_delivery(database, task_id, version):
    """Use the product decoder and integrity checks without creating or migrating a Store."""
    import sqlite3
    from contextlib import closing
    from researchhelper.archive import ResearchArchive

    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        class ReadOnlyArchive(ResearchArchive):
            def __init__(self):
                self.path = database

            def connect(self):
                return db

        return ReadOnlyArchive().report(task_id, version)
