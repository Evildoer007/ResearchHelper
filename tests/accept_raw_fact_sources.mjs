/* Visible same-version raw-value links through the actual offline workbench. */
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {createHash} from 'node:crypto';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
const base=new URL(process.env.RESEARCHHELPER_PACKAGE_URL),output=process.env.RESEARCHHELPER_ACCEPTANCE_DIR;
const mode=process.env.RESEARCHHELPER_SOURCE_MODE||'package',tasks=JSON.parse(process.env.RESEARCHHELPER_SOURCE_TASKS);
const root=path.resolve(path.dirname(new URL(import.meta.url).pathname),'..');
const files={'/workspace.js':'products/app/frontend/workspace.js','/ui/research-data.js':'products/app/frontend/ui/research-data.js','/ui/desk-views.css':'products/app/frontend/ui/desk-views.css'};
const assets=Object.fromEntries(await Promise.all(Object.entries(files).map(async([route,file])=>[route,await readFile(path.join(root,file))])));
const hashes=JSON.parse(process.env.RESEARCHHELPER_SOURCE_ASSET_HASHES||'{}');
const record={status:'running',mode,checks:[],cases:[],screens:[],errors:[],external_requests:0,real_model_calls:0,real_supplier_calls:0,research_started_by_browser:false};
const check=(name,value)=>{assert.equal(value,true,name);record.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 for(const role of ['admin','sales'])for(const [width,height] of [[1440,900],[1024,768],[390,844]])for(const theme of ['light','dark']){
  const context=await browser.newContext({viewport:{width,height},reducedMotion:'reduce'}),page=await context.newPage(),posts=[],overrides=new Set();
  const label=[role,width,theme].join(' ');
  await context.route('**/*',route=>{
   const request=route.request(),url=new URL(request.url());
   if(url.origin!==base.origin&&!['data:','blob:'].includes(url.protocol)){record.external_requests++;return route.abort()}
   if(mode==='source'&&url.origin===base.origin&&assets[url.pathname]){overrides.add(url.pathname);return route.fulfill({status:200,contentType:url.pathname.endsWith('.css')?'text/css':'application/javascript',body:assets[url.pathname]})}
   return route.continue();
  });
  page.on('pageerror',error=>record.errors.push(error.message));page.on('request',request=>{if(request.method()==='POST')posts.push(new URL(request.url()).pathname)});
  const modeButton=async mode=>{const button=page.locator('[data-mode-switch] [data-mode='+mode+']');if(!await button.isVisible())await page.locator('.workbench-head [data-action=tasks]').click();await button.click()};
  try{
   await page.goto(base.href);await page.locator('#login-account').fill(role);await page.locator('#login-password').fill(role==='admin'?'66666666':'88888888');await page.locator('#login-submit').click();
   await page.locator('[data-workspace-shell][data-initializing=false]').waitFor({state:'attached'});
   await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
   if(mode==='source')check(label+' source overrides',overrides.size===3);
   else for(const [route,file] of Object.entries(files)){
    const response=await context.request.get(new URL(route,base).href);check(label+' frozen asset '+route,response.ok()&&createHash('sha256').update(await response.body()).digest('hex')===hashes[file]);
   }
   const item=page.locator('#tasks [data-task="'+tasks[role]+'"]');if(!await item.isVisible())await page.locator('.workbench-head [data-action=tasks]').click();
   await item.click();await page.waitForFunction(id=>selected?.id===id&&!selectingTaskId,tasks[role]);
   await modeButton('desk');await page.locator('#view-2').click();
   const calculation=page.locator('#content [data-draft-calculation=A2]').first();check(label+' range calculation is available',await calculation.isVisible());
   for(const [ref,literal] of [['D2','1.000000000000000001'],['D3','1.000000000000000003']]){
    await calculation.focus();await page.keyboard.press('Enter');
    const dialog=page.locator('#dialog[open]');await dialog.waitFor();
    check(label+' '+ref+' only the two actual inputs',await dialog.locator('tbody tr').count()===2&&await dialog.locator('[data-draft-source=D1]').count()===0);
    const raw=dialog.locator('[data-draft-source='+ref+']');check(label+' '+ref+' full raw literal',await raw.innerText()===literal);
    check(label+' '+ref+' uses the shared number-link style',await raw.evaluate((el,mobile)=>{
     const style=getComputedStyle(el);return parseFloat(style.borderTopWidth)===0&&style.backgroundColor==='rgba(0, 0, 0, 0)'&&el.getBoundingClientRect().height>=(mobile?44:32);
    },width===390));
    if(width===390)check(label+' '+ref+' table keeps readable column widths',await dialog.locator('.draft-facts-table th').nth(1).evaluate(el=>el.getBoundingClientRect().width>=44));
    if(role==='admin'&&ref==='D2'&&((width===1440&&theme==='light')||(width===390&&theme==='dark'))){
     const file=path.join(output,'range-inputs-'+width+'-'+theme+'.png');await page.screenshot({path:file,animations:'disabled'});record.screens.push(file);
    }
    await raw.focus();await page.keyboard.press('Enter');await page.locator('#source-reader').waitFor();
    const field=page.locator('#source-reader .source-field-target');
    check(label+' '+ref+' exact original field is located',await field.count()===1&&(await field.innerText()).includes('unit_nav')&&(await field.innerText()).includes(literal));
    check(label+' '+ref+' source location is valid',await page.locator('.source-api-feedback').innerText()==='');
    check(label+' '+ref+' no document overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await page.keyboard.press('Escape');check(label+' '+ref+' focus returns to the calculation',await calculation.evaluate(el=>el===document.activeElement));
   }
   check(label+' selected research stays partial and unchanged',await page.evaluate(id=>selected.id===id&&selected.status==='部分完成'&&selected.ledger.used.model_calls===0&&selected.ledger.used.data_requests===0,tasks[role]));
   check(label+' no research POST',posts.every(url=>!url.startsWith('/api/tasks')));
   record.cases.push({role,width,theme,raw_fields:['D2','D3'],native_keyboard_actions:true});
  }finally{await context.close()}
 }
 check('no external requests',record.external_requests===0);check('no browser exceptions',record.errors.length===0);record.status='scoped_passed';
}catch(error){record.status='failed';record.error=error.stack||String(error)}
finally{await browser.close();record.browser_closed=true;await writeFile(path.join(output,'browser.json'),JSON.stringify(record,null,2)+'\n')}
console.log(JSON.stringify({status:record.status,mode,cases:record.cases.length,checks:record.checks.length,error:record.error}));if(record.status!=='scoped_passed')process.exitCode=1;
