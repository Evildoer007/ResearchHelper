/* Inspect actual packaged reading components without creating research. */
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {createHash} from 'node:crypto';
import {writeFile} from 'node:fs/promises';
import path from 'node:path';
const base=new URL(process.env.RESEARCHHELPER_PACKAGE_URL),output=process.env.RESEARCHHELPER_ACCEPTANCE_DIR;
const vectors=[
 {value:1.125,display:'1.13',expected:'1.13%'},
 {value:-0.0001,display:'-0.0001',expected:'-0.0001%'},
 {value:1.23456e-7,display:'1.23e-7',expected:'1.23e-7%'},
 {value:-1.23456e-9,display:'-1.23e-9',expected:'-1.23e-9%'},
 {value:0,display:'0.00',expected:'0.00%'},
 {value:1.25,display:'1e9999',expected:'1.25%'},
];
const record={status:'running',checks:[],cases:[],errors:[],external_requests:0,real_model_calls:0,real_supplier_calls:0,research_started:false};
const check=(name,value)=>{assert.equal(value,true,name);record.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 for(const role of ['admin','sales'])for(const width of [1440,390]){
  const context=await browser.newContext({viewport:{width,height:width===390?844:900},reducedMotion:'reduce'});
  const page=await context.newPage(),posts=[],label=role+' '+width;
  await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin===base.origin||['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests++;return route.abort()});
  page.on('pageerror',error=>record.errors.push(error.message));
  page.on('request',request=>{if(request.method()==='POST')posts.push(new URL(request.url()).pathname)});
  try{
   await page.goto(base.href);await page.locator('#login-account').fill(role);await page.locator('#login-password').fill(role==='admin'?'66666666':'88888888');await page.locator('#login-submit').click();
   await page.locator('[data-workspace-shell][data-initializing=false]').waitFor({state:'attached'});
   const asset=await context.request.get(new URL('/ui/research-data.js',base).href);assert.equal(asset.status(),200);
   const assetHash=createHash('sha256').update(await asset.body()).digest('hex');
   check(label+' actual component hash',assetHash===process.env.RESEARCHHELPER_CALC_ASSET_SHA);
   await page.waitForFunction(()=>!!window.RHResearchData);
   const readings=await page.evaluate(vectors=>{
    const task={id:'synthetic-reading-runtime',version:1};
    const esc=value=>String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
    const fixture=document.createElement('section');fixture.style.cssText='position:relative;max-width:720px;padding:12px;display:grid;gap:8px';document.body.append(fixture);
    const rows=vectors.map((row,index)=>{
     const calculation={id:'A'+index,label:'合成计算读数',unit:'%',value:row.value,display:row.display};
     const before=JSON.stringify({task,calculation});const node=document.createElement('div');
     node.innerHTML=RHResearchData.calcButton(calculation,task,{esc});fixture.append(node);
     const button=node.querySelector('button');
     return {text:button.querySelector('strong').textContent,task:button.dataset.sourceTask,version:button.dataset.sourceVersion,
      action:button.dataset.draftCalculation,unchanged:JSON.stringify({task,calculation})===before};
    });
    fixture.remove();return rows;
   },vectors);
   for(let index=0;index<vectors.length;index++){
    check(label+' reading '+index,readings[index].text===vectors[index].expected);
    check(label+' binding '+index,readings[index].task==='synthetic-reading-runtime'&&readings[index].version==='1'&&readings[index].action==='A'+index);
    check(label+' retained inputs '+index,readings[index].unchanged);
   }
   check(label+' no research creation or start',!posts.some(url=>url.startsWith('/api/tasks')));
   record.cases.push({role,width,readings:readings.length,asset_sha256:assetHash});
  }finally{await context.close()}
 }
 check('no external requests',record.external_requests===0);check('no browser exceptions',record.errors.length===0);record.status='scoped_passed';
}catch(error){record.status='failed';record.error=error.stack||String(error)}finally{await browser.close();await writeFile(path.join(output,'browser.json'),JSON.stringify(record,null,2)+'\n')}
console.log(JSON.stringify({status:record.status,cases:record.cases.length,checks:record.checks.length,error:record.error}));if(record.status!=='scoped_passed')process.exitCode=1;
