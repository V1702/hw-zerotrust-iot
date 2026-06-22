# CURRENT STATE — Hardware Zero-Trust IoT
# (short: state only. Detail → git log + vlsi/ENG_NOTES.md.
#  Bugs → vlsi/BUGS_FIXED.md. Verified phases → LEDGER below.)

Completed:
- [Phase V6 — Synthesis (Yosys + Vivado)] — verify PASS — yosys_cells=93122, vivado LUT=14298/FF=8348, WNS=-24.93ns (WARN, pre-impl), post_synth.dcp. git_tag=vV6.
- Earlier phases — SW 0–12, VLSI V0–V5 — see LEDGER.

Current progress:
- V6 done: dual synthesis evidence (Vivado batch + sv2v→Yosys generic). Detail → vlsi/ENG_NOTES.md.

Next step:
- Phase V7 — Implementation (P&R). Write syn/vivado/impl.tcl: open post_synth.dcp → opt/place/route → post-route util+timing reports + post_route.dcp + bitstream (add Nexys A7 pin LOCs to XDC). Fix -24.9ns WNS: pipeline AES key schedule. Then power-vivado. Reuse: impl-vivado/power-vivado targets, V6 Windows make→git-bash→vivado.bat flow (ENG_NOTES).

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
