/* Saved report history: original corrections survive later revisions. */
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {createRequire} from 'node:module';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
const {chromium}=createRequire(import.meta.url)('/Users/haoranxu/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const base=process.env.RESEARCHHELPER_UI_BASE,output=process.env.RESEARCHHELPER_UI_OUTPUT;
const mode=process.env.RESEARCHHELPER_HISTORY_QA_MODE;
const fixture=JSON.parse(await readFile(process.env.RESEARCHHELPER_UI_FIXTURE,'utf8')),ids=fixture.ids;
const record={status:'running',checks:[],contrast_samples:[],errors:[],external_requests:[],screens:[],headless:true,model_calls:0,data_requests:0};
const check=(name,value)=>{assert(value,name);record.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 const context=await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce',acceptDownloads:true});
 await context.route('**/*',route=>{if(new URL(route.request().url()).origin!==base){record.external_requests.push(route.request().url());return route.abort()}return route.continue()});
 const status=await (await context.request.get(base+'/api/auth/status')).json();
 const login=await context.request.post(base+'/api/auth/login',{headers:{'X-ResearchHelper-Token':status.token},data:{account:'admin',password:'66666666'}});
 assert(login.ok(),'The isolated test account could not sign in');
 const page=await context.newPage();page.setDefaultTimeout(12000);page.on('pageerror',error=>record.errors.push(error.message));
 async function ready(){await page.locator('[data-workspace-shell][data-initializing="false"]').waitFor({state:'attached'})}
 async function select(id){await page.locator('[data-task="'+id+'"]').first().click();await page.locator('button[data-mode="desk"]').click();await page.locator('#view-3').click()}
 async function preview(card,id,version,title){
   const popup=page.waitForEvent('popup');
   await card.click();
   const document=await popup;
   try{
     const heading=document.locator('main h1');
     await heading.waitFor();
     const url=new URL(document.url());
     return url.pathname==='/api/tasks/'+id+'/report/'+version&&url.searchParams.get('profile')==='standard'&&
       (await heading.textContent()).trim()===title&&await page.locator('#chat-surface').isVisible();
   }finally{await document.close()}
 }
 const versionOptions=page.locator('#dialog[open] .report-version-option');
 const versionPane=page.locator('#report-version-pane');
 const chooseVersion=version=>page.locator('#dialog[open] [data-review-version="'+version+'"]').click();
 async function history(){await page.locator('.report-version-trigger').click();await versionOptions.first().waitFor()}
 async function readVersion(version){
   await chooseVersion(version);
   await versionPane.getByRole('link',{name:'阅读版本'+version,exact:true}).click();
 }
 async function paper(version,profile,top){
   await page.waitForFunction(({version,profile,top})=>{
     const frame=document.querySelector('#report-frame'),body=frame?.contentDocument?.body;
     return shownReport(selected)?.version===version&&reportReader.isReady(frame)&&body?.dataset.reportVariant===profile&&
       (top===undefined||Math.abs(frame.contentDocument.scrollingElement.scrollTop-top)<=2);
   },{version,profile,top});
 }
 async function exportPaper(version,profile){
   const expectedName=fixture.titles[version-1]+'_v'+version+'_'+(profile==='detailed'?'详细报告':'标准报告')+'.html';
   const response=page.waitForResponse(item=>item.url()===base+'/api/export'&&item.ok());
   const download=page.waitForEvent('download');
   await page.locator('#content .report-export-toggle').click();
   await page.locator('#content [data-export-format=html]').click();
   const receipt=await (await response).json(),file=await download,bytes=await readFile(await file.path());
   check('export keeps the visible task, version, profile and frozen digest',receipt.task_id===ids[0]&&
     receipt.version===version&&receipt.profile===profile&&receipt.report_digest===fixture.digests[version-1]);
   check('same-title exports have a distinct filename for version '+version+' '+profile,
     file.suggestedFilename()===expectedName&&receipt.filename===expectedName);
   check('download has exact saved bytes and text for version '+version,
     createHash('sha256').update(bytes).digest('hex')===receipt.sha256&&bytes.toString('utf8').includes(fixture.conclusions[version-1]));
 }
 const scroll=top=>page.evaluate(value=>{
   const pane=document.querySelector('#report-frame').contentDocument.scrollingElement;
   pane.scrollTop=value;
   return pane.scrollTop;
 },top);
 await page.goto(base);await ready();
 if(mode==='restart'){
  await paper(1,'detailed',320);
  check('fresh service and browser restore the original task and report',
    await page.evaluate(id=>selected.id===id&&artifactsOpen&&stage===3,ids[0]));
  await exportPaper(1,'detailed');
 }else{
 await page.locator('[data-task="'+ids[2]+'"]').first().click();
 await page.waitForFunction(id=>selected?.id===id&&selected.version===2&&selected.previous_delivery?.version===1,ids[2]);
 const previousCard=page.locator('#chat [data-chat-report-task="'+ids[2]+'"][data-chat-report-version="1"]');
 await previousCard.waitFor();
 check('during an update ResChat shows the actual title of the previous report',
   await previousCard.locator('strong').textContent()===fixture.titles[0]);
 check('the pending edition opens the previous report under its original title',
   await preview(previousCard.locator('a.artifact-card'),ids[2],1,fixture.titles[0]));
 await select(ids[0]);
 check('current report remains version two',await page.evaluate(()=>selected.delivery.version===2));
 check('old correction is not attributed to the revised paper',await page.locator('.report-correction-state').count()===0);
 for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
  await page.setViewportSize({width,height});
  for(const theme of ['light','dark']){
   await page.evaluate(theme=>{document.documentElement.dataset.theme=theme;document.documentElement.style.colorScheme=theme},theme);
   await history();
   const colors=await versionPane.locator('.report-version-open').evaluate(el=>({foreground:getComputedStyle(el).color,background:getComputedStyle(el).backgroundColor}));
   const luminance=value=>value.match(/[\d.]+/g).slice(0,3).map(Number).map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
   const foreground=luminance(colors.foreground),background=luminance(colors.background),ratio=(Math.max(foreground,background)+.05)/(Math.min(foreground,background)+.05);
   record.contrast_samples.push({width,theme,...colors,ratio});
   check(width+' '+theme+' version link contrast reaches 4.5 to one',ratio>=4.5);

   check(width+' '+theme+' saved versions are in reverse order',
     JSON.stringify(await versionOptions.locator('strong').allTextContents())===JSON.stringify(['第2版','第1版']));
   for(const version of [2,1]){
     await chooseVersion(version);
     check(width+' '+theme+' opens the selected edition under its own frozen title',
       (await versionPane.locator('.report-version-caption').innerText()).includes(fixture.titles[version-1]));
     check(width+' '+theme+' selected edition has its own notes and report link',
       await versionPane.locator('.report-version-corrections li').count()===(version===1?2:0)&&
       await versionPane.locator('a.report-version-open').getAttribute('href')==='/api/tasks/'+ids[0]+'/report/'+version);
   }
   check(width+' '+theme+' original note markup is literal',await versionPane.locator('.report-version-corrections svg').count()===0&&!(await page.evaluate(()=>window.historyExecuted)));
   check(width+' '+theme+' modal stays inside the viewport',await page.locator('#dialog').evaluate(el=>{const r=el.getBoundingClientRect();return el.scrollWidth<=el.clientWidth&&r.left>=0&&r.right<=innerWidth+1}));
   const corrections=await versionPane.locator('.report-version-corrections').innerText();
   check(width+' '+theme+' original note is fully retained',fixture.notes.every(note=>corrections.includes(note)));
   const name='history-'+width+'-'+theme+'.png';await page.screenshot({path:path.join(output,name),animations:'disabled'});record.screens.push(name);
   await page.keyboard.press('Escape');
   await page.waitForFunction(()=>document.activeElement?.matches('.report-version-trigger'));
   check(width+' '+theme+' closing returns focus to the visible report control',await page.locator('.report-version-trigger').evaluate(el=>el===document.activeElement));
  }
 }
 await page.setViewportSize({width:1440,height:900});
 await page.reload();await ready();await select(ids[0]);await history();
 await chooseVersion(1);
 check('history and notes survive a fresh page read',await versionOptions.count()===2&&await versionPane.locator('.report-version-corrections li').count()===2);
 await readVersion(1);
 await paper(1,'standard',0);
 const standardTop=await scroll(130);
 check('old standard report actually scrolls',standardTop===130);
 await page.waitForFunction(()=>Object.values(draft.deskReadingPositions).some(value=>value.top===130));
 await page.locator('[data-report-profile=detailed]').click();
 await paper(1,'detailed',0);
 const detailedTop=await scroll(320);
 check('detailed profile has its own reading position',detailedTop===320);
 check('selected report version is stored before reload',await page.evaluate(()=>window.ResearchHelperNative.flushWorkspaceDraft()));
 await page.evaluate(()=>{sessionStorage.clear();localStorage.removeItem(draftKey)});
 await page.goto(base);await ready();await paper(1,'detailed',detailedTop);
 check('server draft restores the original edition, profile and body position',await page.evaluate(()=>artifactsOpen&&stage===3&&shownReport(selected)?.version===1));
 await exportPaper(1,'detailed');
 await page.locator('[data-report-profile=standard]').click();
 await paper(1,'standard',standardTop);
 check('standard and detailed profile positions are independent',true);
 await page.locator('#view-2').click();await page.locator('#view-3').click();
 await paper(1,'standard',standardTop);
 check('leaving the report tab restores the body position on return',true);
 const historyURL='**/api/tasks/'+ids[0]+'/report-history';
 await page.route(historyURL,route=>route.fulfill({status:503,contentType:'application/json',body:'{}'}));
 check('the old report position and bookmark were flushed',await page.evaluate(()=>window.ResearchHelperNative.flushWorkspaceDraft()));
 await page.reload();await ready();await paper(2,'standard',0);
 check('an unavailable history temporarily shows the latest verified report',
   await page.evaluate(()=>draft.reportEditions?.[selected.id]?.version===1));
 await page.unroute(historyURL);
 await page.reload();await ready();await paper(1,'standard',standardTop);
 check('a transient history failure preserves the bookmark and reading position',true);
 await page.locator('button[data-mode="chat"]').click();
 const latestCard=page.locator('#chat [data-chat-report-task="'+ids[0]+'"][data-chat-report-version="2"]');
 check('chat card advertises version two while Desk has an older selection',await latestCard.isVisible());
 check('chat card opens the advertised edition instead of the last-read edition',
   await preview(latestCard.locator('a.artifact-card'),ids[0],2,fixture.titles[1]));
 await page.locator('button[data-mode="desk"]').click();
 await paper(1,'standard',standardTop);
 check('chat preview leaves the last-read Desk edition intact',await page.evaluate(()=>shownReport(selected)?.version===1));
 await page.locator('#content [data-action="latest-report"]').click();
 await paper(2,'standard',0);
 await exportPaper(2,'standard');
 check('latest report clears the older bookmark and keeps its own position',
   await page.evaluate(()=>!draft.reportEditions?.[selected.id]));
 for(const version of [1,2]){
  const response=await context.request.get(base+'/api/tasks/'+ids[0]+'/report/'+version);
  const raw=await response.text();
  check('version '+version+' still opens its own frozen document',response.ok()&&raw.includes(fixture.conclusions[version-1]));
 }
 let release,entered,handled;const gate=new Promise(resolve=>release=resolve),reached=new Promise(resolve=>entered=resolve),finished=new Promise(resolve=>handled=resolve);
 const routePattern='**/api/tasks/'+ids[0]+'/report-history?reviews=1';let requests=0;
 await page.route(routePattern,async route=>{requests++;entered();await gate;await route.continue();handled()});
 await page.locator('.report-version-trigger').click();await reached;
 check('pending history disables repeat dispatch',await page.locator('.report-version-trigger').isDisabled());
 await page.evaluate(()=>openReportVersions());check('repeat request remains single flight',requests===1);
 await page.evaluate(id=>setTask(tasks.find(task=>task.id===id)),ids[1]);
 release();await finished;await page.waitForFunction(()=>reportVersionRead===null);
 check('late history never opens over a different task',await page.evaluate(id=>selected.id===id&&!document.querySelector('dialog[open]'),ids[1]));
 await page.unroute(routePattern);
 await select(ids[1]);await history();
 check('another task shows only its own saved version',await versionOptions.count()===1&&await versionPane.locator('.report-version-corrections li').count()===0);
 check('another task never reuses the original notes',!(await page.locator('#dialog-content').innerText()).includes(fixture.notes[0]));
 await page.keyboard.press('Escape');
 const otherPattern='**/api/tasks/'+ids[1]+'/report-history?reviews=1';
 await page.route(otherPattern,route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({task_id:ids[0],reports:[]})}));
 await page.locator('.report-version-trigger').click();
 await page.getByText('交付版本响应无效，请重新读取',{exact:true}).waitFor();
 check('wrong task response is rejected without rendering links',await versionOptions.count()===0);
 await page.keyboard.press('Escape');await page.unroute(otherPattern);
 await history();check('a failed read can be opened again',await versionOptions.count()===1);
 await page.keyboard.press('Escape');
 if(mode==='before-restart'){
   await select(ids[0]);await history();
   await readVersion(1);
   await page.locator('[data-report-profile=detailed]').click();
   await paper(1,'detailed',320);
   check('historical report position and profile are committed before exit',
     await page.evaluate(()=>window.ResearchHelperNative.flushWorkspaceDraft()));
 }
 }
 const snapshots=await Promise.all(ids.map(async id=>{
   const response=await context.request.get(base+'/api/tasks/'+id);
   assert.ok(response.ok());
   return response.json();
 }));
 check('reading report history makes no research dispatch',snapshots.every(task=>
   task.ledger.used.model_calls===0&&task.ledger.used.data_requests===0));
 check('no browser errors',record.errors.length===0);check('no external requests',record.external_requests.length===0);
 record.status='passed';
}catch(error){record.status='failed';record.error=String(error);throw error}
finally{
 await browser.close();record.browser_closed=true;
 const receipt=path.join(output,mode==='restart'?'browser-restart.json':'browser.json');
 await writeFile(receipt,JSON.stringify(record,null,2));
 console.log(JSON.stringify({status:record.status,checks:record.checks.length,receipt,error:record.error}));
}
