# P4.8 — CLOSE THE REMAINDER, THEN P5 IF THERE IS TIME

**Status:** PLANNED, not executed. Committed before any code, per the standing rule.
**Predecessor:** P4.7 (`P47_RESULT.md`, commits `fd1cb23` + `2654907`).
**User instruction 2026-08-11:** *"first we will close any remaining things if there and then
if we have time we will do the live traffic in that session or again a new fresh session."*

**P4.8 is PURE WORK.** No board, no BTNU press, no ILA arming, no capture campaign, no ESP32,
no v7, no base retrain, no ep2 revival. **P5 is a separate, board-bound session and is
described in §6 only so that P4.8 leaves it ready — P4.8 does not run it.**

---

## §0 — GATE 0: THREE DECISIONS THAT ARE THE USER'S, ASKED BEFORE ANY WORK

None of these three is blocked by quality. Each is a policy call, each is measured on both
sides, and **none may be executed without an explicit ruling.** Ask all three in one question
at session start; do not act on silence, and do not infer a ruling from the user asking a
follow-up question.

| | decision | if YES | if NO |
|---|---|---|---|
| **(a)** | **Consensus paging.** Promote `ZT_ALERT_POLICY=consensus`? Under it **a lone attack window pages nobody** (`>= 3 of 10` required). This is §7's measured "false pages 3 → 0" seen from the other side. | §1 — **and note it requires editing two tests that assert the OLD semantics.** That is normally the forbidden move; it is legitimate here ONLY as an explicitly user-authorised semantic change, and the diff must say so in the commit body. **If the user rules YES without addressing the two tests, ASK AGAIN rather than editing them.** | leave unset; record the reason next to the P5 alert-chain numbers so P5 is not read as measuring consensus |
| **(b)** | **CRL.** Refresh `certs/crl.pem` (expires **2026-09-07**, CRL checking fails **CLOSED**) and then promote `ZT_PKI_CRL`? | §2 | leave CRL checking off; **F14 stays open with its date**, and the date goes in `current_state.md` next to F10's |
| **(c)** | **Triage band.** Re-scope the two hygiene tests so `ZT_TRIAGE_BAND` becomes promotable? | §3 | band stays held; **then `ZT_TRIAGE_PERSIST` stays INERT** and P5 must report the queue as inert-by-configuration (§5) |

**Recommendation, stated once and not repeated:** **(b) YES** — it is minutes of work and removes
a booked outage. **(a) and (c) — no recommendation**; (a) is a genuine operational preference
about how loud an unattended system should be, and (c) buys nothing measurable today because
§4.8 found the band **inert on real silicon** (0/183 offline, 0/123 live).

---

## §1 — DECISION (a): consensus paging *[only if ruled YES]*

1. `setx ZT_ALERT_POLICY consensus`, verified back through `read_hive()`.
2. The **12** single-trace-fixture reds are test-construction artefacts: give those fixtures an
   armed window rung, which is what production already has. **This is not relaxing a test** —
   it is making the fixture match the deployed pipeline. Say so in each diff.
3. The **2** genuine reds (`test_process_trace_attack_fires_alert` ×2) assert a lone attack
   pages CRITICAL. Under the new policy that is **false by design.** Rewrite them to assert the
   NEW contract *and* add a test that a 3-of-10 run **does** page — otherwise the rewrite
   deletes coverage instead of moving it.
4. **The unattended reading goes in the result doc, not buried:** consensus means a real attack
   shorter than 3 windows is silent. Pair it with P2b's k≥3 warm-up hole — **they compose**, and
   an attack at w0 lasting exactly 3 windows now has two independent reasons never to page.
   Whether that is acceptable is the user's call and must be recorded as theirs.

## §2 — DECISION (b): the CRL *[only if ruled YES]*

**There is no safe tool for this yet, and that is the first finding.** `openssl ca -gencrl` lives
**only inside `gen_pki.sh`** (line 183), which mints a **NEW ROOT** — precisely the trap P4.6
wrote `reissue_leaf.sh` to avoid. So:

1. **Build `deployment/scripts/reissue_crl.sh`**, modelled on `reissue_leaf.sh`: re-issue the CRL
   from the **existing intermediate** (`crl-db/index.txt` + `crlnumber` survive `gen_pki.sh`'s
   cleanup; only `crl.cnf` is deleted, so rebuild just that). **Root and intermediate untouched.**
   Back up the old CRL, print **both** `lastUpdate`/`nextUpdate`, and **verify the issuer DN
   matches the intermediate that signed the live leaves** before installing.
2. **`default_crl_days = 30` is the real problem and must be named, not silently raised.** A
   30-day CRL on a fail-closed check means **this outage recurs every 30 days forever**. Options,
   costed, put to the user — do not pick one unilaterally: (i) longer validity, which weakens
   revocation freshness; (ii) a scheduled refresh, which an unattended deployment must own; (iii)
   leave CRL checking off. **An unattended system that needs a human every 30 days is not
   unattended** — say that plainly.
3. **PROVE the failure path** (P4.6's rule; a check that has never failed is §4.8 again): with an
   **expired** CRL, a handshake must fail **closed** and visibly. Build the condition; do not
   assume it.
4. Re-run `tests/security/test_crl_revocation.py`. **Its own control is defective** (F14b:
   `crl_path=None` means "inherit from env", not "off", so it silently re-arms after
   `monkeypatch.delenv`). Fix the control to pass an explicit opt-out. **A control that cannot be
   turned off is not a control.**
5. Only then `setx ZT_PKI_CRL certs/crl.pem` — **and re-run the suite ALONE before claiming it.**

## §3 — DECISION (c): the triage band *[only if ruled YES]*

The two reds (`test_the_band_was_never_armed_on_the_host`,
`test_the_band_stayed_process_scoped_in_r3`) **certify committed evidence** — that §4.8 and
item-4b ran process-scoped. Promoting the band makes them false *as written*.

Re-scope them to assert the **campaign record** (the run artefacts show the band was
process-scoped **at the time those campaigns ran**) rather than the **live host** (`os.environ`
now). **The claim they protect must survive verbatim; only its subject moves from the host to
the record.** If that cannot be done without weakening what is asserted, **stop and report** —
do not promote.

Then arm the band, and note that this finally makes `ZT_TRIAGE_PERSIST` reachable (§5).

---

## §4 — OPEN FINDINGS, IN ORDER. These are work, not decisions.

| # | what | scope |
|---|---|---|
| **F10** *(P4.6/Q1, still unruled)* | Three **device** leaves expire **2026-11-06**; `check_pki()` loads only the anchor + gateway leaf, so it is **blind to 3 of the 5 leaves it protects**; `tests/integration/{benchmark,test_e2e}.py` load `device_001.crt`. **The suite has a booked failure date.** | `reissue_leaf.sh device_001` (and 002/003) — the tool exists. **Separately decide whether `check_pki()` should see all five**; P4.6 recommended leaving its semantics alone, so **ask before widening it** |
| **F13** | Correct `ZT_RAW_FRONTEND` → `ready: true`, exit 0, while **LIVE benign collapses to 0/24** and readiness **never mentions the front-end**. | Add the front-end to the **degraded list** (F7's mechanism, already built). **The hard part is the definition:** "front-end active" is domain-correct on a board host and domain-WRONG on synthetic traces. Encode what it *is*, not whether it is *good* — and if that cannot be decided from the code, that is the finding |
| **F15** | **ALL_ON reports FEWER degraded capabilities than baseline while strictly less healthy.** | F12's monotonicity fix at whole-configuration scale. **Pin it with a test that the degraded list never shrinks as flags are added** — that is the invariant, and it is checkable |
| **F14b** | `generate_ssl_context(crl_path=None)` overloads "unset" and "off". | Fix regardless of decision (b) — the defect is in the control, not the flag |

**Do not re-open F12 (fixed, `fe320f7`) or anything ticked in `FUTURE_WORK.md`.**

---

## §5 — THE `ZT_TRIAGE_PERSIST` INERTNESS, WHICH IS MINE TO CARRY

P4.7 promoted `ZT_TRIAGE_PERSIST=1` and I claimed it "gives the triage queue a producer".
**That was wrong** (corrected in `2654907`): the **band** produces the quarantine decision,
persist only **writes** one, and armed alone it self-reports `triage_persist_inert: true`
(`triage_persist.py:111-115`).

- If (c) is **YES**, the band is armed and this resolves itself — **verify by producing a row**,
  not by reading the flag. A queue that has never held a row is §4.8 unchanged.
- If (c) is **NO**, P5 must report the queue as **inert-by-configuration**. **Pin that in code**:
  the live harness should emit `triage_persist_inert` alongside the depth, so a future reader
  cannot mistake 0 for a measurement. That is a small change and it closes the bug class rather
  than the instance.

---

## §6 — LEAVE P5 READY (do not run it here)

P5 is board-bound. P4.8's job is to make it a checklist, not an investigation:

1. **`python tools/preflight.py` first** — it names every missing non-repo artefact in one command.
2. **NINE flags are live**, not four. `setx` writes the hive and **never reaches a running
   shell** — open a NEW shell or carry all nine explicitly, or P5 measures the pre-promotion
   configuration while claiming otherwise.
3. **Arm the RAW front-end PROCESS-SCOPED** via the `ZT_BOARD_SERIAL` → `boards.yaml` registry
   rung, as run `6afaf3f` did. **On real silicon this is required** — it takes benign FP from
   1.0 to 0.011. P4.7's `0/24` was *synthetic* traces through a calibration fitted to *real*
   ones, and reading it as "the front-end breaks classification" is the wrong lesson.
   **This is an arm, not a promotion.** `ZT_RAW_FRONTEND` is never promotable here.
4. **Do not arm everything.** ALL_ON is a broken configuration (`ready: false`, benign 0/24).
5. **Read the DEGRADED list, not the `ready` boolean** (P4.6/F7).
6. `--check` **cannot see** `ZT_PKI_STRICT` or `ZT_BOARD_SERIAL`. **The suite is the instrument.**
7. Run with **`--alert-webhook`** (P4.5/Q1), and pass **ALL FOUR** `MonitoringPipeline` args or
   delivery silently no-ops (F9).
8. **Record which configuration was actually measured** — if any of (a)/(b)/(c) landed, P5's
   numbers are not comparable to P4.6's rehearsal without saying so.

---

## §7 — GATES

Every one must be met before P4.8 is called closed. **A gate that fails is the finding.**

- Full suite **ALONE**, **≥ 962 passed / 0 failed** — plus whatever this session adds, stated
  in advance. **Run it alone**: three wall-clock tests flake under concurrent load and that is
  not a regression.
- **Five frozen md5s unchanged**; **0 of 11 model artefacts drifted** against the committed blobs.
- **The nine live flags undisturbed** unless a §0 ruling changed one, read **fresh from the hive**.
- **NO bar, band or threshold re-tuned. NO test relaxed.** The 60 s dedup, the 10:3 rung, the
  0.20 band and `PKI_EXPIRY_WARN_DAYS` stay untouched. §1.3 and §3 are the only test edits
  permitted, each requires an explicit ruling, and each must **move** coverage, never delete it.
- **No `setx` beyond what a §0 ruling authorises.** Anything ambiguous → **ASK**.
- **Nothing committed that is a key, a certificate, or one of the 94 captures.**
- **A result doc**, `P48_RESULT.md`, and the `FUTURE_WORK.md` / `current_state.md` rows ticked
  **with the Edit tool only** — `Set-Content` mojibakes this repo's UTF-8 Markdown.
- **The advisor consult, which is now owed twice over** — it did not happen in P4.6 or P4.7, and
  P4.7's result doc briefly claimed it had. **Consult before committing to the approach and
  again before declaring done.** If it is unavailable, **say so** rather than omitting it.

---

## §8 — TRAPS (each cost this project a session)

- **`setx` writes the hive, not the running shell.** Verify through `read_hive()`; `in_effect`
  and `promoted` are two different readings and both matter.
- **A red is guilty until READ.** P4.7's `ZT_ALERT_POLICY` was nearly filed as test hygiene when
  2 of its 14 reds were a live behaviour change; its `ZT_PKI_CRL` reds were nearly filed as a
  broken chain when the real chain handshakes fine.
- **A control is guilty until read** (P4.6's aux gate was wrong three times before it was right).
- **A zero needs a positive control.** §4.8 read as a pass for want of one.
- **Arming a writer is not arming a producer** (§5, this session's own error).
- **A readiness disclosure must get LOUDER as configuration gets worse** (F12/F15).
- **Fresh child interpreter per scenario** — `get_inference_engine` is `lru_cache`d and
  `FeatureExtractor` resolves flags **at construction**.
- **Never `gen_pki.sh`** to rotate anything — it mints a new root. `reissue_leaf.sh`, or the new
  `reissue_crl.sh`.
- **Never probe or time through `train_model_v5.py`** — `--stage clean` clobbers the deployed v5,
  `--stage calib|adv` clobbers six deployed artefacts. Use a backup + EXIT trap, and **never pair
  `&` with `run_in_background`** (it kills the trap silently).
- **Never fp16 the v6 aux gate.**
- **An md5 moves or an artefact drifts → STOP, change nothing further, report.**

---

## §9 — STUCK PROTOCOL

If a check fails, **that is the finding** — report it with the failure in full and move on to the
next item. Do not repair a red by relaxing what it asserts.

If closing an item would require a promotion, a re-tune, or a relaxed test that §0 did not
authorise: **do not do it.** Put it to the user with both sides measured.

If an approach is not converging after two honest attempts, stop and report what was tried and
what it showed. Three sessions of this project were saved by a negative result written down
plainly, and none by a third attempt.

---

## KICKOFF PROMPT FOR THE FRESH SESSION

> Read `P48_PLAN.md` and execute it in order. Start with §0 — ask me the three decisions and wait
> for my ruling before touching anything; then close §4's open findings, which need no ruling.
> This is PURE WORK: no board, no BTNU, no capture campaign. Do not run P5.
