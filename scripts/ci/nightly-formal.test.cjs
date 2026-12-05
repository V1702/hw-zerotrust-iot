const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const title = '[C-03] Nightly formal failed';
const marker = '<!-- nightly-formal-failure -->';
const workflow = readFileSync(path.join(__dirname, '../../.github/workflows/nightly-formal.yml'), 'utf8')
  .replaceAll('\r\n', '\n');

async function report(openIssues) {
  const notify = require('./nightly-formal-issue.cjs');
  const calls = [];
  const actions = {
    paginate: async (method, options) => {
      assert.equal(method, actions.rest.issues.listForRepo);
      assert.equal(options.state, 'open');
      assert.equal(options.creator, 'github-actions[bot]');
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

test('comments on the existing incident and leaves other issues, PRs and the RTL incident alone', async () => {
  const calls = await report([
    { number: 21, title: '[C-02] Nightly RTL regression failed', body: '<!-- nightly-rtl-failure -->' },
    { number: 22, title: 'Unrelated incident', body: marker },
    { number: 23, title, body: 'Planning issue' },
    { number: 98, title, body: marker, pull_request: {} },
    { number: 99, title, body: marker },
  ]);
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], 'comment');
  assert.equal(calls[0][1].issue_number, 99);
  assert.ok(calls[0][1].body.includes('abc123'));
});

// Evaluate the reporter's `if` rather than match its text.
function opensIncident(event, result) {
  const expression = workflow.match(/^  report-failure:\n(?:    .*\n)*?    if: \$\{\{ (.+) \}\}$/m)?.[1];
  assert.ok(expression);
  return Function('always', 'github', 'needs', `return ${expression};`)(
    () => true, { event_name: event }, { formal: { result } });
}

test('opens the incident for a failed or cancelled scheduled or dispatched run', () => {
  for (const event of ['schedule', 'workflow_dispatch']) {
    assert.equal(opensIncident(event, 'failure'), true);
    assert.equal(opensIncident(event, 'cancelled'), true);
  }
});

test('stays quiet for skipped or successful runs and for PR and push runs', () => {
  assert.equal(opensIncident('schedule', 'skipped'), false);
  assert.equal(opensIncident('workflow_dispatch', 'success'), false);
  assert.equal(opensIncident('pull_request', 'failure'), false);
  assert.equal(opensIncident('push', 'cancelled'), false);
});

test('can be dispatched by the external cron', () => {
  assert.match(workflow, /^on:\n(?:  .*\n)*?  workflow_dispatch:$/m);
});

test('queues a dispatched run with scheduled runs, not with pushes', () => {
  const expression = workflow.match(/^  group: nightly-formal-\$\{\{ (.+) \}\}$/m)?.[1];
  assert.ok(expression);
  const group = (event) => Function('github', `return ${expression};`)(
    { event_name: event, ref: 'refs/heads/phase-r3-fixes' });
  assert.equal(group('schedule'), 'schedule');
  assert.equal(group('workflow_dispatch'), 'schedule');
  assert.equal(group('push'), 'refs/heads/phase-r3-fixes');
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

test('weekly schedule (free-plan minutes), bounded jobs, pinned github-script, write access only to the reporter', () => {
  assert.match(workflow, /schedule:\s*\n\s+- cron: '31 21 \* \* 6'/);
  const jobs = workflow.split(/^jobs:$/m)[1];
  assert.match(jobs, /^  formal:\n(?:    .*\n)*?    timeout-minutes: 240/m);
  assert.match(jobs, /^  report-failure:\n(?:    .*\n)*?    timeout-minutes: 5$/m);
  assert.match(workflow, /uses: actions\/github-script@[0-9a-f]{40} # v8$/m);
  assert.equal((workflow.match(/issues: write/g) || []).length, 1);
  assert.match(workflow, /if: \$\{\{ always\(\) \}\}\s*\n\s*uses: actions\/upload-artifact@/);
});

test('the whole matrix runs and the collector judges it', () => {
  assert.match(workflow, /nightly-formal\.sh formal-out \$\(python scripts\/ci\/nightly_formal\.py --list\)/);
  assert.match(workflow, /python scripts\/ci\/nightly_formal\.py --dir formal-out/);
  assert.match(workflow, /^ +python -m pytest [^#\n]*test_nightly_formal\.py 2>&1 \| tee -a formal-out\/self-test\.log$/m);
});
