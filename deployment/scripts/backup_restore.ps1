<#
.SYNOPSIS
    Snapshot and restore the artefacts this project cannot regenerate
    (Workstream D5).

.DESCRIPTION
    Covers models/trained/*, certs/*, and the calibration JSONs under
    vlsi/reports/. Every backup writes an md5 manifest.

    Restore VERIFIES THE WHOLE MANIFEST BEFORE WRITING ANYTHING. A partially
    applied restore of a model set is worse than no restore: the deployed
    detector would be a mix of two builds, and nothing downstream would say so.

    zerotrust_ai_v1.h5 gets a second, hardcoded check. It is the permanent
    rollback target (Workstream invariant 4) and verify_phase12_FINAL.py
    hardcodes its path, so restore refuses to overwrite it with anything whose
    md5 is not 9A2F8F4B8F077E65AD695253A8FC908A -- even if the manifest agrees.

.EXAMPLE
    .\backup_restore.ps1 -Action backup  -BackupRoot D:\ztiot-backups
    .\backup_restore.ps1 -Action verify  -BackupPath D:\ztiot-backups\2026-07-29_1830
    .\backup_restore.ps1 -Action restore -BackupPath D:\ztiot-backups\2026-07-29_1830
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('backup', 'restore', 'verify')]
    [string]$Action,

    [string]$BackupRoot,
    [string]$BackupPath,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$ManifestName = 'manifest.json'

# The v1 rollback artefact and its immutable md5 (invariant 3 / invariant 4).
$V1_NAME = 'zerotrust_ai_v1.h5'
$V1_MD5  = '9A2F8F4B8F077E65AD695253A8FC908A'

# Relative globs included in a snapshot.
$Patterns = @(
    'models/trained/*',
    'certs/*',
    'vlsi/reports/*calib*.json',
    'vlsi/reports/*raw_frontend*.json'
)

function Get-Md5([string]$Path) {
    (Get-FileHash -Path $Path -Algorithm MD5).Hash.ToUpperInvariant()
}

function Get-TrackedFiles {
    $files = New-Object System.Collections.Generic.List[string]
    foreach ($pattern in $Patterns) {
        $full = Join-Path $RepoRoot ($pattern -replace '/', '\')
        Get-ChildItem -Path $full -File -ErrorAction SilentlyContinue | ForEach-Object {
            $rel = $_.FullName.Substring($RepoRoot.Length).TrimStart('\')
            $files.Add($rel)
        }
    }
    return $files
}

function Invoke-Backup {
    if (-not $BackupRoot) { throw "-BackupRoot is required for -Action backup" }
    $stamp = Get-Date -Format 'yyyy-MM-dd_HHmm'
    $dest = Join-Path $BackupRoot $stamp
    New-Item -ItemType Directory -Force -Path $dest | Out-Null

    $entries = @()
    foreach ($rel in Get-TrackedFiles) {
        $src = Join-Path $RepoRoot $rel
        $dst = Join-Path $dest $rel
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        Copy-Item -Path $src -Destination $dst -Force
        $entries += [pscustomobject]@{ path = ($rel -replace '\\', '/'); md5 = (Get-Md5 $src) }
    }

    $manifest = [pscustomobject]@{
        created  = (Get-Date).ToString('o')
        repo     = $RepoRoot
        count    = $entries.Count
        files    = $entries
    }
    $manifestPath = Join-Path $dest $ManifestName
    $manifest | ConvertTo-Json -Depth 5 | Out-File -FilePath $manifestPath -Encoding utf8

    Write-Output "backed up $($entries.Count) file(s) to $dest"
    Write-Output "manifest: $manifestPath"
    return $dest
}

function Read-Manifest([string]$Path) {
    $manifestPath = Join-Path $Path $ManifestName
    if (-not (Test-Path $manifestPath)) {
        throw "no $ManifestName in $Path -- refusing to touch the repository"
    }
    return (Get-Content -Raw -Path $manifestPath | ConvertFrom-Json)
}

function Test-Manifest([string]$Path) {
    <# Verify every backed-up file against its recorded md5. Returns the list
       of problems; empty means the snapshot is internally consistent. #>
    $manifest = Read-Manifest $Path
    $problems = @()
    foreach ($entry in $manifest.files) {
        $file = Join-Path $Path ($entry.path -replace '/', '\')
        if (-not (Test-Path $file)) {
            $problems += "MISSING  $($entry.path)"
            continue
        }
        $actual = Get-Md5 $file
        if ($actual -ne $entry.md5.ToUpperInvariant()) {
            $problems += "MISMATCH $($entry.path): manifest $($entry.md5), actual $actual"
        }
    }

    # Invariant 4: never restore a wrong v1 artefact, manifest or no manifest.
    foreach ($entry in $manifest.files) {
        if ($entry.path -like "*$V1_NAME") {
            if ($entry.md5.ToUpperInvariant() -ne $V1_MD5) {
                $problems += ("FROZEN   $($entry.path): md5 $($entry.md5) is not the " +
                              "immutable rollback artefact $V1_MD5")
            }
        }
    }
    return $problems
}

function Invoke-Verify {
    if (-not $BackupPath) { throw "-BackupPath is required for -Action verify" }
    $problems = Test-Manifest $BackupPath
    if ($problems.Count -gt 0) {
        Write-Output "MANIFEST FAILED ($($problems.Count) problem(s)):"
        $problems | ForEach-Object { Write-Output "  $_" }
        exit 1
    }
    $manifest = Read-Manifest $BackupPath
    Write-Output "manifest OK: $($manifest.count) file(s) verified in $BackupPath"
}

function Invoke-Restore {
    if (-not $BackupPath) { throw "-BackupPath is required for -Action restore" }

    # VERIFY EVERYTHING FIRST. Nothing is written until this passes.
    $problems = Test-Manifest $BackupPath
    if ($problems.Count -gt 0) {
        Write-Output "REFUSING TO RESTORE -- manifest verification failed:"
        $problems | ForEach-Object { Write-Output "  $_" }
        exit 1
    }

    $manifest = Read-Manifest $BackupPath
    if (-not $Force) {
        Write-Output "about to overwrite $($manifest.count) file(s) in $RepoRoot"
        Write-Output "re-run with -Force to apply"
        exit 2
    }

    $restored = 0
    foreach ($entry in $manifest.files) {
        $src = Join-Path $BackupPath ($entry.path -replace '/', '\')
        $dst = Join-Path $RepoRoot  ($entry.path -replace '/', '\')
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        Copy-Item -Path $src -Destination $dst -Force
        $after = Get-Md5 $dst
        if ($after -ne $entry.md5.ToUpperInvariant()) {
            throw "post-write md5 mismatch on $($entry.path): expected $($entry.md5), got $after"
        }
        $restored++
    }
    Write-Output "restored $restored file(s), all md5-verified after write"
}

switch ($Action) {
    'backup'  { Invoke-Backup  | Out-Null }
    'verify'  { Invoke-Verify }
    'restore' { Invoke-Restore }
}
