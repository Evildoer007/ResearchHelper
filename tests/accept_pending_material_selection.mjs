/* Real local App APIs and visible composer actions; inference is never dispatched. */
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {writeFile} from 'node:fs/promises';
import path from 'node:path';
const base=new URL(process.env.RESEARCHHELPER_PACKAGE_URL),output=process.env.RESEARCHHELPER_ACCEPTANCE_DIR;
assert.equal(base.hostname,'127.0.0.1');
const record={status:'running',checks:[],cases:[],external_requests:0,errors:[],real_model_calls:0,real_supplier_calls:0,research_started:false,headless:true};
const check=(name,value)=>{assert.equal(value,true,name);record.checks.push(name)};
const A={name:'移除材料.txt',mimeType:'text/plain',buffer:Buffer.from('REMOVE_ONLY_20261111，仅供验证移除，不是金融事实。')};
const B={name:'保留材料.txt',mimeType:'text/plain',buffer:Buffer.from('KEEP_ONLY_20261111，仅供验证保留，不是金融事实。')};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 for(const role of ['admin','sales'])for(const width of [1440,390])for(const scenario of ['unsaved','saved','partial','remove_failure','lost_remove','lost_upload','aliases','navigation','duplicate','changed_lost_upload','reconnected_draft']){
  const context=await browser.newContext({viewport:{width,height:width===390?844:900},reducedMotion:'reduce'});
  const page=await context.newPage(),starts=[],creates=[],posts=[];
  const label=role+' '+width+' '+scenario;
  page.on('pageerror',error=>record.errors.push(error.message));
  await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin===base.origin||['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests++;return route.abort()});
  page.on('request',request=>{if(request.method()==='POST'){const url=new URL(request.url());posts.push(url.pathname);if(url.pathname==='/api/tasks')creates.push(request.postDataJSON())}});
  await page.route('**/api/tasks/*/start',async route=>{
   const url=new URL(route.request().url());const response=await context.request.get(new URL(url.pathname.replace(/\/start$/,''),base).href);
   assert.equal(response.status(),200);starts.push(await response.json());
   await route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({error:'仅核对研究输入，未派发模型或取数。'})});
  });
  try{
   await page.goto(base.href);await page.locator('#login-account').fill(role);await page.locator('#login-password').fill(role==='admin'?'66666666':'88888888');await page.locator('#login-submit').click();
   await page.locator('[data-workspace-shell][data-initializing=false]').waitFor({state:'attached'});await page.waitForFunction(()=>typeof workspaceReady!=='undefined'&&workspaceReady&&!initializing);
   await page.locator('#chat-input').fill('核对选择的材料，不作买卖建议。'+label);
   const input=page.locator('#chat-input'),sendButton=page.locator('#chat-form button[type=submit]');
   const add=async files=>{await page.locator('#material-file').setInputFiles(files);await page.waitForFunction(()=>!materialSelectionPending())};
   const send=async()=>{await sendButton.click();await page.waitForFunction(()=>!sending)};
   const remove=async()=>{await page.locator('.material-remove').first().click();await page.waitForFunction(()=>!materialRemovalPending())};
   const reread=async id=>(await context.request.get(new URL('/api/tasks/'+id,base).href)).json();
   const sendWithoutReceipt=async()=>{
    const unavailable=route=>route.abort('failed');
    await page.route('**/api/chat-submissions/*',unavailable);
    try{await send()}finally{await page.unroute('**/api/chat-submissions/*',unavailable)}
   };
   const names=task=>task.materials.map(row=>row.name);
   if(scenario==='unsaved'){
    await add(A);const box=await page.locator('.material-remove').boundingBox();await remove();
    check(label+' local removal creates no task',creates.length===0&&await page.locator('.material-remove').count()===0);
    check(label+' removal target remains touch accessible',box.width>=44&&box.height>=44);
   }else if(scenario==='partial'){
    let failed=false;const fail=async route=>{if(route.request().postDataJSON().name===B.name&&!failed){failed=true;return route.fulfill({status:500,contentType:'application/json',body:JSON.stringify({error:'Controlled second upload failure'})})}return route.continue()};
    await page.route('**/api/tasks/*/material',fail);await add([A,B]);await send();
    check(label+' second upload stops dispatch',failed&&starts.length===0);
    await remove();await page.unroute('**/api/tasks/*/material',fail);await send();
    check(label+' retry uses only retained file',starts.length===1&&JSON.stringify(names(starts[0]))===JSON.stringify([B.name]));
    check(label+' retry keeps one pending task',creates.length===1);
   }else if(scenario==='lost_upload'){
    let failed=false;const fail=async route=>{const response=await route.fetch();if(!failed){failed=true;assert.equal(response.status(),200);return route.fulfill({status:500,contentType:'application/json',body:JSON.stringify({error:'Controlled lost upload acknowledgement'})})}return route.fulfill({response})};
    await page.route('**/api/tasks/*/material',fail);await add(A);await sendWithoutReceipt();
    check(label+' unknown upload outcome prevents dispatch',starts.length===0&&failed);
    await page.unroute('**/api/tasks/*/material',fail);await remove();await send();
    check(label+' unknown upload removed from actual input',starts.length===1&&starts[0].materials.length===0&&creates.length===1);
   }else{
    await add(scenario==='aliases'?[A,{...A,name:'相同内容副本.txt'}]:A);await send();
    check(label+' original upload is archived before stopped dispatch',starts.length===1&&starts[0].materials.length===1);
    const id=starts[0].id;
    if(scenario==='changed_lost_upload'){
     let failed=false;const fail=async route=>{const response=await route.fetch();assert.equal(response.status(),200);failed=true;return route.fulfill({status:500,contentType:'application/json',body:JSON.stringify({error:'Controlled lost upload acknowledgement after changing question'})})};
     await page.route('**/api/tasks/*/material',fail);
     await input.fill('换题后核对附件，仅验证输入绑定。'+label);await sendWithoutReceipt();
     const currentId=await page.evaluate(()=>pendingSubmission?.taskId);
     check(label+' changed question creates its own pending task',failed&&currentId!==id&&creates.length===2&&starts.length===1);
     check(label+' prior receipt and current pending binding differ',await page.evaluate(oldId=>queuedMaterials[0].savedTaskId===oldId&&pendingSubmission.taskId!==oldId,id));
     await page.unroute('**/api/tasks/*/material',fail);await remove();
     check(label+' removal leaves the previous question unchanged',(await reread(id)).materials.length===1);
     check(label+' removal updates only the current pending input',(await reread(currentId)).materials.length===0&&await page.locator('.material-remove').count()===0);
     await send();check(label+' changed question retries with its clean input',starts.length===2&&starts[1].id===currentId&&starts[1].materials.length===0&&creates.length===2);
    }else if(scenario==='reconnected_draft'){
     // Simulate a lost workspace connection, then use the real reconnect initializer.
     // File objects survive this recovery; the former task binding intentionally does not.
     await page.evaluate(async()=>{workspaceReady=false;await init()});
     check(label+' reconnect keeps the file without its old pending binding',await page.evaluate(oldId=>workspaceReady&&!pendingSubmission&&queuedMaterials[0].savedTaskId===oldId,id));
     await remove();
     check(label+' local removal does not edit the earlier task',(await reread(id)).materials.length===1&&posts.filter(x=>x.endsWith('/remove-material')).length===0);
     await send();check(label+' recovered composer creates a clean task',starts.length===2&&starts[1].id!==id&&starts[1].materials.length===0&&creates.length===2);
    }else if(scenario==='remove_failure'||scenario==='lost_remove'){
     const fail=async route=>{if(scenario==='lost_remove'){const response=await route.fetch();assert.equal(response.status(),200)}return route.fulfill({status:500,contentType:'application/json',body:JSON.stringify({error:'Controlled removal acknowledgement failure'})})};
     await page.route('**/api/tasks/*/remove-material',fail);await remove();
     check(label+' unconfirmed removal keeps the file',await page.locator('.material-remove').count()===1);
     check(label+' retry focus and send availability recover',await page.locator('.material-remove').evaluate(node=>node===document.activeElement)&&!await sendButton.isDisabled());
     await page.unroute('**/api/tasks/*/remove-material',fail);
     if(scenario==='lost_remove'){
      check(label+' server really applied the uncertain removal',(await reread(id)).materials.length===0);
      await send();check(label+' selected file is restored before retrying dispatch',starts.length===2&&starts[1].materials.length===1&&starts[1].id===id);
     }else{await remove();await send();check(label+' retry removal reaches the real archive',starts.length===2&&starts[1].materials.length===0)}
    }else if(scenario==='navigation'||scenario==='duplicate'){
     let release,seen;const held=new Promise(resolve=>release=resolve),entered=new Promise(resolve=>seen=resolve);
     const gate=async route=>{seen();await held;await route.continue()};
     await page.route('**/api/tasks/*/remove-material',gate);
     try{
      await page.locator('.material-remove').first().click();await entered;
      check(label+' pending removal retains file and disables send',await page.locator('.material-remove').count()===1&&await sendButton.isDisabled()&&await sendButton.getAttribute('aria-busy')==='true');
      if(scenario==='duplicate'){
       await page.evaluate(()=>{removeQueuedMaterial(0);sendChat()});
       check(label+' repeated actions do not duplicate requests',posts.filter(x=>x.endsWith('/remove-material')).length===1&&starts.length===1);
      }else{
       const reply=await page.evaluate(async()=>api('/api/tasks',{question:'独立阅读任务',research_mode:'current'}));
       if(width===390)await page.locator('.web-control[data-action=tasks]').click();
       await page.evaluate(task=>cacheTask(task),reply);
       await page.locator('.task-item[data-task="'+reply.id+'"]').click();await page.waitForFunction(id=>selected?.id===id&&!selectingTaskId,reply.id);
       await input.fill('另一个任务的草稿保持不变');await input.focus();
       release();await page.waitForFunction(id=>!pendingTaskActions.has(id),id);
       check(label+' late removal does not replace the new task or steal input focus',await page.evaluate(id=>selected.id===id&&document.querySelector('#chat-input').value==='另一个任务的草稿保持不变'&&document.activeElement===document.querySelector('#chat-input'),reply.id));
      }
      release();await page.waitForFunction(id=>!pendingTaskActions.has(id),id);
      check(label+' real archive excludes the removed file',(await reread(id)).materials.length===0);
     }finally{release();await page.unroute('**/api/tasks/*/remove-material',gate)}
    }else if(scenario==='aliases'){
     await remove();check(label+' selected duplicate retains the shared content',(await reread(id)).materials.length===1);
     await remove();await send();check(label+' last copy removal excludes the content',starts.length===2&&starts[1].materials.length===0&&creates.length===1);
    }else{
     await remove();check(label+' actual archive is updated before hiding the chip',(await reread(id)).materials.length===0&&await page.locator('.material-remove').count()===0);
     check(label+' focus returns to the composer',await input.evaluate(node=>node===document.activeElement));
     await send();check(label+' unchanged question reuses the same clean task',starts.length===2&&starts[1].id===id&&starts[1].materials.length===0&&creates.length===1);
    }
   }
   check(label+' no study was started',starts.every(task=>task.status==='待开始'&&task.batch===0&&!task.delivery&&task.ledger.used.model_calls===0&&task.ledger.used.data_requests===0));
   record.cases.push({role,width,scenario,tasks_created:creates.length,start_boundaries_observed:starts.length});
   await writeFile(path.join(output,'browser-progress.json'),JSON.stringify({completed:record.cases.length,checks:record.checks.length,last:{role,width,scenario}}));
  }finally{await context.close()}
 }
 check('no external requests',record.external_requests===0);check('no browser exceptions',record.errors.length===0);record.status='scoped_passed';
}catch(error){record.status='failed';record.error=error.stack||String(error)}
finally{await browser.close();await writeFile(path.join(output,'browser.json'),JSON.stringify(record,null,2)+'\n')}
console.log(JSON.stringify({status:record.status,checks:record.checks.length,cases:record.cases.length,error:record.error}));
if(record.status!=='scoped_passed')process.exitCode=1;
