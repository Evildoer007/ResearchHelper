// Read the actual package UI against its private, synthetic financial replay.
import fs from 'node:fs/promises';
import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const chunk of process.stdin)input+=chunk;
const options=JSON.parse(input),origin=new URL(options.base).origin;
const record={status:'running',headless:true,checks:[],errors:[],external_requests:[],screens:[]};
const check=(name,valid)=>{if(!valid)throw Error(name);record.checks.push(name);};
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-gpu']});
try{
 const context=await browser.newContext({viewport:{width:1440,height:900},deviceScaleFactor:1});
 const separator=options.cookie.indexOf('=');
 await context.addCookies([{name:options.cookie.slice(0,separator),value:options.cookie.slice(separator+1),url:options.base,httpOnly:true,sameSite:'Strict'}]);
 await context.route('**/*',route=>{
  const url=new URL(route.request().url());if(url.origin===origin||['data:','blob:'].includes(url.protocol))return route.continue();
  record.external_requests.push(route.request().url());return route.abort();
 });
 const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));
 await page.goto(options.base);
 await page.locator('[data-workspace-shell][data-initializing="false"]').waitFor();
 await page.locator('#tasks [data-task="'+options.task_id+'"]').first().click();
 await page.locator('[data-mode-switch] [data-mode=desk]').click();
 await page.locator('#view-1').click();
 await page.locator('.source-library summary').click();
 for(const [width,height] of [[1440,900],[1024,768],[390,844]])for(const theme of ['light','dark']){
  await page.setViewportSize({width,height});
  await page.evaluate(async theme=>(await import('/login/theme.js')).setThemePreference(theme),theme);
  const library=page.locator('.source-library-list');
  check(width+' '+theme+' both original sources remain linked',await library.locator('.source-library-row').count()===2);
  const copy=await library.innerText();
  const adopted=[...copy.matchAll(/(\d+)条关联记录/g)].map(match=>Number(match[1])).sort();
  check(width+' '+theme+' actual adopted counts remain visible',JSON.stringify(adopted)===JSON.stringify((options.linked_counts||[3,3]).slice().sort()));
  check(width+' '+theme+' partial source is not labelled wholly unused',!copy.includes('未用于报告'));
  check(width+' '+theme+' original source remains reachable',await library.locator('button[data-source]').count()===2);
  check(width+' '+theme+' filtered source numbers do not enter the observation matrix',!(await page.locator('#content').innerText()).includes('987654321'));
  check(width+' '+theme+' no horizontal overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if((width===1440&&theme==='light')||(width===390&&theme==='dark')){
   const name='financial-desk-'+width+'-'+theme+'.png';await page.screenshot({path:path.join(options.output,name),animations:'disabled'});record.screens.push(name);
  }
 }
 await page.locator('.source-library-list button[data-source]').first().click();
 await page.locator('#dialog[open]').waitFor();
 if(options.original_row){
  const row=page.locator('#source-row');
  await row.fill(String(options.original_row));
  await row.press('Tab');
  check('original row navigation reaches the requested observation',await row.inputValue()===String(options.original_row)&&!(await row.getAttribute('aria-invalid')));
 }
 check('original still contains excluded response cells',(await page.locator('#dialog').textContent()).includes('987654321'));
 await page.keyboard.press('Escape');await page.locator('#view-3').click();
 const report=page.frameLocator('#report-frame');await report.locator('main').waitFor();
 check('customer report excludes rejected numbers',!(await report.locator('main').innerText()).includes('987654321'));
 check('customer report has all three research logics',await report.locator('#logic-1,#logic-2,#logic-3').count()===3);
 check('no script errors',record.errors.length===0);check('no external resources',record.external_requests.length===0);
 record.status='passed';await context.close();
}catch(error){record.status='failed';record.error=String(error);throw error;}
finally{await browser.close();record.browser_closed=true;await fs.writeFile(path.join(options.output,'browser.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length}));}
