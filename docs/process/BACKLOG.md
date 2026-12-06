# Backlog

Generated from `scripts/project/backlog.json` (as of 2026-12-03). Do not edit by hand; edit the JSON and re-render.

> Built from the reviewer ledger as of 2026-11-03 (R3 batch L). Issue C-00 reconciles it against current_state.md before any other work.

## Sprint L - Laptop required (20)

ONLY work that needs the physical laptop: the Nexys A7 board, Vivado, the Windows host, the deployed PKI/broker stack, or raw files that exist only on the laptop. Nothing else goes here.

| ID | Title | Priority | Phase | Long-running | Depends on |
|---|---|---|---|---|---|
| L-00 | First private push (DONE 2026-12-03) | P0 | ops |  | O-03 |
| L-01 | PKI: confirm the 2026-12-01 leaf / 2026-12-03 CRL boundary did not lapse | P0 | ops |  |  |
| L-02 | PKI: install the fixed renewal scheduled task on the host | P0 | ops |  | C-07 |
| L-03 | Stage laptop-only raw hardware data so the cloud can re-analyse it | P0 | R3 |  | L-00 |
| L-04 | R3 Session A: temperature step + withheld-output recal cycles (registered) | P1 | R3 | yes | C-00, L-03, C-27 |
| L-05 | R3 Session B: waster effect ladder / positive control (registered) | P1 | R3 | yes | L-04 |
| L-06 | R3 rebuild: Vivado synthesis + implementation of the new bitstream | P1 | R3 | yes | C-08, L-04, L-05 |
| L-07 | R3 rebuild: on-board re-verification | P1 | R3 |  | L-06, C-09 |
| L-08 | R3: drift legs on the new bitstream (temperature-conditioned) | P1 | R3 | yes | L-07 |
| L-09 | R3: 24 h benign gate | P1 | R3 | yes | L-08 |
| L-10 | R3 phase close: verify_r3 hardware lines + tag | P1 | R3 |  | L-09 |
| L-11 | R1 carried: controlled-load A/B on revocation latency | P2 | R1 |  | L-00 |
| L-12 | HL carried: throughput over multiple windows | P2 | HL |  | L-00 |
| L-13 | R4: build attacker bitstreams (isolated Pblock / partial reconfiguration) | P2 | R4 |  | C-15, L-10 |
| L-14 | R4: real attack campaigns on the board (held-out sessions) | P2 | R4 | yes | L-13, C-13, C-14, C-16 |
| L-15 | R5: closed loop off vs on (incl. detection-vs-fault-window race) | P2 | R5 | yes | L-14, C-17, C-18 |
| L-16 | R6: masked/timing-hardened bitstream build and on-board TVLA | P2 | R6 |  | C-19, L-15 |
| L-17 | R7: deploy firmware hardening on the host stack and test live | P2 | R7 |  | C-20 |
| L-18 | R9: deploy autonomy + dashboard on the host; live soak | P2 | R9 | yes | C-22 |
| L-19 | R10: encrypted bitstream via BBRAM, tamper, 2-factor unlock | P2 | R10 |  | C-23, C-29 |

## Sprint C - Cloud (laptop may be off) (32)

Work that runs with the laptop off: RTL, simulation, formal, analysis of committed data, code, docs, research. Long jobs run as nightly GitHub Actions.

| ID | Title | Priority | Phase | Long-running | Depends on |
|---|---|---|---|---|---|
| C-00 | Reconcile this backlog with current_state.md (do this first) | P0 | ops |  | L-00 |
| C-01 | CI on every PR: unit suite, lint, stamp validator | P0 | ops |  | C-00 |
| C-02 | Nightly: RTL lint + simulation regression | P1 | ops | yes | C-00 |
| C-03 | Nightly: formal proofs + mutation matrix | P1 | ops | yes | C-00 |
| C-04 | Nightly: Docker integration (broker, SoftHSM, SCHR verifier, durability) | P1 | ops | yes | C-00 |
| C-05 | Audit: secrets and AI-attribution across full history | P0 | ops |  | C-00 |
| C-06 | Repo-standard docs with no over-claims | P2 | ops |  | C-00 |
| C-07 | PKI fix: implement (branch fix-p49-renewal was never created) | P0 | ops |  | C-00 |
| C-08 | R3 rebuild RTL: XADC, reference ring, selectable block size, mandatory recal | P1 | R3 | yes | C-00 |
| C-09 | R3 rebuild: pre-registrations for every re-verification check | P1 | R3 |  | C-00, C-08 |
| C-10 | R3: cumulative anchor bound + graded escalation + temperature-conditioned envelope | P1 | R3 |  | C-00 |
| C-11 | R3 analysis pipelines: Session A/B analysis + phase-close re-analysis from manifests | P1 | R3 | yes | L-03 |
| C-12 | R3 harness: remaining review findings | P2 | R3 |  | C-00 |
| C-13 | R4 pre-registration + sample sizes (write; phase-r45-prep was never created) | P1 | R4 |  | C-00 |
| C-14 | R4 verdict-budget / adaptive-evader simulation + verdict oracle spec (write from scratch) | P1 | R4 | yes | C-00 |
| C-15 | R4 attacker RTL in an isolated Pblock (graded amplitude) | P1 | R4 |  | C-00 |
| C-16 | R4 evaluation framework: per-class recall, window FPR, workload-aware FPR | P1 | R4 |  | C-00 |
| C-17 | TVLA per ISO/IEC 17825:2024 + post-response TVLA analysis code | P1 | R5 |  | L-03 |
| C-18 | Detection-vs-fault-window race incl. KDF deferral window | P2 | R5 |  | C-00 |
| C-19 | R6 masking / timing countermeasure RTL | P2 | R6 |  | C-00 |
| C-20 | R7 firmware hardening: mTLS + certificate-bound token | P2 | R7 |  | C-00 |
| C-21 | R8 evidence package + re-extraction audit (0 CRITICAL / 0 HIGH) | P2 | R8 | yes | L-15, L-17, L-18 |
| C-22 | R9 autonomy + dashboard | P2 | R9 |  | C-00 |
| C-23 | R10 design + feasibility: BBRAM, tamper, 2-factor unlock | P2 | R10 |  | C-00 |
| C-24 | Prior-art checks for the novelty candidates and claim 4 | P1 |  | yes | C-00 |
| C-25 | Patent support: Example 7 evidence map | P1 |  |  | C-00 |
| C-26 | Paper outline from measured evidence only | P2 |  |  | C-00, L-10 |
| C-29 | Record: keys derived on 6698a72d are TEST-GRADE (C_SECOND_SECRET_TEST committed) | P1 | R10 |  | C-00 |
| C-27 | R3 batch L: re-register Sessions A/B (supersede void c8e4ec5) + harness fixes | P0 | R3 |  | C-00 |
| C-28 | Cloud sessions: verify the agent tooling setup script works | P0 | ops |  | L-00 |
| C-30 | Cloud graph snapshot: download the release via REST (gh release download uses GraphQL) | P2 | ops |  | C-28 |
| C-31 | WORKFLOW §7: first rollout of a nightly job, and every waiver closes with a named check | P1 | ops |  |  |

## Owner actions (3)

Decisions and approvals only the owner can make (attorney, registrations, history rewrite). Neither the laptop nor the cloud can do these.

| ID | Title | Priority | Phase | Long-running | Depends on |
|---|---|---|---|---|---|
| O-01 | Attorney checks before filing (now including GitHub and AI-service exposure) | P0 |  |  |  |
| O-02 | Decide: which tools and people may see the private repo | P0 |  |  |  |
| O-03 | Decide: rewrite AI-attribution trailers in old commits or keep history | P1 |  |  |  |
