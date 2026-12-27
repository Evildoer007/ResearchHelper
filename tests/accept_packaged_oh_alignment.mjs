/* Real packaged service + disposable Store. No native bridge or state injection. */
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
const base=new URL(process.env.RESEARCHHELPER_PACKAGE_URL), output=path.resolve(process.env.RESEARCHHELPER_ACCEPTANCE_DIR);
assert.equal(base.hostname,'127.0.0.1'); assert.equal(base.protocol,'http:');
const record={status:'failed',checks:[],screens:[],errors:[],externalRequests:0,headless:true,
  systemClipboardTouched:false,systemPrintOpened:false,syntheticCases:[]};
const check=(label,value)=>{assert.equal(value,true,label);record.checks.push(label)};
let browser;
try{
  browser=await chromium.launch({channel:'chrome',headless:true});
  const context=await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce',acceptDownloads:true});
  await context.route('**/*',route=>{
    const url=new URL(route.request().url());
    if(url.origin===base.origin||['data:','blob:'].includes(url.protocol))route.continue();
    else{record.externalRequests++;route.abort()}
  });
  const page=await context.newPage();page.on('pageerror',error=>record.errors.push(error.message));
  const login=async account=>{
    await page.goto(base.href);
    const loginField=page.locator('#login-account');
    if(account==='admin'){
      for(const theme of ['light','dark']){
        await page.locator('.login-theme [data-theme-set='+theme+']').click();
        await loginField.focus();
        await page.waitForFunction(()=>{
          const field=document.querySelector('#login-account'),style=getComputedStyle(field);
          return field===document.activeElement&&style.getPropertyValue('--login-focus').trim()!==''&&
            style.boxShadow!=='none'&&style.boxShadow.endsWith('0px 0px 0px 2px');
        });
        check(theme+' login focus uses the OH field edge without a second outline',
          await loginField.evaluate(el=>{
            const style=getComputedStyle(el),rgb=style.borderTopColor;
            const expected=document.documentElement.dataset.theme==='dark'?'rgb(230, 104, 104)':'rgb(202, 62, 62)';
            return rgb===expected&&style.outlineStyle==='none';
          }));
      }
      await page.locator('.login-theme [data-theme-set=light]').click();
    }
    await loginField.fill(account);
    await page.locator('#login-password').fill(account==='admin'?'66666666':'88888888');
    await page.locator('#login-submit').click();
    await page.locator('[data-workspace-shell][data-initializing=false]').waitFor();
    check(account+' actual authenticated workspace',new URL(page.url()).pathname==='/');
  };
  const boot=async()=>{const response=await context.request.get(new URL('/api/bootstrap',base).href);assert.equal(response.status(),200);return response.json()};
  const section=async(frame,id)=>{await frame.locator('.settings-nav a[href="#'+id+'"]').click();await frame.locator('#'+id+':not([hidden])').waitFor()};
  const settings=async()=>{
    if(await page.locator('[data-account-menu-toggle]').isHidden())await page.locator('.web-control[data-action=tasks]').click();
    await page.locator('[data-account-menu-toggle]').click();await page.locator('#account-menu [data-action=settings]').click();
    const frame=page.frameLocator('.workspace-settings-dialog iframe');await frame.locator('#preferences:not([hidden])').waitFor();return frame;
  };
  const mode=async value=>{
    const button=page.locator('[data-mode-switch] [data-mode='+value+']');
    if(await button.isHidden())await page.locator('.web-control[data-action=tasks]').click();
    await button.click();await page.waitForFunction(value=>document.querySelector('[data-workspace-shell]').dataset.mode===value,value);
  };
  const createCase=async id=>{
    const frame=await settings();await section(frame,'storage');await frame.locator('[data-workspace-action=cases]').click();
    await page.locator('#dialog [data-case='+id+']').click();
    await page.waitForFunction(id=>selected?.fixture===id,id);
    await mode('chat');await page.locator('#chat .rh-process [data-action=start]').click();
    await page.waitForFunction(()=>selected?.status==='已完成',null,{timeout:30000});
    const task=await page.evaluate(()=>structuredClone(selected));
    check(id+' actual completion and frozen report',task.synthetic===true&&!!task.delivery);
    check(id+' no real model or source dispatch',task.ledger.used.model_calls===0&&task.ledger.used.data_requests===0);
    check(id+' completed process visible',await page.locator('#chat .rh-process').innerText().then(text=>text.includes('研究已完成')));
    record.syntheticCases.push({id:task.id,fixture:id,version:task.version,ledger:task.ledger});return task;
  };
  await login('admin');const initial=await boot();
  check('fresh isolated offline Store',initial.offline===true&&initial.tasks.length===0&&Object.keys(initial.history).length===6);
  const rail=page.locator('.task-rail');
  const railGeometry=()=>page.locator('#tasks').evaluate(element=>{
    const bounds=selector=>element.querySelector(selector).getBoundingClientRect();
    const create=bounds('.rail-new-task'),list=bounds('.task-rail'),footer=bounds('.rail-footer');
    return {header:bounds('.task-sheet-head').height,create:create.height,
      gap:list.top-create.bottom,list:list.height,footerGap:footer.top-list.bottom};
  });
  const compactRail=layout=>layout.create>=36&&layout.create<=56&&
    layout.gap>=0&&layout.gap<=24&&layout.list>=150&&layout.footerGap>=-1;
  const mobileRail=layout=>layout.header>=48&&layout.create>=44&&compactRail(layout);
  check('recent tasks begin empty with no bundled examples',
    await rail.locator('#task-list-label').innerText()==='最近任务'&&
    await rail.locator('#task-list .task-item--empty').innerText()==='尚无任务'&&
    await rail.locator('[data-history]').count()===0);
  await rail.locator('.rail-task-search').click();
  const taskSearch=page.locator('.task-search-dialog');
  await taskSearch.locator('input').fill('券商板块');
  check('task search excludes bundled research examples',
    await taskSearch.locator('[data-id]').count()===0&&await taskSearch.getByText('未找到任务',{exact:true}).isVisible());
  await page.keyboard.press('Escape');
  check('task search returns focus to its trigger',await rail.locator('.rail-task-search').evaluate(el=>el===document.activeElement));
  await page.locator('[data-account-menu-toggle]').click();
  await page.locator('#account-menu [data-action=archived-tasks]').click();
  const back=rail.getByRole('button',{name:'返回最近任务',exact:true});
  check('archive has a direct return even without archived rows',await back.isVisible());
  await back.click();
  check('one click restores recent tasks',await rail.locator('#task-list-label').innerText()==='最近任务'&&!await back.isVisible());
  await page.locator('[data-account-menu-toggle]').click();
  await page.locator('#account-menu [data-action=library]').click();
  const reportSearch=page.locator('#dialog [data-report-search]');
  await reportSearch.fill('券商');
  check('library finds the broker case across sections',await page.locator('#dialog [data-history]:visible').count()===1&&await page.locator('#dialog [data-history=broker]').isVisible());
  await reportSearch.fill('无此报告ZZZ');
  check('unmatched library query hides empty groups',await page.locator('#dialog .library-section:visible').count()===0&&await page.locator('#dialog [data-empty-reports]').isVisible());
  await reportSearch.fill('');
  check('all six research examples stay accessible in the report library',
    await page.locator('#dialog [aria-label="研究案例"] [data-history]').count()===6);
  await page.locator('#dialog [data-action=close]').click();
  await page.setViewportSize({width:1320,height:860});
  const desktop=await page.evaluate(()=>{
    const bounds=selector=>document.querySelector(selector).getBoundingClientRect();
    const rail=bounds('.workspace-rail'),form=bounds('#chat-form');
    const input=getComputedStyle(document.querySelector('#chat-input'));
    return {rail:rail.width,width:form.width,height:form.height,inputMin:input.minHeight,inputMax:input.maxHeight};
  });
  record.workspaceGeometry={desktop};
  check('1320x860 chat uses the OH rail and composer dimensions',desktop.rail===260&&desktop.width===820&&
    desktop.height===106&&desktop.inputMin==='30px'&&desktop.inputMax==='120px');
  const desktopRail=await railGeometry();
  check('desktop tasks stay under the compact new-task action',desktopRail.header===0&&compactRail(desktopRail));
  const themePreference=value=>page.evaluate(async value=>(await import('/login/theme.js')).setThemePreference(value),value);
  const mark=page.locator('.conversation-start__mark img');
  for(const theme of ['dark','light']){
    await themePreference(theme);
    const artwork=await mark.evaluate(el=>getComputedStyle(el).content);
    check(theme+' welcome uses the matching ResearchHelper artwork',theme==='dark'
      ? artwork.includes('app-icon-dark.svg')
      : artwork==='normal'&&await mark.getAttribute('src')==='app-icon.svg');
  }
  const examples=page.locator('#chat .conversation-examples');
  const exampleToggle=examples.locator('summary');
  const starters=examples.locator('[data-starter-prompt]');
  const composerInput=page.locator('#chat-input');
  await page.setViewportSize({width:1024,height:560});
  await composerInput.fill('问题\n标的\n期间\n证据\n方法\n结论\n风险');
  await page.waitForFunction(()=>{
    const input=document.querySelector('#chat-input');
    return input.clientHeight>=100&&parseFloat(document.querySelector('#workspace').style.getPropertyValue('--chat-composer-clearance'))>185;
  });
  check('a tall draft hides the example control and leaves space for the welcome mark in a short window',
    await examples.isHidden()&&
    await mark.evaluate(img=>{
      const stream=img.closest('.message-stream');
      stream.scrollTop=0;
      const start=img.getBoundingClientRect(),viewport=stream.getBoundingClientRect();
      return start.top>=viewport.top&&start.bottom<=document.querySelector('.composer--shared').getBoundingClientRect().top;
    }));
  await composerInput.fill('');
  await exampleToggle.press('Enter');
  await starters.last().focus();
  check('keyboard focus reaches the last welcome shortcut above the composer',
    await starters.last().evaluate(button=>{
      const card=button.getBoundingClientRect(),composer=document.querySelector('.composer--shared').getBoundingClientRect();
      return document.activeElement===button&&card.top>=button.closest('.message-stream').getBoundingClientRect().top&&
        card.bottom<=composer.top;
    }));
  await composerInput.fill('');
  await page.setViewportSize({width:1320,height:860});
  const selectedText=()=>composerInput.evaluate(el=>el.value.slice(el.selectionStart,el.selectionEnd));
  for(const [index,placeholder] of ['【标的名称或代码】','【行业名称】','【事件说明】','【研究判断】'].entries()){
    if(!await examples.evaluate(element=>element.open))await exampleToggle.click();
    await starters.nth(index).click();
    check('welcome shortcut selects '+placeholder,await selectedText()===placeholder&&
      await examples.evaluate(element=>!element.open)&&await composerInput.evaluate(el=>el===document.activeElement));
  }
  await page.keyboard.press('Enter');
  await page.locator('#notice').getByText('请填写括号中的研究内容。',{exact:true}).waitFor();
  check('an unchanged welcome template does not create a research task',
    (await boot()).tasks.length===0&&await selectedText()==='【研究判断】');
  await page.keyboard.insertText('基金费率变化影响跟踪偏离');
  const editedPrompt=await composerInput.inputValue();
  check('the example control leaves the edited research draft in focus',await examples.isHidden()&&
    editedPrompt.includes('基金费率变化影响跟踪偏离')&&await composerInput.evaluate(el=>el===document.activeElement));
  await composerInput.fill('');
  const attach=page.locator('#chat-form [data-action=attach]');
  const scope=page.locator('#task-context [data-action=scope]');
  const controlSize=control=>control.evaluate(el=>{
    const button=el.getBoundingClientRect(),icon=el.querySelector('svg').getBoundingClientRect();
    return {width:button.width,height:button.height,x:icon.left-button.left,y:icon.top-button.top};
  });
  const labelText=control=>control.locator('.composer-attach-label').evaluate(el=>
    getComputedStyle(el).opacity==='1'&&el.textContent);
  await page.mouse.move(0,0);
  check('desktop composer starts with attachment and send only',
    (await controlSize(attach)).width===34&&await page.locator('#chat-form .composer-actions button').count()===2);
  await attach.hover();
  check('attachment expands to a visible action label on hover',
    (await controlSize(attach)).width===104&&await labelText(attach)==='添加文件');
  await page.locator('.composer--shared').screenshot({path:path.join(output,'composer-desktop.png'),animations:'disabled'});
  record.screens.push('composer-desktop.png');
  await page.mouse.move(0,0);
  await page.locator('#chat-input').focus();
  await page.keyboard.press('Tab');
  check('attachment reveals its label on keyboard focus',
    await attach.evaluate(el=>el===document.activeElement)&&await labelText(attach)==='添加文件');
  await page.keyboard.press('Tab');
  check('Tab proceeds from attachment to send',await page.locator('#chat-form .send-control').evaluate(el=>el===document.activeElement));
  await page.locator('.workbench-head [data-action=artifacts]').click();
  await scope.press('Enter');
  await page.getByRole('dialog',{name:'研究范围与预算'}).waitFor();
  await page.keyboard.press('Escape');
  check('scope returns keyboard focus when closed',await scope.evaluate(el=>el===document.activeElement));
  await page.keyboard.press('Escape');
  const materials=page.locator('#queued-materials');
  const attachmentPicker=page.locator('#material-file');
  const attachment={name:'报告附件&版本.txt',mimeType:'text/plain',buffer:Buffer.from('测试材料')};
  await attachmentPicker.setInputFiles(attachment);
  const material=materials.locator('.composer-attachment');
  await material.locator('button:not(:disabled)').waitFor();
  await page.waitForFunction(()=>{
    const composer=document.querySelector('.composer--shared'),workArea=document.querySelector('#workspace');
    return Number.parseFloat(workArea.style.getPropertyValue('--chat-composer-clearance'))>=
      workArea.getBoundingClientRect().bottom-composer.getBoundingClientRect().top+11;
  });
  check('attachment row precedes the editor and shows the file name and size',
    await material.locator('strong').textContent()===attachment.name&&
    await material.locator('small').textContent()===attachment.buffer.length+'B'&&
    await materials.evaluate(el=>el.nextElementSibling?.id==='chat-form'));
  await material.getByRole('button',{name:'移除材料'+attachment.name}).press('Enter');
  check('removing the final draft attachment closes the tray and restores the input',
    await materials.isHidden()&&await page.locator('#chat-input').evaluate(el=>document.activeElement===el));
  await page.setViewportSize({width:390,height:844});
  await attach.hover();
  assert.deepEqual(await controlSize(attach),{width:34,height:34,x:7,y:7});
  check('mobile attachment stays centered without expanding after hover',await attach.locator('.composer-attach-label').isHidden());
  await page.mouse.move(0,0);
  await page.evaluate(()=>{
    const files=new DataTransfer();
    for(let i=1;i<=10;i++)files.items.add(new File(['正文'+i],i+'号研究材料.txt',{type:'text/plain'}));
    document.querySelector('.composer--shared').dispatchEvent(
      new DragEvent('drop',{dataTransfer:files,bubbles:true,cancelable:true}));
  });
  await materials.locator('button:not(:disabled)').last().waitFor();
  check('ten attachments are scrollable at 390px without hiding the send button',await materials.evaluate(el=>{
    const send=document.querySelector('.send-control').getBoundingClientRect();
    const remove=el.querySelector('button').getBoundingClientRect();
    return el.scrollHeight>el.clientHeight&&el.scrollWidth<=el.clientWidth+1&&
      remove.width===44&&remove.height===44&&send.bottom<=innerHeight+1&&send.right<=innerWidth+1;
  }));
  await page.locator('.composer--shared').screenshot({path:path.join(output,'composer-390.png'),animations:'disabled'});
  record.screens.push('composer-390.png');
  await materials.getByRole('button',{name:'移除材料10号研究材料.txt',exact:true}).click();
  check('the final attachment remains reachable through the tray',await material.count()===9);
  for(let i=9;i>=1;i--)await materials.getByRole('button',{name:'移除材料'+i+'号研究材料.txt',exact:true}).click();
  check('new chat keeps advanced controls outside the composer',
    await page.locator('#chat-form .model-picker,#chat-form [data-action=scope],[data-action=configure-execution],[data-action=configure-data]').count()===0);
  await page.setViewportSize({width:1160,height:820});
  const railSeparator=page.locator('[data-workspace-splitter=rail]');
  await page.waitForFunction(()=>{
    const shell=document.querySelector('[data-workspace-shell]'),rail=document.querySelector('[data-workspace-splitter=rail]');
    return innerWidth===1160&&matchMedia('(max-width:1220px)').matches&&shell.dataset.layoutReady==='true'&&
      rail.tabIndex===0&&rail.getAttribute('aria-valuemax')==='440';
  });
  await railSeparator.focus();
  check('keyboard focus reaches the rail separator after resizing',
    await railSeparator.evaluate(el=>document.activeElement===el));
  await page.keyboard.press('End');
  await page.waitForFunction(()=>document.querySelector('[data-workspace-splitter=rail]').getAttribute('aria-valuenow')==='440',null,{timeout:5000});
  await page.locator('.web-control[data-action=artifacts]').click();
  await page.waitForFunction(()=>document.querySelector('#task-context').getAttribute('aria-modal')==='true'&&
    document.querySelector('[data-workspace-splitter=context]').getAttribute('aria-hidden')==='true');
  check('the OH report overlay does not clamp the 440px rail at 1160px',
    await railSeparator.getAttribute('aria-valuenow')==='440'&&
    await page.locator('[data-workspace-splitter=context]').getAttribute('aria-hidden')==='true');
  await page.locator('#task-context [data-action=close-context]').click();
  await railSeparator.press('Home');
  for(let step=0;step<4;step++)await railSeparator.press('ArrowRight');
  await page.setViewportSize({width:1440,height:900});
  await createCase('mechanism');const task=await createCase('etf');
  check('recent tasks show only the two created tasks',
    await rail.locator('#task-list button[data-task]').count()===2&&await rail.locator('[data-history]').count()===0);
  await rail.locator('.rail-task-search').click();
  const taskTitle=(await rail.locator('button[data-task="'+task.id+'"] .task-item__text').innerText()).trim();
  await taskSearch.locator('input').fill(taskTitle);
  await taskSearch.locator('input').press('ArrowDown');
  check('an actual task is searchable with the keyboard',
    await taskSearch.locator('[data-id="'+task.id+'"]').evaluate(el=>el===document.activeElement));
  await page.keyboard.press('Enter');
  await taskSearch.waitFor({state:'hidden'});
  await page.waitForFunction(id=>selected?.id===id,task.id);
  check('existing task offers attachments for a follow-up and no new-task scope control',
    await page.locator('#chat-form [data-action=scope]').isHidden()&&await page.locator('#chat-form [data-action=attach]').isVisible());
  await mode('desk');await page.locator('[data-action=assistant-toggle]').click();
  await page.waitForFunction(()=>{
    const bounds=document.querySelector('#assistant-panel').getBoundingClientRect();
    return Math.abs(bounds.width-560)<.1&&Math.abs(bounds.height-600)<.1;
  });
  record.workspaceGeometry.desk={width:560,height:600};
  check('desk assistant matches the OH window size and only offers task conversation controls',
    await page.locator('#assistant-panel .model-picker').count()===0&&await page.locator('#chat-form [data-action=scope]').isHidden());
  const assistantClose=page.locator('.assistant-panel__actions [data-action=assistant-close]');
  check('the assistant uses the OH close control and removes the hidden launcher from keyboard navigation',
    await assistantClose.evaluate(el=>{
      const box=el.getBoundingClientRect(),style=getComputedStyle(el);
      return el.classList.contains('close-control')&&box.width===28&&box.height===28&&style.borderRadius==='50%'&&
        el.querySelector('svg').getBoundingClientRect().width===16&&
        document.querySelector('[data-action="assistant-toggle"]').inert;
    }));
  await assistantClose.focus();
  await page.keyboard.press('Enter');
  check('closing the assistant restores its launcher',await page.locator('[data-action=assistant-toggle]').evaluate(el=>
    !el.inert&&document.activeElement===el));
  // Observe the first visible frame, before an inaccurate transition can settle.
  await page.emulateMedia({reducedMotion:'no-preference'});
  check('closed task conversation is saved in Desk',await page.evaluate(()=>flushWorkspaceDraft()));
  await page.addInitScript(()=>{
    const observe=new MutationObserver(()=>{
      const shell=document.querySelector('[data-workspace-shell][data-initializing=false]');
      if(!shell)return;
      observe.disconnect();
      const panel=shell.querySelector('#assistant-panel');
      const rail=shell.querySelector('[data-mode-switch]');
      window.initialDesk={mode:shell.dataset.mode,opacity:getComputedStyle(panel).opacity,
        hidden:panel.inert,pressed:rail.querySelector('[data-mode=desk]').getAttribute('aria-pressed'),
        moving:rail.getAnimations({subtree:true}).some(animation=>animation.transitionProperty==='transform')};
    });
    observe.observe(document,{subtree:true,attributes:true,attributeFilter:['data-initializing']});
  });
  await page.reload();
  await page.waitForFunction(()=>window.initialDesk);
  check('first restored frame highlights Desk and leaves the closed assistant invisible',
    await page.evaluate(()=>initialDesk.mode==='desk'&&initialDesk.opacity==='0'&&initialDesk.hidden&&
      initialDesk.pressed==='true'&&!initialDesk.moving));
  await mode('chat');
  const shell=page.locator('[data-workspace-shell]'), motion=page.locator('.workspace-mode-motion');
  const switchFast=async mode=>page.evaluate(mode=>
    document.querySelector('[data-mode-switch] [data-mode='+mode+']').click(),mode);
  await page.emulateMedia({reducedMotion:'no-preference'});
  // Let the media-change notification and layout settle before observing the
  // next transition. It stops animations by design.
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  await page.locator('#chat-input').fill('切换工作区时保留的问题');
  await switchFast('desk');
  check('desktop mode switch renders an accessible decorative overlay and retains the task',
    await motion.getAttribute('aria-hidden')==='true'&&await motion.getAttribute('focusable')==='false'&&
    await shell.getAttribute('data-mode')==='desk'&&await page.evaluate(id=>selected.id===id,task.id));
  await switchFast('chat');
  await motion.waitFor({state:'detached',timeout:2000});
  check('reversing a switch keeps the same draft and restores Chat focus',
    await page.locator('#chat-input').inputValue()==='切换工作区时保留的问题'&&
    await page.locator('#chat-input').evaluate(element=>element===document.activeElement)&&
    await shell.getAttribute('data-mode-motion')===null);
  await switchFast('desk');
  await motion.waitFor();
  await page.setViewportSize({width:1360,height:900});
  await motion.waitFor({state:'detached',timeout:2000});
  check('resizing during a switch clears the overlay and leaves Desk usable',
    await shell.getAttribute('data-mode')==='desk'&&await page.locator('#view-0').isVisible());
  await page.setViewportSize({width:1440,height:900});
  await page.emulateMedia({reducedMotion:'reduce'});
  await switchFast('chat');
  check('reduced motion switches directly without an overlay',
    await shell.getAttribute('data-mode')==='chat'&&await motion.count()===0);
  await page.locator('#chat-input').fill('刷新后保留的未发送研究问题');await page.reload();
  await page.waitForFunction(id=>selected?.id===id,task.id);
  check('reload restores selected task and unsent draft',await page.locator('#chat-input').inputValue()==='刷新后保留的未发送研究问题');
  const input=page.locator('#chat-input'), form=page.locator('#chat-form');
  const controlCenter=control=>control.evaluate(element=>{
    const bounds=element.getBoundingClientRect(), scale=Number(document.documentElement.dataset.uiScale)||1;
    return (innerHeight-bounds.top-bounds.height/2)/scale;
  });
  const checkComposerFocus=async label=>{
    await input.evaluate(element=>element.blur());
    const appearance=()=>form.evaluate(element=>{
      const style=getComputedStyle(element);
      return {fill:style.backgroundColor,edge:style.borderTopColor,shadow:style.boxShadow,focused:element.contains(document.activeElement)};
    });
    const resting=await appearance();
    await input.focus();
    const focused=await appearance();
    check(label+' focus preserves the OH composer fill, edge and shadow',
      focused.focused&&focused.fill===resting.fill&&focused.edge===resting.edge&&focused.shadow===resting.shadow);
  };
  record.workspaceGeometry.actionCenters=[];
  for(const [width,height] of [[1440,900],[1024,768],[390,844]]){
    await page.setViewportSize({width,height});
    for(const theme of ['light','dark']){
      const frame=await settings();await frame.locator('[data-theme-set='+theme+']').click();
      await page.waitForFunction(theme=>document.documentElement.dataset.theme===theme,theme);
      check(width+' '+theme+' settings fit',await frame.locator('html').evaluate(el=>el.scrollWidth<=innerWidth));
      await frame.locator('.settings-close').click();await page.locator('.workspace-settings-dialog').waitFor({state:'detached'});
      await mode('chat');
      if(width>700){
        const layout=await railGeometry();
        check(width+' '+theme+' Chat hides the drawer heading and gives the task list the remaining rail',
          layout.header===0&&compactRail(layout));
        await mode('desk');
        const deskRail=await railGeometry();
        check(width+' '+theme+' Desk uses the same task rail',deskRail.header===0&&compactRail(deskRail));
        await mode('chat');
      }
      await checkComposerFocus(width+' '+theme+' Chat');
      const reportToggle=page.locator('.web-control[data-action=artifacts]');
      await reportToggle.click();
      check(width+' '+theme+' report drawer has an active trigger and a focused close action',
        await reportToggle.getAttribute('aria-expanded')==='true'&&
        await reportToggle.evaluate(el=>el.classList.contains('is-active'))&&
        await page.locator('#task-context .drawer-close').evaluate(el=>el===document.activeElement));
      await page.keyboard.press('Escape');
      check(width+' '+theme+' closing reports clears the active trigger and restores focus',
        await reportToggle.getAttribute('aria-expanded')==='false'&&
        await reportToggle.evaluate(el=>!el.classList.contains('is-active')&&el===document.activeElement));
      if(width===390){
        const tasksToggle=page.locator('.web-control[data-action=tasks]');
        const sheet=page.getByRole('dialog',{name:'任务历史'});
        const close=sheet.getByRole('button',{name:'收起任务历史'});
        await tasksToggle.click();
        check(theme+' mobile task history opens at the OH width, with a named dialog and usable close control',
          await sheet.evaluate(el=>Math.abs(el.getBoundingClientRect().width-340)<.5&&el.getAttribute('aria-modal')==='true')&&
          await close.evaluate(el=>el===document.activeElement&&el.offsetWidth===44&&el.offsetHeight===44)&&
          await page.locator('#workspace').evaluate(el=>el.inert));
        const layout=await railGeometry();
        check(theme+' mobile tasks follow the drawer header and a 44px new-task action '+JSON.stringify(layout),
          mobileRail(layout));
        const capture='task-history-390-'+theme+'.png';
        await sheet.screenshot({path:path.join(output,capture),animations:'disabled'});
        record.screens.push(capture);
        await page.keyboard.press('Shift+Tab');
        check(theme+' mobile task history traps reverse keyboard focus inside the drawer',
          await sheet.evaluate(el=>el.contains(document.activeElement)&&!document.activeElement.matches('[data-action=dismiss-tasks]')));
        const viewport=page.viewportSize();
        await page.setViewportSize({width:viewport.width,height:300});
        const taskMenuTrigger=sheet.locator('.task-menu-trigger:not(:disabled)').first();
        await taskMenuTrigger.press('ArrowDown');
        const mobileMenu=sheet.locator(':scope > .task-menu');
        check(theme+' short mobile task menu is scrollable and contained within the modal boundary',
          await mobileMenu.evaluate(el=>{
            const bounds=el.getBoundingClientRect(),style=getComputedStyle(el);
            return el.contains(document.activeElement)&&style.overflowY==='auto'&&style.maxHeight==='276px'&&
              bounds.top>=11&&bounds.bottom<=innerHeight-11&&bounds.left>=11&&bounds.right<=innerWidth-11;
          }));
        await page.keyboard.press('Escape');
        check(theme+' closing the mobile task menu restores its trigger inside the open drawer',
          await taskMenuTrigger.evaluate(el=>el===document.activeElement&&el.getAttribute('aria-expanded')==='false')&&await sheet.isVisible());
        await page.setViewportSize(viewport);
        await page.keyboard.press('Escape');
        check(theme+' mobile task history restores focus to its trigger',
          await sheet.count()===0&&await tasksToggle.evaluate(el=>el===document.activeElement&&el.getAttribute('aria-expanded')==='false'));
        await page.locator('#chat-input').focus();
        await page.keyboard.press('Control+Alt+s');
        await close.click();
        check(theme+' shortcut returns focus to the original composer',
          await page.locator('#chat-input').evaluate(el=>el===document.activeElement));
      }
      const chatCenter=width>700?await controlCenter(form.locator('.send-control')):null;
      await mode('desk');
      if(chatCenter!==null){
        const launcher=page.locator('[data-action=assistant-toggle]');
        const deskCenter=await controlCenter(launcher);
        record.workspaceGeometry.actionCenters.push({width,theme,scale:1,chatCenter,deskCenter});
        check(width+' '+theme+' Chat and Desk action centers align with OH',
          Math.abs(chatCenter-45.45)<.5&&Math.abs(deskCenter-chatCenter)<.5);
        await launcher.click();
        await checkComposerFocus(width+' '+theme+' Desk');
        await page.keyboard.press('Escape');
        if(width===1440&&theme==='light'){
          const zoom=value=>page.evaluate(scale=>window.dispatchEvent(
            new CustomEvent('researchhelper:zoom',{detail:{scale}})),value);
          await zoom(1.4);
          await mode('chat');
          const chatCenter=await controlCenter(form.locator('.send-control'));
          await mode('desk');
          const deskCenter=await controlCenter(launcher);
          record.workspaceGeometry.actionCenters.push({width,theme,scale:1.4,chatCenter,deskCenter});
          check('140% zoom keeps Chat and Desk action centers aligned',
            Math.abs(chatCenter-45.45)<.5&&Math.abs(deskCenter-chatCenter)<.5);
          await zoom(1);
        }
      }
      if(width===390){
        check(theme+' mobile Desk leaves the reading surface available',await page.locator('.assistant-region').evaluate(el=>{
          const bounds=el.getBoundingClientRect(),panel=el.querySelector('#assistant-panel');
          return getComputedStyle(el).position==='fixed'&&bounds.width===0&&bounds.height===0&&panel.inert;
        }));
        await page.locator('[data-action=assistant-toggle]').click();
        await page.locator('#assistant-panel:not([inert]) #chat-input').waitFor();
        await checkComposerFocus(theme+' mobile Desk');
        check(theme+' mobile Desk assistant opens within the viewport',await page.locator('#assistant-panel').evaluate(el=>{
          const bounds=el.getBoundingClientRect();
          return bounds.width>0&&bounds.left>=0&&bounds.right<=innerWidth&&
            el.querySelector('#chat-input')===document.activeElement;
        }));
        check(theme+' floating conversation uses shared theme material',await page.locator('#assistant-panel').evaluate(el=>{
          const probe=document.createElement('span');probe.style.backgroundColor='var(--desk-assistant-fill)';el.append(probe);
          const style=getComputedStyle(el),expected=getComputedStyle(probe).backgroundColor;
          probe.remove();return style.backgroundColor===expected&&style.backdropFilter.includes('blur(24px)');
        }));
        await page.keyboard.press('Escape');
        check(theme+' mobile conversation closes and restores its trigger',
          await page.locator('#assistant-panel').getAttribute('aria-hidden')==='true'&&
          await page.locator('[data-action=assistant-toggle]').evaluate(el=>el===document.activeElement));
      }
      const researchViews=page.locator('[role="tab"][id^="view-"]');
      check(width+' '+theme+' four directly accessible research views',await researchViews.count()===4);
      for(let view=0;view<4;view++){
        await page.locator('#view-'+view).click();
        check(width+' '+theme+' direct research view '+view,await page.locator('#content').getAttribute('aria-labelledby')==='view-'+view);
        check(width+' '+theme+' no workspace overflow '+view,await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      }
      await page.locator('#view-3').click();const report=page.frameLocator('#report-frame');
      await report.locator('h1').waitFor();
      check(width+' '+theme+' report retains frozen conclusion',await report.locator('#summary').innerText().then(text=>text.includes('0.40')));
      await report.locator('#theses a[href="#ev-e1"]').first().click();
      check(width+' '+theme+' evidence link reveals original fee numbers',
        await report.locator('#ev-e1').isVisible()&&await report.locator('#ev-e1').innerText().then(text=>text.includes('0.15'))&&
        await report.locator('#ev-e2').innerText().then(text=>text.includes('0.50')));
      const rateReading=report.locator('main figure[data-presentation="inline"]');
      await rateReading.waitFor();
      check(width+' '+theme+' two fee rates retain their original values and references in compact text',await rateReading.evaluate(figure=>{
        const values=[...figure.querySelectorAll('[data-raw-value]')].map(row=>Number(row.dataset.rawValue));
        const references=[...figure.querySelectorAll('p.measured-reading [data-observation-id]')].map(row=>row.dataset.observationId);
        return values.length===2&&values[0]===.2&&values[1]===.6&&new Set(references).size===2
          &&!figure.querySelector('.chart');
      }));
      if((width===1440&&theme==='light')||(width===390&&theme==='dark')){
        const figure='report-chart-'+width+'-'+theme+'.png';
        await report.locator('.research-figure').screenshot({path:path.join(output,figure),animations:'disabled'});record.screens.push(figure);
      }
      await report.locator('h1').scrollIntoViewIfNeeded();
      const screen='desk-'+width+'-'+theme+'.png';await page.screenshot({path:path.join(output,screen),animations:'disabled'});record.screens.push(screen);
      await mode('chat');check(width+' '+theme+' composer remains accessible',await page.locator('#chat-input').isVisible());
      if(width===390){
        const actions=await page.evaluate(()=>{
          const left=document.querySelector('#chat-form [data-action=attach]').getBoundingClientRect();
          const right=document.querySelector('#chat-form [type=submit]').getBoundingClientRect();
          return {rowOffset:right.bottom-left.bottom,attach:left.height,send:right.height};
        });
        record.workspaceGeometry[theme]=actions;
        check(theme+' mobile composer uses the OptionHelper stacked control dimensions',
          actions.rowOffset===48&&actions.attach===34&&actions.send===36);
      }
    }
  }
  await page.setViewportSize({width:1440,height:900});await mode('desk');await page.locator('#view-3').click();
  const reportMenuButton=page.getByRole('button',{name:'导出',exact:true});
  const reportMenu=page.locator('#report-export-menu');
  const firstMenuItem=reportMenu.getByRole('menuitem',{name:'HTML',exact:true});
  await firstMenuItem.waitFor({state:'hidden'});
  await page.frameLocator('#report-frame').locator('h1').waitFor();
  await reportMenuButton.press('Enter');
  check('keyboard opens the report menu at its first available action',await firstMenuItem.evaluate(el=>
    document.activeElement===el&&getComputedStyle(el).outlineStyle==='none'&&getComputedStyle(el).boxShadow!=='none'));
  check('export menu contains only file formats',(await reportMenu.getByRole('menuitem').allTextContents()).join(',')==='HTML,PDF,Word,Excel,CSV');
  await page.keyboard.press('End');
  check('End moves to the last format',await reportMenu.getByRole('menuitem',{name:'CSV',exact:true})
    .evaluate(el=>document.activeElement===el));
  await page.keyboard.press('ArrowUp');
  check('arrow navigation reaches Excel',await reportMenu.getByRole('menuitem',{name:'Excel',exact:true}).evaluate(el=>document.activeElement===el));
  await page.keyboard.press('Escape');
  check('Escape closes the menu and restores focus',await reportMenu.isHidden()&&await reportMenuButton.evaluate(el=>
    document.activeElement===el&&el.getAttribute('aria-expanded')==='false'));
  await reportMenuButton.click();
  check('pointer opens the report menu without selecting an item',await reportMenu.isVisible()&&await reportMenuButton.evaluate(el=>
    document.activeElement===el));
  await page.locator('#view-2').click();
  await page.locator('#view-3').click();
  check('returning to the report leaves its menu closed',await reportMenu.isHidden()&&
    await reportMenuButton.getAttribute('aria-expanded')==='false');
  const frozen=await (await context.request.get(new URL(await page.locator('#report-frame').getAttribute('src'),base).href)).text();
  await reportMenuButton.click();
  const downloaded=page.waitForEvent('download');await firstMenuItem.click();const download=await downloaded;
  const saved=path.join(output,'exported-report.html');await download.saveAs(saved);
  check('HTML export equals frozen result, not a second report',await readFile(saved,'utf8')===frozen);
  await mode('chat');
  const answer=page.locator('#chat .message--assistant').filter({has:page.locator('.artifact-card')});
  const copy=answer.locator('[data-action="copy-message"]');
  await page.mouse.move(0,0);
  await page.locator('#chat-input').focus();
  await answer.evaluate(el=>el.querySelector('.message__actions').getAnimations().forEach(animation=>animation.finish()));
  check('desktop answer shows a single report card and no permanent action row',
    await answer.locator('.artifact-card').isVisible()&&await answer.locator('.message__actions button').count()===1&&
    await copy.evaluate(el=>{
      const actions=getComputedStyle(el.parentElement);
      return actions.opacity==='0'&&actions.position==='absolute'&&actions.pointerEvents==='none';
    })&&
    await answer.locator('button:not([data-action="copy-message"],.message-artifact__actions button)').count()===0&&
    await answer.locator('.message-artifact').evaluate(card=>{
      const actions=card.querySelector('.message-artifact__actions');
      return card.querySelector('.message-artifact__heading span').textContent==='HTML'&&
        card.querySelector('.message-artifact__mark svg')&&
        actions.children.length===3&&[...actions.children].every(control=>control.querySelector('svg'))&&
        card.offsetWidth<=card.parentElement.offsetWidth&&getComputedStyle(card).borderWidth==='1px';
    }));
  const chatDownload=page.waitForEvent('download');
  await answer.locator('[data-action=download-chat-report]').click();
  const downloadFile=await (await chatDownload).path();
  const previewURL=new URL(await answer.locator('a.artifact-card').getAttribute('href'),base);
  const standardReport=await (await context.request.get(previewURL.href)).text();
  check('report card download matches the rendered standard preview',
    previewURL.search==='?profile=standard'&&await readFile(downloadFile,'utf8')===standardReport);
  await answer.locator('[data-action=correct-chat-report]').click();
  check('the pencil opens corrections for the report version in this card',
    (await page.locator('#dialog-title').textContent()).includes('版本'+task.version)&&
    await page.locator('#report-correction-form').isVisible());
  await page.keyboard.press('Escape');
  await answer.screenshot({path:path.join(output,'chat-report-desktop.png'),animations:'disabled'});
  record.screens.push('chat-report-desktop.png');
  const body=answer.locator('.message__body');
  await body.hover({position:{x:3,y:8}});
  await copy.click();
  await answer.getByRole('button',{name:'已复制',exact:true}).waitFor({timeout:3000});
  check('desktop copy can be reached from the text without a permanent row',
    await copy.getAttribute('data-copied')==='true');
  await copy.focus();
  await answer.evaluate(el=>el.querySelector('.message__actions').getAnimations().forEach(animation=>animation.finish()));
  check('the copy action is visible and usable with keyboard focus',await copy.evaluate(el=>
    document.activeElement===el&&getComputedStyle(el.parentElement).opacity==='1'));
  await mode('desk');await page.locator('#view-2').press('Enter');
  check('admin accesses the same task workpaper through Desk',await page.evaluate(
    id=>selected.id===id&&artifactsOpen&&stage===2,task.id));
  for(const tab of [0,1,3]){
    await page.locator('#view-'+tab).click();
    check('admin reaches related view '+tab+' from the Desk tabs',await page.evaluate(
      ([id,index])=>selected.id===id&&artifactsOpen&&stage===index,[task.id,tab]));
  }
  await mode('chat');
  const adminPreview=page.waitForEvent('popup');
  await page.locator('#chat a.artifact-card').press('Enter');
  const adminReader=await adminPreview;
  await adminReader.locator('h1:visible').first().waitFor();
  check('admin report card opens the saved standard report and keeps Chat visible',
    new URL(adminReader.url()).pathname==='/api/tasks/'+task.id+'/report/'+task.version&&
    new URL(adminReader.url()).search==='?profile=standard'&&
    await adminReader.locator('body[data-report-variant=standard]').count()===1&&
    await page.locator('#chat-surface').isVisible()&&await page.locator('#artifacts').isHidden());
  await adminReader.close();
  check('admin can still read the detailed report',(
    await context.request.get(base.href+'api/tasks/'+task.id+'/report/'+task.version+'?profile=detailed')).ok());
  await page.locator('#chat-input').focus();await page.keyboard.press('Meta+k');
  const search=page.getByRole('dialog',{name:'搜索任务',exact:true});await search.waitFor();
  check('OH task search uses actual persisted cases',await search.innerText().then(text=>text.includes('ETF')&&text.includes('铜')));
  await page.keyboard.press('Escape');check('search restores composer focus',await page.locator('#chat-input').evaluate(el=>el===document.activeElement));
  let frame=await settings();await section(frame,'model');
  const extraction=frame.locator('#model-extraction').locator('..').locator('.choice-trigger');
  await extraction.click();await page.keyboard.press('End');await page.keyboard.press('Enter');
  check('OH choice keyboard updates underlying select',await frame.locator('#model-extraction').inputValue()==='direct');
  await section(frame,'runtime');await frame.locator('#execution-confirm').check();await frame.locator('#execution-confirm').uncheck();
  check('checkbox alone cannot enable online research',(await boot()).offline===true);
  await section(frame,'preferences');
  const preferences=frame.locator('#preferences');
  check('OH general settings begins at the appearance controls with 24px inset',
    await preferences.locator('h2').count()===0&&
    await preferences.getByRole('group',{name:'外观',exact:true}).isVisible()&&
    await preferences.evaluate(el=>getComputedStyle(el).paddingTop==='24px'));
  check('general settings keeps keyboard focus on its appearance label',
    await preferences.locator('#appearance-label').evaluate(el=>el===document.activeElement));
  const settingsDialog=page.locator('.workspace-settings-dialog');
  await frame.locator('[data-theme-set=light]').click();
  await settingsDialog.screenshot({path:path.join(output,'settings-general.png'),animations:'disabled'});
  record.screens.push('settings-general.png');
  await frame.locator('[data-theme-set=dark]').click();
  const priorViewport=page.viewportSize();
  await page.setViewportSize({width:940,height:800});
  for(const scale of [.8,.9,1,1.1,1.25,1.4]){
    await frame.locator('#interface-scale').selectOption(String(scale));
    check('OH six scale option '+scale,await frame.locator('#interface-scale').inputValue()===String(scale));
    await page.waitForFunction(scale=>Number(document.documentElement.dataset.uiScale)===scale,scale);
    const trigger=frame.locator('#interface-scale ~ .choice-trigger');
    await trigger.press('Enter');
    const menu=frame.locator('#interface-scale ~ .choice-menu');
    await menu.waitFor({state:'visible'});
    check('settings content fits and percentages stay on one line at '+scale,await menu.evaluate(list=>{
      const pane=list.closest('.settings-options'),labels=list.querySelectorAll('.choice-label');
      return pane.scrollWidth<=pane.clientWidth+1&&labels.length===6&&[...labels].every(label=>{
        const range=document.createRange();range.selectNodeContents(label);
        return range.getClientRects().length===1;
      });
    }));
    await page.keyboard.press('Escape');
    await menu.waitFor({state:'hidden'});
    check('settings scale fits '+scale,await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  await frame.locator('#interface-scale').selectOption('1');
  await page.setViewportSize(priorViewport);
  check('settings shows five sections and leaves sign-out in the workspace menu',
    JSON.stringify(await frame.locator('.settings-nav a').evaluateAll(links=>links.map(link=>link.hash)))===
      JSON.stringify(['#preferences','#runtime','#model','#data','#storage'])&&
    await frame.locator('#account,#sales-password-form,#claim-legacy-form,[data-workspace-action=logout]').count()===0&&
    await page.locator('#account-menu [data-action=logout]').count()===1);
  const modelRoute='**/api/settings/model';
  let calls=0,release;
  const pending=new Promise(resolve=>{release=resolve});
  await page.route(modelRoute,async route=>{
    calls++;
    await pending;
    await route.fulfill({status:503,json:{error:'验收模拟保存失败'}});
  });
  try {
    await section(frame,'model');
    const form=frame.locator('#model-form');
    const result=form.locator('.form-result');
    const submit=form.locator('button[type=submit]');
    await form.locator('#model-endpoint').fill('https://models.example.test');
    await form.locator('#model-name').fill('offline-acceptance-model');
    await form.locator('#model-key').fill('synthetic-acceptance-key');
    await submit.click();await form.locator('.form-result.is-pending').waitFor();
    check('pending save uses a neutral color',await result.evaluate(el=>getComputedStyle(el).color==='rgb(166, 166, 166)'));
    release();await form.locator('.form-result.notice--error').waitFor();
    const failed=await form.evaluate(async el=>{
      const result=el.querySelector('.form-result');
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      return {pending:result.classList.contains('is-pending'),color:getComputedStyle(result).color,
        inputsCleared:[...el.querySelectorAll('input[type="password"]')].every(input=>!input.value),
        busy:el.getAttribute('aria-busy'),message:result.textContent};
    });
    assert.deepEqual({calls,...failed},{calls:1,pending:false,color:'rgb(212, 122, 135)',inputsCleared:true,busy:'false',
      message:'保存结果未确认：验收模拟保存失败'});
    record.checks.push('failed save uses readable dark error styling and clears attempted inputs');
    await settingsDialog.screenshot({path:path.join(output,'settings-save-error.png'),animations:'disabled'});
    record.screens.push('settings-save-error.png');
    await section(frame,'preferences');
    await frame.locator('[data-theme-set=light]').click();
    await section(frame,'model');
    check('failed save uses the OH error color in light mode',
      await result.evaluate(async el=>{
        await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
        return getComputedStyle(el).color==='rgb(167, 25, 48)';
      }));
  } finally {
    release();
    await page.unroute(modelRoute);
  }
  await frame.locator('.settings-close').click();
  await page.locator('[data-account-menu-toggle]').click();await page.locator('#account-menu [data-action=logout]').click();await page.waitForURL('**/login/index.html');
  await login('sales');frame=await settings();
  check('sales sees general settings without account or administrator forms',
    await frame.locator('#preferences').isVisible()&&
    await frame.locator('#model-form,#data-form,#account,.settings-nav [href="#account"]').count()===0);
  const sales=await boot();check('sales cannot see admin research',sales.role==='sales'&&sales.tasks.length===0);
  const denied=await context.request.post(new URL('/api/settings/model',base).href,{headers:{'X-ResearchHelper-Token':sales.token},data:{model:'offline-forbidden'}});
  check('server denies sales configuration writes',denied.status()===403);
  await frame.locator('.settings-close').click();
  check('sales navigation only offers ResChat',await page.locator('button[data-mode=chat]').isVisible()&&
    await page.locator('button[data-mode=desk]').isHidden());
  const salesTask=await createCase('mechanism');
  const savedPath='/api/tasks/'+salesTask.id+'/report/'+salesTask.delivery.version;
  check('sales response shows the report without internal Desk shortcuts',
    await page.locator('#chat a.artifact-card').getAttribute('href')===savedPath+'?profile=standard'&&
    await page.locator('#chat .chat-links,#chat .message__action--workpaper').count()===0);
  async function readReport(link,expectedPath,expectedSearch=''){
    const opened=page.waitForEvent('popup');
    await link.click();
    const reader=await opened;
    try{
      reader.on('pageerror',error=>record.errors.push(error.message));
      const heading=reader.locator('h1:visible').first();
      await heading.waitFor();
      const url=new URL(reader.url());
      return url.pathname===expectedPath&&url.search===expectedSearch&&(await heading.innerText()).trim().length>0;
    }finally{await reader.close()}
  }
  check('sales report card opens the exact saved standard report',
    await readReport(page.locator('#chat a.artifact-card'),savedPath,'?profile=standard'));
  check('reading a sales report leaves the task in ResChat',await page.evaluate(
    id=>selected.id===id&&!artifactsOpen&&document.querySelector('#artifacts').hidden,salesTask.id));
  await page.locator('[data-account-menu-toggle]').click();
  await page.locator('#account-menu [data-action=library]').click();
  const library=page.locator('#dialog');
  check('sales report library opens its saved standard report directly',
    await readReport(library.locator('a[href="'+savedPath+'"]'),savedPath));
  await library.locator('[data-action=close]').click();
  await page.evaluate(()=>{switchMode('desk');view(2)});
  check('sales direct Desk navigation is ignored',await page.evaluate(()=>!artifactsOpen&&document.querySelector('#artifacts').hidden));
  await page.evaluate(()=>window.ResearchHelperNative.flushWorkspaceDraft());
  const workspace=await (await context.request.get(base.href+'api/bootstrap',{headers:{'X-ResearchHelper-View':'workspace-v2'}})).json();
  const staleDesk=await context.request.post(base.href+'api/workspace-draft',{headers:{'X-ResearchHelper-Token':sales.token},
    data:{account:'sales',expected_revision:workspace.workspace_draft?.revision??0,write_id:'f'.repeat(32),
      state:{activeTaskId:salesTask.id,workspaceMode:'desk',deskStages:{[salesTask.id]:2}}}});
  assert.equal(staleDesk.status(),200,await staleDesk.text());
  await page.reload();await page.locator('[data-workspace-shell][data-initializing=false]').waitFor();
  check('sales old saved Desk preference restores the task in ResChat',await page.evaluate(
    id=>selected?.id===id&&!artifactsOpen&&document.querySelector('#artifacts').hidden,salesTask.id));
  const standard=await context.request.get(base.href+savedPath.slice(1));
  const detailed=await context.request.get(base.href+savedPath.slice(1)+'?profile=detailed');
  const detailedExport=await context.request.post(base.href+'api/export',{headers:{'X-ResearchHelper-Token':sales.token},
    data:{task_id:salesTask.id,version:salesTask.delivery.version,profile:'detailed',format:'html'}});
  const otherReport=await context.request.get(base.href+'api/tasks/'+task.id+'/report/'+task.version);
  check('server restricts sales to own standard reports',
    standard.ok()&&detailed.status()===403&&detailedExport.status()===403&&otherReport.status()===403);
  check('sales recent tasks also exclude bundled research examples',await rail.locator('[data-history]').count()===0);
  await page.locator('[data-account-menu-toggle]').click();
  await page.locator('#account-menu [data-action=library]').click();
  const caseLinks=library.locator('[aria-label="研究案例"] a');
  check('sales library offers six standalone reports and retains the open conversation',
    await caseLinks.count()===6&&await readReport(caseLinks.first(),await caseLinks.first().getAttribute('href'))&&
    await page.locator('#artifacts').isHidden()&&await page.evaluate(id=>selected?.id===id&&!historical,salesTask.id));
  await library.locator('[data-action=close]').click();
  await page.setViewportSize({width:390,height:844});
  await page.locator('.web-control[data-action=tasks]').click();
  const salesRail=await railGeometry();
  check('sales mobile task list fills the rail below the drawer controls '+JSON.stringify(salesRail),
    mobileRail(salesRail));
  await page.keyboard.press('Escape');
  check('no external requests',record.externalRequests===0);check('no browser script errors',record.errors.length===0);
  record.status='passed';
}catch(error){record.error=error.stack;process.exitCode=1}
finally{
  if(browser)await browser.close();record.browserClosed=true;
  await writeFile(path.join(output,'browser-receipt.json'),JSON.stringify(record,null,2));
  console.log(JSON.stringify({status:record.status,checks:record.checks.length,error:record.error}));
}
