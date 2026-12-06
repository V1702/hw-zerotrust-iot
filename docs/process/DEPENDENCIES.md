# Dependencies and parallel work

Generated from `scripts/project/backlog.json`. Do not edit by hand.

## How to use this

- An issue may start only when every issue it depends on is **closed**.
- Issues in the same wave do not depend on each other and can run in parallel.
- Exception: issues labelled `board` share the one Nexys A7 board and run one at a time,
  in wave order. No deployed-system change (`phase:ops` on the laptop, L-17, L-18) during a board window.
- Two contributors never take the same issue; claim it first (see WORKFLOW.md).
- Red = laptop (Sprint L), green = cloud (Sprint C), purple = owner.

## Graph

```mermaid
flowchart LR
  classDef laptop fill:#f8d7da,stroke:#b60205
  classDef cloud fill:#d4edda,stroke:#0e8a16
  classDef owner fill:#e2d9f3,stroke:#5319e7
  L_00["L-00: First private push (DONE 2026-12-03)"]:::laptop
  L_01["L-01: PKI: confirm the 2026-12-01 leaf / 2026-12-03..."]:::laptop
  L_02["L-02: PKI: install the fixed renewal scheduled task..."]:::laptop
  L_03["L-03: Stage laptop-only raw hardware data so the cl..."]:::laptop
  L_04["L-04: R3 Session A: temperature step + withheld-out..."]:::laptop
  L_05["L-05: R3 Session B: waster effect ladder / positive..."]:::laptop
  L_06["L-06: R3 rebuild: Vivado synthesis + implementation..."]:::laptop
  L_07["L-07: R3 rebuild: on-board re-verification"]:::laptop
  L_08["L-08: R3: drift legs on the new bitstream (temperat..."]:::laptop
  L_09["L-09: R3: 24 h benign gate"]:::laptop
  L_10["L-10: R3 phase close: verify_r3 hardware lines + tag"]:::laptop
  L_11["L-11: R1 carried: controlled-load A/B on revocation..."]:::laptop
  L_12["L-12: HL carried: throughput over multiple windows"]:::laptop
  L_13["L-13: R4: build attacker bitstreams (isolated Pbloc..."]:::laptop
  L_14["L-14: R4: real attack campaigns on the board (held-..."]:::laptop
  L_15["L-15: R5: closed loop off vs on (incl. detection-vs..."]:::laptop
  L_16["L-16: R6: masked/timing-hardened bitstream build an..."]:::laptop
  L_17["L-17: R7: deploy firmware hardening on the host sta..."]:::laptop
  L_18["L-18: R9: deploy autonomy + dashboard on the host; ..."]:::laptop
  L_19["L-19: R10: encrypted bitstream via BBRAM, tamper, 2..."]:::laptop
  C_00["C-00: Reconcile this backlog with current_state.md ..."]:::cloud
  C_01["C-01: CI on every PR: unit suite, lint, stamp valid..."]:::cloud
  C_02["C-02: Nightly: RTL lint + simulation regression"]:::cloud
  C_03["C-03: Nightly: formal proofs + mutation matrix"]:::cloud
  C_04["C-04: Nightly: Docker integration (broker, SoftHSM,..."]:::cloud
  C_05["C-05: Audit: secrets and AI-attribution across full..."]:::cloud
  C_06["C-06: Repo-standard docs with no over-claims"]:::cloud
  C_07["C-07: PKI fix: implement (branch fix-p49-renewal wa..."]:::cloud
  C_08["C-08: R3 rebuild RTL: XADC, reference ring, selecta..."]:::cloud
  C_09["C-09: R3 rebuild: pre-registrations for every re-ve..."]:::cloud
  C_10["C-10: R3: cumulative anchor bound + graded escalati..."]:::cloud
  C_11["C-11: R3 analysis pipelines: Session A/B analysis +..."]:::cloud
  C_12["C-12: R3 harness: remaining review findings"]:::cloud
  C_13["C-13: R4 pre-registration + sample sizes (write; ph..."]:::cloud
  C_14["C-14: R4 verdict-budget / adaptive-evader simulatio..."]:::cloud
  C_15["C-15: R4 attacker RTL in an isolated Pblock (graded..."]:::cloud
  C_16["C-16: R4 evaluation framework: per-class recall, wi..."]:::cloud
  C_17["C-17: TVLA per ISO/IEC 17825:2024 + post-response T..."]:::cloud
  C_18["C-18: Detection-vs-fault-window race incl. KDF defe..."]:::cloud
  C_19["C-19: R6 masking / timing countermeasure RTL"]:::cloud
  C_20["C-20: R7 firmware hardening: mTLS + certificate-bou..."]:::cloud
  C_21["C-21: R8 evidence package + re-extraction audit (0 ..."]:::cloud
  C_22["C-22: R9 autonomy + dashboard"]:::cloud
  C_23["C-23: R10 design + feasibility: BBRAM, tamper, 2-fa..."]:::cloud
  C_24["C-24: Prior-art checks for the novelty candidates a..."]:::cloud
  C_25["C-25: Patent support: Example 7 evidence map"]:::cloud
  C_26["C-26: Paper outline from measured evidence only"]:::cloud
  O_01["O-01: Attorney checks before filing (now including ..."]:::owner
  O_02["O-02: Decide: which tools and people may see the pr..."]:::owner
  O_03["O-03: Decide: rewrite AI-attribution trailers in ol..."]:::owner
  C_29["C-29: Record: keys derived on 6698a72d are TEST-GRA..."]:::cloud
  C_27["C-27: R3 batch L: re-register Sessions A/B (superse..."]:::cloud
  C_28["C-28: Cloud sessions: verify the agent tooling setu..."]:::cloud
  C_30["C-30: Cloud graph snapshot: download the release vi..."]:::cloud
  C_31["C-31: WORKFLOW §7: first rollout of a nightly job, ..."]:::cloud
  O_03 --> L_00
  C_07 --> L_02
  L_00 --> L_03
  C_00 --> L_04
  L_03 --> L_04
  C_27 --> L_04
  L_04 --> L_05
  C_08 --> L_06
  L_04 --> L_06
  L_05 --> L_06
  L_06 --> L_07
  C_09 --> L_07
  L_07 --> L_08
  L_08 --> L_09
  L_09 --> L_10
  L_00 --> L_11
  L_00 --> L_12
  C_15 --> L_13
  L_10 --> L_13
  L_13 --> L_14
  C_13 --> L_14
  C_14 --> L_14
  C_16 --> L_14
  L_14 --> L_15
  C_17 --> L_15
  C_18 --> L_15
  C_19 --> L_16
  L_15 --> L_16
  C_20 --> L_17
  C_22 --> L_18
  C_23 --> L_19
  C_29 --> L_19
  L_00 --> C_00
  C_00 --> C_01
  C_00 --> C_02
  C_00 --> C_03
  C_00 --> C_04
  C_00 --> C_05
  C_00 --> C_06
  C_00 --> C_07
  C_00 --> C_08
  C_00 --> C_09
  C_08 --> C_09
  C_00 --> C_10
  L_03 --> C_11
  C_00 --> C_12
  C_00 --> C_13
  C_00 --> C_14
  C_00 --> C_15
  C_00 --> C_16
  L_03 --> C_17
  C_00 --> C_18
  C_00 --> C_19
  C_00 --> C_20
  L_15 --> C_21
  L_17 --> C_21
  L_18 --> C_21
  C_00 --> C_22
  C_00 --> C_23
  C_00 --> C_24
  C_00 --> C_25
  C_00 --> C_26
  L_10 --> C_26
  C_00 --> C_29
  C_00 --> C_27
  L_00 --> C_28
  C_28 --> C_30
```

## Parallel waves

| Wave | Laptop (Sprint L) | Cloud (Sprint C) | Owner |
|---|---|---|---|
| 0 | L-01 | C-31 | O-03, O-01, O-02 |
| 1 | L-00 | - | - |
| 2 | L-03, L-11, L-12 (board) | C-00, C-28 | - |
| 3 | - | C-07, C-27, C-08, C-15, C-13, C-14, C-16, C-17, C-18, C-19, C-20, C-22, C-23, C-29, C-01, C-02, C-03, C-04, C-05, C-06, C-10, C-11, C-12, C-24, C-25, C-30 | - |
| 4 | L-02, L-04 (board), L-17, L-18, L-19 (board) | C-09 | - |
| 5 | L-05 (board) | - | - |
| 6 | L-06 | - | - |
| 7 | L-07 (board) | - | - |
| 8 | L-08 (board) | - | - |
| 9 | L-09 (board) | - | - |
| 10 | L-10 (board) | - | - |
| 11 | L-13 | C-26 | - |
| 12 | L-14 (board) | - | - |
| 13 | L-15 (board) | - | - |
| 14 | L-16 (board) | C-21 | - |

## Dependency table

| ID | Wave | Depends on | Unblocks |
|---|---|---|---|
| C-31 | 0 | - | - |
| L-01 | 0 | - | - |
| O-01 | 0 | - | - |
| O-02 | 0 | - | - |
| O-03 | 0 | - | L-00 |
| L-00 | 1 | O-03 | L-03, L-11, L-12, C-00, C-28 |
| C-00 | 2 | L-00 | L-04, C-01, C-02, C-03, C-04, C-05, C-06, C-07, C-08, C-09, C-10, C-12, C-13, C-14, C-15, C-16, C-18, C-19, C-20, C-22, C-23, C-24, C-25, C-26, C-29, C-27 |
| C-28 | 2 | L-00 | C-30 |
| L-03 | 2 | L-00 | L-04, C-11, C-17 |
| L-11 | 2 | L-00 | - |
| L-12 | 2 | L-00 | - |
| C-01 | 3 | C-00 | - |
| C-02 | 3 | C-00 | - |
| C-03 | 3 | C-00 | - |
| C-04 | 3 | C-00 | - |
| C-05 | 3 | C-00 | - |
| C-06 | 3 | C-00 | - |
| C-07 | 3 | C-00 | L-02 |
| C-08 | 3 | C-00 | L-06, C-09 |
| C-10 | 3 | C-00 | - |
| C-11 | 3 | L-03 | - |
| C-12 | 3 | C-00 | - |
| C-13 | 3 | C-00 | L-14 |
| C-14 | 3 | C-00 | L-14 |
| C-15 | 3 | C-00 | L-13 |
| C-16 | 3 | C-00 | L-14 |
| C-17 | 3 | L-03 | L-15 |
| C-18 | 3 | C-00 | L-15 |
| C-19 | 3 | C-00 | L-16 |
| C-20 | 3 | C-00 | L-17 |
| C-22 | 3 | C-00 | L-18 |
| C-23 | 3 | C-00 | L-19 |
| C-24 | 3 | C-00 | - |
| C-25 | 3 | C-00 | - |
| C-27 | 3 | C-00 | L-04 |
| C-29 | 3 | C-00 | L-19 |
| C-30 | 3 | C-28 | - |
| C-09 | 4 | C-00, C-08 | L-07 |
| L-02 | 4 | C-07 | - |
| L-04 | 4 | C-00, L-03, C-27 | L-05, L-06 |
| L-17 | 4 | C-20 | C-21 |
| L-18 | 4 | C-22 | C-21 |
| L-19 | 4 | C-23, C-29 | - |
| L-05 | 5 | L-04 | L-06 |
| L-06 | 6 | C-08, L-04, L-05 | L-07 |
| L-07 | 7 | L-06, C-09 | L-08 |
| L-08 | 8 | L-07 | L-09 |
| L-09 | 9 | L-08 | L-10 |
| L-10 | 10 | L-09 | L-13, C-26 |
| C-26 | 11 | C-00, L-10 | - |
| L-13 | 11 | C-15, L-10 | L-14 |
| L-14 | 12 | L-13, C-13, C-14, C-16 | L-15 |
| L-15 | 13 | L-14, C-17, C-18 | L-16, C-21 |
| C-21 | 14 | L-15, L-17, L-18 | - |
| L-16 | 14 | C-19, L-15 | - |

## Critical path (longest chain)

O-03 -> L-00 -> C-00 -> C-27 -> L-04 -> L-05 -> L-06 -> L-07 -> L-08 -> L-09 -> L-10 -> L-13 -> L-14 -> L-15 -> L-16
