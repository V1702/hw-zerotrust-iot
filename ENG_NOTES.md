# Engineering notes

Longer notes that are too detailed for `current_state.md`.

## HL provenance: why the result says a06da3e but the tag is e3bf6b6 (2026-10-06)

`verify_hl_result.json` records `reproducibility.git_head = a06da3e`. The `hl` tag and
the HL hardware PASS commit are `e3bf6b6`. This is what happened:

- `a06da3e` (2026-10-05 18:52 IST) is wire v2.
- The bitstreams were built from the working tree after that commit, with uncommitted
  RTL changes: `hl_top.bit` at 19:17:58 IST, `hl_emi_top.bit` at 20:39:57 IST.
- `verify_hl.py --hw` ran at 21:09 IST (15:39:10 UTC). HEAD was still `a06da3e`, so that
  is what it recorded. The script did not record whether the tree was dirty.
- `e3bf6b6` (21:09:56 IST) committed the RTL changes: wire v3 with stream replay,
  RESEND opcode 0x06 and status 0xE9 in `hl_bridge.sv`. It also changed
  `hl_axil_regbank.sv`, `hl_emi_top.sv` and `build_hl.tcl`.

**Which commit's RTL built the bitstreams? The RTL committed as e3bf6b6, not a06da3e.**
Evidence: the result's check `V3e_stream_replay_no_repop` passes, and it needs the
RESEND opcode. That opcode does not exist in `a06da3e`'s `hl_bridge.sv`. The files
changed between the two commits are the same files today as in `e3bf6b6` (checked with
`git diff`).

Limits: this is inferred, not proven. No source hash was recorded at build time, and a
rebuild would not give the same bytes because the bitstream header has a timestamp.
An edit made between the build and the commit and then undone cannot be excluded.

Checks done on 2026-10-06 (also recorded in `verify_hl_result.json` under `provenance_addendum`):
- The on-disk SHA-256 of `vlsi/hostlink/build/hl_top.bit` and `hl_emi_top.bit` both
  **match** the JSON (`3a75d3bf…1422`, `14313f79…3003`).
- Board serial `210292B578F2A` was **not captured** at run time. It is recorded because
  it is the only board in `config/boards.yaml` and the only Nexys A7 on this host.
  `program_hl.tcl` now prints `HW_TARGET`, so future runs record the board.
- The original run file is kept unmodified at `results/hl/a06da3e_20261005T153910Z.json`.

Fix for next time: `verify_hl.py` should refuse to report PASS from a dirty tree, the
same way `verify_r1.py` does. This is not done yet.
