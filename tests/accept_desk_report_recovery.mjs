/* Direct report recovery: real local endpoint, no research or provider calls. */
import fs from 'node:fs/promises';
import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const chunk of process.stdin)input+=chunk;
const options=JSON.parse(input),origin=new URL(options.base).origin;
const record={status:'running',checks:[],post_paths:[],errors:[],external_requests:[],headless:true,real_model_calls:0,real_supplier_calls:0};
const check=(label,condition)=>{if(!condition)throw Error(label);record.checks.push(label)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 const context=await browser.newContext({reducedMotion:'reduce',viewport:{width:1440,height:900}});
 await context.route('**/*',route=>{
  const url=new URL(route.request().url());
  if(url.origin===origin)return route.continue();
  if(['data:','blob:'].includes(url.protocol))return route.continue();
  record.external_requests.push(url.href);return route.abort();
 });
 if(options.cookie){const [name,...value]=options.cookie.split('=');await context.addCookies([{name,value:value.join('='),url:origin}])}
 const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));
 page.on('request',request=>{const url=new URL(request.url());if(url.origin===origin&&request.method()==='POST')record.post_paths.push(url.pathname)});
 await page.goto(options.base);await page.locator('[data-workspace-shell][data-initializing=false]').waitFor();
 await page.locator('#tasks [data-task="'+options.task_id+'"]').first().click();
 await page.waitForFunction(id=>selected?.id===id&&!selectingTaskId,options.task_id);
 await page.locator('[data-mode-switch] [data-mode=desk]').click();await page.locator('#view-3').click();
 check('report view describes its retained content',(await page.locator('#content').innerText()).includes('报告待保存'));
 check('recovery does not require opening task details',await page.evaluate(()=>contextOpen===false));
 const selector='#content [data-action=retry-save]';
 if(options.baseline){
  check('baseline has no direct report save control',await page.locator(selector).count()===0);
  await page.screenshot({path:path.join(options.output,'before-1440-light.png'),animations:'disabled'});
  record.status='reproduced_missing_report_action';
 }else{
  record.recoveryTargets=[];
  for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
   await page.setViewportSize({width,height});
   for(const theme of ['light','dark']){
    await page.evaluate(theme=>{document.documentElement.dataset.theme=theme;document.documentElement.style.colorScheme=theme},theme);
    const button=page.locator(selector);
    check(width+' '+theme+' has one direct recovery action',await button.count()===1&&await button.isVisible());
    check(width+' '+theme+' has no page overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    const box=await button.boundingBox();
    record.recoveryTargets.push({viewport:width,theme,width:box.width,height:box.height});
    await button.focus();check(width+' '+theme+' is keyboard reachable',await button.evaluate(el=>document.activeElement===el));
    await page.screenshot({path:path.join(options.output,'pending-'+width+'-'+theme+'.png'),animations:'disabled'});
   }
  }
  await page.setViewportSize({width:1440,height:900});
  await page.evaluate(()=>{document.documentElement.dataset.theme='light';document.documentElement.style.colorScheme='light'});
  const retry=page.locator(selector);await retry.focus();
  const routePattern='**/api/tasks/'+options.task_id+'/retry-save';
  let release,notify;const held=new Promise(resolve=>release=resolve),seen=new Promise(resolve=>notify=resolve);
  let first=true;
  const hold=async route=>{
   if(first){first=false;notify();await held;
    if(options.simulateTransportFailure){await route.fulfill({status:500,contentType:'application/json',body:JSON.stringify({error:'受控保存请求失败，已保留正文'})});return}
   }
   await route.continue();
  };
  await page.route(routePattern,hold);
  try{
   const failure=page.waitForResponse(response=>response.url().endsWith('/'+options.task_id+'/retry-save')&&response.request().method()==='POST');
   await page.keyboard.press('Enter');await seen;
   check('in-flight report action is disabled',await retry.isDisabled()&&await retry.getAttribute('aria-busy')==='true');
   await retry.dispatchEvent('click');
   check('duplicate click cannot issue a second request',record.post_paths.filter(value=>value.endsWith('/retry-save')).length===1);
   release();check('controlled save failure is returned',(await failure).status()===500);
   await retry.waitFor({state:'visible'});await page.waitForFunction(()=>!pendingTaskActions.size);
   check('failed save restores its direct action',await retry.isEnabled()&&await retry.getAttribute('aria-busy')===null);
   check('failed save returns keyboard focus',await retry.evaluate(el=>document.activeElement===el));
   check('failed save remains on the report view',await page.locator('#view-3').getAttribute('aria-selected')==='true');
   const success=page.waitForResponse(response=>response.url().endsWith('/'+options.task_id+'/retry-save')&&response.request().method()==='POST');
   await page.keyboard.press('Enter');const response=await success;check('second local save succeeds',response.ok());
   const task=await response.json();await page.waitForFunction(()=>!pendingTaskActions.size);
   check('saving never consumes research calls',task.ledger.used.model_calls===0&&task.ledger.used.data_requests===0);
   check('save preserves task identity and version',task.id===options.task_id&&task.version===1&&task.delivery?.version===1);
   check('report action does not reopen task details',await page.evaluate(()=>contextOpen===false));
   check('successful save preserves report selection',await page.locator('#view-3').getAttribute('aria-selected')==='true');
   check('successful save leaves focus on report navigation',await page.locator('#view-3').evaluate(el=>document.activeElement===el));
   await page.frameLocator('#report-frame').locator('main').waitFor();
   check('saved report retains authored prose',(await page.frameLocator('#report-frame').locator('main').innerText()).includes('正文在保存失败后仍应保留'));
   check('recovery action is removed after delivery',await page.locator(selector).count()===0);
   check('exactly two intentional local retries were sent',record.post_paths.filter(value=>value.endsWith('/retry-save')).length===2);
   check('no research was started or resumed',record.post_paths.every(value=>!/(\/start|\/resume|\/messages|\/update)$/.test(value)));
   await page.screenshot({path:path.join(options.output,'saved-1440-light.png'),animations:'disabled'});
  }finally{release();await page.unrouteAll({behavior:'wait'})}
  for(const target of record.recoveryTargets){
   check(target.viewport+' '+target.theme+' has a usable click target',target.width>=80&&target.height>=44);
  }
  record.status='passed';
 }
 check('no page errors',record.errors.length===0);check('no external requests',record.external_requests.length===0);
 await context.close();
}catch(error){record.status='failed';record.error=String(error);throw error}
finally{await browser.close();record.browser_closed=true;await fs.writeFile(path.join(options.output,'browser.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length}))}
