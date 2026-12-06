const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const workflow = readFileSync(path.join(__dirname, '../../.github/workflows/nightly-docker.yml'), 'utf8')
  .replaceAll('\r\n', '\n');
const steps = workflow.split(/^jobs:$/m)[1];

test('push/PR-triggered with a manual button and no timed run (owner, 2026-12-06)', () => {
  assert.match(workflow, /^on:\n(?:  .*\n|    .*\n|      .*\n)*?  workflow_dispatch:$/m);
  assert.doesNotMatch(workflow, /schedule:|cron/);
  assert.match(workflow, /^  push:\n    branches: \[phase-r3-fixes\]$/m);
  assert.match(workflow, /^  pull_request:\n    branches: \['phase-\*\*'\]$/m);
});

test('push and pull_request watch the same paths, and those paths cover the stack', () => {
  const paths = (key) => workflow.match(new RegExp(`^  ${key}:\\n(?:    .*\\n)*?    paths:\\n((?:      - .+\\n)+)`, 'm'))?.[1];
  assert.ok(paths('push'));
  assert.equal(paths('push'), paths('pull_request'));
  for (const p of ['deployment/**', 'core/zerotrust/**', 'core/hsm/**', 'gateway/**',
    'tests/integration/test_launcher.py', '.github/workflows/nightly-docker.yml',
    'scripts/ci/nightly-docker*', 'scripts/ci/nightly_docker*', 'tests/unit/test_nightly_docker.py']) {
    assert.ok(paths('push').includes(`- '${p}'`), p);
  }
});

test('one job on the free runner: no job-level if, no alarm job, no write access', () => {
  assert.deepEqual(steps.match(/^  [a-z-]+:$/gm), ['  stack:']);
  assert.match(workflow, /^    runs-on: ubuntu-24\.04$/m);
  assert.doesNotMatch(workflow, /^    if:/m);
  assert.doesNotMatch(workflow, /: write/);
  assert.doesNotMatch(workflow, /secrets\./);
  assert.match(workflow, /^permissions:\n  contents: read\n\n/m);
});

test('bounded, and a newer push cancels the older run', () => {
  assert.match(workflow, /^  stack:\n(?:    .*\n)*?    timeout-minutes: 50$/m);
  assert.match(workflow, /^concurrency:\n  group: nightly-docker-\$\{\{ github\.ref \}\}\n  cancel-in-progress: true$/m);
});

test('the secrets guard is the first step after checkout', () => {
  const names = [...steps.matchAll(/^      - (?:name: (.+)|uses: (\S+))$/gm)].map((m) => m[1] || m[2]);
  assert.match(names[0], /^actions\/checkout@/);
  assert.equal(names[1], 'Secrets guard (fails on CA material, certs or PUF raw data in the checkout)');
  assert.match(workflow, /run: python3 scripts\/ci\/nightly_docker\.py guard$/m);
});

test('test-grade token volumes are per run, and no secret is read from the repository', () => {
  assert.match(workflow, /ZT_CA_TOKEN_VOLUME: ci-ca-token-\$\{\{ github\.run_id \}\}/);
  assert.match(workflow, /ZT_SESSION_TOKEN_VOLUME: ci-session-token-\$\{\{ github\.run_id \}\}/);
  assert.doesNotMatch(workflow, /ZT_ALERT_WEBHOOK_URL/);
});

test('replay N comes from the feasibility step, which runs before any Docker build', () => {
  const feas = workflow.indexOf('nightly_docker.py feasibility');
  const build = workflow.indexOf('docker/build-push-action@');
  assert.ok(feas > 0 && build > feas);
  assert.match(workflow, /cache-from: type=gha/);
  assert.match(workflow, /cache-to: type=gha,mode=max/);
  assert.match(workflow, /nightly-docker\.sh docker-out "\$\{\{ steps\.feasibility\.outputs\.replay_n \}\}"/);
});

test('the image build writes no provenance, so the job log never carries the event payload or PR body', () => {
  const step = workflow.slice(workflow.indexOf('uses: docker/build-push-action@'));
  const build = step.slice(0, step.indexOf('- name:'));
  assert.match(build, /^\s+provenance: false$/m);
  assert.match(build, /^\s+BUILDX_METADATA_PROVENANCE: disabled$/m);
});

test('the r2 stage hands the nested driver exit code back to stage() unchanged', () => {
  const sh = readFileSync(path.join(__dirname, 'nightly-docker.sh'), 'utf8');
  const body = sh.slice(sh.indexOf('r2() {'), sh.indexOf('\n}\n', sh.indexOf('r2() {')) + 3);
  assert.match(body, /^r2\(\) \{\n  python scripts\/ci\/nightly_docker\.py r2-stage "\$@"\n\}\n$/);
});

test('the collector judges, and results upload even on failure', () => {
  assert.match(workflow, /python scripts\/ci\/nightly_docker\.py judge --dir docker-out/);
  assert.match(workflow, /if: \$\{\{ always\(\) && steps\.proof\.outputs\.hit != 'true' \}\}\s*\n\s*uses: actions\/upload-artifact@/);
  assert.match(workflow, /^ +python -m pytest [^#\n]*test_nightly_docker\.py 2>&1 \| tee -a docker-out\/self-test\.txt$/m);
});

test('the stack script runs every check and its negative control', () => {
  const sh = readFileSync(path.join(__dirname, 'nightly-docker.sh'), 'utf8');
  for (const s of ['launcher', 'schr', 'schr_mutant', 'powerloss_count', 'powerloss_on', 'powerloss_mut',
    'crash', 'crash_mut']) {
    assert.match(sh, new RegExp(`^stage ${s} `, 'm'), s);
  }
  assert.match(sh, /--no-recovery --post-only --seed 20261013 --n-post 5/);
  assert.match(sh, /campaign --post-only --seed 20261013 --n-post 34/);
  assert.match(sh, /openssl rand -hex 16/);
  assert.match(sh, /::add-mask::/);
  assert.doesNotMatch(sh, /set -x/);
});
