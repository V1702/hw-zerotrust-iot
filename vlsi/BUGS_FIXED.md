# BUGS FIXED — VLSI Track (Hardware Zero-Trust IoT)

All non-trivial bugs found and fixed during the VLSI RTL phases, in one
place. Newest phase last. Keep this updated each phase instead of bloating
current_state.md.

## Phase V2 — PUF + TRNG
- **cocotb/Verilator NBA read race**: `done` is held high between runs, so a
  stale `done=1` was sampled right after `start` → every other measurement
  silently skipped. Fix: after pulsing `start`, wait one extra `RisingEdge`
  so the FSM's `done<=0` propagates before polling. (Now the standard
  start/done handshake in every block test.)
- **rotate+XOR "LFSR" collapsed to a fixed point**: `raw_bit` went constant
  → von Neumann debiaser never emitted → sim hang. Fix: proper maximal-length
  Fibonacci LFSRs of coprime length (31/29/23/18).
- **single-stream von Neumann bias (47.7%)**: consecutive bits were
  correlated. Fix: parallel VN across two independent streams → 49.4%.

## Phase V3 — Crypto Cores (AES / SHA)
- **`func(x)[range]` is a syntax error in Verilog**: can't bit-select a
  function-call result. Fix: assign the call to a wire (`rk_live`) then slice.
- **Verilator treats WIDTHEXPAND as FATAL**: `int NR` compared/used against a
  4-bit `rnd`. Fix: size everything — `NR = 4'd14`, `rk_of` takes `logic[3:0]`.
- **Verible enabled style rules**: unpacked dims must be `[N]` not `[0:N-1]`;
  function params need explicit per-arg storage types (e.g. `ch`/`maj`:
  `input logic[31:0] x, input logic[31:0] y, ...`).

## Phase V4 — SCA Monitor (patent core)
- **Verilator fatal WIDTHEXPAND/WIDTHTRUNC on a clamp ternary**:
  `(x > 32'hFFFF) ? 16'hFFFF : x` mixes 16- and 32-bit branches and truncates
  on assign. Fix: a `clamp16(logic[31:0]) -> logic[15:0]` saturating function.

## Recurring lessons (apply proactively)
- Verilator here treats WIDTH warnings as fatal → use sized literals, size
  counters/selectors exactly, and saturate with a helper instead of inline
  ternaries that mix widths.
- You cannot index/slice a function-call result — go through a wire.
- Verible enforced rules: `[N]` unpacked dims, explicit function param types,
  case default, always_comb/ff styles, no tabs.
- start/done handshake in tests: pulse start, then one extra `RisingEdge`
  before polling `done` (avoids the held-`done` NBA race).

## Phase V8 — Power analysis + SCA correlation
- **xsim simulation kernel won't build on host**: `xelab -debug typical` →
  `[XSIM 43-3409] Failed to compile generated C file xsim_1.c`, even for a
  trivial empty module; no host gcc/clang configured. Not fixable here →
  pivoted to an RT-faithful Python model (validated bit-exact vs NIST KAT).
- **xsim `$urandom(seed)` unsupported** ("urandom system task is not
  supported") → replaced the TB PRNG with a self-contained 64-bit LCG.
- **xelab timescale error**: packages have no `timescale` while modules do →
  pass `-timescale 1ns/1ps` to xelab (moot after the pivot).
- **report_power exploded to 407 W**: OOC synth with NO clock defined → Vivado
  assumes an absurd default frequency. Fix: `create_clock -period 35.84` (the
  V7 Fmax period) before report_power so dynamic power scales by real Fclk.

## Workstream D — productionization (2026-07-29)
- **The monitoring pipeline had never run.** `gateway/startup.py::start_monitoring()`
  called `MonitoringPipeline()` with zero arguments against a two-required-argument
  signature, inside a bare `except Exception`. It raised `TypeError` on *every*
  invocation since it was written and reported `pipeline: false` forever. Nobody
  noticed because the failure was swallowed and the field looked like a status, not
  an error. Fix: build it from real collaborators, and log `type(exc).__name__` in
  the except rather than discarding it. Lesson: a bare except that returns a
  plausible-looking status dict can hide a permanent failure indefinitely.
- **`tls_insecure_set(True)` immediately after `tls_set()`** (`benchmark.py`,
  `test_e2e.py`) — cancelled the hostname verification the preceding lines
  configured, so the "mTLS benchmark" measured an unverified connection. The real
  cause was a certificate defect: the gateway leaf's SAN was only
  `DNS:gateway.ztiot.local` while every local client connects to `localhost`.
  Fix the SAN, never the verification flag. Measured: pre-fix cert REFUSED for
  `localhost` ("Hostname mismatch"), post-fix cert handshakes.
  The `test_e2e.py` comment justifying it ("CN is the device id, not localhost")
  was simply wrong — that client verifies the *broker's* cert, not its own.
- **`check_hsm()` reported `backend: "pkcs11-bridge"` unconditionally**, which reads
  to an operator as a real token when the root of trust is software-emulated. Now
  reports the resolved backend plus an explicit `emulated` flag.
- **HSM error ordering**: `_open_backend()` checked the PIN before resolving the
  backend, so a missing PKCS#11 module surfaced as "PIN is required" — the wrong
  thing to fix first — and then got retried 3x with a 1s backoff as if it were
  transient. PIN checks moved into each opener; configuration faults bypass the
  retry loop and keep their own exception type.
- **Windows anonymous-pipe deadlock in subprocess tests**: the gateway emits verbose
  loguru JSON at startup; an undrained `subprocess.PIPE` filled the small Windows
  pipe buffer and blocked the child *before it bound its socket*, so the test looked
  like "the server never came up". Redirect child stdout/stderr to a FILE.
- **Load-dependent SLO flake (subtle, cost the most time).** After D1 the full suite
  intermittently failed ONE wall-clock SLO assertion, a different one each run, always
  marginally (10.506 vs 10.0). Not a functional regression: each passed in isolation.
  Ruled out lru_cache pollution, GC pressure (profile identical between the 365- and
  420-test runs) and CPU throttling (a 180 s all-core burn did not reproduce it).
  Actual mechanism: each `--serve` test spawned a child that loads TensorFlow, and on
  Windows a child that size makes the OS trim the PARENT pytest process's working set,
  evicting the parent's own TFLite pages so the next timed call takes hard page faults.
  Fix: share one module-scoped server across the `--serve` assertions instead of
  booting one per test — same assertions, one fewer TF child. Suite 214 s -> ~100 s and
  stable. No bar was relaxed and no test was skipped, xfailed, or retried.
  Lesson: on Windows, spawning heavyweight children is not free for the parent's
  timing measurements, even after the children exit.
- **A repo-audit test that scans tracked files will eventually flag itself** once it
  is committed, because it necessarily contains the patterns it bans. Exclude it by
  exact path and close the gap with an AST check on that same file, where comments
  and string literals cannot hide a real call.

## Serving latency (FUTURE_WORK 2.2, 2026-07-31)

- **A silent backend fallback on the evidence path.** `InferenceEngine.load_model`
  catches any TFLite load failure and quietly loads the `.h5` instead. The result
  dict never said which backend actually ran, so a demo could report TFLite numbers
  produced by Keras — or the reverse. The real-silicon entry point now raises when
  `engine._backend` is not the backend requested. Lesson: when a fallback is silent,
  the thing that must fail loudly is the *claim*, not the load.
- **"Call the model directly instead of `Model.predict()`" is not a speedup.** The
  obvious fix for a 90 ms Keras inference is wrong: eager `model(x, training=False)`
  measured 197 ms, over 2x WORSE. `Model.predict()` builds a traced step function;
  calling the layer graph eagerly builds nothing and pays Python overhead per op, per
  timestep, over a 100-step LSTM. The same graph under `tf.function` runs at 9.09 ms.
  Lesson: measure the variant before wiring it — this hypothesis was written into a
  plan and would have shipped a 2x regression behind a flag.
- **A latency claim that was never a measurement.** "~87 ms/trace" propagated through
  four documents from a single un-timed annotation. It happened to be right (90.13 ms
  mean measured), but nothing in the repo could have told you that. Lesson: a number
  that appears in `current_state.md` should point at a report file, not at prose.

## UNKNOWN-head routing study (FUTURE_WORK §3.2-3, 2026-08-02)

- **A reconstruction that inverted the conclusion.** To find out whether v6's aux gate or
  the frozen v5 base was doing the UNKNOWN routing, the first pass recovered the pre-gate
  distribution algebraically from `p_out = (1−a)·p_main + a·e_UNK` as `p_main = p_out/(1−a)`.
  Exact on paper. In float the gate is `sigmoid(50·(z−τ))`, so on every *routed* trace — the
  only traces the question is about — `a` is exactly 1.0, `1−a` is 0, and the recovered
  probabilities are noise. It reported **39%** of the voltage-glitch cohort as "already
  UNKNOWN in the base"; scoring the same features through `zerotrust_ai_v5.h5` gives
  **0.00000**. The artifact did not merely add error, it pointed the attribution backwards
  and would have shipped the conclusion "most of v6's routing is inherited from v5" — the
  reverse of the truth. Fixed by measuring the base model directly. Lesson: an algebraic
  inversion is only as good as the conditioning of the operator you invert, and a `k=50`
  sigmoid destroys its saturated tail. It was caught only because the plan required this
  attribution to be *measured constructively* rather than argued.
- **Per-process hash salting made a "deterministic" study unrepeatable.** Cohorts were seeded
  `SEED + abs(hash(name)) % 100000`. Python salts string hashing per process, so every run
  would have drawn different cohorts while the code looked seeded and reproducible. Fixed to
  `SEED + 1000·vector_index`; runs 2 and 3 then matched byte-for-byte, which is what turned
  "should be deterministic" into evidence. Lesson: never let `hash()` of a str reach a seed,
  and diff two full runs before trusting any of the numbers.

## FUTURE_WORK §4.8 — arming the triage band on real silicon (2026-08-02)
- **A shipped feature with no producer.** §4 delivered the triage band, the queue schema,
  the adjudication API and the dashboard — but `quarantine_queue.enqueue()` had **no
  production caller**, only tests. `MonitoringPipeline.process_trace` read `is_attack` and
  `window_alert` and never `prediction["decision"]`. §4.8 as written (`setx ZT_TRIAGE_BAND`
  + run the board) would therefore have produced a real board run with a still-empty
  dashboard — and "the band never fired on real silicon" is *also the true result*, so the
  bug would have been confirmed by the very evidence meant to test it. Fixed at L1 behind
  `ZT_TRIAGE_PERSIST` (default OFF). Lesson: a feature is not shipped until something in
  the production path *calls* it; end-to-end tests that construct the writer themselves
  prove the writer works, not that anyone uses it.
- **A cached singleton froze the flag it was supposed to read.** `get_inference_engine` is
  `@lru_cache(maxsize=1)` and `InferenceEngine` resolves `default_triage_band()` **once** in
  `__init__`. The L3 harness set `os.environ` *after* the singleton existed, so both passes
  ran with `_triage_band = None` — the first draft armed a band of 1.01 and still quarantined
  nothing. The measurement pass alone would have reported that 0 as "the band is inert on
  real silicon", which is the right answer for entirely the wrong reason. Caught **only**
  because the run carried a positive control that was *required* to be non-zero. Fixed by
  clearing the cache so the flag re-resolves, plus an assert that the band is armed before
  a single trace is served. Lesson: when a measurement's expected result is zero, a positive
  control is not optional — it is the only thing separating "inert" from "never wired".
- **CPU-RESET before BTNU destroys the campaign.** `CPU_RESETN` (C12) is active-low and
  resets the campaign FSM, so a reset landing just after BTNU aborts the run mid-flight and
  yields a **clean JTAG readback containing zero encryptions** — 2048 rows, every
  `dbg_strobe` 0, `dbg_sample` near-constant. It looks like a successful capture until the
  strobe count is checked. Measured: **0 usable from 8 attempts** with the reset in the loop,
  **4 from 8** with BTNU alone. `v84_ila_multicapture.tcl` already reprograms the device each
  iteration, which resets the FSM — the manual reset is redundant *and* destructive. Lesson:
  validate a capture by its content (strobe count, phase split, dispersion), never by the
  tool reporting "saved".

## §3.1 remainder — the ep2 G3 fine-tune (2026-08-03)
- **A lead built on a metric that had been redefined underneath it.** The "`_v5i16b_g3fz_ep2`
  fails G3 by 0.0067" table — carried in `ENG_NOTES`, `FUTURE_WORK`, `current_state` and the
  plan of record for two weeks — was wrong twice over. (1) **Seed mismatch:** ep6's 0.1967
  came from a report at `eval_seed 20260714`, ep2's 0.2167 from one at `20260702`. At the
  common seed ep6's legacy key reads **0.2267** — worse than ep2 and itself over the 0.21
  bar, reversing the comparison. (2) **Stale key:** both predate the user-accepted 2026-07-21
  detection-scoping amendment and are on the legacy `evasion_success_rate`. The gate has read
  `evasion_success_rate_detection` ever since, and ep2's stored report carries `null` there —
  **the number the gate actually judges had never been measured.** It is **0.1100**, a clean
  PASS with 0.10 of margin, better than the deployed model's 0.1233. A whole planned
  fine-tune existed to recover a deficit that did not exist. No fix to code was needed; the
  fix is to the documents, and to the method. Lesson: a metric figure is only meaningful with
  its `config.eval_seed` **and** its metric key attached, and a candidate screen must
  **re-derive the incumbent's number** rather than quote a committed report — ep6's 0.1967
  was true when written and stale when reused. This is the third scale trap of this shape in
  the project (two acc8 scales, two PGD keys, and eval-seed cutting across both).

## Close-out item (2) — the batched promotion decision (2026-08-06)
- **`config/boards.yaml` points at the wrong file, so D6's fleet registry has never once
  loaded. FOUND 2026-08-06, FIXED the same day** (see the close-out below). The single entry maps `nexys-a7-50t-dev` →
  `vlsi/reports/v5rs_raw_frontend_zerotrust_ai_v6.json`, which is the **RF-1..RF-8 gate
  report**, not a calibration artefact. Setting `ZT_BOARD_SERIAL` therefore yields
  `describe().raw_frontend_error = "KeyError: 'mu_dev'"` and `python -m gateway --check`
  `rc 1 / ready false`. The real artefact is `vlsi/reports/frontend_calibration.json`
  (`mu_dev` 2859.0, `gain` 0.118844, `board_serial "Digilent 210292B578F2A"`) — and *that*
  serial is not the registry key either, so the only hardware serial recorded anywhere in
  the repo produces `UnknownBoardError` instead. **Both spellings fail, for different
  reasons.** It fails closed, which is the right direction, and D6's unit tests all pass
  because they cover the resolution *order* and the refusal-to-guess — never whether the
  artefact the one real entry names can be opened. ~~Left unfixed deliberately: the repair
  needs a decision on which serial is canonical and a re-verify on the board, i.e. close-out
  items (3)/(4).~~ **It must be fixed before `ZT_BOARD_SERIAL` is the mechanism that arms the
  front-end on a capture host**, or that host reads `ready: false` for an unexplained reason.
  Lesson: a registry test that never opens the artefact tests the lookup, not the
  configuration — assert on a load, not on a path.

## boards.yaml repair (2026-08-06) — the fix for the entry above
- **Fixed.** `calibration:` re-pointed at `vlsi/reports/frontend_calibration.json`, and the
  entry re-keyed on the **real JTAG serial `210292B578F2A`** with `nexys-a7-50t-dev` kept as
  an alias on the same file (two plain YAML keys; `resolve_raw_frontend_path()` does a dict
  `.get()`, so no code changed). Measured child-process scoped, both keys:
  `raw_frontend_error "KeyError: 'mu_dev'"` → **`None`**, `raw_frontend_active` false →
  **true**, `gateway --check` rc 1 / `ready false` → **rc 0 / `ready true`**, targeted suite
  under the flag **217 passed + 1 failed → 221 passed + 0 failed**. Evidence
  `vlsi/reports/boards_yaml_fix.json`. **Nothing promoted — `ZT_BOARD_SERIAL` stays unset.**
- **The stale comment was the enabling cause, not the pointer.** `config/boards.yaml` carried
  the sentence *"No hardware serial is recorded anywhere in this repository"*, which was
  **false** when written: the serial sits in `vlsi/sca/v5rs_bridge.py:104` (the JTAG target
  URL of a session that actually connected), `calibrate_frontend.py:89` and
  `triage_band_live_run.json:4`. A confident negative claim in a comment stopped anyone
  looking. Lesson: "X does not exist anywhere" is a claim that needs a grep behind it, and it
  ages worse than any other kind of comment.
- **`target_model: zerotrust_ai_v5` in the calibration is a label, not a mismatch** — checked,
  not assumed, because the registry entry says `model: zerotrust_ai_v6`. The RF gate report
  that gated **v6** embeds a `front_end` block with byte-identical constants
  (`mu_dev 2859.0`, `gain 0.11884443925232054`) and names `frontend_calibration.json` as its
  source. The front-end normalises raw RO counts onto the `ref_mean`/`ref_std` axis that v6's
  frozen core inherits from v5, and it runs *before* feature extraction, so it is
  model-agnostic. The label is from 2026-07-20, before v6 existed.
- **Trap for the next session:** `promotion_suite_under_flag.py` **without `--full`** starts
  from an empty results dict, so `--cases X` **discards every other case** in
  `vlsi/reports/promotion_suite_under_flag.json` rather than merging. That file is tracked
  evidence for the promotion decision. Back it up before re-running a subset, or the
  re-measurement destroys the thing it was measuring against.
- **`python -m gateway --check` does not catch a bad `ZT_ALERT_CHANNELS`.** Measured:
  `ZT_ALERT_CHANNELS=slack` → `--check` returns `ready: true`. The `UnknownAlertChannelError`
  is raised from `start_monitoring()` (`gateway/startup.py:253`), which only `--serve` calls.
  The documented behaviour "unknown value ⇒ startup abort" is right about `--serve` and wrong
  about `--check`; four documents said it without the qualifier. Not a code defect — the
  raise is deliberately outside the catch-all — but a pre-flight verification gap.
- **`ZT_PKI_STRICT` is invisible to readiness and splits the TLS posture.** `--check` stays
  `ready: true` while every `MTLSConfig.generate_ssl_context` on the in-repo root raises, so
  `hw_sim/hil_runner.py:78` and `hw_sim/device_sim.py:70` break — yet uvicorn keeps serving
  TLS on that same dev root, because `uvicorn_tls_kwargs()` passes the paths straight through
  and never calls `assert_pki_is_production_grade`. Half the stack would refuse the anchor
  the other half is serving. Recorded, not changed: the flag is `NEVER` until a real CA
  exists, and nothing should be "fixed" to make a strict mode pass on a dev root.
- **`census_repair_runs.py` crashes on a relative `--dir`, and its `--out` DEFAULTS INTO
  COMMITTED EVIDENCE.** Two independent traps in one script, both hit while censusing the live
  captures. (a) `p.relative_to(REPO)` (line 198) assumes `--dir` is absolute; pass a relative
  path and it raises `ValueError: <path> is not in the subtree of <repo>`. Pass an absolute
  path. (b) `--out` defaults to `vlsi/reports/repair_runs_census.json`, which is **tracked
  evidence for item (4c)** — running the script on a *new* capture set with the default
  overwrites the census of the repair runs. Always pass `--out` explicitly when censusing
  anything that is not the repair runs. Recorded, not changed: the fix is a judgement about
  whether a default should ever point at committed evidence, and that belongs to the item that
  owns the file.
- **An out-of-process `IdentityManager` silently mints a NEW ephemeral root CA.** Measured
  2026-08-09 while trying to authenticate to the *running* gateway from a second process:
  `get_identity_manager().issue_device_cert(...)` logged `Root CA created: ZeroTrust-IoT-CA
  (4096-bit)` and the resulting cert got **401** from `/api/v1/auth/device`, because the
  running gateway trusts a different root. **It wrote nothing to disk** — every file in
  `certs/` kept its Aug 8 11:31 stamp and `git status certs/` stayed clean — so this is a
  gotcha, not damage. Consequence for anyone probing an authenticated dashboard route: the
  probe must run **in the gateway's own process**, or it cannot be authenticated at all.
  **CORRECTION, same day, and it matters:** "run in-process" is **necessary but NOT
  sufficient**, and stating it as the fix is what left P3 a partial result. The probe *was*
  moved in-process and **still** got 401 —
  `AUTH cert_invalid: device=dev_live_p3_probe success=False` at 13:55:31, logged by the very
  process that had authenticated `device=nexys_a7_50t_real` with a clean **200** at 13:20:15.
  The real defect: the helper **constructed a fresh manager and minted a new device cert
  mid-run** instead of reusing the token the run already held. **A second `IdentityManager`
  inside one process is still a second root.** The rule is therefore about the *token*, not the
  process: **capture the bearer token at start-up, when auth is known to work, and carry it;
  never re-mint mid-run.** Four dashboard payloads were lost to this
  (`LIVE_TRAFFIC_RESULT.md` §5.1) and re-obtaining them is an open FUTURE_WORK item.

## Live-traffic gap closure — 2026-08-09 (`LIVE_GAPS_CLOSURE_RESULT.md`)

- **The dashboard 4×401 had TWO causes, and only one was recorded.** Alongside the re-minted
  certificate, the carried token had **expired**: `TOKEN_TTL_SECONDS = 900`
  (`core/zerotrust/auth_engine.py:32`) against a 2116 s gap between authentication (13:20:15)
  and the probe (13:55:31). So the committed rule "grab the token at start-up and carry it"
  would **also** have returned 401. Fixed by `TokenCarrier`: mint once, then refresh at 2/3 of
  the TTL — *before* `exp`, because `/auth/refresh` needs a still-valid token, so a
  refresh-on-401 strategy is already too late. Pinned by a test that fails if the TTL is ever
  raised past the observed gap.
- **A "gate" that passed on an empty result.** The probe's parent computed
  `all(v == 200 for v in b.get("http_status", {}).values())`, and a mode that crashed before
  producing any status yielded `all([]) == True` — the run reported **GATE MET** while mode A
  had failed outright. Fixed to require a non-empty status map. Found because the first run of
  the new script printed a green verdict over a traceback.
- **`serve_on_a_thread()` ignores its caller's port.** `live_traffic_run.serve_on_a_thread`
  hardcodes `PORT = 8933`, so reusing it for a second port started the gateway on the wrong one
  and every request came back `WinError 10061`. The probe carries its own port-aware copy;
  the topology is otherwise identical and deliberately unchanged.
- **A UI-guarantee check that could not fail.** The first version searched the whole payload
  blob for `"quarantine"` and `"block"`, which would have passed on a payload asserting the
  opposite. Rewritten to read the named keys (`not_covered`, `quarantine_is_not_block`,
  `data_provenance`) and to record the observed text alongside the boolean.
- **The duplicate block index, fixed before it cost anything.** Blocks 1–2 of the standing-goal
  run both started at index 1: 40 `timing.csv` rows over run numbers 1–20 with duplicates,
  while the consumer keys `seen` on the run number and the producer writes `run<NN>.csv` by
  name. It audited clean by luck. The producer now advances `START` past the highest logged
  run; the consumer audits for real collisions (two readbacks on one number) versus harmless
  re-use (an arm that never produced a CSV).
- **A security guard that could not tell code from prose (the pre-existing 761/1).**
  `test_no_unlabelled_verification_disabling_call_remains` is a line regex over every tracked
  source file, and it fired on a **module docstring** in `tests/security/test_pki_issuance.py`
  that *describes* the closed `tls_insecure_set(True)` defect — a red suite on a file containing
  no call. Fixed by `_docstring_line_numbers()`: parse each `.py` with `ast`, exempt the lines of
  **module/class/function docstrings only**. Exempting *all* string literals would have been
  easier and wrong — a non-docstring string can still be executed, so that widens the hole the
  guard exists to close. The gate's body is now callable and carries a **positive control** (a
  real `verify=False` directly below an exempted docstring is still caught, at the right line)
  and a **negative control** (the motivating file scans clean, and the test fails if its prose is
  deleted). Suite 770/1 -> **773/0**.
- **The G3 guard's own first version missed the exact case it was written for.** `timing.csv`
  run numbers are zero-padded (`06`) while the compared index is a computed integer (`6`), so
  `lsearch -exact` matched nothing on runs 1-9 — precisely the range blocks 1 and 2 collided on —
  and `string is integer -strict` additionally rejected `08`/`09` as bad octal, dropping them
  from the list entirely. Verified against the guard: with runs `06,08,09,20` logged, the string
  version found **only 20**. Fixed with `scan $n %d v`, which normalises and sidesteps the octal
  trap; the test pins the `scan`, not just the guard's existence.


## Phase R3 — RO counters read while running (2026-10-22, fix 011b802)
- **Torn RO-counter reads.** `ro_bank_r3` exposed a combinational Gray code (XOR LUTs placed on
  the clk side) over an unconstrained 14-bit crossing, and `sensor_r3` accumulated
  `(cnt - prev) mod 2^14` every clk while the rings ran. Each torn sample plus its correction
  added ~16384: every R3 B0 was `4621 + k*16384`, and the PUF ranked per-ring tear rates (prod !=
  enrol, 0/20 key reconstruction). Fix: PUF stop-then-read (ring off + settle before each static
  read), sensor ring-domain snapshot + 2-FF toggle handshake, per-ring clocks with
  max_delay -datapath_only + bus_skew. Mutation control: the old RTL tears in a multi-clock
  Icarus model and fails both CDC formal properties; the fix has 0 torn in 1e6 reads per ring
  and passes. Board: 20/20 key reconstruction. Sanity gates (physical range, no wraps) now
  refuse torn counts in enrolment and calibration.
- **OPEN (2026-10-23, not fixed): output can open while uncalibrated.** `fsm_r3` accepts VERDICT
  QUARANTINED in UNCAL and VERDICT TRUSTED in QUARANTINED with no calibration check, so
  UNCAL -> QUARANTINED -> TRUSTED sets `out_open` with the detector uncalibrated (it judges
  every op CLEAR). `vlsi/r3/formal/r3_props.sv:98-100` permits the QUARANTINED -> TRUSTED entry
  without `calibrated`. Needs the control key, but it is not fail-closed. Fix (user decision,
  same rebuild as A-R3-3b): the output gate stays closed whenever no calibration valid for
  (serial, config digest) is loaded, whatever the verdict or command; new formal property;
  mutation re-allowing the transition must FAIL it; sim: VERDICT TRUSTED while uncalibrated ->
  output stays closed.
  **Fix BUILT (A-R3-3b, still OPEN until formal + sim + board confirm):** `out_open =
  (TRUSTED|DEGRADED) && calibrated`; DEGRADED/QUARANTINED -> TRUSTED needs `calibrated`, a TRUSTED
  verdict while uncalibrated is acked REFUSED. Formal: P3 entry tightened, P8 (out_open ->
  calibrated) in the keys model and on the real detector register in the core model; mutations
  uncal_trusted / out_open_uncal must FAIL P3. Sim: core lifecycle UNCAL -> QUAR -> VERDICT TRUSTED
  -> REFUSED, QUARANTINED, closed, 0 released; mutation re-allowing the edge FAILS it. Board line:
  config/r3_cm_check_b.json.
  Board 2026-10-23 (5dc0b8f9): the fail-closed line PASSED but check B as a whole FAILED, so the
  entry stays OPEN. A-R3-5 extends it: in DEGRADED the gate also needs a loaded CM-on centre
  (`out_open = (TRUSTED && calibrated) || (DEGRADED && con_ok)`). Closes only on a check C PASS
  (config/r3_cm_check_c.json, two board lines: uncalibrated, and calibrated without c_on).
- **FIXED in RTL (2026-10-28, A-R3-4 a; board pending): VERDICT TRUSTED bounced back to DEGRADED.**
  `fsm_r3` registered `clear_hist`, so the detector cleared a latched `margin_q` one cycle AFTER
  the state became TRUSTED; in that first TRUSTED cycle the stale `margin_q` drove TRUSTED ->
  DEGRADED. Seen on the board in check B (VERDICT TRUSTED acked EXECUTED, state stayed DEGRADED,
  margin_q 0: inferred, not captured cycle by cycle). Fix: `clear_hist` is combinational on the
  transition into TRUSTED (and ALARM -> PUF_READ). Formal P9 (fsm + detector, products free):
  margin_q is 0 in the TRUSTED entry cycle and TRUSTED -> DEGRADED needs a VERDICT DEGRADED or a
  margin_q that rose in TRUSTED; mutation margin_late_clear (the registered clear) FAILS P9. Sim
  (vlsi/r3/tb/test_fd.py): the pre-fix RTL shows states [TRUSTED, DEGRADED, ...] after the verdict,
  the fix stays TRUSTED.
- **FIXED in RTL (2026-10-28, A-R3-4 e; board pending): detector windows mixed modes.** hist /
  wpos / mwin carried across a TRUSTED <-> DEGRADED switch (clear_hist fired only on TRUSTED entry),
  so CM-on block judgements could complete a margin window begun by CM-off per-op judgements. An
  unverified candidate for check B's margin event (not shown to be its cause). Fix: a judgement in
  the other mode than the window's clears hist / wpos / mwin first. Formal P10 (one window = one
  mode, ghost-tracked); mutation no_switch_clear FAILS P10 and the det + fd benches; sim reproduces
  the old carry-over (margin_q from one CM-off hit + one clean CM block).
- **FIXED (2026-10-28, A-R3-4 c): check B's harness lost its data on a timeout.** cm_check_b wrote
  its report only at the end, so the TimeoutError lost every per-block op count (the report was
  hand-assembled). check C's harness appends each block / event / trial to a JSONL with fsync as it
  completes and, on any exception, appends a snapshot of every counter, the status and the
  provenance ring before re-raising. Test: injected timeout in a dry run
  (tests/unit/test_r3_cm_check_c.py) keeps both completed blocks + the snapshot.
- **FIXED (2026-10-28, formal script; pre-existing since A-R3-2): P2F never checked 16 of its 22
  secrets.** The structural cone selects each secret by its r3_core name, but `u_rec.pt`, `last4`,
  `vec`, `cap_vec`, `cap_x`, `last_dev`, `det_state`, `severity` and the detector `ev_*` outputs are
  port aliases of sub-module registers. An alias is a module connection, not a cell, and its loads
  hang off the canonical name, so `%ci*` from the pins never reaches it: those secrets read "not in
  the cone" before AND after the cut. The gate only required >= 1 secret in the cone before the cut,
  so P2F passed vacuously for them. Found when the `ev_exposed` control (ev_d in the clear STATUS
  word) did not FAIL in verify_r3 at 4f26323. Fix (`run_r3_formal.sh`): `insbuf` turns every alias
  into a `$_BUF_`, each secret is counted as its name plus its buffer-chain driver (`%ci*:+$_BUF_[A,Y]`,
  on a copy; the cuts still run on the design without insbuf), and the P2F gate requires EVERY listed
  secret in the cone before the cut (and, as before, every listed secret and cut to exist). Exposed
  once resolved: per-op B0 (`vec`) reaches the pins through the detector's four 1-bit verdicts
  (`judged`, `both`, `op_hit`, `margin_q` -> FSM state, alarm_cnt, margin_cnt, ct_suppressed,
  alarm_ts). User ruling 2026-10-28: those four are declassified as named, BOUNDED cut points
  (docs/r3_secret_inventory.md, open item "verdict oracle"). Controls, each FAILS P2F: `ev_exposed`,
  `vec_exposed` (B0 bits in STATUS, bypassing the verdicts), `cut_drop_direct` (op_hit cut removed +
  a direct B0 path into ct_suppressed). P2 (keys) was not affected: all its secrets already reached
  the cone; the every-secret gate now applies to P2 as well (reviewer item). The buffer walk was
  checked not to over-reach: `w:u_core.vec %ci*:+$_BUF_[A,Y]` selects the alias, the canonical
  net and their per-bit `$_BUF_`s only (full `%ci*` fanin of vec: 9,213 objects).
- **FIXED 2026-10-28: the suite reached the real pager.** The deployed host arms `ZT_ALERT_WEBHOOK_URL`
  (ntfy), and the suite inherited it: `test_ai_inference.py::test_send_alert_channels` (channel
  `webhook`) and `test_crl_readiness.py::test_expired_crl_is_FAILED_and_readiness_is_false` (broker
  CRL alert) POSTed to the live topic; each failed whenever the network was slow (URLError timeout).
  Fix (`tests/conftest.py`): the variable is dropped at suite start unless `ZT_TEST_LIVE_WEBHOOK=1`;
  tests that need a destination already set their own local `AlertReceiver`.
- **FIXED 2026-10-28: wall-clock bars flaked under load.** The `wallclock`-marked tests (19 collected
  items: `test_handle_attack_dispatch` x6, `test_pol_eval_speed`, the e2e latency bars) measure the
  host as much as the code. They are now QUIET-HOST ONLY: skipped with the reason shown unless
  `ZT_QUIET_HOST=1` (`tests/conftest.py`, `pytest.ini`). No bar was changed; a skipped bar is
  unmeasured, not passing. Suite after both: 1575 passed, 19 skipped (the wall-clock set).
  NARROWED 2026-10-29: only the bar with recorded load failures stays skipped, marker `quiet_host`:
  `test_ai_response.py::test_handle_attack_dispatch` (COMBINED x3, FAULT x1 in
  `vlsi/reports/promotion_suite_under_flag.json`; FUTURE_WORK 2.9). It is one definition but 16
  collected items (parametrized, and star-imported by `test_ai_defense.py`); the other 3 wall-clock
  items run by default again. Phase gates run the suite once with `ZT_QUIET_HOST=1` on a quiet host.

## P4.9 PKI renewal: the threshold equals the warn window (2026-11-02)
- **OPEN (2026-11-02, not fixed): a one-day gap where the deployed leaf is in the warn window and
  not renewed.** `deployment/scripts/pki_lifecycle.py` renews a certificate only when
  `days_remaining < DEFAULT_THRESHOLD_DAYS` (30), and the warn window is
  `PKI_EXPIRY_WARN_DAYS` (30, `gateway/startup.py`). The F8 test requires `days_remaining > 30`
  (the gateway's own `check_pki` flags `< 30`, so the two boundaries also differ by one). On the day a
  leaf has exactly 30 days left the test counts it inside the window and the daily
  ZTIOT-PKI-Renewal task (09:00) does not renew it.
  Found by the suite on 2026-11-02:
  `test_p46_f8_leaf_rotation::test_the_live_gateway_leaf_is_outside_the_warn_window` failed with
  the gateway leaf at notAfter 2026-12-03T06:24:45Z, `days_remaining` 30 (`assert 30 > 30`); the
  09:00 run that day renewed nothing. Not renewed by hand and the test not edited (reviewer ruling).
  Proposed fix, for a later item: renew at `<= 45` days, or any value strictly above the warn
  window, with a boundary test at warn+0 and warn+1.
  2026-11-02 09:31Z: the gateway leaf and the CRL were renewed by hand early, by user decision
  (`docs/PKI_PRODUCTION.md`, operational event 2026-11-02). That clears today's red test but does not fix the gap.
  The three device leaves are also at 30 days. Still OPEN.
  Second defect: the renewable flag and the renew action use different boundaries (flag set, nothing renewed).
  Found 2026-11-03 (10:42 IST run: device_001..003 at 30 d and CRL at 29 d flagged renewable, `renewals: []`).
  Renewed by hand 2026-11-03 05:50Z, user decision (`docs/PKI_PRODUCTION.md`). Still OPEN.

  Note 2026-12-04, CRL lapse: the CRL expired 2026-12-03T05:50:40Z because the renewal task could not run without
  Docker Desktop (`docs/PKI_PRODUCTION.md`, operational event 2026-12-03). A host dependency, not the threshold rule.
  Correction 2026-12-04 (owner decision; the text above is kept): P4.9 has ONE rule defect, the leaf boundary.
  The "second defect" is not one: `renewable: true` means a renewal tool exists, not that renewal is due. On
  2026-11-03 the leaves were at 30 d (not < 30) and the CRL at 29 d (not < 12), so `renewals: []` followed the rule.
  No third defect: the CRL lasts 30 d, renews below 12 d and warns below 7 d. Separate operational gaps, still open:
  manual tools do not log to `logs/pki_lifecycle.log`; the task depends on Docker and an active logon. Still OPEN.

  FIXED 2026-12-04 (C-07, #28, code aba05ce; existing text above kept): leaves renew at `days_remaining <= 45`
  (`DEFAULT_THRESHOLD_DAYS`, one constant; 30 < 45 < 90 pinned by test; CRL rule `< 12` unchanged). Boundary tests
  at 30/31/44/45/46 failed before the fix (24 failed on the unfixed tree) and fail again with each guard disabled
  (constant back to 30, exclusive compare, rule off, constant 60). Manual tools (`reissue_leaf.sh`, `ca.sh`) log
  START and rc to `logs/pki_lifecycle.log` (`src=manual`). Renewal now states its Docker dependency
  (`ensure_docker`: launch Docker Desktop, wait <= 300 s, else exit 3 + alert) and the task XML adds a logon trigger.
  NOT fixed: a run that never starts at all (laptop off, no logon) leaves no trace; the task is not installed
  until L-02.
