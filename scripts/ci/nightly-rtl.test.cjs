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
      return openIssues;
    },
    rest: {
      issues: {
        listForRepo: () => {},
        create: async (options) => calls.push(['create', options]),
        update: async (options) => calls.push(['update', options]),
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

test('updates the existing incident and leaves other issues and PRs alone', async () => {
  const calls = await report([
    { number: 22, title: 'Unrelated incident', body: marker },
    { number: 23, title, body: 'Planning issue' },
    { number: 98, title, body: marker, pull_request: {} },
    { number: 99, title, body: marker },
  ]);
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], 'update');
  assert.equal(calls[0][1].issue_number, 99);
});

test('runs on RTL-only and testbench-only pull request changes', () => {
  const pullRequest = workflow.match(/^  pull_request:\n((?:    .+\n)+)/m)?.[1];
  assert.ok(pullRequest);
  assert.match(pullRequest, /^      - 'vlsi\/rtl\/\*\*'$/m);
  assert.match(pullRequest, /^      - 'vlsi\/tb\/\*\*'$/m);
});

test('captures a failing self-test in the uploaded log directory', () => {
  assert.match(workflow, /name: Verify workflow and issue reporting\n\s+shell: bash\n\s+run: \|\n\s+mkdir -p vlsi\/sim\n\s+node --test scripts\/ci\/nightly-rtl\.test\.cjs 2>&1 \| tee vlsi\/sim\/nightly-rtl-self-test\.log/);
  assert.match(workflow, /path: vlsi\/sim\/\*\.log/);
});

test('schedules 02:00 IST, uploads logs on failure and confines write access to scheduled failures', () => {
  assert.match(workflow, /schedule:\s*\n\s+- cron: '30 20 \* \* \*'/);
  assert.match(workflow, /if: \$\{\{ always\(\) \}\}\s*\n\s*uses: actions\/upload-artifact@/);
  assert.match(workflow, /if: \$\{\{ always\(\) && github\.event_name == 'schedule' && needs\.regression\.result == 'failure' \}\}/);
  assert.match(workflow, /permissions:\s*\n\s+contents: read\s*\n\s+issues: write/);
});
