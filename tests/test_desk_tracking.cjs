'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
let calls=0;
const forbid=()=>{calls++;throw Error('No network or dispatch allowed');};
const sandbox={window:{},fetch:forbid,XMLHttpRequest:forbid,setInterval:forbid,setTimeout:forbid};
for(const module of ['research-data.js','desk-workingpaper.js','desk-tracking.js']){
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../products/app/frontend/ui',module),'utf8'),sandbox);
}
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const ctx={esc,statusTag:v=>'<span>'+esc(v)+'</span>',evidenceButton:forbid,calculationButton:forbid,calculationName:c=>c.label,cutoffLabel:t=>t};
const freeze=value=>{Object.freeze(value);Object.values(value).forEach(v=>{if(v&&typeof v==='object'&&!Object.isFrozen(v))freeze(v);});return value;};
const render=(task,view='reportReview')=>{const before=JSON.stringify(task);freeze(task);const html=sandbox.window.RHDeskViews[view](task,ctx);assert.equal(JSON.stringify(task),before);return html;};
const workingpaper=task=>render(task,'workingpaper');
const base={id:'t1',version:1,status:'待开始',tracking:[],revisions:[]};
let html=workingpaper({...base});
assert.doesNotMatch(html,/paper-conditions|data-action="tracking-input"/);
const rule={indicator:'经营现金流',condition:'连续两期为负时复核',source:'原始季报',window:'后续两季',benchmark:'上年同期'};
const thesis={id:'t-logic',title:'现金兑现'};
html=workingpaper({...base,theses:[thesis],tracking:[{...rule,thesis_id:thesis.id}]});
assert.match(html,/成立与失效条件/);assert.match(html,/连续两期为负时复核/);
html=workingpaper({...base,theses:[thesis],tracking:[{...rule,thesis_id:'another'}]});
assert.match(html,/data-action="tracking-input"/);assert.doesNotMatch(html,/连续两期为负时复核/);
html=workingpaper({...base,draft_report:{report_scope:'research',logics:[{title:'现金流',risk:'复核<应收账款>变化',analysis:'正文'}]}});
assert.match(html,/风险与限制/);assert.match(html,/复核&lt;应收账款&gt;变化/);assert.doesNotMatch(html,/paper-conditions/);
html=render({...base,version:2,update_from:{version:1,conditions:[rule]},changes:{prior_version:1,research_version:2,added:['e2'],prior_judgments:['支持'],current_judgments:['调整'],current_basis:{evidence:[{id:'e2',object:'A',text:'事实修订'}]},calculation_changes:{baseline_available:true},calculation_rows:[{status:'修订',after:{label:'利润'},details:[{label:'结果',before_text:'10',after_text:'12'}]}]},revisions:[{action:'修订',time:'2026-10-28'}]});
assert.match(html,/原判断条件/);assert.match(html,/事实修订/);assert.match(html,/本版本2/);assert.match(html,/原判断：支持/);assert.doesNotMatch(html,/<details[^>]*open|tracking-history/);
const dimensions={
 facts:{state:'依据有变化',answer:'报告已补充季报。',refs:['e1'],calculation_refs:[]},
 mechanism:{state:'未到验证期',answer:'继续等待验证。',refs:[],calculation_refs:[]},
 expectations:{state:'证据不足',answer:'暂无事前预期。',refs:[],calculation_refs:[]},
 price:{state:'已观察',answer:'价格上涨不证明逻辑兑现。',refs:['e1'],calculation_refs:['c1']},
};
const prior={version:1,digest:'a'.repeat(64),conditions:[{...rule,thesis_id:thesis.id}]};
const formalRecord={prior_digest:prior.digest,prior_version:1,prior_thesis_id:thesis.id,prior_title:'原判断',prior_judgment:'支持',assessment:'证据不足',current_theses:[],dimensions};
html=render({...base,version:2,update_from:prior,judgment_review_contract:1,evidence:[{id:'e1',text:'留存证据'}],calculations:[{id:'c1',label:'相对收益计算'}],judgment_reviews:[formalRecord],judgment_review_pending:[{title:'另一判断',reason:'证据不足'}]});
for(const label of ['事实变化','机制复核','预期差','价格表现','待复核','证据不足','相对收益计算','留存证据'])assert.ok(html.includes(label));
assert.match(html,/价格上涨不证明逻辑兑现/);
assert.match(html.split('</section>')[0],/继续等待验证[\s\S]*<span>原判断失效条件<\/span><strong>未到验证期/);
assert.doesNotMatch(html.split('</section>')[0],/价格上涨不证明逻辑兑现|已触发|未触发/);
html=render({...base,judgment_review_contract:1,judgment_reviews:[{}]});assert.match(html,/复核记录不完整/);
const reportRule={indicator:'现金回收',source:'公司定期报告',window:'下一期披露后',condition:'现金回收继续承压时复核',benchmark:'上年同期'};
const reportLogic={title:'盈利兑现',argument:{condition:'经营周期保持可比'},tracking:reportRule};
html=workingpaper({...base,draft_report:{task_id:'t1',research_version:1,tracking_version:1,logics:[reportLogic]}});
for(const label of ['成立与失效条件','经营周期保持可比','现金回收','公司定期报告','下一期披露后','现金回收继续承压时复核','上年同期'])assert.ok(html.includes(label),label);
assert.doesNotMatch(html,/监控已开启|已经验证|已登记条件/);
html=workingpaper({...base,draft_report:{task_id:'foreign',research_version:1,tracking_version:1,logics:[reportLogic]}});
assert.doesNotMatch(html,/成立与失效条件|现金回收继续承压/);
html=workingpaper({...base,draft_report:{tracking_version:1,logics:[{...reportLogic,tracking:{...reportRule,status:'已兑现'}}]}});
assert.match(html,/经营周期保持可比/);assert.doesNotMatch(html,/已兑现|现金回收继续承压/);
html=workingpaper({...base,draft_report:{tracking_version:true,logics:[reportLogic]}});
assert.doesNotMatch(html,/现金回收继续承压/);
html=render({...base,version:2,draft_report:{task_id:'t1',research_version:2,tracking_version:1,logics:[{...reportLogic,tracking:{...reportRule,window:'全年披露后'}}]},update_from:{version:1,conditions:[],draft_conditions:[{logic_index:1,title:'旧判断',condition:'旧前提不可覆盖',tracking:reportRule}]},changes:{task_id:'t1',research_version:2,draft_conditions:{version:1,prior:[{logic_index:1,title:'旧判断',condition:'旧前提不可覆盖',tracking:reportRule}]}}});
for(const label of ['原判断条件','旧前提不可覆盖','下一期披露后'])assert.ok(html.includes(label),label);
assert.doesNotMatch(html,/全年披露后/);
html=workingpaper({...base,draft_report:{tracking_version:1,logics:[{...reportLogic,argument:{condition:'<img src=x onerror=alert(1)>'}}]}});
assert.match(html,/&lt;img src=x/);assert.doesNotMatch(html,/<img src=x/);
assert.equal(sandbox.window.RHResearchData.summary({...base,draft_report:{tracking_version:1,logics:[reportLogic]}}).conditions,1);
assert.equal(sandbox.window.RHResearchData.summary({...base,draft_report:{task_id:'foreign',tracking_version:1,logics:[reportLogic]}}).conditions,0);
const payoff={position:'短债多头',window:'随后一周',calculation_ref:'A4',indicator:'短端收益率变动',favorable_sign:'negative',data_refs:['D1','D3']};
const payoffText=sandbox.window.RHResearchData.payoffConditionText(payoff);
const payoffLogic={title:'短端久期',analysis:'观察短债的利率变化。',risk:'风险偏好改善会影响短端。 '+payoffText,
 payoff_condition_version:1,payoff_tests:[payoff],calculation_refs:['A4']};
const payoffDraft={report_scope:'research',tracking_version:1,logics:[payoffLogic],
 calculations:[{id:'A4',method:'treasury_yield_change_bp_v1',label:payoff.indicator,comparison_kind:'treasury_event_move',data_refs:['D1','D3']}]};
html=workingpaper({...base,draft_report:payoffDraft});
assert.match(html,/成立与失效条件[\s\S]*短端收益率变动为负支持该方向/);
assert.match(html,/风险偏好改善会影响短端/);
assert.equal(html.split(payoffText).length-1,1);
assert.doesNotMatch(html,/data-action="tracking-input"|已触发/);
const entryTracking={indicator:'政策利率',source:'央行公告',window:'决议发布当日',condition:'央行公布降息后才评估参与。'};
const trackedPayoffDraft={...payoffDraft,logics:[{...payoffLogic,tracking:entryTracking}]};
html=workingpaper({...base,draft_report:trackedPayoffDraft});
assert.match(html,/央行公布降息后才评估参与[\s\S]*政策利率[\s\S]*央行公告[\s\S]*决议发布当日[\s\S]*短端收益率变动为负支持该方向/);
assert.equal(html.split(payoffText).length-1,1);
const legacyPayoffDraft={...payoffDraft,logics:[{...payoffLogic,tracking:{...entryTracking,
 indicator:payoff.indicator,window:payoff.window,condition:payoffText}}]};
html=workingpaper({...base,draft_report:legacyPayoffDraft});
assert.doesNotMatch(html,/央行公告/);
assert.equal(html.split(payoffText).length-1,1);
const invalidDraft=structuredClone(payoffDraft);
invalidDraft.logics[0].off_scope_data_refs=['D3'];
assert.match(workingpaper({...base,draft_report:invalidDraft}),/data-action="tracking-input"/);
assert.doesNotMatch(workingpaper({...base,draft_report:invalidDraft}),/成立与失效条件/);
const frozenPayoff={logic_index:1,title:'短端久期',condition:'',tracking:null,payoff_tests:[payoff]};
const basis=version=>({schema:'researchhelper.report-comparison-basis',version:1,task_id:'t1',
 research_version:version,cutoff:'2026-10-28T12:00:00Z',title:'复核',conclusion:'结论',basis_hash:'a'.repeat(64),
 logics:[{position:1,title:'短端久期',claim:'同一判断表述',implication:''}]});
html=render({...base,version:2,update_from:{version:1},changes:{draft_conditions:{version:1,prior:[frozenPayoff],
 current:[{...frozenPayoff,payoff_tests:[{...payoff,favorable_sign:'positive'}]}]},
 draft_report_comparison:{version:1,prior:basis(1),current:basis(2)}}});
assert.match(html,/条件调整/);assert.match(html,/本版已调整，待复核/);assert.doesNotMatch(html,/已触发|未触发/);
assert.equal(calls,0);
console.log('Desk workpaper conditions and saved reviews: immutable task and no API calls');
