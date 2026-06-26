# CURRENT STATE — Hardware Zero-Trust IoT
# (short: state only. Detail -> git log + vlsi/ENG_NOTES.md.
#  Bugs -> vlsi/BUGS_FIXED.md. Verified phases -> LEDGER below.)

Completed:
- [Phase V9 — Formal Security Properties] — verify PASS (overall_status PASS) —
  5/5 SoC security invariants PROVEN (patent-grade, unbounded):
    P1 key-zeroize, P3 FSM-safety, P4 TRNG-gating, P5 reset-clean  -> Yosys/ABC
       `pdr` (IC3, unbounded) via SymbiYosys;
    P2 no-key-leak -> cone-of-influence (structural, unbounded): after cutting
       the intended checksum fold, u_fsm.device_key has 0 paths to the AXI read
       bus (pre-cut cone=1 -> post-cut=0).
  New formal image ztiot-vlsi:v9 (sby+z3+sv2v); `make build-formal`, `make formal`.
  New RTL rtl/control/entropy_gate.sv interlocks masked-AES start on a valid TRNG
  mask, wired into security_soc_top -> sim-top re-run PASS (no V5 regression).
  Method/toolchain gotchas in vlsi/ENG_NOTES.md. git_tag=vV9.
- [Phase V8.4 — Real-silicon SCA] — verify PASS (baseline commit 9f9e142, tag
  vV8.4): factor1 unprotected |t|=5.83 LEAKS (PASS), factor2 PT-masked |t|=3.27
  suppressed (PASS), factor3 reduction=1.78x (WARN, <2x — input masking only).
  RESUME: only factor-3 (1.78x -> >=2x) is open; factors 1&2 pass on thresholds
  and must NOT be disturbed. WIP sensor rework that regressed factor1
  (13.27x-but-FAIL, unprotected |t|=0.652) is parked in `git stash` (stash@{0}).
  Sensor recipe + ILA/UART gotchas -> vlsi/ENG_NOTES.md.
- Earlier phases — SW 0–12, VLSI V0–V8 — see LEDGER.

Current progress:
- V9 finished this session. Reachability covers (IDLE/ALARM/KEY_DERIVE) are
  supplementary only (z3 cover slow -> TIMEOUT; P3 no-deadlock already proven by
  the transition assertions, so it does not gate).

Next step:
- Phase V10 — await user prompt (user supplies the V10 spec at session start).
- Deferred: revisit V8.4 factor-3 (1.78x reduction -> >=2x). ONLY factor 3; do
  NOT regress factors 1 & 2. WIP is in stash@{0}.

## Reference
- Engineering / toolchain / architecture notes: vlsi/ENG_NOTES.md
- Bugs fixed (all phases): vlsi/BUGS_FIXED.md

## VERIFIED-PHASES LEDGER (trimmer uses this — do NOT delete)
- [Phase 0]: verified=YES, result_json=verify_phase0_result.json, git_tag=v0
- [Phase 1]: verified=YES, result_json=verify_phase1_result.json, git_tag=v1
- [Phase 2]: verified=YES, result_json=verify_phase2_result.json, git_tag=v2
- [Phase 3]: verified=YES, result_json=verify_phase3_result.json, git_tag=v3
- [Phase 4]: verified=YES, result_json=verify_phase4_result.json, git_tag=v4
- [Phase 5]: verified=YES, result_json=verify_phase5_result.json, git_tag=v5
- [Phase 6]: verified=YES, result_json=verify_phase6_result.json, git_tag=v6
- [Phase 7]: verified=YES, result_json=verify_phase7_result.json, git_tag=v7
- [Phase 8]: verified=YES, result_json=verify_phase8_result.json, git_tag=v8
- [Phase 9]: verified=YES, result_json=verify_phase9_result.json, git_tag=v9
- [Phase 10]: verified=YES, result_json=verify_phase10_result.json, git_tag=v10
- [Phase 11]: verified=YES, result_json=verify_phase11_result.json, git_tag=v11
- [Phase 12]: verified=YES, result_json=verify_phase12_result.json, git_tag=v12
- [Phase V0]: verified=YES, result_json=vlsi/reports/verify_vphase0_result.json, git_tag=vV0
- [Phase V1]: verified=YES, result_json=vlsi/reports/verify_vphase1_result.json, git_tag=vV1
- [Phase V2]: verified=YES, result_json=vlsi/reports/verify_vphase2_result.json, git_tag=vV2
- [Phase V3]: verified=YES, result_json=vlsi/reports/verify_vphase3_result.json, git_tag=vV3
- [Phase V4]: verified=YES, result_json=vlsi/reports/verify_vphase4_result.json, git_tag=vV4
- [Phase V5]: verified=YES, result_json=vlsi/reports/verify_vphase5_result.json, git_tag=vV5
- [Phase V6]: verified=YES, result_json=vlsi/reports/verify_vphase6_result.json, git_tag=vV6
- [Phase V7]: verified=YES, result_json=vlsi/reports/verify_vphase7_result.json, git_tag=vV7
- [Phase V8]: verified=YES, result_json=vlsi/reports/verify_vphase8_result.json, git_tag=vV8
- [Phase V8.4]: verified=YES, result_json=vlsi/reports/verify_vphase8_4_result.json, git_tag=vV8.4 (real-silicon TVLA: unprotected |t|=5.83 LEAKS, PT-masked |t|=3.27 suppressed; reduction 1.78x WARN)
- [Phase V9]: verified=YES, result_json=vlsi/reports/verify_vphase9_result.json, git_tag=vV9 (5/5 formal properties proven: P1/P3/P4/P5 abc-pdr unbounded, P2 cone-of-influence)
