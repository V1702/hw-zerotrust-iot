<#
.SYNOPSIS
  First push of this repository to GitHub as a PRIVATE repo, with safety gates.

.DESCRIPTION
  Run on the laptop, from the repo root, on branch main, after extracting the
  process bundle (docs/process, .github, scripts/project) into the repo root.

  Gates (any failure STOPS before anything leaves the laptop):
    1. gh is authenticated, git-lfs is installed, working tree has no tracked changes
    2. No tool-instruction files (CLAUDE.md, AGENTS.md, .claude/, .codex/) in ANY commit
    3. No AI-attribution trailers in ANY commit (override only with -AcceptExistingHistory,
       after deciding issue O-03)
    4. gitleaks finds no secret in the full history
    5. No blob over 95 MB in history that is not an LFS pointer

  Then: commits the bundle on main, creates the PRIVATE repo, pushes every branch,
  tag and LFS object, hardens settings, verifies visibility, and creates labels,
  milestones and issues from scripts/project/backlog.json.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\project\push_private.ps1 -RepoName hw-zerotrust-iot
#>
param(
  [Parameter(Mandatory = $true)][string]$RepoName,
  [string]$Owner = "V1702",
  [switch]$AcceptExistingHistory,
  [switch]$SkipIssues
)
$ErrorActionPreference = "Continue"   # native exit codes are checked explicitly
function Fail($msg) { Write-Host "STOP: $msg" -ForegroundColor Red; exit 1 }
function Ok($msg)   { Write-Host "OK   $msg" -ForegroundColor Green }
function Run($exe, [string[]]$argv) {
  & $exe @argv
  if ($LASTEXITCODE -ne 0) { Fail "$exe $($argv -join ' ') exited $LASTEXITCODE" }
}

# ---- 1. environment --------------------------------------------------------
if (-not (Test-Path .git)) { Fail "run from the repository root" }
$branch = (git rev-parse --abbrev-ref HEAD).Trim()
if ($branch -ne "main") { Fail "switch to main first (git switch main); current: $branch" }
gh auth status *> $null; if ($LASTEXITCODE -ne 0) { Fail "gh is not authenticated (gh auth login)" }
git lfs version *> $null; if ($LASTEXITCODE -ne 0) { Fail "git-lfs is not installed" }
git diff --quiet; $a = $LASTEXITCODE; git diff --cached --quiet; $b = $LASTEXITCODE
if ($a -ne 0 -or $b -ne 0) { Fail "tracked files have uncommitted changes" }
foreach ($p in "docs/process/WORKPLAN.md", "docs/process/WORKFLOW.md", "docs/process/PR_ACCEPTANCE.md",
               "scripts/project/backlog.json", "scripts/project/bootstrap_issues.py", ".github/PULL_REQUEST_TEMPLATE.md") {
  if (-not (Test-Path $p)) { Fail "bundle file missing: $p (extract the bundle into the repo root)" }
}
$exists = gh repo view "$Owner/$RepoName" --json name 2>$null
if ($LASTEXITCODE -eq 0) { Fail "$Owner/$RepoName already exists on GitHub; refusing to push into it" }
Ok "environment"

# ---- 2. tool-instruction files in history ------------------------------------
$toolFiles = git log --all --name-only --format="" |
  Select-String -Pattern '(^|/)(CLAUDE\.md|AGENTS\.md|\.claude/|\.codex/)' | Sort-Object -Unique
if ($toolFiles) { $toolFiles | Select-Object -First 20 | ForEach-Object { Write-Host "  $_" }
  Fail "tool-instruction files exist in history; decide O-03 (history rewrite) first" }
Ok "no tool-instruction files in any commit"

# ---- 3. AI attribution in history ----------------------------------------------
$pattern = '(?im)^(co-authored-by:.*(claude|anthropic|openai|codex|copilot|gemini|noreply@anthropic)|.*generated with .*(claude|codex|chatgpt))'
$raw = (git log --all --format="%H%x1f%B%x1e") -join "`n"
$hits = @($raw -split [char]0x1e | Where-Object { $_.Trim() } | ForEach-Object {
  $parts = $_.Trim() -split [char]0x1f, 2
  if ($parts.Count -eq 2 -and $parts[1] -match $pattern) { $parts[0] } })
if ($hits.Count -gt 0) {
  Write-Host "  $($hits.Count) commit(s) carry AI attribution, e.g. $($hits[0])"
  if (-not $AcceptExistingHistory) { Fail "decide O-03, then re-run (with -AcceptExistingHistory to keep history as is)" }
  Write-Host "  kept as is by owner decision (-AcceptExistingHistory)" -ForegroundColor Yellow
} else { Ok "no AI-attribution trailers in any commit" }

# ---- 4. secrets -----------------------------------------------------------------
$report = Join-Path $env:TEMP "gitleaks_report.json"
if (Get-Command gitleaks -ErrorAction SilentlyContinue) {
  gitleaks detect --source . --log-opts="--all" --report-path $report --redact
} else {
  docker run --rm -v "${PWD}:/repo" zricethezav/gitleaks:latest detect --source=/repo --log-opts="--all" --redact --report-path /repo/.gitleaks_report.json
  if (Test-Path .gitleaks_report.json) { Move-Item -Force .gitleaks_report.json $report }
}
if ($LASTEXITCODE -ne 0) { Fail "gitleaks found possible secrets (or could not run); see $report" }
$tracked = git ls-files | Select-String -Pattern '\.(key|pem|p12|pfx)$|(^|/)\.env$|softhsm|(^|/)certs/' |
  Where-Object { $_ -notmatch '\.gitkeep$' }
if ($tracked) { $tracked | ForEach-Object { Write-Host "  $_" }; Fail "key/cert/token-like files are tracked; remove or confirm they are test fixtures" }
Ok "no secrets found"

# ---- 5. oversize blobs ------------------------------------------------------------
$big = git rev-list --objects --all | git cat-file --batch-check='%(objecttype) %(objectname) %(objectsize) %(rest)' |
  Where-Object { $_ -match '^blob' } | ForEach-Object {
    $f = $_ -split ' ', 4; if ([int64]$f[2] -gt 95MB) { "$($f[2]) $($f[3])" } }
if ($big) { $big | ForEach-Object { Write-Host "  $_" }; Fail "blobs over 95 MB in history; move them to LFS (needs O-03 rewrite decision)" }
Ok "no oversize blobs"

# ---- 6. keep tool files out, commit the bundle on main ------------------------------
$ignore = @("CLAUDE.md", "AGENTS.md", ".claude/", ".codex/", ".gitleaks_report.json")
$gi = if (Test-Path .gitignore) { Get-Content .gitignore } else { @() }
$add = $ignore | Where-Object { $gi -notcontains $_ }
if ($add) { Add-Content .gitignore ("`n# tool-instruction files stay local`n" + ($add -join "`n")) }
Run python @("scripts/project/bootstrap_issues.py", "--render-md", "docs/process/BACKLOG.md")
Run git @("add", ".gitignore", "docs/process", ".github", "scripts/project")
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) { Run git @("commit", "-m", "chore(process): add work plan, workflow, PR acceptance criteria and backlog tooling") }
Ok "bundle committed on main"

# ---- 7. create PRIVATE repo and push everything ------------------------------------
Run gh @("repo", "create", "$Owner/$RepoName", "--private", "--source", ".", "--remote", "origin",
         "--description", "Private. Do not share.")
$vis = (gh repo view "$Owner/$RepoName" --json visibility -q .visibility).Trim()
if ($vis -ne "PRIVATE") { Fail "visibility is $vis, expected PRIVATE; nothing pushed yet" }
Ok "repo created PRIVATE"
Run git @("push", "origin", "--all")
Run git @("push", "origin", "--tags")
Run git @("lfs", "push", "--all", "origin")
Ok "all branches, tags and LFS objects pushed"

# ---- 8. settings ---------------------------------------------------------------------
gh repo edit "$Owner/$RepoName" --enable-wiki=false --enable-discussions=false --delete-branch-on-merge `
  --enable-squash-merge=false --enable-merge-commit=true --enable-rebase-merge=false --default-branch main
gh api -X PUT "repos/$Owner/$RepoName/vulnerability-alerts" *> $null
$prot = '{"required_status_checks":null,"enforce_admins":false,"required_pull_request_reviews":{"required_approving_review_count":0},"restrictions":null,"allow_force_pushes":false,"allow_deletions":false}'
$prot | gh api -X PUT "repos/$Owner/$RepoName/branches/main/protection" --input - *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "WARN branch protection not applied (private repos need GitHub Pro); the rule 'main only by owner merge' is then process-only" -ForegroundColor Yellow }
else { Ok "main protected: PR required, no force-push, no deletion" }
$vis = (gh repo view "$Owner/$RepoName" --json visibility -q .visibility).Trim()
if ($vis -ne "PRIVATE") { Fail "visibility changed to $vis" }
$collab = gh api "repos/$Owner/$RepoName/collaborators" -q '.[].login'
Ok "visibility PRIVATE; collaborators: $($collab -join ', ')"

# ---- 9. labels, milestones, issues ---------------------------------------------------
if (-not $SkipIssues) {
  Run python @("scripts/project/bootstrap_issues.py", "--repo", "$Owner/$RepoName")
  Ok "issues created"
}
Write-Host "`nDone. https://github.com/$Owner/$RepoName" -ForegroundColor Cyan
