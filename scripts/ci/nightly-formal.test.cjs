const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const workflow = readFileSync(path.join(__dirname, '../../.github/workflows/nightly-formal.yml'), 'utf8')
  .replaceAll('\r\n', '\n');

test('push/PR-triggered with a manual button and no timed run (owner, 2026-12-06)', () => {
  assert.match(workflow, /^on:\n(?:  .*\n)*?  workflow_dispatch:$/m);
  assert.doesNotMatch(workflow, /schedule:/);
});

test('one job only: no alarm job that shows as skipped on PRs, no write access', () => {
  const jobs = workflow.split(/^jobs:$/m)[1];
  assert.deepEqual(jobs.match(/^  [a-z-]+:$/gm), ['  formal:']);
  assert.doesNotMatch(workflow, /^    if:/m);
  assert.doesNotMatch(workflow, /: write/);
});

test('push and pull_request runs watch the same formal and RTL paths', () => {
  const paths = (key) => workflow.match(new RegExp(`^  ${key}:\\n(?:    .*\\n)*?    paths:\\n((?:      - .+\\n)+)`, 'm'))?.[1];
  assert.ok(paths('push'));
  assert.equal(paths('push'), paths('pull_request'));
  for (const p of ['vlsi/r3/formal/**', 'vlsi/r3/rtl/**', 'verify_r3.py']) {
    assert.ok(paths('push').includes(`- '${p}'`), p);
  }
  assert.match(workflow, /^  push:\n    branches: \[phase-r3-fixes\]$/m);
});

test('bounded job, results uploaded even on failure', () => {
  assert.match(workflow, /^  formal:\n(?:    .*\n)*?    timeout-minutes: 240/m);
  assert.match(workflow, /if: \$\{\{ always\(\) && steps\.proof\.outputs\.hit != 'true' \}\}\s*\n\s*uses: actions\/upload-artifact@/);
});

test('the whole matrix runs and the collector judges it', () => {
  assert.match(workflow, /nightly_formal\.py --list \| xargs -P 3 -n 1 bash scripts\/ci\/nightly-formal\.sh formal-out/);
  assert.match(workflow, /python scripts\/ci\/nightly_formal\.py --dir formal-out/);
  assert.match(workflow, /^ +python -m pytest [^#\n]*test_nightly_formal\.py 2>&1 \| tee -a formal-out\/self-test\.log$/m);
});
