/* Read only generated public reports; never start research or contact providers. */
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {chromium} from './browser_runtime.mjs';
const input=process.env.RESEARCHHELPER_COHORT_REPORTS;
assert(input,'Explicit report receipt required');
const reports=JSON.parse(await fs.readFile(input,'utf8'));
const content=JSON.parse(await fs.readFile(process.env.RESEARCHHELPER_COHORT_CONTENT||path.join(path.dirname(input),'controlled-content.json'),'utf8'));
const output=process.env.RESEARCHHELPER_UI_OUTPUT||path.join(path.dirname(input),'browser');await fs.mkdir(output,{recursive:true});
const record={status:'running',headless:true,external_model_calls:0,external_data_requests:0,checks:[],errors:[],external_requests:[],screens:[]};
const check=(name,value)=>{assert(value,name);record.checks.push(name)};
const facts=new Map(content.draft.facts.map(row=>[row.id,row]));
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 for(const profile of ['standard','detailed']){
  const context=await browser.newContext({reducedMotion:'reduce'}),page=await context.newPage();
  page.on('pageerror',error=>record.errors.push(error.message));
  await context.route('**/*',route=>{if(/^https?:/.test(route.request().url())){record.external_requests.push(route.request().url());return route.abort()}return route.continue()});
  await page.setViewportSize({width:1440,height:900});await page.goto(pathToFileURL(reports[profile].html.path).href);
  await page.locator('.chart svg').first().waitFor();
  const document=await page.locator('#rh-publication-document').textContent().then(JSON.parse);
  const specs=document.blocks.filter(block=>block.kind==='chart').map(block=>block.spec);
  check(profile+' all four eligible comparison figures render',specs.length===4&&await page.locator('.chart svg').count()===4);
  check(profile+' figure references stay inside one raw cohort',specs.every(spec=>new Set(spec.data_refs.map(id=>{const row=facts.get(id);return JSON.stringify([row.code,row.series_basis,row.unit])})).size===1));
  check(profile+' captions distinguish actual statement scopes',specs.filter(spec=>spec.name.includes('合并报表')).length===2&&specs.filter(spec=>spec.name.includes('母公司报表')).length===2);
  check(profile+' source and caption metrics agree',specs.every(spec=>!spec.name.includes('利润')||spec.data_refs.some(id=>facts.get(id).field==='ths_np_stock')));
  check(profile+' public rows retain every original number',JSON.stringify(document.dataset.rows.map(row=>row[3]))===JSON.stringify(content.draft.facts.map(row=>row.raw_value??row.value)));
  check(profile+' exported labels distinguish scopes',document.dataset.rows.every(row=>row[1].includes('合并报表')||row[1].includes('母公司报表')));
  check(profile+' no inline evidence accordions',await page.locator('details,summary').count()===0);
  for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
   await page.setViewportSize({width,height});await page.waitForTimeout(100);
   const measure=await page.locator('main').evaluate(element=>{const box=element.getBoundingClientRect();return {width:box.width,pageOverflow:document.documentElement.scrollWidth>innerWidth}});
   check(profile+' '+width+' no horizontal page overflow',!measure.pageOverflow);
   if(width>700){
    check(profile+' '+width+' paper remains A4 width',Math.abs(measure.width-210*96/25.4)<2);
    check(profile+' '+width+' directory remains left of the paper',await page.evaluate(()=>document.querySelector('nav').getBoundingClientRect().right<=document.querySelector('main').getBoundingClientRect().left+1));
   }
   const clipped=await page.locator('.chart').evaluateAll(elements=>elements.flatMap(element=>{const chart=element.getBoundingClientRect();return [...element.querySelectorAll('svg text')].filter(text=>{const box=text.getBoundingClientRect();return box.width>0&&(box.left<chart.left-1||box.right>chart.right+1)}).map(text=>text.textContent)}));
   check(profile+' '+width+' chart text stays within its plot',clipped.length===0);
   const screen=profile+'-'+width+'.png';await page.screenshot({path:path.join(output,screen),animations:'disabled'});record.screens.push(screen);
  }
  await page.setViewportSize({width:1440,height:900});
  const first=specs[0],link=page.locator('figcaption a[href="#'+first.inspection_target+'"]').first();await link.click();
  const inspector=page.locator('#report-inspector');await inspector.waitFor({state:'visible'});
  const inspected=await inspector.locator('[data-observation-id]').evaluateAll(nodes=>nodes.map(node=>node.dataset.observationId));
  check(profile+' figure opens only its own observed inputs',inspected.length>0&&inspected.every(id=>first.data_refs.includes(id)));
  await page.keyboard.press('Escape');check(profile+' close restores its caption focus',await link.evaluate(element=>element===document.activeElement));
  await context.close();
 }
 check('no script errors',record.errors.length===0);check('offline assets only',record.external_requests.length===0);record.status='passed';
}catch(error){record.status='failed';record.error=String(error);throw error}
finally{await browser.close();record.browser_closed=true;await fs.writeFile(path.join(output,'receipt.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length,receipt:path.join(output,'receipt.json')}))}
