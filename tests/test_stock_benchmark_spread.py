from copy import deepcopy
from unittest.mock import patch

import pytest

from researchhelper.draft_analysis import (
    STOCK_BENCHMARK_SPREAD, _stock_benchmark_pairs, formula_mathml,
)
from researchhelper.draft_numeric_review import _stock_benchmark_reading
from researchhelper.evidence_visuals import _window_changes
from researchhelper.numeric_integrity import draft_quantities, draft_quantity_scope
from researchhelper.publication_content import _publication_calculation_context


START = '2026-08-24'
END = '2026-11-24'
STOCK = '603855.SH'
INDEX = '000300.SH'
INDICATOR = 'M002845714'
WINDOW = START + '至' + END


def observation(ident, source, code, day, value, field, unit):
    return dict(id=ident, artifact_id=source, code=code, period=day, field=field,
                raw_value=value, value=float(value), unit=unit, series_basis=source)


def inputs(use_catalogue):
    task = dict(question=f'研究{STOCK}近3个月表现，并对照同期沪深300指数。',
                research_mode='current', cutoff='2026-11-24T16:00:00+08:00', stock_strategy_evidence_version=1)
    params = {'functionpara': {'CPS':'1', 'Currency':'RMB'}}
    quote = dict(source='ifind', operation='cmd_history_quotation', parameters=params)
    records = {'stock':quote, 'index':dict(source='ifind', operation='edb_service') if use_catalogue else quote}
    index_code = INDICATOR if use_catalogue else INDEX
    index_field = 'value' if use_catalogue else 'close'
    facts = [observation('D1', 'stock', STOCK, START, '15.95', 'close', '元'),
             observation('D2', 'stock', STOCK, END, '18', 'close', '元'),
             observation('D3', 'index', index_code, START, '4563.1266', index_field, '点'),
             observation('D4', 'index', index_code, END, '3963.8232', index_field, '点')]
    catalogue = [dict(displayId=INDICATOR, artifact_id='catalogue', snapshot_hash='b'*64,
                      indexName='沪深300指数', dataSource='上海证券交易所', freq='D', unit='点')]
    if use_catalogue:
        for row in facts[2:]:
            row['unit_reference'] = {'citations': [dict(artifact_id='catalogue', snapshot_hash='b'*64,
                                                        locator={'indicator_id':INDICATOR})]}
    changes = [dict(code=STOCK, method='raw_change_v1', period=WINDOW, data_refs=['D1','D2'])]
    return task, facts, records, changes, catalogue


@pytest.mark.parametrize('use_catalogue', (False, True))
def test_only_same_dated_stock_and_cash_index_endpoints_are_bound(use_catalogue):
    task, facts, records, changes, catalogue = inputs(use_catalogue)
    with patch('researchhelper.economic_sources.discovered_indicators', return_value=catalogue):
        (stock, anchors, title), = _stock_benchmark_pairs(task, facts, records, changes)
    assert stock == changes[0] and anchors == tuple(facts) and title == '沪深300指数'
    positions = {row['id']: [index] for index, row in enumerate(facts)}
    rows = [[row['code'], row['field'], row['period']] for row in facts]
    calculation = dict(method='raw_percentage_points_v1', comparison_kind=STOCK_BENCHMARK_SPREAD,
                       data_refs=list(positions), code=STOCK, period=WINDOW, benchmark_code=facts[-1]['code'])
    publication = _publication_calculation_context(calculation, positions, rows, draft=True)
    assert publication['comparison_kind'] == STOCK_BENCHMARK_SPREAD
    assert publication['base_period'] == START
    assert [row['label'] for row in publication['input_rows']] == [
        '标的基期收盘', '标的本期收盘', '基准基期收盘', '基准本期收盘',
    ]
    assert formula_mathml(calculation['method'], comparison_kind=STOCK_BENCHMARK_SPREAD).count('<mfrac>') == 2


def test_two_requested_benchmarks_keep_the_available_pair():
    task, facts, records, changes, catalogue = inputs(True)
    task['question'] += '同时对照同期上证综指。'
    with patch('researchhelper.economic_sources.discovered_indicators', return_value=catalogue):
        (_, anchors, title), = _stock_benchmark_pairs(task, facts, records, changes)
    assert anchors == tuple(facts) and title == '沪深300指数'


@pytest.mark.parametrize('issue', (
    'wrong_date','different_basis','conflicting_value','unmatched_catalogue','foreign_currency',
    'explicit_exclusion','total_return','early_cutoff','historical',
))
def test_no_relative_result_from_mismatched_or_unrequested_observations(issue):
    task, facts, records, changes, catalogue = inputs(True)
    if issue == 'wrong_date':
        facts[-1]['period'] = '2026-11-23'
    elif issue == 'different_basis':
        facts[-1]['series_basis'] = 'different_series'
    elif issue == 'conflicting_value':
        duplicate = deepcopy(facts[-1])
        facts.append(dict(duplicate, id='D5', raw_value='3900', value=3900))
    elif issue == 'unmatched_catalogue':
        catalogue[0]['dataSource'] = '第三方预测'
    elif issue == 'foreign_currency':
        facts[0]['currency'] = 'USD'
    elif issue == 'explicit_exclusion':
        task['question'] = f'研究{STOCK}近3个月表现，不比较同期沪深300指数。'
    elif issue == 'total_return':
        task['question'] = f'研究{STOCK}近3个月总回报，并对照同期沪深300全收益指数。'
    elif issue == 'early_cutoff':
        task['cutoff'] = END + 'T14:00:00+08:00'
    else:
        task['research_mode'] = 'historical'
    with patch('researchhelper.economic_sources.discovered_indicators', return_value=catalogue):
        assert list(_stock_benchmark_pairs(task, facts, records, changes)) == []


@pytest.mark.parametrize(('phrase', 'window', 'expected'), (
    ('同期沪深300指数下跌13.13%', WINDOW, 'A10'),
    ('同期沪深300指数下跌13.13%，个股跑赢25.99个百分点', WINDOW, 'A11'),
    ('同期沪深300指数下跌13.13%，个股跑输25.99个百分点', WINDOW, False),
    ('同期沪深300指数上涨13.13%', WINDOW, False),
    ('同期沪深300指数下跌13.12%', WINDOW, False),
    ('同期沪深300指数下跌13.13%', '2026-08-25至2026-11-24', False),
    ('同期上证综指下跌13.13%', WINDOW, False),
))
def test_public_prose_requires_the_recorded_index_period_and_direction(phrase, window, expected):
    benchmark = dict(id='A10', exact='-13.133613', unit='%')
    spread = dict(id='A11', benchmark_name='沪深300指数', benchmark_code=INDICATOR, code=STOCK,
                  exact='25.986277', unit='个百分点', window_start=START, window_end=END,
                  data_refs=['D1','D2','D3','D4'])
    numbers = list(draft_quantities(phrase))
    number = numbers[-1]
    statement = phrase[:number['start']]
    clause_prefix = statement.rsplit('，',1)[-1]
    reading = _stock_benchmark_reading(number, clause_prefix, statement, window+'，'+statement,
        draft_quantity_scope(phrase, number['start']), [spread], {('D3','D4'):benchmark})
    assert (reading['id'] if isinstance(reading, dict) else reading) == expected


def test_a_stock_spread_does_not_become_an_economic_series_chart():
    _, facts, _, _, _ = inputs(True)
    spread = dict(method='raw_percentage_points_v1', unit='个百分点', value=25.99, rows=facts)
    assert _window_changes([spread], set(), None, None) is None
