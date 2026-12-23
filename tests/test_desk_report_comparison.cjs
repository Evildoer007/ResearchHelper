'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const crypto=require('node:crypto');
const root=path.resolve(__dirname,'..');
let calls=0;
const forbid=()=>{calls++;throw Error('No dispatch in a version comparison');};
const sandbox={window:{},fetch:forbid,XMLHttpRequest:forbid,setInterval:forbid,setTimeout:forbid};
for(const name of ['research-data.js','desk-tracking.js'])vm.runInNewContext(fs.readFileSync(path.join(root,'products/app/frontend/ui',name),'utf8'),sandbox);
const esc=value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const ctx={esc,statusTag:value=>esc(value),evidenceButton:forbid,calculationButton:forbid,calculationName:forbid,cutoffLabel:value=>value};
function freeze(value){if(value&&typeof value==='object'&&!Object.isFrozen(value)){Object.freeze(value);Object.values(value).forEach(freeze);}return value;}
function render(task){const before=JSON.stringify(task);freeze(task);const html=sandbox.window.RHDeskViews.reportReview(task,ctx);assert.equal(JSON.stringify(task),before);assert.equal(calls,0);return html;}
function basis(version,conclusion,logics){
 const value={schema:'researchhelper.report-comparison-basis',version:1,task_id:'t',research_version:version,cutoff:'2026-11-'+(version===1?'01':'10')+'T08:00:00+08:00',title:'经营与现金兑现',conclusion,logics:logics.map((logic,index)=>({position:index+1,title:logic.title,claim:logic.claim||'',implication:logic.implication||''}))};
 return {...value,basis_hash:crypto.createHash('sha256').update(JSON.stringify(value)).digest('hex')};
}
function task(){
 const prior=basis(1,'原版保留有条件的经营判断。',[{title:'现金回收',claim:'盈利仍需现金支持。'},{title:'规模变化',implication:'规模需要利润支持。'}]);
 const current=basis(2,'本版维持前提，并说明尚未兑现的部分。',[{title:'规模变化',claim:'收入变化不能代替盈利判断。'},{title:'现金回收仍需观察',implication:'需按后续数据复核。'}]);
 return {id:'t',version:2,cutoff:current.cutoff,tracking:[],revisions:[],draft_report:{task_id:'t',research_version:2,logics:[],facts:[]},update_from:{version:1,conditions:[]},changes:{task_id:'t',research_version:2,prior_version:1,draft_observations:{version:1,columns:[],rows:[],summary:'同口径读数未变化。'},draft_report_comparison:{version:1,baseline_available:true,prior,current}}};
}

test('both exact conclusions live in a separate reading tab',()=>{
 const value=task(),html=render(value);
 const original=html.indexOf('id="review-panel-original"');
 assert.ok(original>html.indexOf('失效条件'));
 assert.match(html,/id="review-panel-original"[^>]+ hidden>/);
 assert.doesNotMatch(html,/<details/);
 for(const text of [value.changes.draft_report_comparison.prior.conclusion,value.changes.draft_report_comparison.current.conclusion,'原结论，版本1','本版结论，版本2'])assert.ok(html.indexOf(text)>original);
 assert.doesNotMatch(html,/已触发|未触发|监控已开启|判断已验证/);
 assert.match(html,/data-version-role="prior"/);assert.match(html,/data-version-role="current"/);
});

test('logic lists keep their own order and do not match by position',()=>{
 const html=render(task()),prior=html.split('data-version-role="prior"')[1].split('data-version-role="current"')[0],current=html.split('data-version-role="current"')[1];
 assert.ok(prior.indexOf('现金回收')<prior.indexOf('规模变化'));assert.ok(current.indexOf('规模变化')<current.indexOf('现金回收仍需观察'));
 assert.doesNotMatch(html,/data-matched|data-thesis-id/);
});

test('version review contains no nested version navigation',()=>{
 const html=render(task());assert.doesNotMatch(html,/data-action="versions"/);
 assert.match(html,/<h3>数据变化<\/h3>/);
});

test('dates belong to the original frozen version and are not current timestamps',()=>{
 const html=render(task());assert.match(html,/datetime="2026-11-01T08:00:00\+08:00"/);assert.match(html,/datetime="2026-11-10T08:00:00\+08:00"/);
});

test('foreign or wrong-version prose is not shown',()=>{
 for(const [role,key,value] of [['prior','task_id','foreign'],['current','task_id','foreign'],['prior','research_version',2],['current','research_version',true]]){
  const valueTask=task();valueTask.changes.draft_report_comparison[role][key]=value;
  const html=render(valueTask);assert.match(html,/两版正文的任务或版本不一致/);assert.doesNotMatch(html,/原版保留有条件的经营判断|本版维持前提/);
 }
});

test('incomplete records do not crash the other saved views',()=>{
 const value=task();value.changes.draft_report_comparison.current.logics=[{}];
 const html=render(value);assert.match(html,/暂不展示/);assert.match(html,/同口径读数未变化/);
});

test('missing historical draft does not manufacture an old conclusion',()=>{
 const value=task();value.changes.draft_report_comparison.baseline_available=false;value.changes.draft_report_comparison.prior=null;
 const html=render(value);assert.doesNotMatch(html,/report-comparison-heading|原结论/);assert.match(html,/同口径读数未变化/);
});

test('legacy and unknown comparison versions preserve saved observation changes',()=>{
 for(const version of [null,true,2]){
  const value=task();if(version===null)delete value.changes.draft_report_comparison;else value.changes.draft_report_comparison.version=version;
  const html=render(value);assert.doesNotMatch(html,/report-comparison-heading/);assert.match(html,/同口径读数未变化/);
 }
});

test('empty explicit claims stay empty while the actual investment meaning is kept',()=>{
 const value=task();value.changes.draft_report_comparison.prior.logics=[{position:3,title:'旧版逻辑',claim:'',implication:'原版实际保留的含义。'}];
 const html=render(value);assert.match(html,/原版实际保留的含义/);assert.match(html,/<li value="3" data-logic-position="3">/);assert.doesNotMatch(html,/未形成可核验论点/);
});

test('report prose is escaped and never becomes runnable HTML',()=>{
 const value=task();value.changes.draft_report_comparison.prior.conclusion='<img src=x onerror=alert(1)>';
 value.changes.draft_report_comparison.current.logics[0].title='<script>alert(2)</script>';
 const html=render(value);assert.match(html,/&lt;img src=x/);assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<img src=x|<script>/);
});

test('long conclusions and every supplied logic remain complete',()=>{
 const value=task(),text='长期经营判断与适用前提。'.repeat(120)+'END';value.changes.draft_report_comparison.current.conclusion=text;
 value.changes.draft_report_comparison.current.logics=Array.from({length:8},(_,i)=>({position:i+1,title:'实际逻辑'+i,claim:'明确判断'+i,implication:''}));
 const html=render(value),original=html.split('data-version-role="current"')[1];
 assert.ok(original.includes(text));assert.equal((original.match(/实际逻辑\d/g)||[]).length,8);assert.ok(original.includes('明确判断7'));
});

test('current evidence and conditions are matched to their own titles and positions',()=>{
 const value=task();
 value.draft_logic_evidence=[
  {position:1,title:'规模变化',evidence:'本版利润率下降。'},
  {position:2,title:'其他策略',evidence:'其他论点的长文字不应该被归给本条。'},
 ];
 value.changes.draft_conditions={version:1,prior:[{logic_index:2,title:'规模变化',condition:'盈利增速转负时失效'}],
  current:[{logic_index:2,title:'现金回收仍需观察',condition:'两季经营现金流均为负时失效'}]};
 const summary=render(value).split('</section>')[0];
 assert.match(summary,/规模变化[\s\S]*判断表述更新[\s\S]*本版利润率下降[\s\S]*本版已移除/);
 assert.match(summary,/现金回收仍需观察[\s\S]*新增条目[\s\S]*新设，待复核/);
 assert.match(summary,/现金回收<\/h4>[\s\S]*本版未对应/);
 assert.doesNotMatch(summary,/其他论点|盈利增速转负|已触发|未触发/);
});

test('first arguments after an outline show their evidence and one historical condition note',()=>{
 const value=task(),change=value.changes.draft_report_comparison;
 change.prior.logics=[];
 value.draft_logic_evidence=change.current.logics.map(({position,title})=>
  ({position,title,evidence:position===1?'20日中有19日高于前高。':'近5日成交量减少29.8%。'}));
 const summary=render(value).split('</section>')[0];
 assert.equal((summary.match(/上版未形成策略逻辑/g)||[]).length,1);
 assert.match(summary,/19日高于前高/);
 assert.match(summary,/成交量减少29.8%/);
 assert.doesNotMatch(summary,/本版未单列|未登记|已触发|未触发/);
});

test('duplicate titles are never paired by array position',()=>{
 const value=task();
 value.changes.draft_report_comparison.prior.logics.push({position:3,title:'规模变化',claim:'另一种观点',implication:''});
 const summary=render(value).split('</section>')[0];
 assert.match(summary,/规模变化[\s\S]*待对应/);
 assert.doesNotMatch(summary,/判断表述更新/);
});

test('each current condition reports its own version history',()=>{
 const priorCondition='连续两季收入下降时失效。',changedCondition='连续三季收入下降时失效。';
 for(const [before,after,expected] of [
  [priorCondition,'','本版已移除'],
  [priorCondition,changedCondition,'本版已调整，待复核'],
  [priorCondition,priorCondition,'条件沿用，触发待核实'],
  ['',changedCondition,'新设，待复核'],
  ['','','未登记'],
 ]){
  const value=task();
  const condition=(logic_index,condition)=>condition?[{title:'规模变化',logic_index,condition}]:[];
  value.changes.draft_conditions={version:1,prior:condition(2,before),current:condition(1,after)};
  const html=render(value);
  const row=html.match(/<li><header><h4>规模变化<[\s\S]*?<\/li>/)[0];
  assert.ok(row.includes('>'+expected+'</strong>'));
  const details=html.slice(html.indexOf('id="review-panel-evidence"'));
  assert.equal(details.includes('原判断条件'),Boolean(before));
  assert.equal(details.includes('本版条件'),Boolean(after));
  if(before)assert.ok(details.includes(before));
  if(after)assert.ok(details.includes(after));
 }
});

test('an earlier formal review cannot replace a current condition with the same title',()=>{
 const value=task();
 value.judgment_review_contract=1;
 value.judgment_review_pending=[{id:'old',title:'规模变化',reason:'等待披露'}];
 value.update_from.conditions=[{thesis_id:'old',condition:'原判断条件'}];
 value.changes.draft_conditions={version:1,prior:[{logic_index:2,title:'规模变化',condition:'原判断条件'}],current:[]};
 const summary=render(value).split('</section>')[0];
 assert.match(summary,/原判断失效条件<\/span><strong[^>]*>触发待核实/);
 assert.match(summary,/失效条件<\/span><strong>本版已移除/);
});
