const title = '[C-02] Nightly RTL regression failed';
const marker = '<!-- nightly-rtl-failure -->';

module.exports = async function reportFailure(github, context) {
  const repo = context.repo;
  const run = `${context.serverUrl}/${repo.owner}/${repo.repo}/actions/runs/${context.runId}`;
  const body = [
    marker,
    'The Nightly RTL workflow failed or was cancelled.',
    '',
    `Run: [logs and artifacts](${run})`,
    `Commit: \`${context.sha}\``,
  ].join('\n');

  const issues = await github.paginate(github.rest.issues.listForRepo, {
    ...repo,
    state: 'open',
    creator: 'github-actions[bot]',
    per_page: 100,
  });
  const existing = issues.find((issue) =>
    !issue.pull_request && issue.title === title && issue.body?.includes(marker)
  );

  if (existing) {
    await github.rest.issues.createComment({ ...repo, issue_number: existing.number, body });
  } else {
    await github.rest.issues.create({ ...repo, title, body });
  }
};
