"""Real-gate screen of one v5-lineage checkpoint (EP2 G3 fine-tune item).

Reproduces the ENG_NOTES "REAL-GATE RE-SCREEN" recipe exactly:

  1. models/train_model_v5.py --stage calib --ckpt <CKPT> --temperature 0.25
     (this WRITES the deployed v5 artefacts -- that is why the guard exists)
  2. spread_spectrum_eval.py      -> G9 single-trace + campaign
  3. pjdl_eval.py                 -> PJDL single/campaign + p-e VRIPPLE
  4. vripple_specificity.py       -> VRIPPLE sweep / pure-benign FP
  5. evaluate_robustness.py       -> acc8 + PGD@0.1 detection-scoped evasion

The deployed artefacts are ALWAYS restored in a finally block, whatever happens.
No `&`, no background shells: this process owns the whole sequence.

    python vlsi/sca/ep2_screen.py <CKPT> <TAG> <BACKUP_DIR> [--temperature T]
"""
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPORTS = os.path.join(ROOT, "models", "robustness", "reports")
GUARD = os.path.join(ROOT, "vlsi", "sca", "ep2_deployed_guard.py")
H5 = "models/trained/zerotrust_ai_v5.h5"


def sh(args, label):
    print("\n########## %s ##########" % label, flush=True)
    print("+ " + " ".join(args), flush=True)
    t = time.time()
    p = subprocess.run([sys.executable] + args, cwd=ROOT,
                       capture_output=True, text=True,
                       env=dict(os.environ, PYTHONPATH="."))
    out = (p.stdout or "") + (p.stderr or "")
    print(out[-4000:], flush=True)
    print("--- exit %d in %.1fs ---" % (p.returncode, time.time() - t), flush=True)
    if p.returncode != 0:
        raise SystemExit("STEP FAILED: %s (exit %d)" % (label, p.returncode))
    return out


def main():
    ckpt, tag, bdir = sys.argv[1], sys.argv[2], sys.argv[3]
    temp = "0.25"
    if "--temperature" in sys.argv:
        temp = sys.argv[sys.argv.index("--temperature") + 1]

    try:
        sh(["models/train_model_v5.py", "--stage", "calib", "--ckpt", ckpt,
            "--temperature", temp], "1/5 calib %s" % tag)
        sh(["models/robustness/spread_spectrum_eval.py", "--model", H5,
            "--out-prefix", "custom_attack_eval_%s" % tag], "2/5 G9 %s" % tag)
        sh(["models/robustness/pjdl_eval.py", "--model", H5,
            "--out-prefix", "pjdl_zeroday_eval_%s" % tag], "3/5 PJDL+p-e %s" % tag)
        sh(["models/robustness/vripple_specificity.py", "--model", H5,
            "--out-prefix", "vripple_specificity_sweep_%s" % tag],
           "4/5 VRIPPLE %s" % tag)
        sh(["models/robustness/evaluate_robustness.py", "--model", H5,
            "--out", "models/robustness/reports/robustness_%s_offline.json" % tag,
            "--plot-prefix", "%s_" % tag], "5/5 PGD battery %s" % tag)
    finally:
        print("\n########## RESTORING DEPLOYED ARTEFACTS ##########", flush=True)
        r = subprocess.run([sys.executable, GUARD, "restore", bdir],
                           cwd=ROOT, capture_output=True, text=True)
        print(r.stdout + r.stderr, flush=True)

    # ---- collect the five numbers ----
    def rd(name):
        p = os.path.join(REPORTS, name)
        return json.load(open(p)) if os.path.exists(p) else None

    rob = rd("robustness_%s_offline.json" % tag)
    pj = rd("pjdl_zeroday_eval_%s.json" % tag)
    g9 = rd("custom_attack_eval_%s.json" % tag)
    summary = {"tag": tag, "ckpt": ckpt, "temperature": float(temp)}
    if rob:
        summary["acc8"] = rob["baseline"]["single_trace_accuracy"]
        summary["eval_seed"] = rob["config"]["eval_seed"]
        summary["eval_per_class"] = rob["config"]["eval_per_class"]
        pgd = rob["evasion_whitebox"]["pgd"]["0.1"]
        # BOTH keys: the gate reads _detection (amended 2026-07-21); the ENG_NOTES
        # re-screen table predates that amendment and is on the legacy key.
        summary["pgd_0.1_detection"] = pgd.get("evasion_success_rate_detection")
        summary["pgd_0.1_legacy"] = pgd.get("evasion_success_rate")
    if pj:
        summary.update(pj["verdict"])
    if g9:
        summary["g9"] = {k: v for k, v in g9.items()
                         if "detect" in str(k).lower() or "rate" in str(k).lower()}

    outp = os.path.join(REPORTS, "ep2ft_screen_%s.json" % tag)
    open(outp, "w").write(json.dumps(summary, indent=2))
    print("\n=== SCREEN SUMMARY %s ===" % tag, flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    print("written: %s" % outp, flush=True)


if __name__ == "__main__":
    main()
