# RESUME PROMPT — paste the block below into a fresh session

Updated **2026-08-09** after the **live-traffic gaps G1–G4 were closed**. Keep this file updated
when the state changes; it is the one thing that has to be right for a cold start.

> ## THE BACKLOG HAS NO UNBLOCKED WORK LEFT — G1–G5 CLOSED 2026-08-09. Deliverable: **`LIVE_GAPS_CLOSURE_RESULT.md`**
>
> The two pure-work items the standing goal opened are **closed the same day**, along with the two
> hazards it logged **and the pre-existing suite failure**. Offline only — no board, no human
> press, no retraining. **SUITE 773 passed / 0 FAILED** (761 + **12 ADDED**; none deleted,
> skipped, xfailed or relaxed) — **the first 0-failure full-suite run in the written record**.
> Five md5s unchanged. **NOTHING PROMOTED, no `setx`, no committed number recomputed, I5 held.**
>
> **G5 — the docstring guard is fixed, and the plan's "out of scope" was the wrong call** against
> the session's rule (close everything that needs no hardware).
> `test_no_unlabelled_verification_disabling_call_remains` fired on **prose** — a docstring
> describing a *closed* defect. Fixed by the third route the §3 session itself named:
> `_docstring_line_numbers()` exempts **docstring lines only**, never all string literals (a
> non-docstring string can be `eval`'d or shelled, so that version widens the hole). **Both
> previously-rejected fixes stay rejected.** Positive control: a real `verify=False` *directly
> below* an exempted docstring is still caught. Negative control: the motivating file scans clean,
> and the test fails if that prose is ever deleted.
>
> **G1 — the four dashboard payloads are RETRIEVED: 4×200 in three configurations**, each in its
> own interpreter because the band, the persist flag and the front-end are each resolved once
> inside `@lru_cache(maxsize=1)` singletons. **The 200s mean something because the same four
> endpoints WITHOUT a token return 4×401 in all three modes.** A: deployed, queue 0 (correct).
> B: SYNTHETIC `benign_vripple_s1.0` → **178/2048**, reproducing item (4)'s Gate A2 exactly, so
> the zeros are interpretable. C: the 25 committed REAL captures through an **armed** band →
> **0 rows**. `mints == 1` everywhere.
>
> **AND THE COMMITTED DIAGNOSIS WAS INCOMPLETE — carry the token is only HALF the rule.**
> `TOKEN_TTL_SECONDS = 900` (`core/zerotrust/auth_engine.py:32`) against a **2116 s** gap
> (auth 13:20:15 → probe 13:55:31) means a **carried token had been expired for 1216 s**. The
> payloads were unreachable by *either* route. **The rule is CARRY AND REFRESH**, and the refresh
> must fire before `exp` — `/auth/refresh` needs a still-valid token, so refresh-on-401 is already
> too late. And the committed `live_traffic_run.py` — which *does*
> carry `hdrs = bearer()` (`:477` → `:707`) — **reproduces the 4×401 by EXPIRY** on any run over
> 15 minutes; the `dev_live_p3_probe` re-mint fallback that also fired is in **no tracked `.py`**.
> **Two independent failures, one of them still in the tree.**
> §5.4's three UI guarantees are now **OBSERVED in a payload**, not a code reading.
>
> **G2 — Q1 YES, Q2 NO, and the second half corrects the live run.** The faithfulness gate passed
> **exactly** (775 windows, 770/4/1, allow 770 / block 5, every `margin_min`/`margin_median` at
> 6 dp, alert stream and both dedups reproduced), so the per-window arrays *are* what was served.
> **All 5 of 5 FP windows are the LOWEST-margin window of their own capture** (rank 0/31,
> `p = 3.5e-8`), and the five FP captures hold the five lowest `margin_min` ranks of 25
> (`p = 1.9e-5` — the live run's "three low-margin captures had no FP" was true but weaker: they
> are ranks 5, 6, 7). **But the band still would not have caught them:** only **1 of 5** is below
> the 0.20 bound (run17 w15, 0.0996), **0** are reachable as deployed because `decide()`
> short-circuits on `is_attack` *before* the band, and **0 of 770** benign windows fall in the
> band. **§4.4's payout stays NO**; §4.8's inertness is **extended** by 770 windows, not
> overturned. **No threshold was tuned.** Limit: n=5, one board, benign only, and the depressed
> margin may be a *consequence* of the misclassification rather than a cause.
>
> **G3/G4 — apparatus.** `v84_ila_livetraffic.tcl` now advances `START` past the highest logged
> run rather than colliding; `duplicate_run_numbers()` audits `timing.csv` and separates a
> harmless re-used number from a real collision. Throwaway queue sqlites are gitignored.
>
> **NEXT: the BATCHED PROMOTION (`PROMOTION_DECISION.md`).** Its gate was "every FUTURE_WORK item
> is worked" and that condition is now met. **The only open items are §2.6 HSM, §2.8 a second
> board and §2.9 (worth doing only if a campaign is *arm*-limited — it was not), all gated on
> money or hardware. The ESP32 leg stays out of scope.**

> ## STANDING GOAL MET 2026-08-09 — **THE BOARD SERVED THE LIVE GATEWAY IN REAL TIME.** Deliverable: **`LIVE_TRAFFIC_RESULT.md`**
>
> **25 live captures / 775 windows through the deployed path** (`v6` + `10:3` + `ZT_TRIAGE_UI`),
> **5 FP = 0.645 %, CP95 [0.210 %, 1.499 %]** — an interval that **contains both** committed
> offline figures (0.94 % and §4.8's 1.09 %). **NOTHING PROMOTED. No `setx` issued.** The new
> captures are **ADDITIONAL**: `CANONICAL_SIX` untouched, no committed number recomputed.
>
> **P0, answered by measurement:** the live path **does** apply the RAW front-end — not through
> `ZT_RAW_FRONTEND` (**still UNSET**) but through D6's *second* resolution rung,
> `ZT_BOARD_SERIAL` → `config/boards.yaml`. Measured in-process: source `"registry"`, **gain
> 0.118844, mu_dev 2859.0**. The arming was **process-scoped**; making it permanent is a
> promotion and remains the user's batched call. Trap: `get_inference_engine` /
> `get_feature_extractor` are `@lru_cache(maxsize=1)` — set the var without `cache_clear()` and
> you silently serve an **unarmed** front-end.
>
> **Two honest qualifications, and neither is smoothed.** (1) The traffic was **bursty, not
> continuous** — `v84_fpga_top.sv:317` ends in `S_DONE: ;`, so one **human BTNU press** = 2048
> encryptions ≈ 711.6 ms and then the design is inert; re-synthesis is forbidden, so no
> continuous mode can exist. Five bursts over 25.6 min. (2) The **capture harness degraded**
> while the decision path did not: good captures per arm **8/20 → 2/20 → 4/20**, overall **4.0
> arms/good**. **Mechanism NOT established and must not be asserted** — each block is a separate
> `vivado -mode batch` process, so accumulated Vivado state is not the whole story; ~25 % noise
> fits equally well. **Yield per *press* stayed 1.00** (both failure modes are caught before the
> press and cost none).
>
> **Where the time goes (P1):** `trig_to_full` **690.0 ms** (n=24) **agrees** with the derived
> **711.6 ms**; `arm_to_trig` median **9 787 ms** is **HUMAN press latency and is never quotable
> as rig throughput**; inference **1.84 ms/window ≈ 0.02 % of the cycle**. JTAG and the human
> dominate, exactly as predicted.
>
> **Reported as measured, against the committed numbers:** inference **1.84 ms vs the committed
> 1.80 ms**; and the five FPs are hard **`block`s** (770 allow / 5 block) because `decide()`
> short-circuits on `is_attack` **before** the triage band — **the band cannot soften an attack
> verdict.**
>
> **NEW FINDING — the FP windows are the LOW-MARGIN windows.** `margin_median` is
> 0.999996–0.999999 everywhere, but `margin_min` is **not** pinned: all five FPs sit in captures
> with depressed `margin_min`, including the two lowest (**run17 0.0996**, run34 0.4112). First
> live signal that an **armed** band would not be inert where it matters. **Limits, stated:**
> the JSONL keeps per-**capture** `margin_min` only, so this is a correlation, **not a per-window
> proof**; three low-margin captures had **no** FP; it is **ADDITIONAL** evidence that neither
> recomputes nor supersedes §4.8's 0/183 + 0/123; **no bar or band threshold was changed** (I5).
> Per-window pairing needs an offline re-score — **future work, not done.**
>
> **P3 is PARTIAL — the ONE objective this session did NOT meet.** The four dashboard payloads
> were **never retrieved**: `dashboard_live` is **4×401**. Auth **is** enforced live (of four
> logged HTTP requests only `GET /health` was served unauthenticated, 200 / 0.87 ms) — that part
> is a finding. **The probe's own auth was broken, and the first diagnosis was WRONG:** it is not
> the out-of-process ephemeral-CA story (true of a second process — a fresh `IdentityManager` does
> log `Root CA created`, and it wrote nothing: `certs/` all still stamped Aug 8 11:31, `git status
> certs/` clean). The probe **was in-process and still failed** —
> `AUTH cert_invalid: device=dev_live_p3_probe` at 13:55:31, in the same process that
> authenticated `device=nexys_a7_50t_real` with a **200** at 13:20:15. Cause: it **minted a fresh
> cert mid-run instead of reusing the token it already held**; a second manager inside one process
> is still a second root. **Rule for any future live probe: grab the token at start-up, when you
> know auth worked, and carry it.** Payloads now an OPEN FUTURE_WORK item (pure work, no board).
>
> **The triage queue is EMPTY and that IS the CORRECT outcome** — read from the run's sqlite
> after exit (`quarantine_queue` 0 rows); `ZT_TRIAGE_BAND` unset ⇒ `enqueue()` has no producer.
> **But do not read the run as silent:** the per-window alerter fired on **all five** FPs — **4
> CRITICAL FAULT** (0.89/0.55/0.94/0.66) + **1 HIGH DPA** (0.93), **3 of 5** reaching the
> websocket. `window_alerts_10_3 = 0` only means the **10:3 consensus** never tripped (5 FPs over
> 5 captures, never 3-in-10 within one). **Two alarm paths exist; only one is governed by
> `ZT_WINDOW_ALERT`. A false positive costs an operator a CRITICAL page, not a quiet queue row.**
>
> **Refuted, so it is not re-derived:** salvaged (`RECOVERED`) readbacks do **not** cause the FPs
> — run27 and run34 are FPs from **direct** captures (2/8 salvaged vs 3/17 direct).
>
> **New hazard:** blocks 1–2 both started at index 1, so `timing.csv` holds **40 rows over run
> numbers 1–20 with duplicates** while the consumer's `seen` set is keyed on run number.
> **Audited clean** (25 distinct good arms, 25 CSVs, 25 JSONL rows) — but that was **luck**.
> Always start a new block at a disjoint index.
>
> ~~**NEXT** … the backlog is **5 open, not 3** … do those two first~~ — **DONE 2026-08-09,
> `LIVE_GAPS_CLOSURE_RESULT.md`: both pure-work items and both hazards are closed. The backlog is
> back to 3 open, all gated on money or hardware, and the batched promotion IS now the only thing
> left.** The ESP32 leg was explicitly out of scope.
>
> ---
>
> ## §3 CLOSED 2026-08-08 — THE V7 PROGRAMME IS A **NO-GO**.
>
> Deliverable: **`V7_PROGRAM_PLAN.md`**. **No v7 was trained** — planning and measurement
> only. Five md5s unchanged, `verify_v5_gates.py` **10/10**, `ep2_guard.py` **ALL FIVE
> UNCHANGED**, **NOTHING PROMOTED**.
>
> **Suite reads 761 passed / 1 failed, and that failure is PRE-EXISTING AT HEAD — not a
> regression, and not fixed here.** It reproduces on a stashed clean tree at `cf0bf2e`;
> this session touched only Markdown while the guard scans `git ls-files "*.py" "*.sh"
> "*.ps1"`. `test_no_unlabelled_verification_disabling_call_remains` matches a **docstring**
> at `tests/security/test_pki_issuance.py:11` that *describes* the closed
> `tls_insecure_set(True)` defect. §2.7's "762 / 0" was recorded in good faith — the guard
> enumerates **tracked** files, and that test file was created by §2.7 P5 in the same
> commit, so a run made before `git add` could not see it. **Reported, not landed:**
> relaxing the regex edits a security gate and inserting `dev-only` defeats the guard by
> keyword on prose about a *closed* defect. **Do not "fix" it by either route.**
>
> **NEXT: the BATCHED PROMOTION (`PROMOTION_DECISION.md`), then live traffic — last.**
> There is no pure-work item left in §2 or §3; §2.6 / §2.8 / §2.9 all need money or hardware.
>
> **The premise correction is the finding, and it must not be rediscovered.** Of the three
> deficits attributed to the frozen v5 CNN base, **two hold and one does not**:
> the **acc8 0.9978 ceiling** ✅ (structural — the aux gate is an OR-term and can only
> *subtract*, ledger §1) and **markov's confident misses** ✅ (measured — 1068–2517 gate
> units below threshold, `MARKOV_CONFIDENT_MISS_RESULT.md` §5). But the **AM-CPA
> d0.05–0.08 headroom is NOT a base limit** — `V6_AUX_GATE_LEDGER.md` §3 and
> `AUX_TAIL_OBJECTIVE_RESULT.md` §7 attribute it to the **aux head class**, and a tree
> score provably clears all three bars **on the frozen 88 dims**. **Therefore
> `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6's "aim at d0.05–0.08" does not transfer to a base
> retrain** (it was written for the *aux* retrain); its *unit* — window rate, not trace rate
> — does. AM-CPA is a **no-regress guard** for any v7. **Never restate the head-class limit
> as a feature-space collision** (ledger §2.3).
>
> **Compute was measured and is NOT the obstacle.** CPU-only (TF 2.21,
> `list_physical_devices('GPU')` → `[]` on native Windows). Stage-1 epoch **25.1 s** at the
> real shapes (22 740 × 100 × 88, batch 256, 89 steps); full base retrain **≈48 min**;
> re-validation battery **≈1.0 h**; one iteration **≈1.8 h**; a 16/25-iteration programme
> **≈24–29 h / 37–45 h**. WSL2 **is** installed (v2, `/dev/dxg` + `libcuda.so` present,
> GTX 1050 Ti, driver 582.66, CUDA 13.0) — but the only distro is `docker-desktop` (no
> Python, no CUDA TF) and the 1050 Ti is **Pascal** against CUDA 13.x. Reported; **nothing
> proposed**.
>
> **The NO-GO is on value, not compute.** Two mechanisms survive §5 — **M1** (open-set
> curriculum for the *base's own* UNKNOWN head) and **M2** (class-spread / calibration
> shaping in the **stage-1** objective) — and both are narrow: M1 buys claim strength on a
> metric that is explicitly *not a miss*, M2 buys the single-trace customer on a family
> already at **0.9959** under the deployed 10:3 consensus, and acc8 is **3 synthetic traces
> in 3 200**, inside its own noise and *inverted* on real silicon. Nine other proposals are
> disqualified, each naming the §5 entry it collides with. Feature contract: **branch A
> (keep 88)** recommended, B's blast radius enumerated. Bars and a five-way KILL are
> **PROPOSED, never applied** (invariant 7).
>
> **If you overrule it, do M1 ALONE — 2 iterations ≈ 3.6 h**, with the VRIPPLE kill checked
> on the first candidate. The kickoff prompt is §6.1 of the plan.
>
> **NEW TRAP, and it is the dangerous one:** `models/train_model_v5.py --stage clean`
> **overwrites `models/trained/zerotrust_ai_v5.h5`** (`:292-294`) — the frozen v5 core of
> the live v6, invariant 3's `ED267812…`. That is a **different and worse** clobber than
> invariant 10's `calib|adv` six-artifact one. **Never time or probe through the driver
> script**; build with `build_model_v2` on a scratchpad `V2Trainer` and never call `.save()`.

---

> ## §2.7 PRODUCTION CA CLOSED 2026-08-08 — P0–P6 ALL LANDED. **NO PURE-WORK ITEM REMAINS IN §2**
>
> Result: **`PRODUCTION_CA_RESULT.md`**. Plan was `PRODUCTION_CA_PLAN.md`.
> **NOTHING PROMOTED, no `setx`, five md5s unchanged, suite 762 passed / 0 failed**
> (700 + **62 ADDED**; none deleted, skipped, xfailed or relaxed) — **and 762 / 0 with
> `ZT_PKI_STRICT=1` as well**.
>
> **The headline: the production-CA migration is now a CONFIGURATION change, not a code
> change.** `GATEWAY_CA` / `GATEWAY_CERT` / `GATEWAY_KEY` / `ZT_PKI_CRL` / `ZT_PKI_STRICT`,
> all unset by default and byte-identical to before when unset.
>
> **P0 — the backlog's headline claim was FALSE.** "`certs/ca.key` is in the repo" —
> `git ls-files certs/` returns only `.gitkeep` and the log over `certs/*.key`/`*.crt` is
> empty. Swept from five sites. **This is not a downgrade:** the key sits *unprotected on
> the host* with no custody record, there is **no commit history to audit and no canonical
> copy to destroy**, and strict mode identifies the dev root by **subject name**, not key
> identity. Two guard tests pin it, one positive-controlled against three historical phrasings.
>
> **P1 — the split posture is CLOSED.** One `resolve_trust_anchor()`, honoured by
> `uvicorn_tls_kwargs()`, `broker_config` (which previously had **no** env override at all)
> and `MTLSConfig`. Under `ZT_PKI_STRICT=1` the gateway **refuses to start** instead of
> serving HTTPS on a root its own simulator rejects.
>
> **P1 second finding — REPORTED, NOT LANDED.** `ssl_cert_reqs=CERT_OPTIONAL`: the comment
> "mTLS required on device routes" was **FALSE**. Nothing enforces a client certificate at
> the route layer — `X-Client-Cert-CN` is an **attacker-settable header** used only for
> rate-limit identity, and routes are JWT-gated. Left unchanged **on purpose**: a browser
> cannot present a client certificate to `/ui`, so `CERT_REQUIRED` would break
> `ZT_TRIAGE_UI`, the one thing actually promoted. Proposal is a separate mTLS-required
> listener for device routes — its own item.
>
> **P2 — `ZT_PKI_STRICT` is SUITE-CLEAN.** It was never the problem: the failing test was an
> unlabelled *dev-PKI* test. It now runs on an ephemeral non-dev CA and is proven **under**
> strict mode. Nothing weakened — `assert_pki_is_production_grade` and `DEV_ROOT_MARKERS`
> untouched. `promotion_suite_under_flag.json` regenerated (`pki_strict` **1 failed → 0**,
> targeted **283 / 0**, target list widened 9 → 13 files). **The flag still stays UNSET** —
> suite-clean is not a promotion; there is no real CA to point it at. **Only ONE flag is now
> inadmissible on invariant 9** (`ZT_HSM_BACKEND`), down from three.
>
> **P3 — revocation, with a POSITIVE CONTROL.** `ZT_PKI_CRL=<path>` arms
> `VERIFY_CRL_CHECK_LEAF`. `device_002` revoked ⇒ **REJECTED**; `device_001` still connects;
> **and `device_002` connects again with the CRL withheld** — the arm that makes the other
> two mean anything. `CHECK_LEAF` not `CHECK_CHAIN` (CHAIN needs a CRL for *every* CA in the
> path, and the chain is root → intermediate → leaf). Unloadable CRL raises, not warns.
>
> **P4 — `check_pki()` is a CORE readiness check.** Real `not_after` + days-remaining,
> 30-day warn, absent PKI stays ok, malformed fails visibly. An expired certificate now makes
> `--check` exit non-zero — **a deliberate semantic change, tested in both directions.**
> Also on `/metrics`.
>
> **P5 — `gen_pki.sh`:** name constraints, **90-day** leaves, CRL emission. D4 SAN and split
> EKUs kept, `pathlen:0` verified not re-added. **Positive-controlled:** a leaf minted with
> the **real intermediate key** for `evil.example.com` is rejected, `permitted subtree
> violation`. Device SANs moved to `<id>.ztiot.local`; **CN unchanged**, so every identity
> assertion still passes.
>
> **P6 — C2 RECOMMENDED** (managed private CA, ~$400/mo), C3 layered on later. The reason is
> **staffing, not price**: a one-person offline-root ceremony is the paperwork of custody
> without the security. Costed table in `docs/PKI_PRODUCTION.md` §Options. Still open: the CA
> itself, automated re-enrolment, OCSP.
>
> **SUITE TRAP:** the two `test_single_latency_under_target` tests are wall-clock and
> **load-sensitive** — they fail if anything runs concurrently with pytest. Run the suite alone.
> (E3, 2026-08-09: those two items come from **one** definition, doubled by
> `test_ai_defense.py`'s star-imports. The family is **five** definitions and now carries a
> `wallclock` marker — `pytest -m "not wallclock"` — but deselecting a latency bar leaves it
> unmeasured, so the rule is unchanged: run the suite alone.)
>
> ~~**What is next:** §2.6 (HSM), §2.8 (second board) and §2.9 are all gated on money or
> hardware. The remaining pure work is the **§3 research row**; then the **batched
> promotion**; then **live traffic, last**.~~
> **STALE. The user re-set the order 2026-08-09 (evening) to six parts: P1 easy sweep → P2 FP +
> accuracy → P3 dashboard + alerts → P4 batched deployment → P5 live traffic again → P6 ESP32.
> The authoritative tracker is the table at the top of `FUTURE_WORK.md`; work the first unticked
> part and never re-open a ticked one.**

> ## ITEM (4c) CLOSED 2026-08-07 — CAPTURE REPAIR, **GOAL MET 3/3**
>
> Result: **`ATTACKED_CAPTURE_RESULT.md` §11**. Evidence
> `vlsi/reports/repair_runs_census.json`, `vlsi/reports/repair_runs/`
> (`run15.csv`, `run19.csv`, `recovery.csv`).
> **NOTHING PROMOTED, five md5s unchanged, band NEVER armed, suite 700 passed /
> 0 failed** (684 + **16 ADDED**; none deleted, skipped, xfailed or relaxed).
>
> **THE FIX, AND IT WORKED ON SILICON.** When `Labtools 27-3176` fires the operator
> has **already pressed** and the ILA buffer is **already full** — only the JTAG
> readback failed. Item (4b)'s script then ran `program_hw_devices`, which
> reconfigures the fabric and **destroys the very data it was reading**; that threw
> away 3 of its 5 presses. `v84_ila_repair.tcl` now escalates **S1** retry ×3 →
> **S2** relink (`close_hw_target`/`open_hw_target`, no reprogram) → **S3** the
> same at 500 kHz → **S4** only then reprogram. **Arm 15 faulted and was salvaged
> via S1-retry in 2.3 s**, and its capture is fully admissible. `program_hw_devices`
> now has **exactly one call site** and a test pins that.
>
> **GOAL MET — a fully-admissible THREE exists.** `run09` (4b, direct) + **`run15`
> (4c, salvaged)** + **`run19` (4c, direct)**, each 2048 strobes splitting
> 1024/1024. `trig_to_full` **674 / 700 / 704 ms** against the item (3) derived
> campaign of 712 ms. **10 arms and 2 presses** against a budget of 20 and 12 — the
> campaign stopped the moment the third capture existed.
>
> **STILL AN ADDITIONAL SET, AND THIS MATTERS.** `CANONICAL_SIX` resolves to the
> same six files, nothing is pooled, **no committed number was recomputed**, and the
> three defective canonical captures are untouched — they are the evidence the
> defect was real. The R2 footnote remains *their* mitigation; (4c) did not repair
> them and never intended to.
>
> **GATE C4 WAS GIVEN TEETH.** A salvaged readback earns no leniency, and the bar
> alone cannot see a *subtly* mis-assembled upload that still lands on 2048 and
> 1024/1024. `family_check()` adds gap-free buffer index, contiguous 1024/1024
> phase and 512×4 group blocks, 256 `dbg_ctxor` values and `dbg_sample` within ±4
> SD — and **two synthetic captures that PASS `admissibility()` are rejected by
> it** in the test suite. `run15` sits between `run09` and `run19` on every axis.
>
> **§2.2 WAS NOT BUILT, DELIBERATELY.** Pre-triggering did not disappear once §2.1
> landed — it got **worse (6 of 10 arms, vs 4 of 12)**. But a pre-triggered arm is
> caught at arming and **costs no press**, and arms were not the binding
> constraint (16 left against 11 presses), so running more arms beat writing new
> recovery code for the only board the project has. It is **carried in
> `FUTURE_WORK.md`, not closed** — including the unexplained clustering.
>
> ## ITEM (4b) CLOSED 2026-08-07 — LOOSE ENDS
>
> Result: **`ATTACKED_CAPTURE_RESULT.md` §10**. Evidence
> `vlsi/reports/attacked_capture_s3_confound_curve.json`,
> `repair_runs_census.json`, `vlsi/reports/repair_runs/`.
> **NOTHING PROMOTED, five md5s unchanged, band NEVER armed, suite 684 passed /
> 0 failed** (671 + **13 ADDED**; none deleted, skipped, xfailed or relaxed).
>
> **R3 — THE §4.3 CONFOUND IS CONFIRMED, AND ITS STATED MECHANISM WAS WRONG.**
> Dropping window 0 of every capture-phase takes the notable count **3 → 0** with
> nothing new appearing. Position 0 is distinguishable from the rest of its phase
> in **both unprotected** cohorts (p **0.0052** / **0.0011**) and in **neither
> masked** one (0.16 / 0.36) — the masked phase has **no material margin dip at any
> position**. The curve is a **step**, not a decay. **It is NOT `S_WARMUP`:** the
> RTL runs `S_WARMUP` before *both* phases (`v84_fpga_top.sv:305-309`) and it
> leaves no mark on phase 1. Measured bracket **10.2 µs < τ < 44.5 ms**. The
> physical mechanism was **not instrumented and is not claimed.** Caveat kept in
> the open: unprotected position 13 also dips (0.761) and is not at a campaign
> start, so a pure position-0 story is an approximation.
>
> **R1 — THE CENSUS REPAIR FELL SHORT. 12 arms → 1 admissible, target was 3.**
> `run09` is clean (2048 strobes, 1024/1024) and corroborates the item (3) cadence
> (`trig_to_full` 674 ms vs derived 712 ms). **No fully-admissible six exists, and
> the R2 footnote is the mitigation** — the plan named this an acceptable close.
> `run09` is an **ADDITIONAL** capture: it does not join, replace or dilute the
> canonical six, and no published number is computed on it. 3 of the 5
> press-requesting arms were lost to **RO-EMI readback corruption**, which no
> script change touches.
>
> **TWO NEW APPARATUS FACTS, both cheap and both worth reusing.** (1) **`count > 0`
> at arming ⇒ the capture is arithmetically doomed to 1024/1023** — the
> trigger-position null already holds one of 2048 slots, so skip the arm *before*
> asking for a press (4 arms skipped free this way). (2) **A `FULL` on the first
> poll after arming MUST be re-read after a settle** — a genuine FULL cannot
> survive a reprogram, so an immediate read is the *status cache* (§4b), and two
> arms were wrongly condemned by it. (3) **Vivado `-log`/`-journal` must come
> BEFORE `-tclargs`** or they land in `argv` and silently break
> `CORE_REFRESH_RATE_MS`.
>
> **R2 — FOOTNOTE SWEEP DONE, 10 sites.** `CANONICAL_SIX` **unchanged** and
> test-pinned; **no committed number recomputed**; the three defective captures
> untouched on disk. One real correction: `TRIAGE_BAND_LIVE_RESULT.md` claimed the
> canonical six all split 1024/1024, which is false for three of them.
>
> **OWED TO THE USER:** 7 of the 12 arms never asked for a press, so the true cost
> was **5 presses**. Whether to authorise more board time is their decision.

> ## ITEM (4) IS CLOSED — NEGATIVE, 2026-08-06
>
> Result: **`ATTACKED_CAPTURE_RESULT.md`**. Evidence
> `vlsi/reports/attacked_capture_s1_control.json`,
> `attacked_capture_s3_phase_split.json`, `board_scan_20260806.txt`.
> **NOTHING PROMOTED, five md5s unchanged, band NEVER armed on the host, suite 671 passed /
> 0 failed** (659 + **12 ADDED**; none deleted, skipped, xfailed or relaxed).
>
> **THE ATTACKED CORPUS STAYS EMPTY, AND THE REASON IS STRUCTURAL, NOT BUDGETARY.**
> `v84_fpga_top` has **exactly three inputs** — the onboard oscillator (E3), CPU_RESETN (C12)
> and BTNU (M18). No switches, no PMOD, no external clock, no exposed core rail. So **no
> disturbance can enter the design at all** without re-synthesising the patent-evidence
> bitstream, which is forbidden. BTNU mid-campaign is a **verified no-op** (sampled only in
> `S_IDLE`, `v84_fpga_top.sv:239`); thermal and supply are honest **stress** on the VRIPPLE
> axis, not attack; RO-EMI disturbs the **instrument**, not the AES; EM / voltage / clock
> injection **needs gear**. **Gate A1 is recorded NOT-MET-WITH-CAUSE** under plan §3's own
> escape clause — no stimulus was manufactured and no benign stress was relabelled.
> **Procurement P1–P4 in §6**; **P1 or P2 alone makes this a one-session job**, because S1
> and the scoring path are now banked.
>
> **GATE A2 PASS — the positive control §4.8 never had**, at the **deployed** band
> `(0.0, 0.20)`, not §4.8's degenerate 1.01: SYNTHETIC `vripple_s1.0` **178/2048**
> quarantined, **178 queue rows, 88 features persisted**, null cohort `benign_plain`
> **2/2048**. §4.8's zero is now *interpretable* instead of possibly a dead producer.
>
> **REAL SILICON, unprotected (TVLA |t| 8.94) vs masked (2.44): NOT SEPARABLE.**
> Mann-Whitney p **0.967** / **0.724**. 3 of 240 windows are not a confident `NO_ATTACK`, all
> 3 in the unprotected phase — **and all 3 are the FIRST window of their capture**, i.e. the
> `S_WARMUP` / RO-settling transient. **That is not leakage detection**, and the check is
> computed in the evidence, not asserted in prose. The **raw** regime saturates (every window
> UNKNOWN at margin exactly 1.0 in both phases) — reported, and vacuous for this question.
>
> **FIRST real-silicon window ever to land in the band: 1 in 240** (margin 0.098,
> `timed_runs/run11` w0). §4.8's inertness now has a **floor**, not a zero. **Band NOT
> re-tuned** (I5).
>
> **CENSUS DEFECT, found here: 3 of the CANONICAL SIX** (`run01`, `run08`, `run11`) are 2048
> rows but **2047 strobes, 1024/1023** — the ILA trigger-position artefact item (3) rejected
> three arms for. Every consumer filters `dbg_strobe == "1"`, so **no committed number is
> materially affected**, but **footnote `n` whenever the six are quoted**.
>
> **NEW APPARATUS TRAP:** the **first** `get_hw_targets` after a cold `connect_hw_server`
> returns EMPTY (`Labtoolstcl 44-199`). The second attempt found the board. **Retry before
> declaring a board absent.** Board leg verified alive (`210292B578F2A`, `xc7a50t_0`), so
> **A3 is N/A because S0 stopped the campaign, not because the board was missing.**

> ## ITEM (3) IS CLOSED — QUEUE VOLUME ANSWERED, 2026-08-06
>
> Result: **`QUEUE_VOLUME_RESULT.md`**. Evidence `vlsi/reports/campaign_cadence.json`,
> `queue_volume.json`, `timed_runs_validation.json`, `vlsi/reports/timed_runs/`.
> **NOTHING PROMOTED, five md5s unchanged, suite 659 passed / 0 failed** (644 + **15
> ADDED**; none deleted, skipped, xfailed or relaxed).
>
> **The cadence, DERIVED exactly from the committed RTL** (the FSM has no data-dependent
> stalls, so the period is a constant of the source): **8 688 cycles/encryption =
> 347.52 µs**, **2 877.5 strobes/s**, **44.96 windows/s** at stride 64 →
> **3 884 669 windows/board/day**; a 2048-strobe campaign is **711.6 ms**. Always labelled
> **HARNESS CADENCE (REAL silicon, UART-throttled test wrapper)** — 99.63 % of the period
> is UART wait. **Never quote it as the fielded cadence.**
>
> **VALIDATED ON THE BOARD to 0.9 %.** ILA `STATUS.SAMPLE_COUNT` fill-rate fit
> **2 850.7 strobes/s**, r² **0.9989** (supporting fit 2 898.5) vs derived 2 877.5.
> 16 arms → 5 admissible; every corrupted/inadmissible arm reported, none dropped.
> `G2` *as literally written* fails at 7.41× **because `arm→full` contains the operator** —
> excess 4 558 ms vs **measured** reaction 4 781 ms. **The derivation was not adjusted.**
>
> **The plan's own §3 estimate (607.6 µs) was WRONG and the derivation won.** `uart_tx.busy`
> is a *register*, so `ready` is still high the cycle a byte is accepted; the FSM fires
> again and **frame[1], frame[3], frame[5] are dropped**. 4 of 7 bytes reach the wire ⇒
> **4 byte-slots, not 7**. **RECORDED, NOT FIXED** — fixing it means re-synthesising the
> patent-evidence bitstream. No committed evidence is affected (ILA path is independent,
> all captures came over JTAG), but **do not revive the UART readout without fixing it**.
>
> **THE FINDING IS NEGATIVE AND IT IS THE DELIVERABLE.** At that cadence the queue takes
> **25 911** (benign_mixture) / **180 443** (vripple) items/board/day ⇒ **no plausible
> continuous cadence is adjudicable**; even the repo's own `interval_s=0.05` default is
> 3–4 orders of magnitude too fast. The decision-relevant number is the **inversion**: at a
> **20 items/board/day** budget, poll at most **1 window per 28.8 s** (mixture) /
> **200.7 s** (vripple) / **86.4 s** (REAL 95 % upper bound). Band **NOT re-tuned** (I5).
> **SAMPLING vs BATCHING vs SLOWING THE POLL IS THE USER'S OPEN CHOICE — put to them,
> deliberately not made.** Not load-bearing for safety: real queue rate is **0**.
>
> **THREE INSTRUMENT TRAPS for item (4)** (all apparatus, none RTL): the property is
> **`STATUS.CORE_STATUS`**, not `CORE_STATUS`; **`STATUS.SAMPLE_COUNT` is frozen between
> refreshes** — set **`CORE_REFRESH_RATE_MS 10`** before arming; and the ILA **stores its
> trigger-position sample** (`dbg_strobe=0`), giving 2048 rows at **1025/1023** — 3 captures
> died this way. Yield was **31 %**: budget **~3 arms per good capture**.
>
> **TIDY-UP PASS, same day (`1514c1b`, `9be95b0`).** `validate_timed_runs.py` had no
> argparse — it swallowed argv silently and overwrote its tracked evidence JSON on every
> invocation. It now takes `--out` and `--check` (recompute + diff, no write), and a 15th
> test runs `--check` in a subprocess so a stale evidence file fails the suite. Both
> `campaign_cadence.json` and `timed_runs_validation.json` were re-verified as
> **byte-identical** to what `e2a810b` committed. **Suite baseline is now 659.**
>
> **VERIFIED GREEN 2026-08-06 (re-run, not quoted; suite baseline now 671 after item (4)):**
> suite **659 / 0** at the time of item (3), `verify_v5_gates`
> **10/10**, `verify_g10_pjdl_closure` **PASS** (1.0000/1.0000), `verify_workstream_d`
> (no `--fast`) **PASS all checks**, `gateway --check` **ready: true**, five md5s unchanged.
> Flags: `ZT_MODEL_VERSION=v6`, `ZT_TRIAGE_UI=1`, `ZT_WINDOW_ALERT=10:3`; band, raw
> front-end and board serial **unset**. The only non-pass anywhere is **G2-literal**, which
> is apparatus-limited and deliberately recorded as FAIL-with-cause.
>
> **Postgres / MQTT / InfluxDB / Redis are all down on this host** (`require_services:
> false`, so readiness still passes). Fine for dev — **live traffic needs all four up**, and
> that has never been exercised.
>
> ~~**NEXT: item (4), the ATTACKED-BOARD capture**~~ — **DONE, see the top box.** It closed
> at task S0 with a negative finding; the board-time budget in `QUEUE_VOLUME_RESULT.md` §8
> was never spent, and stays valid for whenever P1/P2 gear arrives.
>
> **NEXT: §2.7, the production CA.** No plan is committed for it yet — write one first
> (`feedback_plans_live_in_repo`).

> ## boards.yaml IS FIXED — D6's REGISTRY LOADS FOR THE FIRST TIME (2026-08-06)
>
> `BOARDS_YAML_FIX_PLAN.md` executed in full; evidence `vlsi/reports/boards_yaml_fix.json`.
> Two files changed, both config/test: `config/boards.yaml`,
> `tests/unit/test_board_registry.py`. **No model, no training, five md5s unchanged.**
>
> The entry now points at `vlsi/reports/frontend_calibration.json` (it had pointed at the
> **RF gate report**, whose constants are nested under `front_end` ⇒ `KeyError: 'mu_dev'`),
> and is keyed on the **real JTAG serial `210292B578F2A`** — recorded at
> `vlsi/sca/v5rs_bridge.py:104`, nothing invented. `nexys-a7-50t-dev` is kept as an **alias**
> on the same file, so both spellings resolve; two plain YAML keys, **zero code change**.
> The old comment claiming "no hardware serial is recorded anywhere in this repository" was
> **false** and is what let the defect sit.
>
> Measured, child-process scoped, both keys: `raw_frontend_error` **`KeyError: 'mu_dev'` →
> `None`**, active **false → true**, `gateway --check` **rc 1 / `ready: false` → rc 0 /
> `ready: true`**, targeted suite under the flag **217 passed + 1 failed → 221 passed + 0
> failed**. Full suite **641 → 644 passed / 0 failed**; `verify_workstream_d.py` **4/4** with
> `describe_baseline` diffs **`[]`**. Total rose 218→221 because **3 tests were ADDED** —
> none deleted, skipped, xfailed or relaxed. The decisive one is
> `test_every_shipped_board_calibration_actually_loads`: **D6's test asserted the file
> EXISTED, never that it OPENED**, which any JSON in the repo satisfies.
>
> **NOTHING PROMOTED. `ZT_BOARD_SERIAL` is still UNSET, no `setx` was run.** What changed is
> its classification: it is **no longer inadmissible on invariant 9**, and is now HOLD for
> the reason that was always the real one — on this board-less host a working registry means
> it *applies* the front-end (benign FP 0.0000 → 1.0000) instead of failing closed. It is
> promotable on a host wired to board `210292B578F2A`, i.e. at item (3)/(4).
>
> **NEXT: item (2)'s go/no-go, below, is STILL OPEN.**

> ## ITEM (2) IS CLOSED — THE USER ANSWERED (a) PROMOTE NOTHING, 2026-08-06. READ THIS TOO
>
> **`PROMOTION_DECISION.md` is in front of the user and NOTHING WAS PROMOTED.** No `setx` was
> run; every measurement was a child process with the flag in its own env. Five md5s
> unchanged. Evidence: `vlsi/reports/promotion_flag_probe.json` (12 scenarios) and
> `vlsi/reports/promotion_suite_under_flag.json` (the admissibility check). All SYNTHETIC.
>
> **The recommendation is to promote NONE of the eight unset flags.** Five need hardware or
> infrastructure that does not exist; the triage pair is measured **inert** on real silicon
> (0/183 offline, 0/123 live); `ZT_ALERT_CHANNELS=websocket` is a measured no-op.
> **A batch that promotes nothing is the outcome, not a stall.**
>
> ~~**Three flags are inadmissible on invariant 9 alone**~~ ~~**TWO, as of the boards.yaml fix
> above**~~ **ONE, as of 2026-08-08 (§2.7 P2)** — with the flag present in the shell (which is
> what `setx` does, pytest included): only `ZT_HSM_BACKEND=pkcs11` still regresses, giving
> 1 failed + 25 errors. ~~`ZT_PKI_STRICT` fails `test_mtls_handshake_simulation`~~ — **fixed:
> that test was an unlabelled dev-PKI test, now runs on an ephemeral non-dev CA and is proven
> UNDER strict mode; full suite 0 failed with the flag set.** `ZT_BOARD_SERIAL`'s
> monitoring-test failure was the mis-pointed registry and is **fixed**. **`ZT_TRIAGE_BAND` + `ZT_TRIAGE_PERSIST` pass
> the FULL suite, 641 passed** (control 641 too) — so if the user says "arm the band", the
> precondition evidence already exists.
>
> **A REAL DEFECT WAS FOUND HERE — and is now FIXED (2026-08-06, the box above).**
> `config/boards.yaml` had never loaded: its only entry pointed `nexys-a7-50t-dev` at
> `v5rs_raw_frontend_zerotrust_ai_v6.json`, the **RF gate report** ⇒ `KeyError: 'mu_dev'`,
> `gateway --check` **ready false**. Repaired ahead of item (3) on the user's instruction.
>
> **Three doc corrections to carry:** (1) `describe()` is **not** a complete flag audit —
> `ZT_PKI_STRICT` and `ZT_ALERT_CHANNELS` change behaviour and appear in neither it nor
> readiness. (2) "unknown alert channel ⇒ startup abort" is true of `--serve` and **false of
> `--check`** (measured `ready: true` with a bad value). (3) ~~`ZT_PKI_STRICT` leaves uvicorn
> TLS serving the dev root while `hw_sim` refuses it — a split posture.~~ **CLOSED 2026-08-08
> (§2.7 P1): all three anchor-loading sites honour strict mode; the gateway now refuses to
> start rather than serving. `check_pki()` also means `--check` is no longer silent on PKI.**
>
> **ANSWERED 2026-08-06 — (a) PROMOTE NOTHING YET.** The user's ordering, now explicit and
> recorded at `PROMOTION_DECISION.md` §10: **work every remaining `FUTURE_WORK.md` item and
> land its fixes FIRST → then promote and deploy as one batch → then live traffic, last.**
> The gate on the batch is "FUTURE_WORK is worked", not each flag's own §9 gate. All eight
> flags stay UNSET; `ZT_TRIAGE_UI=1` remains the one authorised exception.
> **NEXT: close-out item (3), queue volume — now OPEN, see the box at the top of this file
> and `QUEUE_VOLUME_PLAN.md`.**

> ## §3.1 REMAINDER IS CLOSED — AND THE LEAD'S PREMISE WAS FALSE. READ THIS FIRST
>
> **`_v5i16b_g3fz_ep2` does NOT fail G3.** The "misses by 0.0067" figure that justified a
> whole planned fine-tune was an artefact of a comparison table that (1) compared ep6 at
> `eval_seed 20260714` against ep2 at `20260702`, and (2) quoted the **pre-amendment legacy**
> PGD key. `verify_v5_gates.py:104` has read `evasion_success_rate_detection` since the
> user-accepted 2026-07-21 amendment, and ep2's stored report carries `null` there — the
> number the gate actually judges **had never been measured**.
>
> Measured at the common seed on the committed gate: **ep2 0.1100 vs deployed ep6 0.1233,
> bar ≤0.21.** ep2 passes and beats the deployed model. **The fine-tune was NOT run** — there
> was nothing to recover. ep2 screens **10/10 gates + PJDL 12/12 unmodified**.
> No bar, metric, generator or test was changed. Suite **641 passed / 0 failed**, four
> verifiers green, five md5s unchanged.
>
> **NOT ADOPTED, and not a recommendation to adopt.** ep2 is v5-lineage; the deployed model is
> v6 = frozen-v5 core + raw88 StopGradient aux gate. Adoption re-bases the core the aux gate
> was calibrated against ⇒ `graft_aux` rebuild + full v6 battery + real-silicon re-check.
> Separate, later decision. **No base-model lead remains open.**
>
> **Correction to carry:** "ep2 degrades nothing except the binding gate" is too strong. It is
> also slightly worse than ep6 on G5 open-set (0.9750/0.9842), G5 thermal (0.9367/0.95), G6
> σ=0.4 (0.8104/0.8229), ECE (0.0040/0.0028) and two low-severity VRIPPLE cells — all clearing
> their bars wide. **Rule learned: quote no metric without its `config.eval_seed` AND its
> metric key, and re-derive the incumbent's number in every candidate screen rather than
> citing a committed report.**
>
> **CLOSE-OUT ORDER — set by the user 2026-08-03:**
> (1) ~~ep2 fine-tune~~ ✅ · (2) ~~the batched promotion decision~~ ✅ **CLOSED 2026-08-06,
> answer (a) promote nothing yet** · (3) **queue volume (one timed board campaign) — NEXT** ·
> (4) **an ATTACKED board capture** · (5) **the ep2→v6 re-graft — OPTIONAL, no compulsion** ·
> (6) **live traffic in real time, LAST**.
>
> **The user's batch rule, restated 2026-08-06:** every remaining `FUTURE_WORK.md` item gets
> worked and fixed *first*; the promote-and-deploy batch happens *after* that and *before*
> live traffic. So (3), (4) and the §2.6/§2.7/§2.8 items are all upstream of the batch.
>
> **Item (4) is the one significant evidence gap that money does not block.** Every real
> capture in this project is **benign** traffic. The band, the queue and the adjudication path
> have never seen genuinely ambiguous **real attack** traffic — every row that exercised them
> was SYNTHETIC. The board is already in hand. Kept separate from (3), not folded into it.
>
> **Item (5) is an experiment, not a commitment:** rebuild v6 on the ep2 base instead of ep6
> and see whether anything moves. Expected value is low — the gain is +0.0022 acc8 (~9 traces
> in 4000) — and the reason to run it is that the aux gate is inert on nine of ten novel
> vectors, so nobody knows what a re-based core does to the one it carries. **Pre-registered
> KILL: stop the moment d0.10 < 0.90 or any AM-CPA blocker fails.** Dropping it entirely is an
> acceptable outcome, not a loose end. **The user holds the full kickoff prompt outside the
> repo — ask for it rather than reconstructing it.**
>
> **§2.5 strict PJDL was RETIRED 2026-08-03** on the merits: the deployed v6 measures PJDL
> **1.0000 / 1.0000**, so the 0.857 problem `feature_version=3` was written to solve no longer
> exists, and fv3 would break the 88-dim contract for nothing.
>
> **§2.6 HSM / §2.7 CA / §2.8 fleet stay listed as OPEN** by the user's explicit choice — they
> need money and hardware, not sessions, and leaving them visible keeps the status table from
> understating what is genuinely missing. Do not quietly retire them.

> ## §4.8 IS ALSO CLOSED — BACKGROUND FROM THE PREVIOUS SESSION
>
> §3.2-1, §3.2-2, §3.1, §3.2-3 closed 2026-08-01/02, and **§4.8 closed 2026-08-02**
> (`TRIAGE_BAND_LIVE_RESULT.md`; L1 `8620052`, L2 `b0b918e`, L3 `f3dfc7f`, L5 `fb5e509`).
>
> **THE HEADLINE: the triage band NEVER FIRES on real benign silicon.** 0/183 offline
> (CI95 [0.0000, 0.0200]) and **0/123 fresh windows served LIVE** through the armed gateway.
> Real benign margins are median **0.999999**, min **0.4395** — the whole distribution clears
> the 0.20 bound by better than 2×. Every prior band rate in the repo was SYNTHETIC. The band
> is **correct and inert**, not broken. **Do not tune it in response to this.**
>
> **NOTHING WAS PROMOTED.** `ZT_TRIAGE_BAND` and the new `ZT_TRIAGE_PERSIST` are UNSET; all
> arming was process-scoped and rollback was process exit. That is the intended terminal
> state (§6.2), not a loose end.
>
> **Everything still open is blocked on money, hardware, or a measurement you owe** — except
> the ATTACKED-board capture, which the user SCHEDULED 2026-08-03 as item (4):
> - **§4 queue VOLUME** — still UNMEASURED and deliberately not invented. §4.8's live run
>   could NOT supply it: its `elapsed_s` is host replay throughput, not a board cadence.
>   Needs a timed **BTNU→ILA-full** campaign or the Cadence sim. **Much less load-bearing
>   now** — the measured rate is 0 with a 2.0% upper bound, so adjudication load is capped.
> - **An ATTACKED board — NOW SCHEDULED (item 4).** Every real capture is benign traffic. A
>   queue fed by genuinely ambiguous real *attack* traffic is untested because no such capture
>   exists. **Not money-blocked** — the board is in hand.
> - ~~§2.5 strict PJDL~~ **RETIRED 2026-08-03** (v6 reads PJDL 1.0/1.0) · §2.6 HSM · §2.7 CA ·
>   §2.8 fleet silicon. **§3.1 remainder is CLOSED 2026-08-03** — no base-model lead remains.
>
> ~~**NEXT ITEM: execute `EP2_G3_FINETUNE_PLAN.md`**~~ — **DONE 2026-08-03**, see the box at
> the top of this file. The next item is now the **batched promotion decision**.
>
> **A fresh session should NOT go looking for a new study.** The standing goal remains
> **serving LIVE TRAFFIC in real time** — deliberately last.
>
> **SILICON PROCEDURE, learned the hard way 2026-08-02: press BTNU (M18) ALONE.** Pressing
> CPU-RESET (C12, active-low) first aborts the campaign FSM and yields a *clean readback with
> ZERO encryptions* — it looks like success. Measured 0/8 usable with the reset in the loop,
> **4/8 with BTNU alone**. Validate every capture by strobe count + 1024/1024 phase split,
> never by the tool printing "saved". Rejects go in `factor3_runs/rejected/`, never in
> `factor3_runs/` — the `run*.csv` glob would silently absorb them.

---

Resume the Hardware Zero-Trust IoT / Side-Channel AI Defense project. Repo root is the
working directory, branch `main`, working tree clean, no git remote exists and there never
will be one.

**THE RESEARCH BACKLOG IS CLOSED — do not open a new study.** What remains is the close-out
order in the box above: promotion decision → queue volume → attacked board → optional re-graft
→ live traffic. The sections below are kept for context on how the closed items were worked.
Read first, in this order, and do not re-plan what is already planned:
**`TRIAGE_BAND_LIVE_RESULT.md`** ·
`current_state.md` · **`FUTURE_WORK.md`, starting from its STATUS AT A GLANCE table** ·
`V6_AUX_GATE_LEDGER.md` · `V6_ACCURACY_PARITY_RESULT.md` §2–§3 ·
`AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6 · then `FUTURE_WORK.md` §5 (do-not-re-run).

## What is fixable, and what is not

**Fixable now — code + evaluation only. This session's scope.**

| item | the number | what closing it means |
|---|---|---|
| ~~**§3.2-2** markov confident misses~~ | **DONE 2026-08-01** → `MARKOV_CONFIDENT_MISS_RESULT.md` | Closed as a documentation + threshold finding. **0.9959** at the deployed 10:3 consensus (0.6562 per trace, *worse* than the published 0.8567); confident miss **4.61%**, not 7.33%. No retrain opened. |
| ~~**§3.1 / AM-CPA floor** — a stronger aux score function~~ | **DONE 2026-08-01 (NEGATIVE)** → `AUX_TAIL_OBJECTIVE_RESULT.md` | All four designed steps run. The frontier is a **head-class limit**: dense heads close 9–17% of the tree gap and less nearer the operating point. A rank-loss head reached **full parity for the first time** (acc8 0.9978, 0 benign fires) at d0.10 **0.8652** — still inside the old 0-fire band. Pre-registered KILL; **do not re-open**. |
| ~~**§3.2-3** UNKNOWN-head routing~~ | **DONE 2026-08-02** → `UNKNOWN_ROUTING_RESULT.md` | Closed as a structural + documentation finding. 46.67% **survives** re-measurement (0.4788 [0.4634, 0.4942], the first §3.2 number that does) but it is **one vector of ten**: the aux gate adds ~0 on the other nine, and an exact τ frontier shows **no threshold reaches them**. Routing is non-monotone in severity. Head-class limit ⇒ pre-registered KILL, no retrain. |
| ~~**§2.5** strict PJDL closure via `feature_version=3`~~ | **RETIRED 2026-08-03** | The deployed **v6 measures PJDL single 1.0000 / campaign 1.0000** (measured 2026-08-03) — the aux gate closed what fv3 was written to fix. fv3 would break the 88-dim contract v4/v5/v6 all share and invalidate `REF_MEAN`/`REF_STD` and every frozen fingerprint, for nothing. **Retired on the merits.** |

**NOT fixable by code — do not attempt, do not apologise for, just report honestly if asked:**
§2.6 real HSM (procurement — the root of trust is software-emulated and the `pkcs11` path has
never met a physical token, not even SoftHSM2); §2.7 production CA (the root is self-signed
with its key in the repo, no CRL, no OCSP); §2.8 fleet evidence (one Nexys A7-50T, registered
under a logical name, no hardware serial recorded anywhere).

**BLOCKED on a measurement I owe you:** §4 queue volume — windows per board per day. I am
pinning it with a Cadence simulation and a run on the Nexys A7-50T. Do not invent a number.
`models/robustness/triage_queue_volume.py --windows-per-day N` converts any cadence into
items/board/day.

## THE GOAL I DO NOT WANT FORGOTTEN

**This system has to SERVE LIVE TRAFFIC and be seen working in real time.** That is
FUTURE_WORK **§4.8** and it is deliberately the **LAST** step — every other base gets covered
first, then we serve it. Do not pull it forward, and do not treat any item as blocked on it.

Why it matters: §4 is complete as *engineering* — the dashboard is deployed, verified live
24/24 over a real socket, and the full loop (traces → band → queue → dashboard →
adjudication) has been demonstrated. It is **not** complete as *evidence*: every row in every
test so far came from SYNTHETIC cohorts, and nobody can yet point at it and say "this caught
something on real silicon." That sentence is the deliverable.

## Scope rule for this session — READ THIS, IT OVERRIDES THE OLD ONE

The standing rule was ONE ITEM PER SESSION. For this session I have asked for **all the
fixable things**. That does not mean rushing them together:

- Work them **in the order in the table above**, hardest-value first (§3.2-2 ✅, §3.1/aux ✅,
  §3.2-3 ✅). **All closed 2026-08-01/02, and §2.5 was RETIRED 2026-08-03 — the fixable
  table is now EMPTY.
  The standing ONE ITEM PER SESSION rule is back in force.**
- **Each item still gets its own committed `*_PLAN.md`** with numbered sub-tasks, an explicit
  gate per sub-task, the known traps and a stuck-protocol — and my approval before you
  execute it. Plans live in the repo, not in chat.
- **Each item still closes at its own `*_HANDOFF.md`** with terse updates to
  `current_state.md`, `FUTURE_WORK.md` (including the STATUS AT A GLANCE and deployment
  ledger), `vlsi/ENG_NOTES.md` and `vlsi/BUGS_FIXED.md`, and refreshes this file.
- **If you get one item done properly, that is a good session.** Split rather than spill.
  Half an item finished and honestly reported beats three items left half-wired. Tell me
  where you stopped.
- These are **research** items. A negative result, measured and written up, is a real
  outcome — §5 exists because of them. Do not manufacture a win.

## Where the project actually is

Software phases 0–12 and VLSI V0–V10 verified and tagged; silicon goes through to SKY130
GDSII at 100 MHz plus a Tiny Tapeout package. `zerotrust_ai_v6` is live
(`ZT_MODEL_VERSION=v6`), 10/10 gates. Workstream C closed 2026-07-26, Workstream D
2026-07-29, §2.2 serving latency 2026-07-31 (90.8 → **1.80 ms/trace**, argmax agreement
1.000000 over 4667 traces), §2.1/§3.2-1 the AM-CPA frontier 2026-08-01, and **§4 triage +
dashboard 2026-08-01**. Full suite is **644 passed / 0 failed** (641 before the boards.yaml
fix added 3 tests, 609 before §4.8, 525 at D's close).

**§4 is deployed** — the ONE authorized exception to batched promotion, on my explicit
instruction. `ZT_TRIAGE_UI=1` via `setx`, plus `python -m gateway.db.migrate` because
`gateway/db/*.sqlite` is gitignored, so the deploy is **two** steps and a fresh checkout does
not carry the `quarantine_queue` table. `ZT_TRIAGE_BAND` is **deliberately still unset**:
serving the UI is inert, arming the band changes inference behaviour, and its admissibility
gate (queue volume) is unanswered. The live dashboard therefore shows an EMPTY queue, and
that is the honest state of a system serving no traffic, not a defect.

## Five things to know cold before touching the aux gate

1. **The strongest lead in the whole document, and it is NOT a dead end.**
   `V6_ACCURACY_PARITY_RESULT.md` §3 **falsified** the feature-collision reading with a
   constructive counterexample: on the *same frozen 88-dim features*, a stronger score
   function clears all three bars at once. The frontier is a **hypothesis-class limit of the
   32-unit single-hidden-layer aux MLP**, not a property of the feature set. The deployed
   gate runs ~**0.09–0.11 absolute depth-0.10 recall inside its own features' achievable
   ROC**. That file's own conclusion: one further well-targeted retrain is warranted. It was
   never done. The aux gate is also what routes novel attacks to UNKNOWN, so widening its
   head class is the one change that could move accuracy and novel detection together.
2. **Aim at the WINDOW rate and at d0.05–0.08**, per `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6.
   The deployed 10:3 consensus puts d50 at 0.042 (vs 0.058/trace) while benign FP *falls*
   0.0116 → 0.00008. d0.10 is nearly saturated at 0.9629. Those are recommendations about
   where to aim — **no bar was changed and none may be without my explicit, labelled
   acceptance.**
3. **`acc8` parity has a hard floor within the authorized levers**: 0 aux fires ⇒ depth-0.10
   recall ∈ [0.678, 0.858] < 0.90, sharply (0.9170 at 1 fire → 0.8887 at 0). Accuracy is
   **not** the binding constraint — coverage is. Any attempt must state up front which
   robustness axis it is willing to spend, and then measure it.
4. **Never fp16 the v6 aux gate.** It is `sigmoid(50·(a−τ))`; fp16 rounding is amplified ~50×
   and silently flips AM-CPA UNKNOWN → known class (3795/3800 traces). v6 is float32.
5. **`InferenceEngine` silently falls back TFLite → Keras**, so assert on `engine._backend`,
   never on the path you asked for.

## DO NOT RE-RUN — `FUTURE_WORK.md` §5 has the detail

V6 accuracy parity within the plan's authorized levers — **TAU_Q sweeps, hard-negative mining
(hn2/hn4), HID128 and the F1 retrain all failed**; the V5 p-e strict closure (a real frozen-CNN
feature collision, three independent lines of evidence); the 31-checkpoint Pareto sweep (p-e
gains **always** cost PJDL sensitivity); PJDL via optimizer-space and head-space (stuck at
0.857 in both); and **any unfrozen-CNN movement**, which re-opens the VRIPPLE benign
supply-noise false alarms every single time. Re-opening one of these needs a **new mechanism**,
not another sweep. What is NOT closed is the aux head class itself.

## Posture

The patent and the paper are CLOSED at Workstream C (my decision, 2026-07-27). Everything from
Workstream D onward is fielding work aimed at **companies**: demonstrability and engineering
credibility, not filing. **"It visibly runs" is a first-class goal.** Nothing needs to be
patentable — it needs to run, be honest about its limits, and be shown. The invariants below
still apply in full; a system that quietly broke its own guarantees is a worse portfolio
piece, not a better one.

## Flag state

Promoted, all via `setx` in **user scope — never `.env`**: `ZT_MODEL_VERSION=v6` (rollback
`=v1`), `ZT_WINDOW_ALERT=10:3`, and **`ZT_TRIAGE_UI=1`** (rollback `setx ZT_TRIAGE_UI ""` —
the route ceases to exist and `PUBLIC_PREFIXES` reverts byte-identically).

UNSET and must stay unset on this synthetic dev box: **`ZT_RAW_FRONTEND`** — measured
2026-07-26, turning it on takes 50 synthetic benign traces from mean 1.5989 to −337.9858 and
benign FP from 0.0200 to **1.0000**. It is a PER-BOARD setting, correct only on a host wired
to real silicon with that board's own calibration file.

Unset and NOT promoted, rollback for each is `setx <VAR> ""` **plus a new shell**:
`ZT_TRIAGE_BAND`, `ZT_TRIAGE_PERSIST`, plus D's **five** — `ZT_HSM_BACKEND`,
`ZT_HSM_PKCS11_LIB`, `ZT_PKI_STRICT`, `ZT_ALERT_CHANNELS`, `ZT_BOARD_SERIAL`. With
`ZT_RAW_FRONTEND` that is **eight**, re-verified in user, machine and process scope
2026-08-06. Per-flag verdicts and evidence: `PROMOTION_DECISION.md`.

With every one of them unset, `core.model_registry.describe()` is byte-identical to the
pre-D baseline — that is the regression check to run first if anything looks off. **But it
is not a complete audit:** `ZT_PKI_STRICT` and `ZT_ALERT_CHANNELS` change behaviour without
appearing in `describe()` *or* in readiness, so read the environment directly as well.

## Deployment policy

**Promotions are BATCHED** — every cutover goes live together at the end of the programme,
not item by item. Each item therefore closes at **"done, not promoted, rollback is one
line"**, and that is the CORRECT terminal state, not an unfinished step. Do not ask to promote
at the end of an item; do not treat an unpromoted flag as a loose end. The dashboard
(2026-08-01) is the **one** authorized exception and does not generalise.

## What is honestly still broken — say so to anyone who asks

The root of trust is software-emulated. The PKI root is self-signed with its key in the repo,
no CRL, no OCSP. All real-silicon evidence comes from ONE board. The open capability limit is
the AM-CPA low-depth floor (measured 2026-08-01, **not moved**). The markov vector was
re-measured 2026-08-01 and is closed at the deployed decision level (0.9959 under 10:3), but
**two honest residues survive**: 4.61% of markov traces are still confidently called
`NO_ATTACK`, and the deployed *per-trace* rate is 0.6562 — worse than the 0.8567 the docs
advertised, because 19.4% is predicted-attack-then-discarded by the confidence threshold. Any
single-trace deployment carries both in full. The dashboard closes none of this.

## Invariants — not up for renegotiation

1. **LOCAL ONLY.** Never `git push`.
2. **Never self-promote.** Nothing new serves traffic without my explicit sign-off; every new
   flag ships defaulting OFF.
3. **md5-guard the frozen artefacts before AND after every step**, plus `git status`.
   "exit 0" is not evidence. v1 `9a2f8f4b8f077e65ad695253a8fc908a` ·
   v5 `ed267812f9e67ba38bb8923175a4759e` · v5 tflite `faf9e42389e55fb69abab881d2ef242a` ·
   v6 `9379447d2f3aad9d366f64db994389df` · v6 tflite `764bee4e271d76384965df242c65b5b2`.
4. **Never delete `zerotrust_ai_v1.h5`** — it is the rollback and `verify_phase12_FINAL.py:68`
   hardcodes it.
5. Every change behind a **reversible flag**; rollback stays one line. A flag that is unset
   must leave `describe()` byte-identical.
6. `StopGradient` stays a registered custom layer, never a `Lambda`.
7. **Never convert v6 to fp16 TFLite.**
8. **Never hardcode the feature width** — call `active_feature_version()`. The contract is
   fv2 / 88-dim; fv3 never landed.
9. **No benchmark gaming**: no eval-generator edits, no metric redefinition, no loosened bars,
   no deleted, skipped or xfailed tests. Amendments need my explicit acceptance and must be
   labelled as amendments. **The suite is 659 passed / 0 failed — never regress it.**
10. Never run `train_model_v5.py --stage calib|adv` casually — it clobbers 6 deployed
    artifacts. Guard with a backup plus `trap restore EXIT`, and never pair a trailing `&`
    with the Bash tool's `run_in_background`, which kills the trap silently.
11. **Label SYNTHETIC vs REAL in every report.** Same-generator numbers are optimistic and must
    say so. Never present a synthetic number as a silicon one, and never claim a hardware root
    of trust that does not exist.

## How to work

Windows 11, PowerShell 5.1 — no `&&`/`||`, no here-string tricks; write a real `.py` or `.ps1`
and run it by path (piping through PowerShell injects a UTF-8 BOM that breaks `json.load`
between processes). Long test suites go in the background. Keep `current_state.md` terse;
verbose notes belong in `vlsi/ENG_NOTES.md` and `vlsi/BUGS_FIXED.md`. Report failures with the
actual output rather than summarising them away.

Two environment traps that have each cost a session:
- **`IdentityManager` is an in-process `lru_cache` singleton with an in-memory root CA**, and
  `/devices/enroll` is itself token-protected — so a *separate client process* can never mint
  a valid token. Authenticated live checks must run uvicorn on a **thread of the same
  process**.
- **Wall-clock SLO tests are load-sensitive on this box.** Spawning TensorFlow-loading child
  processes makes Windows trim the parent pytest process's working set, inflating later p99
  measurements. `tests/unit/test_ai_inference.py::test_single_latency_under_target` failed once
  under full-suite load on 2026-08-01, then passed 3/3 in isolation and clean on re-run.
  **Re-run before believing it, and do NOT relax the bar.**

## Verify the state yourself before starting

    python -m pytest -q                  # 659 passed / 0 failed
    python verify_v5_gates.py            # 10/10 PASS
    python verify_g10_pjdl_closure.py    # 12/12 PASS
    python verify_workstream_d.py        # PASS 4/4
    python -m gateway --check            # ready: true

Start by reading the files above and telling me where the project stands. **The fixable
backlog is empty** — §3.2-1, §3.2-2, §3.1 and §3.2-3 are all closed. Do not go looking for a
new study to run: say so plainly, and put **§4.8 (arm `ZT_TRIAGE_BAND`, run on the Nexys
A7-50T, exercise the dashboard — ONE combined session, per my 2026-08-02 sequencing
decision)** in front of me for a go/no-go. Cover what it needs from me physically, the
one-line rollback, and the fact that arming the band changes inference behaviour. **Queue
volume is measured BY that run, not before it** — treat run 1 as measurement and do not
re-tune the band mid-flight. **Do not change any code until we
agree on the plan.**

## Carry these three from §3.1's close (2026-08-01)

1. **The aux-head lead is CLOSED and must not be re-opened.** `AUX_TAIL_OBJECTIVE_RESULT.md` ran
   all four steps the ledger designed. It is a **head-class limit**, never a feature-space
   collision. `V6_AUX_GATE_LEDGER.md` §7 is the durable record.
2. **Head comparisons must be read on the EVAL benign axis.** The parity study and the ledger §2
   / §6 tables compare at matched *held-out training-side* benign FP, which is not the axis
   `AM-5` and the readiness fires are measured on. Read at matched held-out FP the distilled head
   appears to gain 0.63 on d0.10; the gain does not exist. Related: **the deployed gate's real
   benign FP budget is 0.036, not the 0.02 its `TAU_Q=0.980` reads as.**
3. **`deployment_readiness` overwrites three TRACKED plots of the deployed model** by default
   (`readiness_{confusion,robustness,threshold}.png`). `git checkout --` them after any candidate
   run, or pass `--plot-prefix`.

## Carry these two from §3.2-2's close (2026-08-01)

1. **Published detection numbers in this project are argmax rates, and the deployed rule is
   not argmax.** It is argmax **and** `confidence ≥ 0.5` (`inference_engine.py:191`), then
   10:3 window consensus. On markov those three rungs read 0.8506 / **0.6562** / **0.9959**.
   Before quoting or attacking any per-vector number, check which rung it was measured at.
2. **The aux gate is inert on markov, so §3.1 is not a two-for-one.** Confident misses sit at
   pre-activation `z ∈ [−2517, −1068]` versus benign median −172 / max +62. Aim §3.1 at
   AM-CPA, where the aux gate is the operative mechanism, per
   `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6 (d0.05–0.08, and the *window* rate).

## Carry these three from §3.2-3's close (2026-08-02)

1. **"UNKNOWN routing" is not a system property of v6.** The aux gate is operative on
   **one** of the ten novel vectors (`voltage_glitch_novel`, +0.479) and adds **~0** on the
   other nine — their UNKNOWNs are the frozen **v5 base's own** open-set head, inherited.
   v6's real purchase is AM-CPA coverage (~100% at every depth), not general open-set
   routing. Never quote 46.67% as a coverage metric again; `RED_TEAM_EVALUATION_V6.md` §7
   is the correction of record.
2. **Never invert a saturating gate.** Recovering `p_main = p_out/(1−a)` is exact on paper
   and garbage in float — `k=50` drives `a` to exactly 1.0, `1−a` underflows, and the first
   pass of this study reported **39%** of a cohort as "already UNKNOWN in v5" when the true
   rate is **0.00000**, i.e. backwards. Score the base model directly. The flip side is the
   useful one: routing has a **closed form** — with `D = max_{c≠UNK} p_main[c] − p_main[UNK]`,
   routing ⟺ `z > ln(D)`, so the whole τ frontier comes from one forward pass, exactly.
3. **Seed cohorts by index, not by `hash(name)`** — Python salts string hashing per process,
   so hash-seeded cohorts do not reproduce across runs while looking deterministic. Caught
   here only by re-running and diffing. Two independent runs producing identical numbers is
   the cheap check, and it is worth doing.
