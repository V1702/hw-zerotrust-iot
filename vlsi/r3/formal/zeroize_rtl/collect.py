"""Collect run_zeroize.sh outputs into build/zeroize.json with the expected verdict per item."""
import json
import re
import sys
from pathlib import Path

B = Path(sys.argv[1])
EXPECT_SIM = {("pre", "strict"): "PASS", ("pre_mut", "strict"): "FAIL",
              ("pre", "relaxed"): "PASS", ("pre_mut_relaxed", "relaxed"): "FAIL",
              ("fix", "strict"): "PASS", ("fix", "relaxed"): "PASS",
              ("fix_mut", "relaxed"): "PASS", ("fix_mut_both", "relaxed"): "FAIL"}
EXPECT_PDR = {"pre": "PASS", "fix": "PASS", "fix_mut": "PASS"}

out = {"sim": [], "pdr": [], "cover": None}
times = {tuple(l.split()[:2]): l.split()[2:] for l in (B / "sim_times.txt").read_text().splitlines()}
for (v, p), want in EXPECT_SIM.items():
    f = B / f"res_{v}_{p}.json"
    r = json.loads(f.read_text()) if f.exists() else {"verdict": "ERROR (no result)"}
    rc, secs = times.get((v, p), ["?", "?"])
    r.update(tool="sim", expected=want, ok=r["verdict"] == want, make_rc=int(rc), secs=int(secs))
    out["sim"].append(r)
asserts = dict(l.split() for l in (B / "asserts_in_v.txt").read_text().splitlines())
for l in (B / "pdr_times.txt").read_text().splitlines():
    v, rc, secs = l.split()
    log = (B / f"pdr_{v}" / "prove.log").read_text()
    m = re.findall(r"DONE \((\w+), rc=(\d+)\)", log)
    got = m[-1][0] if m else "NO VERDICT"
    out["pdr"].append({"variant": v, "tool": "pdr (abc pdr, unbounded)", "verdict": got,
                       "expected": EXPECT_PDR[v], "ok": got == EXPECT_PDR[v] and int(asserts[v]) > 0,
                       "asserts_in_netlist": int(asserts[v]), "secs": int(secs), "depth": "unbounded"})
out["pdr_not_run"] = {v: "pdr gave no verdict in ~3h25m on 2026-10-20 (counterexample ~960 cycles "
                         "deep); not a FAIL, not a PASS; FAIL witness = the sim trace from reset"
                      for v in ("pre_mut", "pre_mut_relaxed")}
ct = B / "cover_time.txt"
if ct.exists():
    rc, secs, *cap = ct.read_text().split()
    cap = cap[0] if cap else "1800"
    log = (B / "cover" / "kzc" / "logfile.txt").read_text()
    reached = re.findall(r"Reached cover statement .*? in step (\d+)", log)
    # a capped run still records how deep it got
    checked = re.findall(r"Checking cover reachability in step (\d+)", log)
    out["cover"] = {"tool": f"bmc (smtbmc yices cover, depth 1000, cap {cap} s)", "rc": int(rc), "cap_s": int(cap),
                    "secs": int(secs), "reached_step": int(reached[0]) if reached else (int(checked[-1]) if checked else None),
                    "verdict": "REACHED" if reached else ("CAPPED" if rc == "124" else "UNREACHED")}
fix = next(r for r in out["sim"] if r["variant"] == "fix" and r["property"] == "strict")
out["alarm_reachability_witness"] = {
    "tier": "RTL-SIM", "tool": "sim from reset", "alarm_entry_step": fix["alarm_entry_step"],
    "assumes_checked": fix["assumes_checked"],
    "note": "witness for cover(state == ALARM) in the same model; FORMAL tier only if 'cover' REACHED"}
out["s_kdf_dwell_steps"] = sorted({r["s_kdf_dwell_steps"] for r in out["sim"] if "s_kdf_dwell_steps" in r})
out["pass"] = all(r["ok"] for r in out["sim"] + out["pdr"])
(B / "zeroize.json").write_text(json.dumps(out, indent=1))
print(json.dumps({"pass": out["pass"], "sim": [(r.get("variant"), r.get("property"), r["verdict"], r.get("violation_step")) for r in out["sim"]],
                  "pdr": [(r["variant"], r["verdict"], r["secs"]) for r in out["pdr"]], "cover": out["cover"]}, indent=1))
