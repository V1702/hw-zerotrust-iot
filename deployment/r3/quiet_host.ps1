# R3 strict quiet-host gate (replaces the 30 s average gate of the A/B).
#   quiet_host.ps1 pre <log.csv>  -- 60 x 1 s CPU samples; exit 3 if any sample > 15 %, the mean
#                                    > 5 %, or a forbidden process is present (written to log.csv)
#   quiet_host.ps1 log <log.csv> <stopfile> -- per-second CPU + MsMpEng CPU + forbidden processes,
#                                    until <stopfile> exists (run it across the whole verify run)
# Forbidden: msedge, Vivado (vivado/xsim/xelab), a cocotb/python sim (command line), a running
# ztiot-vlsi sim container, MsMpEng ACTIVELY SCANNING (defined: its CPU > 5 % of one core in
# any 1 s sample -- Defender exposes no "scan in progress" flag; idle MsMpEng sits near 0).
param([string]$Mode, [string]$Log, [string]$Stop)
$ErrorActionPreference = 'Stop'
# limits overridable by env (R3 step 3: the user relaxed them for a host Defender keeps busy)
$LMax = if ($env:QG_MAX) { [double]$env:QG_MAX } else { 15 }
$LMean = if ($env:QG_MEAN) { [double]$env:QG_MEAN } else { 5 }
$LMp = if ($env:QG_MSMPENG) { [double]$env:QG_MSMPENG } else { 5 }
$counters = '\Processor(_Total)\% Processor Time', '\Process(MsMpEng)\% Processor Time'

function Forbidden {
    $hit = @()
    $hit += Get-Process msedge, vivado, xsim, xelab -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty ProcessName -Unique
    $hit += Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
        Where-Object { $_.CommandLine -match 'cocotb|run_sims|iverilog|verilator|vsim|xsim|sby' } |
        ForEach-Object { "python-sim:$($_.ProcessId)" }
    $ErrorActionPreference = 'Continue'          # docker down -> no sim container to find
    $hit += docker ps --format '{{.Image}}' 2>$null | Where-Object { $_ -match 'ztiot-vlsi' } |
        ForEach-Object { "container:$_" }
    $ErrorActionPreference = 'Stop'
    ($hit | Sort-Object -Unique) -join ';'
}

function Sample {
    $s = (Get-Counter -Counter $counters -SampleInterval 1 -MaxSamples 1).CounterSamples
    $cpu = ($s | Where-Object { $_.Path -like '*processor(_total)*' }).CookedValue
    $mp = ($s | Where-Object { $_.Path -like '*msmpeng*' }).CookedValue
    [pscustomobject]@{ utc = (Get-Date).ToUniversalTime().ToString('o')
                       cpu = [math]::Round($cpu, 2); msmpeng = [math]::Round([double]$mp, 2) }
}

'utc,cpu,msmpeng,forbidden' | Out-File -Encoding ascii $Log
if ($Mode -eq 'pre') {
    $rows = for ($i = 0; $i -lt 60; $i++) { Sample }
    $forb = Forbidden
    $rows | ForEach-Object { "$($_.utc),$($_.cpu),$($_.msmpeng)," } | Out-File -Append -Encoding ascii $Log
    $max = ($rows.cpu | Measure-Object -Maximum).Maximum
    $mean = ($rows.cpu | Measure-Object -Average).Average
    $mpmax = ($rows.msmpeng | Measure-Object -Maximum).Maximum
    if ($mpmax -gt $LMp) { $forb = (@($forb, "MsMpEng-scan(max $mpmax)") | Where-Object { $_ }) -join ';' }
    $why = @()
    if ($max -gt $LMax) { $why += "sample max $([math]::Round($max,1))% > $LMax%" }
    if ($mean -gt $LMean) { $why += "mean $([math]::Round($mean,2))% > $LMean%" }
    if ($forb) { $why += "forbidden: $forb" }
    "QUIET-GATE max=$([math]::Round($max,1)) mean=$([math]::Round($mean,2)) msmpeng_max=$mpmax forbidden=[$forb]"
    if ($why) { "QUIET-GATE ABORT: $($why -join '; ')"; exit 3 }
    'QUIET-GATE OK'; exit 0
}
if ($Mode -eq 'log') {
    $n = 0
    while (-not (Test-Path $Stop)) {
        $r = Sample
        $forb = if ($n % 10 -eq 0) { Forbidden } else { '' }   # process scan every 10 s
        if ($r.msmpeng -gt $LMp) { $forb = (@($forb, 'MsMpEng-scan') | Where-Object { $_ }) -join ';' }
        "$($r.utc),$($r.cpu),$($r.msmpeng),$forb" | Out-File -Append -Encoding ascii $Log
        $n++
    }
    exit 0
}
"usage: quiet_host.ps1 pre|log <log.csv> [stopfile]"; exit 2
