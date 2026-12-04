<#
.SYNOPSIS
    The scheduled task's payload: run pki_lifecycle.py and log the result.

.DESCRIPTION
    This exists as a FILE rather than as an inline -Command string in
    install_pki_schedule.ps1, and that is not a style preference. The first
    version built the task action as a nested -Command string; the repository
    path contains a space ("Hardware Zero-Trust IoT..."), the nested quoting
    collapsed one level on its way through Register-ScheduledTask, and the task
    ran as:

        python.exe: can't open file '...\PROJECTS\VLSI\Hardware'

    It exited 2 -- which is pki_lifecycle.py's "work is due" code -- so the task
    history showed a plausible number and nothing else. A month later that reads
    as a healthy scheduler right up until the fail-closed outage. Passing a path
    as a -File argument has exactly one level of quoting, so it cannot do that.

.PARAMETER Mode
    Check or Renew. See install_pki_schedule.ps1.
#>
[CmdletBinding()]
param(
    [ValidateSet('Check', 'Renew')] [string] $Mode = 'Renew'
)

# C-07: tag the manual tools' log lines (pki_log.sh) as coming from the task.
$env:ZT_PKI_LOG_SOURCE = 'task'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Script   = Join-Path $RepoRoot 'deployment\scripts\pki_lifecycle.py'
$LogDir   = Join-Path $RepoRoot 'logs'
$LogFile  = Join-Path $LogDir 'pki_lifecycle.log'

if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }

$Flag = if ($Mode -eq 'Renew') { '--renew' } else { '--check' }
$Status = Join-Path $LogDir 'pki_renewal_status.json'

# A killed run (0xC000013A on 2026-10-13: the task was terminated and wrote NOTHING,
# because the log line came only after python returned) must leave a trace. The
# status file is written BEFORE the work ("finished": null) and again after it; the
# gateway's start-up check (gateway.startup.crl_startup_check) warns on a run that
# never finished and on a failed one.
# Only Renew runs write it: a manual -Mode Check status would look like a fresh
# success and hide that the daily Renew run has stopped.
function Write-Status($obj) {
    if ($Mode -ne 'Renew') { return }
    $obj | ConvertTo-Json -Compress | Set-Content -Encoding utf8 -Path $Status
}
if (Test-Path $Status) {
    try {
        $prev = Get-Content -Raw -Path $Status | ConvertFrom-Json
        if ($null -eq $prev.finished) {
            Add-Content -Encoding utf8 -Path $LogFile -Value `
                ("!!! PREVIOUS RENEWAL RUN NEVER FINISHED (started " + $prev.started + ") -- killed, logged off or shut down")
        }
    } catch { }
}
$Started = Get-Date -Format o
Write-Status @{ mode = $Mode; started = $Started; finished = $null; exit = $null; pid = $PID }
Add-Content -Encoding utf8 -Path $LogFile -Value ("--- " + $Started + "  mode=$Mode  START")

# R2 Step 4: the CRL is signed in the CA container, so a renewal needs Docker
# Desktop running. A FAILED renewal (exit 3: e.g. Docker down) is logged as a
# visible line and retried twice, 15 minutes apart; the daily trigger retries
# again on each day once the CRL is < 12 days from nextUpdate (pki_lifecycle
# DEFAULT_CRL_THRESHOLD_DAYS = 12: the first attempt lands >= 11 days before it).
# Nothing is ever staged from a failed run: reissue_crl.sh verifies before it
# installs and the install is an atomic rename.
$Attempts = if ($Mode -eq 'Renew') { 3 } else { 1 }
for ($i = 1; $i -le $Attempts; $i++) {
    $out  = & python $Script $Flag --json 2>&1
    $code = $LASTEXITCODE
    Add-Content -Encoding utf8 -Path $LogFile -Value `
        ("=== " + (Get-Date -Format o) + "  mode=$Mode  exit=$code  attempt=$i/$Attempts")
    Add-Content -Encoding utf8 -Path $LogFile -Value $out
    if ($code -ne 3) { break }
    Add-Content -Encoding utf8 -Path $LogFile -Value `
        ("!!! RENEWAL FAILED " + (Get-Date -Format o) + " attempt $i/$Attempts -- is Docker Desktop running? (deployment/ca/ca.sh)")
    Write-Warning ("!!! PKI RENEWAL FAILED attempt $i/$Attempts -- see " + $LogFile)
    if ($i -lt $Attempts) { Start-Sleep -Seconds 900 }
}
Write-Status @{ mode = $Mode; started = $Started; finished = (Get-Date -Format o); exit = $code; pid = $PID }
if ($code -eq 3) {
    Add-Content -Encoding utf8 -Path $LogFile -Value `
        ("!!! RENEWAL FAILED AFTER ALL $Attempts ATTEMPTS " + (Get-Date -Format o) + " -- the CRL was NOT renewed; the gateway warns at start-up from 7 days out")
}

# Exit codes are the scheduler's interface (pki_lifecycle.py header):
#   0 fine · 1 needs a human · 2 work is due · 3 a renewal FAILED
exit $code
