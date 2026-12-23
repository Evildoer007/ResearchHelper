// Resolve Playwright once for the offline browser suites, including generated copies.
import {createRequire} from 'node:module';
import {homedir} from 'node:os';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const require = createRequire(import.meta.url);
const roots = [
  dirname(fileURLToPath(import.meta.url)),
  join(homedir(), '.cache/codex-runtimes/codex-primary-runtime/dependencies/node')
];
const browserModule = require.resolve('playwright', {paths: roots});
export const {chromium} = require(browserModule);
