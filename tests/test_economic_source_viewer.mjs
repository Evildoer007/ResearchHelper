/* Exercise retained iFinD cells through the real original-viewer DOM. */
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
import test from 'node:test';
import {fileURLToPath} from 'node:url';
const root=path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const script=await fs.readFile(path.join(root,'products/app/frontend/source-viewer.js'),'utf8');

test('retained originals keep the source field and row without modifying the snapshot',async t=>{
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-gpu']});
 try{
  const page=await browser.newPage();
  await page.route('**/*',route=>route.abort());
  await page.setContent('<main id="source"></main>');
  await page.addScriptTag({content:script});
  const record={kind:'api',source:'ifind',operation:'edb_service',snapshot:{errorcode:0,tables:[
   {id:['M002826730'],time:['2026-09-30','2026-08-31','2026-07-31'],value:['0.90',0,null],rtime:['2026-10-14 09:31:18','2026-09-09 09:31:29','2026-08-09 09:31:21'],index_name:['CPI:当月同比','CPI:当月同比','CPI:当月同比']}
  ]}};
  const mount=async (value=record,locator={},options={})=>{
   await page.evaluate(({record,locator,options})=>{
    window.retainedOriginal=structuredClone(record);
    window.originalFingerprint=JSON.stringify(record);
    window.RHSourceViewer.mount(document.querySelector('#source'),{record:window.retainedOriginal,version:1,locator,...options});
   },{record:value,locator,options});
  };
  const fields=()=>page.locator('.source-api-fields').innerText();
  await t.test('singleton ID and literal columns display as rows',async()=>{
   await mount();
   assert.equal(await page.locator('#source-row').getAttribute('max'),'3');
   assert.match(await fields(),/M002826730/);assert.match(await fields(),/0\.90/);
   assert.match(await fields(),/2026-10-14 09:31:18/);
   assert.doesNotMatch(await page.locator('#source').innerText(),/返回结构异常|不用于计算或投资判断/);
  });
  await t.test('keyboard row navigation preserves zero, null and source order',async()=>{
   await page.locator('#source-row').fill('2');await page.locator('#source-row').press('Tab');
   assert.match(await fields(),/2026-08-31/);assert.match(await fields(),/\b0\b/);
   await page.locator('[data-source-row=next]').click();
   assert.match(await fields(),/null/);assert.equal(await page.locator('[data-source-row=next]').isDisabled(),true);
   assert.equal(await page.evaluate(()=>JSON.stringify(window.retainedOriginal)===window.originalFingerprint),true);
  });
  await t.test('actual locator focuses the retained value',async()=>{
   await mount(record,{table:0,row:1,field:'value'});
   assert.equal(await page.locator('.source-field-target td').innerText(),'0');
   assert.equal(await page.locator('#source-row').inputValue(),'2');
   await page.locator('#source-row').fill('9');await page.locator('#source-row').press('Tab');
   assert.equal(await page.locator('#source-row').getAttribute('aria-invalid'),'true');
   assert.match(await fields(),/2026-08-31/);
  });
  await t.test('each original series remains independently reachable',async()=>{
   const multi=structuredClone(record);multi.snapshot.tables.push({id:'M999999999',time:['2026-12-31'],value:[987654321]});
   await mount(multi);await page.locator('#source-table').selectOption('1');
   assert.match(await fields(),/M999999999/);assert.match(await fields(),/987654321/);
   assert.equal(await page.locator('#source-row').getAttribute('max'),'1');
  });
  await t.test('misaligned columns disclose missing cells without inventing zero',async()=>{
   const malformed=structuredClone(record);malformed.snapshot.tables[0].value=['0.90'];
   await mount(malformed);assert.match(await page.locator('#source').innerText(),/返回结构异常/);
   await page.locator('[data-source-row=next]').click();assert.match(await fields(),/未提供/);
   await mount(malformed,{table:0,row:1,field:'value'});
   assert.match(await page.locator('.source-api-feedback').textContent(),/指定字段不存在/);
   assert.equal(await page.locator('.source-field-target').count(),0);
   await page.locator('[data-source-browse]').click();
   assert.equal(await page.locator('#source-row').inputValue(),'1');
   assert.equal(await page.locator('.source-field-target').count(),0);
  });
  await t.test('unknown operations do not reinterpret a flat economic shape',async()=>{
   await mount({...record,operation:'basic_data_service'});
   assert.equal(await page.locator('#source-row').isDisabled(),true);
   assert.match(await page.locator('#source').innerText(),/返回结构异常/);
  });
  await t.test('nested financial rows retain code and time',async()=>{
   await mount({kind:'api',source:'ifind',operation:'basic_data_service',snapshot:{errorcode:0,tables:[
    {thscode:'600519.SH',time:['2025-12-31'],table:{ths_revenue_stock:[120]}}
   ]}});
   assert.match(await fields(),/600519\.SH/);assert.match(await fields(),/2025-12-31/);assert.match(await fields(),/120/);
  });
  const quote=(time,table,operation='cmd_history_quotation')=>({kind:'api',source:'ifind',operation,
   snapshot:{errorcode:0,tables:[{thscode:'600519.SH',time,table}]}});
  const quoteFields=page.locator('.source-field-target td');
  await t.test('ETF market and NAV locations open the actual exchange row',async()=>{
   const quote={kind:'api',source:'official',operation:'etf_daily_quotes',parameters:{ts_code:'510300.SH'},
    snapshot:{code:'510300.SH',rows:[{row:40,day:'2026-11-19',close:'4.063',turnover:'19000000000'}]}};
   const nav={kind:'api',source:'official',operation:'etf_nav_history',parameters:{ts_code:'159925.SZ'},
    snapshot:{code:'159925.SZ',rows:[{row:1,day:'2026-11-20',nav:'3.96'},{row:2,day:'2026-11-19',nav:'3.9847'}]}};
   const locate=async (record,row,field)=>mount(record,{kind:'exchange_etf_trading_cell',row,field});
   await locate(quote,40,'etf_exchange_turnover');
   assert.equal(await quoteFields.textContent(),'19000000000');
   assert.match(await page.locator('.source-api-summary').textContent(),/交易所快照已留存/);
   await locate(nav,2,'etf_exchange_nav');
   assert.equal(await quoteFields.textContent(),'3.9847');
   assert.match(await fields(),/2026-11-19/);
   await locate(nav,3,'etf_exchange_nav');
   assert.match(await page.locator('.source-api-feedback').textContent(),/来源定位无效/);
   assert.equal(await quoteFields.count(),0);
  });
  await t.test('individual stock close uses the verified compact workspace view',async()=>{
   const operation='stock_daily_quotes',code='600000.SH',day='2026-12-03',close='10.3500';
   const verifiedStockQuote='d'.repeat(64),rows=[
    {row:0,day:'2026-12-02',close:null,turnover:'0'},{row:1,day,close,turnover:'547112969'}];
   const record={kind:'api',source:'official',operation,parameters:{ts_code:code},snapshot:{code,operation,
    response_sha256:verifiedStockQuote,rows}};
   const locator={kind:'exchange_stock_close_cell',table:0,row:1,field:'close'};
   const observation={code,period:day,field:'close',unit:'元/股',raw_token:close};
   await mount(record,locator,{observation,verifiedStockQuote});
   assert.equal(await quoteFields.innerText(),close);
   assert.match(await fields(),/收盘价（元.股）/);
   assert.match(await fields(),/2026-12-03/);
   await page.locator('[data-source-row=previous]').click();
   assert.match(await fields(),/null/);
   assert.equal(await quoteFields.count(),0);
   for(const [source,location,fact] of [[record,{...locator,row:0},observation],[record,locator,{...observation,unit:'元/份'}],
    [record,locator,{...observation,raw_token:'10.26'}]]) {
    await mount(source,location,{observation:fact,verifiedStockQuote});
    assert.equal(await quoteFields.count(),0);
    assert.match(await page.locator('.source-api-feedback').textContent(),/来源定位无效/);
   }
   for(const hash of [undefined,'c'.repeat(64)]){
    await mount(record,locator,{observation,verifiedStockQuote:hash});
    assert.equal(await quoteFields.count(),0);
    assert.equal(await page.locator('[data-source-browse]').count(),0);
    assert.match(await page.locator('.source-api-feedback').textContent(),/来源定位无效/);
   }
  });
  await t.test('official LPR reads the literal tenor and publication date from the retained response',async()=>{
   const params={start:'2026-09-01',end:'2026-10-31'};
   const original={head:{rep_code:'200'},data:{startDateCN:params.start,endDateCN:params.end,baseCurveCfgList:['1Y','5Y']},
    records:[{showDateCN:'2026-10-20','1Y':'3.00','5Y':'3.50'},{showDateCN:'2026-09-20','1Y':'3.01','5Y':'3.51'}]};
   const lpr={kind:'api',source:'official',operation:'lpr_history',parameters:params,snapshot:{original_text:JSON.stringify(original)}};
   for(const [row,field] of [[1,'1Y'],[0,'5Y']]){
    await mount(lpr,{kind:'lpr_quote',row,field});
    assert.equal(await page.locator('.source-field-target th').getAttribute('title'),field);
    assert.equal(await page.locator('.source-field-target td').textContent(),original.records[row][field]);
    assert.ok((await fields()).includes(original.records[row].showDateCN));
   }
   for(const locator of [{kind:'lpr_quote',row:2,field:'5Y'},{kind:'lpr_quote',row:0,field:'showDateCN'},
                         {kind:'other',row:0,field:'1Y'}]){
    await mount(lpr,locator);
    assert.equal(await page.locator('.source-field-target').count(),0);
   }
  });
  await t.test('Hong Kong daily quotes locate the original code, day and currency without the full file',async()=>{
   const day='2026-10-29',verifiedHkexQuote='e'.repeat(64),operation='hkex_mainboard_day_close';
   const row={table:0,row:90,code:'00700.HK',date:day,currency:'HKD',close:'377.60'};
   const record={kind:'api',source:'official',operation,parameters:{day,codes:[row.code],currency:'HKD'},
     snapshot:{day,original_sha256:verifiedHkexQuote,rows:[row]}};
   const locator={table:0,row:90,field:'close'},observation={code:row.code,period:day,field:'close',
     unit:'港元',currency:'HKD',raw_value:row.close};
   await mount(record,locator,{verifiedHkexQuote,observation});
   assert.equal(await quoteFields.innerText(),'377.60');
   assert.match(await fields(),/00700\.HK[\s\S]*2026-10-29[\s\S]*HKD[\s\S]*港元/);
   assert.equal(await page.locator('[data-source-row]:visible').count(),0);
   await mount(record,{...locator,field:'currency'},{verifiedHkexQuote,observation});
   assert.equal(await quoteFields.innerText(),'HKD');
   for(const [position,fact] of [[{...locator,row:0},observation],[{...locator,table:1},observation],
     [locator,{...observation,code:'02800.HK'}],[locator,{...observation,period:'2026-10-28'}],
     [locator,{...observation,currency:'CNY'}],[locator,{...observation,raw_value:'377.00'}]]){
    await mount(record,position,{verifiedHkexQuote,observation:fact});
    assert.equal(await quoteFields.count(),0);
   }
   for(const hash of [undefined,'a'.repeat(64)]){
    await mount(record,locator,{verifiedHkexQuote:hash,observation});
    assert.equal(await quoteFields.count(),0);
    assert.match(await page.locator('.source-api-summary').innerText(),/无法核对原值/);
   }
   const second={...row,code:'02800.HK',row:102,close:'23.90'};
   const multi={...record,parameters:{...record.parameters,codes:[row.code,second.code]},
    snapshot:{...record.snapshot,rows:[row,second]}};
   await mount(multi,{...locator,row:second.row},{verifiedHkexQuote});
   assert.equal(await quoteFields.innerText(),second.close);
   await page.locator('[data-source-row=previous]').click();
   assert.match(await fields(),/377\.60/);
   assert.equal(await quoteFields.count(),0);
   const cny={...record,parameters:{day,codes:[row.code],currency:'CNY'},
    snapshot:{...record.snapshot,rows:[{...row,currency:'CNY'}]}};
   await mount(cny,locator,{verifiedHkexQuote,observation:{...observation,currency:'RMB',unit:'人民币元'}});
   assert.match(await fields(),/CNY[\s\S]*人民币元/);
   assert.equal(await quoteFields.innerText(),row.close);
   await mount({...record,snapshot:{...record.snapshot,rows:[]}},{},{verifiedHkexQuote});
   assert.match(await page.locator('.source-api-summary').innerText(),/无所问币种的有效收盘/);
  });
  await t.test('event source viewer locates a close by the original table and row',async()=>{
   const prices={kind:'api',source:'official',operation:'hsi_close_history',snapshot:{rows:[
    {table:0,row:80,code:'HSTECH.HI',date:'2026-10-28',close:'5321.17'},
    {table:1,row:80,code:'HSI.HI',date:'2026-10-28',close:'26022.73'}
   ]}};
   await mount(prices,{table:1,row:80,field:'close'});
   assert.equal(await quoteFields.textContent(),'26022.73');
   assert.match(await fields(),/HSI\.HI/);
   await mount(prices,{table:0,row:79,field:'close'});
   assert.match(await page.locator('.source-api-feedback').textContent(),/来源定位无效/);
  });
  await t.test('Treasury observations bind CSV line, series, date and literal rate',async()=>{
   const snapshot={url:'https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS2%2CDGS10&cosd=2025-12-08&coed=2025-12-10',
    original_text:'observation_date,DGS2,DGS10\n2025-12-05,3.58,4.13\n2025-12-08,.,4.12\n2025-12-09,3.61,4.18\n'};
   const rates={kind:'api',source:'official',operation:'fed_h15_treasury_yields',parameters:{series:['DGS2','DGS10'],start:'2025-12-08',end:'2025-12-10'},snapshot};
   const loc={kind:'treasury_yield',row:3,field:'DGS2'},obs={field:'treasury_yield',code:'DGS2',period:'2025-12-09',raw_value:'3.61',unit:'%'};
   await mount(rates,loc,{observation:obs});assert.equal(await quoteFields.textContent(),'3.61');
   for(const [l,o] of [[{...loc,field:'DGS10'},obs],[{...loc,row:2},undefined],[loc,{...obs,period:'2025-12-08'}],[loc,{...obs,raw_value:'3.60'}]]){
    await mount(rates,l,{observation:o});assert.equal(await quoteFields.count(),0);
   }
  });
  await t.test('NFRA locates only a signed-off workbook cell for the displayed quarter',async()=>{
   const hash='a'.repeat(64),field='bank_sector_net_interest_margin';
   const rec={kind:'api',source:'official',operation:'nfra_bank_statistics',parameters:{stage:'table'},snapshot:{original_sha256:hash}};
   const cell={field,sheet:'商业银行季度',row:31,column:4,period:'2026-09-30',raw_ratio:'0.01413',raw_value:'1.41300',unit:'%'};
   const proof={original_sha256:hash,cells:[cell]},loc={kind:field,sheet:cell.sheet,row:31,column:4,raw_ratio:cell.raw_ratio};
   await mount(rec,{}, {verifiedWorkbook:proof});assert.match(await fields(),/0\.01413/);
   await mount(rec,loc,{verifiedWorkbook:proof,observation:cell});assert.equal(await quoteFields.textContent(),'1.41300');
   for(const [l,v,o] of [[loc,undefined,cell],[loc,{...proof,original_sha256:'b'.repeat(64)},cell],[{...loc,column:3},proof,cell],
     [{...loc,raw_ratio:'0.01414'},proof,cell],[loc,proof,{...cell,period:'2026-06-30'}],[loc,{...proof,cells:[cell,cell]},cell]]){
    await mount(rec,l,{verifiedWorkbook:v,observation:o});assert.equal(await quoteFields.count(),0);
   }
  });
  await t.test('Shanghai index reconciles the original decimal literal and market session',async()=>{
   const parameters={ts_code:'000300.SH',start:'2026-10-26',end:'2026-10-26'};
   const row={table:0,row:0,code:'000300.SH',date:parameters.start,close:'4103.5430'};
   const record={kind:'api',source:'official',operation:'mainland_index_close_history',parameters,
    snapshot:{url:'https://yunhq.sse.com.cn:32042/v1/sh1/dayk/000300?select=date%2Cclose&begin=-200&end=-1',rows:[row],original_text:'{"code":"000300","kline":[[20261026,4103.5430]]}'}};
   const loc={table:0,row:0,field:'close'};
   await mount(record,loc);assert.equal(await quoteFields.textContent(),row.close);
   for(const snapshot of [{...record.snapshot,rows:[{...row,close:'4103.5400'}]},{...record.snapshot,url:'https://invalid.example/'},
                           {...record.snapshot,rows:[row,row]}]){
    await mount({...record,snapshot},loc);assert.equal(await quoteFields.count(),0);
   }
   await mount(record,loc,{observation:{period:'2026-10-25'}});assert.equal(await quoteFields.count(),0);
  });
  await t.test('NBS locators use the exact source character span and bulletin month',async()=>{
   const quote='制造业PMI为49.3%',field='manufacturing_pmi',text='😀'+quote+'；'+quote;
   const material={kind:'material',source:'official',operation:'release_original',snapshot:{official_origin:{title:'2026年10月中国采购经理指数运行情况'},parts:[{locator:'段落1',text}]}};
   const start=[...text].length-[...quote].length,loc={kind:'nbs_monthly_bulletin_cell',field,part:'段落1',part_index:0,start,end:[...text].length,quote};
   const observation={period:'2026-10',field:'nbs_'+field};
   await mount(material,loc,{observation});assert.equal(await page.locator('mark').textContent(),quote);
   assert.equal(await page.locator('mark').evaluate(m=>m.previousSibling.textContent),'😀'+quote+'；');
   for(const [l,o] of [[{...loc,start:start-1},observation],[{...loc,part_index:1},observation],[loc,{...observation,period:'2026-09'}],[loc,{...observation,field:'nbs_cpi'}]]){
    await mount(material,l,{observation:o});assert.equal(await page.locator('mark').count(),0);
    assert.match(await page.locator('.source-api-feedback').innerText(),/来源定位无效/);
   }
  });
  await t.test('one-day historical quotation retains scalar string, zero and explicit null',async()=>{
   await page.addScriptTag({path:path.join(root,'products/app/frontend/ui/research-data.js')});
   const single=quote(['2026-10-14'],{close:'107.2500',open:0,low:null});
   for(const [field,literal] of [['close','107.2500'],['open','0'],['low','null']]){
    await mount(single,{table:0,row:0,field});
    assert.equal(await quoteFields.textContent(),literal);
    const heading=page.locator('.source-field-target th');
    assert.equal(await heading.getAttribute('title'),field);
    assert.equal(await heading.locator('.source-field-code').innerText(),field);
    assert.ok((await heading.innerText()).startsWith({close:'收盘价',open:'开盘价',low:'最低价'}[field]));
    assert.equal(await page.locator('#source-row').getAttribute('max'),'1');
    assert.equal(await page.locator('.source-api-feedback').textContent(),'');
    assert.match(await fields(),/2026-10-14/);
    assert.match(await page.locator('.source-api-summary').textContent(),/业务成功/);
   }
   assert.equal(await page.evaluate(()=>JSON.stringify(window.retainedOriginal)===window.originalFingerprint),true);
  });
  await t.test('an unaligned scalar is readable once and has no row locator',async()=>{
   const dates=['2026-10-13','2026-10-14'];
   const mixed=quote(dates,{close:[106,107],open:999,volume:[42]});
   await mount(mixed,{table:0,row:1,field:'close'});
   assert.equal(await quoteFields.textContent(),'107');
   assert.doesNotMatch(await page.locator('.source-api-fields > .table-wrap').textContent(),/999/);
   const separate=page.locator('.source-unbound-fields');
   await separate.locator('summary').click();
   assert.deepEqual(await separate.locator('td').allTextContents(),['999']);
   for(const field of ['open','volume']){
    await mount(mixed,{table:0,row:1,field});
    assert.match(await page.locator('.source-api-feedback').textContent(),/指定字段不存在/);
    assert.equal(await quoteFields.count(),0);
   }
   const sequence=quote(dates.slice(0,1),{ths_unit_nvnf_fund:4.28},'date_sequence');
   await mount(sequence,{table:0,row:0,field:'ths_unit_nvnf_fund'});
   assert.match(await page.locator('.source-api-feedback').textContent(),/指定字段不存在/);
   await page.locator('[data-source-browse]').click();
   assert.deepEqual(await separate.locator('td').allTextContents(),['4.28']);
   const noRows=quote([], {close:107});
   await mount(noRows,{table:0,row:0,field:'close'});
   await page.locator('[data-source-browse]').click();
   assert.equal(await page.locator('#source-row').isDisabled(),true);
   assert.deepEqual(await separate.locator('td').allTextContents(),['107']);
  });
  await t.test('a nested time field cannot overwrite the retained table date',async()=>{
   await mount(quote(['2026-10-14'],{close:107,time:['2026-10-31']}),{table:0,row:0,field:'close'});
   const time=page.locator('.source-api-fields th[title=time]');
   assert.deepEqual(await time.allTextContents(),['表级time','time']);
   assert.deepEqual(await time.locator('..').locator('td').allTextContents(),['2026-10-14','2026-10-31']);
   assert.equal(await quoteFields.textContent(),'107');
  });
  await t.test('catalogue links carry the same task and version as the retained original',async()=>{
   const catalogue={id:'catalogue',task_id:'doc-task',research_version:2,source:'official',operation:'release_catalog',
    snapshot:{entries:[{id:'release-1',title:'本版发布'},{id:'release-2',title:'旧版留存'}]}};
   const original={id:'original',task_id:'doc-task',research_version:2,source:'official',operation:'release_original',
    kind:'material',parameters:{catalog_id:catalogue.id,release_id:'release-1'},
    snapshot:{official_origin:{id:'release-1'},status:'已解析'}};
   const old={...original,id:'old-original',research_version:1,parameters:{catalog_id:catalogue.id,release_id:'release-2'},
    snapshot:{official_origin:{id:'release-2'},status:'已解析'}};
   await page.evaluate(({record,relatedRecords})=>window.RHSourceViewer.mount(document.querySelector('#source'),
    {record,version:2,relatedRecords}),{record:catalogue,relatedRecords:[original,old]});
   const button=page.locator('#source [data-source="original"]');
   assert.equal(await button.getAttribute('data-source-task'),'doc-task');
   assert.equal(await button.getAttribute('data-source-version'),'2');
   assert.equal(await page.locator('#source [data-source="old-original"]').count(),0);
  });
 }finally{await browser.close();}
});
