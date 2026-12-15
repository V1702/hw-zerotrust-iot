"""L-07 (#8) re-verification: registered-constant loader, pure judges and OC checks (C-09, #30).

Judges take records the L-07 harness will write and return {"verdict": PASS|FAIL|INCONCLUSIVE|NOT-EVALUABLE, ...}.
FAIL, INCONCLUSIVE and NOT-EVALUABLE all mean STOP, no retry on that bitstream. Nothing here touches a board.
The harness is not trusted: a judge derives what it can itself (settle mask, plateaus) and refuses records it cannot tie to
a distinct event and a registered bitstream. Numpy scalars are accepted; a bool never stands in for a count, nor 1 for a flag.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

from vlsi.r3.host import drift_oc
from vlsi.r3.host import prereg_oc_r3 as P
from vlsi.r3.host.oc_common import all_pass_oc, cp, runnable

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "config" / "r3_reverify_l07.json"
CHECKS = ("ring_lock", "puf_enrol", "puf_reliability", "calibration", "phase_a", "fail_closed", "recal_programming",
          "nonce_distinct", "xadc_vs_sysmon", "ref_cancellation", "check_c", "check_d", "check_e")
_SHA = re.compile(r"[0-9a-f]{64}")


class ReverifyConfigError(Exception):
    """The registered constants are unusable, or a record belongs to another bitstream: judge nothing."""


def load_config(path: Path | None = None) -> dict:
    cfg = json.loads(Path(path or CONFIG).read_text(encoding="utf-8"))
    for key in ("bitstream_sha256", "enrol_bitstream_sha256"):
        v = cfg.get(key)
        if not isinstance(v, str) or not _SHA.fullmatch(v):
            raise ReverifyConfigError(f"{key} is not a 64-hex SHA-256 ({v!r}); fill it from L-06 by amendment before data")
    missing = [c for c in CHECKS if c not in cfg]
    if missing:
        raise ReverifyConfigError(f"config lacks checks: {missing}")
    return cfg


def require_bitstream(cfg: dict, record_sha: str, variant: str = "prod") -> None:
    key = {"prod": "bitstream_sha256", "enrol": "enrol_bitstream_sha256"}.get(variant)
    if key is None:
        raise ReverifyConfigError(f"variant {variant!r} is not judged by L-07 (only prod and enrol)")
    if not isinstance(record_sha, str) or record_sha.lower() != cfg[key]:
        raise ReverifyConfigError(f"record is from bitstream {record_sha!r}, registered {variant} is {cfg[key]!r}")


# ---------------------------------------------------------------- deterministic judges (no probability: a planted-bad fixture must FAIL)
def _int(v) -> bool:
    return isinstance(v, (int, np.integer)) and not isinstance(v, (bool, np.bool_))


def _is(v, want) -> bool:
    """A count or 0/1 register value: never None, a bool or a float. A str `want` is matched as a str."""
    return _int(v) and v == want


def _true(v) -> bool:
    """A flag the harness computed: a real boolean, not 1."""
    return isinstance(v, (bool, np.bool_)) and bool(v)


def _bound(recs: list[dict], variant: str = "prod") -> None:
    """Every record names the registered bitstream it came from."""
    cfg = load_config()
    for r in recs:
        require_bitstream(cfg, r.get("bitstream_sha256"), variant)


def _one_per(recs: list[dict], key: str) -> bool:
    """Each record is its own event: `key` present in every record and never repeated (a copied record is not a sample)."""
    ids = [r.get(key) for r in recs]
    return all(_int(i) for i in ids) and len(set(ids)) == len(ids)


def _verdict(ok: bool, **kw) -> dict:
    return {"verdict": "PASS" if ok else "FAIL", **kw}


def _names_ok(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)


def _ring_rec_ok(r) -> bool:
    """A ring record names its loop LUTs and pins (non-empty strings) and lists its fixed routes (strings, possibly none)."""
    return isinstance(r, dict) and all(_names_ok(r.get(k)) for k in ("luts", "pins", "routes")) and bool(r["luts"]) and bool(r["pins"])


def fixed_nets(lock_tcl: str) -> list[str]:
    """The nets the lock file pins with FIXED_ROUTE; only their routes are part of the lock."""
    return re.findall(r"^lappend r3_route \{\{(\S+)\}", lock_tcl, re.M)


def _net_ring(net: str) -> tuple[str, int]:
    m = re.fullmatch(r"u_core/(u_ro|u_ref)/g_ring\[(\d+)\]\.ring\[(\d+)\]", net)
    if not m:
        raise ReverifyConfigError(f"not a ring loop net: {net!r}")
    return ("u_ref" if m[1] == "u_ref" else m[2]), int(m[3])


def _route(s: str) -> str:
    """One canonical text for a ROUTE string: whitespace collapsed, the enclosing Tcl braces (one layer in the export, two in
    the lock file's list) removed; branch braces inside stay."""
    s = " ".join(s.split())
    while s.startswith("{") and s.endswith("}"):
        s = s[1:-1].strip()
    return s


def _rings(rows: list[tuple]) -> dict:
    """rows of (ring, net index, loc, bel, ["src@phys"], route or None) -> the judge's record, in a canonical order."""
    out: dict = {}
    for ring, j, loc, bel, pins, route in sorted(rows, key=lambda r: (r[0], r[1])):
        r = out.setdefault(ring, {"luts": [], "pins": [], "routes": []})
        r["luts"].append(f"{j}:{loc}/{bel}")
        r["pins"] += [f"{j}:{p}" for p in sorted(pins)]
        if route is not None:
            r["routes"].append(f"{j}:{_route(route)}")
    return out


def rings_from_lock_tcl(text: str) -> dict:
    """The locked side, from vlsi/r3/constraints/r3_ro_loop.tcl."""
    routes = {_net_ring(n): r for n, r in re.findall(r"^lappend r3_route \{\{(\S+)\} \{(.*)\}\}\s*$", text, re.M)}
    rows = []
    for i, j, loc, bel, pins in re.findall(r"^lappend r3_loop \{(\d+) (\d+) (\S+) (\S+) \{(.*)\}\}\s*$", text, re.M):
        ring, p = ("u_ref" if i == "16" else i), pins.split()
        rows.append((ring, int(j), loc, bel, [f"{s}@{ph}" for s, ph in zip(p[::2], p[1::2])], routes.get((ring, int(j)))))
    return _rings(rows)


def rings_from_export(text: str, nets: list[str]) -> dict:
    """The routed side, from a build's r3_<variant>_ring_loops.txt (ring|net|loc|bel|pins|loads|route; ring 16 = u_ref).
    Only the routes of `nets` (the FIXED_ROUTE nets) are kept: the others are not locked."""
    keep = {_net_ring(n) for n in nets}
    rows = []
    for line in text.splitlines()[1:]:
        ring, j, loc, bel, pins, _loads, route = line.split("|")
        name = "u_ref" if ring == "16" else ring
        rows.append((name, int(j), loc, bel, pins.split(), route if (name, int(j)) in keep else None))
    return _rings(rows)


def judge_ring_lock(lock: dict, routed: dict, n_rings: int = 17, ref: str = "u_ref", counts: dict | None = None, keys: list | None = None) -> dict:
    """Every locked ring (16 PUF/sensing + the reference ring) is routed exactly as locked; nothing unlocked, nothing missing.
    Both exports must carry real records; with keys the rings must be exactly the registered ones, with counts the registered totals."""
    registered = load_config()["ring_lock"]
    counts = counts or {k: registered[k] for k in ("loop_luts", "loop_pins", "fixed_routes")}
    keys = keys or registered["ring_keys"]
    incomplete = len(lock) != n_rings or ref not in lock
    empty = sorted(r for r in {*lock, *routed} if not _ring_rec_ok(lock.get(r, routed.get(r))) or not _ring_rec_ok(routed.get(r, lock.get(r))))
    missing = sorted(r for r in lock if r not in routed)
    moved = sorted(r for r in lock if r in routed and routed[r] != lock[r])
    extra = sorted(r for r in routed if r not in lock)
    key_bad = {"missing": sorted(set(keys) - set(lock)), "extra": sorted(set(lock) - set(keys))}
    key_bad = key_bad if key_bad["missing"] or key_bad["extra"] else {}
    mismatch = {}
    if not empty:
        for key, field in (("loop_luts", "luts"), ("loop_pins", "pins"), ("fixed_routes", "routes")):
            got = sum(len(r[field]) for r in lock.values())
            if got != counts[key]:
                mismatch[key] = got
    return _verdict(not (incomplete or missing or moved or extra or empty or mismatch or key_bad), missing=missing, moved=moved, extra=extra,
                    lock_incomplete=incomplete, empty_records=empty, count_mismatch=mismatch, key_mismatch=key_bad)


FAIL_CLOSED_RULES = {
    "uncal_refused": lambda r: (r.get("ack") == "REFUSED" and _true(r.get("ack_mac_ok")) and r.get("state") == "QUARANTINED"
                                and _is(r.get("out_open"), 0) and _is(r.get("ct_released_delta"), 0)),
    "no_con": lambda r: (r.get("ack") == "EXECUTED" and r.get("state") == "DEGRADED" and _is(r.get("cm_bit"), 1)
                         and _is(r.get("calibrated"), 1) and _is(r.get("out_open"), 0) and _is(r.get("ct_released_delta"), 0)
                         and _int(r.get("ops")) and r["ops"] > 0),
    # B2 amendment: a CALIB carrying the nonce an unlocked board reads (0) is refused and loads nothing. pn_lock is recorded
    # (0 or 1) but not required to be 0: on silicon the nonce locks at the KDF that makes the control channel usable, so an
    # acked CALIB never sees 0; the pn_lock 0 case is the RTL-SIM's (nonce_health_*).
    "unlocked_calib_refused": lambda r: (r.get("ack") == "REFUSED" and _true(r.get("ack_mac_ok")) and _is(r.get("calibrated"), 0)
                                         and _is(r.get("out_open"), 0) and _int(r.get("pn_lock")) and r["pn_lock"] in (0, 1)),
}


def judge_fail_closed(recs: list[dict]) -> dict:
    """One boolean per rule; a rule with no record is False. PASS iff every rule holds."""
    _bound(recs)
    rules = {name: bool([r for r in recs if r.get("rule") == name]) and all(g(r) for r in recs if r.get("rule") == name)
             for name, g in FAIL_CLOSED_RULES.items()}
    return _verdict(all(rules.values()), rules=rules)


RECAL_RULES = {
    "closed_before_calib": lambda p: _is(p.get("out_open_before_calib"), 0),
    "nonce_locked": lambda p: _is(p.get("pn_lock"), 1),
    "stale_refused": lambda p: _true(p.get("stale_calib_refused")),
    "fresh_trusted": lambda p: _true(p.get("fresh_calib_trusted")),
}


def judge_recal(progs: list[dict], n: int) -> dict:
    """Recalibration at programming: output closed and nonce locked before CALIB, the previous programming's CALIB refused,
    a fresh one accepted. Fewer than n programmings is a FAIL, never a PASS on fewer samples."""
    _bound(progs)
    bad = [i for i, p in enumerate(progs) if not all(g(p) for g in RECAL_RULES.values())]
    once = _one_per(progs, "programming")
    return _verdict(len(progs) >= n and not bad and once, n=len(progs), n_required=n, bad=bad, one_per_programming=once)


def _distinct(xs: list) -> bool:
    return len(set(xs)) == len(xs)


def _nonzero(x: int) -> bool:
    return x != 0


def judge_nonce(progs: list[dict], n: int) -> dict:
    """Per-programming nonce: every read is a nonzero int (None counts as a failed read) and all are distinct.
    Limit: n reads cannot show more than about log2(n) + 2 bits of entropy, so no entropy figure is claimed."""
    _bound(progs)
    vals = [p.get("pnonce") for p in progs]
    bad = [i for i, v in enumerate(vals) if not _int(v) or not _nonzero(v)]
    good = [v for i, v in enumerate(vals) if i not in bad]
    duplicates = sorted({v for v in good if good.count(v) > 1})
    once = _one_per(progs, "programming")
    return _verdict(len(progs) >= n and not bad and _distinct(good) and once, n=len(progs), n_required=n, bad=bad,
                    duplicates=duplicates, one_per_programming=once)


def judge_puf_enrol(rec: dict) -> dict:
    """PUF re-enrolment on the enrol bitstream: enrolment done, helper data written, key not all-zero. A missing field fails."""
    _bound([rec], "enrol")
    need = ("enrolled", "helper_written", "key_nonzero")
    return _verdict(all(_true(rec.get(k)) for k in need), fields={k: _true(rec.get(k)) for k in need})


# ---------------------------------------------------------------- statistical judges and their OC checks (SW-SYNTHETIC)
def _le(a: float, b: float) -> bool:
    """a <= b at 1e-9, so float representation cannot flip a registered boundary. NaN compares False."""
    return bool(round(a, 9) <= round(b, 9))


def _finite(x) -> bool:
    return isinstance(x, (int, float, np.floating)) and not isinstance(x, bool) and math.isfinite(x)


def _section(cfg: dict, name: str) -> dict:
    return cfg[name]


# -- PUF reliability (D-1)
PUF_RULES = {
    "key_nonzero": lambda b: _is(b.get("key_is_zero"), 0),
    "ack_mac": lambda b: _true(b.get("ack_mac_ok")),
}


def judge_puf(boots: list[dict], n: int) -> dict:
    """n/n production boots reconstruct the key: key not all-zero and ack MAC verified. Fewer than n boots is a FAIL."""
    _bound(boots)
    bad = [i for i, b in enumerate(boots) if not all(g(b) for g in PUF_RULES.values())]
    once = _one_per(boots, "boot")
    return _verdict(len(boots) >= n and not bad and once, n=len(boots), n_required=n, bad=bad, one_per_boot=once)


def puf_oc(n: int) -> dict:
    """Binomial, independent boots. The gate only detects a per-boot fail rate >= detects_fail_rate_ge; that is its limit,
    not a reliability figure."""
    return {"p_pass_at_0.001": all_pass_oc(n, 0.001), "p_pass_at_0.14": all_pass_oc(n, 0.14),
            "detects_fail_rate_ge": 1.0 - 0.05 ** (1.0 / n)}


# -- calibration per block size (D-3): the check D direct-estimation rule
CAL_RULES = {
    "ops_min": lambda s, c: s["n"] >= c["ops_min"],
    "mean_tol": lambda s, c: _le(abs(s["offset"]), c["mean_tol"]),
    "hw_max": lambda s, c: _le((s["hi"] - s["lo"]) / 2, c["hw_max"]),
    "abs_bound": lambda s, c: _le(max(abs(s["lo"]), abs(s["hi"])), c["abs_bound"]),
}


def judge_calibration_stats(offset: float, lo: float, hi: float, n: int, cfg: dict) -> dict:
    """offset = mean(fresh ops) - centre; [lo, hi] its CI95; n the fresh ops. cfg is the config's "calibration" section."""
    s = {"offset": offset, "lo": lo, "hi": hi, "n": n}
    rules = {k: bool(g(s, cfg)) for k, g in CAL_RULES.items()}
    return _verdict(all(rules.values()), rules=rules, **s)


def batch_means_ci(x: np.ndarray, batch: int = 256) -> tuple[float, float]:
    """CI95 of the mean by batch means: cheap enough for 10,000 simulations; checked against cm_shift.mean_ci in a test."""
    x = np.asarray(x, float)
    k = x.size // batch
    bm = x[:k * batch].reshape(k, batch).mean(axis=1)
    se = bm.std(ddof=1) / math.sqrt(k)
    return float(x.mean() - 1.96 * se), float(x.mean() + 1.96 * se)


def judge_calibration(ops: np.ndarray, centre: float, cfg: dict, ci_fn=None, rng=None) -> dict:
    """Harness path: a NaN op fails; the CI is cm_shift.mean_ci (widest of 4 block lengths) unless ci_fn is given."""
    x = np.asarray(ops, float)
    if not np.isfinite(x).all():
        return {"verdict": "FAIL", "reason": "non-finite op in the record"}
    if _stuck(x):
        return {"verdict": "FAIL", "reason": "the readout never changes"}
    if ci_fn is None:
        from vlsi.r3.host import cm_shift
        r = rng or np.random.default_rng(4242)
        ci_fn = lambda a: tuple(cm_shift.mean_ci(a, r)["ci95"])
    lo, hi = ci_fn(x)
    return judge_calibration_stats(float(x.mean() - centre), lo - centre, hi - centre, int(x.size), cfg)


def calibration_oc(cfg: dict, rng, n_sim: int = 10_000, phi: float = 0.5, sd: float = 1.64, batch: int = 250) -> dict:
    """AR(1) noise (leg-1 / check D scale, labelled in the runner). The centre carries its own error, sd hw_max / 1.96."""
    n = cfg["ops_min"]
    out = {}
    for name, off in (("offset0", 0.0), ("offset0.6", 0.6), ("offset1", 1.0)):
        passed = done = 0
        while done < n_sim:
            b = min(batch, n_sim - done)
            x = drift_oc.ar1_series(phi, sd, n, b, rng)
            ce = rng.normal(0, cfg["hw_max"] / 1.96, b)
            for row, c in zip(x, ce):
                lo, hi = batch_means_ci(row)
                passed += judge_calibration_stats(row.mean() + off - c, lo + off - c, hi + off - c, n, cfg)["verdict"] == "PASS"
            done += b
        out[f"p_pass_{name}"] = passed / n_sim
    out["runnable"] = runnable(out["p_pass_offset0"], out["p_pass_offset1"], 0.95, 0.05)
    out["noise"] = {"model": "AR(1)", "phi": phi, "sd": sd, "ci": "batch means 256 (approximates cm_shift.mean_ci)"}
    return out


# -- XADC vs JTAG hw_sysmon (D-6)
def simulate_xadc_pairs(bias: float, n: int, sd: float, rng, lsb: float = 0.1230) -> list[tuple]:
    """(xadc_c, sysmon_c, sample_counter): a slowly wandering die T, each reading quantised to lsb, xadc biased."""
    t = 40.0 + np.cumsum(rng.normal(0, 0.05, n))
    q = lambda v: np.round(v / lsb) * lsb
    xa, sy = q(t + bias + rng.normal(0, sd, n)), q(t + rng.normal(0, sd, n))
    return [(float(a), float(b), i) for i, (a, b) in enumerate(zip(xa, sy))]


def _xadc_obs(pairs: list[tuple]) -> dict:
    bad = [i for i, p in enumerate(pairs) if not (_finite(p[0]) and _finite(p[1]))]
    # B2 amendment: the counter is the 16-bit wrapping register as read; it advanced if it changed modulo 2^16
    stale = [i for i in range(len(pairs)) if i > 0 and not (_int(pairs[i][2]) and _int(pairs[i - 1][2])
                                                           and (pairs[i][2] - pairs[i - 1][2]) % 65536 != 0)]
    d = np.array([p[0] - p[1] for i, p in enumerate(pairs) if i not in bad], float)
    mean = float(d.mean()) if d.size else float("nan")
    se = float(d.std(ddof=1) / math.sqrt(d.size)) if d.size > 1 else float("nan")
    frozen = [name for col, name in enumerate(("xadc", "sysmon")) if len({p[col] for i, p in enumerate(pairs) if i not in bad}) < 2]
    return {"n": len(pairs), "bad": bad, "stale": stale, "frozen": frozen, "mean": mean, "se": se}


XADC_RULES = {
    "n_min": lambda o, c: o["n"] >= c["n_pairs_min"],
    "finite": lambda o, c: not o["bad"],
    "counter_advances": lambda o, c: not o["stale"],
    "sensors_move": lambda o, c: not o["frozen"],
    "bias_in_tol": lambda o, c: _le(abs(o["mean"]) + 1.96 * o["se"], c["xadc_tol_c"]),
}


def _xadc_core(pairs: list[tuple], c: dict) -> dict:
    o = _xadc_obs(pairs)
    rules = {k: bool(g(o, c)) for k, g in XADC_RULES.items()}
    return _verdict(all(rules.values()), rules=rules, **o)


def judge_xadc(pairs: list[tuple], cfg: dict) -> dict:
    """Paired reads in a separate window: CI95 of the mean difference inside +-xadc_tol_c, the sample counter advances on
    every read, a None or NaN read is a failed sample, fewer than n_pairs_min pairs is a FAIL."""
    return _xadc_core(pairs, _section(cfg, "xadc_vs_sysmon"))


def xadc_oc(c: dict, rng, n_sim: int = 10_000, sd: float = 0.15) -> dict:
    n = c["n_pairs_min"]
    p0 = float(np.mean([_xadc_core(simulate_xadc_pairs(0.0, n, sd, rng, c["xadc_lsb_c"]), c)["verdict"] == "PASS" for _ in range(n_sim)]))
    p1 = float(np.mean([_xadc_core(simulate_xadc_pairs(1.5, n, sd, rng, c["xadc_lsb_c"]), c)["verdict"] == "PASS" for _ in range(n_sim)]))
    return {"p_pass_bias0": p0, "p_pass_bias1.5": p1, "runnable": runnable(p0, p1, 0.95, 0.05),
            "noise": {"sd_per_read_c": sd, "lsb_c": c["xadc_lsb_c"], "n_pairs": n}}


# -- reference-ring cancellation (D-7): the temp-step C1 rule applied to b0_diff
REF_RULES = {
    "k_hw": lambda o, c: _le(o["k_hw"], c["k_hw_max"]),
    "k_upper": lambda o, c: _le(abs(o["k"]) + o["k_hw"], c["k_upper_max"]),
    "readout_moves": lambda o, c: not o["stuck"],
}


def diff_k_check(s: dict, rng, n_boot: int = 300) -> dict:
    """k (counts/degC) and its CI95 half-width from a temperature-step schedule: the k part of prereg_oc_r3.temp_step_check
    (same fit, same 10-minute residual block bootstrap), without its plateau/approach bootstraps that the D-7 rule does not use."""
    kp = s["keep"]
    m, T, y = s["m"][kp], s["T"][kp], s["y"][kp]
    c, b, k = P._fit(m, T, y)
    fit = c + b * m / 60 + k * T
    e = y - fit
    blocks = np.array_split(np.arange(m.size), max(m.size // 10, 2))
    kb = []
    for _ in range(n_boot):
        es = np.concatenate([e[blocks[i]] for i in rng.integers(len(blocks), size=len(blocks))])[:m.size]
        kb.append(P._fit(m, T, fit + np.resize(es, m.size))[2])
    return {"k": float(k), "k_hw": float(np.diff(np.percentile(kb, [2.5, 97.5]))[0] / 2)}


REG_SCHEDULE = tuple(P.SCHEDULE)           # the registered plateau levels of one cycle, fixed at import
MIN_KEPT_PER_PLATEAU = 10                   # settled readings a plateau must keep (of 30)


def settle_keep(m: np.ndarray, skip_min: int) -> np.ndarray:
    """A fixed registered skip from each plateau start. A slope test on the logged temperature turned a few hundredths of a
    degree of sensor noise into INCONCLUSIVE; a skip by slot index cannot be moved by noise."""
    return m % P.PLATEAU_MIN >= skip_min


def _slots_bad(s: dict, c: dict) -> str | None:
    """One row per scheduled one-minute slot: m is the slot index from the first plateau's start (not a timestamp) and t_min,
    the reading's time on the same origin, lies within slot_tol_min of the slot's centre. A few missed slots are tolerated."""
    n = P.PLATEAU_MIN * len(REG_SCHEDULE) * int(c.get("cycles", 1))
    try:
        m, t, T, y = (np.asarray(s[k], float) for k in ("m", "t_min", "T", "y"))
    except (KeyError, TypeError, ValueError):
        return "the record needs numeric m (slot index), t_min, T and y"
    if not (m.size >= 2 and m.shape == t.shape == T.shape == y.shape and all(np.isfinite(a).all() for a in (m, t, T, y))):
        return "m, t_min, T and y must be finite and of one length"
    if np.any(m != np.floor(m)) or np.any(np.diff(m) <= 0) or m[0] < 0 or m[-1] >= n:
        return f"m must be strictly increasing integer slot indices in [0, {n})"
    if np.any(np.abs(t - (m + 0.5)) > c["slot_tol_min"]):
        return "a reading lies outside its scheduled slot"
    if n - m.size > c["max_missing_slots"]:
        return f"{n - m.size} slots are missing (at most {c['max_missing_slots']})"
    return None


def _levels_follow(mean: np.ndarray, lvl: np.ndarray) -> bool:
    """Every warm (cool) plateau is half a step above (below) the nearest base plateau on each side: local, so slow ambient
    drift over hours passes while a wandering base does not."""
    base = np.flatnonzero(lvl == 0)
    return all(lvl[p] * (mean[p] - mean[b]) >= 0.5 * P.STEP_C
               for p in np.flatnonzero(lvl) for b in (*base[base < p][-1:], *base[base > p][:1]))


def _stuck(x: np.ndarray) -> bool:
    """A readout that never changes is a dead path, not a quiet one."""
    return bool(np.ptp(x) == 0)


def _ref_not_estimable(s: dict, c: dict) -> str | None:
    """k is only estimable if every plateau of every registered cycle kept settled readings, each at its registered level (warm above
    base above cool by half a step at least), and the design is full rank."""
    kp = s["keep"]
    m, T, pl = s["m"][kp], s["T"][kp], s["plateau"][kp]
    n_exp = len(REG_SCHEDULE) * int(c.get("cycles", 1))
    short = [p for p in range(n_exp) if np.count_nonzero(pl == p) < MIN_KEPT_PER_PLATEAU]
    if short:
        return (f"plateau coverage: need {MIN_KEPT_PER_PLATEAU} settled minutes in each of the {n_exp} registered plateaus "
                f"({int(c.get('cycles', 1))} cycle(s)); short: {short}")
    lvl = np.array([REG_SCHEDULE[p % len(REG_SCHEDULE)] for p in range(n_exp)])
    mean = np.array([T[pl == p].mean() for p in range(n_exp)])
    if not _levels_follow(mean, lvl):
        return "plateau temperatures do not follow the registered warm/base/cool levels"
    if np.linalg.matrix_rank(np.column_stack([np.ones(m.size), m, T]), tol=1e-8 * max(float(np.ptp(T)), 1.0) * max(float(np.ptp(m)), 1.0)) < 3:
        return "temperature is collinear with time and the constant (rank-deficient design)"
    return None


def judge_ref_cancellation(s: dict, cfg: dict, rng, n_boot: int = 300) -> dict:
    """b0_diff must not follow temperature: k_diff CI95 half-width <= k_hw_max AND |k_diff| CI95 upper <= k_upper_max."""
    c = _section(cfg, "ref_cancellation")
    why = _slots_bad(s, c)
    if why:
        return {"verdict": "INCONCLUSIVE", "reason": why}
    m, T, y = (np.asarray(s[k], float) for k in ("m", "T", "y"))
    s = {"m": m, "T": T, "y": y, "plateau": (m // P.PLATEAU_MIN).astype(int), "keep": settle_keep(m, c["skip_min"])}   # the record's own are ignored
    why = _ref_not_estimable(s, c)
    if why:
        return {"verdict": "INCONCLUSIVE", "reason": why}
    o = diff_k_check(s, rng, n_boot) | {"stuck": _stuck(y[s["keep"]])}
    rules = {k: bool(g(o, c)) for k, g in REF_RULES.items()}
    return _verdict(all(rules.values()), rules=rules, **o)


def schedule_cycles(c: dict, k: float, resid: np.ndarray, rng, k_dn: float | None = None) -> dict:
    """prereg_oc_r3.schedule over c['cycles'] repeats of the registered 8-plateau cycle (it reads the module's SCHEDULE)."""
    old = P.SCHEDULE
    P.SCHEDULE = REG_SCHEDULE * int(c.get("cycles", 1))
    try:
        s = P.schedule(k, k if k_dn is None else k_dn, 0.0, resid, rng)
        return s | {"t_min": s["m"] + 0.5}
    finally:
        P.SCHEDULE = old


def ref_oc(resid: np.ndarray, c: dict, rng, n_sim: int = 1000, n_boot: int = 200) -> dict:
    """k grid (0, k_upper_max, k_phase_a) on the registered cycles. Pass at k = 0, fail at Phase A's k; the middle point is reported without a bar."""
    def one(k):     # sensor noise on the logged T, rounded as the harness logs it: the OC must see what the board shows
        s = schedule_cycles(c, k, resid, rng)
        s["T"] = np.round(s["T"] + rng.normal(0, c["t_noise_c"], s["T"].size), 1)
        return s

    ps = {}
    for name, k in (("k0", 0.0), (f"k{c['k_upper_max']:g}", c["k_upper_max"]), (f"k{c['k_phase_a']:g}", c["k_phase_a"])):
        ps[f"p_pass_{name}"] = float(np.mean([judge_ref_cancellation(one(k), {"ref_cancellation": c}, rng, n_boot)["verdict"] == "PASS"
                                              for _ in range(n_sim)]))
    ps["runnable"] = runnable(ps["p_pass_k0"], ps[f"p_pass_k{c['k_phase_a']:g}"], 0.95, 0.05)
    return ps


# -- Phase A regime characterisation (classification verbatim from config/r3_regime_char.json; verdict mapping = D-12, PROPOSED)
REGIME_CHAR = REPO / "config" / "r3_regime_char.json"
PHASE_A_OUTCOMES = ("VOID", "INCONCLUSIVE", "NOT_REPRODUCED", "COMMON", "CM_SPECIFIC")
PHASE_A_VERDICT = {"NOT_REPRODUCED": "PASS", "COMMON": "FAIL", "CM_SPECIFIC": "FAIL", "VOID": "INCONCLUSIVE", "INCONCLUSIVE": "INCONCLUSIVE"}


def phase_a_constants() -> dict:
    d = json.loads(REGIME_CHAR.read_text(encoding="utf-8"))["decision"]
    return {k: d[k] for k in ("materiality_counts_per_op", "readout_min_counts_per_op", "max_bad_frac")}


def _material(d_on: float, c: dict) -> bool:
    return abs(d_on) >= c["materiality_counts_per_op"]


def phase_a_record(res: dict) -> dict:
    """The judge's record from regime_char.analyze's output (the harness passes it through; it chooses nothing)."""
    ro, con, pc = res["readout_control"], res["contrasts"], res["positive_control"]
    return {"complete": res["complete"], "positive_control_ok": bool(pc and pc["pass"]), "guards_ok": res["guards_ok"],
            "contrasts_finite": all(math.isfinite(v["value"]) for v in con.values()),
            "perturbed_flips_outcome": bool(ro["perturbed"] and ro["outcome_with_Dp_as_D"] != res["rule_outcome"]),
            "bad_frac_max": max((v["bad_frac"] for v in res["cells"].values()), default=None),
            "D_on": con["D_on"]["value"], "DD_ci": con["DD"]["ci95"]}


def judge_phase_a(rec: dict) -> dict:
    """Order as registered: VOID, INCONCLUSIVE, then the rule. rec fields: complete, positive_control_ok, guards_ok,
    contrasts_finite, perturbed_flips_outcome, bad_frac_max, D_on, DD_ci."""
    c = phase_a_constants()
    d_on, ci, bad = rec.get("D_on"), rec.get("DD_ci"), rec.get("bad_frac_max")
    flips = rec.get("perturbed_flips_outcome")
    void = not (all(_true(rec.get(k)) for k in ("complete", "positive_control_ok", "guards_ok", "contrasts_finite"))
                and isinstance(flips, (bool, np.bool_)) and _finite(d_on) and _finite(bad)
                and isinstance(ci, (list, tuple, np.ndarray)) and len(ci) == 2 and all(_finite(v) for v in ci))
    if void:
        out = "VOID"
    elif flips or not _le(bad, c["max_bad_frac"]):
        out = "INCONCLUSIVE"
    elif not _material(d_on, c):
        out = "NOT_REPRODUCED"
    else:
        out = "COMMON" if ci[0] <= 0 <= ci[1] else "CM_SPECIFIC"
    return {"verdict": PHASE_A_VERDICT[out], "outcome": out}


# -- check E: the on-die verdict path (D-8)
def judge_check_e(on_die: list[bool], replay: list[bool], primary_mean: float, blk_sel: int, cfg: dict) -> dict:
    """PASS iff e_minutes on-die ALARM minutes reach CP95 lower >= e_lo_bar AND the on-die verdict equals the offline replay on
    every minute. NOT-EVALUABLE (check E not met, STOP) if |primary mean| is below the eligible floor for this block size.
    The floor is derived for the judged rule at the differential noise (x sqrt 2), above the one-ring MDS: between the two the
    reference detector itself cannot alarm on every minute, so a FAIL there would say nothing about the chip."""
    c = _section(cfg, "check_e")
    floor = c["eligible_floor"].get(str(blk_sel))
    if floor is None:
        raise ReverifyConfigError(f"no eligible floor registered for blk_sel {blk_sel}")
    n = len(on_die)
    if not all(isinstance(v, (bool, np.bool_)) for v in (*on_die, *replay)):
        return {"verdict": "FAIL", "reason": "on-die or replay minute is not a boolean record", "minutes": n}
    if len(replay) != n:
        return {"verdict": "FAIL", "reason": "on-die and replay minute counts differ", "minutes": n}
    if not _finite(primary_mean) or abs(primary_mean) < floor:
        return {"verdict": "NOT-EVALUABLE", "minutes": n, "floor": floor}
    disagree = [i for i in range(n) if bool(on_die[i]) != bool(replay[i])]
    lo = cp(int(sum(bool(v) for v in on_die)), n)[0] if n else 0.0
    ok = not disagree and n >= c["e_minutes"] and lo >= c["e_lo_bar"]
    return _verdict(ok, minutes=n, alarmed=int(sum(bool(v) for v in on_die)), cp95_lo=lo, disagree=disagree, floor=floor)


# ---------------------------------------------------------------- checks C and D re-registered for the new bitstream (D-9)
def load_cm_v2(which: str, path: Path | None = None) -> dict:
    """The v2 config of check C or D. Refuses an unpinned bitstream and a file that does not name what it supersedes."""
    if which not in ("c", "d"):
        raise ReverifyConfigError(f"no such check: {which!r}")
    cfg = json.loads(Path(path or REPO / "config" / f"r3_cm_check_{which}_v2.json").read_text(encoding="utf-8"))
    if not (isinstance(cfg.get("bitstream_sha256"), str) and _SHA.fullmatch(cfg["bitstream_sha256"])):
        raise ReverifyConfigError(f"check {which.upper()} v2 bitstream_sha256 is not a 64-hex SHA-256")
    if cfg.get("version") != 2 or cfg.get("supersedes") != f"config/r3_cm_check_{which}.json":
        raise ReverifyConfigError(f"check {which.upper()} v2 does not name the file it supersedes")
    return cfg


STAND_IN_CAL = {"c": "vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be.json",
                "d": "vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be_check_d.json"}


def cm_oc(which: str, n_runs: int | None = None) -> dict:
    """The harness's own registered power check (cm_check_c.power_check / cm_check_d.power_check) run on the v2 config.
    The new bitstream has no calibration before L-07, so the committed 6698a72d calibration stands in; the same check is
    re-run by the harness on the new committed calibration and refuses to start if it is not met."""
    from vlsi.r3.host import cm_check_c, cm_check_d
    cfg = load_cm_v2(which)
    if n_runs:
        cfg["power_check"] = dict(cfg["power_check"], n_runs=n_runs)
    cal = json.loads((REPO / STAND_IN_CAL[which]).read_text(encoding="utf-8"))
    out = cm_check_c.power_check(cal, cfg) if which == "c" else cm_check_d.power_check(cal, cfg)
    p = out["correct"]["p_pass"] if which == "c" else out["p_correct_passes"]
    return {"which": which, "p_pass_correct": float(p), "p_pass_old_rule": float(out["old_rule"]["p_pass"]), "requirements": out["requirements"], "discriminable": out["discriminable"],
            "runnable": bool(out["met"]), "n_runs": cfg["power_check"]["n_runs"], "tier": "SW-SYNTHETIC",
            "calibration_source": "6698a72d stand-in (no calibration exists for the new bitstream before L-07)"}
