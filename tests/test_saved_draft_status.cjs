/* A saved draft never becomes an approved judgment or hides a failed run. */
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const box={window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../products/app/frontend/ui/research-data.js'),'utf8'),box);
const vectors=JSON.parse(fs.readFileSync(path.join(__dirname,'fixtures/saved-draft-status.json'),'utf8'));
for(const row of vectors.cases)test(row.name,()=>{
 const task={...structuredClone(vectors.base),...row.changes};
 if(row.delivery_changes)task.delivery={...task.delivery,...row.delivery_changes};
 const before=JSON.stringify(task),result=box.window.RHResearchData.taskStatus(task);
 assert.equal(result.label,row.label);assert.equal(result.processLabel,row.process);assert.equal(result.tone,row.tone);
 assert.equal(result.status,task.status);assert.equal(JSON.stringify(task),before);
 if(row.label==='草稿已保存'){
  if(row.tone==='attention')assert.equal(result.title,task.draft_report.readout_gaps.join('；'));
  else assert.match(result.title,/草稿/);
  assert.doesNotMatch(result.label,/核验通过|独立研究完成/);
 }
 result.label='changed local projection';assert.equal(JSON.stringify(task),before);
});

test('Daily coverage reports partial fields without adding client text or accepting a stale proof',()=>{
 const D=box.window.RHResearchData;
 const field={field:'volume',observed:2,expected:3,consistent_basis:true,unit_known:false,missing_dates:['2026-10-21']};
 const review={task_id:'t',research_version:2,input_hash:'hash',question_id:'q',code:'600519.SH',fields:[field],literal:'raw'};
 const task={id:'t',version:2,input_hash:'hash',status:'部分完成',questions:[{id:'q'}],draft_report:{daily_quote_review:review}};
 const before=JSON.stringify(task),note=D.dailyQuoteReview(task);
 assert.equal(note.summary,'1项行情待核对');
 assert.match(note.detail,/成交量缺少2026-10-21/);
 assert.equal(D.categoryNeeds(task,[]).get('market').size,1);
 assert.equal(JSON.stringify(task),before);
 assert.equal(D.dailyQuoteReview({...task,version:3}),null);
 assert.equal(D.dailyQuoteReview({...task,input_hash:'other'}),null);
 assert.equal(D.dailyQuoteReview({...task,id:'other'}),null);
 field.observed=3;field.missing_dates=[];task.status='已完成';
 assert.equal(D.dailyQuoteReview(task).analysis,'原值已核对');
 assert.equal(D.dailyQuoteReview(task).summary,'1项行情，3个交易日');
 assert.equal(D.categoryNeeds(task,[]).size,0);
 Object.assign(field,{start:'2026-08-24',end:'2026-11-24',observed:61,expected:61});
 assert.doesNotMatch(D.dailyQuoteReview(task).detail,/默认回看/);
 Object.assign(review,{literal:null,default_period:'近3个月'});
 assert.match(D.dailyQuoteReview(task).detail,/默认回看近3个月，2026-08-24至2026-11-24/);
 review.default_period='untrusted';
 assert.doesNotMatch(D.dailyQuoteReview(task).detail,/默认回看|untrusted/);
});

test('The workpaper distinguishes a replayed conditional study from a verified forecast',()=>{
 const D=box.window.RHResearchData;
 const receipt={task_id:'study',research_version:1,input_hash:'h',question_id:'q',code:'600519.SH',
  scope:'conditional_market_study',forecast_verified:false,financial_approval:false};
 const task={id:'study',version:1,input_hash:'h',status:'已完成',delivery:{version:1},
  questions:[{id:'q',market_study_answer:receipt,status:'已回答',answer:'结论'}],
  draft_report:{conclusion:'结论',organization:'research',logics:[{stock_window_readout:true},{stock_window_readout:true}],
   daily_quote_review:{...receipt,fields:['close','volume'].map(field=>({field,observed:61,expected:61,
    consistent_basis:true,unit_known:field==='close',missing_dates:[],conflict_dates:[]}))}}};
 const view=D.dailyQuoteReview(task);
 assert.equal(view.analysis,'2条条件判断');
 assert.match(view.detail,/已复算历史量价变化/);
 assert.doesNotMatch(view.detail,/预测通过|验证通过/);
 for(const edit of [{input_hash:'x'},{task_id:'another'},{research_version:2},{code:'000001.SZ'},
   {question_id:'q2'},{forecast_verified:true},{financial_approval:true}]){
  task.questions[0].market_study_answer={...receipt,...edit};
  assert.doesNotMatch(D.dailyQuoteReview(task).detail,/已复算/);
 }
 task.questions[0].market_study_answer=receipt;
 task.draft_report.daily_quote_review.fields[1].observed--;
 assert.doesNotMatch(D.dailyQuoteReview(task).detail,/已复算/);
});
