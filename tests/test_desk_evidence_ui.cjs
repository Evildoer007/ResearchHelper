/* Independent series contracts: no supplier, model, store or calculation. */
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const box={window:{},Set,Map,Date,BigInt};vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../products/app/frontend/ui/research-data.js'),'utf8'),box);
const D=box.window.RHResearchData;
const task=()=>({id:'current',version:2,source_records:[{id:'S',name:'原始记录'}],draft_report:{facts:['2026-10-26','2026-10-27','2026-10-28','2026-10-29'].flatMap((period,i)=>[{id:'P'+i,code:'TEST.SH',field:'close',raw_value:[0,-2,1.5,3][i],unit:'元',period,artifact_id:'S'},{id:'E'+i,code:'TEST.SH',field:'ths_pe_ttm_stock',raw_value:20+i/10,unit:'倍',period,artifact_id:'S'}])}});
const groups=t=>D.groups(D.observations(t.draft_report.facts),t);
const group=t=>groups(t)[0];
function historyTask(count){
 const t=task();
 t.draft_report.facts=Array.from({length:count},(_,i)=>['close','volume','amount'].map((field,m)=>({
  id:field+i,field,unit:['元','股','元'][m],code:'600519.SH',artifact_id:'S',raw_value:i*10+m,
  period:new Date(Date.UTC(2024,0,i+1)).toISOString().slice(0,10),axis_role:'time'
 }))).flat();
 return t;
}
test('original field labels are exact, scoped and do not translate arbitrary keys',()=>{
 const source={source:'ifind',operation:'cmd_history_quotation'};
 assert.equal(D.sourceFieldLabel(source,'close'),'收盘价');
 assert.equal(D.sourceFieldLabel(source,'time'),'交易日');
 assert.equal(D.sourceFieldLabel({...source,operation:'date_sequence'},'time'),'观测日期');
 assert.equal(D.sourceFieldLabel({...source,operation:'basic_data_service'},'ths_revenue_stock'),'营业收入');
 assert.equal(D.sourceFieldLabel({...source,source:'official'},'close'),'');
 assert.equal(D.sourceFieldLabel({...source,operation:'report_query'},'close'),'');
 assert.equal(D.sourceFieldLabel(source,'constructor'),'');
});
test('only long comparable histories open as trends in the workpaper',()=>{
 const t=historyTask(13);
 t.draft_report.facts=t.draft_report.facts.filter(f=>f.field==='close');
 const markup=()=>D.grid(group(t),t,{esc},{compact:true});
 assert.match(markup(),/data-default-view="chart"/);
 assert.doesNotMatch(D.grid(group(t),t,{esc}),/data-default-view="chart"/);
 const first=t.draft_report.facts[0];
 first.raw_value=null;
 assert.doesNotMatch(markup(),/data-default-view="chart"/);
 first.raw_value=0;
 t.draft_report.facts.forEach(f=>f.unit='未知');
 assert.doesNotMatch(markup(),/data-default-view="chart"/);
 t.draft_report.facts.forEach(f=>{f.unit='元';f.raw_value=1});
 assert.doesNotMatch(markup(),/data-default-view="chart"/);
});
test('long history uses one date index and keeps all originals in both directions',()=>{
 const t=historyTask(500),data=group(t),before=JSON.stringify(t);
 let reads=0;
 for(const item of data.items){
  const date=item.period;
  Object.defineProperty(item,'period',{get(){reads++;return date}});
 }
 const markup=D.grid(data,t,{esc},{compact:true});
 assert.ok(reads<=data.items.length*4,'repeated date scans: '+reads);
 assert.equal((markup.match(/data-observation=/g)||[]).length,1500);
 assert.equal((markup.match(/data-draft-source=/g)||[]).length,1500);
 assert.match(markup,/observation-scroll--history/);
 assert.ok(markup.indexOf('data-draft-source="close499"')<markup.indexOf('data-draft-source="close0"'));
 const trend=D.seriesData(data);
 assert.equal(trend.series[0].points[0].key,'draft:close0');
 assert.equal(trend.series[0].points.at(-1).key,'draft:close499');
 assert.equal(JSON.stringify(t),before);
 t.source_records[0].research_version=1;
 assert.doesNotMatch(D.grid(data,t,{esc}),/data-draft-source=/);
});
test('same-day duplicates, missing values and change links survive long tables',()=>{
 const t=historyTask(12),facts=t.draft_report.facts;
 facts.push({...facts.at(-3),period:facts.at(-3).period.replaceAll('-',''),id:'same-day',raw_value:29});
 facts.find(f=>f.id==='volume9').raw_value=null;
 const g=group(t),calculation={id:'delta',method:'raw_change_v1',data_refs:['close0','close11'],display:'1'};
 const markup=D.grid(g,t,{esc},{results:true,calculations:[calculation]});
 assert.equal(D.seriesData(g),null);
 assert.match(markup,/data-draft-calculation="delta"/);
 assert.match(markup,/data-draft-source="same-day"/);
 assert.match(markup,/data-draft-source="volume9"/);
 assert.match(markup,/未返回/);
 assert.doesNotMatch(markup,/data-evidence-series/);
});
test('a full-window column never borrows a one-day change or reverses its basis',()=>{
 const t=historyTask(20),g=group(t);
 const daily={id:'daily',method:'raw_change_v1',data_refs:['close18','close19']};
 const reversed={...daily,id:'reversed',data_refs:['close19','close0']};
 const complete={...daily,id:'whole',data_refs:['close0','close19']};
 const display=calculations=>D.grid(g,t,{esc},{results:true,calculations});
 assert.doesNotMatch(display([daily,reversed]),/期间变化/);
 const header=display([daily,reversed,complete]);
 assert.match(header,/data-draft-calculation="whole"/);
 assert.doesNotMatch(header,/data-draft-calculation="daily"|data-draft-calculation="reversed"/);
});
test('sparse requests keep distinct scopes and avoid a rectangular grid of empty cells',()=>{
 const t=historyTask(40);
 t.source_records=Array.from({length:10},(_,i)=>({id:'s'+i,source:'ifind',operation:'cmd_history_quotation'}));
 t.draft_report.facts.forEach((f,i)=>{f.artifact_id='s'+Math.floor(i/12)});
 const markup=D.grid(group(t),t,{esc});
 assert.equal((markup.match(/scope="rowgroup"/g)||[]).length,30);
 assert.equal((markup.match(/<tbody>/g)||[]).length,30);
 assert.equal((markup.match(/data-draft-source=/g)||[]).length,120);
 assert.doesNotMatch(markup,/observation-missing|data-evidence-series/);
});
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
test('market and valuation trends retain distinct units, values and source keys',()=>{
 const t=task(),[market,valuation]=groups(t);
 assert.equal(market.category,'market');assert.equal(valuation.category,'valuation');
 const [price]=D.seriesData(market).series,[multiple]=D.seriesData(valuation).series;
 assert.equal(price.unit,'元');assert.equal(multiple.unit,'倍');
 assert.equal(price.points[0].value,0);assert.equal(price.points[1].value,-2);
 assert.equal(price.points[2].raw,'1.5');assert.equal(price.points[2].key,'draft:P2');
 assert.equal(multiple.points[2].key,'draft:E2');
});
test('a recorded gap stays null and another category never supplies an omitted date',()=>{
 const t=task(),gap=t.draft_report.facts.find(f=>f.id==='P1');
 Object.assign(gap,{raw_value:null,axis_role:'time'});
 let data=D.seriesData(group(t));
 assert.equal(data.series[0].points[1],null);assert.equal(data.periods[1],gap.period);
 t.draft_report.facts=t.draft_report.facts.filter(f=>f!==gap);
 data=D.seriesData(group(t));
 assert.equal(data.periods.includes(gap.period),false);
});
test('unknown units stay unknown rather than becoming currency or multiples',()=>{
 const t=task();t.draft_report.facts.forEach(f=>delete f.unit);
 assert.equal(groups(t).length,2);
 for(const category of groups(t))assert.equal(D.seriesData(category).series[0].unit,'单位待核对');
});
test('ambiguous duplicate observations remain entirely in the source table',()=>{const t=task();t.draft_report.facts.push({...t.draft_report.facts[0],id:'other',raw_value:99});const g=group(t);assert.equal(D.seriesData(g),null);const html=D.grid(g,t,{esc});assert.match(html,/draft:other/);assert.doesNotMatch(html,/data-evidence-view/)});
test('invalid periods, two periods and unsafe integer magnitudes stay tables',()=>{for(const mode of ['date','count','number']){const t=task();if(mode==='date')t.draft_report.facts[0].period='2026-02-30';if(mode==='count')t.draft_report.facts=t.draft_report.facts.slice(0,4);if(mode==='number')t.draft_report.facts[0].raw_value='9007199254740993';assert.equal(D.seriesData(group(t)),null,mode)}});
test('different objects retain separate labels when the query has no code',()=>{const t=task();t.draft_report.facts=t.draft_report.facts.map((f,i)=>({...f,code:undefined,object:i%2?'对象B':'对象A',field:'close'}));const data=D.seriesData(group(t));assert.match(data.series[0].label,/对象A/);assert.match(data.series[1].label,/对象B/)});
test('every trend has version-bound original table actions',()=>{
 const t=task(),before=JSON.stringify(t);
 for(const category of groups(t)){
  const html=D.grid(category,t,{esc});
  assert.match(html,/data-evidence-key=/);assert.match(html,/data-evidence-view="chart"/);
  for(const item of category.items)assert.ok(html.includes('data-draft-source="'+item.fact.id+'" data-source-task="current" data-source-version="2"'));
  assert.equal((html.match(/data-observation=/g)||[]).length,4);
 }
 assert.equal(JSON.stringify(t),before);
});

const nav='ths_unit_nvnf_fund';
function market(){
 const days=['2026-10-12','2026-10-13','2026-10-14','2026-10-15','2026-10-16'];
 const codes='510300.SH',binding={indicator:nav,indiparams:['']};
 const request=(id,startdate,enddate,functionpara,indipara)=>({id,source:'ifind',operation:'date_sequence',
  parameters:{codes,startdate,enddate,functionpara,indipara}});
 return {id:'market',version:2,source_records:[
  request('S1','2026/10/12','20261013',{Fill:'Blank',block:'A'},[binding,{indicator:'volume',indiparams:[]}]),
  request('S2','2026-10-14','2026-10-16',{block:'A',Fill:'Blank'},[structuredClone(binding)]),
 ],draft_report:{facts:days.map((period,index)=>({id:'D'+index,code:codes,field:nav,label:'单位净值',
  raw_value:index,unit:'元',period,axis_role:'time',series_basis:'legacy-series',artifact_id:index<2?'S1':'S2'}))}};
}
const chartValues=data=>Array.from(data.series,row=>Array.from(row.points,point=>point?.value??null));

test('compatible retained requests share a trend across windows and field selections',()=>{
 const t=market();
 const data=D.seriesData(group(t));
 assert.deepEqual(chartValues(data),[[0,1,2,3,4]]);
 assert.equal(data.series[0].label,'单位净值');
 assert.equal(data.series[0].points[4].key,'draft:D4');
});

test('legacy series separate different field arguments and isolate unknown original parameters',()=>{
 const t=market();
 t.source_records[1].parameters.indipara[0].indiparams=['other'];
 const read=()=>D.seriesData(group(t));
 assert.deepEqual(chartValues(read()),[[0,1,null,null,null],[null,null,2,3,4]]);
 assert.notEqual(read().series[0].label,read().series[1].label);
 t.source_records[1].parameters.indipara[0].indiparams=null;
 assert.deepEqual(chartValues(read()),[[0,1,null,null,null],[null,null,2,3,4]]);
 assert.match(read().series[1].label,/请求口径未明确/);
 delete t.source_records[0].parameters.functionpara;
 assert.notEqual(read().series[0].label,read().series[1].label);
 assert.equal((D.grid(group(t),t,{esc}).match(/data-draft-source=/g)||[]).length,5);
});

test('explicit source gaps stay in the table and axis, and omitted days are not added',()=>{
 const t=market(),fact=t.draft_report.facts[2];
 fact.period='2026/10/14';
 fact.value=999;
 for(const raw of [null,'','-','--','N/A','null']){
  fact.raw_value=raw;
  const g=group(t),data=D.seriesData(g);
  assert.equal(data.periods[2],'2026-10-14');
  assert.deepEqual(chartValues(data),[[0,1,null,3,4]]);
  assert.match(D.grid(g,t,{esc}),/data-draft-source="D2"/);
 }
 t.draft_report.facts.splice(2,1);
 assert.equal(D.seriesData(group(t)).periods.includes('2026-10-14'),false);
});
