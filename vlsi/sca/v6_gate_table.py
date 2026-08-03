"""Measure the DEPLOYED v6 on the full gate path, for a per-gate table.

v6 is only ever evaluated here -- no `--stage calib`, so the deployed h5 is never
written and nothing is clobbered by the evaluators themselves. The verifiers do
insist on `robustness_v5_*` filenames, so that last step copies v6's reports into
those names, runs the verifiers, and restores in a `finally` (copy + git checkout).

    python vlsi/sca/v6_gate_table.py <BACKUP_DIR>
"""
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPORTS = os.path.join(ROOT, "models", "robustness", "reports")
H5 = "models/trained/zerotrust_ai_v6.h5"
TAG = "v6live"

TRACKED = [
    "models/robustness/reports/robustness_v5_offline.json",
    "models/robustness/reports/robustness_v5_ood.json",
    "models/robustness/reports/deployment_readiness_v5.json",
    "models/robustness/reports/custom_attack_eval_v5.json",
    "models/robustness/reports/vripple_specificity_sweep_v5.json",
    "models/robustness/reports/pjdl_zeroday_eval_v5.json",
    "verify_v5_gates_result.json",
    "verify_g10_pjdl_closure_result.json",
]

MAP = {
    "robustness_%s_offline.json": "robustness_v5_offline.json",
    "robustness_%s_ood.json": "robustness_v5_ood.json",
    "deployment_readiness_%s.json": "deployment_readiness_v5.json",
    "custom_attack_eval_%s.json": "custom_attack_eval_v5.json",
    "vripple_specificity_sweep_%s.json": "vripple_specificity_sweep_v5.json",
    "pjdl_zeroday_eval_%s.json": "pjdl_zeroday_eval_v5.json",
}


def sh(args, label, check=True):
    print("\n########## %s ##########" % label, flush=True)
    print("+ " + " ".join(args), flush=True)
    t = time.time()
    p = subprocess.run([sys.executable] + args, cwd=ROOT, capture_output=True,
                       text=True, env=dict(os.environ, PYTHONPATH="."))
    print(((p.stdout or "") + (p.stderr or ""))[-7000:], flush=True)
    print("--- exit %d in %.1fs ---" % (p.returncode, time.time() - t), flush=True)
    if check and p.returncode != 0:
        raise SystemExit("STEP FAILED: %s" % label)
    return p.returncode


def main():
    bdir = sys.argv[1]
    rdir = os.path.join(bdir, "v6reports")
    os.makedirs(rdir, exist_ok=True)

    # --- evaluate v6 into v6-named reports: clobbers nothing ---
    sh(["models/robustness/evaluate_robustness.py", "--model", H5,
        "--out", "models/robustness/reports/robustness_%s_offline.json" % TAG,
        "--plot-prefix", "%s_" % TAG], "1/6 PGD battery + acc8 (v6)")
    sh(["models/robustness/evaluate_ood.py", "--model", H5,
        "--out", "models/robustness/reports/robustness_%s_ood.json" % TAG,
        "--plot-prefix", "%s_" % TAG,
        "--evidence-fname", "ood_evidence_%s.npz" % TAG], "2/6 OOD (v6)")
    sh(["models/robustness/deployment_readiness.py", "--model", H5,
        "--out", "models/robustness/reports/deployment_readiness_%s.json" % TAG,
        "--plot-prefix", "%s_" % TAG,
        "--prior-offline", "robustness_v4_offline.json",
        "--prior-ood", "robustness_v4_ood.json"], "3/6 readiness (v6)")
    sh(["models/robustness/spread_spectrum_eval.py", "--model", H5,
        "--out-prefix", "custom_attack_eval_%s" % TAG], "4/6 G9 (v6)")
    sh(["models/robustness/pjdl_eval.py", "--model", H5,
        "--out-prefix", "pjdl_zeroday_eval_%s" % TAG], "5/6 PJDL + p-e (v6)")
    sh(["models/robustness/vripple_specificity.py", "--model", H5,
        "--out-prefix", "vripple_specificity_sweep_%s" % TAG], "6/6 VRIPPLE (v6)")

    # --- verifiers, which hardcode the v5 filenames ---
    for rel in TRACKED:
        shutil.copy2(os.path.join(ROOT, rel), os.path.join(rdir, os.path.basename(rel)))
    try:
        for src, dst in MAP.items():
            shutil.copy2(os.path.join(REPORTS, src % TAG), os.path.join(REPORTS, dst))
        sh(["verify_v5_gates.py"], "verify_v5_gates on v6", check=False)
        sh(["verify_g10_pjdl_closure.py"], "verify_g10_pjdl_closure on v6", check=False)
        for rel in ("verify_v5_gates_result.json",
                    "verify_g10_pjdl_closure_result.json"):
            shutil.copy2(os.path.join(ROOT, rel),
                         os.path.join(REPORTS, "%s_" % TAG + os.path.basename(rel)))
    finally:
        print("\n########## RESTORING ##########", flush=True)
        for rel in TRACKED:
            shutil.copy2(os.path.join(rdir, os.path.basename(rel)),
                         os.path.join(ROOT, rel))
        subprocess.run(["git", "checkout", "--"] + TRACKED, cwd=ROOT, check=False)
        print("  %d tracked files restored" % len(TRACKED), flush=True)


if __name__ == "__main__":
    main()
