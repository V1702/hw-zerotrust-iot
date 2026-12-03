# Work Plan: Hardware Zero-Trust IoT with Side-Channel AI Defense

This is the master document for the work still to be done. It is written for every
contributor, human or automated, who picks up an issue. Read it once, then read
`WORKFLOW.md` (how work moves) and `PR_ACCEPTANCE.md` (what a PR must meet to merge).

- Backlog table: `BACKLOG.md` (generated from `scripts/project/backlog.json`)
- Live tracking: the repository's GitHub issues and milestones
- Project state: `current_state.md` at the repo root is the source of truth for what
  is verified. If this plan and `current_state.md` disagree, `current_state.md` wins
  and the plan is corrected (issue C-00).

## 1. Goal

Reach a patent-grade, publication-grade evidence base for an on-die side-channel
detector with a hardware zero-trust loop on the Nexys A7-50T (xc7a50t-1csg324),
with every claim tagged by an evidence tier that is never upgraded.

## 2. Where the project stands (as of 2026-11-03, to be reconciled by C-00)

| Phase | Status | Best tier |
|---|---|---|
| HL host link | Approved (12 Mbaud, 100k round trips, 0 errors) | MEASURED-HW |
| R0 hygiene | Approved with notes | — |
| R1 closed loop | Approved; REVOKED latency gate NOT MET | SW-MEASURED |
| R2 SCHR verifier | Approved; follow-ups gate NOT MET (blocked on R1) | SW-MEASURED |
| R3 on-chip loop | In build: tearing fixed, PUF 20/20, formal + mutations PASS, fail-closed PASS on board; checks B/C FAILED, D STOPPED; A-R3-7 STOPPED; calibration route A+C chosen; Session A/B pre-regs registered (c8e4ec5 VOID, superseded) | MEASURED-HW / FORMAL |
| P4.9 PKI renewal | OPEN, 3 defects; fix on branch fix-p49-renewal | — |
| R4-R5 | Prep on branch phase-r45-prep | DESIGNED-ONLY |
| R6-R10 | Not started | NOT-DONE |

Proven evidence that stands: TVLA on silicon pooled |t| = 8.94 (6 campaigns, control
2.44); calibration medians; HL link; R2 SCHR 1000/1000 valid, 0/1000 mutated,
durability 34/34; R3 formal properties P1-P7, P2F (bounded), mutation matrix.

## 3. How the work is split

Every issue is in exactly one milestone:

| Milestone | What goes in it | Who runs it |
|---|---|---|
| **Sprint L - Laptop required** | Only work that needs the physical laptop: the board, Vivado, the Windows host, the deployed PKI/broker stack, or raw files that exist only on the laptop. | Owner at the laptop, or an agent session running on the laptop |
| **Sprint C - Cloud** | Everything that runs with the laptop off: RTL, simulation, formal, analysis of committed data, code, docs, research. | Cloud agent sessions; long jobs as nightly GitHub Actions |
| **Owner actions** | Decisions only the owner can make (attorney, registrations, history rewrite, access). | Owner |

Rules for the split:

1. If an issue needs the board, Vivado, the deployed host or a laptop-only file even
   once, it is Sprint L. The validator in `bootstrap_issues.py` refuses `board` or
   `vivado` labels in Sprint C.
2. Work is moved off the laptop wherever it can be. L-03 puts all raw hardware data
   in Git LFS so analysis and phase-close re-analysis become cloud work.
3. A board issue is split: design, pre-registration and analysis code are Sprint C,
   and only synthesis and the board run are Sprint L.

## 4. Long-running work while the laptop is off

| Job | Where it runs | Schedule |
|---|---|---|
| Unit suite, lint, stamp validator | Actions, every PR (C-01) | on PR |
| RTL lint + simulation regression | Actions nightly (C-02) | 02:00 IST |
| Formal proofs + mutation matrix | Actions nightly (C-03) | 02:30 IST |
| Docker integration (broker, SoftHSM, SCHR, durability) | Actions nightly (C-04) | 03:00 IST |
| Prior-art research, analysis, RTL, docs | Cloud agent sessions | any time |

Cloud agent containers have no Docker daemon, so Docker work runs in Actions.
Private repos have a monthly Actions-minutes quota; C-03 reports usage, and nightly
jobs drop to weekly if the quota is at risk. Numbers from CI runners are never quoted
as latency, rate or durability evidence: those are only measured on the laptop host.

## 5. Dependencies, parallel work and critical path

The full graph, the parallel waves and the per-issue dependency table are in
`DEPENDENCIES.md` (generated from `backlog.json`; every issue body also lists its
dependencies as links). Rules:

- Start an issue only when every issue it depends on is closed.
- Issues in the same wave can run in parallel. After L-00 (push) and C-00 (reconcile),
  most cloud issues open at once.
- `board` issues share one board and run one at a time, in wave order.
- Global gate: O-03 (history decision) -> L-00 (push) -> C-00 (reconcile) -> everything else.
  L-01 (PKI boundary) and the owner actions do not wait for anything.

Critical path (longest chain, all laptop/board):
O-03 -> L-00 -> C-00 -> C-27 re-register -> L-04 Session A -> L-05 Session B -> L-06 Vivado -> L-07 re-verify
-> L-08 drift -> L-09 24 h gate -> L-10 R3 close -> L-13 R4 bitstreams -> L-14 R4 campaigns
-> L-15 R5 -> L-16 R6. Cloud work should always be ahead of this chain so the board is
never idle waiting for RTL, a pre-registration or analysis code.

## 6. Deadlines

| What | Date | Source |
|---|---|---|
| PKI leaf/CRL boundary | 2026-12-01 / CRL nextUpdate 2026-12-03 | P4.9 |
| Device leaves expire | 2027-02-01 | manual renewal 2026-11-03 |
| Complete patent specification | 12 months from the provisional filing date (not extendable) | O-01 records the date |

## 7. Non-negotiable rules (summary; full list in PR_ACCEPTANCE.md)

- A missed target stays missed. No threshold is changed to make data pass. Corrections
  before data exists are recorded amendments (RC-R3-n).
- Every acceptance check is pre-registered and committed before the data exists, with
  an operating-characteristic check. FAIL or INCONCLUSIVE stops the run. No retries on
  the same bitstream.
- No mocks in any latency, rate, durability or end-to-end claim.
- Evidence tiers are never upgraded: MEASURED-HW, POST-ROUTE, GATE-SIM, RTL-SIM, FORMAL,
  SW-MEASURED, SW-SYNTHETIC, MOCKED, DESIGNED-ONLY, NOT-DONE. Exploratory analyses are
  EXPLORATORY, never PASS/FAIL.
- Results are append-only and stamped (git_sha + batch_nonce); the stamp validator
  must pass.
- No deployed-system change during a hardware leg window.
- No AI attribution anywhere in the repo, commits, PRs or tags. Author identity is the
  repo's configured identity.
- Patent text is never committed. The repo holds evidence; the specification lives in
  the patent draft.
