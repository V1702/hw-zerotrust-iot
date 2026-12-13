<#
.SYNOPSIS
    Register (or show) the daily PKI renewal task -- P4.8 §7.1 option 2.

.DESCRIPTION
    Registers a Windows Scheduled Task that runs pki_lifecycle.py once a day.
    This is the "scheduler and an alert, not new crypto" half of the recurrence
    decision: the renewal tools already exist and are verified, what was missing
    was something that knew WHEN.

    DRY RUN BY DEFAULT. Without -Install this prints the task it would create
    and registers nothing, because silently installing a recurring task that
    rewrites security-critical files is not something a help message should do.

.PARAMETER Mode
    Check  -- run `--check` daily and write a log. Reports; changes nothing.
              Safe, but still needs a human to read the log.
    Renew  -- run `--renew` daily. THIS IS THE POINT OF THE ITEM: it is the only
              mode that makes the host unattended. Default.

.PARAMETER Install
    Actually register the task. Without it, this is a dry run.

.PARAMETER At
    Time of day, default 09:00. Deliberately in working hours: a renewal that
    fails at 03:00 is discovered by an outage, one that fails at 09:00 is
    discovered by a person.

.EXAMPLE
    powershell -File deployment\scripts\install_pki_schedule.ps1
    powershell -File deployment\scripts\install_pki_schedule.ps1 -Install

.NOTES
    SUPERSEDED (C-07, #28) by gen_pki_task_xml.py + ZTIOT-PKI-Renewal.task.xml (adds a logon
    trigger and battery settings; install with `schtasks /Create /XML`). Kept to reproduce the old task.
    The task runs as the CURRENT USER, not SYSTEM. certs/ lives in the user's
    profile and the renewal scripts need bash from Git for Windows on PATH;
    SYSTEM has neither. It therefore only runs when this account is logged on,
    which is the honest limit of scheduling this on a laptop -- see the note the
    script prints at the end.
#>
[CmdletBinding()]
param(
    [ValidateSet('Check', 'Renew')] [string] $Mode = 'Renew',
    [switch] $Install,
    [string] $At = '09:00',
    [string] $TaskName = 'ZTIOT-PKI-Renewal'
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Script   = Join-Path $RepoRoot 'deployment\scripts\pki_lifecycle.py'
$LogDir   = Join-Path $RepoRoot 'logs'
$LogFile  = Join-Path $LogDir 'pki_lifecycle.log'

if (-not (Test-Path $Script)) { throw "missing $Script" }

$Python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $Python) { throw 'python is not on PATH; the task would fail silently.' }

# bash is required by reissue_crl.sh / reissue_leaf.sh. Check it HERE rather
# than discovering it on the first renewal a month from now.
$Bash = (Get-Command bash -ErrorAction SilentlyContinue).Source
if (-not $Bash) {
    Write-Warning 'bash is not on PATH. --check will work; --renew will NOT.'
    if ($Mode -eq 'Renew') { throw 'refusing to schedule Renew without bash.' }
}

# The payload is a FILE, not an inline -Command string. The repo path contains
# a space; the -Command form lost a level of quoting through
# Register-ScheduledTask and the task silently ran python against a truncated
# path, exiting 2 -- a code that means "work is due", so the task history looked
# healthy. -File has one level of quoting and cannot do that. See
# run_pki_renewal.ps1's header.
$Runner = Join-Path $RepoRoot 'deployment\scripts\run_pki_renewal.ps1'
if (-not (Test-Path $Runner)) { throw "missing $Runner" }
$Args = "-NoProfile -ExecutionPolicy Bypass -File `"$Runner`" -Mode $Mode"

Write-Host "task name : $TaskName"
Write-Host "mode      : $Mode"
Write-Host "payload   : $Runner"
Write-Host "schedule  : daily at $At, current user, only when logged on"
Write-Host "python    : $Python"
Write-Host "log       : $LogFile"
Write-Host ''

if (-not $Install) {
    Write-Host 'DRY RUN -- nothing was registered. Re-run with -Install.'
    Write-Host ''
    Write-Host 'To remove later:'
    Write-Host "  Unregister-ScheduledTask -TaskName $TaskName -Confirm:`$false"
    return
}

if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }

$action    = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $Args -WorkingDirectory $RepoRoot
$trigger   = New-ScheduledTaskTrigger -Daily -At $At
$settings  = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "replacing the existing '$TaskName' task."
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Description 'Daily ZTIOT PKI renewal (P4.8 §7.1).' | Out-Null

Write-Host "registered. Verify with:  Get-ScheduledTask -TaskName $TaskName"
Write-Host ''
Write-Host 'THE HONEST LIMIT: -StartWhenAvailable catches a missed run once the'
Write-Host 'machine is back, but this only fires while this account is logged'
Write-Host 'on. A laptop that stays shut for the last 10 days of the CRL window'
Write-Host 'still reaches a fail-closed outage. That is a property of hosting a'
Write-Host 'fail-closed gateway on a laptop, not a bug in this task -- and it is'
Write-Host 'why exit code 1 (needs a human) is worth reading in the log.'
