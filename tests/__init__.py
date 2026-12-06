"""Integration test namespace spanning the core, product and packaging suites."""
import gzip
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


def read_retained_export(path: Path):
    """Return the original bytes of a closed acceptance export."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        with gzip.open(path.with_suffix(path.suffix + '.gz'), 'rb') as stream:
            return stream.read()
