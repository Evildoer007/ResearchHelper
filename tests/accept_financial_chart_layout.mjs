/* Measured SVG layout, monetary scaling and hover semantics of the actual HTML. */
import {createRequire} from 'node:module';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
const {chromium}=createRequire(import.meta.url)('/Users/haoranxu/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const input=JSON.parse(await readFile(process.env.RESEARCHHELPER_CHART_REVIEW,'utf8'));
const output=path.dirname(process.env.RESEARCHHELPER_CHART_REVIEW);
const record={status:'failed',checks:[],failures:[],errors:[],screens:[],externalRequests:0};
const check=(name,passed)=>{record.checks.push({name,passed});if(!passed)record.failures.push(name)};
const close=(a,b)=>Math.abs(a-b)<=1e-10*Math.max(1,Math.abs(b));
let browser;
try{
 browser=await chromium.launch({channel:'chrome',headless:true});
 for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
  const context=await browser.newContext({viewport:{width,height},reducedMotion:'reduce'});
  await context.route(/^https?:/,route=>{record.externalRequests++;return route.abort()});
  const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));
  await page.goto(pathToFileURL(input.report).href);await page.locator('main .chart svg').first().waitFor();
  for(const media of ['screen','print']){
   await page.emulateMedia({media});
   if(media==='print')await page.evaluate(()=>dispatchEvent(new Event('beforeprint')));
   await page.waitForTimeout(120);
   const layout=await page.evaluate(()=>{
    const publication=JSON.parse(document.getElementById('rh-publication-document').textContent);
    const charts=[...document.querySelectorAll('main .chart')].map(node=>{
     const edge=node.getBoundingClientRect(),labels=[...node.querySelectorAll('svg text')].map(text=>{
      const box=text.getBoundingClientRect();return {text:text.textContent,left:box.left,right:box.right,top:box.top,bottom:box.bottom};
     }).filter(box=>box.right>box.left&&box.bottom>box.top);
     const outside=labels.filter(box=>box.left<edge.left-1||box.right>edge.right+1||box.top<edge.top-1||box.bottom>edge.bottom+1);
     const collisions=[];for(let i=0;i<labels.length;i++)for(let j=i+1;j<labels.length;j++){
      const a=labels[i],b=labels[j];if(Math.min(a.right,b.right)-Math.max(a.left,b.left)>1&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1)collisions.push([a.text,b.text]);
     }
     const chart=echarts.getInstanceByDom(node),option=chart.getOption(),spec=publication.visual_sources[node.id];
     return {id:node.id,outside,collisions,labels:labels.map(row=>row.text),width:edge.width,height:edge.height,
      display:spec.display,sourceUnit:spec.unit,ledger:spec.auto_visual?.ledger,data:spec.auto_visual?.data,
      plotted:option.series[0].data.map(item=>typeof item==='number'?item:item?.value??item),
      tooltip:typeof option.tooltip?.[0]?.formatter==='function'?option.tooltip[0].formatter([
       {seriesIndex:0,dataIndex:0,value:option.series[0].data[0]},
       {seriesIndex:1,dataIndex:0,value:[spec.auto_visual?.data.values?.[0],0]}]):null};
    });
    return {charts,profile:publication.profile,contentHash:publication.content_hash,paperWidth:document.querySelector('main').getBoundingClientRect().width,
     overflow:document.documentElement.scrollWidth-innerWidth,accordions:document.querySelectorAll('details,summary').length};
   });
   const geometry=layout.charts;
   record.checks.push({name:width+' '+media+' measured geometry',geometry});
   check(width+' '+media+' all frozen chart targets render',geometry.length>0&&geometry.every(row=>row.width>0&&row.height>0));
   if(input.content_hash)check(width+' '+media+' same frozen report content',layout.contentHash===input.content_hash);
   if(input.profile)check(width+' '+media+' requested report profile',layout.profile===input.profile);
   check(width+' '+media+' no SVG text clips',geometry.every(row=>row.outside.length===0));
   check(width+' '+media+' no SVG label collisions',geometry.every(row=>row.collisions.length===0));
   check(width+' '+media+' money axes and original ledgers keep declared units',geometry.every(row=>
    row.display?.unit==='亿元'&&row.data.unit==='亿元'&&row.ledger.unit===row.sourceUnit&&row.labels.includes('亿元')));
   check(width+' '+media+' plotted money equals original divided by display factor',geometry.every(row=>
    row.plotted.length===row.ledger.rows.length&&row.plotted.every((value,i)=>close(value,row.ledger.rows[i].values[0]/row.display.divisor))));
   const originalValues=geometry.flatMap(row=>row.ledger.rows.flatMap(item=>item.values));
   check(width+' '+media+' source observations remain exact and complete',originalValues.every(value=>input.values.includes(value))&&input.values.every(value=>originalValues.includes(value)));
   check(width+' '+media+' tooltip shows one observation with its unit',geometry.every(row=>
    typeof row.tooltip==='string'&&row.tooltip.split('\n').length===2&&row.tooltip.startsWith(row.data.labels[0]+'\n')&&row.tooltip.endsWith(row.data.unit)));
   check(width+' '+media+' no client accordions',layout.accordions===0);
   check(width+' '+media+' A4 paper or fitted mobile screen',media==='print'?close(layout.paperWidth,196*96/25.4)||Math.abs(layout.paperWidth-196*96/25.4)<1:
    width>=1024?Math.abs(layout.paperWidth-210*96/25.4)<1:layout.overflow<=1&&layout.paperWidth<=width);
   if(media==='screen'){
    const screenshot=path.join(output,'report-'+width+'.png');await page.screenshot({path:screenshot,fullPage:true});record.screens.push(screenshot);
    await page.locator('main .chart').first().scrollIntoViewIfNeeded();
    await page.locator('main .chart').first().evaluate(node=>echarts.getInstanceByDom(node).dispatchAction({type:'showTip',seriesIndex:0,dataIndex:0}));
    await page.waitForFunction(()=>{
     const node=document.querySelector('main .chart'),spec=JSON.parse(document.getElementById('rh-publication-document').textContent).visual_sources[node.id];
     const amount=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:4}).format(spec.auto_visual.data.values[0])+spec.auto_visual.data.unit;
     return [...node.querySelectorAll('svg text')].some(row=>row.textContent===amount);
    },null,{timeout:3000});
    check(width+' real hover includes declared money unit',await page.locator('main .chart').first().evaluate(node=>{
     const spec=JSON.parse(document.getElementById('rh-publication-document').textContent).visual_sources[node.id];
     const amount=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:4}).format(spec.auto_visual.data.values[0])+spec.auto_visual.data.unit;
     return [...node.querySelectorAll('svg text')].filter(row=>row.textContent===amount).length===1;
    }));
    await page.locator('main .chart').first().evaluate(node=>echarts.getInstanceByDom(node).dispatchAction({type:'hideTip'}));
   }
  }
  await page.emulateMedia({media:'screen'});await page.evaluate(()=>dispatchEvent(new Event('afterprint')));await page.waitForTimeout(120);
  check(width+' print cleanup restores screen without copied print tables',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1&&document.querySelectorAll('.rh-print-table-parts,.rh-print-table-original').length===0));
  await context.close();
 }
 check('no external requests or JavaScript errors',record.externalRequests===0&&record.errors.length===0);
 record.status=record.failures.length?'failed':'passed';
}catch(error){record.error=String(error)}
finally{
 if(browser)await browser.close();
 await writeFile(path.join(output,'browser-receipt.json'),JSON.stringify(record,null,2));
 console.log(JSON.stringify({status:record.status,failures:record.failures,error:record.error}));
}
process.exitCode=record.status==='passed'?0:1;
