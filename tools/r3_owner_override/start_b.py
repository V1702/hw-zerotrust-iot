"""OWNER OVERRIDE (L-05, #6): start R3 Session B from the 2026-12-10 Session A raw, which holds a STOP + owner_override.
Not part of the registration. Runs the registered r3_session code from wt-C36 (HEAD 604691d, clean) unchanged, with one
refusal lifted: the "ended" start rule's STOP clause, and only when every STOP in raw A is IMMEDIATELY followed by its
own owner_override record (one override per STOP). The end-record requirement and every other rule (manifest, registration, plan, separate day) stay. Raw B gets an
owner_override record right after its start record, so the deviation is visible in the data.

    python start_b.py check RAW_A   # no board, writes nothing: Session B start rules with and without the override
    python start_b.py start RAW_A   # detached Session B run (pid + log under wt-C36/vlsi/reports/), like `start B`
"""
import os
import subprocess
import sys
import time
from pathlib import Path

WT = Path(os.environ.get("ZT_R3_RUN_CHECKOUT", r"C:\Users\rajan\Documents\PROJECTS\VLSI\wt-C36"))
sys.path.insert(0, str(WT))
import vlsi.r3.host.r3_session as S

TEXT = "owner override: Session B started from a Session A raw with a STOP (block 5 link loss) + owner_override; not preregistered"
_unpatched_rules = S.A_RULES


def _a_ended_override(recs, hl, raw, reg_sha, scale, today):
    if not recs or recs[-1]["kind"] != "end":
        return "Session A did not end (no end record)"
    kinds = [r["kind"] for r in recs]
    if any(k == "stop" and kinds[i + 1:i + 2] != ["owner_override"] for i, k in enumerate(kinds)):
        return "Session A has a STOP not immediately followed by its own owner_override"


def patch():
    S.A_RULES = tuple((n, _a_ended_override if n == "ended" else f) for n, f in _unpatched_rules)
    orig = S.Recorder.append

    def append(self, rec):
        orig(self, rec)
        if rec.get("kind") == "start" and rec.get("session") == "B":
            orig(self, {"kind": "owner_override", "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "text": TEXT})

    S.Recorder.append = append


def selfcheck():
    end, stop, ovr = {"kind": "end"}, {"kind": "stop"}, {"kind": "owner_override"}
    r = lambda recs: _a_ended_override(recs, None, None, None, None, None)
    assert r([{"kind": "start"}, end]) is None
    assert r([stop, ovr, end]) is None
    assert r([stop, end]) and r([ovr, stop, end]) and r([stop, ovr]) and r([])
    assert r([stop, stop, ovr, end]) and r([stop, {"kind": "resumed"}, ovr, end])     # review #101: one marker, two STOPs


def main(argv):
    if len(argv) != 2 or argv[0] not in ("check", "start", "_run"):
        print(__doc__)
        return 2
    selfcheck()
    raw_a = Path(argv[1]).resolve()
    today = time.strftime("%Y-%m-%d")
    if argv[0] == "check":
        reg = S.registration_sha()
        print("registered rules:", S.session_a_problems(raw_a, reg, 1.0, today) or "OK")
        patch()
        why = S.session_a_problems(raw_a, reg, 1.0, today)
        print("with override:   ", why or "OK")
        return 1 if why else 0
    if argv[0] == "start":                    # detached child re-runs this file, so the patch is in the child too
        log = S.DL.REPORTS / f"r3_session_override_B_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.log"
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        with open(log, "a") as out:           # the child holds its own handle
            p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_run", str(raw_a)], cwd=WT, stdout=out,
                                 stderr=subprocess.STDOUT, creationflags=flags, start_new_session=sys.platform != "win32")
        print({"pid": p.pid, "log": str(log)})
        return 0
    patch()
    return S.main(["run", "B", str(raw_a)])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
