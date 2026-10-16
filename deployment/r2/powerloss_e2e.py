"""R2 FU1 (in the gateway container): EMULATED POWER LOSS on the REVOKED path.

TIER: SW-MEASURED (emulated power loss) -- the strict POSIX durability model of
``deployment/r2/powerloss/plshim.c``, not a real power cut.

    python -m deployment.r2.powerloss_e2e drive '<spec-json>'   (one crash point)
    python -m deployment.r2.powerloss_e2e verify '<spec-json>'  (after the power cycle)

``drive`` (shim armed, /etc/ld.so.preload => EVERY process in the container):
SoftHSM token + bystander + target enrolled through the production calls, then the
disk is declared clean (baseline: everything durable), then the crash is armed on
the N-th monitored mutating op AFTER the REVOKED path starts, then the real
``ResponseEngine`` revokes the target. The op either crashes the machine (that
process and every later one touching a monitored path is SIGKILLed) or the path
completes. Then THE POWER LOSS: ``plctl restore`` rebuilds /pki, /broker-certs and
/state from the durable record only. Offset 0 = no crash (the count run).

The host (``run_powerloss_e2e.py``) then restarts the broker (it lost power too) and
runs ``verify`` in a NEW container: production start-up (``gateway.startup.bootstrap``
incl. ``recover_revocations``) and the checks of ``crash_e2e.child_verify``:
(a) broker refuses the serial, (b) the next re-issue (openssl from the ledger, and the
gateway's own publish) contains it, (c) device REVOKED / keys gone / cannot auth, plus
(d) the ledger has it and (e) an ACKED revocation is never lost.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("SOFTHSM2_CONF", "/state/softhsm2.conf")   # tokens are on the path
os.environ.setdefault("ZT_R2_SQLITE", "/state/r2.db")

from deployment.r2 import crash_e2e as X                         # noqa: E402  (H + Lite + verify)

H = X.H
PL = Path(__file__).resolve().parent / "powerloss"
OUT = H.OUT / "powerloss"
TARGET = "pl-target"
# acked-then-crash: right after TARGET's ack (no wait for durability) the gateway goes on
# revoking these, so every crash point in that tail lands AFTER an ack was sent
FOLLOW = [("pl-target2", "10.7.2.2"), ("pl-target3", "10.7.3.2")]


def say(**kv) -> None:
    print("@@" + json.dumps(kv, default=str), flush=True)


def plctl(*a: str) -> dict:
    env = {**os.environ, "PLSHIM_BYPASS": "1"}
    p = subprocess.run([sys.executable, str(PL / "plctl.py"), *a], env=env,
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"plctl {a}: {p.stderr[-800:]}")
    return json.loads(p.stdout)


def ops_now() -> int:
    """The shared op counter, read IN-PROCESS (a plctl subprocess takes ~50 ms,
    long enough for the background fsync to finish and mislabel the ack)."""
    import mmap
    import struct
    with open("/plshadow/ctl", "rb") as fh:
        m = mmap.mmap(fh.fileno(), 8, access=mmap.ACCESS_READ)
        try:
            return struct.unpack("<q", m[:8])[0]
        finally:
            m.close()


def _softhsm() -> dict:
    Path("/state/tokens").mkdir(parents=True, exist_ok=True)
    Path("/state/softhsm2.conf").write_text(
        "directories.tokendir = /state/tokens\nobjectstore.backend = file\n"
        "log.level = ERROR\n")
    return H.init_softhsm()


# --------------------------------------------------------------------------- #
# drive: one crash point
# --------------------------------------------------------------------------- #
def child_drive(spec: dict) -> int:
    """Runs in its OWN process (shimmed): enrol, baseline, arm, revoke."""
    from types import SimpleNamespace
    from core.ai_defense.attack_classifier import AttackType
    from core.zerotrust.consensus import Verdict
    from core.zerotrust.trust_state import TrustState
    gw = X.Lite()
    by = X.enrol(gw, "crash-bystander", "10.7.0.2")
    serial = X.enrol(gw, TARGET, "10.7.1.2")
    follow = {d: X.enrol(gw, d, ip) for d, ip in FOLLOW}
    say(event="enrolled", serial=serial, bystander_serial=by, follow_serials=follow,
        baseline_accepted=X._accepted(X._probe(TARGET)),
        bystander_accepted=X._accepted(X._probe("crash-bystander")))
    gw.identity.wait_durable(30.0)
    say(event="baseline", **plctl("snapshot"))          # the disk is clean HERE
    verdict = Verdict(TARGET, True, True, 10, 100, 0, 0.0, TrustState.REVOKED, ["powerloss"])
    clf = SimpleNamespace(attack_type=next(iter(AttackType)).name)
    st = plctl("arm", str(spec["offset"])) if spec["offset"] else plctl("state")
    say(event="start", ops=st["ops"], crash_at=st["crash_at"])
    t0 = time.perf_counter_ns()
    res = gw.resp._handle_consensus(TARGET, clf, verdict, t0)
    t1 = time.perf_counter_ns()
    ack_ops = ops_now()
    # the ACK leaves the gateway HERE (the caller's return). stdout is the
    # operator's side of the wire: it is not on a monitored path and survives.
    say(event="ack", ops=ack_ops, state=res.trust_state,
        success=res.success, ack_ms=(t1 - t0) / 1e6)
    for dev, _ip in FOLLOW:                             # the post-ack workload
        v2 = Verdict(dev, True, True, 10, 100, 0, 0.0, TrustState.REVOKED, ["powerloss"])
        r2 = gw.resp._handle_consensus(dev, clf, v2, time.perf_counter_ns())
        say(event=f"ack:{dev}", ops=ops_now(), state=r2.trust_state, success=r2.success)
    gw.resp.wait_crl(30.0)                             # R3: the CRL lands after the ack
    ok = gw.identity.wait_durable(30.0)
    say(event="durable", ok=ok, ops=ops_now(),
        durable_ms=(time.perf_counter_ns() - t0) / 1e6)
    return 0


def drive(spec: dict) -> int:
    R: dict = {"spec": spec, "git_sha": os.environ.get("ZT_R1_GIT_SHA"),
               "tier": "SW-MEASURED (emulated power loss)"}
    try:
        Path("/state").mkdir(exist_ok=True)
        R["init"] = plctl("init")
        R["softhsm"] = _softhsm()
        p = subprocess.run([sys.executable, "-m", "deployment.r2.powerloss_e2e", "child",
                            json.dumps(spec)], capture_output=True, text=True,
                           timeout=300, cwd="/repo")
        R["child_rc"] = p.returncode
        R["events"] = [json.loads(ln[2:]) for ln in p.stdout.splitlines() if ln.startswith("@@")]
        if p.returncode not in (0, -9):
            R["child_stderr"] = p.stderr[-3000:]
        R["state_at_crash"] = plctl("state")
        R["crashed"] = bool(R["state_at_crash"]["crashed"])
        R["oplog"] = Path("/plshadow/oplog").read_text().splitlines()
        R["restore"] = plctl("restore")                     # THE POWER LOSS
    except Exception as exc:                                # noqa: BLE001 -- recorded
        import traceback
        R["harness_error"] = f"{type(exc).__name__}: {exc}"
        R["traceback"] = traceback.format_exc()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"drive_{spec['tag']}.json").write_text(json.dumps(R, indent=1, default=str))
    print(json.dumps({k: R.get(k) for k in ("child_rc", "crashed", "harness_error")}))
    return 0 if "harness_error" not in R else 2


# --------------------------------------------------------------------------- #
# verify: after the power cycle (new container, shim inert: no control block)
# --------------------------------------------------------------------------- #
def expectations(targets: list[dict]) -> list[dict]:
    """targets: [{dev, serial, acked}] -> + the before-start traces and the expectation:
    an ACKED revocation must be fully in force after the power loss; an un-acked one may
    be either fully in force (if any trace of it is durable) or fully absent."""
    from core.zerotrust.revocation_ledger import RevocationLedger
    led = RevocationLedger(X.LEDGER)
    pub = X._serials_in(X.AUTH_CRL) if X.AUTH_CRL.exists() else set()
    cpy = X._serials_in(X.BROKER_COPY) if X.BROKER_COPY.exists() else set()
    out = []
    for t in targets:
        r = dict(t)
        r["ledger_before_start"] = led.is_revoked(t["serial"])
        r["published_crl_before_start"] = t["serial"] in pub
        r["broker_copy_before_start"] = t["serial"] in cpy
        r["expect_revoked"] = bool(t["acked"] or r["ledger_before_start"]
                                   or r["published_crl_before_start"]
                                   or r["broker_copy_before_start"])
        out.append(r)
    return out


def verify_targets(targets: list[dict]) -> dict:
    """ONE production start-up (crash_e2e child verify_multi) + per-target checks.
    pass = every target meets its expectation and no ACKED revocation is lost."""
    from core.zerotrust.revocation_ledger import RevocationLedger
    ts = expectations(targets)
    pairs = [[t["dev"], t["expect_revoked"]] for t in ts]
    p = subprocess.run([sys.executable, "-m", "deployment.r2.crash_e2e", "child",
                        "verify_multi", json.dumps(pairs)],
                       capture_output=True, text=True, timeout=1800, cwd="/repo")
    evs = [json.loads(ln[2:]) for ln in p.stdout.splitlines() if ln.startswith("@@")]
    vm = next((e for e in evs if e.get("event") == "verify_multi"), None)
    R: dict = {"targets": ts, "verify_rc": p.returncode, "verify_multi": vm}
    if vm is None:
        R["verify_stderr"] = p.stderr[-3000:]
        R["pass"] = False
        return R
    led = RevocationLedger(X.LEDGER)
    for t, v in zip(ts, vm["results"]):
        t["verify"] = v
        t["ledger_after_start"] = led.is_revoked(t["serial"])
        t["acked_not_lost"] = (not t["acked"]) or bool(v.get("pass") and t["ledger_after_start"])
        t["pass"] = bool(v.get("pass")) and t["acked_not_lost"] and (
            t["ledger_after_start"] if t["expect_revoked"] else True)
    R["bystander_accepted"] = all(v.get("bystander_accepted") for v in vm["results"])
    R["acked_lost"] = [t["dev"] for t in ts if not t["acked_not_lost"]]
    R["pass"] = all(t["pass"] for t in ts)
    return R


def verify(spec: dict) -> int:
    d = json.loads((OUT / f"drive_{spec['tag']}.json").read_text())
    ev = {e["event"]: e for e in d.get("events", [])}
    en = ev.get("enrolled", {})
    R: dict = {"spec": spec, "acked": "ack" in ev, "durable_reported": "durable" in ev,
               "crashed": d.get("crashed")}
    try:
        if en.get("serial") is None:
            raise RuntimeError("target never enrolled in the drive run")
        targets = [{"dev": TARGET, "serial": en["serial"], "acked": "ack" in ev}]
        targets += [{"dev": dv, "serial": en["follow_serials"][dv], "acked": f"ack:{dv}" in ev}
                    for dv, _ip in FOLLOW]
        R["serial"] = en["serial"]
        R.update(verify_targets(targets))
        t0 = R["targets"][0]
        R["expect_revoked"] = t0["expect_revoked"]
        R["verify"] = t0.get("verify")
        R["d_ledger_has_it_after_start"] = t0.get("ledger_after_start")
        R["e_acked_not_lost"] = not R.get("acked_lost")
    except Exception as exc:                                # noqa: BLE001 -- recorded
        import traceback
        R["harness_error"] = f"{type(exc).__name__}: {exc}"
        R["traceback"] = traceback.format_exc()
        R["pass"] = False
    (OUT / f"verify_{spec['tag']}.json").write_text(json.dumps(R, indent=1, default=str))
    print(json.dumps({k: R.get(k) for k in ("acked", "expect_revoked", "pass",
                                            "harness_error")}))
    return 0


def main(argv: list[str]) -> int:
    mode = argv[0]
    if mode == "child":
        return child_drive(json.loads(argv[1]))
    spec = json.loads(argv[1])
    return {"drive": drive, "verify": verify}[mode](spec)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
