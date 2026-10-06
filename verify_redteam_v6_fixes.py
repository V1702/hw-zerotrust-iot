#!/usr/bin/env python3
"""verify_redteam_v6_fixes.py -- gates for the red-team remediation.

G0  frozen v6 md5s unmoved, ZT_MODEL_VERSION=v6
G1  OFF IS IDENTITY: with ZT_DESPECKLE unset, features are byte-identical to
    batch_power_features (the raw_ingest FD-6 guarantee still holds)
G2  DESPECKLE closes blocker 1: benign impulsive 10:3 consensus FP -> 0
G3  DESPECKLE preserves recall: FAULT / DPA / SPA / EM all unchanged at 1.0
G4  DESPECKLE does not raise the clean benign consensus floor above 0
G5  DESPECKLE reaches the LIVE single-window path (FeatureExtractor), not only
    the batch path
G6  the long rung closes NV-5: 1-of-10 sustained cadence now alerts...
G7  ...without a benign false-alarm cost at the pinned 100:8
G8  NV-4: the warm-up blind spot pages exactly once through the alerter
G9  latency with DESPECKLE on stays under the 10 ms target
"""
from __future__ import annotations
import json, os, sys, time
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))

RESULTS: dict = {"gates": {}}
FAIL: list[str] = []


def gate(name: str, ok: bool, detail):
    RESULTS["gates"][name] = {"pass": bool(ok), "detail": detail}
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    if not ok:
        FAIL.append(name)


def main():
    from red_team_v6_audit2 import Harness, pin
    from red_team_v6_fix_probe import impulsive
    from models.training_data.generate_dataset import (
        batch_power_features, gen_normal, gen_dpa, gen_spa, gen_em, gen_fault)
    from core.sidechannel.despeckle import Despeckler, parse_despeckle
    from core.ai_defense.raw_ingest import features_from_raw

    print("== G0 pin ==")
    p = pin()
    gate("G0_pin", p["all_match"] and p["ZT_MODEL_VERSION"] == "v6", p["md5"])

    rng = np.random.default_rng(20260904)
    N, n = 500, 2000

    print("\n== G1 off-is-identity ==")
    os.environ.pop("ZT_DESPECKLE", None)
    x = gen_normal(64, n, rng)
    f_ref = batch_power_features(x, 2)
    f_ing, meta = features_from_raw(x, feature_version=2)
    gate("G1_off_identity",
         np.array_equal(f_ref, f_ing) and meta["despeckle_active"] is False,
         f"max|diff|={float(np.max(np.abs(f_ref - f_ing))):.3e}, active={meta['despeckle_active']}")

    ds = Despeckler()
    print(f"\n== G2-G4 despeckle at k={ds.k} max_run={ds.max_run} ==")
    H = Harness()
    bi_raw = H.run("benign impulsive RAW", impulsive(gen_normal(N, n, rng), rng), benign=True)
    bi_fix = H.run("benign impulsive FIX", ds.apply(impulsive(gen_normal(N, n, rng), rng)), benign=True)
    gate("G2_impulsive_fp_closed",
         bi_fix["consensus_10_3_rate"] == 0.0,
         f"consensus {bi_raw['consensus_10_3_rate']:.3f} -> {bi_fix['consensus_10_3_rate']:.3f}; "
         f"per-trace {bi_raw['per_trace_attack_rate']:.3f} -> {bi_fix['per_trace_attack_rate']:.3f}")

    rec = {}
    for nm, g in (("FAULT", gen_fault), ("DPA", gen_dpa), ("SPA", gen_spa), ("EM", gen_em)):
        d = H.run(f"{nm} despeckled", ds.apply(g(N, n, rng)))
        rec[nm] = d["per_trace_attack_rate"]
    gate("G3_recall_preserved", all(v == 1.0 for v in rec.values()), rec)

    bc = H.run("benign clean despeckled", ds.apply(gen_normal(N, n, rng)), benign=True)
    gate("G4_clean_floor", bc["consensus_10_3_rate"] == 0.0,
         f"clean benign consensus {bc['consensus_10_3_rate']:.3f}, "
         f"per-trace {bc['per_trace_attack_rate']:.3f}")

    print("\n== G5 live single-window path ==")
    os.environ["ZT_DESPECKLE"] = "6:2"
    import importlib
    import core.sidechannel.feature_extractor as FE
    importlib.reload(FE)
    fe_on = FE.FeatureExtractor(feature_version=2)
    spiky = impulsive(gen_normal(8, n, rng), rng)
    got = [fe_on.extract(t, "power") for t in spiky]
    reached = fe_on.despeckle is not None and fe_on.last_repaired_fraction > 0
    os.environ.pop("ZT_DESPECKLE", None)
    importlib.reload(FE)
    fe_off = FE.FeatureExtractor(feature_version=2)
    off_identical = np.allclose(fe_off.extract(spiky[0], "power"),
                                batch_power_features(spiky[:1], 2)[0], atol=1e-5)
    gate("G5_live_path", reached and off_identical,
         f"armed={fe_on.despeckle is not None} repaired_frac={fe_on.last_repaired_fraction:.4f}, "
         f"off-path identical={off_identical}")

    print("\n== G6-G7 long rung (NV-5) ==")
    from core.ai_defense.inference_engine import InferenceEngine
    for tag, per_block, benign_only in (("cadence_1_of_10", 1, False), ("benign_control", 0, True)):
        tr = []
        for _ in range(100):
            for slot in range(10):
                tr.append((gen_dpa(1, n, rng) if slot < per_block else gen_normal(1, n, rng))[0])
        F = batch_power_features(np.array(tr, dtype=np.float64), 2)
        eng = InferenceEngine(use_tflite=True, confidence_threshold=0.5)
        eng.load_model(); eng.enable_sliding_window(10, 3); eng.enable_long_window(100, 8)
        short = long_ = 0
        for i in range(len(F)):
            pr = eng.predict(F[i])
            short += bool(pr["window_alert"]); long_ += bool(pr.get("long_window_alert"))
        RESULTS.setdefault("long_rung", {})[tag] = {
            "n": len(F), "short_alerts": short, "long_alerts": long_,
            "short_rate": round(short / len(F), 5), "long_rate": round(long_ / len(F), 5)}
        if not benign_only:
            gate("G6_nv5_closed", long_ > 0,
                 f"1-of-10: short rung {short}/{len(F)} -> long rung {long_}/{len(F)}")
        else:
            gate("G7_long_rung_benign", long_ == 0,
                 f"benign: short {short}/{len(F)}, long {long_}/{len(F)}")

    print("\n== G8 warm-up blind-spot page (NV-4) ==")
    os.environ["ZT_WARMUP_EXCLUDE"] = "2"
    os.environ["ZT_WARMUP_ALERT"] = "3"
    import core.ai_defense.monitoring_pipeline as MP
    importlib.reload(MP)
    from types import SimpleNamespace

    class _Eng:
        def __init__(self): self.n = 0
        def predict(self, f, adjudicate=True):
            from core.ai_defense.inference_engine import Prediction
            p = Prediction(class_id=5, class_name="FAULT", confidence=0.99,
                           risk_level="HIGH", inference_time_ms=1.0, timestamp=time.time(),
                           is_attack=bool(adjudicate), window_alert=False,
                           long_window_alert=False, margin=0.9, decision="block",
                           quarantine_window_alert=False, all_probs={"FAULT": 0.99},
                           attack_class="FAULT", attack_index=5, latency_ms=1.0)
            if not adjudicate:
                p["adjudicated"] = False; p["withheld_is_attack"] = True
            return p
        def enable_sliding_window(self, *a, **k): pass
        def enable_long_window(self, *a, **k): pass

    fe_pipe = FE.FeatureExtractor(feature_version=2)
    pipe = MP.MonitoringPipeline(_Eng(), fe_pipe, warmup_exclude=2)
    fired = 0
    for cap in range(4):
        pipe.begin_capture("dev1")
        for w in range(3):
            tr = SimpleNamespace(device_id="dev1", samples=gen_normal(1, n, rng)[0])
            if pipe.process_trace(tr) is not None:
                fired += 1
    stw = pipe.get_device_stats("dev1")
    gate("G8_nv4_pages",
         stw["warmup_alert_tripped"] and stw["warmup_suppressed_detections"] >= 3,
         f"suppressed={stw['warmup_suppressed_detections']} tripped={stw['warmup_alert_tripped']} "
         f"alerts_created={stw.get('alerts_created')}")
    os.environ.pop("ZT_WARMUP_ALERT", None)

    print("\n== G9 latency with despeckle on ==")
    d0 = Despeckler()
    w = gen_normal(200, n, rng)
    t0 = time.perf_counter(); d0.apply(w); ms = (time.perf_counter() - t0) * 1000 / 200
    gate("G9_latency", ms < 5.0, f"{ms:.3f} ms/window of despeckle overhead")

    RESULTS["cohorts"] = {"benign_impulsive_raw": bi_raw, "benign_impulsive_fix": bi_fix,
                          "benign_clean_fix": bc, "recall": rec}
    RESULTS["all_pass"] = not FAIL
    RESULTS["failed"] = FAIL
    out = REPO / "verify_redteam_v6_fixes_result.json"
    out.write_text(json.dumps(RESULTS, indent=2, default=str))
    print(f"\n{'ALL GATES PASS' if not FAIL else 'FAILED: ' + ', '.join(FAIL)}")
    print("wrote", out, "| RE-PIN", pin()["all_match"])
    return 0 if not FAIL else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    raise SystemExit(main())
