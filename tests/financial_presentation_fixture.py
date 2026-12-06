"""Read the immutable financial presentation sample, independent of QA folders."""
import gzip
import hashlib
import json
from pathlib import Path

SOURCE = Path(__file__).resolve().parent / 'fixtures/financial-presentation.json.xz'
CONTENT_SHA256 = '7d51719f7bad23c11a14b230b587662bcb87f84427b92a4021b0c852d738c27b'
TASK_FIELDS_SHA256 = '00d7223e3cf0b7a2ec34321a124ce6d958ceeae6c33af5b9109a1006467c94e4'


def load_content(source=SOURCE):
    source = Path(source)
    raw = source.read_bytes()
    if source.suffix == '.xz':
        import lzma
        raw = lzma.decompress(raw)
    if source.resolve() == SOURCE.resolve() and hashlib.sha256(raw).hexdigest() != CONTENT_SHA256:
        raise AssertionError('Financial presentation fixture changed')
    return json.loads(raw)


def load_review_task():
    """Read the companion task fields and the matching frozen report observations."""
    raw = gzip.decompress(SOURCE.with_name('financial-presentation-task-fields.json.gz').read_bytes())
    if hashlib.sha256(raw).hexdigest() != TASK_FIELDS_SHA256:
        raise AssertionError('Financial review fixture changed')
    companion = json.loads(raw)
    content = load_content()
    return {**{name: content[name] for name in companion['report_fields']}, **companion['task_fields']}
