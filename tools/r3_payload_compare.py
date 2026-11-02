"""R3 A-R3-7 v3 batch check (RC-R3-8): each result's payload is the whole file minus git_sha and
batch_nonce, nothing else excluded. Joint OC and spread query must equal the results of record;
mutations must be all_ok with every case; two mutation runs of one batch must be identical.

    python tools/r3_payload_compare.py <head7> <nonce>      exit 0 PASS, 1 STOP
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
STAMP = ("git_sha", "batch_nonce")
REQUIRED = {
    "joint_oc": "9b671790000a40547b3d3a450644f3011aeeaa25ea9d2f8526ddea0e99a71ce1",
    "spread_query": "a89bb5b72856c0873e1d9e9647e885b19967d612b9a5dcaa2ccfbf1dfc078cf1",
    "oc_sha256": "ca3bbddb27fe65d581b2b44ca359f00f8fbda32c8489d1983b3161bf94e0fae1",
}
N_CASES = 34
NEW_CASES = {"stamp_planted_git_failure_writes_nothing", "stamp_good_head_accepted", "head_moved_during_leg"}


def payload(d: dict) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in d.items() if k not in STAMP}, sort_keys=True).encode()).hexdigest()


def batch_files(rdir: Path, h: str, nonce: str, step: str) -> list[tuple[Path, dict]]:
    out = []
    for f in sorted(rdir.glob(f"{h}_*_drift_{step}.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("batch_nonce") == nonce:
            if not (len(d.get("git_sha", "")) == 40 and d["git_sha"].startswith(h)):
                raise ValueError(f"{f}: git_sha {d.get('git_sha')!r} is not a 40-hex SHA of {h}")
            out.append((f, d))
    return out


def check(rdir: Path, h: str, nonce: str, want: dict = REQUIRED, n_cases: int = N_CASES,
          new_cases: set = NEW_CASES) -> tuple[bool, list[str]]:
    ok, log = True, []
    for step in ("joint_oc", "spread_query"):
        got = batch_files(rdir, h, nonce, step)
        if len(got) != 1:
            return False, log + [f"{step}: {len(got)} files of this batch, want 1"]
        f, d = got[0]
        p = payload(d)
        log.append(f"{step}: {f.name} payload {p} {'MATCH' if p == want[step] else 'MISMATCH'}")
        ok &= p == want[step]
        if step == "joint_oc":
            log.append(f"  oc_sha256 {d.get('oc_sha256')} runnable {d.get('decision', {}).get('runnable')}")
            ok &= d.get("oc_sha256") == want["oc_sha256"]
    muts = batch_files(rdir, h, nonce, "mutations")
    if not muts:
        return False, log + ["mutations: no file of this batch"]
    for f, d in muts:
        bad = sorted(k for k, v in d["cases"].items() if not v.get("ok"))
        log.append(f"mutations: {f.name} payload {payload(d)} all_ok {d.get('all_ok')} cases {len(d['cases'])} "
                   f"not ok {bad} new present {new_cases <= set(d['cases'])}")
        ok &= d.get("all_ok") is True and len(d["cases"]) == n_cases and new_cases <= set(d["cases"]) and not bad
    if len(muts) >= 2:
        same = len({payload(d) for _, d in muts}) == 1
        log.append(f"determinism, {len(muts)} mutation runs: {'IDENTICAL' if same else 'DIFFER'}")
        ok &= same
    return ok, log


def main(argv: list[str]) -> int:
    ok, log = check(REPO / "results" / "r3", *argv[:2])
    print("\n".join(log))
    print("REQUIRED:", "PASS" if ok else "STOP")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
