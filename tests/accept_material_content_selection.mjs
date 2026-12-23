/* Actual composer inputs and local APIs. Start is intercepted before inference. */
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {createHash} from 'node:crypto';
import {writeFile} from 'node:fs/promises';
import path from 'node:path';
const base=new URL(process.env.RESEARCHHELPER_PACKAGE_URL),output=process.env.RESEARCHHELPER_ACCEPTANCE_DIR;
assert.equal(base.hostname,'127.0.0.1');
const record={status:'running',checks:[],cases:[],external_requests:0,errors:[],real_model_calls:0,real_supplier_calls:0,research_started:false,headless:true};
const check=(name,value)=>{assert.equal(value,true,name);record.checks.push(name)};
const epoch=1794326400000;
const A={name:'公告.txt',text:'SELECT_A_20261111',time:epoch};
const B={name:'公告.txt',text:'SELECT_B_20261111',time:epoch};
const S={name:'慢读材料.txt',text:'SELECT_S_20261111',time:epoch};
const U={name:'不可读材料.txt',text:'SELECT_U_20261111',time:epoch};
const sha=text=>createHash('sha256').update(text).digest('hex');
const variants=['picker','drop','paste'].flatMap(channel=>['same_metadata','identical','aliases','unreadable','pending','navigation'].map(scenario=>({channel,scenario})));
variants.push({channel:'picker',scenario:'limit'});
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 for(const role of ['admin','sales'])for(const width of [1440,390])for(const {channel,scenario} of variants){
  const context=await browser.newContext({viewport:{width,height:width===390?844:900},reducedMotion:'reduce'}),page=await context.newPage();
  const label=role+' '+width+' '+channel+' '+scenario,starts=[],posts=[];
  page.on('pageerror',error=>record.errors.push(error.message));
  await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin===base.origin||['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests++;return route.abort()});
  page.on('request',request=>{if(request.method()==='POST')posts.push(new URL(request.url()).pathname)});
  await page.route('**/api/tasks/*/start',async route=>{const url=new URL(route.request().url());const response=await context.request.get(new URL(url.pathname.replace(/\/start$/,''),base).href);assert.equal(response.status(),200);starts.push(await response.json());await route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({error:'仅核对实际输入，没有执行研究。'})})});
  try{
   await page.goto(base.href);await page.locator('#login-account').fill(role);await page.locator('#login-password').fill(role==='admin'?'66666666':'88888888');await page.locator('#login-submit').click();
   await page.locator('[data-workspace-shell][data-initializing=false]').waitFor({state:'attached'});await page.waitForFunction(()=>typeof workspaceReady!=='undefined'&&workspaceReady&&!initializing);
   const input=page.locator('#chat-input'),send=page.locator('#chat-form button[type=submit]');
   let expected=[A,B],expectedQuestion='核对所选材料，不作投资判断。'+label;
   await input.fill(expectedQuestion);
   const select=async(files,wait=true)=>{
    await page.evaluate(({files,channel})=>{
     const transfer=new DataTransfer();for(const file of files)transfer.items.add(new File([file.text],file.name,{type:'text/plain',lastModified:file.time}));
     if(channel==='picker'){const input=document.querySelector('#material-file');input.files=transfer.files;input.dispatchEvent(new Event('change',{bubbles:true}))}
     else if(channel==='drop')document.querySelector('.composer--shared').dispatchEvent(new DragEvent('drop',{dataTransfer:transfer,bubbles:true,cancelable:true}));
     else document.querySelector('#chat-input').dispatchEvent(new ClipboardEvent('paste',{clipboardData:transfer,bubbles:true,cancelable:true}));
    },{files,channel});
    if(wait)await page.waitForFunction(()=>!materialSelectionPending());
   };
   const files=()=>page.evaluate(()=>queuedMaterials.map(item=>({name:item.file.name,hash:item.sha256,status:item.status})));
   const installReadGate=()=>page.evaluate(()=>{
    window.__originalFileRead=File.prototype.arrayBuffer;window.__fileReadEntered=false;
    File.prototype.arrayBuffer=function(){
     if(this.name==='不可读材料.txt')return Promise.reject(new DOMException('Controlled unreadable file','NotReadableError'));
     if(this.name==='慢读材料.txt'){const file=this;window.__fileReadEntered=true;return new Promise(resolve=>{window.__releaseFileRead=()=>resolve(window.__originalFileRead.call(file))})}
     return window.__originalFileRead.call(this);
    };
   });
   const finishRead=async()=>{await page.evaluate(()=>window.__releaseFileRead());await page.waitForFunction(()=>!materialSelectionPending());await page.evaluate(()=>{File.prototype.arrayBuffer=window.__originalFileRead})};
   if(scenario==='same_metadata'){
    await select([A,B]);check(label+' different contents survive identical metadata',(await files()).length===2);
    check(label+' both raw contents are identified',JSON.stringify((await files()).map(row=>row.hash))===JSON.stringify([sha(A.text),sha(B.text)]));
   }else if(scenario==='identical'){
    await select([A,{...A,time:epoch+1000}]);await select([{...A,time:epoch+2000}]);expected=[A];
    check(label+' exact content deduplicates across timestamps and selections',(await files()).length===1);
   }else if(scenario==='aliases'){
    expected=[A,{...A,name:'公告副本.txt'}];await select(expected);
    check(label+' independently selected filenames stay visible',JSON.stringify((await files()).map(row=>row.name))===JSON.stringify(expected.map(file=>file.name)));
   }else if(scenario==='unreadable'){
    await select([A]);await installReadGate();await select([B,U]);
    check(label+' read failure is explicit',await page.locator('#notice').textContent()==='无法读取不可读材料.txt，请重新选择文件');
    check(label+' failed batch preserves the existing file without a partial addition',JSON.stringify((await files()).map(row=>row.hash))===JSON.stringify([sha(A.text)]));
    check(label+' failure restores all input controls',!await send.isDisabled()&&!await page.locator('[data-action=attach]').isDisabled());
    await page.evaluate(()=>{File.prototype.arrayBuffer=window.__originalFileRead});await select([B]);
   }else if(scenario==='limit'){
    expected=Array.from({length:10},(_,i)=>({name:'材料'+i+'.txt',text:'LIMIT_'+i,time:epoch}));await select(expected);
    await select([{name:'超额.txt',text:'LIMIT_EXTRA',time:epoch}]);
    check(label+' excessive addition rolls back without dropping old selections',(await files()).length===10&&await page.locator('#notice').textContent()==='一次最多添加10份材料，总体积不超过50MB');
    await select([{...expected[0],time:epoch+1000}]);check(label+' deduplication precedes the combined file limit',(await files()).length===10);
   }else{
    await installReadGate();await select([A,S],false);await page.waitForFunction(()=>window.__fileReadEntered===true);
    expected=[A,S];
    check(label+' reading shows the selected files and guards destructive actions',(await files()).length===2&&await send.isDisabled()&&await page.locator('[data-action=attach]').isDisabled()&&await page.locator('.material-remove:disabled').count()===2);
    if(scenario==='pending'){
     await page.evaluate(()=>{sendChat();removeQueuedMaterial(0)});
     check(label+' direct shortcuts cannot dispatch incomplete material selection',starts.length===0&&!posts.some(url=>url.startsWith('/api/tasks')));
     expectedQuestion='读取期间编辑的问题'+label;await input.fill(expectedQuestion);await input.focus();await finishRead();
     check(label+' reading preserves the edited question and focus',await input.inputValue()===expectedQuestion&&await input.evaluate(node=>node===document.activeElement));
    }else{
     const other=await page.evaluate(async()=>api('/api/tasks',{question:'独立任务，不运行研究。',research_mode:'current'}));
     await page.evaluate(task=>cacheTask(task),other);
     if(width===390)await page.locator('.web-control[data-action=tasks]').click();
     await page.locator('.task-item[data-task="'+other.id+'"]').click();await page.waitForFunction(id=>selected?.id===id&&!selectingTaskId,other.id);
     await input.fill('另一任务的草稿');await input.focus();await finishRead();
     check(label+' late reading does not alter the other task or its focus',await page.evaluate(id=>selected?.id===id&&queuedMaterials.length===0&&document.querySelector('#chat-input').value==='另一任务的草稿'&&document.activeElement===document.querySelector('#chat-input'),other.id));
     if(width===390)await page.locator('.web-control[data-action=tasks]').click();
     await page.locator('.rail-new-task').click();
     check(label+' original composer retains all selected contents after returning',await input.inputValue()===expectedQuestion&&JSON.stringify((await files()).map(row=>row.hash))===JSON.stringify(expected.map(file=>sha(file.text))));
    }
   }
   check(label+' selection performs no material uploads',!posts.some(url=>url.endsWith('/material'))&&starts.length===0);
   check(label+' selected rows are ready and sending is available',(await files()).every(row=>row.hash?.length===64&&row.status==='待加入研究')&&!await send.isDisabled());
   await send.click();await page.waitForFunction(()=>!sending);
   const actual=starts[0],hashes=actual?.materials.map(row=>row.hash).sort(),desired=[...new Set(expected.map(file=>sha(file.text)))].sort();
   check(label+' actual task retains all distinct input bytes',starts.length===1&&JSON.stringify(hashes)===JSON.stringify(desired));
   check(label+' task question is preserved',actual.question===expectedQuestion);
   check(label+' no study executes',actual.status==='待开始'&&actual.batch===0&&!actual.delivery&&actual.ledger.used.model_calls===0&&actual.ledger.used.data_requests===0);
   record.cases.push({role,width,channel,scenario,visible_files:expected.length,distinct_contents:desired.length});
   await writeFile(path.join(output,'browser-progress.json'),JSON.stringify({completed:record.cases.length,checks:record.checks.length,last:{role,width,channel,scenario}}));
  }finally{await context.close()}
 }
 check('no external requests',record.external_requests===0);check('no browser exceptions',record.errors.length===0);record.status='scoped_passed';
}catch(error){record.status='failed';record.error=error.stack||String(error)}finally{await browser.close();await writeFile(path.join(output,'browser.json'),JSON.stringify(record,null,2)+'\n')}
console.log(JSON.stringify({status:record.status,cases:record.cases.length,checks:record.checks.length,error:record.error}));if(record.status!=='scoped_passed')process.exitCode=1;
