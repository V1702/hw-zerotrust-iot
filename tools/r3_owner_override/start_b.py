"""OWNER OVERRIDE (L-05, #6): start R3 Session B from the 2026-12-10 Session A raw, which holds a STOP + owner_override.
Not part of the registration. Runs the registered r3_session code from wt-C36 (HEAD 604691d, clean) unchanged, with one
refusal lifted: the "ended" start rule's STOP clause, for ONE raw only (sha256 RAW_A_SHA256) holding exactly one STOP,
in block 5, immediately followed by its owner_override record. Any other raw A (clean or not) is refused: a clean one uses the registered `start B`.
The launch path also requires ZT_BATCH_NONCE == OE1_NONCE and refuses if any Session B raw already exists (OE-1 is
one-time); a crashed Session B resumes with the registered `resume RAW_B`, which this does not touch. The
end-record requirement and every other rule (manifest, registration, plan, separate day) stay. Raw B gets an
owner_override record right after its start record, so the deviation is visible in the data.

    python start_b.py check RAW_A   # no board, writes nothing: Session B start rules with and without the override
    python start_b.py start RAW_A   # detached Session B run (pid + log under wt-C36/vlsi/reports/), like `start B`
"""
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

WT = Path(os.environ.get("ZT_R3_RUN_CHECKOUT", r"C:\Users\rajan\Documents\PROJECTS\VLSI\wt-C36"))
sys.path.insert(0, str(WT))
import vlsi.r3.host.r3_session as S

RAW_A_SHA256 = "06b6b68d61d1a621087b4ed7f9513207362071896472cb182cca295418d1c025"   # L-04 Session A, PR #101
OE1_NONCE = "f0ca4621b6e48937"
TEXT = "owner override: Session B started from a Session A raw with a STOP (block 5 link loss) + owner_override; not preregistered"
_unpatched_rules = S.A_RULES


def _stop_problem(recs):
    stops = [i for i, r in enumerate(recs) if r["kind"] == "stop"]
    if len(stops) != 1:
        return f"Session A has {len(stops)} STOPs; the override covers exactly one"
    i = stops[0]
    if recs[i].get("block") != 5 or [r["kind"] for r in recs[i + 1:i + 2]] != ["owner_override"]:
        return "Session A's STOP is not the block-5 STOP immediately followed by its owner_override"


def _a_ended_override(recs, hl, raw, reg_sha, scale, today):
    if not recs or recs[-1]["kind"] != "end":
        return "Session A did not end (no end record)"
    if raw is None or hashlib.sha256(Path(raw).read_bytes()).hexdigest() != RAW_A_SHA256:
        return f"Session A has a STOP and is not the approved raw (sha256 {RAW_A_SHA256[:12]}...)"
    return _stop_problem(recs)


def oe1_problems(raw_a):
    """Launch gate, before anything is written or programmed (review on #101/#102)."""
    why = []
    try:
        if hashlib.sha256(Path(raw_a).read_bytes()).hexdigest() != RAW_A_SHA256:
            why.append(f"raw A is not the OE-1 raw (sha256 {RAW_A_SHA256[:12]}...)")
    except OSError as exc:
        why.append(f"raw A unreadable: {exc}")
    if os.environ.get("ZT_BATCH_NONCE") != OE1_NONCE:
        why.append(f"ZT_BATCH_NONCE is not the OE-1 nonce {OE1_NONCE}")
    if used := _oe1_used(None, None, None, None, None, None):
        why.append(used)
    return why


def _oe1_used(recs, hl, raw, reg_sha, scale, today):
    used = [p.name for p in Path(S.DL.REPORTS).glob("r3_sessionB_*.jsonl") if not p.name.endswith(".sha256.jsonl")]
    if used:
        return f"OE-1 is one-time and a Session B raw already exists: {used}; resume it with `r3_session resume`"


def patch():
    # A_RULES run inside the registered single-instance lock, before anything is written: one-time is rechecked there
    S.A_RULES = tuple((n, _a_ended_override if n == "ended" else f) for n, f in _unpatched_rules) + (("oe1_one_time", _oe1_used),)
    orig = S.Recorder.append

    def append(self, rec):
        orig(self, rec)
        if rec.get("kind") == "start" and rec.get("session") == "B":
            orig(self, {"kind": "owner_override", "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "text": TEXT})

    S.Recorder.append = append


def selfcheck():
    end, ovr, res = {"kind": "end"}, {"kind": "owner_override"}, {"kind": "resumed"}
    stop5, stop4 = {"kind": "stop", "block": 5}, {"kind": "stop", "block": 4}
    assert _a_ended_override([{"kind": "start"}, end], None, None, None, None, None)            # clean A: not OE-1's raw
    assert _a_ended_override([stop5, ovr, end], None, None, None, None, None)                   # STOP, raw not the approved one
    assert _stop_problem([stop5, ovr, res, end]) is None
    assert _stop_problem([stop5, stop5, ovr, end]) and _stop_problem([stop5, ovr, stop5, ovr, end])    # review #101
    assert _stop_problem([stop5, res, ovr, end]) and _stop_problem([stop4, ovr, end]) and _stop_problem([stop5, end])
    assert _stop_problem([end])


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
        gate = oe1_problems(raw_a)
        print("OE-1 launch gate:", gate or "OK")
        return 1 if why or gate else 0
    if argv[0] in ("start", "_run") and (why := oe1_problems(raw_a)):
        print("REFUSED (OE-1):", "; ".join(why), flush=True)
        return 2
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
