# P2 — FALSE POSITIVES + ACCURACY (the dedicated session)

> Paste the block below the rule into a fresh session. Everything above the rule is context for
> you, not for the prompt. Written 2026-08-09 at the close of P1; **revised 2026-08-10 — the user
> chose route (A), raise n.** The decision is settled; the prompt no longer asks it.

---

You are resuming the **Hardware Zero-Trust IoT with Side-Channel AI Defense** project on Windows
11. Read `FUTURE_WORK.md` first — the table at the top is the **binding six-part order and the
progress tracker**. **P1 is ticked (`EASY_SWEEP_RESULT.md`, commit `ee9beee`). You are doing P2,
and only P2.**

**P2 is FALSE POSITIVES + ACCURACY.** §7 already ran once and closed (`FP_ACCURACY_RESULT.md`).
Read it before you plan: it moved false **pages** 3 → 0 and did **not** move the false-positive
**rate**, and it says so plainly. Your job is not to repeat it.

## THE DECISION IS ALREADY MADE — route (A), RAISE n. Do not re-ask it.

The user has **agreed to fund board time and the human BTNU presses** to raise the capture count.
Open the session by planning the campaign, not by re-litigating whether to run one.

**Why more captures are not optional — this is the number that drives the whole session.** The
live FP evidence is **5 false positives in 775 windows = 0.645 %, REAL**, from **25 captures on
one board**. Because any software candidate can be **re-scored on the same captured traces**, the
comparison is **paired**, so the right test is **exact McNemar on the discordant windows**, not
two independent proportions. Under McNemar, a candidate that removes `b` false positives and adds
none needs **b ≥ 6** to reach two-sided p < 0.05:

| FPs removed | 3 | 4 | 5 | **6** | 7 | 8 |
|---|---|---|---|---|---|---|
| exact two-sided p | 0.250 | 0.125 | 0.0625 | **0.031** | 0.016 | 0.008 |

**There are only 5 false positives in the entire corpus.** So today, *a perfect intervention that
eliminated every single one would still land at p = 0.0625 and could not be claimed.* That is the
real reason §7 could not move the rate, and no amount of cleverness substitutes for captures.

**Campaign sizing** (≈ 31 windows and ≈ 0.2 FPs per capture, at the observed rate):

| captures | windows | expected FPs | CP95 on the rate | powers a … |
|---|---|---|---|---|
| 25 (today) | 775 | 5 | [0.210 %, 1.499 %] | **nothing** |
| 50 | 1550 | 10 | [0.310 %, 1.183 %] | 60 % reduction |
| **75** | 2325 | 15 | [0.362 %, 1.062 %] | **40 % reduction — the floor** |
| **100 (recommended)** | 3100 | 20 | [0.395 %, 0.995 %] | **30 % reduction** |
| 150 | 4650 | 30 | [0.436 %, 0.920 %] | 20 % reduction |

**Target 100 good captures; 75 is the floor below which you should not bother.** Put the exact
number to the user in your first message, with the bench cost attached — at ~31 % ILA yield and
~3 arms per good capture that is **~300 BTNU presses**, and at the ~85 s per served capture
observed in the last live run, roughly **2.5–3 h of attended bench time**, best split across
sessions. **Confirm the user is actually at the board before you start**; this campaign cannot run
unattended.

**Two statistical traps to honour, or the extra captures are wasted:**

1. **Pre-register before you capture.** Fix the candidate list and the test *before* looking at
   the new traces, and write them into the plan. Scoring many candidates on one corpus and
   reporting the winner is p-hacking; if you screen more than one, say so and correct for it.
2. **The windows are not independent.** 3 of today's 5 FPs sit at window 0/1 of their capture —
   they cluster *by capture*. Treating 31 windows per capture as 31 independent trials
   overstates n. Report the capture-level rate alongside the window-level one, and never quote
   the window CI as if the clustering were absent.

**Capture protocol — these have already cost sessions:**

- **BTNU press only. NEVER CPU-RESET** — reset aborts the campaign and still reads back "clean"
  with zero encryptions (4/8 vs 0/8). **Validate every capture by strobe count**, not by the
  readback looking sane.
- One BTNU press = 2048 encryptions ≈ 711.6 ms, then the design is inert.
- ILA traps: the `STATUS.` prefix, the frozen `SAMPLE_COUNT`, the 1025/1023 trigger-null. Yield is
  ~31 %; budget ~3 arms per good capture.
- **A corrupted ILA readback is recoverable — NEVER reprogram the board to recover one** (that is
  what item 4c established, 3/3).
- The board has only 3 inputs, so **no attack stimulus can be injected without re-synthesis, and
  re-synthesis is forbidden** (`v84` drops 3 of 7 UART frame bytes). This campaign is
  **benign captures for the FP rate**, not attacked ones.
- JTAG serial `210292B578F2A`, in `config/boards.yaml`.

**Four things are already foreclosed. Re-deriving any of them wastes the session:**

1. **Arming the triage band does not reach the FPs.** `decide()` short-circuits on `is_attack`;
   0 of 5. Measured twice, and the band is separately **inert on real silicon** (0/183 offline,
   0/123 live).
2. **acc8 = 0.9978 is a structural ceiling of the frozen v5 CNN.** The v6 aux gate is an OR-term
   and can only subtract (v6 = 0.9969). Lifting it needs a new base = the **v7 programme, CLOSED
   NO-GO 2026-08-08**. Do not start a base retrain.
3. **The v6 aux head is BASE-INDEPENDENT** — `mu`/`sd`/`w0`/`w1`/`w2` are `array_equal` across
   bases, because its input is `raw88`, the model's own input. Therefore **no change of base can
   move AM-CPA low-depth coverage.** Not ep2, not a v7, ever.
4. **The ep2 → v6 re-graft was built, measured and KILLED** on the pre-registered AM-6@1.20 bar
   (0.9014 vs ≥ 0.9062). Its artefacts are kept on disk, untracked, deliberately (the P1/E6
   ruling). **Not** a promotion candidate. Reviving it means one thing only — a second seed — and
   only if the user asks.

**The candidates worth pre-registering**, in the order I would try them:

- **Composition.** The 5 REAL FPs are **4 FAULT + 1 DPA**, and **3 of the 5 sit at window 0/1**.
  §7's route B (drop windows 0–1) took the rate 0.645 % → 0.276 % but the CP95s overlapped, it
  removes 3 of 5, cannot touch w15/w30, and costs 44.5 ms of blind time per capture. It was
  **presented, not adopted** — that call is the user's, and with a larger corpus it becomes
  testable rather than merely plausible.
- **Accuracy proper.** §7 was mostly about pages. Whether anything can be said about accuracy
  *without* a base change, given (2) and (3), is an honest open question — answer it rather than
  assuming.
- **The structural residue.** k < 3 detected windows is silent at any confidence, and a
  single-window deployment is silent entirely. Benign sits at ~0.01, every measured attack at
  ≥ 0.36 — ~35× separation with an empty crossover. Whether that gap is *bankable* for an
  unattended deployment is the question P3 and P4 inherit.

**Standing constraints — all of these bind:**

- **Nothing is promoted.** No `setx`. Deployment is **batched at P4**; "done, not promoted" is the
  intended terminal state of every item, not a loose end.
- **No bar, band or threshold is re-tuned to manufacture a result.** If a result needs a bar
  moved, that is the finding — report it, do not move the bar.
- The five `ep2_guard.py` md5s must come back **unchanged**; the six deployed v5 artefacts must
  read **0 of 6 drifted**.
- **Label every number SYNTHETIC / HYBRID / REAL.** Never average across provenance. The new
  captures are REAL; do not pool them with synthetic cohorts.
- **Run the full suite ALONE.** Baseline is **823 passed / 0 failed** (measured at P1's close).
  Five wall-clock tests carry a `wallclock` marker; deselecting them leaves those bars
  **unmeasured**, not passing. One of them,
  `test_handle_attack_dispatch[COMBINED]`, failed 2 of 3 full runs on a quiet host and passes in
  0.08 s alone (`FUTURE_WORK.md` §2.9) — if you see exactly that one red, **re-run before
  believing it**, and do not relax the assertion.
- **Screening a candidate CLOBBERS six deployed artefacts** — back up and use an EXIT trap, and
  **never pair `&` with `run_in_background`** (it kills the trap silently). `--stage clean`
  clobbers the deployed v5 outright; never time or probe through the driver script.
- Do **not** touch ESP32 (that is P6). Do **not** start a v7.
- **Commit a `P2_PLAN.md` to the repo before executing**, with gates, traps and a stuck-protocol.
  Plans live in the repo, not in a scratch file.
- **When stuck on anything genuinely hard, ask the advisor.**

**The gate for calling P2 done:** a result document stating the **new n, the new interval, and
the paired McNemar outcome for each pre-registered candidate** — including plainly reporting a
candidate that failed to reach significance, which is a real result and not a failure of the
session. Plus the suite green ALONE, the md5s unchanged, nothing promoted. Then tick P2 in
`FUTURE_WORK.md` **and** `current_state.md` and stop. One part per session.

**If the bench campaign cannot reach 75 good captures** — the board misbehaves, the user runs out
of time — **do not silently fall back to analysing 25.** Say so, report the corpus you actually
got, and state which candidates remain untestable at that n.

**Why FP is not cosmetic:** the end goal is **autonomous operation**. An unattended deployment has
no human to absorb a false alarm. Judge every candidate by what an *unattended* system could
tolerate, and say so whenever a result is only acceptable because someone is watching.
