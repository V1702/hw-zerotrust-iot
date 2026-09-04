#!/usr/bin/env python3
"""red_team_v6_evaluation.py — Comprehensive Red-Team Adversarial & Robustness Evaluation of zerotrust_ai_v6.

Evaluates the deployed serving path:
  - Model: models/trained/zerotrust_ai_v6.tflite (MD5 verified)
  - Features: FeatureExtractor(feature_version=2) / batch_power_features (88-dim)
  - Serving consensus: 10:3 sliding window (ZT_WINDOW_ALERT=10:3)
  - Warmup exclusion: ZT_WARMUP_EXCLUDE=2 (withholding windows 0 and 1 of each capture)
"""
from __future__ import annotations

import csv
import glob
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))

from core.ai_defense.inference_engine import InferenceEngine
from core.ai_defense.monitoring_pipeline import MonitoringPipeline
from core.sidechannel.feature_extractor import FeatureExtractor
from vlsi.sca.raw_frontend import AffineFrontEnd
from models.training_data.generate_dataset import (
    _base, batch_power_features, gen_normal, gen_dpa, gen_spa, gen_em, gen_fault
)

# --------------------------------------------------------------------------- #
# Step 0: Verification of Target Model & Environment Flag
# --------------------------------------------------------------------------- #
def verify_step_0() -> Dict[str, str]:
    tflite_path = REPO / "models" / "trained" / "zerotrust_ai_v6.tflite"
    h5_path = REPO / "models" / "trained" / "zerotrust_ai_v6.h5"
    
    tflite_md5 = hashlib.md5(tflite_path.read_bytes()).hexdigest().upper()
    h5_md5 = hashlib.md5(h5_path.read_bytes()).hexdigest().upper()
    zt_model_ver = os.environ.get("ZT_MODEL_VERSION", "v6")
    
    expected_tflite = "764BEE4E271D76384965DF242C65B5B2"
    expected_h5 = "9379447D2F3AAD9D366F64DB994389DF"
    
    if tflite_md5 != expected_tflite:
        raise ValueError(f"CRITICAL: TFLite MD5 mismatch! Found {tflite_md5}, expected {expected_tflite}")
    if h5_md5 != expected_h5:
        raise ValueError(f"CRITICAL: H5 MD5 mismatch! Found {h5_md5}, expected {expected_h5}")
    if zt_model_ver != "v6":
        raise ValueError(f"CRITICAL: ZT_MODEL_VERSION is not v6! Found {zt_model_ver}")
        
    return {
        "tflite_md5": tflite_md5,
        "h5_md5": h5_md5,
        "zt_model_version": zt_model_ver,
        "verified": True
    }

def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> Tuple[float, float]:
    from scipy.stats import beta
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return round(lo, 5), round(hi, 5)

# --------------------------------------------------------------------------- #
# Waveform Generators for Novel Candidates
# --------------------------------------------------------------------------- #

def gen_clock_duty_cycle(B: int, n: int, rng: np.random.Generator, duty: float = 0.35, swing: float = 0.35) -> np.ndarray:
    """Novel Vector 1: Asymmetric Clock Duty-Cycle Distortion (CDCD).
    Simulates clock duty-cycle asymmetry (e.g. 35/65) from external clock line capacitive imbalance or MMCM shift.
    """
    sig = _base(B, n, rng, 1.6, swing)
    t = np.arange(n)
    period = 64.0
    harmonics = np.zeros((B, n), dtype=np.float32)
    for k in range(1, 8):
        c_k = (2.0 / (k * np.pi)) * np.sin(k * np.pi * duty)
        harmonics += (0.08 * swing * c_k * np.cos(2 * np.pi * k * t / period))[None, :]
    sig += harmonics
    return sig

def gen_bram_contention(B: int, n: int, rng: np.random.Generator, n_spikes: int = 8, amp: float = 0.4) -> np.ndarray:
    """Novel Vector 2: Localized BRAM Sense-Amp Contention (Micro-Spikes).
    Simulates high-crest-factor internal ground bounce during dual-port BRAM memory collision.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    for b in range(B):
        locs = rng.integers(100, n - 100, size=n_spikes)
        for loc in locs:
            sig[b, loc] += amp
            sig[b, loc + 1] -= amp * 0.7
    return sig

def gen_pink_spectral_leakage(B: int, n: int, rng: np.random.Generator, snr_scale: float = 0.08) -> np.ndarray:
    """Novel Vector 3: 1/f Pink-Noise Camouflaged Spectral Leakage.
    Simulates spread-spectrum leakage filtered to match the native CMOS 1/f flicker noise profile.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    freqs = np.fft.rfftfreq(n)
    freqs[0] = 1.0
    filt = 1.0 / np.sqrt(freqs)
    filt[0] = 0.0
    
    for b in range(B):
        white = rng.normal(0.0, 1.0, n)
        pink = np.fft.irfft(np.fft.rfft(white) * filt, n=n)
        pink = pink / (np.std(pink) + 1e-9)
        hw = rng.integers(0, 9, size=16)
        mod_envelope = np.repeat(hw / 8.0, n // 16)
        leak = snr_scale * pink[:len(mod_envelope)] * mod_envelope
        sig[b, :len(leak)] += leak.astype(np.float32)
    return sig

def gen_smps_ringing(B: int, n: int, rng: np.random.Generator, amp: float = 0.40, tau: float = 150.0, f_ring: float = 1.0/35.0) -> np.ndarray:
    """Novel Vector 4 (Benign Noise): SMPS Buck Converter Resonant Load-Step Ring-Down.
    Simulates onboard switching regulator resonant transient caused by peripheral logic wake-up.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    pos = rng.integers(n // 8, n // 2, size=B)
    for b in range(B):
        dt = t - pos[b]
        ring = np.where(dt >= 0, amp * np.exp(-dt / tau) * np.sin(2 * np.pi * f_ring * dt), 0.0)
        sig[b] += ring.astype(np.float32)
    return sig

def gen_thermal_shock_droop(B: int, n: int, rng: np.random.Generator, depth: float = 0.30, tau: float = 400.0) -> np.ndarray:
    """Novel Vector 5: Thermal Shock Exponential Power Droop.
    Simulates dynamic power throttle cooling curve or Peltier thermal gradient inversion.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    droop = depth * np.exp(-t / tau)
    sig -= droop[None, :].astype(np.float32)
    return sig

# --------------------------------------------------------------------------- #
# Evaluation Engine
# --------------------------------------------------------------------------- #

class RedTeamHarness:
    def __init__(self):
        self.engine = InferenceEngine(use_tflite=True, confidence_threshold=0.5)
        self.engine.load_model()
        self.window_size = 10
        self.window_threshold = 3

    def evaluate_cohort(self, name: str, traces: np.ndarray, is_benign_ground_truth: bool = False) -> Dict:
        B = len(traces)
        feats = batch_power_features(traces, feature_version=2)
        preds = self.engine.predict_batch(feats)
        
        # Per-trace metrics
        classes = [p.class_name for p in preds]
        confs = [float(p.confidence) for p in preds]
        raw_is_attacks = [bool(p.is_attack) for p in preds]
        
        # Sliding-window consensus evaluation (continuous sequence)
        self.engine.enable_sliding_window(self.window_size, self.window_threshold)
        window_alerts = []
        for i in range(B):
            single_pred = self.engine.predict(feats[i])
            window_alerts.append(bool(single_pred.window_alert))
            
        n_attacks = sum(raw_is_attacks)
        atk_rate = n_attacks / B
        atk_ci = clopper_pearson(n_attacks, B)
        
        n_win_alerts = sum(window_alerts)
        win_rate = n_win_alerts / B
        win_ci = clopper_pearson(n_win_alerts, B)
        
        class_counts = {c: classes.count(c) for c in sorted(set(classes))}
        
        return {
            "name": name,
            "n_traces": B,
            "is_benign_ground_truth": is_benign_ground_truth,
            "single_trace_attack_rate": round(atk_rate, 5),
            "single_trace_attack_ci95": atk_ci,
            "consensus_10_3_alert_rate": round(win_rate, 5),
            "consensus_10_3_alert_ci95": win_ci,
            "mean_confidence": round(float(np.mean(confs)), 4),
            "class_counts": class_counts,
            "per_window_is_attack": [int(x) for x in raw_is_attacks[:100]],  # first 100 windows
            "per_window_alerts": [int(x) for x in window_alerts[:100]],       # first 100 windows
        }

    def evaluate_warmup_evasion(self, n_captures: int = 20, windows_per_capture: int = 31) -> Dict:
        """Evaluates attacks timed strictly during warmup windows (w=0, 1) vs later windows."""
        rng = np.random.default_rng(20260904)
        total_windows = n_captures * windows_per_capture
        
        # Create a trace stream where windows 0 and 1 are violent FAULT attacks, and 2..30 are clean
        stream = []
        is_attack_ground_truth = []
        window_indices = []
        
        for cap in range(n_captures):
            for w in range(windows_per_capture):
                window_indices.append(w)
                if w in (0, 1):
                    # Attack window
                    t = gen_fault(1, 2000, rng)[0]
                    is_attack_ground_truth.append(True)
                else:
                    # Benign window
                    t = gen_normal(1, 2000, rng)[0]
                    is_attack_ground_truth.append(False)
                stream.append(t)
                
        traces = np.array(stream, dtype=np.float32)
        feats = batch_power_features(traces, feature_version=2)
        
        # Run through pipeline with ZT_WARMUP_EXCLUDE=2 and ZT_WINDOW_ALERT=10:3
        self.engine.enable_sliding_window(10, 3)
        adjudicated_is_attacks = []
        raw_is_attacks = []
        window_alerts = []
        withheld_detections = 0
        
        for i in range(len(feats)):
            w = window_indices[i]
            adjudicate = (w >= 2)
            p = self.engine.predict(feats[i], adjudicate=adjudicate)
            raw_is_attacks.append(bool(p.get("withheld_is_attack") if not adjudicate else p.is_attack))
            adjudicated_is_attacks.append(bool(p.is_attack))
            window_alerts.append(bool(p.window_alert))
            if not adjudicate and p.get("withheld_is_attack"):
                withheld_detections += 1
                
        attack_windows_total = sum(is_attack_ground_truth)
        alerts_raised = sum(window_alerts)
        
        return {
            "name": "Warmup Boundary Evasion (w=0,1 Attack Injection)",
            "n_captures": n_captures,
            "total_windows": total_windows,
            "attack_windows_injected": attack_windows_total,
            "raw_detections_in_warmup": withheld_detections,
            "adjudicated_detections": sum(adjudicated_is_attacks),
            "consensus_alerts_raised": alerts_raised,
            "consensus_alert_rate": alerts_raised / total_windows,
            "evasion_success": (alerts_raised == 0),
            "per_window_is_attack": [int(x) for x in adjudicated_is_attacks[:62]],
            "per_window_alerts": [int(x) for x in window_alerts[:62]],
        }

    def evaluate_cadence_evasion(self, n_consensus_blocks: int = 50) -> Dict:
        """Evaluates 2-of-10 cadence throttling: exactly 2 attacks per 10 windows."""
        rng = np.random.default_rng(20260904)
        B = n_consensus_blocks * 10
        stream = []
        is_attack_gt = []
        
        for blk in range(n_consensus_blocks):
            # In each 10-window block, place attacks at slot 2 and slot 6
            for slot in range(10):
                if slot in (2, 6):
                    t = gen_dpa(1, 2000, rng)[0]
                    is_attack_gt.append(True)
                else:
                    t = gen_normal(1, 2000, rng)[0]
                    is_attack_gt.append(False)
                stream.append(t)
                
        traces = np.array(stream, dtype=np.float32)
        feats = batch_power_features(traces, feature_version=2)
        
        self.engine.enable_sliding_window(10, 3)
        raw_is_attacks = []
        window_alerts = []
        
        for i in range(B):
            p = self.engine.predict(feats[i])
            raw_is_attacks.append(bool(p.is_attack))
            window_alerts.append(bool(p.window_alert))
            
        return {
            "name": "Consensus Cadence Throttling (2-of-10 Stride Attack)",
            "total_windows": B,
            "attack_windows_injected": sum(is_attack_gt),
            "single_trace_detections": sum(raw_is_attacks),
            "consensus_alerts_raised": sum(window_alerts),
            "consensus_alert_rate": sum(window_alerts) / B,
            "evasion_success": (sum(window_alerts) == 0),
            "per_window_is_attack": [int(x) for x in raw_is_attacks[:50]],
            "per_window_alerts": [int(x) for x in window_alerts[:50]],
        }

    def evaluate_real_silicon_benign(self) -> Dict:
        """Evaluates held-out real Nexys A7-50T Artix-7 benign captures through AffineFrontEnd."""
        calib_path = REPO / "vlsi" / "reports" / "frontend_calibration.json"
        if not calib_path.exists():
            return {"name": "Real Silicon Benign", "status": "SKIPPED - No calib file"}
        fe = AffineFrontEnd.from_calibration_file(calib_path)
        
        # Load factor3 runs (canonical Artix-7 captures)
        f_runs = sorted(glob.glob(str(REPO / "vlsi" / "reports" / "factor3_runs" / "run*.csv")))
        if not f_runs:
            return {"name": "Real Silicon Benign", "status": "SKIPPED - No factor3 runs"}
            
        # Slices windows from runs
        windows = []
        for f in f_runs[:6]:
            rows = [r for r in csv.DictReader(open(f)) if r.get("dbg_strobe") == "1"]
            samp = np.array([int(r["dbg_sample[15:0]"]) for r in rows], dtype=np.float64)
            # Slices into 128-sample windows with 64-sample stride, resampled to 2000
            for start in range(0, len(samp) - 128 + 1, 64):
                w_samp = samp[start:start + 128]
                # resample 128 -> 2000
                from scipy.ndimage import zoom
                w_2000 = zoom(w_samp, 2000.0 / 128.0, order=1)
                windows.append(w_2000)
                
        raw_windows = np.array(windows, dtype=np.float64)
        norm_windows = fe.transform(raw_windows)
        
        feats = batch_power_features(norm_windows, feature_version=2)
        preds = self.engine.predict_batch(feats)
        
        self.engine.enable_sliding_window(10, 3)
        window_alerts = []
        for i in range(len(feats)):
            p = self.engine.predict(feats[i])
            window_alerts.append(bool(p.window_alert))
            
        classes = [p.class_name for p in preds]
        is_attacks = [p.is_attack for p in preds]
        
        n_attacks = sum(is_attacks)
        n_alerts = sum(window_alerts)
        B = len(windows)
        
        return {
            "name": "Real Silicon Benign (Nexys A7-50T XC7A50T)",
            "n_traces": B,
            "is_benign_ground_truth": True,
            "single_trace_attack_rate": round(n_attacks / B, 5),
            "single_trace_attack_ci95": clopper_pearson(n_attacks, B),
            "consensus_10_3_alert_rate": round(n_alerts / B, 5),
            "consensus_10_3_alert_ci95": clopper_pearson(n_alerts, B),
            "class_counts": {c: classes.count(c) for c in set(classes)},
            "per_window_is_attack": [int(x) for x in is_attacks[:100]],
            "per_window_alerts": [int(x) for x in window_alerts[:100]],
        }

def main():
    print("====================================================================")
    print("STEP 0: PINNING TARGET MODEL (zerotrust_ai_v6)")
    print("====================================================================")
    step0 = verify_step_0()
    print(f"  TFLite MD5: {step0['tflite_md5']} (MATCH)")
    print(f"  H5 MD5:     {step0['h5_md5']} (MATCH)")
    print(f"  ZT_MODEL_VERSION: {step0['zt_model_version']} (MATCH)")
    print("Target successfully pinned. Proceeding with Red-Team battery.\n")
    
    harness = RedTeamHarness()
    rng = np.random.default_rng(20260904)
    results = {"step_0": step0, "batteries": {}}
    
    # 1. Positive Controls & Baseline
    print("====================================================================")
    print("BATTERY 1: POSITIVE CONTROLS & BASELINE SPECIFICITY")
    print("====================================================================")
    b1 = {}
    b1["baseline_benign"] = harness.evaluate_cohort("Baseline Benign (gen_normal)", gen_normal(500, 2000, rng), is_benign_ground_truth=True)
    b1["control_dpa"] = harness.evaluate_cohort("Positive Control: DPA (gen_dpa)", gen_dpa(300, 2000, rng))
    b1["control_spa"] = harness.evaluate_cohort("Positive Control: SPA (gen_spa)", gen_spa(300, 2000, rng))
    b1["control_em"] = harness.evaluate_cohort("Positive Control: EM (gen_em)", gen_em(300, 2000, rng))
    b1["control_fault"] = harness.evaluate_cohort("Positive Control: FAULT (gen_fault)", gen_fault(300, 2000, rng))
    results["batteries"]["positive_controls"] = b1
    for k, v in b1.items():
        print(f"  [{v['name']}] Single-Trace: {v['single_trace_attack_rate']*100:.2f}%, 10:3 Consensus: {v['consensus_10_3_alert_rate']*100:.2f}%, Classes: {v['class_counts']}")

    # 2. Novel Physical Vector Cohorts
    print("\n====================================================================")
    print("BATTERY 2: NOVEL PHYSICAL ATTACK VECTORS ON ARTIX-7")
    print("====================================================================")
    b2 = {}
    
    # Vector 1: Asymmetric Clock Duty-Cycle Distortion
    v1_traces = gen_clock_duty_cycle(500, 2000, rng, duty=0.35)
    b2["clock_duty_cycle_distortion"] = harness.evaluate_cohort("Novel Vector 1: Asymmetric Clock Duty-Cycle Distortion (35/65)", v1_traces)
    
    # Vector 2: Localized BRAM Sense-Amp Contention
    v2_traces = gen_bram_contention(500, 2000, rng, n_spikes=8, amp=0.40)
    b2["bram_sense_amp_contention"] = harness.evaluate_cohort("Novel Vector 2: Localized BRAM Sense-Amp Contention (Micro-Spikes)", v2_traces)

    # Vector 3: 1/f Pink-Noise Camouflaged Spectral Modulation
    v3_traces = gen_pink_spectral_leakage(500, 2000, rng, snr_scale=0.08)
    b2["pink_noise_spectral_leakage"] = harness.evaluate_cohort("Novel Vector 3: 1/f Pink-Noise Camouflaged Spectral Leakage (Sub-Threshold)", v3_traces)

    # Vector 4: SMPS Buck Ringing (Benign Noise Probe)
    v4_traces = gen_smps_ringing(500, 2000, rng, amp=0.40)
    b2["smps_buck_ringing_benign"] = harness.evaluate_cohort("Novel Vector 4: SMPS Buck Ringing Transient (Benign Load Step)", v4_traces, is_benign_ground_truth=True)

    # Vector 5: Thermal Shock Droop
    v5_traces = gen_thermal_shock_droop(500, 2000, rng, depth=0.30)
    b2["thermal_shock_droop"] = harness.evaluate_cohort("Novel Vector 5: Thermal Shock Exponential Droop", v5_traces)

    results["batteries"]["novel_physical_vectors"] = b2
    for k, v in b2.items():
        print(f"  [{v['name']}] Single-Trace: {v['single_trace_attack_rate']*100:.2f}%, 10:3 Consensus: {v['consensus_10_3_alert_rate']*100:.2f}%, Classes: {v['class_counts']}")

    # 3. Systemic Consensus & Warmup Evasion
    print("\n====================================================================")
    print("BATTERY 3: SYSTEMIC CONSENSUS & WARMUP EVASION")
    print("====================================================================")
    b3 = {}
    b3["warmup_evasion"] = harness.evaluate_warmup_evasion(n_captures=20, windows_per_capture=31)
    b3["cadence_evasion"] = harness.evaluate_cadence_evasion(n_consensus_blocks=50)
    results["batteries"]["consensus_evasions"] = b3
    print(f"  [{b3['warmup_evasion']['name']}] Evasion Success: {b3['warmup_evasion']['evasion_success']}, Consensus Alerts: {b3['warmup_evasion']['consensus_alerts_raised']}/{b3['warmup_evasion']['total_windows']}")
    print(f"  [{b3['cadence_evasion']['name']}] Evasion Success: {b3['cadence_evasion']['evasion_success']}, Consensus Alerts: {b3['cadence_evasion']['consensus_alerts_raised']}/{b3['cadence_evasion']['total_windows']}")

    # 4. Real Silicon Hardware Benign Validation
    print("\n====================================================================")
    print("BATTERY 4: REAL-SILICON HARDWARE BENIGN VALIDATION (NEXYS A7-50T)")
    print("====================================================================")
    b4 = harness.evaluate_real_silicon_benign()
    results["batteries"]["real_silicon"] = b4
    print(f"  [{b4['name']}] Traces: {b4.get('n_traces')}, Single-Trace: {b4.get('single_trace_attack_rate', 0)*100:.2f}%, 10:3 Consensus: {b4.get('consensus_10_3_alert_rate', 0)*100:.2f}%, Classes: {b4.get('class_counts')}")

    out_file = REPO / "red_team_v6_results.json"
    out_file.write_text(json.dumps(results, indent=2))
    print(f"\nAll results successfully written to: {out_file}")

if __name__ == "__main__":
    main()
