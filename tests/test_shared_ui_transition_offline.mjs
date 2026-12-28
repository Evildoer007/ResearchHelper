/* Isolated browser checks. Every HTTP request is fulfilled locally; no app store. */
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
import {pathToFileURL} from 'node:url';
const frontend=path.resolve('products/app/frontend');
const browser=await chromium.launch({channel:'chrome',headless:true});
const fixture={tasks:[],history:{},cases:[],entries:[],intents:[],execution:{mode:'offline'}};
let checks=0;
try{
  for(const failed of [false,true]){
    const context=await browser.newContext({viewport:{width:1200,height:800}});
    const page=await context.newPage();
    const errors=[];page.on('pageerror',error=>errors.push(error.message));
    let release;
    const gate=new Promise(resolve=>{release=resolve});
    await page.route('**/*',async route=>{
      const url=new URL(route.request().url());
      if(url.pathname==='/api/bootstrap'){
        await gate;
        return route.fulfill({status:failed?503:200,contentType:'application/json',body:JSON.stringify(failed?{error:'离线验收模拟连接失败'}:fixture)});
      }
      if(url.pathname.startsWith('/api/'))return route.fulfill({contentType:'application/json',body:'{}'});
      const file=path.resolve(frontend,'.'+(url.pathname==='/'?'/index.html':url.pathname));
      if(!file.startsWith(frontend+path.sep))return route.abort();
      try{
        const body=await readFile(file);
        const contentType={'.js':'text/javascript','.css':'text/css','.html':'text/html','.svg':'image/svg+xml'}[path.extname(file)]||'application/octet-stream';
        return route.fulfill({body,contentType});
      }catch{return route.fulfill({status:404,body:''})}
    });
    await page.goto('http://rh-ui.test/',{waitUntil:'domcontentloaded'});
    assert.equal(await page.locator('[data-workspace-shell]').getAttribute('data-initializing'),'true');
    assert.equal(await page.locator('[data-workspace-shell]').isVisible(),false);
    // Draft recovery must survive bootstrap, including the error path.
    await page.evaluate(()=>{document.querySelector('#chat-input').value='验收保留草稿'});
    release();
    await page.waitForFunction(()=>document.querySelector('[data-workspace-shell]').dataset.initializing==='false');
    assert.equal(await page.locator('[data-workspace-shell]').isVisible(),true);
    assert.equal(await page.locator('#chat-input').inputValue(),'验收保留草稿');
    if(failed)assert.equal(await page.locator('[data-action="reconnect"]').count(),1);
    else assert.equal(await page.locator('.send-button').isDisabled(),false);
    await page.waitForFunction(()=>Boolean(window.ResearchHelperTheme));
    await page.evaluate(()=>{localStorage.setItem('researchhelper.theme','dark');window.dispatchEvent(new Event('focus'))});
    assert.equal(await page.locator('html').getAttribute('data-theme'),'dark');
    assert.equal(await page.locator('.task-history-icon--desktop').isVisible(),true);
    assert.equal(await page.locator('.task-history-icon--mobile').isVisible(),false);
    await page.setViewportSize({width:390,height:844});
    assert.equal(await page.locator('.task-history-icon--desktop').isVisible(),false);
    assert.equal(await page.locator('.task-history-icon--mobile').isVisible(),true);
    assert.deepEqual(errors,[]);
    checks+=10;
    if(!failed){
      await page.setViewportSize({width:1200,height:800});
      await page.setContent('<link rel="stylesheet" href="http://rh-ui.test/ui/styles.css"><link rel="stylesheet" href="http://rh-ui.test/login/login.css"><main class="login-page"><div class="login-theme"><button>主题</button></div><label class="login-check"><input type="checkbox">保持登录</label><div class="login-password"><button class="login-eye">眼睛</button></div></main>');
      const sizes=await page.evaluate(()=>Object.fromEntries(['.login-theme button','.login-eye','.login-check'].map(selector=>{const box=document.querySelector(selector).getBoundingClientRect();return [selector,{width:box.width,height:box.height}]})));
      assert.deepEqual(sizes['.login-theme button'],{width:26,height:20});
      assert.deepEqual(sizes['.login-eye'],{width:34,height:34});
      assert.ok(sizes['.login-check'].height<44);
      checks+=3;
    }
    await context.close();
  }
  // Direct file previews use their bundled fixture, without importing a module.
  for(const available of [true,false]){
    const context=await browser.newContext();
    const page=await context.newPage();
    await page.route('**/*',route=>{
      const url=new URL(route.request().url());
      if(url.protocol!=='file:')return route.abort();
      if(url.pathname.endsWith('/demo-data.js'))return route.fulfill({contentType:'text/javascript',body:'window.RH_DEMO='+JSON.stringify(available?fixture:null)});
      return route.continue();
    });
    await page.goto(pathToFileURL(path.join(frontend,'index.html')).href);
    await page.waitForFunction(()=>document.querySelector('[data-workspace-shell]').dataset.initializing==='false');
    assert.equal(await page.locator('[data-workspace-shell]').isVisible(),true);
    if(available){
      const input=page.locator('#chat-input'),send=page.locator('.send-button');
      for(const text of ['','   ','比较两期利润变化','']){
        await input.fill(text);
        assert.equal(await send.isDisabled(),!text.trim(),'send requires a question');
      }
      checks+=3;

      // Exercise the real Desk render and export handlers without a production task.
      await page.setViewportSize({width:390,height:844});
      await page.evaluate(()=>switchMode('desk'));
      const assistant=page.locator('.assistant-toggle');
      const tabs=page.locator('.views');
      const button=await assistant.boundingBox(),nav=await tabs.boundingBox();
      assert(button&&nav&&button.width>=44&&button.height>=44&&button.y+button.height<=nav.y);
      await assistant.click();
      assert.equal(await page.locator('#assistant-panel').getAttribute('aria-hidden'),'false');
      await page.keyboard.press('Escape');
      assert(await assistant.evaluate(el=>el===document.activeElement));
      checks+=3;
      for(const index of [0,1,2,3]){
        await page.locator('#view-'+index).click();
        await page.locator('#content').focus();
        for(const selector of ['[aria-selected=true]','[aria-controls=content]','[tabindex="0"],button:not([tabindex])']){
          assert.deepEqual(await tabs.locator(selector).evaluateAll(nodes=>nodes.map(node=>node.id)),['view-'+index]);
        }
        assert.equal(await page.locator('#content').getAttribute('aria-labelledby'),'view-'+index);
        checks+=4;
      }
      const download=page.waitForEvent('download');
      await page.evaluate(()=>window.download('研究报告_标准.html','<p>标准报告</p>'));
      await (await download).delete();
      const toast=page.locator('#notice');
      const message=await toast.boundingBox();
      assert(message&&message.y>nav.y+nav.height&&message.y+message.height<=844);
      await page.evaluate(()=>setTask({id:'next',question:'另一项研究',cutoff:'2026-12-01',version:1,
        status:'待开始',questions:[],nodes:[],evidence:[],materials:[],theses:[],gaps:[],calculations:[]}));
      assert(await toast.isHidden());
      assert.equal(await toast.textContent(),'');
      await page.setViewportSize({width:1024,height:768});
      await page.locator('.assistant-region .assistant-toggle').waitFor({timeout:2500});
      assert.equal(await assistant.count(),1);
      checks+=4;

      // WebKit can stop advancing transitions when the window is covered.
      // Read visual and semantic state in the same frame, before any animation ticks.
      const native=await page.evaluate(()=>{
        document.documentElement.dataset.nativeShell='macos';
        const rail=document.querySelector('.mode-switch--rail');
        const launcher=document.querySelector('.assistant-toggle');
        const panel=document.querySelector('#assistant-panel');
        function marker(){
          const style=getComputedStyle(rail,'::before');
          return new DOMMatrixReadOnly(style.transform).m41>0;
        }
        function showsConversation(){
          return [panel,launcher].map(el=>Number(getComputedStyle(el).opacity));
        }
        switchMode('chat');
        const chat=marker();
        switchMode('desk');
        const desk=marker();
        const before=showsConversation();
        launcher.click();
        const expanded=showsConversation();
        document.querySelector('[data-action="assistant-close"]').click();
        const closed=showsConversation();
        return {chat,desk,before,expanded,closed,hidden:panel.inert};
      });
      assert.deepEqual(native,{chat:false,desk:true,before:[0,1],expanded:[1,0],closed:[0,1],hidden:true});
      checks+=6;
    }else assert.equal(await page.locator('[data-action="reconnect"]').count(),1);
    checks+=2;await context.close();
  }
  console.log(JSON.stringify({passed:true,checks,network:'intercepted fixtures only'}));
}finally{await browser.close()}
