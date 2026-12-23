/* Actual bundled workspace and archived report readback; no paid dispatch. */
import fs from 'node:fs/promises';import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const item of process.stdin)input+=item;const options=JSON.parse(input),origin=new URL(options.base).origin;
const record={status:'running',headless:true,checks:[],errors:[],external_requests:[],screens:[],research_dispatches:[],external_model_calls:0,external_data_requests:0};
const check=(name,value)=>{if(!value)throw Error(name);record.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 const context=await browser.newContext({viewport:{width:1440,height:900}}),split=options.cookie.indexOf('=');
 await context.addCookies([{name:options.cookie.slice(0,split),value:options.cookie.slice(split+1),url:options.base,httpOnly:true,sameSite:'Strict'}]);
 await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin===origin||['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests.push(url.href);return route.abort()});
 const page=await context.newPage();page.setDefaultTimeout(10000);page.on('pageerror',error=>record.errors.push(error.message));
 page.on('request',request=>{if(/\/api\/tasks\/[^/]+\/(start|resume|update)$/.test(new URL(request.url()).pathname))record.research_dispatches.push(request.url())});
 await page.goto(options.base);await page.locator('[data-workspace-shell][data-initializing="false"]').waitFor();
 await page.locator('#tasks [data-task="'+options.task_id+'"]').first().click();await page.locator('[data-mode-switch] [data-mode=desk]').click();await page.locator('#view-1').click();
 await page.locator('.desk-sources tbody th').first().waitFor();
 const labels=await page.locator('.desk-sources tbody th').allTextContents();record.data_labels=labels;
 const valueTitles=await page.locator('.desk-sources [data-observation]').evaluateAll(nodes=>nodes.map(node=>node.getAttribute('title')||''));
 check('data value links preserve both requested revenue scopes',valueTitles.filter(value=>value.includes('营业收入')&&value.includes('请求合并报表')).length===2&&valueTitles.filter(value=>value.includes('营业收入')&&value.includes('请求母公司报表')).length===2);
 check('all eight archived values remain reachable',await page.locator('.desk-sources [data-observation]').count()===8);
 for(const [width,height] of [[1440,900],[1024,768],[390,844]])for(const theme of ['light','dark']){
  await page.setViewportSize({width,height});await page.evaluate(async theme=>(await import('/login/theme.js')).setThemePreference(theme),theme);
  await page.locator('#view-3').click();
  for(const profile of ['standard','detailed']){
   await page.locator('[data-report-profile='+profile+']').click();const report=page.frameLocator('#report-frame');await report.locator('.chart svg').last().waitFor();
   const document=await report.locator('#rh-publication-document').textContent().then(JSON.parse),specs=document.blocks.filter(block=>block.kind==='chart').map(block=>block.spec);
   check(width+' '+theme+' '+profile+' both research logics remain',await report.locator('section[id^=logic-]').count()===2);
   check(width+' '+theme+' '+profile+' all four graphs render',await report.locator('.chart svg').count()===4);
   check(width+' '+theme+' '+profile+' report scopes remain visible',specs.filter(spec=>spec.name.includes('合并报表')).length===2&&specs.filter(spec=>spec.name.includes('母公司报表')).length===2);
   check(width+' '+theme+' '+profile+' all values preserve their scopes',document.dataset.rows.length===8&&document.dataset.rows.every(row=>row[1].includes('合并报表')||row[1].includes('母公司报表')));
   check(width+' '+theme+' '+profile+' workspace does not overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   if(theme==='light'){const screen=profile+'-'+width+'.png';await page.screenshot({path:path.join(options.output,screen),animations:'disabled'});record.screens.push(screen)}
  }
 }
 check('reading never dispatches another research',record.research_dispatches.length===0);
 check('no script errors',record.errors.length===0);check('all requests remain local',record.external_requests.length===0);record.status='passed';
}catch(error){record.status='failed';record.error=String(error);throw error}
finally{await browser.close();record.browser_closed=true;await fs.writeFile(path.join(options.output,'browser.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length}))}
