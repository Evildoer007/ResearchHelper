/* A research notebook: argument, evidence and falsification share one reading surface. */
(function(global){
'use strict';
const list=value=>Array.isArray(value)?value.filter(Boolean):[];
global.RHDeskViews=global.RHDeskViews||{};
global.RHDeskViews.workingpaper=function(task,ctx){
 const D=global.RHResearchData,current=item=>D.scope([item],task).length>0;
 const scoped=items=>D.scope(items,task);
 const {esc}=ctx,p=text=>text?'<p>'+esc(text)+'</p>':'';
 const questions=new Map(scoped(task.questions).map(item=>[item.id,item])),evidence=new Map(scoped(task.evidence).map(item=>[item.id,item])),usedQuestions=new Set(),usedFacts=new Set();
 const originals=new Map(D.records(task).map(record=>[record.id,record]));
 const excerpt=item=>'<div class="paper-excerpt">'+p(item.fact.text||item.raw||item.label)+
  D.sourceCitation(originals.get(item.artifact),task,ctx,item)+'</div>';
 const evidenceDisplay=(items,options)=>{
  const groups=D.groups(items,task),tabular=new Set(groups.flatMap(group=>group.items.map(item=>item.key)));
  return {data:groups.map(group=>D.grid(group,task,ctx,options)).join(''),
   excerpts:items.filter(item=>!tabular.has(item.key)).map(excerpt).join(''),
   sources:D.sourceNotes(items.filter(item=>tabular.has(item.key)),task,ctx)};
 };
 const paper=D.paper(task),entries=[];
 const conditions=new Map(D.reportConditions(paper).map(row=>[paper.logics[row.logic_index-1],row]));
 const tracking=scoped(task.tracking);
 function conditionPanel(entry){
  if(!entry.premise&&!entry.rules.length&&!entry.payoffs?.length)return '';
  const payoffs=list(entry.payoffs);
  const payoffText=payoffs.map(D.payoffConditionText).join('');
  const rules=entry.rules.map(rule=>{
   if(payoffText&&rule.condition===payoffText)return '';
   const fields=[['观察指标',rule.indicator],['来源',rule.source],['观察窗口',rule.window],['比较基准',rule.benchmark]]
    .filter(([,value])=>value);
   return (rule.condition===entry.premise?'':p(rule.condition))+
    (fields.length?'<dl>'+fields.map(([label,value])=>'<div><dt>'+label+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl>':'');
  }).join('');
  return '<section class="paper-validation paper-conditions"><h3>成立与失效条件</h3><div>'+
   p(entry.premise)+rules+payoffs.map(rule=>p(D.payoffConditionText(rule))).join('')+'</div></section>';
 }
 if(scoped(paper?.logics).length){
  scoped(paper.logics).forEach((logic,index)=>{
   const {facts,calculations,sources,missing}=D.draftEvidence(task,logic);
   facts.forEach(row=>usedFacts.add(row.id));
   const knowledgeEntries=D.knowledgeEntries(task,logic);
   const theory=knowledgeEntries.length?ctx.knowledgeView({entries:knowledgeEntries},{showPurpose:false}):'';
   const selectedQuotes=D.draftExcerpts(logic,sources);
   const quotations=selectedQuotes.map(row=>D.draftExcerptHTML(row,task,ctx)).join('');
   const cited=new Set(selectedQuotes.map(row=>row.record.id));
   const condition=conditions.get(logic);
   const payoffs=list(condition?.payoff_tests);
   const payoffText=payoffs.map(D.payoffConditionText).join('');
   const risk=payoffText&&typeof logic.risk==='string'&&logic.risk.endsWith(payoffText)
    ?logic.risk.slice(0,-payoffText.length).trim():logic.risk;
   const issues=list(paper.opportunity_review?.logics?.[index]?.issues);
   entries.push({kind:'draft',index,title:logic.title||'研究判断',displayHeading:logic.display_heading,judgment:logic.implication,analysis:p(logic.analysis),quotations,theory,notes:[...list(logic.reference_notes),...issues].filter(note=>typeof note==='string'),risk,premise:condition?.condition,rules:condition?.tracking?[condition.tracking]:[],payoffs,items:D.observations(facts),calculations,sources:sources.filter(row=>!cited.has(row.id)),missing});
  });
 }
 {
  function add(entry,thesis){
   const visited=new Set(),ordered=[];
   function visit(id){if(visited.has(id)||!questions.has(id))return;visited.add(id);usedQuestions.add(id);const question=questions.get(id);list(question.dependencies).forEach(visit);ordered.push(question);}
   (thesis?list(entry.question_ids):[entry.id]).forEach(visit);
   const calculations=scoped(task.calculations).filter(item=>list(entry.calculation_refs).includes(item.id)||ordered.some(question=>list(question.calculation_refs).includes(item.id)));
   const refs=[...new Set([...list(entry.support),...list(entry.counter),...list(entry.refs),...ordered.flatMap(question=>list(question.refs)),...calculations.flatMap(item=>list(item.input_refs))])];
   const facts=refs.filter(id=>evidence.has(id)).map(id=>evidence.get(id)),missing=refs.filter(id=>!evidence.has(id)).concat([...new Set([...list(entry.calculation_refs),...ordered.flatMap(question=>list(question.calculation_refs))])].filter(id=>!calculations.some(item=>item.id===id)));
   const knowledge=task.knowledge||{},knowledgeEntries=list(knowledge.entries).filter(item=>list(knowledge.selection_reasons?.[item.id]?.question_ids).some(id=>visited.has(id))||calculations.some(calc=>calc.method_binding?.knowledge_id===item.id));
   const theory=knowledgeEntries.length?ctx.knowledgeView({...knowledge,entries:knowledgeEntries,unmatched:[],unmatched_questions:[]}):'';
   const analysis=ordered.filter(question=>question.status==='已回答'&&question.answer&&(thesis||question.id!==entry.id)).map(question=>'<div data-desk-question="'+esc(question.id)+'">'+(thesis?'<h4>'+esc(question.question)+'</h4>':'')+p(ctx.displayAnswer(task,question))+'</div>').join('');
   entries.push({kind:thesis?'thesis':'answer',entry,index:entries.length,title:thesis?entry.title:entry.question,judgment:thesis?entry.investment_meaning:ctx.displayAnswer(task,entry),analysis,theory,risk:entry.limitation,rules:thesis?tracking.filter(rule=>rule.thesis_id===entry.id&&typeof rule.condition==='string'&&rule.condition.trim()):[],items:D.observations(facts,'evidence'),calculations,missing,support:list(entry.support),counter:list(entry.counter)});
  }
  // Some answers mirror the report conclusion. They are not another thesis,
  // but any independent evidence, method or limitation still belongs here.
  function repeatsConclusion(q){
   return entries.some(entry=>entry.kind==='draft')&&q.group==='main'&&q.answer===paper?.conclusion&&
    task.version!=null&&task.delivery?.version===task.version&&!q.limitation&&
    ![q.dependencies,q.refs,q.calculation_refs,q.method_needs,q.evidence_needs].some(values=>list(values).length)&&
    !list(task.knowledge?.entries).some(row=>list(task.knowledge.selection_reasons?.[row.id]?.question_ids).includes(q.id));
  }
  scoped(task.theses).forEach(entry=>add(entry,true));
  for(const question of questions.values()){
   if(!usedQuestions.has(question.id)&&question.status==='已回答'&&question.answer&&!repeatsConclusion(question))add(question,false);
  }
 }
 const mixedKinds=new Set(entries.map(entry=>entry.kind)).size>1;
 const nav=entries.length>1?'<nav class="paper-navigation" aria-label="底稿内容">'+entries.map((entry,index)=>'<button type="button" data-paper-target="paper-logic-'+index+'" title="'+esc(entry.title)+'"><span>'+String(index+1)+'</span><span class="paper-navigation-title">'+esc(entry.title)+'</span></button>').join('')+'</nav>':'';
 const articles=entries.map((entry,index)=>{
  const {data,excerpts,sources}=evidenceDisplay(entry.items,{compact:true});
  const roles=entry.kind==='thesis'?['support','counter'].map(role=>{const items=entry.items.filter(item=>entry[role].includes(item.fact.id));return items.length?'<section class="paper-evidence-role"><h3>'+(role==='support'?'支持证据':'反证证据')+'</h3>'+items.map(item=>p(item.fact.text||item.label)).join('')+D.sourceNotes(items,task,ctx)+'</section>':'';}).join(''):'';
  const linked=new Set(entry.items.map(item=>item.artifact));
  const documents=list(entry.sources).filter(record=>!linked.has(record.id));
  const citations=documents.length?'<section class="paper-originals"><h3>引用原件</h3><ul>'+
   documents.map(record=>'<li>'+D.sourceCitation(record,task,ctx)+'</li>').join('')+'</ul></section>':'';
  const methods=entry.calculations.map(calc=>D.calcButton(calc,task,ctx,entry.kind==='draft')).join('');
  const status=entry.kind==='thesis'&&entry.entry.judgment?ctx.statusTag(entry.entry.judgment):'';
  const sharedHeading=entry.kind==='draft'&&typeof entry.displayHeading==='string'&&entry.displayHeading;
  const title='<header class="paper-argument-heading">'+(sharedHeading?'':'<span class="paper-argument-index">'+(entry.kind==='answer'?'问题':'逻辑')+(index+1)+'</span>')+'<h2 id="paper-title-'+index+'">'+esc(sharedHeading||entry.title)+'</h2>'+(mixedKinds?'<span class="paper-entry-kind">'+({draft:'研究草稿',thesis:'正式论点',answer:'问题回答'}[entry.kind])+'</span>':'')+status+'</header>';
  const theory=entry.theory?'<details class="paper-theory desk-disclosure"><summary>理论依据</summary>'+entry.theory+'</details>':'';
  const analysis=entry.analysis?'<section class="paper-reasoning"><h3>分析依据</h3>'+entry.analysis+'</section>':'';
  const missing=(entry.missing?.length?'<p class="paper-unlinked">'+esc('引用'+entry.missing.join('、')+'未找到对应记录。')+'</p>':'')+list(entry.notes).map(note=>'<p class="paper-unlinked">'+esc(note)+'</p>').join('');
  const basis=data||excerpts||methods||citations?'<aside class="paper-basis" aria-label="'+esc(entry.title)+'的依据">'+
   (data||excerpts?'<section><h3>'+(data?'数据对照':'材料摘录')+'</h3>'+data+excerpts+'</section>':'')+
   (methods?'<section class="paper-calculations"><h3>计算结果</h3>'+methods+'</section>':'')+
   citations+sources+missing+'</aside>':missing;
  const footer=entry.risk?'<section class="paper-validation"><h3>风险与限制</h3>'+p(entry.risk)+'</section>':'';
  return '<article class="paper-argument" id="paper-logic-'+index+'" tabindex="-1" data-reading-key="'+esc(entry.kind==='draft'?'draft-logic:'+entry.index:entry.kind+':'+entry.entry.id)+'"'+(entry.kind==='thesis'?' data-desk-thesis="'+esc(entry.entry.id)+'"':'')+' aria-labelledby="paper-title-'+index+'">'+title+'<div class="paper-layout"><div class="paper-narrative">'+(entry.judgment?'<p class="paper-judgment">'+esc(entry.judgment)+'</p>':'')+analysis+(entry.quotations||'')+theory+roles+'</div>'+basis+'</div>'+conditionPanel(entry)+footer+'</article>';
 }).join('');
 const remaining=paper?D.draftFacts(task).filter(item=>!usedFacts.has(item.id)):[];
 const remainingView=remaining.length?evidenceDisplay(D.observations(remaining)):null;
 const extra=remainingView?'<details class="paper-supplement desk-disclosure"><summary>'+(entries.length?'未关联的取数':'已取得的数据')+'</summary>'+
  remainingView.data+remainingView.excerpts+remainingView.sources+'</details>':'';
 const usedCalculations=new Set(entries.filter(entry=>entry.kind==='draft').flatMap(entry=>entry.calculations.map(calc=>calc.id)));
 const otherCalculations=scoped(paper?.calculations).filter(calc=>!usedCalculations.has(calc.id));
 const calculationSupplement=otherCalculations.length?'<details class="paper-supplement desk-disclosure"><summary>未关联的计算</summary>'+otherCalculations.map(calc=>D.calcButton(calc,task,ctx,true)).join('')+'</details>':'';
 const unadopted=list(task.rejected_evidence).length?'<details class="paper-supplement desk-disclosure"><summary>未采用材料</summary>'+ctx.collectionWorkingpaper(task)+'</details>':'';
 const notices=[...list(task.draft_notices).map(item=>item.message),...list(paper?.calculation_notes).map(item=>item.label+'：'+item.reason)].filter(Boolean);
 const notice=notices.length?'<details class="paper-supplement desk-disclosure"><summary>底稿备注</summary>'+notices.map(p).join('')+'</details>':'';
 const corrections=list(task.report_corrections).filter(item=>item.task_id===task.id&&item.version===(task.delivery?.version??task.version)&&typeof item.reason==='string'&&item.reason.trim());
 const correctionNotes=corrections.length?'<section class="paper-corrections" aria-label="报告更正"><h3>报告更正</h3><ol>'+corrections.map(item=>'<li>'+p(item.reason)+'</li>').join('')+'</ol></section>':'';
 const outline=D.marketOutline(task);
 const empty=outline?'<section class="desk-block"><h3>分析方法</h3>'+list(outline.methods).map(p).join('')+p(outline.detail)+
  '</section><section class="desk-block"><h3>所需行情</h3>'+list(paper.readout_gaps).map(p).join('')+'</section>':
  !entries.length&&!remaining.length&&!otherCalculations.length?'<div class="empty"><h2>底稿尚未形成</h2><p>研究形成后，在这里对照判断与依据。</p></div>':'';
 const coverage=outline?paper.conclusion:D.dailyQuoteReview(task)?.detail;
 const coverageNote=coverage?'<p class="muted" data-daily-coverage>'+esc(coverage)+'</p>':'';
 const answers=entries.filter(entry=>entry.kind==='answer').length,argumentsCount=entries.length-answers;
 const summary=[task.version>1?'版本'+esc(task.version):'',
  argumentsCount?argumentsCount+(paper?.organization==='fact'?'项读数':'条判断'):'',
  answers?answers+'项回答':''].filter(Boolean).join('，');
 const selection=task.research_methods;
 const binding=selection?.binding;
 const methods=binding&&task.id&&binding.id===task.id&&binding.version===task.version&&binding.input_hash===task.input_hash
  ?list(selection.methods):[];
 const usedMethods=methods.length?'<details class="desk-disclosure paper-research-methods" data-reading-key="research-methods"><summary>匹配的研究方法</summary><ul>'
  +methods.map(row=>'<li><strong>'+esc(row.title)+'</strong><span>版本'+esc(row.version)+' · '+esc(row.reason)+'</span></li>').join('')
  +'</ul></details>':'';
 const missingConditions=entries.some(entry=>(entry.kind==='thesis'||entry.kind==='draft'&&paper.report_scope==='research')&&!entry.premise&&!entry.rules.length&&!entry.payoffs?.length);
 const conditionAction=missingConditions?'<button type="button" class="button-quiet" data-action="tracking-input">补充失效条件</button>':'';
 return '<section class="desk-view desk-workingpaper desk-workingpaper--notebook" aria-label="研究底稿"><header class="desk-view-heading paper-notebook-heading"><h2>研究底稿</h2>'+(summary?'<span class="desk-view-meta">'+summary+'</span>':'')+conditionAction+'</header>'+coverageNote+usedMethods+correctionNotes+nav+articles+extra+calculationSupplement+unadopted+notice+empty+'</section>';
};
})(window);
