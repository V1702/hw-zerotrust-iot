# P2 — FALSE POSITIVES + ACCURACY (the dedicated session)

> Paste the block below into a fresh session. Everything above the rule is context for you, not
> for the prompt. Written 2026-08-09 at the close of P1 (the easy sweep).

---

You are resuming the **Hardware Zero-Trust IoT with Side-Channel AI Defense** project on Windows
11. Read `FUTURE_WORK.md` first — the table at the top is the **binding six-part order and the
progress tracker**. P1 (the easy sweep) is ticked. **You are doing P2, and only P2.**

**P2 is FALSE POSITIVES + ACCURACY.** §7 already ran once and closed
(`FP_ACCURACY_RESULT.md`). Read it before you plan anything: it moved false **pages** 3 → 0 and
did **not** move the false-positive **rate**, and it says so plainly. Your job is not to repeat
it.

**THE ONE DECISION THAT SHAPES THIS WHOLE SESSION — settle it in your first message, before you
plan.** The live FP rate is **5/775 windows = 0.645 %, REAL**, Clopper–Pearson 95 %
[0.210 %, 1.499 %], from **25 captures on ONE board**. At that n, *no intervention you can make
in software is distinguishable from noise* — a genuine halving lands inside the existing
interval. So there are exactly two honest sessions available:

- **(A) RAISE n.** More real captures ⇒ a tighter interval ⇒ the rate becomes claimable. This
  costs **board time and a human**: one BTNU press per arm, ~31 % ILA yield, budget ~3 arms per
  good capture (`ila_capture_traps`, `silicon_capture_btnu_only`). **Never CPU-RESET** — it
  aborts the campaign and still reads back "clean" with zero encryptions; validate by strobe
  count. Ask the user whether they will fund the press time and roughly how many captures.
- **(B) DON'T raise n, and don't claim a rate.** Work the *mechanism* instead — composition,
  the structural residue §7 named, accuracy — and state in the result document that the rate
  **stayed unclaimable and was not claimed**. This is a legitimate outcome and the gate accepts
  it explicitly.

Put this to the user as a question with a recommendation. Do not silently pick one and do not
start measuring until they answer — choosing wrong burns the session re-deriving §7's finding at
full cost.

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
   (0.9014 vs ≥ 0.9062). Its artefacts are kept on disk, untracked, deliberately
   (`FUTURE_WORK.md`, the E6 ruling). It is **not** a promotion candidate. Reviving it means one
   thing only — a second seed — and only if the user asks.

**What is genuinely open**, in the order I would try it:

- **Composition.** The 5 REAL FPs are **4 FAULT + 1 DPA**, and **3 of the 5 sit at window 0/1**.
  §7's route B (drop windows 0–1) took the rate 0.645 % → 0.276 % but the **CP95s overlap**, it
  removes 3 of 5 and cannot touch w15/w30, and it costs 44.5 ms of blind time per capture. It
  was **presented, not adopted** — that call is still the user's.
- **Accuracy proper.** §7 was mostly about pages. Whether anything can be said about accuracy
  *without* a base change, given (2) and (3) above, is an honest open question — answer it
  rather than assuming.
- **The structural residue.** k < 3 detected windows is silent at any confidence, and a
  single-window deployment is silent entirely. Benign sits at ~0.01, every measured attack at
  ≥ 0.36 — ~35× separation with an empty crossover. Whether that gap is *bankable* for an
  unattended deployment is the question P3 and P4 inherit.

**Standing constraints — all of these bind:**

- **Nothing is promoted.** No `setx`. Deployment is **batched at P4**; "done, not promoted" is
  the intended terminal state of every item, not a loose end.
- **No bar, band or threshold is re-tuned to manufacture a result.** If a result needs a bar
  moved, that is the finding — report it, do not move the bar.
- The five `ep2_guard.py` md5s must come back **unchanged**; `ep2_deployed_guard.py check` must
  read **0 of 6 drifted**.
- **Label every number SYNTHETIC / HYBRID / REAL.** Never average across provenance.
- **Run the full suite ALONE.** Baseline is **823 passed / 0 failed** (measured at P1's close;
  the pre-P1 figure of 809 was an estimate). Five wall-clock tests now carry a `wallclock`
  marker; deselecting them leaves those bars **unmeasured**, not passing. **One of them,
  `test_handle_attack_dispatch[COMBINED]`, failed 2 of 3 full runs on a quiet host and passes in
  0.08 s alone** (`FUTURE_WORK.md` §2.9) — if you see exactly that one red, re-run before
  believing it, and do not relax the assertion.
- **Screening a candidate CLOBBERS six deployed artefacts** — back up and use an EXIT trap, and
  **never pair `&` with `run_in_background`** (it kills the trap silently). `--stage clean`
  clobbers the deployed v5 outright; never time or probe through the driver script.
- Do **not** touch ESP32 (that is P6). Do **not** start a v7.
- **Commit a `P2_..._PLAN.md` to the repo before executing**, with gates, traps and a
  stuck-protocol. Plans live in the repo, not in a scratch file.
- **When stuck on anything genuinely hard, ask the advisor.**

**The gate for calling P2 done:** a result document that **either** raises n and states the new
interval, **or** states plainly that the rate stayed unclaimable — plus the suite green ALONE,
the md5s unchanged, nothing promoted. Then tick P2 in `FUTURE_WORK.md` **and** `current_state.md`
and stop. One part per session.

**Why FP is not cosmetic:** the end goal is **autonomous operation**. An unattended deployment
has no human to absorb a false alarm. Judge every candidate by what an *unattended* system could
tolerate, and say so whenever a result is only acceptable because someone is watching.
