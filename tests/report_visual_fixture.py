"""Portable offline cases for report rendering. All three tasks are synthetic.

No live task, old delivery status, or output folder is required. The tests retain
real input precision where original captures exist. See fixtures/README.md.
"""
import json
from calendar import monthrange

from researchhelper.contracts import fingerprint
from researchhelper.draft_analysis import analyze
from researchhelper.draft_sources import observations
from researchhelper.drafts import compose, normalize_report, source_binding
from tests.market_observation_fixtures import (
    FIXED_FINANCIAL_RESPONSES, read_captures, retained_cpi_run,
)


def _task(entry, question, subject):
    return dict(id='layout-' + entry, version=1, input_hash=fingerprint(question), synthetic=True,
                cutoff='2026-10-31T23:00:00+08:00', source_records=[], materials=[], objects=[subject],
                entry=entry, intent='综合研究', question=question, draft_source_reader_version=7,
                questions=[], evidence=[], calculations=[], knowledge={}, gaps=[], tracking=[], theses=[])


def _record(task, operation, parameters, snapshot):
    request = dict(source='ifind', operation=operation, parameters=parameters)
    task['source_records'].append(dict(
        **request, id=f"input-{len(task['source_records']) + 1}", kind='api', task_id=task['id'],
        research_version=1, status='成功待核验', request_hash=fingerprint(request),
        hash=fingerprint(snapshot), snapshot=snapshot,
    ))


def _freeze(task, conclusion, arguments):
    facts = observations(task)
    task['draft_analysis'] = analyze(task, facts)
    logics = [dict(title=title, analysis=analysis, data_refs=[f'D{i}' for i in data],
                   calculation_refs=[f'A{i}' for i in calculations])
              for title, analysis, data, calculations in arguments]
    report = normalize_report(dict(title=task['question'], conclusion=conclusion,
                                   logics=logics, risks=['样本区间以外的变化或影响判断。']),
                              task, facts)
    task['draft_report'] = dict(report, facts=facts, calculations=task['draft_analysis']['results'],
                                source_binding=source_binding(task))
    return task


def financial_task(*, legacy=False):
    """Retain eight monetary observations. Parent profit is a separate synthetic pair."""
    records = read_captures(FIXED_FINANCIAL_RESPONSES.read_bytes(), grouped=True)
    task = _task('个股', '两期经营表现比较', '002594.SZ')
    if legacy:
        task.pop('draft_source_reader_version')
    fields = ('ths_revenue_stock', 'ths_operating_cost_stock', 'ths_np_stock',
              'ths_np_atoopc_stock', 'ths_ncf_from_oa_stock')
    for period, parent_profit in [('20250630', 15_500_000_000), ('20260630', 12_000_000_000)]:
        original = records['basic_data_service:' + period]['snapshot']['tables'][0]
        assert original['thscode'] == task['objects'][0] and fields[3] not in original['table']
        table = dict(original['table'], ths_np_atoopc_stock=[parent_profit])
        parameters = dict(codes=original['thscode'], indipara=[
            dict(indicator=field, indiparams=[period, '1']) for field in fields])
        snapshot = dict(errorcode=0, synthetic_test_response=True,
                        tables=[dict(thscode=original['thscode'], table={k: table[k] for k in fields})])
        _record(task, 'basic_data_service', parameters, snapshot)
    return task


def financial_report():
    return compose(frozen_financial_task())


def frozen_financial_task(*, legacy=False):
    return _freeze(financial_task(legacy=legacy), '收入与利润同比下行，经营现金流逆势增长。', [
        ('收入与利润', '营业成本降幅超过收入，收入成本差占比扩大。', range(1, 11), [1, 2, 3, 4, 5, 6, 7, 9, 10]),
        ('盈利能力', '收入成本差占比上升，净利润率却有所回落。', [1, 2, 3, 6, 7, 8], [1, 2, 3, 6, 7, 9, 10]),
        ('现金流与利润', '经营现金流上升，净利润下降，两者比值相应提高。', [3, 5, 8, 10], [3, 5, 8, 11]),
    ])


def macro_task():
    """Keep nine retained headline CPI values and add two simulated comparison columns."""
    saved, _ = retained_cpi_run()
    source, = [r for r in saved['source_records'] if r['operation'] == 'edb_service']
    raw, = source['snapshot']['tables']
    dates = [f'2026-{m:02}-{monthrange(2026, m)[1]}' for m in range(1, 10)]
    readings = dict(zip(raw['time'], raw['value'], strict=True))
    series = [
        ('M002826730', 'CPI:当月同比', [readings[d] for d in dates]),
        ('M002826732', 'CPI:食品:当月同比', [-2.7, -.1, .4, .5, -.6, -1.6, -1.5, -2.0, -1.7]),
        ('M002840897', 'CPI:消费品:当月同比', [.3, 1.1, .6, .2, .7, 1.1, .2, .8, 1.0]),
    ]
    task = _task('宏观', '物价与分项变化', '中国CPI')
    parameters = dict(source['parameters'], indicators=','.join(s[0] for s in series))
    release_times = dict(zip(raw['time'], raw['rtime'], strict=True))
    inputs = dict(source['snapshot']['inputParams'], zb_str=parameters['indicators'])
    # Match the string-encoded values of the retained EDB response, down to trailing zeroes.
    tables = [dict(id=[code], index_name=[name] * len(dates), time=dates,
                   rtime=[release_times[d] for d in dates], value=list(map(str, values)))
              for code, name, values in series]
    _record(task, 'edb_service', parameters,
            dict(errorcode=0, inputParams=inputs, tables=tables, synthetic_test_response=True))
    metadata = [dict(country='中国', dataSource='合成测试目录', displayId=code, endDate='20260930',
                     freq='M', id=code[1:], indexName=name, node='价格指数', startDate='20260131', unit='%')
                for code, name, _ in series]
    _record(task, 'search_edb', dict(query='合成宏观目录'),
            dict(text='```json\n' + json.dumps(metadata, ensure_ascii=False) + '\n```'))
    return task


def macro_report():
    return compose(_freeze(macro_task(), '总体与分项读数并不同步。', [
        ('总体物价', '总体同比涨幅在区间内波动。', range(1, 10), []),
        ('食品价格', '期末食品价格同比仍有降幅。', range(10, 19), []),
        ('消费品价格', '消费品同比增速较上月回升。', range(19, 28), []),
        ('分项差异', '食品与消费品走势分化，价格压力集中在部分品类。', range(1, 28), []),
    ]))


def quote_task():
    task = _task('个股', '五个交易日价格回顾', '00700.HK')
    dates = [f'2026-10-{d}' for d in range(26, 31)]
    # A legacy RMB-converted series, distinct from native HKD quotes.
    prices = [351.417312, 340.75, 335.97, 327.48736, 330.90]
    table = dict(thscode=task['objects'][0], time=dates, table=dict(close=prices))
    parameters = dict(codes=table['thscode'], indicators='close', startdate=dates[0],
                      enddate=dates[-1], functionpara={'Currency': 'RMB'})
    _record(task, 'cmd_history_quotation', parameters,
            dict(errorcode=0, synthetic_test_response=True, tables=[table]))
    return task


def quote_report():
    return compose(frozen_quote_task())


def frozen_quote_task():
    return _freeze(quote_task(), '区间股价回落，末日小幅反弹。', [
        ('区间表现', '股价先跌后升，末日收盘仍低于期初。', range(1, 6), []),
        ('回撤幅度', '第四个交易日收盘触及区间低点。', range(1, 6), []),
        ('低位反弹', '末日收盘高于前一日，短期跌幅收窄。', range(1, 6), []),
    ])
