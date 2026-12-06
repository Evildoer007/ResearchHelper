"""Independent UI refinement acceptance; existing suites remain unchanged.

Uses an isolated offline Store and the existing App/client regression suite.
No real provider/model calls, clipboard access, or system print dialogs.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from tests.accept_client_workspace import browser_fixture
from tests.accept_native_workbench_render import RenderRuntime

ROOT = Path(__file__).resolve().parents[1]
NODE = Path('/Users/haoranxu/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')

EXTRA_CHECKS = r'''
  await mode('desk');await page.locator('#view-2').click();
  check('Desk has four views',await page.locator('.desk-module-tabs [role=tab]').count()===4);
  check('redundant gap navigation buttons removed',await page.locator('[data-gap-process],[data-gap-calls],[data-gap-material]').count()===0);
  const avatar=page.locator('.assistant-toggle svg[data-bloub]');await avatar.waitFor();
  check('OH Bloub replaces floating brand mark',await page.locator('.assistant-toggle img').count()===0&&await avatar.locator('[data-bloub-body]').getAttribute('d').then(Boolean));
  const frozenTask=JSON.stringify(await page.evaluate(()=>selected));
  await page.locator('.assistant-toggle').click();
  check('the workpaper opens the same task conversation',await page.locator('#assistant-panel').getAttribute('aria-hidden')==='false'&&await page.locator('#chat-input').evaluate(el=>el===document.activeElement));
  await page.locator('[data-action=assistant-close]').click();
  check('assistant closes back to its own focus target',await page.locator('.assistant-toggle').evaluate(el=>el===document.activeElement));
  check('opening the workpaper never mutates research',JSON.stringify(await page.evaluate(()=>selected))===frozenTask);
  await page.screenshot({path:path.join(output,'workpaper-1440.png')});record.screens.push('workpaper-1440.png');
  await page.locator('#view-3').click();
  check('secondary report actions hidden until requested',await page.locator('[data-action=print]').isHidden()&&await page.locator('[data-action=visual-library]').isHidden()&&await page.locator('.report-version-trigger').isVisible());
  check('one compact export button opens the report menu',await page.locator('.report-export-actions button:visible').count()===1&&await page.locator('.report-export-toggle').evaluate(el=>{const box=el.getBoundingClientRect();return box.width<=108&&box.height>=36}));
  const menu=page.locator('[data-work-menu-toggle]');await menu.focus();await page.keyboard.press('ArrowDown');
  const focusedFormat=format=>page.locator('#report-export-menu [data-export-format="'+format+'"]').evaluate(el=>el===document.activeElement);
  check('report menu arrow key reaches HTML',await focusedFormat('html'));
  await page.keyboard.press('ArrowDown');
  check('report menu can focus PDF',await focusedFormat('pdf'));
  await page.keyboard.press('Home');
  check('report menu Home returns to HTML',await focusedFormat('html'));
  await page.keyboard.press('End');
  const reportMenuItems=page.locator('#report-export-menu [role=menuitem]:not(:disabled)');
  check('export menu End reaches CSV',await focusedFormat('csv'));
  check('export menu contains only formats',(await reportMenuItems.allTextContents()).join(',')==='HTML,PDF,Word,Excel,CSV');
  await page.keyboard.press('Escape');
  check('report menu Escape closes and restores focus',await page.locator('#report-export-menu').isHidden()&&await menu.evaluate(el=>el===document.activeElement));
  await page.locator('.report-version-trigger').click();
  await page.locator('#dialog .report-version-option').first().waitFor();
  check('version history opens from the report',await page.locator('#dialog .report-version-option').first().isVisible());
  await page.locator('.report-version-tools > summary').click();
  check('report correction is available for the current version',await page.locator('.report-version-tools [data-action=report-corrections]').isVisible());
  await page.locator('.report-version-tools [data-action=visual-library]').click();
  check('chart schemes open from the report version',await page.locator('#visual-library-frame').isVisible());
  await page.keyboard.press('Escape');
  check('report menu stays closed after using version tools',await page.locator('#report-export-menu').isHidden());
  await page.screenshot({path:path.join(output,'report-1440.png')});record.screens.push('report-1440.png');
  await mode('chat');
'''


def run():
    parent = ROOT / 'result/acceptance/workspace-refinement'
    parent.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix='browser-', dir=parent))
    record = dict(status='failed', native_window_opened=False,
        production_store_touched=False, system_dialog_presented=False,
        model_calls=0, real_data_requests=0, installed=False,
        original_tests_modified=False, actual_model_quality_accepted=False)
    runtime = RenderRuntime(output, record)
    original = ROOT / 'tests/accept_packaged_oh_alignment.mjs'
    original_hash = hashlib.sha256(original.read_bytes()).hexdigest()
    try:
        fixture, source_hash = browser_fixture(output)
        text = fixture.read_text()
        anchor = "  await page.locator('#chat-input').fill('刷新后保留的未发送研究问题');"
        assert text.count(anchor) == 1
        text = text.replace(anchor, EXTRA_CHECKS + anchor)
        fixture.write_text(text)
        record['original_browser_suite_sha256'] = source_hash
        base = runtime.start()
        environment = dict(os.environ, RESEARCHHELPER_PACKAGE_URL=base,
            RESEARCHHELPER_ACCEPTANCE_DIR=str(output))
        completed = subprocess.run([str(NODE), str(fixture)], cwd=ROOT,
            env=environment, capture_output=True, text=True, timeout=240)
        (output/'browser.log').write_text(completed.stdout+completed.stderr)
        record['browser'] = json.loads((output/'browser-receipt.json').read_text())
        assert completed.returncode == 0 and record['browser']['status'] == 'passed', record['browser'].get('error')
        assert hashlib.sha256(original.read_bytes()).hexdigest() == original_hash
        record['status'] = 'scoped_passed'
    except Exception as error:
        record['error'] = str(error)
    finally:
        try:
            runtime.stop()
        except Exception as error:
            record.update(status='failed', cleanup_error=str(error))
        receipt = output/'receipt.json'
        receipt.write_text(json.dumps(record, ensure_ascii=False, indent=2))
    print(json.dumps(dict(status=record['status'], checks=len(record.get('browser',{}).get('checks',[])),
        receipt=str(receipt), error=record.get('error')), ensure_ascii=False))
    if record['status'] != 'scoped_passed':
        raise SystemExit(1)


if __name__ == '__main__':
    run()
