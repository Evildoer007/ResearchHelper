/* Read-only comparison for a saved report version. */
(function(global){
'use strict';
const views=global.RHDeskViews=global.RHDeskViews||{};
const {list,reportConditions,validTrackingRule,validPayoffTests,payoffConditionText}=global.RHResearchData;
const dimensionLabels={facts:'事实变化',mechanism:'机制复核',expectations:'预期差',price:'价格表现'};
const text=value=>typeof value==='string'?value.trim():'';

function reasonExcerpt(value){
 const flat=text(value).replace(/\s+/gu,' ');
 if(flat.length<=100)return flat;
 const first=flat.match(/^[^。！？]+[。！？]/u)?.[0];
 return (first&&first.length<100?first:flat.slice(0,99).trimEnd())+'…';
}

function validComparisonBasis(basis,task,version){
 return basis&&basis.schema==='researchhelper.report-comparison-basis'&&basis.version===1&&
  basis.task_id===task.id&&Number.isInteger(basis.research_version)&&basis.research_version===version&&
  typeof basis.cutoff==='string'&&typeof basis.conclusion==='string'&&typeof basis.title==='string'&&typeof basis.basis_hash==='string'&&
  /^[a-f0-9]{64}$/.test(basis.basis_hash)&&Array.isArray(basis.logics)&&
  basis.logics.every(logic=>logic&&Number.isInteger(logic.position)&&logic.position>0&&
   ['title','claim','implication'].every(key=>typeof logic[key]==='string'));
}

function uniqueTitles(logics){
 const groups=new Map();
 logics.forEach(logic=>{
  const title=text(logic.title);
  if(title)groups.set(title,groups.has(title)?null:logic);
 });
 return groups;
}

function conditionFor(conditions,logic){
 return conditions.find(item=>item.logic_index===logic.position&&item.title===logic.title&&
  (text(item.condition)||validTrackingRule(item.tracking)||validPayoffTests(item.payoff_tests).length));
}

function sameCondition(first,second){
 const fields=['condition','indicator','source','window','benchmark'];
 const payoffs=value=>validPayoffTests(value?.payoff_tests).map(payoffConditionText).sort().join('\n');
 return text(first?.condition)===text(second?.condition)&&fields.every(field=>
  text(first?.tracking?.[field])===text(second?.tracking?.[field]))&&payoffs(first)===payoffs(second);
}

function draftRows(task,comparison,priorConditions,currentConditions){
 const previous=uniqueTitles(comparison.prior.logics),current=uniqueTitles(comparison.current.logics);
 const evidence=Array.isArray(task.draft_logic_evidence)?task.draft_logic_evidence:
  list(task.draft_report?.logics).map((logic,index)=>({position:index+1,title:logic.title,evidence:logic.argument?.evidence}));
 const titleOf=logic=>text(logic.title)||'策略逻辑'+logic.position;
 const rows=comparison.current.logics.map(logic=>{
  const title=text(logic.title);
  const before=previous.get(title);
  const matched=before&&current.get(title)===logic;
  const ambiguous=!title||current.get(title)===null||previous.has(title)&&!matched;
  const condition=conditionFor(currentConditions,logic);
  const original=matched?conditionFor(priorConditions,before):null;
  const wordingChanged=matched&&(text(before.claim)!==text(logic.claim)||text(before.implication)!==text(logic.implication));
  const conditionChanged=matched&&!sameCondition(original,condition);
  const status=ambiguous?'待对应':!matched?'新增条目':wordingChanged?'判断表述更新':conditionChanged?'条件调整':'判断沿用';
  const archived=text(evidence.find(item=>item.position===logic.position&&item.title===logic.title)?.evidence);
  const reason=ambiguous?'同名或无标题条目需要人工核对。':archived||
   (status==='判断沿用'?'两版留存的判断表述与条件一致。':'本版未单列这条逻辑的变化依据。');
  // No historical test can fire when the preceding version only had an outline.
  let invalidation=comparison.prior.logics.length?'未登记':'';
  if(ambiguous){
   invalidation='两版对应待核实';
  }else if(original){
   if(!condition)invalidation='本版已移除';
   else invalidation=conditionChanged?'本版已调整，待复核':'条件沿用，触发待核实';
  }else if(condition){
   invalidation='新设，待复核';
  }
  return {title:titleOf(logic),status,reason,invalidation,evidence:archived};
 });
 comparison.prior.logics.forEach(logic=>{
  const title=text(logic.title);
  if(title&&current.has(title))return;
  rows.push({title:titleOf(logic),status:title?'本版未对应':'待对应',archived:true,
   reason:title?'':'前版条目没有标题。',
   invalidation:conditionFor(priorConditions,logic)?'触发待核实':'未登记'});
 });
 return rows;
}

function formalRecords(task,prior,belongs){
 if(task.judgment_review_contract!==1)return null;
 const records=task.judgment_reviews??[],pending=task.judgment_review_pending??[];
 if(!Array.isArray(records)||!Array.isArray(pending))return null;
 const saved=records.filter(belongs).filter(record=>record.prior_version===prior?.version&&
  record.prior_digest===prior?.digest&&typeof record.prior_title==='string'&&Array.isArray(record.current_theses)&&
  record.current_theses.every(item=>item&&typeof item.title==='string'&&typeof item.judgment==='string')&&
  Object.keys(dimensionLabels).every(key=>{
   const item=record.dimensions?.[key];
   return item&&typeof item.state==='string'&&typeof item.answer==='string'&&
    Array.isArray(item.refs)&&Array.isArray(item.calculation_refs);
  }));
 return {saved,pending:pending.filter(belongs).filter(item=>text(item.title)&&text(item.reason)),
  malformed:records.length!==saved.length};
}

function formalReason(record){
 const {mechanism,expectations,facts,price}=record.dimensions;
 const evidence=[mechanism,expectations,facts,price];
 if(record.assessment==='不适用')return text(mechanism.answer);
 const relevant=record.assessment==='证据不足'
  ?evidence.find(item=>['证据不足','未到验证期'].includes(item.state))
  :record.assessment==='维持'
   ?evidence.find(item=>item.state==='支持')||evidence.find(item=>item.state==='留存依据未变')
  :evidence.find(item=>item.state==='反对')||
   evidence.find(item=>item.state==='依据有变化')||
   evidence.find(item=>item.state==='支持');
 return text((relevant||mechanism).answer);
}

views.reportReview=function(task,ctx){
 const {esc,statusTag,calculationName,cutoffLabel}=ctx;
 const belongs=item=>item&&(!item.task_id||item.task_id===task.id)&&
  (item.research_version==null||item.research_version===task.version);
 const prior=task.update_from,change=belongs(task.changes)?task.changes:null;
 const originalRules=list(prior?.conditions).filter(rule=>text(rule.condition));
 const oldConditions=list(change?.draft_conditions?.version===1?change.draft_conditions.prior:prior?.draft_conditions);
 const newConditions=list(change?.draft_conditions?.version===1?change.draft_conditions.current:reportConditions(task.draft_report));
 const candidate=change?.draft_report_comparison;
 const comparison=candidate?.version===1&&candidate.baseline_available!==false&&
  validComparisonBasis(candidate.prior,task,prior?.version)&&validComparisonBasis(candidate.current,task,task.version)?candidate:null;
 const formal=formalRecords(task,prior,belongs);
 const paragraph=value=>'<p>'+esc(value)+'</p>';

 function formatRule(title,condition,rule,payoffs=[]){
  const metadata=rule?[
   ['观察指标',rule.indicator],['来源',rule.source],['观察窗口',rule.window],['比较基准',rule.benchmark],
  ].filter(([,value])=>text(value)):[];
  return '<article class="report-condition"><h4>'+esc(title)+'</h4>'+
   (condition?paragraph(condition):'')+
   (rule&&rule.condition!==condition&&rule.condition!==payoffs.join('')?paragraph(rule.condition):'')+
   payoffs.map(paragraph).join('')+
   (metadata.length?'<dl>'+metadata.map(([label,value])=>'<div><dt>'+label+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl>':'')+'</article>';
 }

 function draftConditionEntries(rows){
  return rows.filter(item=>text(item.title)&&Number.isInteger(item.logic_index)&&item.logic_index>0&&
   (text(item.condition)||validTrackingRule(item.tracking)||validPayoffTests(item.payoff_tests).length)).map(item=>
    formatRule(item.title,text(item.condition),validTrackingRule(item.tracking)?item.tracking:null,
     validPayoffTests(item.payoff_tests).map(payoffConditionText))).join('');
 }

 function reviewReferences(evidenceRefs,calculationRefs){
  const evidence=list(task.evidence).filter(item=>belongs(item)&&evidenceRefs.includes(item.id)).map(item=>{
   const value=item.text||[item.value??item.raw_value,item.unit||item.raw_unit].filter(value=>value!=null).join(' ');
   return [item.object,item.observation_date||item.period,item.source,value].filter(Boolean).join('，');
  });
  const methods=list(task.calculations).filter(item=>belongs(item)&&calculationRefs.includes(item.id)).map(calculationName);
  return evidence.length||methods.length?'<ul>'+evidence.concat(methods).map(value=>'<li>'+esc(value)+'</li>').join('')+'</ul>':'';
 }

 function originalConclusion(){
  if(!comparison){
   if(candidate?.version===1&&candidate.baseline_available!==false)return paragraph('两版正文的任务或版本不一致，暂不展示。');
   const columns=[change?.prior_basis,change?.current_basis].map((basis,index)=>{
    const entries=list(basis?.theses);
    const title=index===0?'原判断':'本版判断';
    const history=list(index===0?change?.prior_judgments:change?.current_judgments).filter(text);
    const content=entries.length?entries.map(item=>'<h4>'+esc(item.title)+'</h4>'+
     paragraph(item.investment_meaning||item.judgment)+(text(item.limitation)?paragraph(item.limitation):'')).join(''):
     history.length?paragraph(title+'：'+history.join('、')):'';
    return content?'<article class="comparison-column"><h3>'+title+'</h3>'+content+'</article>':'';
   });
   return columns.some(Boolean)?'<div class="report-comparison-pair">'+columns.join('')+'</div>':'';
  }
  const column=(basis,role)=>{
   const title=role==='prior'?'原结论':'本版结论';
   const logics=basis.logics.map(logic=>{
    const statements=[...new Set([logic.claim,logic.implication].filter(text))];
    return '<li value="'+logic.position+'" data-logic-position="'+logic.position+'"><h4>'+esc(logic.title)+'</h4>'+
     statements.map(paragraph).join('')+'</li>';
   }).join('');
   return '<article class="comparison-column" data-version-role="'+role+'"><header><h3>'+title+'，版本'+
    esc(basis.research_version)+'</h3><time class="comparison-cutoff" datetime="'+esc(basis.cutoff)+'">'+
    esc(cutoffLabel(basis.cutoff))+'</time></header><p class="comparison-conclusion">'+esc(basis.conclusion)+'</p>'+
    (logics?'<h4 class="comparison-subheading">策略逻辑</h4><ol class="comparison-logics">'+logics+'</ol>':'')+'</article>';
  };
  return '<div class="report-comparison-pair">'+column(comparison.prior,'prior')+column(comparison.current,'current')+'</div>';
 }

 function observationDifferences(observations){
  if(observations?.version!==1||!Array.isArray(observations.rows)||!Array.isArray(observations.columns))return '';
  const summary=paragraph(observations.summary);
  if(!observations.rows.length)return summary;
  const headings=observations.columns.map(cell=>'<th role="columnheader" scope="col">'+esc(cell)+'</th>').join('');
  const rows=observations.rows.map(row=>'<tr role="row">'+row.cells.map((cell,column)=>{
   const label=column===2||column===3?'<span class="observation-delta-label" aria-hidden="true">'+esc(observations.columns[column])+'</span>':'';
   return '<td role="cell">'+label+'<span>'+esc(cell)+'</span></td>';
  }).join('')+'</tr>').join('');
  return summary+'<div class="table-wrap observation-delta" tabindex="0" role="region" aria-label="版本读数对照">'+
   '<table role="table"><thead role="rowgroup"><tr role="row">'+headings+'</tr></thead><tbody role="rowgroup">'+rows+'</tbody></table></div>';
 }

 function dataDifferences(){
  if(!change)return '';
  if(task.draft_report)return observationDifferences(change.draft_observations);
  const records=[['added','新增记录'],['revised','修订记录'],['missing','本版未取得的原记录']].map(([key,label])=>{
   const basis=key==='missing'?change.prior_basis:change.current_basis;
   const names=list(change[key]).map(id=>{
    const item=list(basis?.evidence).find(e=>e.id===id);
    return item?item.object+'：'+(item.text||String(item.value??'')+' '+(item.unit||'')):id;
   });
   return names.length?'<li><strong>'+label+'</strong>'+paragraph(names.join('；'))+'</li>':'';
  }).join('');
  const calculations=list(change.calculation_rows).map(row=>'<article class="calculation-change"><h4>'+
   esc(row.status)+'：'+esc(calculationName(row.after||row.before))+'</h4>'+list(row.details).map(detail=>
    '<div class="calculation-change-field"><h5>'+esc(detail.label)+'</h5><dl><div><dt>原版本'+esc(change.prior_version)+
    '</dt><dd>'+esc(detail.before_text)+'</dd></div><div><dt>本版本'+esc(change.research_version)+
    '</dt><dd>'+esc(detail.after_text)+'</dd></div></dl></div>').join('')+'</article>').join('');
  return (records?'<ul class="tracking-changes">'+records+'</ul>':'')+
   (calculations?'<h3>计算变化</h3>'+calculations:'');
 }

 const conditionState=(id,record)=>!originalRules.some(rule=>rule.thesis_id===id)?'未登记':
  Object.values(record?.dimensions??{}).some(item=>item.state==='未到验证期')?'未到验证期':'触发待核实';
 const formalRows=formal?[...formal.saved.map(record=>({title:record.prior_title,status:record.assessment,
  reason:formalReason(record),invalidation:conditionState(record.prior_thesis_id,record)})),
  ...formal.pending.map(item=>({title:item.title,status:'待复核',reason:item.reason,invalidation:conditionState(item.id)}))]:[];
 const drafts=comparison?draftRows(task,comparison,oldConditions,newConditions):[];
 const rows=formalRows.map(row=>({...row,conditionLabel:'原判断失效条件'})).concat(drafts);
 const logicMarkup=rows.map(row=>'<li'+(row.archived?' data-archived="true"':'')+'><header><h4>'+esc(row.title)+'</h4>'+
  '<span class="review-state" data-state="'+esc(row.status)+'">'+esc(row.status)+'</span></header>'+
  (row.reason?'<p class="review-rationale" aria-label="依据">'+esc(reasonExcerpt(row.reason))+'</p>':'')+
  (row.invalidation?'<p class="review-invalidation"><span>'+esc(row.conditionLabel||'失效条件')+'</span><strong'+
   (row.invalidation.includes('待')?' data-pending="true"':'')+'>'+esc(row.invalidation)+'</strong></p>':'')+'</li>').join('');
 const formalDetail=(formal?.malformed?paragraph('部分复核记录不完整。'):'')+(formal?.saved.map(record=>{
  const current=record.current_theses.map(item=>item.title+'，'+item.judgment).join('；');
  return '<article class="thesis judgment-review"><div class="section-heading"><h3>'+esc(record.prior_title)+'</h3>'+
   statusTag(record.assessment)+'</div>'+paragraph('原判断：'+record.prior_judgment+'。本版判断：'+(current||'未列出对应判断'))+
   '<dl class="judgment-dimensions">'+Object.entries(dimensionLabels).map(([key,label])=>{
    const item=record.dimensions[key];
    return '<div><dt>'+label+'</dt><dd><strong>'+esc(item.state)+'</strong>'+
     (item.comparison_kind?paragraph(item.comparison_kind):'')+paragraph(item.answer)+
     reviewReferences(item.refs,item.calculation_refs)+'</dd></div>';
   }).join('')+'</dl></article>';
 }).join('')||'');
 const draftDetail=drafts.filter(item=>item.evidence).map(item=>
  '<article class="report-condition"><h4>'+esc(item.title)+'</h4>'+paragraph(item.evidence)+'</article>').join('');
 const original=originalRules.map(rule=>formatRule(rule.indicator,'',rule)).join('')+draftConditionEntries(oldConditions);
 const currentConditions=draftConditionEntries(newConditions);
 const firstJudgments=!formalRows.length&&drafts.length&&!comparison.prior.logics.length;
 const summary='<section class="review-strategies" aria-label="策略变化">'+
  (firstJudgments?paragraph('上版未形成策略逻辑，没有可复核的失效条件。'):'')+
  (logicMarkup?'<ul class="review-logic-list">'+logicMarkup+'</ul>':paragraph('本版未保存可逐条对照的策略复核。'))+'</section>';
 const prose=originalConclusion(),changes=dataDifferences();
 const basis=formalDetail+draftDetail+(original?'<h3>原判断条件</h3>'+original:'')+
  (currentConditions?'<h3>本版条件</h3>'+currentConditions:'');
 const panels=[
  {id:'summary',label:'策略变化',body:summary},
  {id:'original',label:candidate?.version===1&&candidate.baseline_available!==false?'两版原文':'两版判断',body:prose},
  {id:'evidence',label:'依据与数据',body:(basis?'<section class="review-evidence"><h3>复核依据</h3>'+basis+'</section>':'')+
   (changes?'<section class="tracking-comparison"><h3>数据变化</h3>'+changes+'</section>':'')},
 ].filter(panel=>panel.body);
 if(panels.length===1)return '<div class="desk-review desk-tracking">'+summary+'</div>';
 const tablist=panels.map(({id,label},index)=>'<button type="button" class="button-quiet" id="review-tab-'+id+
  '" role="tab" data-review-section="'+id+'" aria-controls="review-panel-'+id+'" aria-selected="'+(index===0)+
  '" tabindex="'+(index===0?'0':'-1')+'">'+label+'</button>').join('');
 const sections=panels.map(({id,body},index)=>'<section id="review-panel-'+id+
  '" class="review-tab-panel" role="tabpanel" aria-labelledby="review-tab-'+id+'" tabindex="0"'+
  (index===0?'':' hidden')+'>'+body+'</section>').join('');
 return '<div class="desk-review desk-tracking"><div class="review-tabs" role="tablist" aria-label="复核内容">'+tablist+'</div>'+sections+'</div>';
};
function selectReviewTab(tab){
 const parent=tab.closest('.desk-review');
 parent.querySelectorAll('[data-review-section]').forEach(option=>{
  const selected=option===tab;
  option.tabIndex=selected?0:-1;
  option.setAttribute('aria-selected',String(selected));
  parent.querySelector('#review-panel-'+option.dataset.reviewSection).hidden=!selected;
 });
}
global.document?.addEventListener('click',event=>{
 const tab=event.target.closest?.('.review-tabs [data-review-section]');
 if(tab)selectReviewTab(tab);
});
global.document?.addEventListener('keydown',event=>{
 const selected=event.target.closest?.('.review-tabs [data-review-section]');
 if(!selected||!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
 const tabs=[...selected.parentElement.querySelectorAll('[data-review-section]')];
 const current=tabs.indexOf(selected),last=tabs.length-1;
 const next=event.key==='Home'?0:event.key==='End'?last:(current+(event.key==='ArrowLeft'?last:1))%tabs.length;
 event.preventDefault();selectReviewTab(tabs[next]);tabs[next].focus();
});
})(window);
