import {readFile} from 'node:fs/promises';
import path from 'node:path';
import {createHash} from 'node:crypto';

export async function checkNotebook({page,mode,check,output,record}) {
  const stored=await page.evaluate(()=>selected);
  const sample=JSON.parse(await readFile(new URL('./fixtures/notebook_public_observations.json',import.meta.url),'utf8'));
  await page.evaluate(sample=>{selected={...sample,evidence:[],rejected_evidence:[],questions:[],nodes:[],theses:[],calculations:[],materials:[],objects:[],revisions:[]};stage=1;artifactsOpen=true;render();},sample);
  const sampleBefore=await page.evaluate(()=>JSON.stringify(selected));
  await mode('desk');await page.locator('#view-0').click();
  const overview=await page.locator('#content').innerText();
  check('overview retains the question and observed subject',overview.includes(sample.question)&&overview.includes('已取数对象')&&overview.includes('600519.SH'));
  await page.locator('#view-1').click();
  check('every retained reading links to its own source',await page.locator('.observation-matrix button[data-observation][data-draft-source]').count()===20);
  check('retained sample has 20 clickable observations',await page.locator('.desk-sources .observation-matrix button[data-observation]').count()===20);
  check('retained sample compares five metrics across distinct market, financial and valuation groups',await page.locator('.desk-sources .observation-matrix tbody tr').count()===5&&JSON.stringify(await page.locator('.source-category[data-category]').evaluateAll(items=>items.map(item=>item.dataset.category).sort()))===JSON.stringify(['financial','market','valuation']));
  check('original catalog and process initially closed',await page.locator('.source-library[open],.source-process[open]').count()===0);
  check('all six retained requests have one entry across originals and run history',await page.locator('.desk-sources .source-library-row [data-source]').count()===6);
  const number=page.locator('.desk-sources [data-draft-source="D7"]:visible');await number.click();
  check('latest price opens retained original with exact value',await page.locator('#dialog[open]').innerText().then(t=>t.includes('1330.75')));
  check('latest price locator identifies exact original field',await page.locator('#dialog[open]').innerText().then(t=>t.includes('close')));
  await page.keyboard.press('Escape');
  check('original closes back to number focus',await number.evaluate(el=>el===document.activeElement));
  const pe=page.locator('.desk-sources [data-draft-source="D14"]:visible');
  await pe.click();
  const target=page.locator('#source-reader .source-field-target');
  check('PE cell opens its own retained field and reporting date value',
    await target.locator('th').getAttribute('title')==='ths_pe_ttm_stock'&&
    Number(await target.locator('td').textContent())===20.428155221993);
  await page.keyboard.press('Escape');
  check('closing the PE original restores the selected cell',await pe.evaluate(el=>el===document.activeElement));
  check('two financial periods and their calculation are directly visible',await page.locator('.source-category[data-category=financial] .source-observations').count()===0&&await page.locator('.desk-sources [data-draft-calculation="A3"]').isVisible());
  await page.locator('.desk-sources [data-draft-calculation="A3"]').click();
  check('registered arithmetic opens its exact retained inputs',await page.locator('#dialog[open]').innerText().then(t=>t.includes('170899152276.34')&&t.includes('168838102514.79')));
  await page.keyboard.press('Escape');
  await page.locator('#view-2').click();
  await page.screenshot({path:path.join(output,'notebook-first.png'),animations:'disabled'});
  check('all three arguments have parallel analysis and evidence',await page.locator('.paper-layout').count()===3&&await page.locator('.paper-basis').count()===3);
  check('all three counterevidence paragraphs remain visible',await page.locator('.paper-validation:not(.paper-conditions)').count()===3);
  check('counterevidence does not create tracking conditions',await page.locator('.paper-conditions').count()===0);
  await page.locator('[data-paper-target="paper-logic-2"]').click();
  check('argument navigation focuses actual third argument',await page.locator('#paper-logic-2').evaluate(el=>el===document.activeElement));
  for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
    await page.setViewportSize({width,height});
    for(const theme of ['light','dark']){
      await page.evaluate(theme=>{document.documentElement.dataset.theme=theme;document.documentElement.style.colorScheme=theme;},theme);
      for(const stage of [1,2]){
        await page.locator('#view-'+stage).click();
        check('saved case '+width+' '+theme+' view '+stage+' no page overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        check('saved case '+width+' '+theme+' all view entrances available',await page.locator('.desk-module-tabs [role=tab]').count()===4);
        if(stage===1){
          const sameLine=await page.locator('.source-reading-value').evaluateAll(values=>values.length>0&&values.every(value=>{
            const textBounds=element=>{const range=document.createRange();range.selectNodeContents(element);return range.getBoundingClientRect()};
            const number=textBounds(value.firstElementChild),unit=textBounds(value.lastElementChild);
            return Math.min(number.bottom,unit.bottom)>Math.max(number.top,unit.top)&&unit.left>=number.right-1;
          }));
          check('saved case '+width+' '+theme+' quantities and units share a line',sameLine);
        }
        if(stage===2)check('saved case '+width+' '+theme+' narrative stays within notebook',await page.locator('.paper-narrative').first().evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        const screen='retained-'+(stage===1?'data':'notebook')+'-'+width+'-'+theme+'.png';
        await page.screenshot({path:path.join(output,screen),animations:'disabled'});record.screens.push(screen);
      }
    }
  }
  check('notebook display never changes retained task',await page.evaluate(before=>JSON.stringify(selected)===before,sampleBefore));
  await page.setViewportSize({width:1440,height:900});
  await page.evaluate(task=>{selected=task;render();},stored);await mode('chat');
}

export async function checkDeskReportTools({page,mode,check}) {
  await mode('desk');
  await page.locator('#view-2').click();
  check('workpaper navigation omits duplicate gap actions',
    await page.locator('[data-gap-process],[data-gap-calls],[data-gap-material]').count()===0);
  const avatar=page.locator('.assistant-toggle svg[data-bloub]');
  check('Desk assistant uses its animated avatar',await avatar.isVisible()&&
    Boolean(await avatar.locator('[data-bloub-body]').getAttribute('d')));
  await page.locator('#view-3').click();
  const exportButton=page.locator('.report-export-toggle');
  check('report export has one compact action',await page.locator('.report-export-actions button:visible').count()===1&&
    await exportButton.evaluate(el=>el.offsetWidth<=108&&el.offsetHeight>=36));
  await exportButton.press('ArrowDown');
  const menu=page.locator('#report-export-menu');
  await page.keyboard.press('ArrowDown');
  check('ArrowDown selects PDF in the export menu',
    await menu.getByRole('menuitem',{name:'PDF',exact:true}).evaluate(el=>document.activeElement===el));
  await page.keyboard.press('Home');
  check('Home returns to HTML in the export menu',
    await menu.getByRole('menuitem',{name:'HTML',exact:true}).evaluate(el=>document.activeElement===el));
  await page.keyboard.press('Escape');
  await page.locator('.report-version-trigger').click();
  await page.locator('#dialog .report-version-option').first().waitFor();
  await page.locator('.report-version-tools > summary').click();
  check('current report edition exposes its corrections',await page.locator('.report-version-tools [data-action=report-corrections]').isVisible());
  await page.locator('.report-version-tools [data-action=visual-library]').click();
  check('chart schemes open from the report edition',await page.locator('#visual-library-frame').isVisible());
  await page.keyboard.press('Escape');
  check('leaving version tools keeps the export menu closed',await menu.isHidden());
  await mode('chat');
}

export async function checkTaskRestore({page,context,base,check,archivedChild}) {
  const text='offline archive fixture\n'.repeat(32768);
  const digest=createHash('sha256').update(text).digest('hex');
  const material=await page.evaluate(async ({id,text})=>{
    const result=await api('/api/tasks/'+id+'/material',{name:'archive-restore.txt',base64:btoa(text),include_record:true});
    return result.material;
  },{id:archivedChild,text});
  check('unselected archive contains the complete synthetic attachment',material.task_id===archivedChild&&material.hash===digest);
  await page.locator('#chat-input').fill('保留在父任务的未发送问题');
  const lazyBefore=await page.evaluate(()=>({id:selected.id,version:selected.version,revision:selected.revision,
    messages:selected.messages?.length||0,text:draft.composerTexts?.[selected.id]||''}));
  const lazyResponse=await context.request.get(new URL('/api/bootstrap',base).href,{headers:{'X-ResearchHelper-View':'workspace-v2'}});
  const lazyBootstrap=await lazyResponse.json();
  check('startup task list contains summaries without original payloads',lazyResponse.status()===200&&lazyBootstrap.tasks.length>0&&lazyBootstrap.tasks.every(task=>
    task.workspace_summary_version===1&&!('source_records' in task)&&!('materials' in task)&&!('evidence' in task)&&!('pending_content' in task)));
  check('startup includes the other archived task without its attachment',
    lazyBootstrap.tasks.some(task=>task.id===archivedChild)&&JSON.stringify(lazyBootstrap.tasks).length<text.length);
  const lazyMetadata=lazyBootstrap.tasks.find(task=>task.id===lazyBefore.id);
  check('startup summary retains version revision and round count',lazyMetadata?.version===lazyBefore.version&&lazyMetadata.revision===lazyBefore.revision&&lazyMetadata.message_count===lazyBefore.messages);
  const background=await page.evaluate(async()=>{
    const original=tasks,active=selected,versions=boot.saved_report_versions;
    const input=$('#chat-input'),typed=input.value,id='background-report-fixture';
    const row={id,thread_id:id,version:1,revision:1,workspace_summary_version:1,status:'运行中',
      question:'后台任务报告',created_at:'2026-01-03',message_count:1};
    try{
      boot.saved_report_versions={...versions};
      tasks=[row,...original];renderTaskList();
      const dot=()=>$('#task-list [data-task="'+id+'"] [data-state]')?.dataset.state;
      const report=()=>$('#dialog [data-saved-reports] [data-task="'+id+'"]');
      openReportLibrary();
      await indexRead;
      const pending=!!indexTimer&&dot()==='running'&&!report();
      mergeTaskIndex({tasks:[{...row,status:'已完成',revision:2}],saved_report_versions:{[id]:1}});
      const finished=dot()==='idle'&&report()?.dataset.taskReport==='1';
      report()?.focus();
      mergeTaskIndex({tasks:[row],saved_report_versions:{}});
      return {pending,finished,stable:dot()==='idle'&&report()===document.activeElement,
        kept:active===selected&&input.value===typed};
    }finally{
      $('#dialog').close();tasks=original;boot.saved_report_versions=versions;renderTaskList();
    }
  });
  check('unselected running task refreshes the open library on completion',background.pending&&background.finished);
  check('stale background updates preserve focus, selected chat and unsent text',background.stable&&background.kept);
  const roundSearch=await page.evaluate(()=>{
    const original=tasks;
    try{
      const base={id:'old-round',thread_id:'summary-order-fixture',question:'核对600000.SH和同行',objects:['000001.SZ'],status:'待开始',cutoff:'2026-01-01',created_at:'2026-01-03',workspace_summary_version:1,message_count:1};
      tasks=[base,{...base,id:'latest-round',title:'议息首日表现',question:'继续展开',objects:[],created_at:'2026-01-02',message_count:3}];
      return ['', '600000.sh', '000001.sz', '议息首日表现'].map(query=>taskCatalog(query)[0]?.id);
    }finally{tasks=original}
  });
  check('summary round ordering still prefers actual conversation length',roundSearch[0]==='latest-round');
  check('task search opens the latest round from the saved title, original question or earlier security',roundSearch.slice(1).every(id=>id==='latest-round'));
  await page.evaluate(()=>remember());
  const lazyReads=[];
  const lazyObserve=request=>{if(request.method()==='GET'&&/^\/api\/tasks\/[^/]+$/.test(new URL(request.url()).pathname))lazyReads.push(new URL(request.url()).pathname)};
  page.on('request',lazyObserve);
  await page.reload();await page.waitForFunction(()=>workspaceReady&&!initializing);
  page.off('request',lazyObserve);
  check('restoring one selected task reads its details once',lazyReads.length===1&&lazyReads[0]==='/api/tasks/'+lazyBefore.id);
  check('restored task has real details before research controls become ready',await page.evaluate(id=>selected?.id===id&&!selected.workspace_summary_version&&Array.isArray(selected.questions)&&selected.ledger&&Array.isArray(selected.materials),lazyBefore.id));
  check('unselected startup tasks stay as small metadata entries',await page.evaluate(id=>tasks.filter(task=>task.id!==id).every(task=>task.workspace_summary_version===1&&!task.source_records&&!task.evidence),lazyBefore.id));
  check('restoring task leaves its unsent text unchanged',await page.locator('#chat-input').inputValue()===lazyBefore.text);
  let lazyRelease;
  const lazyHold=new Promise(resolve=>{lazyRelease=resolve});
  let lazyHeld=false;
  const lazyGate=async route=>{
    if(route.request().method()==='GET'&&!lazyHeld){lazyHeld=true;await lazyHold}
    await route.continue();
  };
  const lazyPattern='**/api/tasks/'+lazyBefore.id;
  await page.route(lazyPattern,lazyGate);
  try{
    await Promise.all([page.waitForRequest(request=>request.method()==='GET'&&new URL(request.url()).pathname==='/api/tasks/'+lazyBefore.id),page.reload({waitUntil:'domcontentloaded'})]);
    await page.locator('#chat-input').evaluate(input=>{input.value='恢复期间输入的新研究问题';input.dispatchEvent(new Event('input',{bubbles:true}))});
    lazyRelease();await page.waitForFunction(()=>workspaceReady&&!initializing);
    check('input arriving during task restore remains a new unsent question',await page.evaluate(()=>selected===null&&draft.composerTexts.new==='恢复期间输入的新研究问题')&&await page.locator('#chat-input').inputValue()==='恢复期间输入的新研究问题');
    check('late input does not overwrite the original task draft',await page.evaluate(({id,text})=>(draft.composerTexts[id]||'')===text,lazyBefore));
  }finally{lazyRelease();await page.unroute(lazyPattern,lazyGate)}
  await page.evaluate(id=>loadSelectedTask(id),lazyBefore.id);
  await page.waitForFunction(id=>selected?.id===id&&!selectingTaskId,lazyBefore.id);
  check('task selection reads full details after an interrupted restoration',await page.evaluate(id=>selected.id===id&&!selected.workspace_summary_version&&draft.composerTexts.new==='恢复期间输入的新研究问题',lazyBefore.id));
  check('original task draft returns after leaving the new question',await page.locator('#chat-input').inputValue()===lazyBefore.text);
}

export async function checkDeskFollowup({page,context,base,mode,check}) {
  const parent=await page.evaluate(()=>structuredClone(selected));
  await mode('desk');await page.locator('#view-2').click();
  if(await page.locator('#assistant-panel').getAttribute('aria-hidden')==='true')await page.locator('[data-action=assistant-toggle]').click();
  check('Desk opens the same task conversation',await page.locator('#assistant-panel').getAttribute('aria-hidden')==='false'&&await page.evaluate(id=>selected.id===id,parent.id));
  const starts=[];
  const stopBeforeInference=async route=>{
    starts.push({url:route.request().url(),body:route.request().postDataJSON()});
    await route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({error:'本次只核对追问关联，未派发模型或数据请求。'})});
  };
  const endpoint='**/api/tasks/*/start';
  const reservedDraft=await page.locator('#chat-input').inputValue();
  let childId;
  await page.route(endpoint,stopBeforeInference);
  try {
    const question='请展开这份报告中费用差异的依据和限制。';
    await page.locator('#chat-input').fill(question);
    await page.locator('#chat-form button[type=submit]').click();
    await page.waitForFunction(()=>!sending);
    check('Desk follow-up reaches one dispatch boundary',starts.length===1);
    childId=new URL(starts[0].url).pathname.split('/')[3];
    const childResponse=await context.request.get(new URL('/api/tasks/'+childId,base).href);
    check('related task is actually archived',childResponse.status()===200);
    const child=await childResponse.json();
    check('Desk follow-up retains exact submitted text',child.question===question&&child.parent===parent.id);
    check('Desk follow-up binds frozen parent version',child.conversation_parent.task_id===parent.id&&child.conversation_parent.version===parent.version&&child.conversation_parent.revision===parent.revision&&/^[0-9a-f]{64}$/.test(parent.delivery.digest)&&child.conversation_parent.delivery.digest===parent.delivery.digest);
    check('Desk follow-up inherits object scope and finite limits',JSON.stringify(child.objects)===JSON.stringify(parent.objects)&&JSON.stringify(child.ledger.limits)===JSON.stringify(parent.ledger.limits));
    check('historical follow-up keeps its cutoff',parent.research_mode!=='historical'||child.cutoff===parent.cutoff);
    check('old evidence is not automatically adopted',child.evidence.length===0&&child.calculations.length===0&&child.theses.length===0);
    check('follow-up test never dispatches a paid request',child.ledger.used.model_calls===0&&child.ledger.used.data_requests===0&&!child.delivery);
    const reread=await (await context.request.get(new URL('/api/tasks/'+parent.id,base).href)).json();
    check('parent report and ledger remain unchanged',JSON.stringify(reread.delivery)===JSON.stringify(parent.delivery)&&JSON.stringify(reread.ledger)===JSON.stringify(parent.ledger));
    check('rejected dispatch remains a draft on the same Desk',await page.evaluate(id=>selected.id===id,parent.id)&&await page.locator('#view-2').getAttribute('aria-selected')==='true');
  } finally {
    await page.unroute(endpoint,stopBeforeInference);
  }
  await page.locator('[data-action=assistant-close]').click();await mode('chat');
  await page.locator('#chat-input').fill(reservedDraft);
  return childId;
}
