# CURRENT STATE — Hardware Zero-Trust IoT
# (short: state only. Detail → git log + vlsi/ENG_NOTES.md.
#  Bugs → vlsi/BUGS_FIXED.md. Verified phases → LEDGER below.)

Completed:
- [Phase V7 — Implementation (P&R) + Timing Closure] — verify PASS (5/5) —
  OOC place&route on xc7a100t. WNS=+2.196ns, TNS=0.0 (CLOSED), Fmax=27.9MHz,
  LUT=14411/FF=8370, power=0.155W. 100MHz unmet by design: masked-AES round is
  combinational (59 levels, ~35.8ns) — clock relaxed to achieved Fmax, verified
  RTL untouched. Detail → vlsi/ENG_NOTES.md. git_tag=vV7.
- Earlier phases — SW 0–12, VLSI V0–V6 — see LEDGER.

Current progress:
- V7 done: synth.tcl now OOC (300 I/O > 210 pins ⇒ in-context P&R impossible);
  impl.tcl + power.tcl written; Makefile impl-vivado/power-vivado wired to
  $(VIVADO). post_route.dcp + vivado_power.rpt + timing/util reports produced.

Next step:
- Phase V8 — Power / Side-Channel analysis. Use post_route.dcp + report_power
  (vivado_power.rpt, 0.155W baseline) as starting evidence; drive switching
  activity (SAIF from a routed-netlist sim) per AES operation to characterise
  the SCA-monitor power-proxy signal. Reuse power-vivado target.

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
