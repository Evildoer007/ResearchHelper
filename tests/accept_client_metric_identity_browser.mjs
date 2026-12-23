/* Read the archived counterexample through the actual bundled workspace. */
import fs from 'node:fs/promises';
import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const part of process.stdin)input+=part;
const options=JSON.parse(input),origin=new URL(options.base).origin;
const record={status:'running',headless:true,checks:[],errors:[],external_requests:[],research_dispatches:[],screens:[],model_calls:0,real_data_requests:0};
const check=(name,value)=>{if(!value)throw Error(name);record.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 const context=await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce'}),split=options.cookie.indexOf('=');
 await context.addCookies([{name:options.cookie.slice(0,split),value:options.cookie.slice(split+1),url:options.base,httpOnly:true,sameSite:'Strict'}]);
 await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin===origin||['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests.push(url.href);return route.abort()});
 const page=await context.newPage();page.setDefaultTimeout(10000);page.on('pageerror',error=>record.errors.push(error.message));
 page.on('request',request=>{if(/\/api\/tasks\/[^/]+\/(start|resume|update)$/.test(new URL(request.url()).pathname))record.research_dispatches.push(request.url())});
 await page.goto(options.base);await page.locator('[data-workspace-shell][data-initializing="false"]').waitFor();
 await page.locator('#tasks [data-task="'+options.task_id+'"]').first().click();await page.locator('[data-mode-switch] [data-mode=desk]').click();await page.locator('#view-1').click();
 await page.locator('.desk-sources tbody th').first().waitFor();
 const labels=await page.locator('.desk-sources tbody th').allTextContents();record.data_labels=labels;
 check('data rows distinguish the two actual requested scopes',labels.length===2&&labels.some(value=>value.includes('请求合并报表'))&&labels.some(value=>value.includes('请求母公司报表')));
 check('all four original values remain reachable',await page.locator('.desk-sources [data-observation]').count()===4);
 const known=page.locator('.desk-sources [data-observation][title*="归"][title*="20251231"]').first();await known.click();await page.locator('#dialog[open]').waitFor();
 check('known parent amount opens its own original field',await page.locator('#dialog-content').textContent().then(value=>value.includes('ths_np_atoopc_stock')&&value.includes('12')));
 await page.keyboard.press('Escape');check('closing the original restores the selected value',await known.evaluate(element=>element===document.activeElement));
 for(const [width,height] of [[1440,900],[1024,768],[390,844]])for(const theme of ['light','dark']){
  await page.setViewportSize({width,height});await page.evaluate(async theme=>(await import('/login/theme.js')).setThemePreference(theme),theme);await page.locator('#view-3').click();
  for(const profile of ['standard','detailed']){
   await page.locator('[data-report-profile='+profile+']').click();const report=page.frameLocator('#report-frame');await report.locator('.chart svg').last().waitFor();
   const document=await report.locator('#rh-publication-document').textContent().then(JSON.parse),body=(await report.locator('main').textContent()).replace(/\s/g,'');
   check(width+' '+theme+' '+profile+' known parent amount is unchanged',body.includes('归母净利润12元')&&!body.includes('归母净利润同比20.00%'));
   check(width+' '+theme+' '+profile+' statement profit uses its own calculation',body.includes('母公司报表净利润同比20.00%'));
   check(width+' '+theme+' '+profile+' both research logics have rendered figures',await report.locator('section[id^=logic-]').evaluateAll(nodes=>nodes.length===2&&nodes.every(node=>node.querySelector('.chart svg'))));
   check(width+' '+theme+' '+profile+' original dataset values and units survive',JSON.stringify(document.dataset.rows.map(row=>[row[3],row[4]]))===JSON.stringify([[20,'元'],[12,'元'],[10,'原始单位待核对'],[12,'原始单位待核对']]));
   check(width+' '+theme+' '+profile+' reading fits the workspace',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   if(profile==='standard'&&width!==1024||profile==='detailed'&&width===1440&&theme==='light'){
    const screen=profile+'-'+width+'-'+theme+'.png';await page.screenshot({path:path.join(options.output,screen),animations:'disabled'});record.screens.push(screen);
   }
  }
 }
 check('reading does not dispatch another research',record.research_dispatches.length===0);
 check('no script errors',record.errors.length===0);check('all requests remain local',record.external_requests.length===0);record.status='passed';
}catch(error){record.status='failed';record.error=String(error);throw error}
finally{await browser.close();record.browser_closed=true;await fs.writeFile(path.join(options.output,'browser.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length}))}
