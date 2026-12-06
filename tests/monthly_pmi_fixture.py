"""Replay the exact retained September NBS PMI article and supplying directory."""
import base64
from copy import deepcopy
from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests import ROOT
from researchhelper.archive import ResearchArchive
from researchhelper.engine import ResearchAgent
from researchhelper.evidence import EvidenceCollector
from researchhelper.official_sources import catalogue_url, release_choices
from researchhelper.planning import input_fingerprint


@lru_cache(maxsize=1)
def _checkpoint():
    packed = (Path(__file__).parent / 'fixtures/nbs-manufacturing-pmi-202609.json.gz').read_bytes()
    assert hashlib.sha256(packed).hexdigest() == '7d058475b2ea5152fc32005555e33b4c2b89fff2e638c5823e78884abd77366e'
    fixture = json.loads(gzip.decompress(packed))
    pages = {}
    for name,url in [('catalogue',catalogue_url(fixture['page'])),('article',fixture['url'])]:
        record = fixture[name]
        raw = base64.b64decode(record['original_base64'], validate=True)
        assert hashlib.sha256(raw).hexdigest() == record['sha256']
        pages[url] = raw

    def transport(task, url, started, timeout, event, **kwargs):
        event.update(transport_isolated=True, network_request_started=True, network_worker_reaped=True)
        return pages[url]

    with TemporaryDirectory(prefix='rh-monthly-pmi-') as folder, patch(
            'socket.socket.connect', side_effect=AssertionError('No external calls')):
        agent = ResearchAgent(ResearchArchive(folder), ROOT, offline=True, require_argument_support=True)
        try:
            with patch('researchhelper.engine.now', return_value='2026-10-22T15:00:00+08:00'):
                task = agent.create('核对国家统计局制造业PMI读数与所属月份', entry='宏观',
                    objects=['中国制造业PMI'], research_mode='current', questions=[
                        dict(id='q1', kind='fact', question='原件使用什么统计口径？', evidence_needs=['统计口径']),
                        dict(id='q2', kind='fact', question='本期制造业PMI是多少？', evidence_needs=['当月制造业PMI读数'])])
            # Saved wire profile before methodless selectors and monthly anchors were introduced.
            policies = {'official_channels_version', 'original_number_reference_version',
                        'original_span_selection_version', 'original_quantity_qualifier_version', 'passage_context_version'}
            task = {key:value for key,value in task.items() if not key.endswith('_version') or key in policies}
            task['synthetic'] = True
            task['input_hash'] = input_fingerprint(task)
            collector = EvidenceCollector(offline=False)
            with patch('researchhelper.source_transport.official_html', side_effect=transport):
                directory = collector.external(task,'official','release_catalog',
                    dict(channel='nbs_release',page=fixture['page']),{})
                task['source_records'].append(directory)
                choice, = [row for row in release_choices(task) if row['title'] == fixture['title']]
                # This earlier wire saw html-1 paragraphs, before HTML metadata became separate parts.
                with patch('researchhelper.evidence.material_extract_version', return_value='html-1'):
                    original = collector.external(task,'official','release_original',
                        {key:choice[key] for key in ('catalog_id','release_id')},{})
                task['source_records'].append(original)
            assert original['snapshot']['hash'] == fixture['article']['sha256']
            return task
        finally:
            agent.close_runtime()


def monthly_pmi_task():
    return deepcopy(_checkpoint())
