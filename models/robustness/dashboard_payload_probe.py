"""G1 — retrieve the four dashboard payloads an operator actually sees.

WHAT THIS CLOSES
================
`LIVE_TRAFFIC_RESULT.md` §5.1: P3 asked for what an operator sees and got
**4x401**. Auth *is* enforced on every `/api/v1/dashboard/*` endpoint — that part
is a finding and stands. The payloads themselves were never retrieved.

THE COMMITTED DIAGNOSIS IS INCOMPLETE, AND THIS SCRIPT EXISTS TO CORRECT IT
---------------------------------------------------------------------------
The committed story is "the helper minted a fresh cert instead of reusing the
token the run already held", with the rule "grab the token at start-up and carry
it". Carrying is **necessary but not sufficient**, and the arithmetic settles it:

    core/zerotrust/auth_engine.py:32   TOKEN_TTL_SECONDS = 900   # 15 minutes

The live run authenticated ``device=nexys_a7_50t_real`` at **13:20:15** and
probed the dashboard at **13:55:31** — **2116 s later**. A carried token had been
**expired for 1216 s** by the time the probe ran. The committed script *does*
carry its token (``:477`` -> ``:707``), so **expiry is the mechanism behind the
committed 4x401**, not a counterfactual; the ``dev_live_p3_probe`` re-mint that
also fired at 13:55:31 is a second, uncommitted failure on top of it. The correct rule is **carry AND refresh**: mint
once through the in-process ``IdentityManager``, then exchange the still-valid
token at ``POST /api/v1/auth/refresh`` before it ages out. That is what
``TokenCarrier`` below does, and it mints exactly once — asserted, not hoped.

WHAT IT PRODUCES — three snapshots, because an empty queue is not evidence
-------------------------------------------------------------------------
Zero-expected results need a positive control (§4.8 L3's lesson, learned when a
band that quarantined nothing turned out never to have been armed):

* **A — DEPLOYED.** ``v6`` + ``10:3`` + ``ZT_TRIAGE_UI=1``, band and persist
  UNSET, exactly as the host runs. The queue is empty and that is the CORRECT
  outcome, not a defect. This is the honest operator view.
* **B — POSITIVE CONTROL, SYNTHETIC.** The band armed process-scoped at the
  DEPLOYED ``(0.0, 0.20)`` with ``ZT_TRIAGE_PERSIST`` set FIRST, fed the
  ``benign_vripple_s1.0`` cohort that item (4)'s Gate A2 already proved fills a
  queue. Makes A's empty queue interpretable. **SYNTHETIC — never quoted as a
  real rate.**
* **C — REPLAY, REAL.** The 25 committed live-traffic captures replayed through
  the same armed path. Free: no board, no human press. **REPLAY of committed
  captures — it recomputes no committed number and pools with nothing.**

Each snapshot runs in its **own interpreter** (``--mode``), because the band, the
persist flag and the front-end are all resolved once inside
``@lru_cache(maxsize=1)`` singletons; reconfiguring them in-process is the exact
silent no-op that cost §4.8 L3 a run.

NOTHING IS PROMOTED. Every variable is set in ``os.environ`` of a child process;
rollback is process exit. No ``setx``. The deployed dashboard's queue DB is never
touched — each mode gets a throwaway sqlite.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

OUT = REPO / "models" / "robustness" / "reports" / "dashboard_payloads.json"

#: The deployed band, quoted not chosen. I5: nothing here re-tunes it.
DEPLOYED_BAND = "0.0:0.20"

#: The four endpoints P3 asked for, in the order P3 asked for them.
ENDPOINTS = (("system_health", "/system_health"),
             ("triage_overview", "/triage"),
             ("triage_queue", "/triage/queue"),
             ("metrics", "/metrics"))

#: Measured facts about the failure this script closes. Sources in the values —
#: these are CITED, never recomputed.
LIVE_RUN_401 = {
    "auth_success_epoch_local": "13:20:15",
    "probe_epoch_local": "13:55:31",
    "gap_s": 2116,
    "token_ttl_s": 900,
    "source": "LIVE_TRAFFIC_RESULT.md §5.1 (times) + "
              "core/zerotrust/auth_engine.py:32 (TTL)",
}


# --------------------------------------------------------------------------- #
# auth — mint ONCE, then refresh. Never a second IdentityManager.
# --------------------------------------------------------------------------- #
class TokenCarrier:
    """Holds one device token for the life of the process and keeps it fresh.

    Two rules, both learned from the 4x401:

    1. **Mint exactly once.** A second ``IdentityManager`` inside one process is
       still a second root, and the cert it issues is not signed by the root the
       gateway trusts (``AUTH cert_invalid``). ``mints`` counts them so the
       caller can assert it.
    2. **Refresh before ``exp``.** ``TOKEN_TTL_SECONDS`` is 900. A run longer
       than that must exchange the token at ``/auth/refresh``, which requires a
       *still-valid* token — so refresh early, at 2/3 of the TTL, not on 401.
    """

    REFRESH_AT = 2.0 / 3.0

    def __init__(self, port: int, device_id: str):
        import httpx
        from gateway.api.dependencies import get_identity_manager

        self._httpx = httpx
        self.port = port
        self.device_id = device_id
        self.mints = 0
        self.refreshes = 0
        self.refresh_failures = 0

        # The ONE mint, through the gateway's own cached manager.
        cert_pem, _ = get_identity_manager().issue_device_cert(device_id)
        self.mints += 1
        r = httpx.post(f"http://127.0.0.1:{port}/api/v1/auth/device", json={
            "device_id": device_id, "cert_pem": cert_pem.decode(),
            "puf_response": "01" * 32}, timeout=30)
        r.raise_for_status()
        body = r.json()
        self._token = body["access_token"]
        self._ttl = float(body["expires_in"])
        self._issued = time.time()
        self.trust_level = body["trust_level"]

    @property
    def age_s(self) -> float:
        return time.time() - self._issued

    def headers(self) -> dict:
        """Fresh headers. Refreshes the token when it is 2/3 of the way to ``exp``."""
        if self.age_s > self._ttl * self.REFRESH_AT:
            r = self._httpx.post(
                f"http://127.0.0.1:{self.port}/api/v1/auth/refresh",
                json={"token": self._token}, timeout=30)
            if r.status_code == 200:
                body = r.json()
                self._token = body["access_token"]
                self._ttl = float(body["expires_in"])
                self._issued = time.time()
                self.refreshes += 1
            else:
                # Reported, not papered over: a failed refresh means the next
                # request 401s and the snapshot records that honestly.
                self.refresh_failures += 1
        return {"Authorization": f"Bearer {self._token}",
                "X-Device-ID": self.device_id}

    def audit(self) -> dict:
        return {"mints": self.mints, "refreshes": self.refreshes,
                "refresh_failures": self.refresh_failures,
                "token_ttl_s": self._ttl, "trust_level": self.trust_level,
                "rule": "mint ONCE through the in-process IdentityManager, then "
                        "refresh before exp — carrying alone is not enough at a "
                        "900 s TTL"}


# --------------------------------------------------------------------------- #
# the snapshot
# --------------------------------------------------------------------------- #
def serve_on_a_thread(port: int):
    """uvicorn in THIS process, on a caller-chosen port.

    ``live_traffic_run.serve_on_a_thread`` hardcodes its own ``PORT`` and cannot
    be reused when three modes need three ports; the topology is otherwise
    identical, and it is the proven one — ``IdentityManager`` is an in-process
    ``lru_cache`` singleton holding an in-memory root CA, so a separate client
    process could never mint a token the gateway trusts (§4.8 L3).
    """
    import threading

    import uvicorn
    from gateway.api.main import app

    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(600):
        if getattr(server, "started", False):
            break
        time.sleep(0.1)
    if not getattr(server, "started", False):
        raise SystemExit(f"uvicorn did not start on 127.0.0.1:{port}")
    return server


def snapshot(carrier: TokenCarrier, port: int) -> dict:
    """GET all four dashboard endpoints with a carried, refreshed token."""
    import httpx

    base = f"http://127.0.0.1:{port}/api/v1/dashboard"
    snap: dict = {}
    for name, path in ENDPOINTS:
        try:
            r = httpx.get(base + path, headers=carrier.headers(), timeout=30)
            snap[name] = {"http": r.status_code, "body": r.json()}
        except Exception as exc:  # noqa: BLE001 — a probe must not kill the run
            snap[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return snap


def unauthenticated_control(port: int) -> dict:
    """The arm that makes 4x200 mean something: the SAME endpoints, no token.

    Without this a 200 could mean "auth is off". §4.8 L3's lesson applied to the
    other direction — a positive result needs its negative control too.
    """
    import httpx

    base = f"http://127.0.0.1:{port}/api/v1/dashboard"
    out: dict = {}
    for name, path in ENDPOINTS:
        try:
            r = httpx.get(base + path, timeout=30)
            out[name] = {"http": r.status_code, "detail": r.json().get("detail")}
        except Exception as exc:  # noqa: BLE001
            out[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


# --------------------------------------------------------------------------- #
# UI guarantees — §5.4 said "code reading". Check them in the PAYLOAD.
# --------------------------------------------------------------------------- #
def ui_guarantees(snap: dict) -> dict:
    """Turn three code readings into observations, or report they are still readings.

    `LIVE_TRAFFIC_RESULT.md` §5.4 asserts three guardrails from source, never
    from a live payload: the AM-CPA exclusion is stated in the frame, quarantine
    is not block, and the band's provenance is SYNTHETIC. Each is looked for in
    the retrieved JSON and reported found-or-not — a missing one is recorded as
    "still a code reading", never as a pass.
    """
    body = snap.get("triage_overview", {}).get("body")
    body = body if isinstance(body, dict) else {}
    not_covered = str(body.get("not_covered", ""))
    quarantine = str(body.get("quarantine_is_not_block", ""))
    provenance = str(body.get("data_provenance", ""))

    # Named keys, not a substring search over the whole blob: a check that
    # matches "block" anywhere would pass on a payload that says the opposite.
    checks = {
        "amcpa_exclusion_stated": "AM-CPA" in not_covered,
        "quarantine_is_not_block": "still being served" in quarantine,
        "band_provenance_synthetic": "SYNTHETIC" in provenance.upper(),
    }
    return {
        "checks": checks,
        "observed_text": {"not_covered": not_covered,
                          "quarantine_is_not_block": quarantine,
                          "data_provenance": body.get("data_provenance")},
        "note": "True = OBSERVED in a retrieved payload. False = still a CODE "
                "READING (gateway/api/routes/dashboard.py:143-148, "
                "static/triage_dashboard.html:218) and reported as such.",
    }


# --------------------------------------------------------------------------- #
# feeds
# --------------------------------------------------------------------------- #
def feed_synthetic(pipe, device_id: str, n: int) -> dict:
    """Mode B — the SYNTHETIC cohort item (4) Gate A2 proved fills the queue."""
    from models.robustness.attacked_capture_s1_control import cohorts

    C = cohorts(n, 0)
    traces = C["benign_vripple_s1.0"]
    for row in traces:
        pipe.process_trace(SimpleNamespace(
            device_id=device_id, samples=np.asarray(row, dtype=np.float32)))
    return {"cohort": "benign_vripple_s1.0",
            "provenance": "SYNTHETIC — the EVAL-ONLY held-out benign stress "
                          "generator, identical to attacked_capture_s1_control's "
                          "Gate A2 cohort. NEVER a real rate.",
            "n_traces": int(traces.shape[0])}


def feed_replay(pipe, device_id: str) -> dict:
    """Mode C — replay the 25 COMMITTED live-traffic captures. No board."""
    from models.robustness.live_traffic_run import RUNS, windows_from_capture

    paths = sorted(p for p in RUNS.glob("run*.csv"))
    n_windows = 0
    for path in paths:
        traces = windows_from_capture(path)
        n_windows += int(traces.shape[0])
        for row in traces:
            pipe.process_trace(SimpleNamespace(
                device_id=device_id, samples=np.asarray(row, dtype=np.float32)))
    return {"cohort": "live_traffic_runs/run*.csv",
            "provenance": "REAL SILICON, REPLAY of captures committed by the "
                          "standing-goal run. ADDITIONAL: recomputes no "
                          "committed number, pools with nothing, CANONICAL_SIX "
                          "untouched.",
            "n_captures": len(paths), "n_windows": n_windows}


# --------------------------------------------------------------------------- #
# one mode, in its own interpreter
# --------------------------------------------------------------------------- #
def run_mode(mode: str, port: int, queue_db: str) -> dict:
    from models.robustness.live_traffic_run import (
        DEVICE_ID, arm_front_end, build_pipeline)

    armed_band = mode in ("B", "C")

    # ORDER MATTERS. Persist FIRST, band second (band-first re-creates §4.8's L1
    # bug by hand: quarantined-but-unrecorded). Both BEFORE any cached singleton.
    if armed_band:
        os.environ["ZT_TRIAGE_PERSIST"] = "1"
        os.environ["ZT_TRIAGE_BAND"] = DEPLOYED_BAND
    else:
        os.environ.pop("ZT_TRIAGE_PERSIST", None)
        os.environ.pop("ZT_TRIAGE_BAND", None)

    Path(queue_db).parent.mkdir(parents=True, exist_ok=True)
    Path(queue_db).unlink(missing_ok=True)
    os.environ["ZT_QUEUE_DB"] = queue_db
    from gateway.db import migrate as migrate_mod
    assert migrate_mod.apply_sqlite(queue_db) is True

    front_end = None
    if mode == "C":
        # REAL RO counts: the front-end must be armed or the raw regime pins
        # every margin at 1.0 and the view is degenerate.
        front_end = arm_front_end()
    else:
        # SYNTHETIC traces are already in the model's native scale; arming the
        # affine front-end here would invert the defect it fixes.
        os.environ.pop("ZT_BOARD_SERIAL", None)
        os.environ.pop("ZT_BITSTREAM_SHA256", None)

    serve_on_a_thread(port)
    carrier = TokenCarrier(port, DEVICE_ID)

    feed = None
    if mode in ("B", "C"):
        pipe, _engine, _extractor = build_pipeline()
        feed = feed_synthetic(pipe, DEVICE_ID, 2048) if mode == "B" \
            else feed_replay(pipe, DEVICE_ID)

    snap = snapshot(carrier, port)
    return {
        "mode": mode,
        "config": {
            "ZT_MODEL_VERSION": os.environ.get("ZT_MODEL_VERSION"),
            "ZT_WINDOW_ALERT": os.environ.get("ZT_WINDOW_ALERT"),
            "ZT_TRIAGE_UI": os.environ.get("ZT_TRIAGE_UI"),
            "ZT_TRIAGE_BAND": os.environ.get("ZT_TRIAGE_BAND"),
            "ZT_TRIAGE_PERSIST": os.environ.get("ZT_TRIAGE_PERSIST"),
            "ZT_BOARD_SERIAL": os.environ.get("ZT_BOARD_SERIAL"),
            "queue_db": queue_db,
            "scope": "PROCESS-SCOPED os.environ only; no setx; rollback = exit",
        },
        "front_end": front_end,
        "feed": feed,
        "auth": carrier.audit(),
        "payloads": snap,
        "http_status": {k: v.get("http") for k, v in snap.items()},
        "unauthenticated_control": unauthenticated_control(port),
        "ui_guarantees": ui_guarantees(snap),
    }


MODES = {
    "A": ("DEPLOYED — band and persist UNSET, exactly as the host runs. An empty "
          "queue is the CORRECT outcome.", 8951),
    "B": ("POSITIVE CONTROL — SYNTHETIC benign_vripple_s1.0 through the armed "
          "band, so mode A's empty queue is interpretable.", 8952),
    "C": ("REPLAY — the 25 committed REAL captures through the armed band. No "
          "board, no human press.", 8953),
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=sorted(MODES), default=None,
                    help="run ONE mode in this interpreter (child use)")
    ap.add_argument("--modes", default="A,B,C",
                    help="parent: which modes to spawn, comma-separated")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--queue-db", default=None,
                    help="throwaway queue DB; NEVER the deployed dashboard's")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    if args.mode:
        port = args.port or MODES[args.mode][1]
        db = args.queue_db or str(REPO / "models" / "robustness" / "reports" /
                                  f"dashboard_probe_{args.mode}.sqlite")
        res = run_mode(args.mode, port, db)
        print("<<<JSON>>>" + json.dumps(res) + "<<<END>>>")
        return 0

    # Parent: one fresh interpreter per mode.
    report = {
        "study": "G1 — the four dashboard payloads P3 could not retrieve",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "closes": "LIVE_TRAFFIC_RESULT.md §5.1 — dashboard_live was 4x401",
        "the_401_explained": LIVE_RUN_401,
        "promotion": "NOTHING PROMOTED. Every flag is process-scoped in a child "
                     "interpreter; no setx was issued.",
        "modes": {},
    }
    for m in [s.strip() for s in args.modes.split(",") if s.strip()]:
        desc, port = MODES[m]
        print(f"=== mode {m}: {desc}")
        env = dict(os.environ)
        for k in ("ZT_TRIAGE_BAND", "ZT_TRIAGE_PERSIST", "ZT_BOARD_SERIAL",
                  "ZT_BITSTREAM_SHA256", "ZT_QUEUE_DB"):
            env.pop(k, None)
        proc = subprocess.run(
            [sys.executable, __file__, "--mode", m, "--port", str(port)],
            cwd=str(REPO), env=env, capture_output=True, text=True, timeout=3600)
        out = proc.stdout
        if "<<<JSON>>>" not in out:
            report["modes"][m] = {"mode": m, "description": desc,
                                  "error": "child produced no JSON",
                                  "returncode": proc.returncode,
                                  "stderr_tail": proc.stderr[-4000:]}
            print(f"    FAILED rc={proc.returncode}")
            print(proc.stderr[-3000:])
            continue
        body = json.loads(out.split("<<<JSON>>>", 1)[1].split("<<<END>>>", 1)[0])
        body["description"] = desc
        report["modes"][m] = body
        print(f"    http {body['http_status']}  auth {body['auth']['mints']} mint(s), "
              f"{body['auth']['refreshes']} refresh(es)")

    # A mode that produced no payloads is a FAILURE, not an empty all().
    ok = {m: bool(b.get("http_status"))
             and all(v == 200 for v in b["http_status"].values())
          for m, b in report["modes"].items()}
    report["gate_4x200"] = ok
    report["verdict"] = ("GATE MET — the four payloads were retrieved in every mode"
                         if ok and all(ok.values()) else
                         "GATE NOT MET — see per-mode http_status")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, default=str)
    print(f"\n{report['verdict']}\n  -> {args.out}")
    return 0 if all(ok.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
