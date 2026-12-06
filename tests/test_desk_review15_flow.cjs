'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const box={window:{}};
for(const name of ['research-data','desk-overview','desk-sources','desk-workingpaper','desk-tracking'])vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../products/app/frontend/ui',name+'.js'),'utf8'),box);
const V=box.window.RHDeskViews,ctx={esc:v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),cutoffLabel:v=>v,unverifiedProposal:(_,v)=>v,processDetails:()=>'',statusTag:v=>v,displayAnswer:(_,q)=>q.answer,knowledgeView:()=>'',collectionWorkingpaper:()=>''};
const base=()=>({id:'t',version:2,objects:[],questions:[]});
test('overview retains the three output routes when only a previous report is saved',()=>{
 const html=V.overview({...base(),delivery:{version:1}},ctx);
 assert.match(html,/版本1已保存，本版尚未保存/);
 assert.deepEqual(Array.from(html.matchAll(/data-stage="(\d+)"/g),match=>match[1]),['1','2','3']);
});
test('round 2 textual excerpts carry their evidence state',()=>{const html=V.sources({...base(),evidence:[{id:'a',text:'采用材料'}],rejected_evidence:[{id:'b',text:'尚未核实'}]},ctx);assert.match(html,/已采用证据/);assert.match(html,/待核验记录/);});
test('round 3 missing calculation links remain visible beside judgment',()=>{const html=V.workingpaper({...base(),draft_report:{logics:[{title:'判断',analysis:'分析',calculation_refs:['missing-calc']}]}},ctx);assert.match(html,/missing-calc未找到对应记录/);assert.match(html,/分析/);});
test('round 4 failure keeps error readable and explains absent data',()=>{const html=V.sources({...base(),status:'失败',error:'读取失败<script>'},ctx);assert.match(html,/本次研究未取得数据或资料/);assert.match(html,/读取失败&lt;script>/);assert.match(html,/source-process/);const partial=V.sources({...base(),status:'失败',error:'读取失败',evidence:[{id:'x',text:'已取得材料'}]},ctx);assert.match(partial,/已取得材料/);assert.doesNotMatch(partial,/本次研究未取得数据或资料/);});
test('workingpaper conditions and version review ignore foreign and outdated records',()=>{
 const thesis={id:'logic',title:'经营判断',support:[],counter:[]};
 const rule={thesis_id:thesis.id,condition:'观察下一季财报',source:'季报',window:'下一季'};
 const task={...base(),theses:[thesis],tracking:[
  {...rule,indicator:'旧条件',research_version:1},
  {...rule,indicator:'其他任务',task_id:'other'},
  {...rule,indicator:'本版条件',task_id:'t',research_version:2},
 ],changes:{research_version:1,added:['old'],current_basis:{evidence:[{id:'old',object:'旧版本',text:'不应显示'}]}}};
 const before=JSON.stringify(task),html=V.workingpaper(task,ctx);
 assert.match(html,/本版条件/);assert.doesNotMatch(html,/旧条件|其他任务/);
 assert.doesNotMatch(V.reportReview(task,ctx),/不应显示/);
 assert.equal(JSON.stringify(task),before);
});
