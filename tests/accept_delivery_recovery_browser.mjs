/* Recover completed prose through the actual packaged primary action. */
import fs from 'node:fs/promises';
import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const chunk of process.stdin)input+=chunk;
const options=JSON.parse(input),origin=new URL(options.base).origin;
const record={status:'running',headless:true,checks:[],post_paths:[],errors:[],external_requests:[],real_data_requests:0,model_calls:0};
const check=(name,value)=>{if(!value)throw Error(name);record.checks.push(name);};
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-gpu']});
try{
 const context=await browser.newContext({viewport:{width:1440,height:900}});
 await context.route('**/*',route=>{
  const request=route.request(),url=new URL(request.url());
  if(url.origin===origin){if(request.method()==='POST')record.post_paths.push(url.pathname);return route.continue();}
  if(['data:','blob:'].includes(url.protocol))return route.continue();
  record.external_requests.push(url.href);return route.abort();
 });
 const split=options.cookie.indexOf('=');
 await context.addCookies([{name:options.cookie.slice(0,split),value:options.cookie.slice(split+1),url:options.base,httpOnly:true,sameSite:'Strict'}]);
 const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));
 await page.goto(options.base);await page.locator('[data-workspace-shell][data-initializing="false"]').waitFor();
 let releaseRead,startedRead;
 const readGate=new Promise(resolve=>releaseRead=resolve),readStarted=new Promise(resolve=>startedRead=resolve);
 await page.route('**/api/tasks/'+options.task_id,async route=>{
  if(route.request().method()==='GET'){startedRead();await readGate;}
  return route.continue();
 });
 const taskResponse=page.waitForResponse(response=>response.url()===options.base+'/api/tasks/'+options.task_id&&response.request().method()==='GET');
 await page.locator('#tasks [data-task="'+options.task_id+'"]').first().click();await readStarted;
 await page.locator('[data-mode-switch] [data-mode=desk]').click();releaseRead();await taskResponse;
 await page.locator('#view-3').click();
 check('a view change preserves the selected task during a delayed read',(await page.locator('#task-title').innerText())!=='新的研究');
 await page.locator('.workbench-head [data-action="artifacts"]').click();
 const retry=page.locator('#task-actions [data-action="retry-save"]');
 check('completed prose offers one local save action',await retry.count()===1&&await retry.isVisible());
 check('no research restart is offered',await page.locator('[data-action="resume"]').count()===0);
 check('report awaiting save is stated without hiding retained content',(await page.locator('#content').innerText()).includes('报告待保存'));
 await page.screenshot({path:path.join(options.output,'recovery-before.png'),animations:'disabled'});
 const savedResponse=page.waitForResponse(response=>response.url()===options.base+'/api/tasks/'+options.task_id+'/retry-save'&&response.request().method()==='POST');
 await retry.click();
 const response=await savedResponse;check('local save request completes successfully',response.ok());
 const task=await response.json();
 record.saved_task_state={status:task.status,error:task.error,facts:task.draft_report?.facts?.length,used:task.ledger?.used};
 check('retry preserves all facts and clears the old fatal error',task.error===null&&task.draft_report.facts.length===(options.expected_fact_count??301));
 check('retry settles the render node',task.nodes.some(row=>row.id==='render'&&row.status==='成功'&&!row.error));
 check('no model or acquisition budget is used',task.ledger.used.model_calls===(options.expected_model_budget??0)&&task.ledger.used.data_requests===(options.expected_data_budget??0));
 await page.locator('#task-context [data-action="close-context"]').click();
 await page.frameLocator('#report-frame').locator('main').waitFor();
 check('the saved client report retains three authored logics',await page.frameLocator('#report-frame').locator('#logic-1,#logic-2,#logic-3').count()===3);
 check('exactly one retry endpoint was used',record.post_paths.filter(value=>value.endsWith('/retry-save')).length===1);
 check('no start, resume or new research was dispatched',record.post_paths.every(value=>!/(\/start|\/resume|\/messages|\/update)$/.test(value)));
 check('no script errors',!record.errors.length);check('no external requests',!record.external_requests.length);
 await page.screenshot({path:path.join(options.output,'recovery-after.png'),animations:'disabled'});
 record.status='passed';await context.close();
}catch(error){record.status='failed';record.error=String(error);throw error;}
finally{await browser.close();record.browser_closed=true;await fs.writeFile(path.join(options.output,'recovery-browser.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length}));}
