"""L-09 24 h benign gate: segment/minute judge and its operating characteristic (C-09, #30).

24 checkpointed 1 h segments, resumed from checkpoint and never restarted from zero. A false-ALARM minute is any on-die
ALARM in the minute. PASS iff the two-sided CP95 upper bound on that fraction is <= p_bar on the observed minutes.
SW-SYNTHETIC OC; nothing here touches a board.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from vlsi.r3.host.oc_common import block_bootstrap_counts, binom_pass, cp, k_max, runnable

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "config" / "r3_benign_24h.json"
_SHA = re.compile(r"[0-9a-f]{64}")
_KEYS = ("segments", "segment_min", "coverage_min", "p_bar", "p_ok", "bootstrap_block_min")


class BenignConfigError(Exception):
    """The registered constants are unusable: judge nothing."""


def load_config(path: Path | None = None) -> dict:
    cfg = json.loads(Path(path or CONFIG).read_text(encoding="utf-8"))
    if not (isinstance(cfg.get("bitstream_sha256"), str) and _SHA.fullmatch(cfg["bitstream_sha256"])):
        raise BenignConfigError(f"bitstream_sha256 is not a 64-hex SHA-256 ({cfg.get('bitstream_sha256')!r})")
    missing = [k for k in _KEYS if k not in cfg]
    if missing:
        raise BenignConfigError(f"config lacks {missing}")
    return cfg


# Each protocol guard is its own function so a mutation test can switch exactly one off.
def _complete_ok(segs: list[dict], cfg: dict) -> bool:
    return len(segs) == cfg["segments"]


def _sequence_ok(segs: list[dict]) -> bool:
    """The ordered, distinct segment ids 0..len-1 (the count itself is _complete_ok): 24 copies of one segment are not 24 hours."""
    ids = [s.get("segment") for s in segs]
    return all(isinstance(i, int) and not isinstance(i, bool) for i in ids) and ids == list(range(len(ids)))


def _restart_ok(seg: dict) -> bool:
    return seg.get("segment") == 0 or seg.get("resumed_from_checkpoint") is True


def _coverage_ok(seg: dict, cfg: dict) -> bool:
    return round(len(seg["minutes"]) / cfg["segment_min"], 9) >= cfg["coverage_min"]


def _well_formed(seg: dict, cfg: dict) -> bool:
    m = seg.get("minutes")
    return (isinstance(m, list) and len(m) <= cfg["segment_min"]
            and all(isinstance(v, int) and not isinstance(v, bool) and v in (0, 1) for v in m))


def minutes_from_segments(segs: list[dict], cfg: dict) -> tuple[np.ndarray, list[dict]]:
    """Per-minute ALARM flags of the covered minutes, and every ALARM minute as an event."""
    flags, events = [], []
    for i, s in enumerate(segs):
        for m, v in enumerate(s["minutes"]):
            flags.append(v)
            if v:
                e = {"segment": s.get("segment", i), "minute": m, "global_minute": s.get("segment", i) * cfg["segment_min"] + m}
                if "t0_s" in s:
                    e["t_s"] = s["t0_s"] + 60 * m
                events.append(e)
    return np.array(flags, int), events


def judge_benign(segs: list[dict], cfg: dict) -> dict:
    """Order: protocol FAIL (segment count, restart from zero, malformed record), coverage INCONCLUSIVE, then the CP95 bound.
    Fewer segments than registered is a FAIL even when the clean minutes alone would meet the bound."""
    if not all(isinstance(s.get("segment"), int) and not isinstance(s.get("segment"), bool) for s in segs):
        return {"verdict": "FAIL", "reason": "a segment id is missing or not an integer", "n": 0, "k": 0, "events": [], "p_bar": cfg["p_bar"]}
    ok_form = all(_well_formed(s, cfg) for s in segs)
    flags, events = minutes_from_segments([s for s in segs if _well_formed(s, cfg)], cfg)
    n, k = int(flags.size), int(flags.sum())
    out = {"n": n, "k": k, "k_max": k_max(n, cfg["p_bar"]) if n else -1, "events": events,
           "cp95_upper": cp(k, n)[1] if n else 1.0, "p_bar": cfg["p_bar"]}
    restarted = [s.get("segment", i) for i, s in enumerate(segs) if not _restart_ok(s)]
    if not ok_form:
        return {"verdict": "FAIL", "reason": "a segment record is malformed (minute not 0/1, or more minutes than a segment)", **out}
    if not _complete_ok(segs, cfg):
        return {"verdict": "FAIL", "reason": f"segments: {len(segs)} of the registered {cfg['segments']}", **out}
    if not _sequence_ok(segs):
        return {"verdict": "FAIL", "reason": "segment ids are not the ordered distinct sequence 0..N-1 (duplicated, missing or out of order)", **out}
    if restarted:
        return {"verdict": "FAIL", "reason": "restarted from zero instead of resumed from checkpoint", "restarted_segments": restarted, **out}
    low = [s.get("segment", i) for i, s in enumerate(segs) if not _coverage_ok(s, cfg)]
    if low:
        return {"verdict": "INCONCLUSIVE", "reason": "segment coverage below the registered minimum", "low_coverage_segments": low, **out}
    return {"verdict": "PASS" if n and round(out["cp95_upper"], 12) <= cfg["p_bar"] else "FAIL", **out}


def _template(n: int, p: float, cluster_len: int, rng) -> np.ndarray:
    """A planted minute series at event rate p whose events arrive in runs of cluster_len minutes."""
    starts = rng.random(n) < p / cluster_len
    return np.clip(np.convolve(starts.astype(float), np.ones(cluster_len))[:n], 0, 1)


def benign_oc(cfg: dict, cluster_len: int, rng, n_sim: int = 10_000) -> dict:
    """RUNNABLE iff P(PASS | true rate p_ok) >= 0.90 and P(PASS | true rate p_bar) <= 0.05, decided on the WORSE of the
    independent-minute binomial and a circular block bootstrap of minute-clustered alarms (runs of cluster_len minutes)."""
    n = cfg["segments"] * cfg["segment_min"]
    kmax = k_max(n, cfg["p_bar"])
    binom = {"n": n, "k_max": kmax, "p_pass_min": binom_pass(n, kmax, cfg["p_ok"]), "p_pass_null": binom_pass(n, kmax, cfg["p_bar"])}
    boot = {}
    for key, p in (("p_pass_min", cfg["p_ok"]), ("p_pass_null", cfg["p_bar"])):
        tpl = _template(100 * n, p, cluster_len, rng)
        boot[key] = float((block_bootstrap_counts(tpl, cfg["bootstrap_block_min"], n, n_sim, rng) <= kmax).mean())
    boot |= {"cluster_len": cluster_len, "block_min": cfg["bootstrap_block_min"], "n_sim": n_sim}
    worse = {"p_pass_min": min(binom["p_pass_min"], boot["p_pass_min"]), "p_pass_null": max(binom["p_pass_null"], boot["p_pass_null"])}
    return {"binomial": binom, "bootstrap": boot, "decided_on": worse, "runnable": runnable(worse["p_pass_min"], worse["p_pass_null"])}
