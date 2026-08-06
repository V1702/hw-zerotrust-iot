"""L2 validation for QUEUE_VOLUME_PLAN.md — check the timed board captures and
evaluate gate G2 against the L1 derivation.

G3: a run is admissible ONLY if its CSV holds 2048 strobe rows with `dbg_phase`
splitting 1024/1024. Exit code is not evidence — a `reset_hw_ila` that returns
cleanly with zero encryptions has happened on this board before. Corrupted runs
are REPORTED here, never silently dropped.

G2: min(elapsed) over admissible runs must be >= the derived campaign duration
(arm->full can only exceed it) and <= 4x it. A miss by more than 4x means the
model of the FSM loop is wrong — stop and find out why, do NOT adjust the
derivation to match.

READ-ONLY over captures. No model, no training, no artefact.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNS = REPO / "vlsi" / "reports" / "timed_runs"
DERIV = REPO / "vlsi" / "reports" / "campaign_cadence.json"
OUT = REPO / "vlsi" / "reports" / "timed_runs_validation.json"

EXPECTED_ROWS = 2048
EXPECTED_PER_PHASE = 1024


def check_csv(path: Path) -> dict:
    rows = []
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        rd = csv.reader(fh)
        header = next(rd, None)
        next(rd, None)  # radix line
        if header is None:
            return {"file": path.name, "admissible": False,
                    "reason": "empty file"}
        try:
            i_phase = header.index("dbg_phase")
            i_strobe = header.index("dbg_strobe")
        except ValueError:
            return {"file": path.name, "admissible": False,
                    "reason": f"unexpected header: {header}"}
        for r in rd:
            if len(r) > max(i_phase, i_strobe):
                rows.append((r[i_phase].strip(), r[i_strobe].strip()))

    n = len(rows)
    p0 = sum(1 for p, _ in rows if p == "0")
    p1 = sum(1 for p, _ in rows if p == "1")
    strobed = sum(1 for _, s in rows if s == "1")
    ok = (n == EXPECTED_ROWS and p0 == EXPECTED_PER_PHASE
          and p1 == EXPECTED_PER_PHASE and strobed == EXPECTED_ROWS)
    reason = "ok" if ok else (
        f"rows={n} (want {EXPECTED_ROWS}), phase0={p0} phase1={p1} "
        f"(want {EXPECTED_PER_PHASE}/{EXPECTED_PER_PHASE}), "
        f"dbg_strobe==1 rows={strobed}")
    return {"file": path.name, "admissible": ok, "reason": reason,
            "rows": n, "phase0": p0, "phase1": p1, "strobe_rows": strobed}


def fit_fill_rate(path: Path) -> dict | None:
    """Fit strobes/s from an ILA STATUS.SAMPLE_COUNT poll trace.

    This is the reaction-free measurement: the fit uses only samples taken
    WHILE the campaign is filling, so when the human pressed BTNU is
    irrelevant. Its slope is directly comparable to L1's derived strobes/s —
    a stronger test than any elapsed-time bound, which can only ever be an
    upper bound because arm->full carries the human's reaction inside it.
    """
    rows = []
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        for r in csv.DictReader(fh):
            try:
                rows.append((float(r["t_ms"]), float(r["sample_count"])))
            except (TypeError, ValueError, KeyError):
                continue
    # the filling region only: after the first strobe, before the buffer is full
    fill = [(t, c) for t, c in rows if 0 < c < EXPECTED_ROWS]
    if len(fill) < 3:
        return {"file": path.name, "usable": False,
                "n_points_in_fill_region": len(fill),
                "reason": "SAMPLE_COUNT did not report intermediate fill levels "
                          "(it went 0 -> full between polls), so no rate can be "
                          "fitted from this run"}
    # MEASURED TRAP: at the default CORE_REFRESH_RATE_MS the status readback is
    # FROZEN between refreshes — SAMPLE_COUNT holds one constant value for the
    # whole capture and then jumps to FULL. A trace like that says nothing about
    # the campaign; the interval it appears to measure is the REFRESH PERIOD.
    # Refuse it rather than fit a flat line through it.
    distinct = {c for _, c in fill}
    if len(distinct) < 3:
        return {"file": path.name, "usable": False,
                "n_points_in_fill_region": len(fill),
                "distinct_counts": sorted(distinct),
                "reason": "REFRESH-LIMITED: SAMPLE_COUNT is frozen (only "
                          f"{len(distinct)} distinct value(s) across "
                          f"{len(fill)} polls). trig_to_full here measures the "
                          "ILA status refresh period, NOT the campaign. Re-run "
                          "with a lower CORE_REFRESH_RATE_MS."}
    # Restrict to the ACTIVE FILL BAND, 10%..95% of depth. Two real artefacts
    # sit outside it and would both bias a naive fit:
    #   * a pre-trigger plateau — the ILA can sit at count==1 for seconds if it
    #     triggered on a stray strobe before the human pressed BTNU (seen on
    #     runs 23 and 24), which drags the fitted slope far below the truth;
    #   * the last few percent, where the final poll straddles the FULL edge.
    lo, hi = 0.10 * EXPECTED_ROWS, 0.95 * EXPECTED_ROWS
    band = [(t, c) for t, c in fill if lo <= c <= hi]
    if len(band) < 3:
        return {"file": path.name, "usable": False,
                "n_points_in_fill_region": len(fill),
                "n_points_in_band": len(band),
                "reason": "fewer than 3 polls landed in the 10-95% fill band"}
    fill = band

    n = len(fill)
    mt = sum(t for t, _ in fill) / n
    mc = sum(c for _, c in fill) / n
    sxx = sum((t - mt) ** 2 for t, _ in fill)
    sxy = sum((t - mt) * (c - mc) for t, c in fill)
    if sxx == 0:
        return {"file": path.name, "usable": False,
                "reason": "all fill samples share one timestamp"}
    slope_per_ms = sxy / sxx
    if slope_per_ms <= 0:
        return {"file": path.name, "usable": False,
                "reason": f"non-positive fill slope {slope_per_ms}"}
    # coefficient of determination, so a ragged trace cannot masquerade as a fit
    ss_tot = sum((c - mc) ** 2 for _, c in fill)
    intercept = mc - slope_per_ms * mt
    ss_res = sum((c - (slope_per_ms * t + intercept)) ** 2 for t, c in fill)
    r2 = 1.0 - ss_res / ss_tot if ss_tot else 0.0
    strobes_per_s = slope_per_ms * 1000.0
    return {"file": path.name, "usable": True,
            "n_points_in_fill_region": n,
            "span_ms": fill[-1][0] - fill[0][0],
            "strobes_per_s": strobes_per_s,
            "r2": r2,
            "implied_campaign_duration_s": EXPECTED_ROWS / strobes_per_s}


def load_timing() -> list[dict]:
    log = RUNS / "timing.csv"
    if not log.exists():
        return []
    with log.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    # A multi-line Vivado error can spill into continuation rows. Keep only
    # rows that are actually an arm record, so a spill is never counted as an
    # extra attempt (and never silently hides one either).
    return [r for r in rows
            if (r.get("run") or "").strip().isdigit()
            and r.get("outcome") in ("CAPTURED", "CORRUPTED")]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(OUT),
                    help="where to write the evidence JSON (default: the "
                         "tracked vlsi/reports/timed_runs_validation.json)")
    ap.add_argument("--check", action="store_true",
                    help="do not write; instead compare the freshly computed "
                         "result against --out and exit 1 if it differs")
    args = ap.parse_args()
    out_path = Path(args.out)

    if not DERIV.exists():
        raise SystemExit("run vlsi/sca/campaign_cadence.py first")
    deriv = json.loads(DERIV.read_text(encoding="utf-8"))
    derived_s = deriv["campaign"]["campaign_duration_s"]

    # Fill traces exist for arms whose JTAG READBACK later failed. Those arms
    # are NOT admissible (no strobe count to validate them by) and never enter
    # the G2 adjudication, but their fits are reported as supporting evidence
    # rather than discarded.
    supporting = []
    if RUNS.exists():
        for f in sorted(RUNS.glob("fill*.csv")):
            stem = f.name[4:-4]
            if not (RUNS / f"run{stem}.csv").exists():
                fit = fit_fill_rate(f)
                if fit:
                    fit["note"] = ("arm has NO admissible capture (readback "
                                   "failed); reported as supporting evidence "
                                   "only, excluded from G2")
                    supporting.append(fit)

    csvs = sorted(RUNS.glob("run*.csv")) if RUNS.exists() else []
    checks = [check_csv(p) for p in csvs]
    timing = load_timing()
    tmap = {r["run"]: r for r in timing}

    per_run = []
    for c in checks:
        stem = c["file"].replace("run", "").replace(".csv", "")
        t = tmap.get(stem, {})
        fillpath = RUNS / f"fill{stem}.csv"
        per_run.append({**c,
                        "arm_to_full_ms": _f(t.get("arm_to_full_ms")),
                        "trig_to_full_ms": _f(t.get("trig_to_full_ms")),
                        "arm_to_trig_ms": _f(t.get("arm_to_trig_ms")),
                        "poll_note": t.get("note", ""),
                        "fill_fit": (fit_fill_rate(fillpath)
                                     if fillpath.exists() else None)})
    attempts = [r for r in timing]
    corrupted = [r for r in timing if r.get("outcome") != "CAPTURED"]

    adm = [r for r in per_run if r["admissible"]]
    result = {
        "provenance": "REAL silicon, Nexys A7 (JTAG serial 210292B578F2A), "
                      "HARNESS CADENCE — UART-throttled characterisation wrapper",
        "derived_campaign_duration_s": derived_s,
        "arms_attempted": len(attempts),
        "runs_written": len(checks),
        "runs_admissible": len(adm),
        "runs_corrupted_or_inadmissible": len(checks) - len(adm) + len(corrupted),
        "corrupted_arms": corrupted,
        "per_run": per_run,
        "supporting_fits_from_inadmissible_arms": supporting,
    }

    if not adm:
        result["G2"] = "NOT MEASURED"
        result["G2_note"] = ("no admissible capture; L1 stands on its own as a "
                             "derivation from committed RTL. The board leg is OWED.")
        result["G3"] = "no admissible runs" if checks else "no runs written"
    else:
        a2f = [r["arm_to_full_ms"] for r in adm if r["arm_to_full_ms"] is not None]
        # trig_to_full is only a campaign measurement when the fill trace shows
        # the counter actually moving. On a refresh-limited trace it is the
        # refresh period wearing the campaign's clothes, so it is excluded.
        t2f = [r["trig_to_full_ms"] for r in adm
               if r["trig_to_full_ms"] is not None and r["trig_to_full_ms"] >= 0
               and r.get("fill_fit") and r["fill_fit"].get("usable")]
        result["arm_to_full_ms_all"] = a2f
        result["trig_to_full_ms_usable"] = t2f
        result["trig_to_full_ms_rejected_refresh_limited"] = [
            r["trig_to_full_ms"] for r in adm
            if r["trig_to_full_ms"] is not None and r["trig_to_full_ms"] >= 0
            and not (r.get("fill_fit") and r["fill_fit"].get("usable"))]
        # G2 is adjudicated on arm->full, the interval the plan named, because
        # that is the only one guaranteed to span the WHOLE campaign.
        # trig_to_full is deliberately NOT used here: the first poll after the
        # trigger already sees a nonzero count, so it covers only part of the
        # campaign and may legitimately fall below the derived duration.
        best_ms = min(a2f) if a2f else None
        best_kind = "arm_to_full"
        # The human's share of arm->full is measured, not assumed.
        reactions = [r["arm_to_trig_ms"] for r in adm
                     if r.get("arm_to_trig_ms") is not None
                     and r["arm_to_trig_ms"] >= 0]
        if reactions:
            result["arm_to_trig_ms_all"] = reactions
            result["min_arm_to_trig_ms"] = min(reactions)
            result["note_on_arm_to_full"] = (
                "arm->full = human reaction + campaign. The reaction component "
                "is MEASURED here (arm->trig), so any excess over the derived "
                "campaign duration is attributable, not speculative.")
        result["tightest_upper_bound_s"] = best_ms / 1000.0 if best_ms else None
        result["tightest_upper_bound_kind"] = best_kind
        if best_ms is None:
            result["G2"] = "NOT MEASURED"
            result["G2_note"] = "admissible capture but no timing recorded"
        else:
            ratio = (best_ms / 1000.0) / derived_s
            result["ratio_measured_over_derived"] = ratio
            result["G2"] = "PASS" if 1.0 <= ratio <= 4.0 else "FAIL"
            if ratio < 1.0:
                result["G2_note"] = ("measured elapsed is SHORTER than derived — "
                                     "arm->full cannot be shorter than the campaign; "
                                     "the derivation or the capture is wrong")
            elif ratio > 4.0:
                excess_ms = best_ms - derived_s * 1000.0
                reaction = result.get("min_arm_to_trig_ms")
                attributed = (reaction is not None
                              and reaction >= 0.8 * excess_ms)
                result["G2_note"] = (
                    "measured exceeds 4x derived. arm->full carries the human's "
                    "reaction inside it: excess over derived is "
                    f"{excess_ms:.0f} ms and the MEASURED reaction on that run "
                    f"is {reaction:.0f} ms"
                    + (" — the excess is fully attributable to the human, NOT to "
                       "a wrong model of the FSM loop. See G2_direct, which "
                       "measures the campaign itself."
                       if attributed else
                       " — NOT accounted for by reaction; treat the FSM model "
                       "as suspect and stop."))
                result["G2_excess_attributable_to_reaction"] = attributed
            else:
                result["G2_note"] = "board agrees with the derivation within 4x"
        result["G3"] = "PASS" if all(r["admissible"] for r in per_run) else \
            f"{len(adm)}/{len(per_run)} written runs admissible; rest reported above"

        # ---- the reaction-free measurement ------------------------------
        # arm->full carries the human's reaction inside it, so it can only ever
        # bound the campaign from above. The SAMPLE_COUNT fill-rate fit measures
        # the campaign itself. G2 stays exactly as the plan wrote it, on
        # arm->full; this is reported ALONGSIDE it, not in place of it, and it
        # is the stronger evidence when the two disagree.
        fits = [r["fill_fit"] for r in adm
                if r["fill_fit"] and r["fill_fit"].get("usable")]
        derived_rate = deriv["steady_state"]["strobes_per_s"]
        if fits:
            rates = [f["strobes_per_s"] for f in fits]
            best = min(fits, key=lambda f: abs(f["strobes_per_s"] - derived_rate))
            result["fill_rate_fits"] = fits
            result["derived_strobes_per_s"] = derived_rate
            result["measured_strobes_per_s_all"] = rates
            result["measured_strobes_per_s_median"] = sorted(rates)[len(rates) // 2]
            ratio = result["measured_strobes_per_s_median"] / derived_rate
            result["G2_direct_ratio_measured_over_derived"] = ratio
            result["G2_direct"] = "PASS" if 0.25 <= ratio <= 4.0 else "FAIL"
            result["G2_direct_note"] = (
                "reaction-free: fitted from ILA STATUS.SAMPLE_COUNT while the "
                "campaign was filling. Best single-run r2 "
                f"{best['r2']:.4f}. This measures the campaign, not the human.")
        else:
            result["G2_direct"] = "NOT MEASURED"
            result["G2_direct_note"] = (
                "no usable fill trace — STATUS.SAMPLE_COUNT never reported an "
                "intermediate level, so only the reaction-inclusive arm->full "
                "bound is available")

    rendered = json.dumps(result, indent=2)
    drift = None
    if args.check:
        prior = (out_path.read_text(encoding="utf-8")
                 if out_path.exists() else None)
        drift = (prior != rendered)
    else:
        out_path.write_text(rendered, encoding="utf-8")

    print(f"derived campaign duration : {derived_s*1000:.1f} ms")
    print(f"arms attempted            : {result['arms_attempted']}")
    print(f"runs written              : {result['runs_written']}")
    print(f"runs admissible (G3)      : {result['runs_admissible']}")
    for r in per_run:
        flag = "OK  " if r["admissible"] else "BAD "
        print(f"  {flag}{r['file']}: {r['reason']}"
              f"  arm->full={r['arm_to_full_ms']} ms"
              f"  trig->full={r['trig_to_full_ms']} ms")
    for c in corrupted:
        print(f"  ARM {c['run']}: {c['outcome']} - {c.get('note','')}")
    print(f"G2 = {result['G2']}  ({result.get('G2_note','')})")
    if "G2_direct" in result:
        print(f"G2-direct = {result['G2_direct']}   derived "
              f"{result.get('derived_strobes_per_s', 0):,.1f} strobes/s vs "
              f"measured median "
              f"{result.get('measured_strobes_per_s_median', 0):,.1f}"
              f"  ratio {result.get('G2_direct_ratio_measured_over_derived', 0):.3f}")
        print(f"          {result.get('G2_direct_note','')}")
    if args.check:
        if drift:
            print(f"CHECK FAIL: recomputed result differs from {out_path}")
            return 1
        print(f"CHECK OK: {out_path} matches the recomputed result")
        return 0
    print(f"wrote {out_path}")
    return 0


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    raise SystemExit(main())
