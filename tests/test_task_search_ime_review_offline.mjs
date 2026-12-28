// Read-only UI review fixture. No service, provider, native window or clipboard.
import assert from 'node:assert/strict';
import {chromium} from './browser_runtime.mjs';
import {readFile} from 'node:fs/promises';
const browser=await chromium.launch({channel:'chrome',headless:true});
try {
  const page=await browser.newPage({reducedMotion:'reduce'});
  await page.route('**/*',route=>route.abort());
  const frontend=new URL('../products/app/frontend/',import.meta.url);
  const html=await readFile(new URL('index.html',frontend),'utf8');
  await page.setContent('<button id="origin">Search</button>');
  for(const [,sheet] of html.matchAll(/href="([^"]+\.css)"/g))
    await page.addStyleTag({content:await readFile(new URL(sheet,frontend),'utf8')});
  await page.addScriptTag({content:await readFile(new URL('../products/app/frontend/ui/task-search.js',import.meta.url),'utf8')});
  await page.evaluate(()=>{
    const rows=Array.from({length:48},(_,id)=>({id:String(id),title:'行业研究 '+id+' 收入增长与现金流比较'}));
    window.RHTaskSearch.createTaskSearch({
      entries:query=>rows.filter(row=>row.title.includes(query)),
      select:row=>{window.selected=row.id;return true},canOpen:()=>true,canSelect:()=>true,
      beforeOpen:()=>{},restoreFocus:()=>document.querySelector('#origin').focus()
    });
  });
  for(const key of ['Enter','Escape']) {
    await page.evaluate(()=>window.dispatchEvent(new Event('researchhelper:search-tasks')));
    const result=await page.evaluate(key=>{
      const input=document.querySelector('dialog input');input.value='测';input.focus();
      input.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true,data:'测'}));
      const event=new KeyboardEvent('keydown',{key,isComposing:true,keyCode:229,bubbles:true,cancelable:true});
      input.dispatchEvent(event);
      return {key,prevented:event.defaultPrevented,searchOpen:document.querySelector('dialog').open,inputRetainsFocus:document.activeElement===input,focusText:document.activeElement.textContent};
    },key);
    assert.ok(!result.prevented&&result.searchOpen&&result.inputRetainsFocus);
    await page.locator('dialog input').dispatchEvent('compositionend');
    await page.keyboard.press('Escape');
    await page.locator('dialog').waitFor({state:'hidden'});
  }
  const dialog=page.locator('.task-search-dialog');
  const results=dialog.locator('div');
  for(const [width,height] of [[390,844],[1024,768],[1440,900]]){
    await page.setViewportSize({width,height});
    for(const theme of ['light','dark']){
      await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
      await page.keyboard.press('Control+k');
      const header=dialog.locator('header');
      const top=(await header.boundingBox()).y;
      assert.match(await dialog.evaluate(el=>getComputedStyle(el).backgroundColor),/^rgb\(/,'Search results need an opaque surface');
      await page.keyboard.press('ArrowDown');
      await page.keyboard.press('End');
      assert.equal(await page.evaluate(()=>document.activeElement.dataset.id),'47');
      assert.ok(await results.evaluate(el=>el.scrollTop>0&&el.scrollWidth<=el.clientWidth));
      assert.equal((await header.boundingBox()).y,top);
      await page.keyboard.press('Escape');
      await page.keyboard.press('Control+k');
      assert.equal(await results.evaluate(el=>el.scrollTop),0);
      await dialog.locator('input').fill('行业研究 12');
      await page.keyboard.press('ArrowDown');
      await page.keyboard.press('Enter');
      await dialog.waitFor({state:'hidden'});
      assert.equal(await page.evaluate(()=>window.selected),'12');
    }
  }
  // Native WebKit may suspend its animation clock while the window is covered.
  // Keyboard dismissal and the close button must work even with a paused animation.
  await page.emulateMedia({reducedMotion:'no-preference'});
  await dialog.evaluate(el=>{
    const animate=el.animate.bind(el);
    el.animate=(...args)=>{const animation=animate(...args);animation.pause();return animation};
  });
  for(const method of ['escape','button']){
    await page.locator('#origin').focus();
    await page.keyboard.press('Control+k');
    await dialog.locator('input').fill('行业研究 12');
    if(method==='escape')await page.keyboard.press('Escape');
    else await dialog.getByRole('button',{name:'关闭搜索'}).click();
    await dialog.waitFor({state:'hidden',timeout:900});
    assert(await page.locator('#origin').evaluate(el=>el===document.activeElement));
    assert.equal(await page.evaluate(()=>document.querySelector('dialog[open]')),null);
  }
  console.log('Passed composition, focus, scrolling and selection across 6 theme/viewport combinations');
} finally {await browser.close();}
