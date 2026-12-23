// Candidate originals and independent numeric data stay distinguishable in the actual package UI.
import fs from 'node:fs/promises';import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const part of process.stdin)input+=part;const options=JSON.parse(input),origin=new URL(options.base).origin;
const record={status:'running',headless:true,checks:[],errors:[],external_requests:[],screens:[]};
const check=(name,value)=>{if(!value)throw Error(name);record.checks.push(name);};
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-gpu']});
try {
 const context=await browser.newContext({viewport:{width:1440,height:900}}),split=options.cookie.indexOf('=');
 await context.addCookies([{name:options.cookie.slice(0,split),value:options.cookie.slice(split+1),url:options.base,httpOnly:true,sameSite:'Strict'}]);
 await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin===origin||['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests.push(url.href);return route.abort();});
 const page=await context.newPage();page.setDefaultTimeout(8000);page.on('pageerror',e=>record.errors.push(e.message));await page.goto(options.base);
 await page.locator('[data-workspace-shell][data-initializing="false"]').waitFor();await page.locator('#tasks [data-task="'+options.task_id+'"]').first().click();await page.locator('[data-mode-switch] [data-mode=desk]').click();await page.locator('#view-1').click();
 const library=page.locator('.source-library');if((await library.count())&&(await library.getAttribute('open'))===null)await library.locator('summary').click();
 const candidate=page.locator('#content [data-source="'+options.discovery_source+'"]');await candidate.first().click();await page.locator('#dialog[open]').waitFor();
 check('original candidate name remains available',(await page.locator('#dialog').innerText()).includes(options.original_first_candidate));await page.keyboard.press('Escape');
 for(const [width,height] of [[1440,900],[1024,768],[390,844]])for(const theme of ['light','dark']) {
  await page.setViewportSize({width,height});await page.evaluate(async theme=>(await import('/login/theme.js')).setThemePreference(theme),theme);
  await page.locator('#view-1').click();check(width+' '+theme+' data view remains available',await page.locator('#content').isVisible());
  if(options.inspect_navigation){
   const originals=page.locator('.source-library');if((await originals.getAttribute('open'))===null)await originals.locator('summary').click();
   const rows=await page.evaluate(async id=>(await (await fetch('/api/tasks/'+id)).json()).source_records,options.task_id);
   for(const record of rows.filter(row=>['get_thscode','smart_stock_picking','get_limit_policy'].includes(row.operation))){
    const source=page.locator('.source-library-row').filter({has:page.locator('[data-source=\"'+record.id+'\"]')});
    check(width+' '+theme+' '+record.operation+' has no irrelevant numeric warning',!(await source.innerText()).includes('未关联研究数值'));
   }
   const financial=await page.locator('.source-library-row button').evaluateAll(nodes=>nodes.map(node=>node.getAttribute('aria-label')||''));
   check(width+' '+theme+' both financial originals retain linked counts',financial.filter(text=>text.includes('3条关联记录')).length===2);
  }
  check(width+' '+theme+' no overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.locator('#view-3').click();const report=page.frameLocator('#report-frame');await report.locator('main').waitFor();
  check(width+' '+theme+' report preserves research logics',await report.locator('section[id^=logic-]').count()===(options.logic_count||2));
  if(options.expect_charts!==false){await report.locator('.chart canvas,.chart svg').first().waitFor();check(width+' '+theme+' offline ECharts visualized',await report.locator('.chart canvas,.chart svg').count()>0);}else check(width+' '+theme+' no invented growth chart',await report.locator('.chart').count()===0);
  if(options.scope_notice){
   const summary=await report.locator('#summary').innerText();check(width+' '+theme+' actual financial range visible',summary.includes('2024-12-31')&&summary.includes('2025-12-31')&&summary.includes('尚缺'));
   check(width+' '+theme+' false completeness claim removed',!summary.includes('两期经营原值'));
   check(width+' '+theme+' one concise scope note',await report.locator('.financial-period-scope').count()===1);
  }
  if(options.calendar_periods){
   const text=(await report.locator('main .chart svg text').allTextContents()).join(' ');
   check(width+' '+theme+' period labels show actual interim days',options.calendar_periods.every(period=>text.includes(period)));
   check(width+' '+theme+' normalization baseline visible',await report.locator('main .figure-context').allTextContents().then(rows=>rows.includes(options.calendar_periods[0]+'=100')));
   const data=await report.locator('#rh-publication-document').textContent().then(JSON.parse);
   check(width+' '+theme+' raw frozen periods retained',JSON.stringify([...new Set(data.dataset.rows.map(row=>row[2]))].sort())===JSON.stringify(options.raw_periods));
  }
  if(width===1440&&theme==='light'){const name='industry-report.png';await page.screenshot({path:path.join(options.output,name),animations:'disabled'});record.screens.push(name);}
 }
 if(options.scope_notice){
  await page.locator('[data-report-profile=detailed]').click();const detail=page.frameLocator('#report-frame');await detail.locator('.financial-period-scope').waitFor();
  check('detail preserves the same objective scope',await detail.locator('.financial-period-scope').count()===1&&(await detail.locator('.financial-period-scope').innerText()).includes('2025-12-31'));
  check('detail keeps all three raw observations',await detail.locator('[data-observation-id]').count()>=3);
 }
 if(options.compact_raw_data){
  const detail=page.frameLocator('#report-frame');
  for(const [width,height] of [[1440,900],[1024,768],[390,844]])for(const theme of ['light','dark']){
   await page.setViewportSize({width,height});await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
   check(width+' '+theme+' detail lists each original once',await detail.locator('main [data-observation-id]').count()===3);
   check(width+' '+theme+' detail has only the two necessary raw tables',await detail.locator('main table').count()===2);
   check(width+' '+theme+' no repeated raw-data section',await detail.locator('main #data').count()===0);
  }
 }
 if(options.calendar_periods){
  await page.locator('[data-report-profile=detailed]').click();const detail=page.frameLocator('#report-frame');await detail.locator('main .chart svg').last().waitFor();
  check('detailed D-query table names the report period',await detail.locator('main th').allTextContents().then(rows=>rows.includes('报告期')));
  const probe=await detail.locator('body').evaluate((body,options)=>{
   const frozen=JSON.parse(document.getElementById('rh-publication-document').textContent);
   const spec=Object.values(frozen.visual_sources).find(spec=>spec.auto_visual?.data?.periods?.includes(options.raw_periods[0])&&spec.auto_visual?.scheme==='dumbbell');
   if(!spec)throw Error('No actual raw-period comparison available for tooltip inspection');
   const node=document.getElementById(spec.target),chart=window.echarts.getInstanceByDom(node),option=chart.getOption();
   const before=node.textContent.length;
   const tip=option.tooltip[0].formatter({seriesName:options.raw_periods[0],value:[spec.auto_visual.data.pairs[0][0],0]});
   chart.dispatchAction({type:'showTip',seriesIndex:1,dataIndex:0});chart.getZr().flush();
   return {target:spec.target,before,tip,raw_names:option.series.map(row=>row.name)};
  },options);
  check('actual chart retains its raw series identity',options.raw_periods.every(period=>probe.raw_names.includes(period)));
  check('actual chart tooltip uses the readable date',probe.tip.includes(options.calendar_periods[0])&&!probe.tip.includes(options.raw_periods[0]));
  await page.waitForTimeout(100);
  const tip=await detail.locator('body').evaluate((body,probe)=>{const node=document.getElementById(probe.target),text=node.textContent,chart=window.echarts.getInstanceByDom(node);chart.dispatchAction({type:'hideTip'});return {length:text.length,text};},probe);
  check('tooltip actually renders with the readable date',tip.length>probe.before&&tip.text.includes(options.calendar_periods[0])&&!tip.text.includes(options.raw_periods[0]));
  check('detailed report has no page overflow',await detail.locator('html').evaluate(el=>el.scrollWidth<=innerWidth+1));
 }
 check('no script errors',record.errors.length===0);check('no external resources',record.external_requests.length===0);record.status='passed';await context.close();
} catch(error){record.status='failed';record.error=String(error);throw error;}
finally{await browser.close();record.browser_closed=true;await fs.writeFile(path.join(options.output,'browser.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length}));}
