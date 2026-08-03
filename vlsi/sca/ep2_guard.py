"""md5 guard for the five frozen artefacts (EP2 G3 fine-tune item).

Usage:  python vlsi/sca/ep2_guard.py [label]
Exit 0 only if all five match the pinned values. "exit 0" alone is not evidence:
the script prints every hash it computed.
"""
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FROZEN = {
    "models/trained/zerotrust_ai_v1.h5": "9a2f8f4b8f077e65ad695253a8fc908a",
    "models/trained/zerotrust_ai_v5.h5": "ed267812f9e67ba38bb8923175a4759e",
    "models/trained/zerotrust_ai_v5.tflite": "faf9e42389e55fb69abab881d2ef242a",
    "models/trained/zerotrust_ai_v6.h5": "9379447d2f3aad9d366f64db994389df",
    "models/trained/zerotrust_ai_v6.tflite": "764bee4e271d76384965df242c65b5b2",
}


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    label = sys.argv[1] if len(sys.argv) > 1 else "guard"
    ok = True
    print("MD5 GUARD [%s]" % label)
    for rel, want in FROZEN.items():
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            print("  MISSING  %s" % rel)
            ok = False
            continue
        got = md5(p)
        flag = "OK  " if got == want else "DRIFT"
        if got != want:
            ok = False
        print("  %s %s  %s" % (flag, got, rel))
    print("RESULT: %s" % ("ALL FIVE UNCHANGED" if ok else "*** DRIFT DETECTED ***"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
