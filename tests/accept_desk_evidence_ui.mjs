/* Real retained observations; background browser only; no research services. */
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import path from 'node:path';
const {chromium}=createRequire(import.meta.url)('/Users/haoranxu/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root=path.resolve(import.meta.dirname,'..');
const frontend=process.env.RESEARCHHELPER_UI_FRONTEND||path.join(root,'products/app/frontend');
const output=process.env.RESEARCHHELPER_UI_OUTPUT||path.join(root,'result/acceptance/desk-evidence-ui');await mkdir(output,{recursive:true});
const task=JSON.parse(await readFile(path.join(root,'result/acceptance/desk-visual-system/retained-task.json'),'utf8'));
const receipt={status:'running',checks:[],errors:[],external_requests:[],screens:[],model_calls:0,data_requests:0,production_store_touched:false,foreground_opened:false};
const check=(name,value)=>{assert(value,name);receipt.checks.push(name)};
const browser=await chromium.launch({channel:'chrome',headless:true});let libraryRequests=0,failLibrary=false;
try{
 const context=await browser.newContext({reducedMotion:'reduce'}),page=await context.newPage();
 page.on('pageerror',error=>receipt.errors.push(error.message));
 await context.route('**/*',async route=>{
  const url=new URL(route.request().url());if(url.origin!=='http://127.0.0.1:38180'){receipt.external_requests.push(url.href);return route.abort()}
  const json=value=>route.fulfill({contentType:'application/json',body:JSON.stringify(value)});
  if(url.pathname==='/api/bootstrap')return json({tasks:[],history:{},cases:[],token:'ui-fixture',execution:{mode:'offline'},role:'admin',authentication:false});
  if(url.pathname.includes('/report'))return route.fulfill({contentType:'text/html',body:task.report_html});
  if(url.pathname.startsWith('/api/'))return json({});
  if(url.pathname==='/echarts.min.js'){libraryRequests++;if(failLibrary){failLibrary=false;return route.fulfill({status:503,body:''})}}
  try{const file=path.join(frontend,url.pathname==='/'?'index.html':url.pathname);return route.fulfill({body:await readFile(file),contentType:({'.html':'text/html','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml'})[path.extname(file)]||'application/octet-stream'})}catch{return route.fulfill({status:404,body:''})}
 });
 await page.setViewportSize({width:1440,height:900});await page.goto('http://127.0.0.1:38180/');await page.waitForFunction(()=>typeof workspaceReady!=='undefined'&&workspaceReady);
 const showTask=async(value,index)=>page.evaluate(({value,index})=>{tasks=[value];selected=value;historical=null;artifactsOpen=true;stage=index;render()}, {value,index});
 await showTask(task,1);
 const view=page.locator('.desk-sources .observation-view'),canvas=view.locator('.observation-chart');
 check('source table remains the default',await view.getAttribute('data-presentation')==='table');
 check('all 22 retained observations remain available',await page.locator('.desk-sources [data-observation]').count()===22);
 check('chart engine is not loaded just to read data',libraryRequests===0);
 failLibrary=true;await view.locator('[data-evidence-view=chart]').click();
 await view.locator('.observation-chart-error:not([hidden])').waitFor();
 check('unavailable chart falls back to the complete source table',await view.getAttribute('data-presentation')==='table'&&await view.locator('.observation-table').isVisible());
 await view.locator('[data-evidence-view=chart]').click();await canvas.locator('canvas').waitFor();
 check('the same trend action retries without another research request',libraryRequests===2);
 const data=await canvas.evaluate(element=>{
  const chart=window.echarts.getInstanceByDom(element),option=chart.getOption();
  const axes=[...option.xAxis,...option.yAxis],axisColor=axes[0].axisLine.lineStyle.color;
  return {dates:option.xAxis.map(axis=>axis.data),series:option.series.map(series=>series.data),gaps:option.series.map(series=>series.connectNulls),
   axes:axes.every(axis=>axis.axisLine.show&&axis.axisLine.onZero===false&&axis.axisTick.show&&!axis.splitLine.show),
   strokes:chart.getZr().storage.getDisplayList().filter(item=>item.type==='line'&&item.style.stroke===axisColor&&!item.style.lineDash?.length).length};
 });
 const originalPrices=task.draft_report.facts.filter(f=>f.field==='close').map(f=>f.raw_value??f.value),originalPe=task.draft_report.facts.filter(f=>f.field==='ths_pe_ttm_stock').map(f=>f.raw_value??f.value);
 check('price chart uses the exact retained series',JSON.stringify(data.series[0])===JSON.stringify(originalPrices));
 check('valuation chart has a separate scale and exact series',data.dates.length===2&&JSON.stringify(data.series[1])===JSON.stringify(originalPe));
 check('both saved series render solid axes and ticks without grid lines',data.axes&&data.strokes>data.dates.length*2);
 check('trend does not connect missing points',data.gaps.every(value=>value===false));
 const point=await canvas.evaluate(element=>window.echarts.getInstanceByDom(element).convertToPixel({seriesIndex:0},[0,1331.88]));
 const bounds=await canvas.boundingBox();await page.mouse.click(bounds.x+point[0],bounds.y+point[1]);await page.locator('#dialog[open]').waitFor();
 check('clicking a real plotted point opens its retained source',await page.locator('#dialog-content').innerText().then(text=>text.includes('1331.88')&&text.includes('close')));
 await page.keyboard.press('Escape');check('source reader returns focus to the visible trend control',await view.locator('[data-evidence-view=chart]').evaluate(element=>element===document.activeElement));
 await page.locator('.desk-data-heading h2').click();
 for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
  await page.setViewportSize({width,height});await page.waitForTimeout(120);
  check(width+' chart fits the data workspace',await canvas.evaluate(element=>element.getBoundingClientRect().width<=innerWidth&&element.querySelector('canvas').width>0));
  check(width+' viewport has no page overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  check(width+' mode controls retain usable height',await view.locator('[data-evidence-view=chart]').evaluate(element=>element.getBoundingClientRect().height>=(innerWidth<=700?44:36)));
  const shot=width+'-data-trend.png';await page.screenshot({path:path.join(output,shot),animations:'disabled'});receipt.screens.push(shot);
 }
 await page.evaluate(()=>{document.documentElement.dataset.theme='dark';document.documentElement.style.colorScheme='dark'});await page.waitForTimeout(80);
 check('chart follows dark-mode text tokens',await canvas.evaluate(element=>window.echarts.getInstanceByDom(element).getOption().title[0].textStyle.color.trim()===getComputedStyle(document.querySelector('#artifacts')).getPropertyValue('--color-ink').trim()));
 await page.screenshot({path:path.join(output,'390-data-trend-dark.png'),animations:'disabled'});receipt.screens.push('390-data-trend-dark.png');
 await page.evaluate(()=>{document.documentElement.dataset.theme='light';document.documentElement.style.colorScheme='light'});
 await view.locator('[data-evidence-view=table]').click();check('returning to table preserves every original action',await view.locator('.observation-table').isVisible()&&await page.locator('.desk-sources [data-observation]').count()===22);
 await view.locator('[data-evidence-view=chart]').click();await canvas.locator('canvas').waitFor();const oldCanvas=await canvas.elementHandle();
 await page.locator('#view-2').click();check('leaving the source view disposes the old chart',await oldCanvas.evaluate(element=>window.echarts.getInstanceByDom(element)===undefined));
 await page.locator('#view-1').click();await page.locator('.desk-sources .observation-chart canvas').waitFor();check('returning to the same task remembers only the presentation',await view.getAttribute('data-presentation')==='chart');
 await page.setViewportSize({width:1440,height:900});await page.locator('#view-2').click();await page.waitForTimeout(120);
 const navigation=page.locator('.paper-navigation');
 await navigation.locator('[data-paper-target=paper-logic-0]').click();await page.waitForFunction(()=>document.querySelector('.paper-navigation [aria-current=true]')?.dataset.paperTarget==='paper-logic-0');
 check('workingpaper identifies its current logic',await navigation.locator('[aria-current=true]').count()===1);
 await navigation.locator('[data-paper-target=paper-logic-0]').focus();await page.keyboard.press('End');
 check('logic navigation supports End',await navigation.locator('[data-paper-target=paper-logic-2]').evaluate(element=>element===document.activeElement));
 await page.keyboard.press('Enter');await page.waitForFunction(()=>document.querySelector('.paper-navigation [aria-current=true]')?.dataset.paperTarget==='paper-logic-2');
 check('logic selection focuses its own argument',await page.locator('#paper-logic-2').evaluate(element=>element===document.activeElement));
 await writeFile(path.join(output,'sticky-diagnostic.json'),JSON.stringify(await page.evaluate(()=>{const nav=document.querySelector('.paper-navigation'),tabs=document.querySelector('.views'),pane=document.querySelector('#artifacts');const rect=el=>({top:el.getBoundingClientRect().top,bottom:el.getBoundingClientRect().bottom,height:el.getBoundingClientRect().height,width:el.getBoundingClientRect().width});return {nav:rect(nav),tabs:rect(tabs),pane:rect(pane),scrollTop:pane.scrollTop,navTop:getComputedStyle(nav).top,navPosition:getComputedStyle(nav).position,tabsTop:getComputedStyle(tabs).top,variables:getComputedStyle(pane).getPropertyValue('--desk-tabs-height')};}),null,2));
 await page.screenshot({path:path.join(output,'sticky-diagnostic.png'),animations:'disabled'});
 check('sticky logic navigation stays below all five view entries',await navigation.evaluate(element=>element.getBoundingClientRect().top>=document.querySelector('.views').getBoundingClientRect().bottom-1));
 await page.locator('#paper-logic-2 h2').click();
 await page.screenshot({path:path.join(output,'1440-workingpaper-current.png'),animations:'disabled'});receipt.screens.push('1440-workingpaper-current.png');
 await page.evaluate(()=>document.getElementById('paper-logic-1').scrollIntoView({block:'start',behavior:'instant'}));await page.waitForFunction(()=>document.querySelector('.paper-navigation [aria-current=true]')?.dataset.paperTarget==='paper-logic-1');
 check('ordinary reading updates the current logic',await navigation.locator('[aria-current=true]').getAttribute('data-paper-target')==='paper-logic-1');
 await page.locator('#view-0').click();await page.screenshot({path:path.join(output,'1440-overview.png'),animations:'disabled'});receipt.screens.push('1440-overview.png');
 check('overview has one set of output links and no second numbered workflow',await page.locator('.desk-pipeline button').count()===4&&await page.locator('.desk-flow-number').count()===0);
 check('desktop views use compact natural-width navigation',await page.locator('.views button').first().evaluate(element=>element.getBoundingClientRect().width<150));
 for(const width of [480,278]){
  await page.locator('#artifacts').evaluate((element,width)=>element.style.width=width+'px',width);
  check(width+'px workspace keeps all five view targets inside its own width',await page.locator('.views').evaluate(element=>{const box=element.getBoundingClientRect();return [...element.querySelectorAll('button')].every(button=>{const b=button.getBoundingClientRect();return b.left>=box.left&&b.right<=box.right+.5&&b.height>=44})}));
 }
 await page.locator('#artifacts').evaluate(element=>element.style.removeProperty('width'));

 await page.setViewportSize({width:390,height:844});check('all five views remain visible on mobile',await page.locator('.views button').evaluateAll(elements=>elements.length===5&&elements.every(element=>{const b=element.getBoundingClientRect();return b.left>=0&&b.right<=innerWidth&&b.height>=44})));
 for(let index=0;index<5;index++){await page.locator('#view-'+index).click();check('mobile view '+index+' remains reachable',await page.locator('#view-'+index).getAttribute('aria-selected')==='true')}
 const changed=JSON.parse(JSON.stringify(task,(key,value)=>key==='task_id'&&value===task.id?'separate-task':value));changed.id='separate-task';changed.draft_report.facts.forEach(f=>{if(f.field==='close')f.raw_value=777});
 await showTask(changed,1);check('a new task does not inherit another task chart mode',await view.getAttribute('data-presentation')==='table');
 await showTask(task,1);check('presentation never mutates the original research',await page.evaluate(before=>JSON.stringify(selected)===before,JSON.stringify(task)));

 // Explicitly synthetic scopes exercise presentation, never supplier coverage.
 const scopes=structuredClone(task);Object.assign(scopes,{id:'controlled-financial-scopes',version:1,synthetic:true,
  question:'受控场景：区分请求报表口径与跨年坐标',objects:['600519.SH'],questions:[],evidence:[],calculations:[],theses:[],tracking:[],materials:[],source_records:[],draft_source_attempts:[],delivery:null});
 scopes.draft_report={facts:[],calculations:[],logics:[]};
 for(const type of ['1','2'])for(const [index,period] of ['20231231','20241231','20251231'].entries()){
  const id='scope-'+type+'-'+period,value=100*Number(type)+index;
  scopes.source_records.push({id,task_id:scopes.id,research_version:1,kind:'api',source:'ifind',operation:'basic_data_service',name:'iFinD基础数据',status:'成功待核验',
   parameters:{codes:'600519.SH',indipara:[{indicator:'ths_revenue_stock',indiparams:[period,type]}]},
   snapshot:{errorcode:0,synthetic_test_response:true,tables:[{thscode:'600519.SH',table:{ths_revenue_stock:[value]}}]}});
  scopes.draft_report.facts.push({id:'scope-fact-'+type+'-'+period,artifact_id:id,code:'600519.SH',field:'ths_revenue_stock',label:'营业收入',period,period_basis:'请求D报告期',series_basis:'statement-'+type,raw_value:value,unit:'原始单位待核对',locator:{table:0,field:'ths_revenue_stock',row:0}});
 }
 scopes.draft_report.logics=[{title:'报表口径对照',analysis:'仅展示已保存的受控输入，不能据此推断真实财务。',data_refs:scopes.draft_report.facts.map(fact=>fact.id),calculation_refs:[],risk:'请求口径不等于金融适用性核验通过。'}];
 const frozenScopes=JSON.stringify(scopes);
 await showTask(scopes,1);await page.setViewportSize({width:1440,height:900});
 const scopeView=page.locator('.desk-sources .observation-view'),scopeCanvas=scopeView.locator('.observation-chart');
 check('different requested statement scopes have distinct visible rows',await scopeView.locator('tbody th').allTextContents().then(rows=>rows.length===2&&rows[0].includes('请求合并报表')&&rows[1].includes('请求母公司报表')));
 check('all six controlled originals remain independently reachable',await scopeView.locator('[data-observation]').count()===6);
 await scopeView.locator('[data-evidence-view=chart]').click();await scopeCanvas.locator('canvas').waitFor();
 for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
  await page.setViewportSize({width,height});await page.waitForTimeout(120);
  const chart=await scopeCanvas.evaluate(element=>{
   const instance=window.echarts.getInstanceByDom(element),options=instance.getOption();
   return {labels:options.xAxis[0].data.map(value=>options.xAxis[0].axisLabel.formatter(value)),
    titles:options.title.map(item=>item.text),values:options.series.map(item=>item.data),
    visible:instance.getZr().storage.getDisplayList().filter(item=>item.type==='tspan').map(item=>item.style.text),
    bounds:instance.getZr().storage.getDisplayList().filter(item=>item.type==='tspan'&&/^202[345]-12-31$/.test(item.style.text)).map(item=>{const box=item.getBoundingRect().clone();if(item.transform)box.applyTransform(item.transform);return {text:item.style.text,left:box.x,right:box.x+box.width,top:box.y,bottom:box.y+box.height};}),width:instance.getWidth()};
  });
  check(width+' cross-year axes retain each actual year',JSON.stringify(chart.labels)===JSON.stringify(['2023-12-31','2024-12-31','2025-12-31']));
  check(width+' rendered canvas has readable year labels',chart.visible.some(value=>/^202[345]-12-31$/.test(value)));
  check(width+' full date labels stay inside their canvas',chart.bounds.length>=2&&chart.bounds.every(box=>box.left>=-.5&&box.right<=chart.width+.5));
  check(width+' adjacent date labels do not overlap',chart.bounds.every((box,index)=>chart.bounds.every((other,next)=>index===next||box.right<=other.left+.5||other.right<=box.left+.5||box.bottom<=other.top+.5||other.bottom<=box.top+.5)));
  check(width+' requested scopes remain separate in rendered chart titles',chart.titles[0].includes('请求合并报表')&&chart.titles[1].includes('请求母公司报表'));
  check(width+' chart retains the original values of each scope',JSON.stringify(chart.values)===JSON.stringify([[100,101,102],[200,201,202]]));
  check(width+' scope view has no horizontal page overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  const shot=width+'-statement-scopes.png';await page.screenshot({path:path.join(output,shot),animations:'disabled'});receipt.screens.push(shot);
 }
 await scopeCanvas.scrollIntoViewIfNeeded();
 const scopePoint=await scopeCanvas.evaluate(element=>window.echarts.getInstanceByDom(element).convertToPixel({seriesIndex:1},[1,201]));
 const scopeBounds=await scopeCanvas.boundingBox();await page.mouse.click(scopeBounds.x+scopePoint[0],scopeBounds.y+scopePoint[1]);await page.locator('#dialog[open]').waitFor();
 check('parent-scope plotted value opens its own retained original',await page.locator('#dialog-content').innerText().then(value=>value.includes('201')&&value.includes('ths_revenue_stock')));
 await page.keyboard.press('Escape');check('scope source closes to its visible chart control',await scopeView.locator('[data-evidence-view=chart]').evaluate(element=>element===document.activeElement));
 await page.locator('#view-2').click();check('workingpaper shares the same distinct statement labels',await page.locator('.desk-workingpaper tbody th').allTextContents().then(rows=>rows.some(value=>value.includes('请求合并报表'))&&rows.some(value=>value.includes('请求母公司报表'))));
 check('scope labels never mutate frozen originals or task facts',await page.evaluate(before=>JSON.stringify(selected)===before,frozenScopes));
 check('financial scope display does not introduce an approval badge',await page.locator('.desk-workingpaper .status').allTextContents().then(values=>values.every(value=>!['已核验','核验通过'].includes(value.trim()))));

 const originalFixture=process.env.RESEARCHHELPER_UI_ORIGINAL_TASK;
 if(originalFixture){
  const originalTask=JSON.parse(await readFile(originalFixture,'utf8'));
  const original=originalTask.materials.find(record=>originalTask.draft_report.logics[0].source_refs.includes(record.id));
  assert.ok(original&&originalTask.draft_report.facts.length===0&&originalTask.delivery);
  const part=original.snapshot.parts[0],frozenOriginal=JSON.stringify(originalTask);
  await showTask(originalTask,2);
  const citation=page.locator('.paper-originals button');
  check('source-only argument displays its unique same-version original',await citation.count()===1&&await citation.getAttribute('data-source')===original.id&&await citation.getAttribute('data-source-version')===String(originalTask.version));
  for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
   await page.setViewportSize({width,height});
   const inside=await citation.evaluate(element=>{
    const b=element.getBoundingClientRect(),paper=element.closest('.paper-basis').getBoundingClientRect();
    return b.left>=paper.left-.5&&b.right<=paper.right+.5&&b.height>0&&document.documentElement.scrollWidth<=innerWidth;
   });
   check(width+' source citation fits the argument',inside);
  }
  check('mobile source citation has a 44px target',await citation.evaluate(element=>element.getBoundingClientRect().height>=44));
  await citation.focus();
  await page.keyboard.press('Enter');
  await page.locator('#dialog[open] #source-reader .source-text').waitFor();
  check('keyboard opens the exact retained original from the argument',await page.locator('#source-reader .source-text').textContent()===part.text);
  await page.keyboard.press('Escape');
  await page.waitForFunction(()=>document.activeElement===document.querySelector('.paper-originals button'));
  check('close returns focus to the argument source',await citation.evaluate(element=>element===document.activeElement));
  await page.locator('#view-1').click();
  await page.locator('.source-library summary').click();
  const library=page.locator('.source-library-row');
  check('original inventory reflects the textual citation',await library.count()===1&&await library.innerText().then(value=>value.includes('研究逻辑引用')&&!value.includes('未关联研究数值')));
  check('navigation preserves the saved report and exact original',await page.evaluate(before=>JSON.stringify(selected)===before,frozenOriginal));

  const excerpt=structuredClone(originalTask);
  excerpt.questions=[{id:'Q-excerpt',question:'核对原文',answer:part.text,status:'已回答',refs:['E-excerpt']}];
  excerpt.evidence=[{id:'E-excerpt',artifact_id:original.id,text:part.text,record_locator:{part:part.locator}}];
  await showTask(excerpt,2);
  const excerptCitation=page.locator('.paper-excerpt button[data-source-evidence="E-excerpt"]');
  await excerptCitation.click();
  await page.locator('#dialog[open] #source-reader mark').waitFor();
  check('excerpt opens and highlights the correct passage',await page.locator('#source-reader mark').textContent()===part.text);
  await page.keyboard.press('Escape');
  await page.waitForFunction(()=>document.activeElement===document.querySelector('.paper-excerpt button'));

  const shadowed=structuredClone(originalTask);
  const current=shadowed.materials[0];
  shadowed.materials.unshift({...current,research_version:originalTask.version-1,snapshot_hash:'old-fingerprint',
   snapshot:{...current.snapshot,name:'旧版合成原件.txt',parts:[{...part,text:'旧版独立测试正文。'}]}});
  const legacy={...current,snapshot_hash:'unscoped-fingerprint',
   snapshot:{...current.snapshot,name:'无版本合成原件.txt',parts:[{...part,text:'无版本记录的独立正文。'}]}};
  delete legacy.task_id;delete legacy.research_version;
  shadowed.materials.unshift(legacy);
  await showTask(shadowed,2);
  check('explicit current original takes precedence over same-ID legacy and older records',await citation.count()===1&&
   await citation.innerText().then(value=>value.includes(current.snapshot.name)&&!value.includes('旧版')));
  await citation.click();
  await page.locator('#dialog[open] #source-reader .source-text').waitFor();
  check('source viewer reads the same current record shown in the argument',await page.locator('#source-reader .source-text').textContent()===part.text);
  await page.locator('#source-reader [data-document-review]').click();
  const review=page.locator('#document-review-form');
  check('document review uses the current task, version and content fingerprint',await review.getAttribute('data-task')===current.task_id&&
   await review.getAttribute('data-version')===String(current.research_version)&&await review.getAttribute('data-hash')===current.snapshot_hash);
  await page.keyboard.press('Escape');
  await page.waitForFunction(()=>document.activeElement===document.querySelector('.paper-originals button'));
  check('closing the nested document review restores the original citation focus',await citation.evaluate(element=>element===document.activeElement));

  const staleExcerpt=structuredClone(excerpt);
  staleExcerpt.evidence[0].snapshot_hash='unmatched-excerpt-fingerprint';
  await showTask(staleExcerpt,2);
  await excerptCitation.click();
  await page.locator('#dialog[open] #source-reader .source-text').waitFor();
  check('an outdated excerpt fingerprint opens the current text without a false highlight',await page.locator('#source-reader .source-text').textContent()===part.text&&
   await page.locator('#source-reader mark').count()===0);
  await page.keyboard.press('Escape');
  await page.waitForFunction(()=>document.activeElement===document.querySelector('.paper-excerpt button'));

  const longName=structuredClone(originalTask);
  longName.materials[0].snapshot.name='合成合作纪要'+'ABC'.repeat(60)+'.txt';
  await showTask(longName,2);
  check('long original names wrap inside a narrow workpaper',await citation.locator('span').evaluate(element=>{
   const box=element.getBoundingClientRect(),paper=element.closest('.paper-basis').getBoundingClientRect();
   return box.right<=paper.right+.5&&element.scrollWidth<=element.clientWidth+1&&document.documentElement.scrollWidth<=innerWidth;
  }));

  const changed=structuredClone(originalTask);
  changed.materials[0].research_version=0;
  await showTask(changed,2);
  check('an original from another version has no action in the current argument',await citation.count()===0&&await page.locator('.paper-unlinked').textContent().then(value=>value.includes('未找到对应记录')));
 }

 const marketFixture=process.env.RESEARCHHELPER_UI_MARKET_TASKS;
 if(marketFixture){
  const {cases,nav,days,gap_day:gapDay}=JSON.parse(await readFile(marketFixture,'utf8'));
  const navView=page.locator('.desk-sources .source-comparison').filter({has:page.getByRole('heading',{name:'基金净值',exact:true})});
  const navChart=navView.locator('.observation-chart');
  const sameValues=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  for(const [mode,current] of Object.entries(cases)){
   const navFacts=current.draft_report.facts.filter(fact=>fact.field===nav);
   const split=['different','missing','legacy'].includes(mode);
   const values=days.map(day=>navFacts.find(fact=>fact.period===day).raw_value);
   const expected=split?[values.map((value,index)=>index<2?value:null),values.map((value,index)=>index>=2?value:null)]:[values];
   const frozen=JSON.stringify(current);
   await showTask(current,1);
   const tableToggle=navView.locator('[data-evidence-view=table]');
   if(await tableToggle.getAttribute('aria-pressed')==='false')await tableToggle.click();
   const rows=await navView.locator('tbody th').allTextContents();
   check(mode+' NAV table groups only comparable requests',rows.length===expected.length&&new Set(rows).size===rows.length);
   if(mode==='missing')check('incomplete legacy field binding is identified without dropping values',rows.filter(row=>row.includes('请求口径未明确')).length===1);
   check(mode+' NAV table keeps each original cell',await navView.locator('tbody [data-draft-source]').count()===navFacts.length);
   await navView.locator('[data-evidence-view=chart]').click();
   await navChart.locator('canvas').waitFor();
   const plot=await navChart.evaluate(element=>{
    const {xAxis,series,title}=window.echarts.getInstanceByDom(element).getOption();
    return {days:xAxis.map(axis=>axis.data),values:series.map(row=>row.data),links:series.map(row=>row.connectNulls),titles:title.map(item=>item.text)};
   });
   check(mode+' NAV chart keeps the exact dates and separate retained values',sameValues(plot.values,expected)&&
    plot.days.length===expected.length&&plot.days.every(periods=>sameValues(periods,days))&&
    plot.links.every(value=>value===false)&&new Set(plot.titles).size===expected.length);
   check(mode+' NAV presentation leaves retained task bytes unchanged',await page.evaluate(value=>JSON.stringify(selected)===value,frozen));
  }
  for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
   await page.setViewportSize({width,height});
   check(width+' gapped NAV chart fits the workspace',await navChart.evaluate(element=>element.getBoundingClientRect().width<=innerWidth&&
    document.documentElement.scrollWidth<=innerWidth&&element.querySelector('canvas').width>0));
  }
  const gap=cases.gapped.draft_report.facts.find(fact=>fact.field===nav&&fact.period===gapDay);
  await navView.locator('[data-evidence-view=table]').click();
  const missingCell=navView.locator('button[data-draft-source="'+gap.id+'"]');
  check('retained missing NAV date has a single explicit empty table cell',await missingCell.count()===1&&
   await missingCell.textContent()==='未返回'&&await navView.getByText(gapDay.replaceAll('-','.'),{exact:true}).count()===1);
  await missingCell.focus();
  await page.keyboard.press('Enter');
  const sourceCell=page.locator('#dialog[open] .source-field-target');
  await sourceCell.waitFor();
  check('missing NAV cell opens the exact null value and field in the original',await sourceCell.locator('th').getAttribute('title')===nav&&
   await sourceCell.locator('td').textContent()==='null'&&await page.locator('#source-row').inputValue()===String(gap.locator.row+1));
  await page.keyboard.press('Escape');
  check('closing the missing NAV original restores cell focus',await missingCell.evaluate(element=>element===document.activeElement));
  await page.locator('#view-2').click();
  const workingpaper=page.locator('.desk-workingpaper');
  check('workingpaper keeps the NAV gap with its data and does not create an excerpt',await workingpaper.locator('.observation-matrix button[data-draft-source="'+gap.id+'"]').count()===1&&
   await workingpaper.locator('.paper-excerpt').count()===0);
 }

 const quoteFixture=process.env.RESEARCHHELPER_UI_QUOTE_ORIGINALS;
 if(quoteFixture){
  const {task:current,days,source_ids:sourceIds}=JSON.parse(await readFile(quoteFixture,'utf8'));
  const facts=current.draft_report.facts,dialog=page.locator('#dialog[open]'),reader=dialog.locator('#source-reader');
  const focused=reader.locator('.source-field-target');
  const findFact=(date,field)=>facts.find(item=>item.period===date&&item.field===field);
  const dataButton=fact=>page.locator('#content .observation-matrix button[data-draft-source="'+fact.id+'"]');
  const open=async fact=>{
   const button=dataButton(fact);await button.focus();await page.keyboard.press('Enter');await focused.waitFor();
   return button;
  };
  const version=field=>reader.getByText(field,{exact:true});
  const revised=findFact(days[1],'close'),missing=findFact(days[2],'close'),zero=findFact(days[1],'open'),original=findFact(days[0],'close');
  assert.deepEqual([revised.artifact_id,missing.artifact_id,zero.artifact_id,original.artifact_id],[sourceIds[1],sourceIds[2],sourceIds[1],sourceIds[0]]);
  const frozen=JSON.stringify(current);
  await showTask(current,1);
  for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
   await page.setViewportSize({width,height});
   const button=await open(revised);
   check(width+' retained scalar quotation opens its exact field and literal',await focused.locator('th').getAttribute('title')==='close'&&
    await focused.locator('td').textContent()==='107.2500'&&await reader.locator('#source-row').inputValue()==='1'&&
    await reader.locator('.source-api-feedback').textContent()==='');
   check(width+' scalar source fits the dialog',await focused.evaluate(element=>{
    const box=element.getBoundingClientRect(),parent=element.closest('dialog').getBoundingClientRect();
    return box.left>=parent.left-.5&&box.right<=parent.right+.5&&document.documentElement.scrollWidth<=innerWidth;
   }));
   await reader.locator('summary').filter({hasText:'内容版本与指纹'}).click();
   check(width+' original reader separates current version from retained version',await version('研究版本').locator('xpath=following-sibling::dd[1]').innerText()==='3'&&
    await version('沿用自研究版本').locator('xpath=following-sibling::dd[1]').innerText()==='2');
   await page.keyboard.press('Escape');
   check(width+' closing the original restores the data cell focus',await button.evaluate(element=>element===document.activeElement));
  }
  await open(zero);
  check('retained scalar zero opens as a real raw zero',await focused.locator('td').textContent()==='0');
  await page.keyboard.press('Escape');
  await open(missing);
  check('the current explicit scalar null is located and has no old-version label',await focused.locator('td').textContent()==='null'&&await version('沿用自研究版本').count()===0);
  await page.keyboard.press('Escape');
  await open(original);
  check('the carried vector cell still opens the original first-day value',await focused.locator('td').textContent()==='102');
  await reader.locator('[data-source-row=next]').click();
  const table=reader.locator('.source-api-fields > .table-wrap');
  check('short vector positions stay empty and unaligned scalars stay outside dated rows',await table.locator('th[title=volume]').locator('..').locator('td').textContent()==='未提供'&&
   await table.locator('th[title=open]').count()===0&&await focused.count()===0);
  const unbound=reader.locator('.source-unbound-fields');
  await unbound.locator('summary').click();
  const detached=unbound.locator('td');
  check('the original unaligned scalar can be inspected once without a dated row',await detached.count()===1&&await detached.textContent()==='999');
  await page.keyboard.press('Escape');
  await page.locator('#view-2').click();
  await open(revised);
  check('workingpaper opens the same exact carried source',await focused.locator('td').textContent()==='107.2500');
  await page.keyboard.press('Escape');
  check('original navigation preserves the current draft and retained snapshots',await page.evaluate(value=>JSON.stringify(selected)===value,frozen));
 }
 check('no unexpected script errors',receipt.errors.length===0);check('all assets were local',receipt.external_requests.length===0);receipt.status='passed';
}catch(error){receipt.status='failed';receipt.error=error.message;throw error}finally{await browser.close();receipt.browser_closed=true;await writeFile(path.join(output,'receipt.json'),JSON.stringify(receipt,null,2));console.log(JSON.stringify({status:receipt.status,checks:receipt.checks.length,receipt:path.join(output,'receipt.json')}))}
