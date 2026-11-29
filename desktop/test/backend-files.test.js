'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const config = require('../electron-builder.config.cjs');

const REPO = path.resolve(__dirname, '..', '..');
const TEST_FILE = /(^|\/)(tests?|fixtures)(\/|$)|(^|\/)test_|[._-]test\.|fixture|regressions/i;

test('the installer carries the service code and no test files', async () => {
  const {copyBackend} = await import('../scripts/backend-files.mjs');
  const target = fs.mkdtempSync(path.join(os.tmpdir(), 'zhiye-backend-'));
  try {
    copyBackend(REPO, target);
    const files = fs.readdirSync(target, {recursive: true}).map(name => name.split(path.sep).join('/'));
    for (const kept of ['server/app.py', 'server/schema.sql', 'server/lecture/runs.py', 'server/templates/index.html',
      'tools/ppt-kit/pptkit/classroom.py', 'LICENSE']) {
      assert.ok(files.includes(kept), `${kept} packaged`);
    }
    assert.deepEqual(files.filter(name => TEST_FILE.test(name)), []);
  } finally { fs.rmSync(target, {recursive: true, force: true}); }
});

test('the client itself is packaged without its tests', () => {
  assert.deepEqual(config.files.filter(pattern => !pattern.startsWith('!')), ['src/**/*', 'assets/icon.png', 'package.json']);
});
