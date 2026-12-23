/* Inspect refreshed report data and its frozen prior version in the actual App UI. */
import fs from 'node:fs/promises';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const chunk of process.stdin)input+=chunk;
const options=JSON.parse(input),origin=new URL(options.base).origin;
const record={status:'running',headless:true,checks:[],errors:[],external_requests:[]};
const check=(name,value)=>{if(!value)throw Error(name);record.checks.push(name);};
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-gpu']});
try{
 const context=await browser.newContext({viewport:{width:1440,height:900}});
 const split=options.cookie.indexOf('=');await context.addCookies([{name:options.cookie.slice(0,split),value:options.cookie.slice(split+1),url:options.base,httpOnly:true,sameSite:'Strict'}]);
 await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin===origin||['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests.push(url.href);return route.abort();});
 const response=await context.request.get(options.base+'/api/tasks/'+options.task_id);const task=await response.json();
 check('version2 has sixteen adopted observations rather than duplicate old and new rows',task.version===2&&task.draft_report.facts.length===16);
 const old=await context.request.get(options.base+'/api/tasks/'+options.task_id+'/report/1');
 check('frozen version1 remains byte identical',old.ok()&&createHash('sha256').update(await old.body()).digest('hex')===task.qa_update_baseline.html_sha256);
 const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));await page.goto(options.base);
 await page.locator('[data-workspace-shell][data-initializing="false"]').waitFor();await page.locator('#tasks [data-task="'+options.task_id+'"]').first().click();await page.locator('[data-mode-switch] [data-mode=desk]').click();await page.locator('#view-1').click();await page.locator('.source-library summary').click();
 for(const [width,height] of [[1440,900],[1024,768],[390,844]])for(const theme of ['light','dark']){
  await page.setViewportSize({width,height});await page.evaluate(async theme=>(await import('/login/theme.js')).setThemePreference(theme),theme);
  const library=page.locator('.source-library-list');const copy=await library.innerText();
  const counts=[...copy.matchAll(/(\d+)条关联记录/g)].map(match=>Number(match[1]));
  check(width+' '+theme+' financial and price observations remain linked exactly once',counts.reduce((a,b)=>a+b,0)===16);
  check(width+' '+theme+' prior originals carry their original version',copy.includes('版本1留存'));
  check(width+' '+theme+' all ten originals remain reachable',await library.locator('[data-source]').count()===10);
  check(width+' '+theme+' no horizontal overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if((width===1440&&theme==='light')||(width===390&&theme==='dark'))await page.screenshot({path:path.join(options.output,'update-data-'+width+'-'+theme+'.png'),animations:'disabled'});
 }
 await page.locator('#view-3').click();const report=page.frameLocator('#report-frame');await report.locator('main').waitFor();
 check('all three authored research logics survive',await report.locator('#logic-1,#logic-2,#logic-3').count()===3);
 check('available actual data produces a chart',await report.locator('main .chart').count()>0);
 check('saved report excludes local runtime errors',!(await report.locator('main').innerText()).includes('Controlled active update'));
 const final=await(await context.request.get(options.base+'/api/tasks/'+options.task_id)).json();
 check('reading and old-version navigation do not spend research budget',JSON.stringify(final.ledger.used)===JSON.stringify(task.ledger.used));
 check('no script errors',!record.errors.length);check('no external requests',!record.external_requests.length);record.status='passed';await context.close();
}catch(error){record.status='failed';record.error=String(error);throw error;}
finally{await browser.close();record.browser_closed=true;await fs.writeFile(path.join(options.output,'browser.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length}));}
