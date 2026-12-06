"""Resolve optional original data-stage exports for retrospective acceptance tests."""
import hashlib
import os
from pathlib import Path
import unittest

from tests import ROOT


# Closed data-stage exports missing from the original acceptance matrices.
# A new typo, deleted current fixture, or malformed restore must fail visibly.
UNAVAILABLE_EXPORTS = frozenset({
    '0phl5uyo', '7id2abhz', 'a95v8yiw', 'ihk5e88d', 'l016_rsb',
    'mmuy0ffi', 'ngs7i1l6', 'pfoiaixv', 'ruwlnu8l', 'rwlr5xxw',
    'sa3t8xm3', 'spvikuhn', 'svv5eqtm', 'u2i3soxk', 'wbl3hv7c',
})


def historical_folder(name, receipt_sha256=None):
    """Supply missing original folders under RESEARCHHELPER_HISTORICAL_ACCEPTANCE_ROOT."""
    if Path(name).name != name or not name.startswith('autonomous-data-phase-'):
        raise ValueError(f'Unexpected historical data-stage folder: {name}')
    local = ROOT / 'result/acceptance' / name
    external = os.environ.get('RESEARCHHELPER_HISTORICAL_ACCEPTANCE_ROOT')
    candidates = [local] + ([Path(external) / name] if external else [])
    for folder in candidates:
        if folder.is_symlink() or folder.exists():
            if not folder.is_dir():
                raise AssertionError(f'Invalid historical archive directory: {folder}')
            if receipt_sha256 is not None:
                actual = hashlib.sha256((folder / 'receipt.json').read_bytes()).hexdigest()
                if actual != receipt_sha256:
                    raise AssertionError(f'Historical receipt digest mismatch: {folder}')
            return folder
    if name.removeprefix('autonomous-data-phase-') not in UNAVAILABLE_EXPORTS:
        raise FileNotFoundError(f'Expected retained data-stage archive: {local}')
    raise unittest.SkipTest(f'Missing original historical archive {name}. '
                            'Supply this folder under RESEARCHHELPER_HISTORICAL_ACCEPTANCE_ROOT.')
