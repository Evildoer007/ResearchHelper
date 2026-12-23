/* Read the actual saved task and its frozen range basis; never start a study. */
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {writeFile} from 'node:fs/promises';
import path from 'node:path';
let input='';for await(const chunk of process.stdin)input+=chunk;
const options=JSON.parse(input),base=new URL(options.base),record={status:'running',checks:[],post_paths:[],errors:[],external_requests:0};
const check=(name,value)=>{assert.equal(value,true,name);record.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 const context=await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce'});
 await context.route('**/*',route=>{const request=route.request(),url=new URL(request.url());
  if(url.origin===base.origin){if(request.method()==='POST')record.post_paths.push(url.pathname);return route.continue()}
  if(['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests++;return route.abort();
 });
 const split=options.cookie.indexOf('=');await context.addCookies([{name:options.cookie.slice(0,split),value:options.cookie.slice(split+1),url:options.base,httpOnly:true,sameSite:'Strict'}]);
 const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));
 await page.goto(options.base);await page.locator('[data-workspace-shell][data-initializing=false]').waitFor();
 await page.locator('#tasks [data-task="'+options.task_id+'"]').click();
 await page.waitForFunction(id=>selected?.id===id&&!selectingTaskId,options.task_id);
 check('the selected task retains the two exact range inputs',await page.evaluate(()=>{
  const range=selected.draft_report.calculations.find(row=>row.method==='raw_range_v1');
  return range.minimum==='1.000000000000000001'&&range.maximum==='1.000000000000000003'&&JSON.stringify(range.data_refs)==='["D2","D3"]';
 }));
 await page.locator('[data-mode-switch] [data-mode=desk]').click();await page.locator('#view-2').click();
 check('Desk keeps the same task and exact range',await page.evaluate(id=>selected.id===id&&selected.draft_report.calculations.some(row=>row.method==='raw_range_v1'),options.task_id));
 await page.locator('#view-3').click();
 const paper=page.frameLocator('#report-frame');await paper.locator('main').waitFor();
 check('the client report has one strategy logic',await paper.locator('#logic-1').count()===1);
 check('same-version report data keep exact extrema',await paper.locator('#rh-publication-document').evaluate(el=>{
  const range=JSON.parse(el.textContent).dataset.calculations.find(row=>row.method==='raw_range_v1');
  return range.minimum==='1.000000000000000001'&&range.maximum==='1.000000000000000003';
 }));
 check('no client-facing details disclosure',await paper.locator('main details').count()===0);
 check('no research dispatch',record.post_paths.every(value=>!/(\/start|\/resume|\/messages|\/update)$/.test(value)));
 check('no external requests or script errors',!record.external_requests&&!record.errors.length);
 await page.screenshot({path:path.join(options.output,'saved-exact-range.png'),animations:'disabled'});
 await context.close();record.status='passed';
}catch(error){record.status='failed';record.error=String(error);process.exitCode=1}
finally{await browser.close();record.browser_closed=true;await writeFile(path.join(options.output,'browser.json'),JSON.stringify(record,null,2)+'\n');console.log(JSON.stringify({status:record.status,checks:record.checks.length,error:record.error}))}
