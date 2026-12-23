/* Read saved offline tasks, then exercise isolated boundary-state components. */
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {createHash} from 'node:crypto';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
const base=new URL(process.env.RESEARCHHELPER_PACKAGE_URL),output=process.env.RESEARCHHELPER_ACCEPTANCE_DIR;
const mode=process.env.RESEARCHHELPER_STATUS_MODE||'package';
const root=path.resolve(path.dirname(new URL(import.meta.url).pathname),'..');
const vectors=JSON.parse(await readFile(new URL('./fixtures/saved-draft-status.json',import.meta.url),'utf8'));
const files={'/workspace.js':'products/app/frontend/workspace.js','/ui/research-data.js':'products/app/frontend/ui/research-data.js','/ui/research-process.js':'products/app/frontend/ui/research-process.js'};
const sources=Object.fromEntries(await Promise.all(Object.entries(files).map(async([route,file])=>[route,await readFile(path.join(root,file))])));
const expected=JSON.parse(process.env.RESEARCHHELPER_STATUS_ASSET_HASHES||'{}');
const seeded=JSON.parse(process.env.RESEARCHHELPER_STATUS_TASKS||'{}');
const record={status:'running',mode,checks:[],cases:[],screens:[],errors:[],external_requests:0,real_model_calls:0,real_supplier_calls:0,research_started_by_browser:false};
const check=(name,value)=>{assert.equal(value,true,name);record.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 const scenes=mode==='baseline'?[['admin',1440,900,'light'],['admin',390,844,'light']]:['admin','sales'].flatMap(role=>[[1440,900],[1024,768],[390,844]].flatMap(([width,height])=>['light','dark'].map(theme=>[role,width,height,theme])));
 for(const [role,width,height,theme] of scenes){
  const context=await browser.newContext({viewport:{width,height},reducedMotion:'reduce'}),page=await context.newPage(),posts=[],overrides=new Set();
  const label=[role,width,theme].join(' ');
  await context.route('**/*',route=>{
   const url=new URL(route.request().url());
   if(url.origin!==base.origin&&!['data:','blob:'].includes(url.protocol)){record.external_requests++;return route.abort()}
   if(mode==='source'&&url.origin===base.origin&&sources[url.pathname]){overrides.add(url.pathname);return route.fulfill({status:200,contentType:'application/javascript',body:sources[url.pathname]})}
   return route.continue();
  });
  page.on('pageerror',error=>record.errors.push(error.message));page.on('request',request=>{if(request.method()==='POST')posts.push(new URL(request.url()).pathname)});
  try{
   await page.goto(base.href);await page.locator('#login-account').fill(role);await page.locator('#login-password').fill(role==='admin'?'66666666':'88888888');await page.locator('#login-submit').click();
   await page.locator('[data-workspace-shell][data-initializing=false]').waitFor({state:'attached'});
   await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
   if(mode==='source')check(label+' current source overrides',overrides.size===3);
   else for(const [route,file] of Object.entries(files)){
    const response=await context.request.get(new URL(route,base).href);assert.equal(response.status(),200);
    check(label+' frozen asset '+route,createHash('sha256').update(await response.body()).digest('hex')===expected[file]);
   }
   if(seeded[role]){
    const item=page.locator('#tasks [data-task="'+seeded[role]+'"]');
    if(!await item.isVisible())await page.locator('.workbench-head [data-action="tasks"]').click();
    await item.click();
    await page.waitForFunction(id=>selected?.id===id&&!selectingTaskId,seeded[role]);
    const card=page.locator('#chat .artifact-card'),status=card.locator('.artifact-card__meta');
    check(label+' selected draft is marked on its report card',await status.innerText()==='研究草稿，版本1'&&await card.isVisible());
    check(label+' delivered reply has no second status or process control',await page.locator('#chat .rh-process, #chat details').count()===0);
    check(label+' canonical research remains partial',await page.evaluate(()=>selected.status==='部分完成'&&selected.delivery.kind==='research_draft'));
    check(label+' status metadata stays visually quiet',await page.locator('#task-meta').getAttribute('class')==='sr-only');
    check(label+' saved report has one preview and one copy control',await card.count()===1&&
     await page.locator('#chat article.message--assistant :is(a,button)').count()===2);
    check(label+' report title and status are separate from the copied text',await card.evaluate(el=>
     el.closest('.message__content').querySelector('.message__body').textContent.trim().endsWith('本文仅用于本地界面验收。')&&
     !el.closest('.message__body')));
    check(label+' saved status contrast',await status.evaluate(el=>{
     const canvas=document.createElement('canvas');canvas.width=canvas.height=1;
     const paint=canvas.getContext('2d',{willReadFrequently:true});
     const rgb=color=>{
      paint.clearRect(0,0,1,1);paint.fillStyle=color;paint.fillRect(0,0,1,1);
      const [r,g,b,a]=paint.getImageData(0,0,1,1).data;return [r,g,b,a/255];
     };
     const mix=(top,bottom)=>top.slice(0,3).map((v,i)=>v*top[3]+bottom[i]*(1-top[3]));
     let background=[255,255,255];const ancestors=[];for(let node=el;node;node=node.parentElement)ancestors.push(node);
     for(const node of ancestors.reverse())background=mix(rgb(getComputedStyle(node).backgroundColor),background);
     const foreground=mix(rgb(getComputedStyle(el).color),background);
     const luminance=color=>color.map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
     const a=luminance(foreground),b=luminance(background);return (Math.max(a,b)+.05)/(Math.min(a,b)+.05)>=4.5;
    }));
    if(width===1440){
     await page.evaluate(()=>document.body.style.zoom='2');
     check(label+' saved status at two times layout scale',await status.isVisible()&&await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
     await page.evaluate(()=>document.body.style.zoom='');
    }
    if(role==='admin'&&((width===1440&&theme==='light')||(width===390&&theme==='dark'))){
     const screen=path.join(output,'actual-saved-draft-'+width+'-'+theme+'.png');await page.screenshot({path:screen,animations:'disabled'});record.screens.push(screen);
    }
    await card.focus();
    check(label+' report card takes keyboard focus',await card.evaluate(el=>el===document.activeElement));
    if(role==='admin'){
     await card.press('Enter');
     await page.locator('#view-3[aria-selected=true]').waitFor();
     check(label+' report preview keeps the same saved draft',await page.evaluate(id=>selected.id===id&&artifactsOpen,seeded[role]));
     const chatSwitch=page.locator('[data-mode-switch] [data-mode=chat]');
     if(!await chatSwitch.isVisible())await page.locator('.workbench-head [data-action="tasks"]').click();
     await chatSwitch.click();
    }else{
     const opening=page.waitForEvent('popup');
     await card.press('Enter');
     const report=await opening;
     try{
      check(label+' report opens directly without Desk',await report.locator('main h1').innerText()==='报告保存状态'&&
       await page.locator('[data-mode-switch] [data-mode=desk]').isHidden());
     }finally{await report.close()}
    }
   }
   const results=await page.evaluate(({vectors,baseline})=>{
    const controller=RHResearchProcess.create(),chat=document.querySelector('#chat'),meta=document.querySelector('#task-meta');
    document.querySelector('#chat-surface').classList.remove('chat-surface--empty');chat.replaceChildren();
    const rows=baseline?vectors.cases.slice(0,1):vectors.cases;
    const outputs=[];
    for(const row of rows){
     const task={...structuredClone(vectors.base),...row.changes,nodes:[{id:'render',title:'保存报告',status:'成功'}]};
     if(row.delivery_changes)task.delivery={...task.delivery,...row.delivery_changes};
     if(task.status==='失败')task.error='合成失败原因，保留恢复入口。';
     const before=JSON.stringify(task);
     meta.innerHTML=typeof taskStatusTag==='function'?taskStatusTag(task):statusTag(task.status);
     const template=document.createElement('template');template.innerHTML=controller.html(task,{progress:'已处理1/1项'});
     const previous=chat.firstElementChild,incoming=template.content.firstElementChild;
     const current=previous?controller.reconcile(previous,incoming):incoming;
     if(current!==previous)chat.replaceChildren(current);
     const badge=meta.querySelector('.status'),status=current.querySelector('.runtime-state-label');
     outputs.push({name:row.name,label:badge.textContent,tone:badge.dataset.tone,process:status.textContent,title:status.title,
      raw:badge.dataset.researchStatus,regions:current.querySelectorAll('[role=status]').length,
      failure:current.querySelector('.process-failure')?.textContent||'',unchanged:JSON.stringify(task)===before});
    }
    const task={...structuredClone(vectors.base),status:'运行中',nodes:[{id:'render',title:'保存报告',status:'运行中'}]};
    meta.innerHTML=typeof taskStatusTag==='function'?taskStatusTag(task):statusTag(task.status);
    const template=document.createElement('template');template.innerHTML=controller.html(task,{progress:'已处理1/1项'});chat.replaceChildren(template.content);
    window.savedStatusFixture={controller,task,chat};
    return outputs;
   },{vectors,baseline:mode==='baseline'});
   for(const [index,result] of results.entries()){
    const wanted=mode==='baseline'?{label:'部分完成',tone:'attention',process:'研究部分完成'}:vectors.cases[index];
    check(label+' '+result.name+' label',result.label===wanted.label&&result.process===wanted.process&&result.tone===wanted.tone);
    check(label+' '+result.name+' immutable and one live region',result.unchanged&&result.regions===1);
    if(mode!=='baseline')check(label+' '+result.name+' research state retained',result.raw===(vectors.cases[index].changes?.status||vectors.base.status));
    if(result.name==='failed_with_saved_draft')check(label+' actual failure remains visible',result.failure==='合成失败原因，保留恢复入口。');
   }
   const summary=page.locator('.chat-progress>summary');await summary.focus();await page.keyboard.press('Space');
   const retained=await page.evaluate(()=>{
    const {controller,task,chat}=savedStatusFixture,details=chat.querySelector('details'),summary=details.querySelector('summary'),open=details.open;
    const template=document.createElement('template');template.innerHTML=controller.html(task,{progress:'已处理1/1项'});
    const result=controller.reconcile(chat.firstElementChild,template.content.firstElementChild);
    return {same:result===chat.firstElementChild&&summary===document.activeElement,open:details.open===open};
   });
   check(label+' polling retains disclosure and focus',retained.same&&retained.open);
   check(label+' no horizontal overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
   check(label+' no research request',!posts.some(url=>url.startsWith('/api/tasks')));
   if(role==='admin'&&((width===1440&&theme==='light')||(width===390&&theme===(mode==='baseline'?'light':'dark')))){
    const screen=path.join(output,'status-'+mode+'-'+width+'-'+theme+'.png');await page.screenshot({path:screen,animations:'disabled'});record.screens.push(screen);
   }
   record.cases.push({role,width,theme,states:results});
  }finally{await context.close()}
 }
 check('no external requests',record.external_requests===0);check('no browser exceptions',record.errors.length===0);record.status='scoped_passed';
}catch(error){record.status='failed';record.error=error.stack||String(error)}finally{await browser.close();await writeFile(path.join(output,'browser.json'),JSON.stringify(record,null,2)+'\n')}
console.log(JSON.stringify({status:record.status,mode,cases:record.cases.length,checks:record.checks.length,error:record.error}));if(record.status!=='scoped_passed')process.exitCode=1;
