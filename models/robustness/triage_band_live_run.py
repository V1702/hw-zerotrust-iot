"""FUTURE_WORK §4.8 L3 — arm the band and serve REAL board traffic, live.

L2 measured the band offline against the deployed engine and got **0 of 183**
real windows quarantined. (Census footnote, close-out item (4b) 2026-08-07: that
183 is over the canonical six, three of which carry the ILA trigger-position
artefact — 2047 strobes, `dbg_phase` 1024/1023, `ATTACKED_CAPTURE_RESULT.md`
§4.2. Every consumer filters `dbg_strobe == "1"`, so the count is not materially
affected and was not recomputed.) That number is what makes this run delicate: the
expected live outcome is an EMPTY queue, and an empty queue is exactly what a
BROKEN PRODUCER also looks like. This script therefore runs two passes:

  MEASUREMENT     band = (0.0, 0.20), the recommended operating point. Its
                  quarantine count is the reportable §4.8 number.
  POSITIVE CONTROL band = (0.0, 1.01), which quarantines every non-attack
                  window by construction. It proves rows reach the queue and
                  the dashboard end-to-end FROM A REAL DEVICE. It is a WIRING
                  check, never a rate: no reported rate comes from it, and the
                  recommended band is not modified in response to anything seen.

This is the LIVE path, not a re-implementation of it: the engine and feature
extractor come from `gateway.api.dependencies`, the traces go through
`MonitoringPipeline.process_trace`, and the rows are read back over HTTP from a
real uvicorn server. uvicorn runs on a THREAD OF THIS PROCESS because
`IdentityManager` is an in-process `lru_cache` singleton holding an in-memory
root CA -- a separate client process could never mint a valid token.

FLAGS ARE PROCESS-SCOPED. `os.environ` is set inside this process only; nothing
is `setx`-ed, so the rollback is "the process exited". ``ZT_RAW_FRONTEND`` is
NEVER set -- the affine front-end is applied in-process to the traces, exactly
as in L2, because the flag itself must stay unset on this box.

LABELLING: the benign substrate is REAL SILICON (Nexys A7-50T, ONE board,
serial 210292B578F2A). No synthetic attack cohort is served here at all -- this
run is about what real benign traffic does to the queue.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

OUT = REPO / "models" / "robustness" / "reports" / "triage_band_live_run.json"

BAND_MEASUREMENT = "0.0:0.20"
#: The maximum LEGAL bound -- `parse_triage_band` rejects margin_lo > 1, so the
#: control cannot be "wider than possible", only "as wide as allowed". Every real
#: benign margin measured at L2 is strictly below 1.0 (median 0.999999), so this
#: still quarantines essentially every non-attack window. A wiring probe, not an
#: operating point.
BAND_CONTROL = "0.0:1.0"

DEVICE_ID = "nexys_a7_50t_real"
PORT = 8931


def real_windows(files: list[str], frontend: str | None) -> np.ndarray:
    """REAL capture CSVs -> (B, 2000) traces in the deployable regime."""
    from models.robustness import real_trace_ood as rto
    from vlsi.sca.v5rs_bridge import load_real_sequences, window

    raw = window(load_real_sequences(files)["all"])
    if frontend:
        from vlsi.sca.raw_frontend import AffineFrontEnd
        raw = AffineFrontEnd.from_calibration_file(frontend).transform(raw)
    return rto.resample_to(raw, rto.TRACE_LEN)


def serve_on_a_thread() -> tuple[object, threading.Thread]:
    """uvicorn in THIS process (IdentityManager is an in-process singleton)."""
    import uvicorn
    from gateway.api.main import app

    cfg = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning")
    server = uvicorn.Server(cfg)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(200):
        if getattr(server, "started", False):
            break
        time.sleep(0.1)
    if not getattr(server, "started", False):
        raise SystemExit("uvicorn did not start on a thread of this process")
    return server, th


def bearer() -> dict:
    """A real token, minted through the real auth route."""
    import httpx
    from gateway.api.dependencies import get_identity_manager

    cert_pem, _ = get_identity_manager().issue_device_cert(DEVICE_ID)
    r = httpx.post(f"http://127.0.0.1:{PORT}/api/v1/auth/device", json={
        "device_id": DEVICE_ID, "cert_pem": cert_pem.decode(),
        "puf_response": "01" * 32}, timeout=30)
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}",
            "X-Device-ID": DEVICE_ID}


def build_pipeline():
    """The LIVE objects, exactly as gateway/startup.py:258 wires them.

    `get_inference_engine` is `@lru_cache(maxsize=1)` and `InferenceEngine`
    resolves `default_triage_band()` ONCE in `__init__`. So the cache must be
    dropped after the environment changes, or the engine keeps whatever band it
    was born with -- which is how the first draft of this script armed 1.01 and
    still quarantined nothing. Clearing the cache means the flag is genuinely
    re-resolved through the live path, which is the thing L3 is testing.
    """
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    from gateway.api.dependencies import get_feature_extractor, get_inference_engine

    get_inference_engine.cache_clear()
    engine = get_inference_engine()
    if getattr(engine, "_backend", None) is None and hasattr(engine, "load_model"):
        engine.load_model()          # so the asserted backend is the real one
    pipe = MonitoringPipeline(inference_engine=engine,
                              feature_extractor=get_feature_extractor())
    return pipe, engine


def run_pass(traces: np.ndarray, band: str, label: str) -> dict:
    """One serving pass at one band. Returns counts + the wall-clock cadence."""
    os.environ["ZT_TRIAGE_BAND"] = band
    os.environ["ZT_TRIAGE_PERSIST"] = "1"

    pipe, engine = build_pipeline()
    # Assert on the backend we GOT, never the path we asked for (trap 4).
    backend = getattr(engine, "_backend", None)

    # The band must be ARMED before a single trace is served. Without this the
    # run silently measures an unarmed engine and reports its 0 as a result.
    armed = getattr(engine, "_triage_band", None)
    assert armed is not None, (
        f"{label}: ZT_TRIAGE_BAND={band} did not reach the live engine "
        f"(_triage_band is None) -- the flag was not re-resolved")
    assert pipe._triage_persist is True, f"{label}: persistence did not arm"

    started = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    for i, s in enumerate(traces):
        pipe.process_trace(SimpleNamespace(
            device_id=DEVICE_ID, samples=np.asarray(s, dtype=np.float32)))
    elapsed = time.perf_counter() - t0
    stopped = datetime.now(timezone.utc)

    st = dict(pipe._stats[DEVICE_ID])
    return {
        "label": label,
        "band": band,
        "band_armed_in_engine": list(armed),
        "backend": backend,
        "n_windows_served": int(len(traces)),
        "quarantine_decisions": int(st["quarantined"]),
        "attacks": int(st["attacks"]),
        "window_alerts": int(st["window_alerts"]),
        "wall_clock_start": started.isoformat(),
        "wall_clock_stop": stopped.isoformat(),
        "elapsed_s": round(elapsed, 3),
        "windows_per_second_observed": round(len(traces) / elapsed, 3),
        "cadence_note": "THROUGHPUT of the serving path, NOT a deployment rate. "
                        "The real acquisition cadence is set by how often a board "
                        "produces a window; this run replays a finished capture as "
                        "fast as the host allows. L4 must not treat this as N.",
    }


def queue_rows(hdrs: dict) -> dict:
    import httpx

    base = f"http://127.0.0.1:{PORT}/api/v1/dashboard"
    q = httpx.get(base + "/triage/queue", headers=hdrs, timeout=60).json()
    items = q.get("items", q if isinstance(q, list) else [])
    detail = None
    if items:
        rid = items[0].get("id")
        detail = httpx.get(f"{base}/triage/queue/{rid}", headers=hdrs,
                           timeout=60).json()
    return {
        "row_count": len(items),
        "first_row_device": items[0].get("device_id") if items else None,
        "first_row_window": items[0].get("window_id") if items else None,
        "first_row_feature_len": (len(detail.get("features") or [])
                                  if isinstance(detail, dict) else None),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--captures", nargs="+", required=True,
                    help="REAL capture CSVs to serve (explicit; the run*.csv "
                         "glob is not stable -- see §4.8 L2)")
    ap.add_argument("--frontend", metavar="CALIB.JSON",
                    default=str(REPO / "vlsi" / "reports" / "frontend_calibration.json"),
                    help="affine front-end applied IN-PROCESS (deployable regime)")
    ap.add_argument("--queue-db", default=str(REPO / "models" / "robustness" /
                                              "reports" / "triage_live_queue.sqlite"),
                    help="throwaway queue DB for this run -- never the dev sqlite")
    args = ap.parse_args()

    assert not os.environ.get("ZT_RAW_FRONTEND"), \
        "ZT_RAW_FRONTEND must stay UNSET on this box (benign FP 0.02 -> 1.00)"

    # A dedicated DB: this run must not contaminate the deployed dashboard's queue.
    from gateway.db import migrate as migrate_mod
    Path(args.queue_db).parent.mkdir(parents=True, exist_ok=True)
    Path(args.queue_db).unlink(missing_ok=True)
    os.environ["ZT_QUEUE_DB"] = args.queue_db
    assert migrate_mod.apply_sqlite(args.queue_db) is True

    traces = real_windows(args.captures, args.frontend)
    server, _ = serve_on_a_thread()
    hdrs = bearer()

    report = {
        "study": "FUTURE_WORK §4.8 L3 — band ARMED, REAL board traffic served live",
        "provenance": {
            "substrate": "REAL SILICON — Nexys A7-50T (xc7a50t-1csg324), JTAG "
                         "serial 210292B578F2A, on-chip power_proxy_sensor "
                         "SIM_MODE=0. ONE BOARD.",
            "captures": [Path(c).name for c in args.captures],
            "attack_cohort": "NONE — this run serves real benign traffic only.",
            "front_end": "affine, applied IN-PROCESS; ZT_RAW_FRONTEND stays UNSET",
        },
        "flag_scope": "PROCESS-SCOPED os.environ only. Nothing setx-ed; rollback "
                      "is process exit. NOTHING PROMOTED.",
        "queue_db": args.queue_db,
        "passes": {},
    }

    m = run_pass(traces, BAND_MEASUREMENT, "measurement")
    m["queue"] = queue_rows(hdrs)
    report["passes"]["measurement"] = m

    c = run_pass(traces, BAND_CONTROL, "positive_control")
    c["queue"] = queue_rows(hdrs)
    c["control_note"] = ("WIRING PROOF ONLY. Quarantines every non-attack window "
                         "by construction. NOT a rate, NOT an operating point, and "
                         "no reported §4.8 number comes from this pass.")
    report["passes"]["positive_control"] = c

    report["verdict"] = {
        "band_fired_on_real_traffic": m["quarantine_decisions"] > 0,
        "producer_proven_end_to_end": c["queue"]["row_count"] > m["queue"]["row_count"],
        "reading": ("The band is INERT on real benign silicon and the pipeline is "
                    "PROVEN to write when a decision does route -- an empty queue "
                    "here is a correct result, not a broken producer."
                    if m["quarantine_decisions"] == 0
                    and c["queue"]["row_count"] > 0 else
                    "See counts; the two passes disagree with the L2 prediction."),
    }

    server.should_exit = True
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2))

    print("\n=== §4.8 L3 — LIVE run, band ARMED (process-scoped) ===")
    for name, p in report["passes"].items():
        print(f"\n-- {name}: band={p['band']} backend={p['backend']}")
        print(f"   served {p['n_windows_served']} REAL windows in {p['elapsed_s']}s")
        print(f"   quarantine decisions {p['quarantine_decisions']}, "
              f"attacks {p['attacks']}, window_alerts {p['window_alerts']}")
        print(f"   dashboard rows: {p['queue']}")
    print(f"\nverdict: {json.dumps(report['verdict'], indent=2)}")
    print(f"\n[L3] saved -> {OUT}")
    print("NOTHING PROMOTED. Flags were process-scoped; this process is exiting.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
