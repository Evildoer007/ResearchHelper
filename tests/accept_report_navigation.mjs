/* Inspect actual offline exports, including text painting outside the TOC. */
import fs from 'node:fs/promises';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {chromium} from './browser_runtime.mjs';
let input='';for await(const chunk of process.stdin)input+=chunk;
const options=JSON.parse(input),record={status:'running',checks:[],errors:[],external_requests:[],headless:true,model_calls:0,data_requests:0};
const check=(name,value)=>{if(!value)throw Error(name);record.checks.push(name);};
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-gpu']});
try{
 for(const file of options.files){
  for(const theme of ['light','dark'])for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
   const context=await browser.newContext({viewport:{width,height},colorScheme:theme});
   await context.route('**/*',route=>{const url=route.request().url();if(/^https?:/.test(url)){record.external_requests.push(url);return route.abort();}return route.continue();});
   const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));
   await page.goto(pathToFileURL(file).href);await page.locator('main').waitFor();
   const name=path.basename(file)+' '+width+' '+theme;
   const layout=await page.evaluate(()=>{
    const toc=document.querySelector('.report-toc'),ids=[...document.querySelectorAll('main [id]')].map(node=>node.id);
    const links=[...toc.querySelectorAll('a')].map(link=>{
     const target=document.getElementById(link.hash.slice(1)),box=link.getBoundingClientRect(),range=document.createRange();range.selectNodeContents(link);
     const text=range.getBoundingClientRect(),style=getComputedStyle(link),boundary=toc.getBoundingClientRect();
     return {target:target?.id,argument:target?.dataset.thesisRef,caption:link.textContent,
      full_title:link.title,heading:target?.querySelector('h2')?.textContent,
      bounded:box.right<=boundary.right+1,
      painted_within_bounds:text.right<=boundary.right+1||(['hidden','clip'].includes(style.overflowX)&&box.right<=boundary.right+1)};
    });
    return {overflow:document.documentElement.scrollWidth>innerWidth+1,unique:ids.length===new Set(ids).size,
     empty_group:!!document.querySelector('main section#theses'),links};
   });
   check(name+' page has no horizontal overflow',!layout.overflow);
   check(name+' report anchors are unique',layout.unique);
   check(name+' no empty argument group remains',!layout.empty_group);
   check(name+' every contents entry has a real target',layout.links.length>0&&layout.links.every(link=>link.target));
   if(width>960)check(name+' long contents labels do not paint over the paper',layout.links.every(link=>link.bounded&&link.painted_within_bounds));
   check(name+' argument names remain available in full',layout.links.filter(link=>link.argument).every(link=>link.full_title===link.heading));
   const links=page.locator('.report-toc a');
   for(let i=0;i<await links.count();i++){
    const link=links.nth(i),href=await link.getAttribute('href');
    await link.focus();await link.press('Enter');
    check(name+' keyboard navigation '+i,await page.evaluate(href=>location.hash===href&&!!document.getElementById(href.slice(1)),href));
   }
   if(width===1440&&theme==='light')await page.screenshot({path:path.join(options.output,'navigation-'+path.basename(file)+'.png'),animations:'disabled'});
   await context.close();
  }
 }
 check('no script errors',record.errors.length===0);check('no network dependencies',record.external_requests.length===0);record.status='passed';
}catch(error){record.status='failed';record.error=String(error);throw error;}
finally{await browser.close();await fs.writeFile(path.join(options.output,'navigation-browser.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({status:record.status,checks:record.checks.length}));}
