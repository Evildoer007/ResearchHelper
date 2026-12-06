"""Run the OH UI suite with current Chat, report reader and Desk expectations."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile

from tests.accept_native_workbench_render import RenderRuntime

ROOT = Path(__file__).resolve().parents[1]
NODE = Path('/Users/haoranxu/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')
OH = Path('/Users/haoranxu/Desktop/OptionHelper')


def browser_fixture(output):
    original = ROOT / 'tests/accept_packaged_oh_alignment.mjs'
    text = original.read_text()
    login_theme = "      for(const theme of ['light','dark']){"
    assert text.count(login_theme) == 1
    text = text.replace(login_theme, """
      await page.locator('.login-theme:not([inert])').waitFor();
      const desktopLogin=page.viewportSize();
      for(const width of [1440,1024,390]){
        await page.setViewportSize({width,height:desktopLogin.height});
        check('login theme uses the shared right and top insets at '+width,
          await page.locator('.login-theme').evaluate((picker,width)=>{
            const bounds=picker.getBoundingClientRect();
            const inset=Math.min(24,Math.max(16,width*.02));
            return Math.abs(innerWidth-bounds.right-inset)<.25&&Math.abs(bounds.top-18)<.25;
          },width));
      }
      await page.setViewportSize(desktopLogin);
""" + login_theme)
    startup = "  check('fresh isolated offline Store',initial.offline===true&&initial.tasks.length===0&&Object.keys(initial.history).length===6);"
    assert text.count(startup) == 1
    text = text.replace(startup, startup + """
  check('no redundant research configuration button',await page.locator('[data-action=configure-model]').count()===0);
  const modelSettings=await settings();await section(modelSettings,'model');
  check('model configuration remains in Settings',await modelSettings.locator('#model-form').count()===1);
  await section(modelSettings,'preferences');
  check('the settings content uses the shared scrollbar and zoom control geometry',
    await modelSettings.locator('.optionhelper-scale-row').evaluate(row=>{
      const editor=row.closest('.settings-options');
      return document.documentElement.dataset.ohScrollbarOverlay==='enabled'&&
        Math.abs(row.getBoundingClientRect().height-89)<1&&
        Math.abs(row.getBoundingClientRect().width-editor.clientWidth+48)<1;
    }));
  await modelSettings.locator('.settings-close').click();
""")
    text = text.replace("const scope=page.locator('#task-context [data-action=scope]');",
                        "const accountMenu=page.locator('[data-account-menu-toggle]');\n"
                        "  const scope=page.locator('#account-menu [data-action=scope]');")
    before_rail_reflow = "  const desktopRail=await railGeometry();"
    assert text.count(before_rail_reflow) == 1
    text = text.replace(before_rail_reflow, """
  const liveWidths=()=>page.evaluate(()=>{
    const rail=document.querySelector('#tasks').getBoundingClientRect();
    const composer=document.querySelector('#chat-form').getBoundingClientRect();
    return [rail.width,composer.width,composer.x];
  });
  await page.setViewportSize({width:780,height:630});
  await page.waitForFunction(()=>document.querySelector('[data-workspace-splitter=rail]').getAttribute('aria-valuenow')==='212');
  check('the rail and composer follow the OH narrow desktop geometry',
    JSON.stringify(await liveWidths())===JSON.stringify([212,492,250]));
  await page.setViewportSize({width:1024,height:768});
  await page.waitForFunction(()=>document.querySelector('[data-workspace-splitter=rail]').getAttribute('aria-valuenow')==='260');
  check('widening restores the OH default rail and composer geometry',
    JSON.stringify(await liveWidths())===JSON.stringify([260,688,298]));
  const railSize=page.locator('[data-workspace-splitter="rail"]');
  await railSize.press('Shift+ArrowRight');
  await page.setViewportSize({width:780,height:630});
  await page.waitForFunction(()=>document.querySelector('[data-workspace-splitter=rail]').getAttribute('aria-valuenow')==='212');
  await railSize.click();
  await railSize.press('ArrowRight');
  check('a click or restating the current limit retains the deliberately chosen width',
    await page.evaluate(()=>localStorage.getItem('researchhelper.workspace.rail'))==='300');
  await page.setViewportSize({width:1320,height:860});
  await page.waitForFunction(()=>document.querySelector('[data-workspace-splitter=rail]').getAttribute('aria-valuenow')==='300');
  check('a resized rail regains its chosen width and the composer re-centers',
    JSON.stringify(await liveWidths())===JSON.stringify([300,820,400]));
  await railSize.press('Shift+ArrowLeft');
  await page.setViewportSize({width:1320,height:860});
  await page.reload();
  await page.locator('[data-workspace-shell][data-initializing=false]').waitFor();
  check('a responsive clamp does not overwrite the starting rail preference on reload',
    JSON.stringify(await liveWidths())===JSON.stringify([260,820,380]));
""" + before_rail_reflow)
    first = text.index("  const examples=page.locator('#chat .conversation-examples');")
    last = text.index("  const attach=page.locator", first)
    text = text[:first] + """  const composerInput=page.locator('#chat-input');
  const welcome=page.locator('#chat .conversation-start');
  const starters=welcome.locator('button[data-starter-prompt]');
  check('new research opens with the four research starters',
    JSON.stringify(await starters.locator('strong').allTextContents())===JSON.stringify(['个股研究','ETF对比','行业分析','事件解读']));
  for (const starter of await starters.all()) {
    const prompt=await starter.getAttribute('data-starter-prompt');
    await starter.press('Enter');
    check('starter fills and focuses the unsent question',
      await composerInput.inputValue()===prompt&&await composerInput.evaluate(input=>input===document.activeElement));
  }
  check('choosing a starter does not create a task',(await boot()).tasks.length===0);
  await page.setViewportSize({width:1024,height:560});
  await composerInput.fill('问题\\n标的\\n期间\\n证据\\n方法\\n结论\\n风险');
  await page.waitForFunction(()=>document.querySelector('#chat-input').clientHeight>=100);
  check('welcome keeps its question visible above a tall draft',
    await welcome.locator('h2').evaluate(title=>{
      const position=title.getBoundingClientRect(),stream=title.closest('.message-stream').getBoundingClientRect();
      return position.top>=stream.top&&position.bottom<=document.querySelector('.composer--shared').getBoundingClientRect().top;
    }));
  await page.setViewportSize({width:1320,height:860});
  await composerInput.fill('请验证【研究判断】，列出支持证据、反证和可追踪的失效条件，并注明数据缺口。');
  await page.keyboard.press('Enter');
  await page.locator('#notice').getByText('请填写括号中的研究内容。',{exact:true}).waitFor();
  check('an old unfilled template is selected for editing without creating a task',
    (await boot()).tasks.length===0&&await composerInput.evaluate(el=>el.value.slice(el.selectionStart,el.selectionEnd))==='【研究判断】');
  await composerInput.fill('');
  const guideTrigger=page.getByRole('button',{name:'打开使用说明'});
  await guideTrigger.press('Enter');
  const guide=page.getByRole('dialog',{name:'使用说明'});
  check('research examples live in the existing help',await guide.locator('blockquote[data-example] p').count()===3);
  check('desktop help uses the shared dialog width and close control',
    await guide.evaluate(dialog=>{
      const close=dialog.querySelector('[data-guide-close]'),bounds=close.getBoundingClientRect();
      return Math.abs(dialog.getBoundingClientRect().width-1180)<1&&
        Math.abs(bounds.width-28)<1&&Math.abs(bounds.height-28)<1&&getComputedStyle(close).borderRadius==='50%';
    }));
  await page.keyboard.press('Escape');
  await guide.waitFor({state:'hidden'});
  check('closing the help returns focus to the existing trigger',await guideTrigger.evaluate(el=>el===document.activeElement));
""" + text[last:]
    first = text.index("  const labelText=control=>")
    last = text.index("  const materials=page.locator", first)
    text = text[:first] + """  const reportToggle=page.locator('.workbench-head [data-action=artifacts]');
  await page.mouse.move(0,0);
  const initialAttach=await controlSize(attach);
  const send=page.locator('#chat-form .send-control');
  check('empty Chat exposes only attachment and send in the composer and no delivery drawer',
    initialAttach.width===34&&await page.locator('#chat-form .composer-actions button').count()===2&&
    await send.isDisabled()&&await reportToggle.isHidden()&&await page.locator('#task-context').isHidden());
  check('empty Chat retains the OH red send button and white arrow while disabled',await send.evaluate(button=>{
    const style=getComputedStyle(button),arrow=getComputedStyle(button.querySelector('.send-arrow'));
    return style.backgroundColor==='rgb(200, 16, 46)'&&style.borderTopColor===style.backgroundColor&&
      arrow.stroke==='rgb(255, 255, 255)'&&arrow.opacity==='1';
  }));
  check('empty Chat keeps the greeting and four shortcuts',await welcome.locator('h2').isVisible()&&await starters.count()===4);
  check('the home composer uses OH desktop dimensions, centering and bottom inset',await page.locator('#chat-form').evaluate(form=>{
    const box=form.getBoundingClientRect(),area=form.closest('.work-area').getBoundingClientRect();
    return box.width===820&&box.height===106&&getComputedStyle(form).borderRadius==='24px'&&
      Math.abs(box.left+box.width/2-area.left-area.width/2)<1&&Math.abs(area.bottom-box.bottom-18.45)<1;
  }));
  await attach.hover();
  await page.waitForFunction(()=>document.querySelector('.composer-attach-control').offsetWidth===104);
  check('the OH attachment label expands without moving or resizing its icon',
    await attach.locator('.composer-attach-label').textContent()==='添加文件'&&
    JSON.stringify(await controlSize(attach))===JSON.stringify({...initialAttach,width:104}));
  await page.locator('.composer--shared').screenshot({path:path.join(output,'composer-desktop.png'),animations:'disabled'});
  record.screens.push('composer-desktop.png');
  await page.mouse.move(0,0);
  await composerInput.fill('独立验收草稿');
  await page.locator('#chat-input').focus();
  await page.keyboard.press('Tab');
  await page.waitForFunction(()=>document.querySelector('.composer-attach-control').offsetWidth===104);
  check('the OH attachment expansion also works with keyboard focus',
    await attach.evaluate(el=>el===document.activeElement&&el.getAttribute('aria-label')==='添加文件'));
  await page.keyboard.press('Tab');
  check('Tab proceeds from attachment to send with a draft',await send.evaluate(el=>el===document.activeElement));
  await composerInput.fill('');
  await accountMenu.press('Enter');
  await scope.press('Enter');
  await page.getByRole('dialog',{name:'研究范围与预算'}).waitFor();
  await page.keyboard.press('Escape');
  check('research scope returns focus to the account menu trigger',
    await accountMenu.evaluate(el=>el===document.activeElement));
""" + text[last:]
    old_mobile = """  assert.deepEqual(await controlSize(attach),{width:34,height:34,x:7,y:7});
  check('mobile attachment stays centered without expanding after hover',await attach.locator('.composer-attach-label').isHidden());"""
    assert text.count(old_mobile) == 1
    text = text.replace(old_mobile, """  await page.waitForFunction(()=>document.querySelector('.composer-attach-control').offsetWidth===104);
  check('OH attachment hover fits the narrow composer without shifting its icon',
    JSON.stringify(await controlSize(attach))===JSON.stringify({width:104,height:34,x:7,y:7})&&
    await attach.locator('.composer-attach-label').textContent()==='添加文件');""")
    first = text.index("  await page.locator('.web-control[data-action=artifacts]').click();")
    last = text.index("  await railSeparator.press('Home');", first)
    resize_check = text[first:last]
    text = text[:first] + text[last:]
    completed = "    check(id+' completed process visible',await page.locator('#chat .rh-process').innerText().then(text=>text.includes('研究已完成')));"
    start = "    await mode('chat');await page.locator('#chat .rh-process [data-action=start]').click();"
    assert text.count(start) == 1
    text = text.replace(start, """    await mode('chat');
    const pending=page.locator('#chat .rh-process');
    check(id+' pending state has no inline tool buttons',await pending.getByRole('status').isVisible()&&
      await pending.locator('button,a[href],summary').count()===0);
    check(id+' the saved question uses the same send control without a separate start label',
      await page.getByRole('button',{name:'开始研究',exact:true}).count()===0&&
      await send.getAttribute('aria-label')==='发送研究问题'&&await send.getAttribute('title')==='发送已保存的问题'&&
      await send.getAttribute('data-task-operation')==='start'&&await send.innerText()==='');
    check(id+' the saved question keeps the round arrow geometry',
      await send.evaluate(el=>el.offsetWidth===el.offsetHeight&&getComputedStyle(el.querySelector('svg')).display!=='none'));
    await composerInput.press('Enter');
    check(id+' blank Enter in the text field leaves the pending task untouched',
      await page.evaluate(()=>selected?.status==='待开始'));
    await composerInput.fill('未发送的追问');
    const pendingId=await page.evaluate(()=>selected.id);
    await page.locator('[data-menu-task="'+pendingId+'"]').press('Enter');
    const recoveryItem=page.locator('#rh-task-menu-'+pendingId).getByRole('menuitem',{name:'继续发送',exact:true});
    check(id+' typing shows send without hiding existing-task recovery from the menu',
      await send.getAttribute('aria-label')==='发送研究问题'&&await send.innerText()===''&&
      await recoveryItem.isVisible()&&await recoveryItem.isEnabled());
    await page.keyboard.press('Escape');
    await composerInput.fill('');
    await page.locator('#material-file').setInputFiles({name:'待发材料.txt',mimeType:'text/plain',buffer:Buffer.from('待续问')});
    const queuedFile=page.getByRole('button',{name:'移除材料待发材料.txt'});
    await queuedFile.waitFor();
    await page.waitForFunction(()=>!materialSelectionPending());
    check(id+' unsubmitted attachment leaves send disabled and does not start the original task',
      await send.isDisabled()&&await send.getAttribute('data-task-operation')===null&&
      await page.evaluate(()=>selected.status==='待开始'));
    await queuedFile.click();
    await send.press('Enter');""")
    assert text.count(completed) == 1
    text = text.replace(completed, """
    check(id+' completed Chat shows the frozen report without a second status control',
      await page.locator('#chat .artifact-card').count()===1&&await page.locator('#chat .rh-process').count()===0);
    check(id+' copy is below the reply at the shared desktop size',
      await page.locator('#chat .message--assistant').last().evaluate(message=>{
        const text=message.querySelector('.message__body'), copy=message.querySelector('.message__action');
        return !!text&&!!copy&&copy.getBoundingClientRect().top>=text.getBoundingClientRect().bottom&&
          Math.abs(copy.getBoundingClientRect().width-32)<1;
      }));
    const reportRow=page.locator('#chat .message-artifact');
    await reportRow.hover();
    check(id+' report displays the file and its actions without the copy toolbar',await reportRow.evaluate(el=>{
      const actions=el.closest('.message').querySelector('.message__actions');
      return el.getBoundingClientRect().width<=el.parentElement.getBoundingClientRect().width&&
        el.getBoundingClientRect().height>=44&&getComputedStyle(el).borderWidth==='1px'&&
        el.querySelectorAll('.message-artifact__actions svg').length===(boot.role==='sales'?2:3)&&
        el.querySelector('.message-artifact__heading span').textContent==='HTML'&&
        (!actions||getComputedStyle(actions).opacity==='0');
    }));
""".strip('\n'))
    text = text.replace("actions.position==='absolute'", "actions.position==='static'")
    creation = "  await createCase('mechanism');const task=await createCase('etf');"
    assert text.count(creation) == 1
    text = text.replace(creation, creation + """
  await page.setViewportSize({width:1160,height:820});
  await railSeparator.press('End');
  await mode('desk');
""" + resize_check + """
  await railSeparator.press('Home');
  for(let step=0;step<4;step++)await railSeparator.press('ArrowRight');
  await page.setViewportSize({width:1440,height:900});
  await mode('chat');
  await page.evaluate(()=>{
    const oldStatus=selected.status;
    selected.status='运行中';
    renderChat();
    syncComposerAvailability();
    selected.status=oldStatus;
  });
  check('running Chat exposes only the enabled stop control',await attach.isHidden()&&await send.isEnabled()&&
    await send.getAttribute('aria-label')==='停止研究');
  const liveProcess=page.locator('#chat .rh-process');
  check('running Chat shows one live phase with no process controls',await liveProcess.getByRole('status').isVisible()&&
    await liveProcess.locator('details,summary,button,a[href]').count()===0);
  await page.evaluate(()=>{renderChat();syncComposerAvailability()});
  check('attachment returns when the task is idle',await attach.isVisible()&&await send.isDisabled());
  const activeTaskMenu=page.locator('[data-menu-task="'+task.id+'"]');
  await activeTaskMenu.press('Enter');
  const activeActions=page.locator('#rh-task-menu-'+task.id);
  check('Chat places optional actions in the existing task menu',
    await activeActions.getByRole('menuitem',{name:'更新研究'}).isVisible()&&
    await activeActions.getByRole('menuitem',{name:'导出任务备份'}).isVisible()&&await reportToggle.isVisible());
  const backupReady=page.waitForEvent('download');
  await activeActions.getByRole('menuitem',{name:'导出任务备份'}).click();
  const backup=await backupReady;
  const backupData=JSON.parse(await readFile(await backup.path(),'utf8'));
  check('task menu backup contains the selected task',backupData.tasks[0].id===task.id);
  const drawer=page.locator('#task-context');
  const drawerReport=drawer.locator('#context-report a.artifact-card');
  await reportToggle.click();
  check('Chat drawer shows the selected task report with preview and download',
    await drawerReport.getAttribute('href')==='/api/tasks/'+task.id+'/report/'+task.delivery.version+'?profile=standard'&&
    await drawer.locator('[data-action=download-chat-report]').isVisible()&&await page.locator('#chat-surface').isVisible());
  check('task delivery uses the OH desktop drawer, report card and controls',await drawer.evaluate(panel=>{
    const card=panel.querySelector('.report-list .report-item');
    const actionRow=card.querySelector('.report-item__actions'),style=getComputedStyle(card);
    return panel.getBoundingClientRect().width===332&&style.borderRadius==='10px'&&style.padding==='11px 12px'&&
      card.querySelector('.state-indicator[aria-label]')&&actionRow.getBoundingClientRect().top>card.querySelector('strong').getBoundingClientRect().bottom&&
      [...actionRow.children].length===2&&[...actionRow.children,panel.querySelector('.drawer-close')].every(control=>{
        const box=control.getBoundingClientRect();return box.width===28&&box.height===28;
      });
  }));
  await page.setViewportSize({width:1150,height:820});
  await page.waitForFunction(()=>document.querySelector('#task-context').getAttribute('aria-modal')==='true');
  check('task delivery drawer keeps OH compact width and isolates its background',await drawer.evaluate(panel=>
    panel.getBoundingClientRect().width===380&&document.querySelector('#workspace').inert));
  await page.setViewportSize({width:1440,height:900});
  await page.waitForFunction(()=>!document.querySelector('#workspace').inert);
  const prior=await page.evaluate(()=>tasks.find(row=>row.fixture==='mechanism').id);
  await page.locator('#task-list [data-task="'+prior+'"]').click();
  await page.waitForFunction(id=>selected?.id===id&&!selectingTaskId,prior);
  await drawer.waitFor({state:'hidden'});
  await reportToggle.click();
  check('selecting another task shows only its own report in the drawer',
    await drawerReport.count()===1&&await drawerReport.getAttribute('href')==='/api/tasks/'+prior+'/report/1?profile=standard');
  await drawer.locator('[data-action=close-context]').click();
  await page.locator('#task-list [data-task="'+task.id+'"]').click();
  await page.waitForFunction(id=>selected?.id===id&&!selectingTaskId,task.id);
  const originalTask=JSON.stringify(await page.evaluate(()=>selected));
  await mode('desk');
  check('Desk initially selects working papers',await page.locator('#view-2').getAttribute('aria-selected')==='true');
  const thesis=page.locator('#content [data-desk-thesis]').first();
  const thesisId=await thesis.getAttribute('data-desk-thesis');
  const argument=task.theses.find(item=>item.id===thesisId);
  check('the workpaper shows its registered judgment and limitation',!!argument&&
    (await thesis.locator('.paper-argument-heading').textContent()).includes(argument.title)&&
    (await thesis.locator('.paper-validation').textContent()).includes(argument.limitation));
  const refs=await thesis.locator('[data-source], [data-evidence]').evaluateAll(nodes=>nodes.map(node=>node.dataset.source||node.dataset.evidence));
  check('Desk supports only sources registered to this task',refs.length>0&&refs.every(id=>
    task.evidence.some(item=>item.id===id||item.artifact?.id===id)||
    (task.source_records||[]).some(item=>item.id===id)));
  const method=thesis.locator('[data-calculation]').first();await method.click();
  check('Desk method opens registered inputs',await page.locator('#dialog .calculation-inputs').isVisible());
  await page.keyboard.press('Escape');
  const source=thesis.locator('[data-source], [data-evidence]').first();await source.click();
  check('Desk source opens the registered observation or original',await page.locator('#dialog[open]').innerText().then(text=>
    task.evidence.some(item=>[item.text,item.observation?.label].some(value=>value&&text.includes(value)))));
  await page.keyboard.press('Escape');
  check('viewing working papers never changes research',JSON.stringify(await page.evaluate(()=>selected))===originalTask);
  await mode('chat');
""")
    text = text.replace("      const reportToggle=page.locator('.web-control[data-action=artifacts]');",
                        "      check(width+' '+theme+' ResChat exposes current task delivery',await reportToggle.isVisible());\n"
                        "      await mode('desk');")
    text = text.replace("      if(width===390){\n        const tasksToggle",
                        "      await mode('chat');\n      if(width===390){\n        const tasksToggle", 1)
    history_toggle = "        const tasksToggle=page.locator('.web-control[data-action=tasks]');"
    assert text.count(history_toggle) == 1
    text = text.replace(history_toggle, history_toggle + """
        check(theme+' mobile history uses one centered icon with a 44px target',await tasksToggle.evaluate(el=>{
          const button=el.getBoundingClientRect(),icon=el.querySelector('.task-history-icon--mobile').getBoundingClientRect();
          return button.width>=44&&button.height>=44&&getComputedStyle(el).borderTopWidth==='0px'&&
            Math.abs((button.left+button.right)-(icon.left+icon.right))<=1&&
            Math.abs((button.top+button.bottom)-(icon.top+icon.bottom))<=1;
        }));
""")
    sales_case = "  await library.locator('[data-action=close]').click();\n  await page.setViewportSize({width:390,height:844});"
    assert text.count(sales_case) == 1
    text = text.replace(sales_case, """  await library.locator('[data-action=close]').click();
  const salesTaskMenu=page.locator('[data-menu-task="'+salesTask.id+'"]');
  await salesTaskMenu.press('Enter');
  const salesActions=page.locator('#rh-task-menu-'+salesTask.id);
  await salesActions.getByRole('menuitem',{name:'更新研究'}).click();
  await page.waitForFunction(()=>selected?.version===2&&selected?.delivery?.version===2,null,{timeout:30000});
  await salesTaskMenu.press('Enter');
  await salesActions.getByRole('menuitem',{name:'报告版本'}).click();
  check('sales can open an older standard edition directly from the task menu',
    await readReport(library.getByRole('link',{name:'阅读版本1',exact:true}),savedPath)&&
    await reportToggle.isVisible()&&await page.locator('#chat-surface').isVisible());
  await page.keyboard.press('Escape');
  check('closing version history restores the task menu trigger',
    await salesTaskMenu.evaluate(el=>el===document.activeElement));
  await reportToggle.click();
  check('sales can open the current report from the drawer without opening Desk',
    await drawerReport.getAttribute('href')==='/api/tasks/'+salesTask.id+'/report/2?profile=standard'&&
    await drawer.locator('#context-operations').isHidden()&&await page.locator('#artifacts').isHidden());
  await drawer.getByRole('button',{name:'报告版本',exact:true}).click();
  await library.locator('.report-version-link').first().waitFor();
  check('sales drawer lists versions belonging to the selected task',
    await library.locator('.report-version-link').count()===2&&
    await readReport(library.getByRole('link',{name:'阅读版本1',exact:true}),savedPath));
  await page.keyboard.press('Escape');
  if(await drawer.isVisible())await drawer.locator('[data-action=close-context]').click();
  await page.setViewportSize({width:390,height:844});""")
    citation = "      const rateReading=report.locator('main figure[data-presentation=\"inline\"]');"
    assert text.count(citation) == 1
    text = text.replace(citation, """
      check(width+' '+theme+' client paper has no accordions',await report.locator('details,summary').count()===0);
      check(width+' '+theme+' citation opens independent reader',await report.locator('#report-inspector[open]').isVisible());
      await page.keyboard.press('Escape');
      check(width+' '+theme+' original closes without changing paper',await report.locator('#report-inspector').isHidden()&&await report.locator('#report-records').isHidden());
""" + citation)
    interaction_module = (ROOT / 'tests/accept_workspace_task_interactions.mjs').as_uri()
    text = "import {checkNotebook,checkDeskReportTools,checkTaskRestore,checkDeskFollowup} from " + json.dumps(interaction_module) + ";\n" + text
    anchor = "  let frame=await settings();await section(frame,'model');"
    assert text.count(anchor) == 1
    text = text.replace(anchor, """  await checkDeskReportTools({page,mode,check});
  await checkNotebook({page,mode,check,output,record});
  const archivedChild=await checkDeskFollowup({page,context,base,mode,check});
  await checkTaskRestore({page,context,base,check,archivedChild});
""" + anchor)
    fixture = output / 'client-workspace-browser.mjs'
    text = text.replace("chromium.launch({channel:'chrome',headless:true})",
        "chromium.launch({channel:'chrome',headless:true,args:[process.env.RESEARCHHELPER_BROWSER_RUN]})")
    text = text.replace("const page=await context.newPage();page.on('pageerror'",
        "const page=await context.newPage();page.setDefaultTimeout(15000);page.on('pageerror'")
    fixture.write_text(text)
    return fixture, hashlib.sha256(original.read_bytes()).hexdigest()


def run_browser(fixture, environment, *, timeout=240):
    """Stop the browser owned by this one disposable workspace on timeout."""
    marker = '--researchhelper-acceptance-run=' + fixture.parent.name
    env = dict(environment, RESEARCHHELPER_BROWSER_RUN=marker)
    command = [str(NODE), str(fixture)]
    with subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Playwright can close the detached Chromium group on SIGTERM.
            process.terminate()
            try:
                process.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
            finally:
                # If the Playwright connection itself stalled, limit cleanup
                # to our uniquely marked headless browser group.
                rows = subprocess.check_output(['/bin/ps', '-axo', 'pid=,pgid=,command='], text=True, timeout=5)
                for row in rows.splitlines():
                    pid, group, program = row.strip().split(maxsplit=2)
                    if (pid == group and program.startswith('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome ')
                            and '--headless' in program.split() and marker in program.split()):
                        try:
                            os.killpg(int(pid), signal.SIGKILL)
                        except ProcessLookupError:
                            pass
            raise
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def run():
    output = Path(tempfile.mkdtemp(prefix='client-workspace-', dir=ROOT / 'result/acceptance'))
    record = dict(status='failed', native_window_opened=False, production_store_touched=False,
        system_dialog_presented=False, model_calls=0, real_data_requests=0, installed=False,
        original_tests_modified=False, actual_model_quality_accepted=False)
    runtime = RenderRuntime(output, record, discard_temporary_store=True)
    try:
        references = [OH / 'products/app/frontend/shared' / name for name in
                      ('styles.css', 'refinement.css', 'theme-overrides.css', 'choice-controls.css')]
        references += [OH / 'products/app/frontend/settings' / name for name in
                       ('settings-shell.css', 'general-settings.css')]
        record['oh_reference_hashes'] = {str(file): hashlib.sha256(file.read_bytes()).hexdigest() for file in references}
        fixture, original_hash = browser_fixture(output)
        record['original_browser_suite_sha256'] = original_hash
        base = runtime.start()
        environment = dict(os.environ, RESEARCHHELPER_PACKAGE_URL=base, RESEARCHHELPER_ACCEPTANCE_DIR=str(output))
        completed = run_browser(fixture, environment)
        (output / 'browser.log').write_text(completed.stdout + completed.stderr)
        record['browser'] = json.loads((output / 'browser-receipt.json').read_text())
        assert completed.returncode == 0 and record['browser']['status'] == 'passed', record['browser'].get('error')
        assert hashlib.sha256((ROOT / 'tests/accept_packaged_oh_alignment.mjs').read_bytes()).hexdigest() == original_hash, (
            'ResearchHelper浏览器验收用例在运行期间变化')
        for file, expected in record['oh_reference_hashes'].items():
            path = Path(file)
            assert hashlib.sha256(path.read_bytes()).hexdigest() == expected, (
                f'OptionHelper参考样式{path.name}在验收期间发生变化')
        record['status'] = 'scoped_passed'
    except Exception as error:
        record['error'] = str(error)
    finally:
        try:
            runtime.stop()
        except Exception as error:
            record.update(status='failed', cleanup_error=str(error))
        receipt = output / 'receipt.json'
        receipt.write_text(json.dumps(record, ensure_ascii=False, indent=2))
    print(json.dumps(dict(status=record['status'], checks=len(record.get('browser', {}).get('checks', [])),
        receipt=str(receipt), error=record.get('error')), ensure_ascii=False))
    if record['status'] != 'scoped_passed':
        raise SystemExit(1)


if __name__ == '__main__':
    run()
