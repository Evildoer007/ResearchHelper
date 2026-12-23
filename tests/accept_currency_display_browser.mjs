/* Currency labels and financial grouping from the actual offline App assets. */
import fs from 'node:fs/promises';import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const chunk of process.stdin)input+=chunk;const options=JSON.parse(input),origin=new URL(options.base).origin;
const record={status:'running',headless:true,checks:[],errors:[],external_requests:[]};const check=(name,value)=>{if(!value)throw Error(name);record.checks.push(name);};
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-gpu']});
try{
 const context=await browser.newContext({viewport:{width:1440,height:900}});const split=options.cookie.indexOf('=');await context.addCookies([{name:options.cookie.slice(0,split),value:options.cookie.slice(split+1),url:options.base,httpOnly:true,sameSite:'Strict'}]);
 await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin===origin||['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests.push(url.href);return route.abort();});
 const task=await(await context.request.get(options.base+'/api/tasks/'+options.task_id)).json();
 const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));await page.goto(options.base);await page.locator('[data-workspace-shell][data-initializing="false"]').waitFor();await page.locator('#tasks [data-task="'+options.task_id+'"]').first().click();await page.locator('[data-mode-switch] [data-mode=desk]').click();await page.locator('#view-1').click();
 for(const [width,height] of [[1440,900],[1024,768],[390,844]])for(const theme of ['light','dark']){
  await page.setViewportSize({width,height});await page.evaluate(async theme=>(await import('/login/theme.js')).setThemePreference(theme),theme);
  const financeSection=page.locator('#content [data-category="financial"]');
  const marketSection=page.locator('#content [data-category="market"]');
  await financeSection.waitFor({state:'visible'});
  await marketSection.waitFor({state:'visible'});
  check(width+' '+theme+' one complete financial section',await financeSection.count()===1);
  const financial=await financeSection.innerText();
  check(width+' '+theme+' revenue cost profit and cashflow remain together',['营业收入','营业成本','净利润','经营现金流'].every(value=>financial.includes(value)));
  check(width+' '+theme+' financial unknown units are not relabelled as currency',!financial.includes('人民币元'));
  const market=await marketSection.innerText();
  check(width+' '+theme+' HK quote states its actual RMB currency',market.includes('人民币元')&&market.includes('0700.HK'));
  check(width+' '+theme+' no horizontal overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if((width===1440&&theme==='light')||(width===390&&theme==='dark'))await page.screenshot({path:path.join(options.output,'currency-data-'+width+'-'+theme+'.png'),animations:'disabled'});
 }
 await page.locator('#view-3').click();const frame=page.frameLocator('#report-frame');await frame.locator('main .chart svg').first().waitFor();
 check('live ECharts visibly labels RMB',await frame.locator('main .chart svg text').evaluateAll(nodes=>nodes.some(node=>node.textContent.includes('人民币元'))));
 check('three research logics remain intact',await frame.locator('#logic-1,#logic-2,#logic-3').count()===3);
 const data=await frame.locator('#rh-publication-document').evaluate(node=>JSON.parse(node.textContent).dataset);check('eight price rows carry the same report/export unit',data.rows.length===16&&data.rows.filter(row=>row[4]==='人民币元').length===8);
 for(const profile of ['standard','detailed']){
  const report=await context.newPage();report.on('pageerror',error=>record.errors.push(error.message));await report.goto(options.base+'/api/tasks/'+options.task_id+'/report?profile='+profile);await report.locator('main .chart svg').first().waitFor();
  check(profile+' standalone charts display RMB',await report.locator('main .chart svg text').evaluateAll(nodes=>nodes.some(node=>node.textContent.includes('人民币元'))));
  const box=await report.locator('main').boundingBox();check(profile+' paper keeps A4 reading width',box.width>=790&&box.width<=797);
  if(profile==='detailed'){
   for(const width of [1440,740,390]){
    await report.setViewportSize({width,height:900});
    await report.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const intact=await report.locator('main .evidence-ledger :is(thead th,td)').evaluateAll(cells=>
     cells.length>0&&cells.every(cell=>{
      const range=document.createRange();
      range.selectNodeContents(cell);
      const lines=new Set(Array.from(range.getClientRects(),rect=>Math.round(rect.top)));
      return lines.size<=1&&cell.scrollWidth<=cell.clientWidth+1;
     }));
    check('detailed preview '+width+' keeps dates and numbers on a single line',intact);
   }
   await report.setViewportSize({width:1440,height:900});
   const originalRawTable=options.check_table_page_flow?await report.locator('#data table').evaluate(node=>node.outerHTML):null;
   await report.emulateMedia({media:'print'});await report.evaluate(()=>window.dispatchEvent(new Event('beforeprint')));
   check('detailed A4 value tables keep numeric cells on one line',await report.locator('main .evidence-ledger td').evaluateAll(nodes=>nodes.length>0&&nodes.every(node=>{const range=document.createRange();range.selectNodeContents(node);return [...range.getClientRects()].every(rect=>rect.height<=17)&&getComputedStyle(node).whiteSpace==='nowrap'&&node.scrollWidth<=node.clientWidth+1})));
   check('detailed print figures use stable table rows',await report.locator('main .paper-figure-group').evaluateAll(nodes=>nodes.length>0&&nodes.every(node=>getComputedStyle(node).display==='table')));
   check('detailed heading precedes its first plot',await report.locator('main').evaluate(main=>main.querySelector('h1').getBoundingClientRect().bottom<main.querySelector('.chart').getBoundingClientRect().top));
   if(options.check_calculation_groups){
    check('all fourteen calculation groups keep formula conditions and result',await report.locator('main .calculation-reading').evaluateAll(nodes=>nodes.length===14&&nodes.every(node=>node.querySelector('math')&&node.lastElementChild.textContent.startsWith('结果：'))));
    check('calculation groups reserve a single print unit',await report.locator('main .calculation-reading').evaluateAll(nodes=>nodes.every(node=>getComputedStyle(node).breakInside==='avoid')));
   }
   if(options.check_table_page_flow){
    check('sixteen raw rows remain visible in one print table',await report.locator('#data .rh-print-table-parts').count()===0&&await report.locator('#data table').evaluate(node=>node.classList.contains('publication-table--short')&&node.tBodies[0].rows.length===16));
    check('page-fitting table keeps every observation identity',await report.locator('#data tr[data-observation-id]').evaluateAll(rows=>rows.length===16&&new Set(rows.map(row=>row.dataset.observationId)).size===16));
   }
   await report.emulateMedia({media:'screen'});await report.evaluate(()=>window.dispatchEvent(new Event('afterprint')));
   if(options.check_table_page_flow)check('closing print restores the raw table exactly',await report.locator('#data table').evaluate(node=>node.outerHTML)===originalRawTable);
  }
  await report.screenshot({path:path.join(options.output,profile+'-currency-report.png'),fullPage:profile==='standard',animations:'disabled'});await report.close();
 }
 const final=await(await context.request.get(options.base+'/api/tasks/'+options.task_id)).json();check('inspection leaves raw units values and budget unchanged',JSON.stringify(task.draft_report.facts)===JSON.stringify(final.draft_report.facts)&&JSON.stringify(task.ledger.used)===JSON.stringify(final.ledger.used));
 check('no script errors',!record.errors.length);check('no external requests',!record.external_requests.length);record.status='passed';await context.close();
}catch(error){record.status='failed';record.error=String(error);throw error;}
finally{await browser.close();record.browser_closed=true;await fs.writeFile(path.join(options.output,'browser.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length}));}
