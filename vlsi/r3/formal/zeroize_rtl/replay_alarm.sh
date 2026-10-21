#!/bin/bash
# ALARM reachability witness, two layers. Run inside ztiot-vlsi:v9-r3 from the repo root:
#   bash vlsi/r3/formal/zeroize_rtl/replay_alarm.sh
# a. RTL-SIM from reset on fix (test_kz.py, strict): prints the ALARM entry step, checks the
#    model's only assume (initial assume (!rst_n)), dumps every input on every step.
# b. Replays that input sequence in the formal model (replay_alarm.py; exact sby model script)
#    with Yosys sim evaluating every assume/assert/cover cell each cycle. Two controls prove the
#    checkers are live: rst_n=1 at step 0 must fail the assume; pre_mut must fail its assert.
# Tier: RTL-SIM witness replayed in the formal model, NOT a solver-found cover.
# Writes build/replay_alarm.json.
set -u
H=$(cd "$(dirname "$0")" && pwd); PKG=$H/../../../rtl; B=$H/build
rm -rf "$B"; python3 "$H/gen_variants.py" || exit 1
make -C "$H/sim" V=fix PROP=strict > "$B/simlog_fix_strict.txt" 2>&1 || exit 1
for v in fix pre_mut; do
  mkdir -p "$B/model_$v"
  # the same sv2v line run_zeroize.sh feeds the pdr proof
  sv2v --exclude=Assert -I "$PKG" -I "$B/$v" "$PKG/security_pkg.sv" "$B/$v/sha256_r3.sv" "$B/$v/hkdf_r3.sv" \
       "$B/$v/fsm_r3.sv" "$B/$v/kz_top.sv" > "$B/model_$v/kz.v" || exit 1
done
S=$B/res_fix_strict_stim.json
python3 "$H/replay_alarm.py" "$B/model_fix/kz.v" "$S" "$B/replay_fix" > /dev/null || exit 1
python3 "$H/replay_alarm.py" "$B/model_fix/kz.v" "$S" "$B/replay_fix_flipreset" --flip-reset > /dev/null || exit 1
python3 "$H/replay_alarm.py" "$B/model_pre_mut/kz.v" "$S" "$B/replay_pre_mut" > /dev/null || exit 1
python3 - "$B" <<'EOF'
import json, sys
from pathlib import Path
B = Path(sys.argv[1])
sim = json.loads((B / "res_fix_strict.json").read_text())
r = {k: json.loads((B / f"replay_{k}" / "replay.json").read_text()) for k in ("fix", "fix_flipreset", "pre_mut")}
f, c1, c2 = r["fix"], r["fix_flipreset"], r["pre_mut"]
checks = {
    "a_rtl_sim_pass_and_alarm": sim["verdict"] == "PASS" and sim["alarm_entry_step"] is not None,
    "a_stimulus_satisfies_initial_assume": all(sim["assumes_checked"].values()),
    "b_alarm_reached_same_step": f["alarm_reached_at_step"] == sim["alarm_entry_step"],
    "b_model_has_exactly_the_one_initial_assume": f["initial_assume_structure_ok"],
    "b_stimulus_satisfies_initial_assume": not f["stimulus_initial_assume_violations"],
    "b_no_assume_cell_failure": not f["assume_failures"],
    "b_no_assert_cell_failure": not f["assert_failures"],
    "b_no_x_after_reset": not f["x_signals_after_reset"],
    "b_state_matches_rtl_sim_every_step": f["state_mismatch_vs_rtl_sim"] == 0,
    "control_flipped_reset_detected": bool(c1["stimulus_initial_assume_violations"]),
    "control_pre_mut_fails_assert": bool(c2["assert_failures"]),
}
out = {"tier": "RTL-SIM witness replayed in the formal model (NOT a solver-found cover)",
       "pass": all(checks.values()), "checks": checks, "alarm_step": f["alarm_reached_at_step"],
       "rtl_sim": sim, "replay": r,
       "assumes_in_model": "kz_top: initial assume (!rst_n), the ONLY assume. Yosys 0.33 sim never "
                           "fires an initial assume ($initstate not driven), so it is checked as: the model "
                           "contains exactly that one $assume/$initstate pair, and the stimulus has rst_n=0 "
                           "at step 0 (test_kz.py and the replay VCD). Not a check by the assume cell.",
       "limits": ["shows the sv2v netlist replayed in Yosys agrees with the cocotb sim from reset; "
                  "it is not the solver reaching ALARM", "pre_mut replays fix's stimulus and exercises "
                  "only the hkdf body assert; the kz_top !kdf_pending assert has no negative control"]}
(B / "replay_alarm.json").write_text(json.dumps(out, indent=1))
print(json.dumps({"pass": out["pass"], "alarm_step": out["alarm_step"], "checks": checks}, indent=1))
EOF
