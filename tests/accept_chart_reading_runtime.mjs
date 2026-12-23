/* Actual packaged chart module. No research is created or started. */
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {createHash} from 'node:crypto';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
const base=new URL(process.env.RESEARCHHELPER_PACKAGE_URL),output=process.env.RESEARCHHELPER_ACCEPTANCE_DIR;
const vectors=JSON.parse(await readFile(new URL('./fixtures/chart-reading-numbers.json',import.meta.url),'utf8'));
const record={status:'running',checks:[],cases:[],external_requests:0,errors:[],real_model_calls:0,real_supplier_calls:0,research_started:false};
const check=(name,value)=>{assert.equal(value,true,name);record.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
 for(const role of ['admin','sales'])for(const width of [1440,390]){
  const context=await browser.newContext({viewport:{width,height:width===390?844:900},reducedMotion:'reduce'}),page=await context.newPage();
  const label=role+' '+width,posts=[];page.on('pageerror',error=>record.errors.push(error.message));
  await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin===base.origin||['data:','blob:'].includes(url.protocol))return route.continue();record.external_requests++;return route.abort()});
  page.on('request',request=>{if(request.method()==='POST')posts.push(new URL(request.url()).pathname)});
  try{
   await page.goto(base.href);await page.locator('#login-account').fill(role);await page.locator('#login-password').fill(role==='admin'?'66666666':'88888888');await page.locator('#login-submit').click();await page.locator('[data-workspace-shell][data-initializing=false]').waitFor({state:'attached'});
   const asset=await context.request.get(new URL('/visual-library.js',base).href);assert.equal(asset.status(),200);
   const assetHash=createHash('sha256').update(await asset.body()).digest('hex');
   check(label+' actual module matches the frozen release',assetHash===process.env.RESEARCHHELPER_CHART_ASSET_SHA);
   await page.goto(new URL('/visual-library.html',base).href);await page.waitForFunction(()=>!!window.RHVisuals&&!!window.echarts);
   const results=await page.evaluate(vectors=>{
    const readings=vectors.map(row=>{const input={labels:['观察值'],values:[row.value],unit:'',numberDigits:row.digits};const before=JSON.stringify(input),option=RHVisuals.option('line',input);return {label:option.series[0].label.formatter({dataIndex:0,value:row.value}),input_unchanged:JSON.stringify(input)===before}});
    const fixture=document.createElement('section');fixture.id='numeric-runtime-proof';document.body.append(fixture);
    const examples=[{id:'amount',kind:'line',data:{labels:['2026年半年度'],values:[276916580],unit:'千元'}},
     {id:'small',kind:'lollipop',data:{labels:['负值','零'],values:[-1e-9,0],unit:'%',numberDigits:6}},
     {id:'rounding',kind:'lollipop',data:{labels:['验收值'],values:[1.125],unit:'元',numberDigits:2}}];
    const rendered={};
    for(const item of examples){const node=document.createElement('div');node.style.width=Math.min(innerWidth-32,640)+'px';node.style.height='190px';fixture.append(node);const chart=echarts.init(node,null,{renderer:'svg'});chart.setOption(RHVisuals.option(item.kind,item.data,'research',{width:chart.getWidth(),height:190}));rendered[item.id]=node.textContent;chart.dispose()}
    fixture.remove();return {readings,rendered};
   },vectors);
   for(let i=0;i<vectors.length;i++)check(label+' independent reading '+i,results.readings[i].label===vectors[i].expected&&results.readings[i].input_unchanged);
   check(label+' displayed amount follows its declared scale',results.rendered.amount.includes('千元×10⁶')&&results.rendered.amount.includes('276.92')&&!results.rendered.amount.includes('276.92千元'));
   check(label+' tiny negative is not zero',results.rendered.small.includes('-1e-9%')&&results.rendered.small.includes('0%')&&!results.rendered.small.includes('-0%'));
   check(label+' published figure uses half-up reading',results.rendered.rounding.includes('1.13元'));
   check(label+' no research created or started',!posts.some(url=>url.startsWith('/api/tasks')));
   record.cases.push({role,width,independent_vectors:vectors.length,actual_svg_panels:3,asset_sha256:assetHash});
  }finally{await context.close()}
 }
 check('no external requests',record.external_requests===0);check('no browser exceptions',record.errors.length===0);record.status='scoped_passed';
}catch(error){record.status='failed';record.error=error.stack||String(error)}finally{await browser.close();await writeFile(path.join(output,'browser.json'),JSON.stringify(record,null,2)+'\n')}
console.log(JSON.stringify({status:record.status,cases:record.cases.length,checks:record.checks.length,error:record.error}));if(record.status!=='scoped_passed')process.exitCode=1;
