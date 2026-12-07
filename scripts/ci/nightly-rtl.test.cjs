const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const workflow = readFileSync(path.join(__dirname, '../../.github/workflows/nightly-rtl.yml'), 'utf8')
  .replaceAll('\r\n', '\n');

test('runs on RTL-only and testbench-only pull request changes', () => {
  const pullRequest = workflow.match(/^  pull_request:\n((?:    .+\n)+)/m)?.[1];
  assert.ok(pullRequest);
  assert.match(pullRequest, /^      - 'vlsi\/rtl\/\*\*'$/m);
  assert.match(pullRequest, /^      - 'vlsi\/tb\/\*\*'$/m);
});

test('runs on every push to phase-r3-fixes, so a merge produces a run on the base', () => {
  const push = workflow.match(/^  push:\n((?:    .+\n)+)/m)?.[1];
  assert.ok(push);
  assert.match(push, /^    branches: \[phase-r3-fixes\]$/m);
});

// GitHub's scheduler never fired here (#23): runs come from pushes, PRs and the manual button (or an external cron).
test('can be dispatched; no schedule line (owner, 2026-12-06)', () => {
  assert.match(workflow, /^on:\n(?:  .*\n)*?  workflow_dispatch:$/m);
  assert.doesNotMatch(workflow, /schedule:/);
});

test('one job only: no alarm job that shows as skipped on PRs, no write access', () => {
  const jobs = workflow.split(/^jobs:$/m)[1];
  assert.deepEqual(jobs.match(/^  [a-z-]+:$/gm), ['  regression:']);
  assert.doesNotMatch(workflow, /^    if:/m);
  assert.doesNotMatch(workflow, /: write/);
  assert.match(jobs, /^  regression:\n(?:    .*\n)*?    timeout-minutes: 20$/m);
});

test('captures a failing self-test in the uploaded log directory', () => {
  assert.match(workflow, /name: Verify workflow\n(?:\s+if: .*\n)?\s+shell: bash\n\s+run: \|\n\s+mkdir -p vlsi\/sim\n\s+node --test scripts\/ci\/nightly-rtl\.test\.cjs 2>&1 \| tee vlsi\/sim\/nightly-rtl-self-test\.log/);
  assert.match(workflow, /path: vlsi\/sim\/\*\.log/);
  assert.match(workflow, /if: \$\{\{ always\(\) && steps\.proof\.outputs\.hit != 'true' \}\}\s*\n\s*uses: actions\/upload-artifact@/);
});
