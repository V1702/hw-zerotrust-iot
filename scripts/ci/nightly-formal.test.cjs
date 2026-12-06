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

test('shards plus one judge; no job-level if (nothing shows skipped), no write access', () => {
  const jobs = workflow.split(/^jobs:$/m)[1];
  assert.deepEqual(jobs.match(/^  [a-z-]+:$/gm), ['  formal:', '  judge:']);
  assert.doesNotMatch(workflow, /^    if:/m);
  assert.doesNotMatch(workflow, /: write/);
});

test('a crashed shard fails the judge closed instead of skipping it', () => {
  assert.match(workflow, /^  formal:\n(?:    .*\n)*?    continue-on-error: true$/m);
  assert.match(workflow, /^  judge:\n(?:    .*\n)*?    needs: formal$/m);
  assert.match(workflow, /pattern: nightly-formal-shard-\*\n\s+merge-multiple: true/);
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

test('bounded jobs, results uploaded even on failure', () => {
  assert.match(workflow, /^  formal:\n(?:    .*\n)*?    timeout-minutes: 45/m);
  assert.match(workflow, /^  judge:\n(?:    .*\n)*?    timeout-minutes: 15/m);
  const upload = (name) => new RegExp(`if: \\$\\{\\{ always\\(\\) && steps\\.proof\\.outputs\\.hit != 'true' \\}\\}\\n\\s*uses: actions/upload-artifact@v4\\n\\s*with:\\n\\s*name: ${name}\\n`);
  assert.match(workflow, upload('nightly-formal-shard-\\$\\{\\{ matrix\\.shard \\}\\}'));
  assert.match(workflow, upload('nightly-formal'));
});

test('every shard runs its slice of the matrix and the judge collects all of it', () => {
  assert.match(workflow, /nightly-formal\.sh formal-out \$\(python scripts\/ci\/nightly_formal\.py --shard \$\{\{ matrix\.shard \}\}\/\$\{\{ strategy\.job-total \}\}\)/);
  assert.match(workflow, /shard: \[0, 1, 2\]/);
  assert.match(workflow, /python scripts\/ci\/nightly_formal\.py --dir formal-out/);
  assert.match(workflow, /^ +python -m pytest [^#\n]*test_nightly_formal\.py 2>&1 \| tee -a formal-out\/self-test\.log$/m);
});
