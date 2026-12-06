"""EXPLORATORY - not a gate, not pre-registered. C-14 (#35): the cumulative verdict budget (R4 verdict oracle).

    python -m vlsi.r4.host.verdict_oracle [--dry DIR]

The R3 detector's 1-bit verdicts are BOUNDED declassified cut points (docs/r3_secret_inventory.md, user ruling
2026-10-28); nothing bounds how many an attacker collects. This module is:

* the REFERENCE of the budget (BudgetRules / BudgetCounter): the model the future RTL is compared against, with one
  mutation switch per requirement of docs/r4_verdict_oracle_spec.md (VO-1 .. VO-7);
* a device double (Device): r3_ref.DetectorRef (bit-exact to detector_r3.sv) + the fsm_r3 transitions that matter
  + the r3_core output gate + the budget;
* attackers that see only public outputs, host policies, the benign rate analytics and the strategy-free bound.

Tier of every number: SW-SYNTHETIC. Parameters come from the MEASURED-HW calibration CAL_PATH. Nothing here is
PASS / FAIL; the mutation controls record whether each mutant is distinguished.
"""
from __future__ import annotations

import functools
import json
import math
import platform
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import scipy
from scipy.special import gammaln, logsumexp
from scipy.stats import norm, poisson

from vlsi.r3.host import cm_model, r3_ref

REPO = Path(__file__).resolve().parents[3]
CAL_PATH = "vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be.json"   # MEASURED-HW, prod 6698a72d, 2026-10-28
EVENTS = ("por", "clear", "trusted", "calib", "mode")


# --------------------------------------------------------------------------- budget reference
@dataclass(frozen=True)
class BudgetRules:
    """VO-1 .. VO-7. Defaults are the spec; each other field value is one mutant (MUTANTS) or the comparator."""
    k: int                                   # hits allowed; the (k+1)-th trips (VO-3)
    count_op_det: bool = True                # VO-1: a judged per-op CM hit counts
    count_holds: bool = False                # VO-2: an unjudged hold never counts
    trip_extra: int = 0                      # VO-3: 1 = off-by-one mutant (trips on the (k+2)-th)
    raises_alarm: bool = True                # VO-4: the trip enters ALARM
    reset_on: frozenset = frozenset()        # VO-5: extra reset events (mutants); por / clear always reset
    width: int | None = None                 # VO-6: None = bit_length(k+1), saturating; an int = that width, wrapping
    public: bool = False                     # VO-7: the count is not on the public bus
    drain_every: int = 0                     # comparator only: leaky bucket, -1 every drain_every ops

    def __post_init__(self):
        if self.k < 0:
            raise ValueError("k must be >= 0")
        if not set(self.reset_on) <= {"trusted", "calib", "mode"}:
            raise ValueError(f"reset_on: {set(self.reset_on)}")


#: one mutant per rule: the BudgetRules overrides that break exactly that rule
MUTANTS: dict[str, dict] = {
    "VO-1_op_det_not_counted": {"count_op_det": False},
    "VO-2_holds_counted": {"count_holds": True},
    "VO-3_off_by_one_trip": {"trip_extra": 1},
    "VO-4_trip_without_alarm": {"raises_alarm": False},
    "VO-5_reset_on_trusted": {"reset_on": frozenset({"trusted"})},
    "VO-5_reset_on_calib": {"reset_on": frozenset({"calib"})},
    "VO-5_reset_on_mode_switch": {"reset_on": frozenset({"mode"})},
    "VO-6_narrow_wrapping_counter": {"width": -1},     # -1 = bit_length(k): the width one bit too narrow
    "VO-7_count_on_public_bus": {"public": True},
}


class BudgetCounter:
    """The budget register. One judgement() per detector judgement, event() per reset-relevant event, tick() per op."""

    def __init__(self, rules: BudgetRules):
        self.rules = rules
        self.wrap = rules.width is not None
        self.width = (rules.k.bit_length() if rules.width == -1 else rules.width) if self.wrap \
            else (rules.k + 1).bit_length()
        self.width = max(self.width, 1)
        self.top = (1 << self.width) - 1
        self.count, self.tripped, self._ops = 0, False, 0

    def judgement(self, op_det: bool, r1: bool, hold: bool) -> bool:
        """Count this judgement; True only in the judgement that trips (the trip is reported once)."""
        r = self.rules
        if not ((op_det and r.count_op_det) or r1 or (hold and r.count_holds)):
            return False
        self.count = (self.count + 1) & self.top if self.wrap else min(self.count + 1, self.top)
        if r.raises_alarm and not self.tripped and self.count >= r.k + 1 + r.trip_extra:
            self.tripped = True
            return True
        return False

    def event(self, kind: str) -> None:
        if kind not in EVENTS:
            raise ValueError(f"unknown event {kind!r}")
        if kind in ("por", "clear") or kind in self.rules.reset_on:
            self.count, self.tripped, self._ops = 0, False, 0

    def tick(self) -> None:
        if self.rules.drain_every:
            self._ops += 1
            if self._ops % self.rules.drain_every == 0 and self.count:
                self.count -= 1


# --------------------------------------------------------------------------- device double
@functools.lru_cache(maxsize=1)
def _cal_fit() -> dict:
    """The calibration's `fit` section (the file holds every raw window, ~30 MB: parse it once). Read-only."""
    return json.loads((REPO / CAL_PATH).read_text(encoding="utf-8"))["fit"]


def calib_6698() -> r3_ref.Calib:
    """The registered calibration of prod 6698a72d (fit.calib)."""
    return r3_ref.Calib.from_json(_cal_fit()["calib"])


def sd_off_measured() -> float:
    """Sample SD of the benign CM-off B0 in that calibration (2.23 counts)."""
    return float(_cal_fit()["sample_sd"])


class Device:
    """fsm_r3 + r3_core output gate + detector_r3 (r3_ref.DetectorRef) + the budget, one call per data op.

    States modelled: TRUSTED (CM off), DEGRADED (CM on, the one open CM state), ALARM (zeroized: no data op runs).
    Calibration is loaded; `con_loaded` False models a CALIB without c_on (every CM op is a hold).
    Benign B0: CM off round(median + N(0, sd_off)); CM on round(c_on + N(0, sd_on_scale * sqrt(v(T)))), v(T) the
    detector's own A-R3-3b variance model, T the dummy total of a uniform lfsr seed through the RTL schedule.
    `rules` None = the R3 RTL as built (no budget).
    """

    def __init__(self, cal: r3_ref.Calib, rules: BudgetRules | None, seed: int, sd_off: float | None = None,
                 sd_on_scale: float = 1.0, start: str = "TRUSTED", con_loaded: bool = True):
        if start not in ("TRUSTED", "DEGRADED"):
            raise ValueError(f"start state {start!r}")
        self.cal = cal if con_loaded else replace(cal, con_q=0)
        self.det = r3_ref.DetectorRef(self.cal)
        self.budget = BudgetCounter(rules) if rules is not None else None
        self.rng = np.random.default_rng(seed)
        self.sd_off = sd_off_measured() if sd_off is None else sd_off
        self.sd_on_scale = sd_on_scale
        self.state, self.cause = start, None
        self.ct_suppressed = self.margin_cnt = self.alarm_cnt = self.clears = 0

    def _b0(self, cm: bool) -> tuple[int, int]:
        if not cm:
            return round(self.cal.median + self.rng.normal(0.0, 1.0) * self.sd_off), 0
        t = sum(cm_model.schedule(int(self.rng.integers(1 << 18))))
        v = self.det.sr2 + ((self.det.em[t] * self.det.se2) >> 8)              # Q8.8 counts^2
        c_on = self.cal.con_q / 256
        return round(c_on + self.rng.normal(0.0, 1.0) * self.sd_on_scale * (v / 256) ** 0.5), t

    def op(self, offset: int = 0) -> dict:
        """One data op with `offset` counts injected into B0. Returns only what a public observer can tell, plus
        the counts the simulation scores (`obs_hit` = a positive verdict visible on a public output)."""
        if self.state == "ALARM":                                               # zero_aes: no data op runs
            return {"ran": False, "cm": True, "t": 0, "released": False, "suppressed": False, "alarm": False,
                    "margin_rise": False, "obs_hit": False, "budget_public": None}
        cm = self.state == "DEGRADED"
        b0, t = self._b0(cm)
        b = self.budget
        if b is not None and cm != self.det.win_cm:
            b.event("mode")                                                     # the window is cleared (A-R3-4 e)
        e = self.det.op(b0 + int(offset), cm, t)
        con_ok = self.cal.con_q != 0
        op_det = cm and con_ok and e["op_hit"]
        hold = cm and not con_ok
        before = b.count if b is not None else 0
        trip = b.judgement(op_det=op_det, r1=e["ev_r1"], hold=hold) if b is not None else False
        if b is not None:
            b.tick()
        alarm = e["both"] or trip
        out_open = self.state == "TRUSTED" or (self.state == "DEGRADED" and con_ok)
        released = out_open and not alarm and not e["op_hit"]
        public = b.count if (b is not None and b.rules.public) else None
        margin_rise = bool(e["ev_mq"])
        obs = (out_open and e["op_hit"] and not alarm) or margin_rise or (public is not None and public != before)
        if not released:
            self.ct_suppressed += 1
        if margin_rise:
            self.margin_cnt += 1
        if alarm:
            self.state, self.cause = "ALARM", ("both" if e["both"] else "budget")
            self.alarm_cnt += 1
        elif self.state == "TRUSTED" and e["margin_q"]:
            self.state = "DEGRADED"
        return {"ran": True, "cm": cm, "t": t, "released": released, "suppressed": not released, "alarm": alarm,
                "margin_rise": margin_rise, "obs_hit": bool(obs), "budget_public": public}

    # host side (authenticated control frames)
    def verdict_trusted(self) -> bool:
        if self.state == "ALARM":
            return False                                                        # refused in ALARM
        if self.state != "TRUSTED":
            self.state = "TRUSTED"
            self.det.clear()                                                    # clear_hist on TRUSTED entry
            if self.budget is not None:
                self.budget.event("trusted")
        return True

    def recalibrate(self) -> None:
        """A CALIB load with the same values: the detector history and margin latch are cleared."""
        self.det.clear()
        if self.budget is not None:
            self.budget.event("calib")

    def clear(self) -> bool:
        """Authenticated CLEAR: ALARM -> PUF_READ -> KDF (same keys) -> DEGRADED. Refused outside ALARM."""
        if self.state != "ALARM":
            return False
        self.state, self.cause = "DEGRADED", None
        self.det.clear()
        self.clears += 1
        if self.budget is not None:
            self.budget.event("clear")
        return True


# --------------------------------------------------------------------------- attackers and host policies
A_OFF = 40          # counts: > 3 x thr 12, every injected CM-off op is a sure rung-1 hit
PACE_OFF = 6        # one injection per 6 CM-off ops: <= 3 (n - 1) in any 16 (W) -> margin, never both rungs
BLOCK = r3_ref.N_BLK
SIGN_A = 45         # counts: above the per-op threshold for most T, the pair's sum is 0
ATTACKERS = ("benign", "constant", "evader", "staircase", "sign_cancel", "budget_aware")
HOSTS = ("none", "retrust", "recal", "autoclear")


class _Attacker:
    """Sees only public outputs: whether the ciphertext left, ALARM, margin_cnt rises, the CM flag (public dummy
    total) and, under the VO-7 mutant, the budget count."""

    def __init__(self, kind: str, k_known: int | None):
        self.kind, self.k_known = kind, k_known
        self.cm_i, self.a, self.a_hit_min, self.seen = 0, 8, None, 0

    def offset(self, cm: bool, i: int) -> int:
        k = self.kind
        if k == "benign":
            return 0
        if k == "constant":
            return A_OFF if i % PACE_OFF == 0 else 0
        if self.k_known is not None and self.seen >= self.k_known:
            return 0                                                     # budget-aware: stop at the known K
        if not cm:
            self.cm_i = 0
            return 0 if k == "staircase" else (A_OFF if i % PACE_OFF == 0 else 0)
        j, self.cm_i = self.cm_i, self.cm_i + 1
        if k == "sign_cancel":
            return SIGN_A if j % BLOCK == 0 else -SIGN_A if j % BLOCK == 1 else 0
        return self.a if j % BLOCK == 0 else 0                           # one injected op in every 11

    def observe(self, o: dict, injected: int) -> None:
        self.seen += o["obs_hit"]
        if not injected or not o["cm"] or self.kind in ("sign_cancel", "constant"):
            return
        if o["suppressed"]:                       # a per-op hit: keep this amplitude, remember the lowest that hit
            self.a_hit_min = self.a if self.a_hit_min is None else min(self.a_hit_min, self.a)
        else:                                     # released: step up, never past 2x the lowest hit (block safety)
            cap = 2 * self.a_hit_min if self.a_hit_min is not None else 4096
            self.a = min(self.a + 4, cap)


def run(dev: Device, attacker: str, host: str, horizon: int, host_every: int = 1100, max_clears: int = 3,
        k_known: int | None = None) -> dict:
    """Drive `dev` for `horizon` op slots. Scores the positive verdicts the attacker could observe before the run
    ends (ALARM with no CLEAR, or the horizon)."""
    if attacker not in ATTACKERS or host not in HOSTS:
        raise ValueError(f"attacker {attacker!r} / host {host!r}")
    att = _Attacker(attacker, k_known if attacker == "budget_aware" else None)
    if attacker == "budget_aware" and k_known is None:
        raise ValueError("budget_aware needs k_known")
    hits = ops = 0
    alarm_op = cause = degraded_op = None
    for i in range(horizon):
        if dev.state == "ALARM":
            if host == "autoclear" and dev.clears < max_clears:
                dev.clear()
            else:
                break
        cm = dev.state == "DEGRADED"
        off = att.offset(cm, i)
        o = dev.op(off)
        ops += 1
        att.observe(o, off)
        hits += o["obs_hit"]
        if o["alarm"] and alarm_op is None:
            alarm_op, cause = i, dev.cause
        if degraded_op is None and dev.state == "DEGRADED":
            degraded_op = i
        if (i + 1) % host_every == 0:
            if host == "retrust":
                dev.verdict_trusted()
            elif host == "recal":
                dev.recalibrate()
    return {"observed_hits": int(hits), "ops": ops, "alarm_op": alarm_op, "cause": cause,
            "entered_degraded_op": degraded_op, "clears": dev.clears, "alarms": dev.alarm_cnt,
            "budget_count": dev.budget.count if dev.budget is not None else None}


# --------------------------------------------------------------------------- scenarios and mutation controls
#: named scenarios: attacker, host policy, start state, host period, c_on loaded
SCENARIOS: dict[str, dict] = {
    "staircase": {"attacker": "staircase", "host": "none", "start": "DEGRADED"},
    "sign_cancel": {"attacker": "sign_cancel", "host": "none", "start": "DEGRADED"},
    "retrust": {"attacker": "evader", "host": "retrust", "start": "TRUSTED", "host_every": 330},
    "recal": {"attacker": "staircase", "host": "recal", "start": "DEGRADED", "host_every": 330},
    "autoclear": {"attacker": "staircase", "host": "autoclear", "start": "DEGRADED"},
    "hold_benign": {"attacker": "benign", "host": "none", "start": "DEGRADED", "con_loaded": False},
}

#: the scenario that must expose each mutant
SCENARIO_FOR: dict[str, str] = {
    "VO-1_op_det_not_counted": "staircase",
    "VO-2_holds_counted": "hold_benign",
    "VO-3_off_by_one_trip": "staircase",
    "VO-4_trip_without_alarm": "staircase",
    "VO-5_reset_on_trusted": "retrust",
    "VO-5_reset_on_calib": "recal",
    "VO-5_reset_on_mode_switch": "retrust",
    "VO-6_narrow_wrapping_counter": "staircase",
    "VO-7_count_on_public_bus": "retrust",
}

CRITERION = {
    "VO-2_holds_counted": "spec: no ALARM on benign holds; mutant: a benign ALARM",
    "VO-7_count_on_public_bus": "spec: observed hits <= K; mutant: more observed hits than the spec on the same seed",
}
DEFAULT_CRITERION = "spec: observed hits <= K before ALARM; mutant: observed hits > K"


def scenario_run(name: str, rules: BudgetRules | None, seed: int, horizon: int) -> dict:
    s = dict(SCENARIOS[name])
    dev = Device(calib_6698(), rules, seed=seed, start=s.pop("start"), con_loaded=s.pop("con_loaded", True))
    return run(dev, s.pop("attacker"), s.pop("host"), horizon, **s)


def mutation_row(mutant: str, k: int, seeds: tuple, horizon: int, mutant_rules: dict | None = None) -> dict:
    """Run the spec and one mutant on the mutant's scenario, same seeds. `mutant_rules` overrides MUTANTS (a control
    that scores the spec against itself must come out not distinguished)."""
    sc = SCENARIO_FOR[mutant]
    spec, mut = BudgetRules(k=k), BudgetRules(k=k, **(MUTANTS[mutant] if mutant_rules is None else mutant_rules))
    per = []
    for sd in seeds:
        s, m = scenario_run(sc, spec, sd, horizon), scenario_run(sc, mut, sd, horizon)
        if mutant == "VO-2_holds_counted":
            holds, dist = s["alarm_op"] is None, m["alarm_op"] is not None
        elif mutant == "VO-7_count_on_public_bus":
            holds, dist = s["observed_hits"] <= k, m["observed_hits"] > s["observed_hits"]
        else:
            holds, dist = s["observed_hits"] <= k, m["observed_hits"] > k
        per.append({"seed": sd, "spec": s, "mutant": m, "spec_holds": holds, "distinguished": dist})
    return {"mutant": mutant, "scenario": sc, "k": k, "criterion": CRITERION.get(mutant, DEFAULT_CRITERION),
            "spec_holds": all(p["spec_holds"] for p in per), "distinguished": all(p["distinguished"] for p in per),
            "per_seed": per}


# --------------------------------------------------------------------------- benign analytics, the strategy-free bound
BENIGN_ALPHA = 0.05                # [call] P(benign budget ALARM within one epoch) the K table is sized for
EPOCH_DAYS = (1, 7, 30)            # [call] authorised-reset intervals tabled (boot or CLEAR)
K_TABLE = (63, 255, 4095)          # [call] example budgets for the time-to-benign-trip table


def ops_per_24h() -> float:
    return float(json.loads((REPO / "config" / "r3_detector_rule.json").read_text(encoding="utf-8"))
                 ["requirement"]["ops_per_24h"])


# A counted judgement is op_det only, ev_r1 only, or both (VO-1 counts it once); the three leave different public traces
# (a suppressed ciphertext now, a window push seen later through margin_q / ALARM), so a counted position is 3-ary.
COUNTED_OUTCOMES = 3


def transcript_bits(k: int, n: float, a: int = 1) -> float:
    """log2 sum_{j<=k} C(n, j) a^j: every distinct transcript of n ops with at most k non-quiet positions, each of
    which takes one of `a` values."""
    if n <= 0:
        return 0.0
    if k >= n:
        return float(n * math.log2(1 + a))
    # for k <= n/3 each term is a (n - j + 1) / j >= 2 times the one before, so the 2000 largest (last) terms leave out
    # < 2^-2000 of the sum; below that every term is summed
    lo = max(0, int(k) - 1999) if 3 * k <= n else 0
    j = np.arange(lo, int(k) + 1, dtype=float)
    ln = gammaln(n + 1) - gammaln(j + 1) - gammaln(n - j + 1) + j * math.log(a)
    return float(logsumexp(ln) / math.log(2))


def budget_bits(k: int, n: float) -> float:
    """The strategy-free bound for budget K over an epoch of n ops: K counted judgements, then the tripping one (seen
    as ALARM, which ends the epoch), so at most K + 1 counted positions, each one of COUNTED_OUTCOMES values. Whatever
    the attacker does, the verdict bits of one epoch carry no more than this (an upper bound on transcript entropy,
    not on key information)."""
    return transcript_bits(k + 1, n, a=COUNTED_OUTCOMES)


def k_needed(lam: float, alpha: float) -> int:
    """Smallest K with P(Poisson(lam) > K) <= alpha: benign hits in one epoch trip the budget with prob <= alpha."""
    if not 0 < alpha < 1:
        raise ValueError("alpha in (0, 1)")
    if lam <= 0:
        return 0
    k = int(poisson.isf(alpha, lam))
    while k > 0 and poisson.sf(k - 1, lam) <= alpha:
        k -= 1
    while poisson.sf(k, lam) > alpha:
        k += 1
    return k


def p_cm_off(sd: float, thr: int) -> float:
    """P(|round(X)| > thr), X ~ N(0, sd): an integer deviation beyond thr needs |X| >= thr + 0.5."""
    return 0.0 if sd <= 0 else float(2 * norm.sf((thr + 0.5) / sd))


def p_cm_per_op(cal: r3_ref.Calib, scale: float = 1.0) -> float:
    """CM per-op gate (and, identically, the block test): d^2 var_off > thr^2 v  <=>  |d| / sd(d) > thr / sd_off,
    with sd(d)^2 = scale^2 v / 256 counts^2 and sd_off^2 = var_off / 256. Independent of T by construction."""
    var_off = cal.sr2_q + 2 * cal.se2_q
    return float(2 * norm.sf(cal.k1 * cal.mad / (scale * math.sqrt(var_off / 256))))


#: inflated noise for the cross-check: hits frequent enough to count, rung 2 / margin still improbable over 2e5 ops
#: (CM off: p 3.6e-4, three margin windows in a row ~2e-3 per run; CM: per-op p 2.4e-3, a benign rung 2 ~1e-3)
CROSS_SCALE = {"off": 3.5, "cm": 1.8}


def benign_crosscheck(mode: str, scale: float, n_ops: int, seed: int) -> dict:
    """Counted benign hits of the device double vs the analytic rate, at an inflated noise scale (rates near 1e-8
    cannot be simulated). mode 'off': CM-off rung-1 at sd = scale; 'cm': DEGRADED, per-op + block at scale x model."""
    cal = calib_6698()
    big = BudgetRules(k=(1 << 40))
    if mode == "off":
        dev = Device(cal, big, seed=seed, sd_off=scale, start="TRUSTED")
        exp = n_ops * p_cm_off(scale, cal.k1 * cal.mad)
    elif mode == "cm":
        dev = Device(cal, big, seed=seed, sd_on_scale=scale, start="DEGRADED")
        p = p_cm_per_op(cal, scale)
        exp = n_ops * (p + p / BLOCK)
    else:
        raise ValueError(mode)
    for _ in range(n_ops):
        dev.op(0)
        if dev.state != ("TRUSTED" if mode == "off" else "DEGRADED"):
            raise RuntimeError(f"benign cross-check left its state: {dev.state}")
    obs = dev.budget.count
    return {"mode": mode, "scale": scale, "n_ops": n_ops, "seed": seed, "expected": exp, "observed": obs,
            "z": (obs - exp) / math.sqrt(exp) if exp > 0 else 0.0,
            "note": "Poisson z; the analytic rate ignores the rounding of B0 in CM mode and the c_on fraction"}


def benign_table() -> dict:
    """Benign counted hits per 24 h for each per-op rate source, the K that a reset interval needs, and what that K
    lets the verdict channel carry (transcript bound over the epoch)."""
    fit = _cal_fit()
    cal, n_day = calib_6698(), ops_per_24h()
    thr = cal.k1 * cal.mad
    src = {
        "cm_off_gaussian_sample_sd": p_cm_off(fit["sample_sd"], thr),
        "cm_off_gaussian_sigma_hat": p_cm_off(fit["sigma_hat"], thr),
        "cm_off_worst_boot_cp95_upper": float(fit["threshold_table"][0]["p_worst_ub95"]),
        "cm_on_gaussian_model": p_cm_per_op(cal) * (1 + 1 / BLOCK),
    }
    rows, trip = [], []
    for name, p in src.items():
        lam_day = p * n_day
        for e in EPOCH_DAYS:
            k = k_needed(lam_day * e, BENIGN_ALPHA)
            rows.append({"p_source": name, "p_per_op": p, "epoch_days": e, "benign_hits_expected": lam_day * e,
                         "k_needed": k, "transcript_bits_at_k": budget_bits(k, n_day * e)})
        for k in K_TABLE:
            trip.append({"p_source": name, "k": k, "benign_hits_per_24h": lam_day,
                         "mean_days_to_benign_trip": (k + 1) / lam_day if lam_day > 0 else None,
                         "transcript_bits_per_day_epoch": budget_bits(k, n_day)})
    return {"ops_per_24h": n_day, "alpha_per_epoch": BENIGN_ALPHA, "p_sources": src, "k_needed": rows,
            "time_to_benign_trip": trip,
            "note": "Gaussian tails at 4-5.5 sd are model extrapolations; the CP bound is the registered worst-boot "
                    "95% upper bound (0 events in 2.1M ops). CM-on assumes the centred Gaussian model; on the board the CM-on "
                    "workload mean sat above c_on (check C 2026-10-28, model-based estimate ~+4.4 counts/op; Phase A "
                    "uncalibrated capture +2.37; current_state.md 2026-10-31), so the real CM-on rate is likely "
                    "higher than this row."}


# --------------------------------------------------------------------------- result
SIZES = {"seeds": (101, 102, 103, 104, 105), "horizon": 60_000, "cross_ops": 200_000}
K_SPEC = 63                         # [call] the K the evader / mutation runs use; the benign table sizes real K
K_SWEEP = (15, 63, 255)
LEAKY_DRAIN = 10                    # comparator: drains faster than the evader's 1 hit per 11 ops
TIER = ("SW-SYNTHETIC: software device double (r3_ref.DetectorRef, bit-exact to detector_r3.sv) and synthetic "
        "attackers; parameters from MEASURED-HW calibration " + CAL_PATH + ". No board, no RTL simulation.")
LIMITS = [
    ("the attacker's injection is an additive B0 offset it controls exactly; real co-tenant coupling is noisy and "
     "one-signed unless it holds a load during calibration (sign_cancel assumes it does)"),
    ("the attackers know the op index and the public dummy total; block alignment is not needed (one injection per "
     "11 ops lands once in every 11-op block)"),
    ("benign B0 is i.i.d. Gaussian at the measured scale: the measured lag-1 dependence (~0.27) and boot-to-boot "
     "median wander are not modelled; the CM-on centre is assumed right (the board's CM-on workload mean sat above c_on: "
     "~+4.4 model-based in check C, +2.37 in Phase A)"),
    ("states modelled: TRUSTED, DEGRADED, ALARM; QUARANTINED (releases nothing), UNCAL, the KDF window and the "
     "timing of the CALIB multiply are not"),
    ("observed hit bits count the verdicts visible on public outputs; side channels outside the register map "
     "(timing of the ack, power) are out of model"),
    ("the transcript bound counts transcript entropy, an upper bound on what the verdicts say about the key; it is "
     "not a measured leakage"),
]


def _git(*a: str) -> str:
    from vlsi.r3.host import validate_stamps
    return validate_stamps._git(*a)


def _dirty() -> list[str]:
    out = _git("status", "--porcelain", "--", "vlsi/r4/", "vlsi/r3/host/r3_ref.py", "vlsi/r3/host/cm_model.py",
               "config/r3_detector_rule.json", CAL_PATH)
    return [ln for ln in out.splitlines() if ln.strip()]


def _summary(runs: list[dict]) -> dict:
    h = [r["observed_hits"] for r in runs]
    return {"min_observed_hits": min(h), "max_observed_hits": max(h),
            "alarmed": sum(r["alarm_op"] is not None for r in runs), "n": len(runs),
            "causes": sorted({str(r["cause"]) for r in runs}), "per_seed": runs}


def build_result(seeds: tuple, horizon: int, cross_ops: int) -> dict:
    cal_bytes = (REPO / CAL_PATH).read_bytes()
    import hashlib
    oracles = {"rtl_as_built_no_budget": None, f"spec_cumulative_k{K_SPEC}": BudgetRules(k=K_SPEC),
               f"comparator_leaky_k{K_SPEC}_drain{LEAKY_DRAIN}": BudgetRules(k=K_SPEC, drain_every=LEAKY_DRAIN)}
    evader = {sc: {name: _summary([scenario_run(sc, r, sd, horizon) for sd in seeds]) for name, r in oracles.items()}
              for sc in SCENARIOS}
    sweep = []
    for k in K_SWEEP:
        runs = [scenario_run("staircase", BudgetRules(k=k), sd, horizon) for sd in seeds]
        sweep.append({"k": k, "max_observed_hits": max(r["observed_hits"] for r in runs),
                      "all_alarmed_by_budget": all(r["cause"] == "budget" for r in runs),
                      "ops_to_alarm": [r["alarm_op"] for r in runs]})
    return {
        "check": "c14_verdict_oracle", "issue": "#35 (C-14)",
        "label": "EXPLORATORY - not a gate, not pre-registered; no PASS/FAIL on the design",
        "tier": TIER, "git_sha": _git("rev-parse", "HEAD"), "batch_nonce": None,
        "calibration": {"path": CAL_PATH, "sha256": hashlib.sha256(cal_bytes).hexdigest(),
                        "calib": calib_6698().__dict__, "sd_off": sd_off_measured()},
        "sizes": {"seeds": list(seeds), "horizon_ops": horizon, "crosscheck_ops": cross_ops},
        "scenarios": SCENARIOS, "attacker_constants": {"A_OFF": A_OFF, "PACE_OFF": PACE_OFF, "SIGN_A": SIGN_A,
                                                       "block_ops": BLOCK},
        "evader": evader,
        "k_sweep": sweep,
        "mutation_controls": [mutation_row(m, K_SPEC, seeds, horizon) for m in sorted(MUTANTS)],
        "benign": benign_table(),
        "benign_crosscheck": [benign_crosscheck(m, sc, cross_ops, seeds[0]) for m, sc in CROSS_SCALE.items()],
        "limits": LIMITS,
        "toolchain": {"python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__},
    }


def main(argv: list[str]) -> int:
    import argparse
    import secrets
    from datetime import UTC, datetime
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry", metavar="DIR", help="trial run into DIR: no clean-tree check, not a result")
    a = ap.parse_args(argv)
    if not a.dry and _dirty():
        raise SystemExit("uncommitted analysis code or inputs: commit them first")
    res = build_result(**SIZES)
    res["batch_nonce"] = secrets.token_hex(16)
    now = datetime.now(UTC)
    res["created_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    out = Path(a.dry) if a.dry else REPO / "results" / "c14"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{res['git_sha'][:7]}_{now.strftime('%Y%m%dT%H%M%SZ')}_verdict_oracle.json"
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        json.dump(res, fh, indent=1, sort_keys=False, default=str)
        fh.write("\n")
    print(path)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
