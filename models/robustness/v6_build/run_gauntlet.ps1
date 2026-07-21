# AMCPA_HARDENING_PLAN.md §5.4 / §6 step 5 — full regression gauntlet.
#
# verify_v5_gates.py and verify_g10_pjdl_closure.py have NO --model override:
# they read six HARDCODED *_v5.json report paths. So the gauntlet (1) runs each
# battery against the CANDIDATE into tag-named reports, then (2) backs up the
# adopted v5 reports, swaps the candidate's in under the v5 names, runs both
# verifiers, and restores the originals in a finally block.
#
# The candidate model file and models/trained/zerotrust_ai_v5.h5 are never
# written by this script.
param(
    [Parameter(Mandatory = $true)][string]$Candidate,
    [Parameter(Mandatory = $true)][string]$Tag
)
$ErrorActionPreference = "Continue"
$env:PYTHONPATH = "."
$R = "models/robustness/reports"
$TRACES = "data/real_traces/ASCAD_v1_fixed_desync0.h5"

Write-Output "=== GAUNTLET candidate=$Candidate tag=$Tag ==="

Write-Output "--- [1/6] A.1 offline robustness (PGD margin / G3) ---"
python models/robustness/evaluate_robustness.py --model $Candidate `
    --out "$R/robustness_${Tag}_offline.json"

Write-Output "--- [2/6] A.2/A.3 OOD + unseen attacks (G4 ASCAD, G5 open-set) ---"
python models/robustness/evaluate_ood.py --model $Candidate --traces $TRACES `
    --out "$R/robustness_${Tag}_ood.json" --evidence-fname "ood_evidence_${Tag}.npz"

Write-Output "--- [3/6] A.4 deployment readiness (G1/G2/G6/G7) ---"
python models/robustness/deployment_readiness.py --model $Candidate `
    --out "$R/deployment_readiness_${Tag}.json" `
    --prior-offline "robustness_${Tag}_offline.json" `
    --prior-ood "robustness_${Tag}_ood.json"

Write-Output "--- [4/6] G9 SSEM-PN closure ---"
python models/robustness/spread_spectrum_eval.py --model $Candidate `
    --out-prefix "custom_attack_eval_${Tag}"

Write-Output "--- [5/6] G10 VRIPPLE benign specificity ---"
python models/robustness/vripple_specificity.py --model $Candidate `
    --out-prefix "vripple_specificity_sweep_${Tag}"

Write-Output "--- [6/6] G10 PJDL closure ---"
python models/robustness/pjdl_eval.py --model $Candidate `
    --out-prefix "pjdl_zeroday_eval_${Tag}"

# ---- swap tagged reports into the v5 names, verify, always restore --------- #
$pairs = @(
    @("robustness_${Tag}_offline.json",       "robustness_v5_offline.json"),
    @("robustness_${Tag}_ood.json",           "robustness_v5_ood.json"),
    @("deployment_readiness_${Tag}.json",     "deployment_readiness_v5.json"),
    @("custom_attack_eval_${Tag}.json",       "custom_attack_eval_v5.json"),
    @("vripple_specificity_sweep_${Tag}.json","vripple_specificity_sweep_v5.json"),
    @("pjdl_zeroday_eval_${Tag}.json",        "pjdl_zeroday_eval_v5.json")
)
foreach ($p in $pairs) {
    if (-not (Test-Path "$R/$($p[0])")) {
        Write-Output "ABORT: candidate report missing: $R/$($p[0])"
        exit 2
    }
}
try {
    foreach ($p in $pairs) {
        Copy-Item "$R/$($p[1])" "$R/_gauntletbak_$($p[1])" -Force
        Copy-Item "$R/$($p[0])" "$R/$($p[1])" -Force
    }
    Write-Output "--- verify_v5_gates.py (all 10 V5 gates) ---"
    python verify_v5_gates.py
    Write-Output "VERIFY_V5_GATES EXIT: $LASTEXITCODE"
    Write-Output "--- verify_g10_pjdl_closure.py (PJDL 12/12) ---"
    python verify_g10_pjdl_closure.py
    Write-Output "VERIFY_G10_EXIT: $LASTEXITCODE"
    Copy-Item "verify_v5_gates_result.json" "$R/verify_v5_gates_result_${Tag}.json" -Force
}
finally {
    foreach ($p in $pairs) {
        Copy-Item "$R/_gauntletbak_$($p[1])" "$R/$($p[1])" -Force
        Remove-Item "$R/_gauntletbak_$($p[1])" -Force
    }
    # the verifiers overwrite verify_v5_gates_result.json in the repo root with
    # the CANDIDATE verdict; restore the adopted-v5 verdict by re-running them
    # against the (now restored) v5 reports
    python verify_v5_gates.py *> $null
    Write-Output "Restored adopted v5 reports + v5 verdict."
}
Write-Output "=== GAUNTLET DONE tag=$Tag ==="
