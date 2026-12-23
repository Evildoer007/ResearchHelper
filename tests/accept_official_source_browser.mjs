/* Real retained public observations through the component and packaged UI. */
import fs from 'node:fs/promises';
import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const chunk of process.stdin)input+=chunk;
const options=JSON.parse(input),root=process.cwd();
const record={status:'running',headless:true,checks:[],errors:[],external_requests:[],model_calls:0,real_provider_requests:0};
const check=(name,value)=>{if(!value)throw Error(name);record.checks.push(name);};
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-gpu']});
try{
 const context=await browser.newContext({viewport:{width:1440,height:900}});
 const origin=options.base?new URL(options.base).origin:null;
 await context.route('**/*',route=>{
  const url=new URL(route.request().url());
  if(url.origin===origin||['data:','blob:'].includes(url.protocol))return route.continue();
  record.external_requests.push(url.href);return route.abort();
 });
 const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));
 if(options.base){
  const split=options.cookie.indexOf('=');
  await context.addCookies([{name:options.cookie.slice(0,split),value:options.cookie.slice(split+1),url:options.base,httpOnly:true,sameSite:'Strict'}]);
  await page.goto(options.base);
  await page.locator('[data-workspace-shell][data-initializing="false"]').waitFor();
  await page.locator('#tasks [data-task="'+options.task_id+'"]').first().click();
  await page.locator('[data-mode-switch] [data-mode=desk]').click();await page.locator('#view-1').click();
 }else{
  await page.setContent('<div class="workspace-shell"><main id="content"></main><div id="reader"></div></div>');
  const source=options.source||path.join(root,'products/app/frontend');
  for(const name of ['ui/research-data.js','ui/desk-sources.js','source-viewer.js'])await page.addScriptTag({path:path.join(source,name)});
  await page.addStyleTag({content:await fs.readFile(path.join(source,'ui/desk-views.css'),'utf8')});
  await page.evaluate(task=>{
   window.retainedTask=task;window.originalTaskJSON=JSON.stringify(task);
   window.renderTask=value=>document.querySelector('#content').innerHTML=window.RHDeskViews.sources(value,{
    esc:text=>String(text??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    sourceRecordName:r=>r.operation,processDetails:()=>'',unverifiedProposal:(_t,r)=>r});
   window.mountOriginal=(index,locator)=>window.RHSourceViewer.mount(document.querySelector('#reader'),{record:window.retainedTask.source_records[index],version:1,locator});
   window.renderTask(task);
  },options.task);
 }
 const composition=page.locator('.observation-matrix--composition');
 if(options.before){
  record.data_sections=await page.locator('[data-source-group]').count();
  await page.evaluate(()=>window.mountOriginal(0,{row:0,field:'unit_nav'}));
  record.nav_original_readable=await page.locator('#source-row:not(:disabled)').count()===1;
  await page.evaluate(()=>window.mountOriginal(1,{member:299,field:'weight'}));
  record.weight_original_readable=await page.locator('.source-field-target').count()===1;
  check('retained inputs reproduce the installed UI defects',record.data_sections===301&&!record.nav_original_readable&&!record.weight_original_readable);
  record.status='reproduced';
 }else{
  check('NAV and index weights occupy two data sections',await page.locator('[data-source-group]').count()===2);
  if(options.base&&options.expected_message){
   check('the actual Chat retains parent and current user messages',await page.locator('#chat .message--user').count()===2);
   check('the current Chat message is the requested new comparison',(await page.locator('#chat .message--user').last().innerText()).trim()===options.expected_message);
  }
  check('all 300 original weights stay in one table',await composition.locator('tbody tr').count()===300);
  if(options.base){
   for(const [width,height] of [[1440,900],[1024,768],[390,844]])for(const theme of ['light','dark']){
    await page.setViewportSize({width,height});await page.evaluate(async theme=>(await import('/login/theme.js')).setThemePreference(theme),theme);
    check(width+' '+theme+' all members retained',await composition.locator('tbody tr').count()===300);
    const dimensions=await page.locator('.observation-scroll--composition').evaluate(el=>({height:el.clientHeight,scroll:el.scrollHeight,limit:innerHeight*.52}));
    check(width+' '+theme+' composition scroll is bounded',dimensions.height<=dimensions.limit+2&&dimensions.scroll>dimensions.height);
    check(width+' '+theme+' no horizontal page overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    check(width+' '+theme+' each weight opens its original',await composition.locator('button[data-draft-source]').count()===300);
    if((width===1440&&theme==='light')||(width===390&&theme==='dark'))await page.screenshot({path:path.join(options.output,'official-data-'+width+'-'+theme+'.png'),animations:'disabled'});
   }
   check('official sources use business names',!(await page.locator('#content').innerText()).includes('official 接口数据'));
   await page.locator('#content [data-draft-source="D1"]').click();
  }else await page.evaluate(()=>window.mountOriginal(0,{row:0,field:'unit_nav'}));
  check('NAV literal value is focused',await page.locator('.source-field-target td').innerText()==='4.1856');
  const reader=options.base?page.locator('#dialog'):page.locator('#reader');
  check('valuation and announcement dates remain distinct',(await reader.innerText()).includes('2026-10-21')&&(await reader.innerText()).includes('2026-10-22'));
  if(options.base){
   await page.keyboard.press('Escape');await composition.locator('tbody tr').last().locator('[data-draft-source]').click();
  }else await page.evaluate(()=>window.mountOriginal(1,{member:299,field:'weight'}));
  check('last weight opens exactly row 300',await page.locator('#source-row').inputValue()==='300');
  check('last weight literal value is focused',await page.locator('.source-field-target td').innerText()==='0.855');
  check('last source code is retained',(await reader.innerText()).includes('688981.SH'));
  await page.locator('#source-row').fill('1');await page.locator('#source-row').press('Tab');
  check('keyboard row navigation preserves the first weight',(await reader.innerText()).includes('0.476'));
  if(!options.base){
   const sheet=options.task.source_records[1].snapshot.parsed.sheet;
   await page.evaluate(sheet=>window.mountOriginal(1,{sheet,row:300,column:9,field:'weight'}),sheet);
   check('reviewed workbook locator reaches the same weight',await page.locator('.source-field-target td').innerText()==='0.855');
   await page.evaluate(()=>window.mountOriginal(1,{excel_row:301,field:'weight'}));
   check('literal workbook row reaches the same weight',await page.locator('.source-field-target td').innerText()==='0.855');
   for(const locator of [{member:true,field:'weight'},{member:300,field:'weight'},{member:0,row:0,field:'weight'},
     {sheet:'foreign',row:300,column:9,field:'weight'},{sheet,row:300,column:8,field:'weight'},{member:0,field:'foreign'}]){
    await page.evaluate(locator=>window.mountOriginal(1,locator),locator);
    check('invalid locator remains explicit '+JSON.stringify(locator),(await page.locator('#reader').innerText()).includes('来源定位无效')&&await page.locator('.source-field-target').count()===0);
   }
   await page.evaluate(()=>{const task=structuredClone(window.retainedTask);task.draft_report.facts[1].value=null;task.draft_report.facts[1].raw_value=null;window.renderTask(task);});
   check('missing weights stay in their own constituent row',await composition.locator('tbody tr').count()===300&&(await composition.locator('tbody tr').first().innerText()).includes('未返回'));
   check('missing weight does not turn into a material excerpt',await page.locator('.source-excerpt').count()===0);
   await page.evaluate(task=>window.renderTask(task),options.large);
   check('1000 real index weights remain in one bounded table',await page.locator('[data-source-group]').count()===2&&await composition.locator('tbody tr').count()===1000);
   check('source snapshots remain unchanged',await page.evaluate(()=>JSON.stringify(window.retainedTask)===window.originalTaskJSON));
  }else{
   await page.keyboard.press('Escape');await page.locator('#view-3').click();
   const report=page.frameLocator('#report-frame');await report.locator('main').waitFor();
   check('all three authored logics remain in the customer report',await report.locator('#logic-1,#logic-2,#logic-3').count()===3);
   if(options.expected_report_scope==='comparison')check('the new comparison is not forced into old investment logic headings',!(await report.locator('main').innerText()).includes('策略逻辑'));
  }
  check('no script errors',!record.errors.length);check('no external resources',!record.external_requests.length);
  record.status='passed';
 }
 await context.close();
}catch(error){record.status='failed';record.error=String(error);throw error;}
finally{
 await browser.close();record.browser_closed=true;
 await fs.writeFile(path.join(options.output,options.before?'before.json':'browser.json'),JSON.stringify(record,null,2));
 console.log(JSON.stringify({status:record.status,checks:record.checks.length}));
}
