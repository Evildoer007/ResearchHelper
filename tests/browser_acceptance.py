"""Run the desktop and file-demo browser checks in isolated Playwright profiles."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
BUNDLED_NODE = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
NODE = BUNDLED_NODE if BUNDLED_NODE.is_file() else Path(shutil.which('node') or 'node')
CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome '


def _owned_groups(marker):
    rows = subprocess.check_output(['/bin/ps', '-axo', 'pid=,pgid=,command='], text=True, timeout=5)
    for row in rows.splitlines():
        fields = row.split(maxsplit=2)
        if len(fields) != 3:
            continue
        pid, group, command = fields
        if (pid == group and command.startswith(CHROME) and '--headless' in command.split()
                and marker in command.split()):
            yield int(group)


def _close_browser(process, marker):
    # Node normally lets Playwright shut down the browser and its detached helpers.
    if process.poll() is None:
        process.terminate()
    try:
        process.communicate(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    # An unresponsive browser can outlive Node. Recheck ownership before each signal.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        groups = set(_owned_groups(marker))
        if not groups:
            return
        for group in groups:
            try:
                os.killpg(group, sig)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if not any(_owned_groups(marker)):
                return
            time.sleep(.25)
    raise RuntimeError('本次验收的无窗口浏览器未能退出')


def run_browser(fixture, environment, *, timeout=240):
    command = [str(NODE), str(fixture)]
    with tempfile.TemporaryDirectory(prefix='researchhelper-browser-') as temp:
        marker = '--researchhelper-acceptance-run=' + Path(temp).name
        env = dict(environment, TMPDIR=temp, RESEARCHHELPER_BROWSER_RUN=marker)
        with subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as process:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                _close_browser(process, marker)
                raise
            return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
