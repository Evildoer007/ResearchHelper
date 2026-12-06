const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const sandbox={window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../products/app/frontend/ui/research-data.js'),'utf8'),sandbox);
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../products/app/frontend/ui/desk-sources.js'),'utf8'),sandbox);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ctx={esc,sourceRecordName:r=>r.name,sourceRecordButtons:t=>t.source_records.map(r=>'<button data-source="'+esc(r.id)+'">'+esc(r.name)+'</button>').join(''),unverifiedProposal:(_t,r)=>r,processDetails:()=>'<h2>实际执行计划</h2><p>运行账本</p>'};
const render=t=>sandbox.window.RHDeskViews.sources({source_records:[],...t},ctx);
test('draft values and original links precede collapsed process',()=>{
 const html=render({source_records:[{id:'a',name:'财务快照'}],draft_report:{facts:[{id:'f',code:'600000',label:'营业收入',period:'2025',raw_value:0,unit:'元',artifact_id:'a'}]}});
 assert.ok(html.indexOf('营业收入')<html.indexOf('实际执行计划'));
 assert.match(html,/data-source="a"/);assert.match(html,/>0<\/button>/);assert.match(html,/>2025<\/time>/);
 assert.match(html,/<details[^>]*data-reading-key="source-process"[^>]*>/);assert.doesNotMatch(html,/<details[^>]*\bopen\b/);
});
test('a single document category leads with its own heading and keeps the originals action when available',()=>{
 const task={source_records:[],evidence:[{id:'E1',text:'采购价格变化',value:10,unit:'%',period:'2026-07'}]};
 const html=render(task);
 assert.match(html,/<h2 class="sr-only">研究数据<\/h2><section[^>]+data-category="documents"><h3>公告与材料<\/h3>/);
 assert.match(html,/data-evidence="E1"/);
 const withOriginals=sandbox.window.RHDeskViews.sources(task,{...ctx,hasOriginals:true});
 assert.match(withOriginals,/<header[^>]+desk-data-heading[^>]*>[\s\S]*?data-action="original-files"/);
 assert.match(render({}),/<header[^>]+desk-data-heading/);
});
test('missing units remain explicit without verification claims',()=>{
 const html=render({draft_report:{facts:[{id:'x',label:'收入',value:120,raw_unit:'',unit:'元'}]}});
 assert.match(html,/单位待核对/);assert.match(html,/期间未记录/);assert.doesNotMatch(html,/data-draft-source=/);
 assert.doesNotMatch(html,/核验通过|已核验|>元</);
});
test('a retained original is not a verified fact; empty tasks stay usable',()=>{
 const html=render({source_records:[{id:'a',name:'已下载公告'}]});
 assert.match(html,/原始资料/);assert.doesNotMatch(html,/已纳入证据|核验通过/);
 assert.match(render({}),/取得的数据和材料会显示在这里/);assert.doesNotMatch(render({}),/阻断|禁止/);
});
test('unverified excerpts, escaping and distinct periods survive',()=>{
 const html=render({evidence:[{id:'a',text:'<script>',value:2,unit:'%',period:'2024'}],rejected_evidence:[{id:'b',text:'收入',value:3,unit:'%',period:'2025',rejection:'公开时间缺失'}]});
 assert.match(html,/&lt;script&gt;/);assert.match(html,/2024/);assert.match(html,/2025/);assert.match(html,/待核验/);assert.match(html,/data-evidence="b"/);
});

test('a partial source still shows its real linked observations',()=>{
 const html=render({source_records:[{id:'a',name:'财务快照'}],draft_source_issues:[{artifact_id:'a',partial:true,reason:'部分行不对应请求'}],draft_report:{facts:[{id:'D1',code:'600519.SH',label:'营业收入',period:'20251231',raw_value:100,unit:'元',artifact_id:'a'}]}});
 assert.match(html,/1条关联记录/);assert.doesNotMatch(html,/未用于报告/);assert.match(html,/data-source="a"/);
});
test('a partial response with no usable observations is not described as linked',()=>{
 const html=render({source_records:[{id:'a',name:'财务快照'}],draft_source_issues:[{artifact_id:'a',partial:true}],draft_report:{facts:[]}});
 assert.match(html,/未用于报告/);assert.doesNotMatch(html,/条关联记录/);assert.match(html,/data-source="a"/);
});
test('a fully excluded response cannot become used merely through stale associations',()=>{
 const html=render({source_records:[{id:'a',name:'财务快照'}],draft_source_issues:[{artifact_id:'a',partial:false}],draft_report:{facts:[{id:'D1',label:'营业收入',raw_value:100,artifact_id:'a'}]}});
 assert.match(html,/未用于报告/);assert.doesNotMatch(html,/1条关联记录/);
});

test('fund NAV uses its own business heading',()=>{
 const html=render({source_records:[{id:'a',name:'上交所ETF申赎清单',source:'official',operation:'etf_pcf'}],draft_report:{facts:[{id:'D1',code:'510300.SH',field:'unit_nav',label:'单位净值',period:'2026-10-21',raw_value:'4.1856',unit:'元',artifact_id:'a'}]}});
 assert.match(html,/data-category="fund"><h3>基金与指数<\/h3>/);
 assert.match(html,/aria-label="基金净值数据对照"/);
});


test('adopted inherited values show their previous version without claiming a new fetch',()=>{
 const html=render({id:'task',version:2,source_records:[{id:'a',task_id:'task',research_version:2,retained_from_version:1,name:'财务快照'}],draft_report:{facts:[{id:'D1',label:'营业收入',raw_value:100,artifact_id:'a'}]}});
 assert.match(html,/沿用版本1，1条关联记录/);assert.doesNotMatch(html,/已刷新|最新取数/);
});
test('an unadopted old original stays accessible and is distinguished from a new response',()=>{
 const html=render({id:'task',version:2,source_records:[{id:'a',task_id:'task',research_version:2,retained_from_version:1,name:'旧财务快照'},{id:'b',task_id:'task',research_version:2,name:'本次财务快照'}],draft_report:{facts:[{id:'D1',label:'营业收入',raw_value:101,artifact_id:'b'}]}});
 assert.match(html,/版本1留存，未关联研究数值/);assert.match(html,/1条关联记录/);assert.match(html,/data-source="a"/);assert.match(html,/data-source="b"/);
});
test('a cited text original is associated with its research logic even without numeric rows',()=>{
 const original={id:'a',task_id:'task',research_version:2,retained_from_version:1,name:'合成合作纪要'};
 const task={id:'task',version:2,materials:[original],draft_report:{facts:[],logics:[{title:'合作条件',source_refs:['a','a']}]}};
 const html=render(task);
 assert.match(html,/沿用版本1，研究逻辑引用/);
 assert.equal((html.match(/data-source="a"/g)||[]).length,1);
 assert.doesNotMatch(html,/未关联研究数值|已核验/);
 const oldDraft={...task,draft_report:{...task.draft_report,research_version:1}};
 assert.match(render(oldDraft),/版本1留存，未关联研究数值/);
 assert.doesNotMatch(render(oldDraft),/研究逻辑引用/);
});
test('an excerpt opens its exact source with task and evidence binding',()=>{
 const task={id:'task',version:2,materials:[{id:'a',task_id:'task',research_version:2,name:'合成合作纪要'}],
  evidence:[{id:'e',text:'须完成验收。',artifact_id:'a',record_locator:{part:'P1'}}]};
 const html=render(task);
 assert.match(html,/class="source-excerpt"[\s\S]*data-source="a" data-source-evidence="e" data-source-task="task" data-source-version="2"/);
 assert.doesNotMatch(render({...task,materials:[]}),/data-source-evidence="e"/);
});

test('all eight registered company financial fields share the financial section',()=>{
 const fields=['ths_revenue_stock','ths_operating_cost_stock','ths_np_stock','ths_np_atoopc_stock','ths_ncf_from_oa_stock','ths_account_receivable_stock','ths_inventory_stock','ths_accounts_payable_stock'];
 const html=render({source_records:[{id:'finance',name:'iFinD基础数据',source:'ifind',operation:'basic_data_service'}],draft_report:{facts:fields.map((field,index)=>({id:'D'+index,code:'002594.SZ',field,label:field,period:'2026-06-30',raw_value:index+1,artifact_id:'finance',unit:'原始单位待核对'}))}});
 assert.equal((html.match(/data-category="financial"><h3>财务<\/h3>/g)||[]).length,1);
 const task={source_records:[{id:'finance',name:'财务快照'}]};const data=sandbox.window.RHResearchData;
 const groups=data.groups(data.observations(fields.map((field,index)=>({id:'D'+index,field,code:'002594.SZ',raw_value:index+1,artifact_id:'finance'}))),task);
 assert.equal(groups.length,1);assert.equal(groups[0].items.length,8);
});
test('quote currency is displayed without filling unknown or missing units',()=>{
 const fact={id:'D1',code:'0700.HK',source:'ifind',field:'close',label:'收盘价',period:'2026-10-30',raw_value:328.3386,artifact_id:'price',unit:'元',currency:'RMB',unit_reference:{kind:'registered_field',registry:'ifind.cmd_history_quotation',family:'price',field:'close',currency_parameter:'RMB'}};
 const task={source_records:[{id:'price',name:'iFinD历史行情',source:'ifind',operation:'cmd_history_quotation'}],draft_report:{facts:[fact]}};
 assert.match(render(task),/人民币元/);
 for(const change of [{currency:undefined},{unit:'点'},{raw_unit:''},{unit_reference:null}]){
  const html=render({...task,draft_report:{facts:[{...fact,...change}]}});assert.doesNotMatch(html,/人民币元/);
 }
});

test('candidate and identity originals retain links without irrelevant numeric warnings',()=>{
 const record={id:'candidates',kind:'api',source:'ifind',operation:'smart_stock_picking',status:'成功待核验',name:'iFinD候选发现',parameters:{searchstring:'证券行业股票',searchtype:'stock'}};
 let html=render({source_records:[record,{id:'identity',kind:'api',source:'ifind',operation:'get_thscode',status:'成功待核验',name:'iFinD证券代码查询'}]});
 assert.match(html,/data-source="candidates"/);assert.match(html,/data-source="identity"/);assert.doesNotMatch(html,/未关联研究数值|未用于报告|条关联记录/);
 assert.doesNotMatch(html,/<div class="source-library-period">/);
 html=render({id:'task',version:2,source_records:[{...record,retained_from_version:1}]});
 assert.match(html,/版本1留存/);assert.doesNotMatch(html,/版本1留存，<|未关联研究数值|沿用版本/);
});
test('failed navigation still exposes exclusion and preserves its original',()=>{
 const html=render({source_records:[{id:'candidate',kind:'api',source:'ifind',operation:'smart_stock_picking',status:'返回结构异常',name:'候选查询'}],draft_source_issues:[{artifact_id:'candidate',reason:'返回列未对齐'}]});
 assert.match(html,/未用于报告/);assert.match(html,/data-source="candidate"/);assert.doesNotMatch(html,/核验通过|条关联记录/);
});
test('financial queries and forged discovery labels cannot hide unused numeric originals',()=>{
 const html=render({source_records:[{id:'financial',kind:'api',source:'ifind',operation:'smart_stock_picking',status:'成功待核验',name:'财务查询',parameters:{searchstring:'600519.SH2025年年报营业收入',searchtype:'stock'},financial_query_contract:{query_kind:'object_discovery'}}]});
 assert.match(html,/未关联研究数值/);assert.match(html,/data-source="financial"/);
});
test('matching API requests share a visible label and keep each original and reporting scope',()=>{
 const periods=['2024-12-31','2025-12-31'],types=['1','2'],fields=['ths_revenue_stock','ths_np_atoopc_stock'];
 const source_records=periods.map((period,index)=>({id:'financial'+index,kind:'api',source:'ifind',
  operation:'basic_data_service',name:'iFinD 基础数据',
  parameters:{codes:'600519.SH',indipara:fields.map(indicator=>({indicator,indiparams:[period,types[index]]}))}}));
 const facts=periods.flatMap((period,index)=>fields.map(field=>({id:field+index,field,period,period_basis:'请求D报告期',
  code:'600519.SH',artifact_id:source_records[index].id,raw_value:12,unit:'元'})));
 const html=render({id:'test',version:2,source_records,draft_report:{facts}});
 const library=html.slice(html.indexOf('class="source-library desk-disclosure"'),html.indexOf('class="source-process'));
 assert.equal((library.match(/<h4>iFinD<\/h4>/g)||[]).length,1);
 assert.equal((library.match(/<strong>公司财务<\/strong>/g)||[]).length,1);
 assert.equal((library.match(/class="source-library-open"/g)||[]).length,2);
 assert.match(library,/data-source="financial0" data-source-task="test" data-source-version="2"[\s\S]*?<time datetime="2024-12-31">2024-12-31<\/time>[\s\S]*?请求合并报表/);
 assert.match(library,/data-source="financial1" data-source-task="test" data-source-version="2"[\s\S]*?<time datetime="2025-12-31">2025-12-31<\/time>[\s\S]*?请求母公司报表/);
});

test('operational originals appear in run history unless cited by the current research',()=>{
 const source_records=[
  {id:'quota',kind:'api',source:'ifind',operation:'get_limit_policy',name:'iFinD 接口限额',status:'成功待核验'},
  {id:'calendar',kind:'api',source:'ifind',operation:'get_trade_dates',name:'iFinD 交易日历',status:'成功待核验'},
  {id:'quotes',kind:'api',source:'ifind',operation:'cmd_history_quotation',name:'iFinD 历史行情',status:'成功待核验'}
 ];
 const task={id:'test',version:2,source_records,draft_report:{logics:[{source_refs:['calendar']}]}};
 const [originals,process]=render(task).split('<details class="source-process');
 assert.equal((originals.match(/class="source-library-open"/g)||[]).length,2);
 assert.match(originals,/data-source="calendar"/);assert.match(originals,/data-source="quotes"/);
 assert.doesNotMatch(originals,/data-source="quota"/);
 assert.match(process,/接口记录[\s\S]*data-source="quota" data-source-task="test" data-source-version="2"/);
 assert.doesNotMatch(process,/data-source="calendar"|data-source="quotes"/);
});

test('official LPR tenors share one macro matrix without changing original cells or classifying an LPR document as data',()=>{
 const source={id:'rates',kind:'api',source:'official',operation:'lpr_history',name:'全国银行间同业拆借中心'};
 const facts=['2026-09-20','2026-10-20'].flatMap((period,i)=>[
  {id:'one'+i,code:'LPR1Y',label:'1年期LPR',raw_value:'3.00',locator:{kind:'lpr_quote',field:'1Y',row:1-i}},
  {id:'five'+i,code:'LPR5Y',label:'5年期以上LPR',raw_value:'3.50',locator:{kind:'lpr_quote',field:'5Y',row:1-i}}
 ].map(x=>({...x,field:'lpr_quote',artifact_id:'rates',source:'official',unit:'%',period})));
 const task={id:'task',version:1,source_records:[source],draft_report:{facts}};
 const frozen=JSON.stringify(task),html=render(task);
 assert.match(html,/data-category="macro"/);assert.doesNotMatch(html,/data-category="documents"/);
 assert.equal((html.match(/data-source-group/g)||[]).length,1);
 assert.doesNotMatch(html,/全部读数|source-readings/);
 for(const fact of facts)assert.equal(html.split('data-draft-source="'+fact.id+'"').length-1,1);
 assert.match(html,/1年期LPR/);assert.match(html,/5年期以上LPR/);
 for(const fact of facts)assert.match(html,new RegExp('data-draft-source="'+fact.id+'" data-source-task="task" data-source-version="1"'));
 assert.equal(JSON.stringify(task),frozen);
 assert.match(render({source_records:[{id:'memo',kind:'filing',name:'LPR调整公告'}]}),/data-category="documents"/);
});

test('typed NBS and ETF bulletin cells place the matrix and its original in the same section',()=>{
 const data=sandbox.window.RHResearchData;
 for(const [category,code,field,kind] of [['macro','中国','nbs_cpi','nbs_monthly_bulletin_cell'],
  ['macro','中国','nbs_manufacturing_pmi','nbs_monthly_bulletin_cell'],
  ['fund','510300.SH','etf_reported_management_fee','etf_interim_report_cell']]){
  const record={id:'bulletin',source:'official',operation:'release_original',kind:'material',name:'原始公告'};
  const fact={id:'cell',artifact_id:record.id,label:'披露值',raw_value:0.25,code,field,locator:{kind},period:'2026-06',unit:'%'};
  const html=render({source_records:[record],draft_report:{facts:[fact]}});
  assert.match(html,new RegExp('data-category="'+category+'"'));
  assert.match(html,/data-source="bulletin"/);assert.match(html,/data-draft-source="cell"/);
  assert.doesNotMatch(html,/data-category="documents"/);
  assert.equal(data.dataCategory({...fact,locator:{kind:'paragraph'}},record),'documents');
  assert.equal(data.dataCategory(fact,{...record,source:'other'}),'documents');
 }
});
test('Treasury maturities share one macro table while the industry bank margin keeps its own source',()=>{
 const source_records=[
  {id:'fed',source:'official',operation:'fed_h15_treasury_yields',kind:'api',name:'美联储H.15'},
  {id:'nfra',source:'official',operation:'nfra_bank_statistics',kind:'api',name:'金融监管总局'},
 ];
 const facts=['DGS2','DGS10','商业银行合计'].map((code,i)=>({id:'x'+i,code,
  label:['2年期美债收益率','10年期美债收益率','商业银行净息差'][i],artifact_id:i===2?'nfra':'fed',
  field:i===2?'bank_sector_net_interest_margin':'treasury_yield',raw_value:i+1,period:'2026-06-30',unit:'%'}));
 const task={source_records,draft_report:{facts}},html=render(task);
 assert.match(html,/data-category="macro"/);assert.match(html,/data-category="industry"/);assert.doesNotMatch(html,/data-category="documents"/);
 const data=sandbox.window.RHResearchData,groups=data.groups(data.observations(facts),task);
 assert.equal(groups.length,2);
 assert.deepEqual(Array.from(groups.find(group=>group.object==='美国国债收益率').items,item=>item.fact.code),['DGS2','DGS10']);
 for(const fact of facts)assert.match(html,new RegExp('data-draft-source="'+fact.id+'"'));
});

test('one-period tables and two-period comparisons remain visible with exact values',()=>{
 const record={id:'rates',source:'official',operation:'lpr_history',name:'利率原始数据',kind:'api'};
 const periods=['2026-09','2026-10'];
 const inputs=Array.from({length:8},(_,i)=>periods.slice(0,i===7?1:2).map((period,j)=>({
  id:`m${i}-${j}`,code:'MARKET',field:'metric'+i,label:'指标'+i,
  period,raw_value:'3.000001',unit:i%2?'%':'亿元',artifact_id:'rates',
 }))).flat();
 const show=facts=>render({source_records:[record],draft_report:{facts}});
 for(const facts of [inputs,inputs.filter(fact=>fact.period===periods[0])]){
  const html=show(facts);
  assert.doesNotMatch(html,/source-observations|source-readings/);
  assert.match(html,/class="source-library desk-disclosure"/);
  assert.equal(html.split('>3.000001</button>').length-1,facts.length);
  assert.match(html,/<time>2026\.09<\/time>/);
 }
 const paired=show(inputs);
 assert.match(paired,/<time>2026\.10<\/time>/);
 assert.match(paired,/指标0<\/span><span class="matrix-unit">亿元/);
 assert.match(paired,/指标1<\/span><span class="matrix-unit">%/);
 assert.match(paired,/data-draft-source="m0-0"[^>]*>3\.000001<\/button><\/td><td class="observation-latest"><button[^>]*data-draft-source="m0-1"/);
 assert.match(paired,/data-draft-source="m7-0"[^>]*>3\.000001<\/button><\/td><td class="observation-latest"><span class="observation-missing" aria-label="该期间未取得">—/);
});

test('latest readings show the period of each value and retain every original in expanded history',()=>{
 const record={id:'rates',source:'official',operation:'lpr_history',name:'利率原始数据',kind:'api'};
 const fact=(id,field,period,unit='%')=>({id,code:'MARKET',field,label:field,period,unit,raw_value:'3.000001',artifact_id:record.id});
 const inputs=[fact('a1','利率','2026-08'),fact('a2','利率','2026-09'),fact('a3','利率','2026-10'),
  fact('b1','余额','2026-08','亿元'),fact('b2','余额','2026-09','亿元'),fact('b3','余额',null,'亿元')];
 const show=facts=>render({id:'study',version:2,source_records:[record],draft_report:{facts}});
 const html=show(inputs);
 const summary=html.match(/<ul class="source-readings">.*?<\/ul>/)[0];
 assert.match(summary,/data-draft-source="a3"[^>]*data-source-task="study" data-source-version="2".*?<time>2026-10<\/time>/);
 assert.match(summary,/data-draft-source="b2"[^>]*.*?<time>2026-09<\/time>/);
 assert.doesNotMatch(summary,/期间未记录|data-draft-source="b3"| – /);
 assert.match(html,/<details class="desk-disclosure source-observations"[^>]*><summary>全部读数<\/summary>/);
 const history=html.slice(html.indexOf('<summary>全部读数</summary>'));
 for(const reading of inputs)assert.equal(history.split('data-draft-source="'+reading.id+'"').length-1,1);

 const units=show([fact('c1','总额','2026-09','亿元'),fact('c2','总额','2026-10','元')]);
 const separate=units.match(/<ul class="source-readings">.*?<\/ul>/)[0];
 assert.match(separate,/data-draft-source="c1"[^>]*.*?<span>亿元<\/span><\/div><time>2026-09<\/time>/);
 assert.match(separate,/data-draft-source="c2"[^>]*.*?<span>元<\/span><\/div><time>2026-10<\/time>/);
});
