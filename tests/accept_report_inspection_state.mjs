/* Actual ECharts point selection and shared offline report-inspector lifecycle. */
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import path from 'node:path';
const source=path.resolve(process.env.RESEARCHHELPER_INSPECTION_HTML),output=path.resolve(process.env.RESEARCHHELPER_INSPECTION_OUTPUT);
await mkdir(output,{recursive:true});
const original=await readFile(source),record={status:'running',source,html_sha256:createHash('sha256').update(original).digest('hex'),checks:[],cases:[],errors:[],external_requests:0,real_model_calls:0,real_supplier_calls:0};
const check=(name,value)=>{assert.equal(value,true,name);record.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
  const context=await browser.newContext({viewport:{width,height},reducedMotion:'reduce'}),page=await context.newPage();
  await page.route(/^https?:/,route=>{record.external_requests++;return route.abort()});page.on('pageerror',error=>record.errors.push(error.message));
  try{
   await page.goto(pathToFileURL(source).href);await page.locator('#inspection-chart svg').waitFor();
   const start=await page.locator('#report-records').innerHTML();
   const selected=()=>page.locator('[data-chart-selected]').evaluateAll(rows=>rows.map(row=>row.dataset.observationId));
   const openPoint=async()=>{
    const point=await page.locator('#inspection-chart').evaluate(el=>{const chart=echarts.getInstanceByDom(el),[x,y]=chart.convertToPixel({seriesIndex:0},[0,.5]),r=el.getBoundingClientRect();return {x:r.left+x,y:r.top+y}});
    await page.mouse.click(point.x,point.y);await page.locator('#report-inspector[open]').waitFor();
    assert.deepEqual(await selected(),['D1']);
   };
   const close=async()=>{await page.keyboard.press('Escape');await page.locator('#report-inspector').waitFor({state:'hidden'});await page.waitForFunction(()=>!document.documentElement.classList.contains('report-inspecting'))};
   const restored=async name=>{
    check(width+' '+name+' all records restored',await page.locator('#report-records').innerHTML()===start);
    check(width+' '+name+' no duplicate IDs',await page.evaluate(()=>{const ids=[...document.querySelectorAll('[id]')].map(node=>node.id);return ids.length===new Set(ids).size}));
   };
   await openPoint();await page.locator('#report-inspector a[href="#record-b"]').click();
   check(width+' source hop retains history',await page.locator('[data-inspection-back]').isVisible());
   await close();
   check(width+' closing a nested record clears all chart selection',JSON.stringify(await selected())==='[]');
   await restored('nested close');
   await page.locator('#opener-a').click();await page.locator('#report-inspector[open]').waitFor();
   check(width+' plain citation opens without stale point selection',(await selected()).length===0);await close();
   check(width+' citation focus restored',await page.locator('#opener-a').evaluate(el=>el===document.activeElement));
   await openPoint();await page.locator('#report-inspector a[href="#record-b"]').click();await page.locator('[data-inspection-back]').click();
   check(width+' back preserves selection within the same session',JSON.stringify(await selected())==='["D1"]');
   check(width+' back reaches the original content',await page.locator('#report-inspector #record-a').isVisible());
   await close();check(width+' chart focus restored',await page.locator('#inspection-chart').evaluate(el=>el===document.activeElement));await restored('back and close');
   await openPoint();await page.locator('#report-inspector a[href="#record-b"]').click();await page.locator('#report-inspector a[href="#record-c"]').click();
   await page.locator('[data-inspection-close]').click();await page.waitForFunction(()=>!document.documentElement.classList.contains('report-inspecting'));
   check(width+' deep close clears hidden selections',(await selected()).length===0);await restored('deep close');
   await page.locator('#opener-b').click();await page.locator('#report-inspector a[href="#record-c"]').click();await page.locator('#report-inspector a[href="#record-a"]').click();
   check(width+' navigation without a chart remains unselected',(await selected()).length===0);await close();await restored('non-chart navigation');
   check(width+' no horizontal page overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
   record.cases.push({width,height,actual_chart_click:true,nested_navigation:true});
  }finally{await context.close()}
 }
 const fallback=await browser.newContext({javaScriptEnabled:false,viewport:{width:1024,height:768}}),page=await fallback.newPage();
 try{
  await page.route(/^https?:/,route=>{record.external_requests++;return route.abort()});await page.goto(pathToFileURL(source).href);check('no-script fallback retains all complete records',await page.locator('#report-records').isVisible()&&await page.locator('#record-a').isVisible()&&await page.locator('#record-c').isVisible());
 }finally{await fallback.close()}
 check('no external requests',record.external_requests===0);check('no script exceptions',record.errors.length===0);
 check('saved HTML unchanged',createHash('sha256').update(await readFile(source)).digest('hex')===record.html_sha256);record.status='scoped_passed';
}catch(error){record.status='failed';record.error=error.stack||String(error);process.exitCode=1}
finally{await browser.close();record.browser_closed=true;await writeFile(path.join(output,'browser.json'),JSON.stringify(record,null,2)+'\n')}
console.log(JSON.stringify({status:record.status,checks:record.checks.length,cases:record.cases.length,error:record.error}));
