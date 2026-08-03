"""Backup / restore the SIX deployed v5 artefacts that `--stage calib|adv` clobbers.

    python vlsi/sca/ep2_deployed_guard.py backup   <backup_dir>
    python vlsi/sca/ep2_deployed_guard.py restore  <backup_dir>
    python vlsi/sca/ep2_deployed_guard.py check    <backup_dir>

`restore` copies the backup back AND runs `git checkout --` on every tracked path,
because a `cp` of the h5 alone does not cover the tflite (ENG_NOTES: missed once,
caught only by `git status`).
"""
import hashlib
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Everything `finalize()` writes (train_model_v5.py:391-492) plus the two report
# plots evaluate_robustness rewrites.
CLOBBERED = [
    "models/trained/zerotrust_ai_v5.h5",
    "models/trained/zerotrust_ai_v5.tflite",
    "models/trained/training_report_v5.json",
    "models/trained/model_metadata_v5.json",
    "models/trained/confusion_matrix_v5.png",
    "models/trained/training_curves_v5.png",
]


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    action, bdir = sys.argv[1], sys.argv[2]
    os.makedirs(bdir, exist_ok=True)

    if action == "backup":
        for rel in CLOBBERED:
            src = os.path.join(ROOT, rel)
            dst = os.path.join(bdir, os.path.basename(rel))
            shutil.copy2(src, dst)
            print("  backed up %s  %s" % (md5(src), rel))
        print("BACKUP OK -> %s" % bdir)
        return 0

    if action == "check":
        bad = 0
        for rel in CLOBBERED:
            cur = md5(os.path.join(ROOT, rel))
            ref = md5(os.path.join(bdir, os.path.basename(rel)))
            state = "OK   " if cur == ref else "DRIFT"
            if cur != ref:
                bad += 1
            print("  %s %s  %s" % (state, cur, rel))
        print("CHECK: %d of %d drifted" % (bad, len(CLOBBERED)))
        return 1 if bad else 0

    if action == "restore":
        for rel in CLOBBERED:
            shutil.copy2(os.path.join(bdir, os.path.basename(rel)),
                         os.path.join(ROOT, rel))
        subprocess.run(["git", "checkout", "--"] + CLOBBERED, cwd=ROOT, check=False)
        for rel in CLOBBERED:
            print("  restored %s  %s" % (md5(os.path.join(ROOT, rel)), rel))
        print("RESTORE OK")
        return 0

    print("unknown action %r" % action)
    return 2


if __name__ == "__main__":
    sys.exit(main())
