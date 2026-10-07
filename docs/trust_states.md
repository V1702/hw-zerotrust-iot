# Trust states — verbatim from provisional draft v0.1, Section K (doc rev 14)

| State | Entered when | Effect |
|---|---|---|
| TRUSTED | Valid fresh record, no consensus alert | Hardware trust level; normal credential lifetime (for example 900 s); normal policy; production segment |
| DEGRADED | Single-rung alert, ~~warm-up alert~~ *(removed by amendment A1)*, quarantine-band rate above a limit, or calibration drift | Shortened credential lifetime; sensitive actions denied; graded response level 1–2 |
| QUARANTINED | Both rungs alert, invalid or stale record, tamper event, or configuration mismatch | Credential revoked; device moved to a quarantine segment; level 3 response |
| REVOKED | Fault-class attack confirmed, repeated quarantine, or failed unlock limit | Certificate revoked; keys zeroized (level 4); re-enrolment required |

[0055] Return from DEGRADED to TRUSTED requires a hold time with no alert.
Return from QUARANTINED requires operator approval and a fresh valid record.
Return from REVOKED requires re-enrolment with a new certificate.

---

## R1 scope notes (from the user, 2026-10-05) — binding for R1

1. Certificate revocation + CRL belong to REVOKED, not QUARANTINED. QUARANTINED =
   JWT revoked + quarantine segment. The CRL path is tested via a REVOKED entry
   (repeated quarantine, or a fault-class verdict) and timed as a separate chain;
   no CRL step is in the QUARANTINED latency chain.
2. Consensus: both rungs implemented. One rung alerting -> DEGRADED; both ->
   QUARANTINED. Both thresholds frozen in `config/r1_consensus.yaml` before the
   first run.
3. Entry conditions out of scope for R1: invalid/stale record and configuration
   mismatch (R2), tamper and failed-unlock limit (R10), graded response levels
   1-4 on hardware (R3). The state-machine inputs exist and are tested by direct
   calls; their producers are NOT-DONE in the result JSON. In R1, "keys
   zeroized" = SoftHSM keys destroyed (SW-MEASURED), not device zeroize.
4. DEGRADED -> TRUSTED hold time is chosen and frozen in the same YAML, and an
   alert during the hold resets it.

## Amendment A1 (2026-10-05) — chosen AFTER seeing run-1 data

- **A0 (verbatim Section K, frozen at 8b462c4):** DEGRADED is entered on
  "Single-rung alert, warm-up alert, quarantine-band rate above a limit, or
  calibration drift".
- **Run-1 result (d094a26):** FAIL on `benign_no_state_change` — 131 real benign
  captures / 4,061 windows, ONE state change: `live_traffic_runs/run34` w0,
  TRUSTED -> DEGRADED, reason "warm-up alert". That window was withheld by the
  warm-up exclusion (adjudicated attack windows in the capture: 0).
- **A1:** "warm-up alert" is removed from the DEGRADED entry conditions.
  Warm-up windows are absent from adjudication and so cannot move a trust state.
- **Sources (all predate d094a26):** provisional draft [0017] and Claim 6
  (user-supplied text, not in this repo); the August deployed config with the
  warm-up exclusion at n=2 — `ZT_WARMUP_EXCLUDE` built in 41d1978 (P2b,
  2026-08-10, plan fef490d), promoted as `ZT_WARMUP_EXCLUDE=2` in 8105432 (P4,
  `P4_RESULT.md`), and the absent-not-benign semantics already stated in this
  repo's own `config/r1_consensus.yaml` at 8b462c4.
- Record: `config/r1_amendments.json`. This was chosen after seeing run-1 data
  and is labelled so; the benign gate after A1 is run on FRESH captures only.

## R1 implementation additions (NOT part of Section K — labelled as such)

- **QUARANTINED_PENDING** (fail-closed). Section K has no state for "isolation
  was ordered but the network rule could not be applied". R1 adds one: entered
  instead of QUARANTINED when enforcement raises. Effects: credential revoked,
  every action DENIED at the policy layer, SLA record marked failed. It is
  never reported as isolated. Exit: to QUARANTINED once a retry applies and
  reads back the rule, or to REVOKED.
- **Session-key rotation on QUARANTINED.** "Credential revoked" is read as
  covering the device's session key as well as its JWT: the SoftHSM session key
  is rotated (old handle destroyed, new one generated). Destruction of ALL
  device keys is REVOKED's effect (level 4, zeroize).

## Legal transitions (R1)

| From \ To | TRUSTED | DEGRADED | QUARANTINED | QUARANTINED_PENDING | REVOKED |
|---|---|---|---|---|---|
| TRUSTED | – | yes | yes | yes | yes |
| DEGRADED | hold elapsed | – | yes | yes | yes |
| QUARANTINED | operator + fresh record | **no** | – (idempotent) | **no** | yes |
| QUARANTINED_PENDING | **no** | **no** | enforcement retry ok | – (idempotent) | yes |
| REVOKED | **no** (re-enrolment only) | **no** | **no** | **no** | – (idempotent) |

A same-state transition is a no-op (idempotent), never a second enforcement.
Every **no** raises `IllegalTransition`. Re-enrolment out of REVOKED is NOT a
transition: it issues a new certificate and creates a new record, which starts
TRUSTED.

There is no automatic exit from QUARANTINED: a benign run after QUARANTINED
leaves the device QUARANTINED.

---

## R2 additions (frozen before the first `verify_r2` run; spec: `docs/schr.md`)

The R1 scope note that listed "invalid/stale record and configuration mismatch"
as R2 entry conditions is now discharged. Producers in R2: the SCHR verifier
(`core/zerotrust/schr.py`). Numbers: `config/r2_schema.yaml`.

| Condition (R2) | Resulting state | Notes |
|---|---|---|
| no valid SCHR for longer than `T_fresh` (5 s) | DEGRADED | shorter credential lifetime, sensitive actions denied (R1 effects, unchanged) |
| no valid SCHR for longer than `T_stale` (15 s) | QUARANTINED | JWT revoked, nft set element applied and read back (R1 chain, unchanged) |
| invalid record: bad MAC, rollback, replay, unknown config digest, recompute mismatch | QUARANTINED immediately | **only on a channel authenticated as that device** (see `docs/schr.md` "Channel authentication"); otherwise rejected + audited, no state change |
| valid record, `tamper_status` != 0 | QUARANTINED | Section K "tamper event"; no real producer until R10 |

* `trust_level` (`hardware` / `software`) is **separate from** the trust state:
  `hardware` requires a valid fresh SCHR **and** a valid PUF proof.
* DEGRADED caused by a missed interval returns to TRUSTED by the same R1 rule: a
  hold time (`degraded_hold_s`) with no further miss or alert.
* QUARANTINED -> TRUSTED stays an operator action; `fresh_record_valid` is now
  computed from the verifier (an SCHR accepted after the quarantine began, still
  within `T_fresh`), not asserted by the caller.
* The JWT carries `schr_counter` and `config_digest`. Token refresh is refused
  unless a valid SCHR **newer than the token** exists.
* NOT-DONE in R2: tamper and failed-unlock producers (R10), on-die
  `detection_state`/`controller_state` (R3), device acknowledgement (R3).
