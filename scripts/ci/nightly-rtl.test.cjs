const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const title = '[C-02] Nightly RTL regression failed';
const marker = '<!-- nightly-rtl-failure -->';
const workflow = readFileSync(path.join(__dirname, '../../.github/workflows/nightly-rtl.yml'), 'utf8')
  .replaceAll('\r\n', '\n');

async function report(openIssues) {
  const notify = require('./nightly-rtl-issue.cjs');
  const calls = [];
  const actions = {
    paginate: async (method, options) => {
      assert.equal(method, actions.rest.issues.listForRepo);
      assert.equal(options.state, 'open');
      assert.equal(options.creator, 'github-actions[bot]'); // only the workflow bot's incidents are reused
      return openIssues;
    },
    rest: {
      issues: {
        listForRepo: () => {},
        create: async (options) => calls.push(['create', options]),
        update: async (options) => calls.push(['update', options]),
        createComment: async (options) => calls.push(['comment', options]),
      },
    },
  };
  await notify(actions, {
    repo: { owner: 'owner', repo: 'repo' },
    serverUrl: 'https://github.example.com',
    runId: 123,
    sha: 'abc123',
  });
  return calls;
}

test('creates a failure issue with a run link when no incident is open', async () => {
  const calls = await report([]);
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], 'create');
  assert.equal(calls[0][1].title, title);
  assert.ok(calls[0][1].body.includes(marker));
  assert.ok(calls[0][1].body.includes('https://github.example.com/owner/repo/actions/runs/123'));
});

test('comments on the existing incident and leaves other issues and PRs alone', async () => {
  const calls = await report([
    { number: 22, title: 'Unrelated incident', body: marker },
    { number: 23, title, body: 'Planning issue' },
    { number: 98, title, body: marker, pull_request: {} },
    { number: 99, title, body: marker },
  ]);
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], 'comment');
  assert.equal(calls[0][1].issue_number, 99);
  assert.ok(calls[0][1].body.includes('https://github.example.com/owner/repo/actions/runs/123'));
  assert.ok(calls[0][1].body.includes('abc123'));
});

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

// Evaluate the reporter's `if` rather than match its text.
function opensIncident(event, result) {
  const expression = workflow.match(/^  report-failure:\n(?:    .*\n)*?    if: \$\{\{ (.+) \}\}$/m)?.[1];
  assert.ok(expression);
  return Function('always', 'github', 'needs', `return ${expression};`)(
    () => true, { event_name: event }, { regression: { result } });
}

test('opens the incident for a failed scheduled regression', () => {
  assert.equal(opensIncident('schedule', 'failure'), true);
});

test('opens the incident for a cancelled (or timed out) scheduled regression', () => {
  assert.equal(opensIncident('schedule', 'cancelled'), true);
});

// GitHub's scheduler did not fire for this repo; an external cron dispatches the nightly instead.
test('can be dispatched and treats a dispatched failure like a scheduled one', () => {
  assert.match(workflow, /^on:\n(?:  .*\n)*?  workflow_dispatch:$/m);
  assert.equal(opensIncident('workflow_dispatch', 'failure'), true);
  assert.equal(opensIncident('workflow_dispatch', 'cancelled'), true);
  assert.equal(opensIncident('workflow_dispatch', 'success'), false);
});

test('queues a dispatched nightly with scheduled runs, not with pushes', () => {
  const expression = workflow.match(/^  group: nightly-rtl-\$\{\{ (.+) \}\}$/m)?.[1];
  assert.ok(expression);
  const group = (event) => Function('github', `return ${expression};`)(
    { event_name: event, ref: 'refs/heads/phase-r3-fixes' });
  assert.equal(group('schedule'), 'schedule');
  assert.equal(group('workflow_dispatch'), 'schedule');
  assert.equal(group('push'), 'refs/heads/phase-r3-fixes');
});

test('stays quiet for skipped or successful runs and for other events', () => {
  assert.equal(opensIncident('schedule', 'skipped'), false);
  assert.equal(opensIncident('schedule', 'success'), false);
  assert.equal(opensIncident('pull_request', 'failure'), false);
  assert.equal(opensIncident('push', 'cancelled'), false);
});

test('bounds both jobs with a timeout and pins github-script to a commit', () => {
  const jobs = workflow.split(/^jobs:$/m)[1];
  assert.match(jobs, /^  regression:\n(?:    .*\n)*?    timeout-minutes: 20$/m);
  assert.match(jobs, /^  report-failure:\n(?:    .*\n)*?    timeout-minutes: 5$/m);
  assert.match(workflow, /uses: actions\/github-script@[0-9a-f]{40} # v8$/m);
});

test('captures a failing self-test in the uploaded log directory', () => {
  assert.match(workflow, /name: Verify workflow and issue reporting\n\s+shell: bash\n\s+run: \|\n\s+mkdir -p vlsi\/sim\n\s+node --test scripts\/ci\/nightly-rtl\.test\.cjs 2>&1 \| tee vlsi\/sim\/nightly-rtl-self-test\.log/);
  assert.match(workflow, /path: vlsi\/sim\/\*\.log/);
});

test('schedules 02:00 IST, uploads logs on failure and confines write access to scheduled failures', () => {
  assert.match(workflow, /schedule:\s*\n\s+- cron: '30 20 \* \* \*'/);
  assert.match(workflow, /if: \$\{\{ always\(\) \}\}\s*\n\s*uses: actions\/upload-artifact@/);
  assert.match(workflow, /permissions:\s*\n\s+contents: read\s*\n\s+issues: write/);
});
