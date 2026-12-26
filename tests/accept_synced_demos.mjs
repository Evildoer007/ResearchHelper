/* Exercise the two real retained file demos in fresh, offline browser contexts.
   No build, foreground window, production service, clipboard or system print. */
import {chromium} from './browser_runtime.mjs';
import {mkdtemp, readFile, writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';
const root = process.cwd();
const version = (await readFile(path.join(root, 'VERSION'), 'utf8')).trim();
const destinations = [path.join(root, 'demo'), path.join(process.env.HOME, 'Desktop/demo/ResearchHelper demo')];
const output = await mkdtemp(path.join(root, 'result/acceptance/synced-demos-'));
const record = {status: 'failed', destinations, checks: [], screens: [], errors: [], externalRequests: [],
  headless: true, productionStoreTouched: false, systemClipboardTouched: false, systemPrintOpened: false,
  modelCalls: 0, realDataRequests: 0};
const hash = value => createHash('sha256').update(value).digest('hex');
const check = (name, value) => {assert.equal(value, true, name); record.checks.push(name)};

// Exercise the actual gallery controls. SVG text boxes include line leading,
// so compare the measured glyphs rather than the full line rectangles.
async function inspectGallery(page, index) {
  for (const [width, column] of [[1440, false], [390, false], [1024, true]]) {
    await page.setViewportSize({width, height: width === 390 ? 844 : 900});
    const result = await page.evaluate(async halfPage => {
      const box = document.querySelector('#active-chart');
      if (halfPage) box.style.cssText = 'width:325px;height:170px;min-height:0';
      await document.fonts.ready;
      const chart = echarts.getInstanceByDom(box);
      chart.resize();
      const canvas = document.createElement('canvas').getContext('2d');
      const rendered = [], issues = [];
      for (const group of document.querySelectorAll('#families [data-group]')) {
        group.click();
        for (const button of document.querySelectorAll('#cards [data-scheme]')) {
          button.click();
          await new Promise(resolve => requestAnimationFrame(resolve));
          chart.getZr().flush();
          const id = button.dataset.scheme;
          const rect = box.getBoundingClientRect();
          rendered.push(id);
          if (!box.querySelector('svg path') || document.documentElement.scrollWidth > innerWidth)
            issues.push({id, reason:'missing plot or horizontal overflow'});
          const labels = [];
          for (const node of box.querySelectorAll('svg text')) {
            const text = node.textContent.trim(), style = getComputedStyle(node);
            if (!text || Number(style.opacity) === 0) continue;
            const {left, right, top, bottom, height} = node.getBoundingClientRect();
            canvas.font = style.font;
            const glyph = canvas.measureText(text);
            const leading = (height - glyph.actualBoundingBoxAscent - glyph.actualBoundingBoxDescent) / 2;
            const y1 = top + leading, y2 = bottom - leading;
            if (left < rect.left-1 || right > rect.right+1 || y1 < rect.top-2 || y2 > rect.bottom+2)
              issues.push({id, text, reason:'clipped label'});
            for (const prev of labels) {
              const overlapX = Math.min(right,prev.right) - Math.max(left,prev.left);
              const overlapY = Math.min(y2,prev.y2) - Math.max(y1,prev.y1);
              if (overlapX > 1.8 && overlapY > 1.8)
                issues.push({id, text, previous:prev.text, reason:'overlapping labels'});
            }
            labels.push({text, left, right, y1, y2});
          }
        }
      }
      return {rendered:rendered.sort(), expected:RHVisuals.catalogue.schemes.map(s=>s.id).sort(), issues};
    }, column);
    const description = index + ' gallery at ' + (column ? '325px report column' : width + 'px');
    assert.deepEqual(result.rendered, result.expected, description);
    assert.deepEqual(result.issues, [], description + ' ' + JSON.stringify(result.issues.slice(0,3)));
    check(description + ' renders every scheme without clipping or label overlap', result.rendered.length > 0);
  }
}

let browser;
try {
  const args = ['--disable-gpu'];
  if (process.env.RESEARCHHELPER_BROWSER_RUN) args.push(process.env.RESEARCHHELPER_BROWSER_RUN);
  browser = await chromium.launch({channel: 'chrome', headless: true, args});
  for (let index = 0; index < destinations.length; index++) {
    const destination = destinations[index];
    const manifestBytes = await readFile(path.join(destination, 'manifest.json'));
    const manifest = JSON.parse(manifestBytes);
    check(index + ' release and runtime share the project version',
      manifest.version === version && manifest.runtime.version === version &&
      (await readFile(path.join(destination, 'researchhelper/VERSION'), 'utf8')).trim() === version);
    check(index + ' release alias matches', hash(manifestBytes) === hash(await readFile(path.join(destination, 'researchhelper-release.json'))));
    for (const [file, expected] of Object.entries(manifest.files))
      assert.equal(hash(await readFile(path.join(destination, file))), expected, index + ' ' + file);
    check(index + ' full release inventory matches', true);
    const entry = pathToFileURL(path.join(destination, 'index.html')).href;
    const animated = await browser.newContext({
      viewport: index === 0 ? {width: 1440, height: 900} : {width: 390, height: 844},
      reducedMotion: 'no-preference',
    });
    try {
      await animated.route('**/*', route => {
        if (/^(file|data):/.test(route.request().url())) return route.continue();
        record.externalRequests.push(route.request().url());
        return route.abort();
      });
      const startup = await animated.newPage();
      startup.on('pageerror', error => record.errors.push(index + ' startup ' + error.message));
      await startup.addInitScript(() => {
        window.demoStartupAnimations = [];
        document.addEventListener('animationstart', event => {
          if (event.target.closest('[data-demo-startup]')) {
            window.demoStartupAnimations.push(event.animationName);
          }
        }, true);
      });
      await startup.goto(entry);
      await startup.waitForURL('**/public/index.html');
      await startup.waitForFunction(() => window.demoStartupAnimations.includes('login-reference-word'));
      const overlay = startup.locator('[data-demo-startup]');
      await overlay.waitFor({state: 'detached'});
      const names = await startup.evaluate(() => window.demoStartupAnimations);
      check(index + ' standalone startup plays the shared wordmark and exits',
        ['login-reference-disc', 'login-reference-word', 'login-splash-out'].every(name => names.includes(name)));
      const workspace = startup.locator('[data-workspace-shell][data-initializing=false]');
      await workspace.waitFor({state: 'visible'});
      await startup.addInitScript(() => document.addEventListener('DOMContentLoaded', () => {
        const style = document.createElement('style');
        style.textContent = '[data-workspace-shell]{animation-play-state:paused!important}';
        document.head.append(style);
      }, {once: true}));
      await startup.reload({waitUntil: 'commit'});
      await overlay.waitFor({state: 'visible'});
      await startup.keyboard.press('Escape');
      await overlay.waitFor({state: 'detached'});
      await workspace.waitFor({state: 'visible'});
      check(index + ' keyboard dismissal returns control to the workspace',
        await workspace.getAttribute('inert') === null);
      check(index + ' a paused workspace timeline never hides the interface', await workspace.evaluate(shell => {
        const style = getComputedStyle(shell);
        return style.opacity === '1' && style.visibility === 'visible' && style.animationName === 'none' &&
          getComputedStyle(document.body, '::before').display === 'none';
      }));
    } finally {
      await animated.close();
    }

    const context = await browser.newContext({viewport: {width: 1440, height: 900}, reducedMotion: 'reduce'});
    await context.route('**/*', route => {
      if (route.request().url().startsWith('file:') || route.request().url().startsWith('data:')) return route.continue();
      record.externalRequests.push(route.request().url());
      return route.abort();
    });
    const page = await context.newPage();
    page.on('pageerror', error => record.errors.push(index + ' ' + error.message));
    await page.addInitScript(() => {
      if (window !== window.top) return;
      let ready = null;
      window.addEventListener('message', event => {
        if (!window.holdSettingsReady || !event.isTrusted || event.data?.type !== 'researchhelper.settings-ready') return;
        event.stopImmediatePropagation();
        ready = event;
        window.settingsReadyHeld = true;
      }, true);
      window.releaseSettingsReady = () => {
        window.holdSettingsReady = false;
        if (!ready) return;
        const {data, origin, source} = ready;
        ready = null;
        window.dispatchEvent(new MessageEvent('message', {data, origin, source}));
      };
    });
    await page.goto(entry);
    await page.waitForFunction(expected => window.RH_DEMO?.version === expected, version);
    check(index + ' reduced motion skips the startup overlay', await page.locator('[data-demo-startup]').count() === 0);
    await page.locator('[data-workspace-shell][data-initializing=false]').waitFor();
    check(index + ' generated entry opens local workspace', page.url() === pathToFileURL(path.join(destination, 'public/index.html')).href);
    check(index + ' examples are absent from the recent tasks sidebar', await page.locator('.task-rail [data-history]').count() === 0);
    const selectMode = async mode => page.locator('[data-mode-switch] [data-mode=' + mode + ']').click();
    await selectMode('desk');
    for (let view = 0; view < 4; view++) {
      await page.locator('#view-' + view).click();
      check(index + ' empty view ' + view + ' opens', await page.locator('#view-' + view).getAttribute('aria-selected') === 'true');
    }
    await selectMode('chat');
    await page.locator('#chat-input').fill('离线草稿恢复检查');
    await page.reload();
    await page.locator('[data-workspace-shell][data-initializing=false]').waitFor();
    check(index + ' draft survives refresh', await page.locator('#chat-input').inputValue() === '离线草稿恢复检查');
    await page.locator('#chat-input').fill('');
    const openMenu = async () => {
      if (await page.locator('[data-account-menu-toggle]').isHidden()) await page.locator('.web-control[data-action=tasks]').click();
      await page.locator('[data-account-menu-toggle]').click();
    };
    await openMenu();
    await page.locator('#account-menu [data-action=knowledge]').click();
    const methods=page.locator('#dialog .research-library');
    await methods.getByText('全部登记方法', {exact:true}).click();
    check(index + ' all research method groups are available',
      (await methods.getByRole('heading',{level:3}).allTextContents()).join(',')==='个股,ETF,指数,事件,行业,宏观,跨市场'
      && await methods.locator('[data-library-item]').count()===27
      && await methods.getByText('银行息差与信用成本',{exact:true}).count()===1
      && await methods.getByText('半导体库存与产能利用',{exact:true}).count()===1);
    await methods.getByText('财务质量',{exact:true}).click();
    const method=methods.locator('[data-library-item][open]');
    check(index + ' a method includes verifiable source and applicability',await method.locator('a[href^="https://"]').count()>0
      &&(await method.innerText()).includes('反例与限制'));
    await methods.getByRole('button',{name:'知识条目'}).click();
    check(index + ' released knowledge items are read-only and indexed',await methods.locator('[data-knowledge]').count()>0);
    const mortgage = methods.locator('[data-knowledge=rh_k_mortgage_repricing]');
    await mortgage.locator('summary').click();
    check(index + ' the mortgage entry distinguishes an applicable date and the source date',
      (await mortgage.innerText()).includes('2024-11-01') && (await mortgage.innerText()).includes('首发时间未经核对') &&
      await mortgage.locator('a[href^="https://www.shanghai.gov.cn/"]').count() === 1);
    await methods.getByRole('button',{name:'报告模板'}).click();
    check(index + ' standard and detailed presentations are both discoverable',
      await methods.getByText('对客标准报告',{exact:true}).isVisible()&&await methods.getByText('内部详细报告',{exact:true}).isVisible());
    await page.keyboard.press('Escape');
    await openMenu();
    await page.evaluate(() => { window.holdSettingsReady = true; });
    await page.locator('#account-menu [data-action=settings]').click();
    await page.waitForFunction(() => window.settingsReadyHeld === true);
    const provisionalClose = page.locator('.workspace-settings-dialog__close');
    await page.keyboard.press('Tab');
    check(index + ' Tab stays in loading settings', await provisionalClose.evaluate(element => element === document.activeElement));
    await page.evaluate(() => { document.activeElement.blur(); window.releaseSettingsReady(); });
    const settings = page.frameLocator('.workspace-settings-dialog iframe');
    await settings.locator('#preferences:not([hidden])').waitFor();
    const settingsClose = settings.locator('.settings-close:focus');
    await settingsClose.waitFor();
    check(index + ' focus enters the file settings frame', await settingsClose.isVisible());
    check(index + ' file settings excludes credentials', await settings.locator('#model-form,#data-form,#execution-form').count() === 0);
    await settings.locator('.settings-nav a[href="#storage"]').click();
    await settings.locator('[data-workspace-action=cases]').click();
    await page.locator('#dialog[open]').waitFor();
    check(index + ' all eight entry fixtures available', await page.locator('[data-case]').count() === 8);
    await page.locator('[data-case=mechanism]').click();
    await page.locator('#dialog').waitFor({state: 'hidden'});
    const chatReport=page.locator('#chat .artifact-card');
    const preview=page.frameLocator('.chat-report-preview');
    await chatReport.press('Enter');
    const previewTitle=await preview.locator('h1').innerText();
    check(index + ' offline chat previews the saved standard report without entering Desk',
      previewTitle.length>0&&await page.locator('#chat-surface').isVisible()&&await page.locator('#artifacts').isHidden());
    check(index + ' demo preview cannot access the workspace origin',
      await page.locator('.chat-report-preview').evaluate(frame=>frame.contentDocument===null));
    await page.keyboard.press('Escape');
    await page.locator('#dialog').waitFor({state:'hidden'});
    check(index + ' leaving the preview returns focus to the report card',
      await chatReport.evaluate(element=>element===document.activeElement));
    await selectMode('desk');
    for (let view = 0; view < 4; view++) {
      await page.locator('#view-' + view).click();
      check(index + ' populated view ' + view + ' opens', await page.locator('#view-' + view).getAttribute('aria-selected') === 'true');
    }
    await page.locator('#view-3').click();
    const report = page.frameLocator('#report-frame');
    await report.locator('body').waitFor();
    check(index + ' both readers show the same saved report', await report.locator('h1').innerText()===previewTitle);
    check(index + ' frozen complete report available', (await report.locator('body').innerText()).length > 300);
    check(index + ' Desk uses the shared assistant control',
      await page.locator('.assistant-toggle svg[data-bloub]').count() === 1 && await page.locator('.assistant-toggle img').count() === 0);
    check(index + ' Desk avoids duplicate gap navigation', await page.locator('[data-gap-process],[data-gap-calls],[data-gap-material]').count() === 0);
    const names = [];
    for (const [profile, label] of [['standard', '标准报告'], ['detailed', '详细报告']]) {
      await page.locator('[data-report-profile=' + profile + ']').click();
      await page.waitForFunction(() => reportReader.isReady(document.querySelector('#report-frame')));
      const heading = (await report.locator('main h1').innerText()).trim();
      const menu = page.locator('#report-export-menu');
      const toggle = page.locator('.report-export-toggle');
      await toggle.click();
      check(index + ' export menu opens offline', await menu.isVisible());
      await page.keyboard.press('Escape');
      check(index + ' export menu closes offline', await menu.isHidden());
      const waiting = page.waitForEvent('download');
      await toggle.click();
      await menu.locator('[data-export-format=html]').click();
      const file = await waiting;
      const name = file.suggestedFilename();
      const raw = await readFile(await file.path(), 'utf8');
      const expected = await page.evaluate(({heading, profile, label}) => ({
        name: RHArtifactExport.reportFilename(heading, selected.delivery.version, label),
        contents: profile === 'detailed' ? selected.report_detailed_html : selected.report_html,
      }), {heading, profile, label});
      check(index + ' export identifies the selected edition ' + profile, name === expected.name);
      check(index + ' export matches the frozen edition ' + profile, raw === expected.contents);
      names.push(name);
    }
    check(index + ' both reports can be saved separately', new Set(names).size === 2);
    await page.locator('[data-report-profile=standard]').click();
    check(index + ' offline task remains synthetic', await page.evaluate(() => JSON.parse(localStorage.getItem('researchhelper-demo-draft-v2')).tasks.some(task => task.fixture === 'mechanism' && task.synthetic === true)));
    await page.locator('.report-version-trigger').click();
    check(index + ' the first version has no review entry', await page.locator('[data-report-review]').count() === 0);
    await page.locator('.report-version-tools > summary').click();
    await page.getByRole('button',{name:'图表方案',exact:true}).click();
    const gallery=page.frameLocator('#visual-library-frame');
    await gallery.locator('#active-chart svg').waitFor();
    const imageDownload=page.waitForEvent('download');
    await gallery.getByRole('button',{name:'导出图片'}).click();
    const png=await imageDownload;
    const image=await readFile(await png.path());
    check(index + ' gallery preview downloads a real high-resolution PNG',
      png.suggestedFilename().endsWith('.png') && image.subarray(0,8).toString('hex')==='89504e470d0a1a0a'
      && image.readUInt32BE(16)>900 && image.readUInt32BE(20)>500);
    await gallery.locator('#export-image:not([disabled])').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('#dialog').waitFor({state:'hidden'});
    for (const viewport of [{width: 1440, height: 900}, {width: 1024, height: 768}, {width: 390, height: 844}]) {
      await page.setViewportSize(viewport);
      for (const theme of ['light', 'dark']) {
        await page.evaluate(theme => {document.documentElement.dataset.theme = theme; document.documentElement.classList.toggle('dark', theme === 'dark')}, theme);
        await page.locator('#view-0').click();
        check(index + ' no horizontal overflow ' + viewport.width + ' ' + theme, await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        for (let view = 0; view < 4; view++) {
          const bounds = await page.locator('#view-' + view).boundingBox();
          check(index + ' visible view ' + view + ' ' + viewport.width + ' ' + theme, !!bounds && bounds.x >= 0 && bounds.x + bounds.width <= viewport.width && bounds.y >= 0 && bounds.y + bounds.height <= viewport.height);
        }
        const filename = index + '-desk-' + viewport.width + '-' + theme + '.png';
        await page.screenshot({path: path.join(output, filename), animations: 'disabled'});
        record.screens.push(filename);
      }
    }
    await page.setViewportSize({width: 1440, height: 900});
    await openMenu();
    await page.locator('#account-menu [data-action=library]').click();
    check(index + ' six complete historical reports retained', await page.locator('#dialog [aria-label="研究案例"] [data-history]').count() === 6);
    const showcases = await page.locator('#dialog [aria-label="报告案例"] a[href]').evaluateAll(links => links.map(link => link.href));
    check(index + ' report library includes three finished examples', new Set(showcases).size === 3);
    for (const url of showcases) {
      const example = await context.newPage();
      try {
        await example.goto(url);
        check(index + ' an example reads offline', await example.locator('h1').isVisible() && (await example.locator('main').innerText()).length > 300);
      } finally {
        await example.close();
      }
    }
    await page.locator('#dialog [data-history=semi]').click();
    await page.locator('#view-3').click();
    const history = page.frameLocator('#report-frame');
    await history.locator('h1').filter({hasText: 'AI产业趋势与估值'}).first().waitFor();
    const historyScreen = index + '-history-paper-1440.png';
    await page.screenshot({path: path.join(output, historyScreen), animations: 'disabled'});
    record.screens.push(historyScreen);
    const readOriginal = async report => {
      check(index + ' client paper has no accordion', await report.locator('details,summary').count() === 0);
      await report.locator('a[href="#history-source"]').first().click();
      await report.locator('#report-inspector[open] .archived-content').waitFor();
      return (await report.locator('#report-inspector .archived-content').innerText()).length;
    };
    check(index + ' full historical report reads offline', await readOriginal(history) > 1500);
    await page.keyboard.press('Escape');
    for (const key of ['ipo', 'broker', 'consumer', 'medicine', 'internet']) {
      await openMenu();
      await page.locator('#account-menu [data-action=library]').click();
      await page.locator('#dialog [data-history=' + key + ']').click();
      await page.locator('#view-3').click();
      const original = page.frameLocator('#report-frame');
      await original.locator('meta[name=rh-source-key][content=' + key + ']').waitFor({state: 'attached'});
      check(index + ' complete original report available ' + key,
        await readOriginal(original) > 1000);
      await page.keyboard.press('Escape');
    }
    await page.locator('#backup-file').setInputFiles({name: 'legacy.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify({question: '旧任务仅归档', status: '已完成', reviewed: true}))});
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('researchhelper-demo-draft-v2')).tasks.some(task => task.question === '旧任务仅归档'));
    check(index + ' old success does not become newly verified', await page.evaluate(() => {
      const task=JSON.parse(localStorage.getItem('researchhelper-demo-draft-v2')).tasks.find(row => row.question === '旧任务仅归档');
      return task.status==='待开始' && task.evidence.length===0 && task.parent==='legacy-import'
        && JSON.parse(task.legacy_backup_text).reviewed===true;
    }));
    await page.reload();
    const archiveFiles=page.locator('[data-action="archive-files"]:visible');
    await archiveFiles.waitFor();
    check(index + ' imported archive survives reload', await page.locator('#task-title').innerText() === '旧任务仅归档');
    check(index + ' imported archive shows just one file entry',await page.locator('[data-action="backup"]:visible').count()===0);
    await archiveFiles.press('Enter');
    const backupDownload=page.waitForEvent('download');
    await page.getByRole('button',{name:'下载完整备份'}).press('Enter');
    const backup=JSON.parse(await readFile(await (await backupDownload).path(),'utf8'));
    check(index + ' detailed archive still downloads the original backup',backup.question==='旧任务仅归档'&&backup.reviewed===true);
    await page.keyboard.press('Escape');
    check(index + ' closing details returns focus to the only archive entry',await archiveFiles.evaluate(el=>el===document.activeElement));
    await page.goto(pathToFileURL(path.join(destination,'public/visual-library.html')).href);
    await page.locator('#active-chart svg').waitFor();
    const standaloneDownload=page.waitForEvent('download');
    await page.getByRole('button',{name:'导出图片'}).click();
    const standalone=await standaloneDownload;
    const standaloneImage=await readFile(await standalone.path());
    check(index + ' standalone offline gallery exports PNG bytes',
      standalone.suggestedFilename().endsWith('.png')&&standaloneImage.subarray(0,8).toString('hex')==='89504e470d0a1a0a');
    await inspectGallery(page,index);
    await context.close();
  }
  check('no script errors', record.errors.length === 0);
  check('no external requests', record.externalRequests.length === 0);
  record.status = 'passed';
} catch (error) {
  record.error = error.stack;
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
  record.browserClosed = true;
  await writeFile(path.join(output, 'receipt.json'), JSON.stringify(record, null, 2));
  console.log(JSON.stringify({status: record.status, checks: record.checks.length, receipt: path.join(output, 'receipt.json'), error: record.error}));
}
