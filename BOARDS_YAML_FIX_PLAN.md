# BOARDS.YAML FIX — plan

Written 2026-08-06, at the close of close-out item (2). **Approved by the user**: fix this
*before* close-out item (3), and before answering the item (2) go/no-go.

Status: **NOT STARTED.** One session. Small, self-contained, no model touched, no training.

---

## 0. The one-paragraph version

Workstream D6 shipped a fleet calibration registry — `config/boards.yaml` keyed by
`ZT_BOARD_SERIAL` — and **it has never once loaded.** Its only entry points at the RF *gate
report* instead of the *calibration*, so setting the flag raises `KeyError: 'mu_dev'`,
`gateway --check` goes `ready: false`, and one test fails. D6's tests all pass because they
test the *lookup order*, never whether the resolved file opens. Repair the pointer, settle the
key, and add the missing regression guard. **Nothing is promoted; `ZT_BOARD_SERIAL` stays unset
at the end.**

---

## 1. Why now, and not folded into item (3)/(4)

`PROMOTION_DECISION.md` §5 said "fix as part of items (3)/(4)". **That was wrong and this plan
supersedes it.** Items (3) (queue volume) and (4) (the attacked-board capture) are both
*board* sessions, and `ZT_BOARD_SERIAL` is precisely how a capture host is meant to arm the
front-end. Going into scarce board time with a registry that has never loaded burns the hardware
session on config debugging.

Almost all of the fix is verifiable on **this** host, with no board attached: the calibration
artefact already exists in the repo. Only one sub-question is genuinely board-dependent, and
§4.3 confines it.

---

## 2. What is broken — measured 2026-08-06, evidence in `vlsi/reports/promotion_flag_probe.json`

`config/boards.yaml` ships exactly one entry:

```yaml
boards:
  nexys-a7-50t-dev:
    calibration: vlsi/reports/v5rs_raw_frontend_zerotrust_ai_v6.json   # <-- WRONG FILE
```

That file is the **RF-1..RF-8 gate report**. Its top-level keys are
`bridge, data_provenance, front_end, gates, headline, limitations, model, model_md5_after,
model_md5_before, phase, regime_notes, regimes, sd_floor_note, sd_floor_sweep, split,
switching_stress_masked_phase, unit_tests`. It contains no calibration constants at all.

`AffineFrontEnd.from_calibration_file` (`vlsi/sca/raw_frontend.py:91-96`) requires
`mu_dev, sd_dev, sd_floor, ref_mean, ref_std` and optionally `drift_k`. The real artefact is
**`vlsi/reports/frontend_calibration.json`** — `mu_dev 2859.0`, `sd_dev 1.4826`,
`sd_floor 0.5`, `ref_mean 1.6004221439361572`, `ref_std 0.17619876563549042`,
`gain 0.11884443925232054`, `drift_k 8.0`, REAL-silicon benign-only provenance.

Measured consequences, both spellings of the serial:

| `ZT_BOARD_SERIAL` | result |
|---|---|
| `nexys-a7-50t-dev` (the registry key) | resolves, then **`describe().raw_frontend_error = "KeyError: 'mu_dev'"`**; `python -m gateway --check` **rc 1, `ready: false`**; targeted suite **1 failed** — `tests/unit/test_alert_channels.py::test_start_monitoring_passes_the_configured_channels_through` (it builds the real pipeline ⇒ `FeatureExtractor` ⇒ `default_raw_frontend()` ⇒ the KeyError) |
| `Digilent 210292B578F2A` (the calibration's own `board_serial`) | **`UnknownBoardError`** — not a registry key |

**Both spellings fail, for different reasons.** That is the shape of the defect: the registry
key, the calibration file's self-declared serial, and the string a capture host would plausibly
be given are three different things, and nothing in the repo reconciles them.

### 2.1 Why the tests did not catch it

`tests/unit/test_board_registry.py:79-83`:

```python
def test_every_shipped_board_names_a_calibration_that_exists():
    for serial, entry in load_board_registry().items():
        full = os.path.join(REPO_ROOT, entry["calibration"].replace("/", os.sep))
        assert os.path.exists(full), f"{serial}: missing {calibration}"
```

**Existence, not loadability.** Any JSON file in the repo satisfies it. This is the single
highest-value line in the whole fix (§4.4) — the guard, not the pointer, is what stops this
recurring the next time a board is added.

---

## 3. The evidence that the hardware serial is real

Do **not** invent a serial (`config/boards.yaml`'s own comment forbids it, correctly). It does
not need inventing — it is recorded, from a JTAG session that actually connected:

- `vlsi/sca/v5rs_bridge.py:104` — `"jtag_target": "localhost:3121/xilinx_tcf/Digilent/210292B578F2A"`
- `vlsi/sca/v5rs_bridge.py:103` — `"board": "Nexys A7-50T (xc7a50t-1csg324), Digilent 210292B578F2A"`
- `models/robustness/reports/triage_band_live_run.json:4` — `"JTAG serial 210292B578F2A"`
- `vlsi/sca/calibrate_frontend.py:89` — `"board_serial": "Digilent 210292B578F2A (Nexys A7-50T, xc7a50t-1csg324)"`

The canonical form in the JTAG URL is vendor `Digilent` / serial **`210292B578F2A`**. That is
the string, and every real capture in this project came through it. What is *not* established
is which of those spellings a future capture host will be configured with — §4.3.

---

## 4. The work

### 4.1 Re-point the calibration (the actual bug)

`config/boards.yaml`: `calibration:` → `vlsi/reports/frontend_calibration.json`.

Update the entry's `evidence:` to state what actually backs it: REAL silicon, benign-only,
held-out factor3 split, `mu_dev 2859.0` / `gain 0.118844`, benign FP 1.0 → 0.011 on this board's
own traces. Delete the now-false claim that the file it points at measured that.

**One thing to check, not to assume:** the calibration's `target_model` is
`zerotrust_ai_v5 (FROZEN, md5 ed267812…)` while the registry entry says `model: zerotrust_ai_v6`.
The front-end normalises raw RO counts onto the `ref_mean`/`ref_std` axis that v6's frozen core
inherits from v5, so this is expected to be a labelling question, not a mismatch. **Confirm it
by reading the code path, and write down which it is.** If it turns out the front-end really is
v5-specific, stop and say so — that is a different and much larger finding.

### 4.2 Delete the stale comment block

The `NOTE ON THE KEY` paragraph says "No hardware serial is recorded anywhere in this
repository." **That is false** (§3) and it is the sentence that let the defect sit. Replace it
with the real provenance and a pointer to `v5rs_bridge.py:104`.

### 4.3 Settle the key — the one judgement call

**Recommended: ship both keys, pointing at the same calibration.** `load_board_registry()`
returns a plain dict and `resolve_raw_frontend_path()` does a plain `registry.get(serial)`
(`core/sidechannel/feature_extractor.py:157-195`), so two YAML keys mapping to identical entries
needs **zero code change** and makes both spellings work:

- `210292B578F2A` — the hardware JTAG serial, the form a capture host should use
- `nexys-a7-50t-dev` — the existing logical name, kept so nothing that already references it breaks

Each key carries its own `evidence:`, and the logical one says plainly that it is an alias for
the serial above it. Do **not** add an `aliases:` schema — that is code, and this is data.

Do not add `Digilent 210292B578F2A` as a third key. One vendor-prefixed spelling in the docs is
enough; three keys for one board is how a registry rots.

**If the user prefers a single key, that is their call — implement it and move on.** The
`UnknownBoardError` message already lists the known boards, so a wrong guess is loud.

### 4.4 Add the regression guard that was missing

In `tests/unit/test_board_registry.py`, next to the existence test:

```python
def test_every_shipped_board_calibration_actually_loads():
    """Existence is not loadability -- config/boards.yaml shipped a file that
    existed and was the wrong artefact (found 2026-08-06, KeyError mu_dev)."""
    from vlsi.sca.raw_frontend import AffineFrontEnd
    for serial, entry in load_board_registry().items():
        full = os.path.join(REPO_ROOT, entry["calibration"].replace("/", os.sep))
        fe = AffineFrontEnd.from_calibration_file(full)   # must not raise
        assert fe.mu_dev > 0 and fe.sd_dev > 0
```

Then a second test asserting `raw_frontend_status()` returns `raw_frontend_error is None` and
`raw_frontend_active is True` for every shipped serial — that is the surface an operator reads,
and it is where the KeyError actually surfaced.

Adding tests is fine and expected. **Deleting, skipping or xfailing one is not** (invariant 9).

### 4.5 Do NOT promote

`ZT_BOARD_SERIAL` stays **unset** in user scope. No `setx`. The registry being correct is a
precondition for arming it on a capture host later; it is not a reason to arm it here, where
there is no board and the front-end inverts on synthetic input (benign FP 0.0000 → 1.0000).

---

## 5. Gates — all must pass, all measured, none waived

1. `python -c "from core.sidechannel.feature_extractor import raw_frontend_status; ..."` in a
   child process with `ZT_BOARD_SERIAL=210292B578F2A` → `raw_frontend_error is None`,
   `raw_frontend_active is True`, `raw_frontend_source == "registry"`. Same for
   `nexys-a7-50t-dev` if §4.3's dual key is taken.
2. `python -m gateway --check` with the flag set in the child env → **rc 0, `ready: true`**
   (currently rc 1 / false).
3. **The targeted suite under the flag goes 217/1 → 218/0.** Re-run
   `python models/robustness/promotion_suite_under_flag.py --cases board_serial` and confirm
   `test_start_monitoring_passes_the_configured_channels_through` now passes. This is the gate
   that turns `ZT_BOARD_SERIAL` from inadmissible-on-invariant-9 into merely not-yet-needed, so
   `PROMOTION_DECISION.md` §1 and the `FUTURE_WORK.md` ledger row both need editing when it
   goes green. **Do not edit them before it does.**
4. Full suite ≥ **641 passed / 0 failed** with the flag **unset** — the new tests raise the
   count; it must never fall. Known flake: `tests/unit/test_ai_inference.py::test_single_latency_under_target`
   (p99 over 50 samples == max under concurrent load). Re-run it in isolation. **Do not relax the bar.**
5. `python verify_workstream_d.py` → **PASS 4/4**, `describe_baseline` diffs `[]`. This is the
   byte-identity check: with everything unset, `describe()` must be unchanged from the pre-D
   baseline. Repairing the registry must not alter the unset payload — `raw_frontend_serial`
   and `raw_frontend_source` are emitted only when a board is configured
   (`feature_extractor.py:236-247`), so it should not. **Verify, do not assume.**
6. `python vlsi/sca/ep2_guard.py` → **ALL FIVE UNCHANGED**, before and after.
   `exit 0` is not evidence; read the five md5s.
7. `git status --porcelain` reviewed before committing. Five untracked files from the
   2026-08-04 session are expected and are **not yours to commit**:
   `verify_v6_deployment_readiness.py`, `verify_v6_deployment_readiness_result.json`,
   `models/robustness/custom_unseen_attack_v6.py`,
   `models/robustness/reports/custom_unseen_attack_v6.json`,
   `models/robustness/reports/deployment_readiness_v6.json`. Leave them alone.

`verify_v5_gates.py` and `verify_g10_pjdl_closure.py` are **not** required — no weights are
touched. Run them only if something unexpected turns up.

---

## 6. Traps

- **`verify_workstream_d.py` rewrites a tracked JSON**, and `--fast` downgrades check 1 to
  SKIPPED, overwriting committed 4/4 evidence. Run it **without** `--fast`; if the only diff
  afterwards is the pytest timing string, `git checkout -- verify_workstream_d_result.json`.
- **`get_inference_engine` is `lru_cache`d and resolves flags once in `__init__`.** Setting env
  after the singleton exists silently does nothing. Every flag scenario gets its **own child
  process** — that is what `promotion_flag_probe.py` already does; reuse it, do not re-invent it.
- **PowerShell 5.1: no `&&`/`||`.** Write a real `.py` or `.ps1` and run it by path. Piping a
  heredoc through PowerShell injects a UTF-8 BOM that breaks `json.load`.
- **`git commit -m` with a long message fails** — PowerShell parses characters inside the
  here-string as pathspecs. Write the message to the scratchpad and use `git commit -F <file>`.
- `deployment_readiness` overwrites three **tracked** `readiness_*.png` — pass `--plot-prefix`
  if you run it at all (you should not need to).
- YAML duplicate-key silence: if §4.3's dual key is fumbled into two entries with the *same*
  key, `yaml.safe_load` keeps the last one without complaining. Assert `len(registry) == 2`.

---

## 7. Out of scope — do not drift

- **Do not arm `ZT_RAW_FRONTEND`.** On this host it is measured catastrophic (mean 1.5987 →
  −337.9858, benign FP 1.0000, 50/50 UNKNOWN). Not a candidate, ever, here.
- **Do not start close-out item (3)** (queue volume) or (4) (attacked board).
- **Do not touch the ep2 re-graft** (optional item (5)).
- **Do not answer the item (2) go/no-go on the user's behalf.** It is still open. This fix
  changes exactly one line of it — gate 3 above — and nothing else.
- No retraining, no weight files, no calibration re-derivation. The calibration artefact is
  correct; only the pointer to it is wrong.

---

## 8. Stuck protocol

- **Gate 3 does not go green** (the alert-channels test still fails with the flag set): the
  KeyError was not the whole cause. Capture the traceback, do **not** touch the test, and write
  up what the real cause is. That is a legitimate finding and a legitimate place to stop.
- **Gate 5 shows `describe_baseline` diffs**: stop immediately. The unset payload changing is a
  D6 gate violation and means the fix reached further than intended. Revert and report.
- **The §4.1 v5/v6 check comes out badly** (the front-end really is model-specific): stop. That
  invalidates part of the RAW front-end story and is far too big to absorb into a config fix.
- **Any of the five md5s move**: stop, `git checkout` the artefact, and report. Nothing in this
  plan touches a weight file, so a moved md5 means something ran that should not have.

---

## 9. Close-out

Terse updates, house style, one commit:

- `config/boards.yaml`, `tests/unit/test_board_registry.py` — the fix and the guard
- `FUTURE_WORK.md` — flip the ⬜ boards.yaml row to ✅ with the measured before/after; update
  the `ZT_BOARD_SERIAL` line in the deployment ledger (it stops being suite-inadmissible, and
  stays unset)
- `PROMOTION_DECISION.md` — §1 and §5 amended, dated, with the old text struck rather than
  silently rewritten. The document is a record of a decision put to the user; it does not get
  quietly edited.
- `current_state.md` top block, `vlsi/ENG_NOTES.md`, `vlsi/BUGS_FIXED.md` (this one is a genuine
  found-and-fixed — move it out of found-not-fixed)
- `RESUME_PROMPT.md` — refresh the top box
- Suite count in every doc that quotes 641, if the new tests change it

Then **stop** and put the item (2) go/no-go back in front of the user, now with `ZT_BOARD_SERIAL`
reclassified. Do not proceed to item (3).
