"""E3: full 10-gate + PJDL-closure screen of the ep2 checkpoint.

`verify_v5_gates.py` reads FIXED `robustness_v5_*` filenames, so screening a
candidate necessarily overwrites committed evidence. Every tracked report and
verifier-result file is therefore backed up here and restored in a finally block
(copy back AND `git checkout --`), on top of the deployed-artefact guard.

E1 already produced ep2's offline / ssem / vripple / pjdl reports at canonical
settings; those are copied into the v5 filenames rather than recomputed (the PGD
battery alone is ~20 min). Only the OOD and readiness reports are new work.

NOTHING IS ADOPTED. This measures; it does not promote.

    python vlsi/sca/ep2_e3_fullgates.py <CKPT> <SRC_TAG> <BACKUP_DIR>
"""
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPORTS = os.path.join(ROOT, "models", "robustness", "reports")
GUARD = os.path.join(ROOT, "vlsi", "sca", "ep2_deployed_guard.py")
H5 = "models/trained/zerotrust_ai_v5.h5"

# tracked files the verifiers read or write, all clobbered by a candidate screen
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

# E1 outputs -> the v5 filenames the verifiers insist on
REUSE = {
    "robustness_%s_offline.json": "robustness_v5_offline.json",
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
    print(((p.stdout or "") + (p.stderr or ""))[-6000:], flush=True)
    print("--- exit %d in %.1fs ---" % (p.returncode, time.time() - t), flush=True)
    if check and p.returncode != 0:
        raise SystemExit("STEP FAILED: %s (exit %d)" % (label, p.returncode))
    return p.returncode


def main():
    ckpt, src_tag, bdir = sys.argv[1], sys.argv[2], sys.argv[3]
    rdir = os.path.join(bdir, "reports")
    os.makedirs(rdir, exist_ok=True)

    print("=== backing up %d tracked report/result files ===" % len(TRACKED))
    for rel in TRACKED:
        shutil.copy2(os.path.join(ROOT, rel),
                     os.path.join(rdir, os.path.basename(rel)))
        print("  backed up %s" % rel)

    try:
        sh(["models/train_model_v5.py", "--stage", "calib", "--ckpt", ckpt,
            "--temperature", "0.25"], "1/4 calib ep2 into deployed h5")

        for src, dst in REUSE.items():
            shutil.copy2(os.path.join(REPORTS, src % src_tag),
                         os.path.join(REPORTS, dst))
            print("  reused %s -> %s" % (src % src_tag, dst))

        sh(["models/robustness/evaluate_ood.py", "--model", H5,
            "--out", "models/robustness/reports/robustness_v5_ood.json",
            "--plot-prefix", "ep2ftE3_",
            "--evidence-fname", "ood_evidence_ep2ftE3.npz"], "2/4 OOD (G4/G5)")

        sh(["models/robustness/deployment_readiness.py", "--model", H5,
            "--out", "models/robustness/reports/deployment_readiness_v5.json",
            "--plot-prefix", "ep2ftE3_",
            "--prior-offline", "robustness_v4_offline.json",
            "--prior-ood", "robustness_v4_ood.json"], "3/4 readiness (G6/G7)")

        rc_gates = sh(["verify_v5_gates.py"], "4a/4 verify_v5_gates", check=False)
        rc_pjdl = sh(["verify_g10_pjdl_closure.py"], "4b/4 verify_g10_pjdl_closure",
                     check=False)
        print("\n=== E3 VERDICT: verify_v5_gates exit %d | verify_g10_pjdl_closure "
              "exit %d ===" % (rc_gates, rc_pjdl), flush=True)

        # keep ep2's verifier verdicts before they are reverted
        for rel in ("verify_v5_gates_result.json",
                    "verify_g10_pjdl_closure_result.json"):
            shutil.copy2(os.path.join(ROOT, rel),
                         os.path.join(REPORTS, "ep2ftE3_" + os.path.basename(rel)))
    finally:
        print("\n########## RESTORING ##########", flush=True)
        for rel in TRACKED:
            shutil.copy2(os.path.join(rdir, os.path.basename(rel)),
                         os.path.join(ROOT, rel))
        subprocess.run(["git", "checkout", "--"] + TRACKED, cwd=ROOT, check=False)
        print("  %d tracked report/result files restored" % len(TRACKED))
        r = subprocess.run([sys.executable, GUARD, "restore", bdir], cwd=ROOT,
                           capture_output=True, text=True)
        print(r.stdout + r.stderr, flush=True)


if __name__ == "__main__":
    main()
