# P4.8 — RESULT. The remainder is closed; P5 is a checklist, not an investigation.

**Status:** CLOSED 2026-09-04. Plan `P48_PLAN.md` (`a895af1`), committed before any code.
**Predecessor:** P4.7 (`P47_RESULT.md`, `fd1cb23` + `2654907`).
**Character:** PURE WORK. No board, no BTNU press, no ILA arm, no capture campaign, no ESP32,
no v7, no base retrain, no ep2 revival. **P5 was NOT run.**

---

## 0. THE HEADLINE

**All three §0 decisions were ruled by the user and all three were EXECUTED. Nine live flags
became TWELVE.** Every §4 finding is closed. The suite is **987 passed / 0 failed ALONE**
under the full promoted configuration.

And one finding is larger than anything in the plan, because it is the sum of three items the
plan treated separately:

> **THIS DEPLOYMENT HAS NO CERTIFICATE LIFECYCLE AUTOMATION.** **FOUR** dated events are now
> booked — **CRL 2026-10-04**, a **suite red ~2026-10-10**, **gateway leaf 2026-11-09**,
> **device leaves 2026-12-03** — and every certificate one fails **CLOSED**. Each is currently
> prevented only by a human remembering. **An unattended system that needs a human on four
> independent clocks is not unattended.** F10 and (b) both looked like fixes; both were
> **renewals**. The recurrence is the defect, and it is **not** closed.
>
> **And the part not to soften: promoting `ZT_PKI_CRL` is what made 2026-10-04 load-bearing.**
> Before this session the flag was unset, so an expired CRL was **inert**. The promotion was
> the user's ruling and right on the merits, but it converted a dormant risk into an **armed
> 30-day fuse**. Reporting the refresh without that sentence would overstate the improvement.

This is put to the user in §7 with options costed, not decided unilaterally.

---

## 1. THE THREE §0 DECISIONS — RULED, AND WHAT EACH COST

| | decision | ruling | outcome |
|---|---|---|---|
| **(a)** | consensus paging | **YES**, with the two test edits explicitly authorised | promoted `ZT_ALERT_POLICY=consensus` |
| **(b)** | refresh the CRL, then promote | **YES** | `crl.pem` Sep 7 → **Oct 4**; promoted `ZT_PKI_CRL=certs/crl.pem` |
| **(c)** | re-scope the band's two hygiene tests | **YES** | tripwire **converted**, not deleted; promoted `ZT_TRIAGE_BAND=0.0:0.20` |
| **F10** | reissue the device leaves; widen `check_pki()`? | **reissue only** | three leaves rotated; `check_pki()` semantics **untouched** |

### 1.1 (a) — consensus, and the cost stated where it cannot be missed

`ZT_ALERT_POLICY=consensus` is **live**. Under it:

> **A real attack shorter than 3 windows pages NOBODY.**

That is §7's measured "false pages 3 → 0" seen from the other side, and it is now the deployed
behaviour by the user's decision. **It composes with P2b's warm-up hole**: `ZT_WARMUP_EXCLUDE=2`
blinds the first 2 windows of every capture, so **an attack starting at w0 and lasting exactly
3 windows now has two independent reasons never to page** — the first two windows are not
adjudicated, and the one that remains cannot reach the 3-of-10 rung alone. Neither mechanism
is a bug and neither was introduced here; **the composition is the thing to know**, and it is
recorded as the user's call, taken with the trade measured on both sides.

The detection is **not** lost — only the page is withheld. That distinction is now a pinned
contract (`attacks == 1` while `alerts == 0`), because it is what makes the policy defensible
and it is the first thing a reader will doubt.

**On the test edits.** The plan authorised rewriting two reds. **I did not rewrite them, and
the reason matters:** the `any` contract is still the default *and the rollback*, so deleting
its coverage to make room for consensus would have traded one blind spot for another. Instead:

* `pipeline()` is **PINNED** with `alert_policy="any"` — its assertions are byte-identical.
  It previously read `ZT_ALERT_POLICY` off the host, which is why promoting broke it. **A
  fixture that changes contract because of an ambient env var is testing the host, not the
  product.**
* a **new** `consensus_pipeline` fixture carries the new contract, with three new tests:
  a lone attack does **not** page; the window rung firing **does** page; and the **boundary**,
  driven through the real 10:3 rung — **2 of 10 stays silent, 3 of 10 pages.**

Both contracts are now covered independently. **Coverage strictly increased; nothing moved out
to make room.** The other 12 reds were construction sites building deliberately single-trace
pipelines, each pinned with `alert_policy="any"` and an inline reason.

**CREDIT WHERE IT IS DUE, so this is not read as more than it is:** consensus was **not**
uncovered before. `tests/unit/test_alert_policy.py` already pinned withholding (including
`alerts_withheld == 1`), paging on agreement, the no-rung refusal, and the env-armed path.
**What is genuinely new here is the 3-of-10 / 2-of-10 BOUNDARY driven through the real sliding
deque** rather than a hand-set `window_alert` flag — plus F17 below. My first draft of the
lone-attack test asserted only `alerts == 0`, which is **weaker than the test that already
existed**: a zero is equally satisfied by a pipeline that has silently died. It now asserts
`alerts_withheld == 1`, so the withholding is **visible, not merely absent**.

**Correction to P4.7's arithmetic:** the "×2" on `test_process_trace_attack_fires_alert` is not
two tests. `tests/unit/test_ai_defense.py` does `from tests.unit.test_ai_inference import *`,
so it is **one function collected twice**. Fixing the single definition fixed both.

### 1.2 (c) — the tripwire was CONVERTED, and my first reading of it was wrong

I was about to **stop and report** under §3, on the grounds that re-scoping would rest the
claim on a self-declaration. **That reasoning was wrong and the consult caught it.**

The old assertion — `not os.environ.get("ZT_TRIAGE_BAND")` — runs **in today's pytest
process**. The claim it was attached to is **historical**: *these campaigns ran process-scoped,
in August*. An `os.environ` read today has never said anything about August. **It was a
tripwire against future arming, not a witness**, so re-scoping removes no evidence and §3's
stop-condition was never met.

What actually certifies the historical claim is the **chain of committed hive enumerations**
in P4, P4.5, P4.6 and P4.7 — the last of which records the band verified still unset. That is
a contemporaneous first-party observation, and it is strictly better than the `band_scope`
string, which the producer script wrote about itself.

So the tripwire was **converted, not deleted**: both tests now assert the band, *if* armed, is
armed at the **deployed `0.0:0.20`**. The "unset" wire is tripped by the promotion by design;
the wire worth keeping is that the band is never silently **re-tuned**, which is what every
real-silicon figure in those campaigns depends on. `band_scope` and `band == "0.0:0.20"`
survive **verbatim**.

**Verified live, all three arms:** passes unset · passes at `0.0:0.20` · **FAILS at
`0.0:0.35`**. A tripwire that cannot fire is not a tripwire.

---

## 2. §4 FINDINGS — ALL CLOSED

### F10 — the device leaves. **RENEWED, and the plan's dates were already stale.**

`reissue_leaf.sh` for `device_001/002/003`. SANs (`DNS:ztiot-device-00N.ztiot.local`) and EKU
(`clientAuth`) **inherited from the certificate being replaced, never retyped**; chain verifies;
cert/key pairing verified for all three.

| leaf | was | now |
|---|---|---|
| `device_001` | Nov 6 2026 | **Dec 3 2026** |
| `device_002` | Nov 6 2026 | **Dec 3 2026** |
| `device_003` | Nov 6 2026 | **Dec 3 2026** |

`tests/integration/{benchmark,test_e2e}.py` load `device_001.crt`: **104 passed** after.

**`check_pki()` was NOT widened** — the user ruled reissue-only, keeping P4.6's recommendation.
So it remains **blind to 3 of the 5 leaves it protects**. That is now a recorded, accepted
limitation rather than an open finding.

**Two corrections to the plan's own text**, both from re-deriving dates off the certificates
rather than trusting the record: the gateway leaf expires **Nov 9**, not Nov 6; and the plan's
"three device leaves expire 2026-11-06" was the pre-rotation state. **Re-derive dates from the
certificates, never from a document.**

The gateway leaf was **left alone deliberately** — 66 days out, outside `PKI_EXPIRY_WARN_DAYS`,
and rotating it was not in scope. It is in the §7 outage list.

### F14b — the control that could not be turned off. **FIXED, and its blast radius was larger than P4.7 knew.**

`generate_ssl_context(crl_path=None)` meant **two different things** — "I did not say" (inherit
`ZT_PKI_CRL`) and "revocation OFF" — and the caller could not choose. Now:

| `crl_path` | meaning |
|---|---|
| **omitted** | inherit `ZT_PKI_CRL` — unchanged; what every production caller does |
| `None` / `""` | revocation **explicitly OFF** |
| a path | revocation **explicitly ON** from that file |

The asymmetry is deliberate: *omitted* inherits, not `None`. Inverting it would have flipped
every production call site silently — the defect in a new hat.

**CAUSALITY PROVEN, NOT ASSUMED.** With `git stash`, pre-fix, `ZT_PKI_CRL=certs/crl.pem`:
**3 FAILED** in `tests/security/`. Post-fix: **0**. P4.7 filed those as "test-isolation
artefacts", which was right in substance but **one level short of the cause**.

**AND THE PART P4.7 NEVER SAW.** The full suite under the promoted config surfaced **two more
reds of the same class**, in a different file: `test_mtls_handshake_simulation`
(`tests/unit/test_zerotrust.py`, re-exported into `test_zerotrust_policy.py`). It builds
contexts on the session-scoped `throwaway_pki` and **omits** `crl_path`, so once `ZT_PKI_CRL`
was promoted host-wide those contexts armed `VERIFY_CRL_CHECK_LEAF` with the **deployed** CRL
(issuer `CN=ZTIOT Intermediate CA`) against a **throwaway CA** → `unable to get certificate
CRL`. **That is a CRL mismatch, not a revocation.**

This is the general shape and it is worth stating plainly: **`ZT_PKI_CRL` is a GLOBAL that
names ONE CRL, and an omitted `crl_path` inherits it.** Any context built on a PKI other than
the deployed one breaks under it. Harmless in production, where there is one PKI — but it means
**the flag's blast radius is every mTLS context in the process**, not just the gateway's.

Fixed with an explicit opt-out, **not** by passing the throwaway PKI's own CRL: arming
revocation there would add a 24-hour time dependency (the factory's CRL is valid for one day)
to a test whose subject is the TLS 1.3 handshake, and revocation has its own dedicated suite.

### F13 — the RAW front-end. **DISCLOSED, and the real finding is that the definition is UNDECIDABLE.**

A correctly-spelled `ZT_RAW_FRONTEND` gave `ready: true`, exit 0, while LIVE benign
classification collapsed to 0/24 — and readiness never mentioned the front-end at all.

The plan said the hard part is the definition. **The answer is that it cannot be decided from
configuration**, and that is now written into the shipped `detail` string rather than left in a
document:

* front-end **ACTIVE** is domain-**CORRECT** on a board host (benign FP 1.0 → 0.011 on real
  silicon) and domain-**WRONG** on synthetic traces;
* the two are distinguished by **what is on the wire**, and readiness cannot see the wire;
* `ZT_BOARD_SERIAL` is the only hint and **is not a discriminator** — if it is set, the
  front-end is *already* resolving through the registry. So **the genuinely dangerous state —
  a BOARD host with the front-end OFF, the FP 1.0 configuration — is undetectable.**

So the entry reports **what the front-end IS**, not whether it is good: a real narrowing of
what the classifier is valid for. Emitted **only when active**, which is also what keeps it
monotone (F15). The undecidability caveat is **pinned by a test**, so it cannot be deleted by
someone who believes the definition was settled.

**FOR P5:** arming the front-end makes `degraded` non-empty, so **the front-end must not be
paired with `ZT_READY_STRICT`** (`readiness_report`: `if strict and degraded: ready = False`).
`ZT_READY_STRICT` is held unset, so this is safe today — but P5 arms the front-end
process-scoped and must not arm both.

### F15 — the disclosure got quieter as the system got sicker. **FIXED, and the plan's own gate was FALSE.**

Measured, from `vlsi/reports/p47_all_on_probe.json`:

```
baseline               [root of trust, alert delivery, PKI anchor]   ready TRUE
only_ZT_HSM_BACKEND    [alert delivery, PKI anchor]                  ready FALSE
ALL_ON                 [PKI anchor]                                  ready FALSE
```

**TWO causes, and only one is a bug:**

1. **The bug.** `ZT_HSM_BACKEND=pkcs11` with no token makes `check_hsm()` return `ok: False`
   with `emulated: False`. The "root of trust" branch keys on `emulated`, so the capability
   going from **DEGRADED to BROKEN made it VANISH.**
2. **Not a bug.** ALL_ON also arms `ZT_ALERT_WEBHOOK_URL` *and* `ZT_ALERT_CHANNELS=webhook`,
   so "alert delivery" leaves the list because delivery is genuinely armed.

**THE PLAN'S GATE IS FALSIFIED BY CAUSE 2.** `P48_PLAN.md` §4 asked for "a test that the
degraded list never shrinks as flags are added — that is the invariant, and it is checkable".
It is checkable and it is **false**: a shrink caused by a genuine repair is correct, and that
test would forbid ever fixing anything. **A gate that fails is the finding** (§9), so it is
reported rather than quietly satisfied.

The correct invariant is over **(capability, health)** pairs, not names:

> **A capability's DISCLOSED health may never be better than its TRUE health.**

Implemented: any core check with **`ok is False`** is disclosed as `severity: "broken"`, and
every pre-existing entry now carries `severity: "degraded"`. **`ok is False`, not `not ok`** —
a check that omits the key is a different defect and must not be relabelled as a broken
capability an operator cannot act on (`check_hsm()` has a branch returning `emulated: None`).

Pinned by: all **8** combinations of core-check outcomes exhaustively; the baseline-vs-ALL_ON
pair asserting root-of-trust gets strictly **louder**; that every entry carries a severity; and
that a missing `ok` key is **not** reported broken. **Scope, stated so it is not over-read:
`degraded_capabilities()` sees `core` only — `services` are outside this invariant.**

### F16 — NEW. **`ZT_PKI_CRL` is a process-global that names ONE CRL.** *(reported, not built)*

Separated out of F14b because it is **a design property of the flag, not a test bug**, and the
next person to add a test PKI will hit it again.

`generate_ssl_context` inherits `ZT_PKI_CRL` whenever `crl_path` is omitted. That CRL covers
**one issuer**. So **every mTLS context built anywhere in the process on any other PKI** arms
`VERIFY_CRL_CHECK_LEAF` against a CRL that cannot cover it, and dies on `unable to get
certificate CRL` — a **mismatch**, not a revocation.

Harmless in production, where there is exactly one PKI. But it is why the same defect surfaced
in **two** files P4.7 never reached, and it will recur.

**The durable fix, deliberately NOT built here:** `generate_ssl_context` should **warn (or
refuse) when the CRL's issuer does not match the CA bundle it was handed** — the mismatch is
detectable at context-construction time, before any handshake. That is a behaviour change to a
security-critical path and §0 authorised no such thing, so it is **reported for a future item**.

### F17 — NEW, AND THE PROMOTION OPENED IT. **Delivery was proven only under a policy that is no longer live.** *(FIXED)*

`test_alert_chain_e2e.py` and `test_alert_webhook.py` are what prove P3's gate — *a detection
reaches a human on both surfaces*. Their fixtures build predictions with `window_alert: False`,
so **under the newly deployed consensus policy those detections would not dispatch at all.**
Pinning them to `"any"` (§1.1) was the correct local fix, but the consequence was:

> **After promoting consensus, NO test exercised alert delivery under the configuration that
> is actually deployed.** The webhook chain was proven only under the rolled-back policy.

That is not a relaxation — **the coverage never existed** — it is a hole the promotion opened,
and closing it is part of promoting the flag honestly. **Closed**, with both arms on the
delivery path:

* **consensus + rung agreeing → the page crosses the socket**, receipted at the receiver
  (`{"webhook": 200}`) and visible on the operator route. If this fails, the deployed
  configuration cannot page anybody.
* **consensus + a LONE attack → NOTHING crosses the socket.** Pinned on the *delivery* path
  because that is where an operator would look for it.

Two details worth carrying: the second arm needed the mock to **keep** `enable_sliding_window`
(the "any" fixtures strip it, which disarms the rung, and consensus without a rung refuses to
construct); and the first needed a **distinct device id**, because the 60 s dedup had already
paged that device in an earlier test. **The dedup is a deployed guardrail and was not touched
to make a test pass.**

---

## 3. §5 — THE `ZT_TRIAGE_PERSIST` INERTNESS I CARRIED. CLOSED BY PRODUCING A ROW.

P4.7 claimed persist "gives the triage queue a producer". **That was wrong** and was corrected
in `2654907`: the **band** produces the quarantine decision, persist only **writes** one.
**Arming a writer is not arming a producer.**

(c) armed the band, so this resolves — but **verified by producing a row, never by reading the
flag**, because a queue that has never held a row is §4.8 unchanged. In an isolated sqlite
(`ZT_QUEUE_DB`; the deployed queue untouched):

```
triage_persist_inert   True  ->  FALSE          (once the band was armed)
rows                   0     ->  1              on decision="quarantine", margin 0.10
row: device=devQ class=DPA margin=0.1 band='0.0:0.20' model=v6 feature_len=88 verdict=None
NEGATIVE CONTROL: decision="allow", margin 0.95  ->  still 1
```

**The queue has a real producer, demonstrated end to end, with a control proving it does not
simply write everything.** §4.8's zero was for want of exactly this.

---

## 4. GATES — EVERY ONE MET

| gate | required | actual |
|---|---|---|
| full suite **ALONE** | ≥ 962/0 + additions | **987 passed / 0 failed** (201 s) |
| additions, pre-registered | stated in advance | **exactly 25** = 15 (F15/F13) + 2 (CRL) + 3 (consensus) ×2 star-import + 2 (F17 delivery) |
| five frozen md5s | unchanged | **all 5 unchanged** |
| model artefacts vs committed blobs | 0 drifted | **0 of 33 tracked** |
| nine prior live flags | undisturbed | **undisturbed**, read fresh from the hive |
| `setx` | only what §0 authorised | **exactly 3**, all ruled |
| bars, bands, thresholds | none re-tuned | **none** — 60 s dedup, 10:3 rung, 0.20 band, `PKI_EXPIRY_WARN_DAYS` all untouched |
| tests | none relaxed | **none relaxed** — see §6 |
| committed | no keys, certs, or captures | **none** |

The suite was run **ALONE**. An earlier concurrent run showed `test_single_latency_under_target`
red; it passes alone and is the known wall-clock flake, **not** a regression.

### 4.1 The twelve live flags, read fresh from the hive after promotion

```
ZT_MODEL_VERSION=v6      ZT_WINDOW_ALERT=10:3     ZT_TRIAGE_UI=1
ZT_WARMUP_EXCLUDE=2      ZT_TRIAGE_PERSIST=1      ZT_ALERT_CHANNELS=webhook
GATEWAY_CA=certs/ca-chain.crt   GATEWAY_CERT=certs/gateway.crt   GATEWAY_KEY=certs/gateway.key
ZT_ALERT_POLICY=consensus       ZT_PKI_CRL=certs/crl.pem         ZT_TRIAGE_BAND=0.0:0.20
```

**Inventory 9 live → 12 live of 19.** Rollback per flag: **`setx <FLAG> ""` + a new shell.**

---

## 5. THE CRL, AND THE TOOL THAT DID NOT EXIST

**`openssl ca -gencrl` lived in exactly ONE place: `gen_pki.sh`**, which mints a **NEW ROOT**.
So the only committed way to refresh an expiring CRL was a fleet-invalidating rebuild —
precisely the trap `reissue_leaf.sh` was written to close, with the CRL still inside it.

**Built `deployment/scripts/reissue_crl.sh`.** Root (2036) and intermediate (2031) untouched;
`crl-db/index.txt` + `crlnumber` — **the revocation ledger** — preserved, where `gen_pki.sh`
truncates them. Three checks before installing, and the first two are **not the same check**:

1. issuer **DN** matches the intermediate — *a name*;
2. **`openssl crl -CAfile ca-chain.crt -verify`** — *a signature*. Anyone can put a name in a file;
3. the revocation count is **non-decreasing**. A CRL that forgets a revocation fails **OPEN**
   and nobody notices; an expired one fails **CLOSED** and everybody does.

Run: **Sep 7 → Oct 4 2026**, signature verified, 0 → 0 revocations, backup taken.

### 5.1 Fail-closed — PROVEN, not assumed

§2.7 P3 armed revocation and proved the **revoked** path. It never proved the **expired** path
— which is the failure this deployment will actually meet. A real TLS 1.3 loopback handshake,
with a **non-revoked** leaf whose issuer the CRL **does** cover, so the only thing wrong is the
date:

```
server: SSLCertVerificationError ... certificate verify failed: CRL has expired
```

**Exactly `CRL has expired`, and NOT `unable to get certificate CRL`** — the distinction that
makes this evidence rather than a misconfigured test. Plus a **control**: same leaf, same key,
same code path, CRL re-signed at a *current* window → **connects**. Both are permanent tests.

Its own defective control was fixed too (F14b): `test_without_crl_checking_the_revoked_device_connects`
passed `crl_path=None` intending OFF and would have **silently re-armed** the moment
`ZT_PKI_CRL` was promoted. **A control that cannot be turned off is not a control.**

---

## 6. DID I RELAX ANYTHING? — THE AUDIT, BECAUSE THIS IS THE EASY THING TO TALK ONESELF INTO

§7 forbids relaxing tests; §1.3 and §3 were the only authorised edits. Every test edit made:

| edit | what changed | relaxation? |
|---|---|---|
| `pipeline()` + 12 sites | added `alert_policy="any"` | **No** — pins an implicit ambient dependency. Assertions byte-identical |
| 2 band hygiene tests | subject moved host → deployed-value | **No** — authorised (§0 c); `band_scope`/`band` verbatim; tripwire converted and **proven to still fire** |
| `test_crl_revocation` controls | `crl_path=None` → named `CRL_OFF` | **No** — makes the call site say what it already meant |
| `test_mtls_handshake_simulation` | omitted → explicit `crl_path=None` | **No** — restores pre-promotion behaviour exactly; removes an ambient dependency |
| **new** consensus tests (3) | — | **added** coverage |
| **new** F15/F13 tests (15) | — | **added** coverage |
| **new** CRL expiry tests (2) | — | **added** coverage |

**No assertion was weakened, no bar moved, and no test deleted.** Two subjects moved, both
under explicit authorisation, and both left **more** wired than they found. The one place a
gate was *not* satisfied — F15's "never shrinks" — is **reported as false** rather than
massaged into passing.

---

## 7. OPEN, AND OWED TO THE USER — THE RECURRENCE

**Nothing here is blocked on quality; all of it is policy.**

### 7.1 THE ONE THAT MATTERS: three booked fail-closed outages

| date | event | blast radius |
|---|---|---|
| **2026-10-04** | `certs/crl.pem` expires (`default_crl_days = 30`) | **every** mTLS handshake, fail-closed |
| **~2026-10-10** | `test_the_live_gateway_leaf_is_outside_the_warn_window` reds | **suite red** — the Nov 9 leaf enters the 30-day warn window |
| **2026-11-09** | gateway leaf expires | **every** device connection |
| **2026-12-03** | device leaves ×3 expire | those devices; `benchmark`/`test_e2e` red |

The **Oct 10** row is a deliberate calendar alarm and **not a regression** — it is the signal
working. It is also, at 36 days out, **nearer than two of the three certificate dates**, which
is why it belongs in this table rather than in a footnote.

**Options, costed, NOT chosen unilaterally:**

1. **Longer validity** (`DAYS_CRL=90`, 90-day leaves already). Cheapest; **weakens revocation
   freshness** — a revoked device stays trusted until the next CRL. Contradicts the point of
   arming `ZT_PKI_CRL` at all.
2. **A scheduled refresh** — `reissue_crl.sh` + `reissue_leaf.sh` both exist and are safe now,
   so this is a scheduler and an alert, not new crypto. **The only option that actually makes
   the system unattended.** Costs: something must own the schedule on a host that is currently
   a laptop.
3. **Leave CRL checking off.** Removes one of the three clocks; discards the revocation
   enforcement §2.7 built and (b) just promoted.

**Recommendation: (2)**, and it is the only one that answers the finding rather than deferring
it. But it is a real operational commitment and it is the user's to make.

### 7.1b A one-line question: rotate the gateway leaf now?

I did **not** rotate it — 66 days out, outside the warn window, and outside this item's scope.
But `reissue_leaf.sh gateway` is the same zero-risk command already run three times today, and
the **Oct 10 suite red is the nearest deadline of the four**. Rotating now would clear both the
Oct 10 alarm and the Nov 9 outage in one command. **Say the word and it is one line.** Left
undone deliberately rather than assumed either way.

### 7.2 Smaller, carried

* **`check_pki()` stays blind to 3 of the 5 leaves it protects** — ruled, accepted, recorded.
* **F16 — `ZT_PKI_CRL` is a process-global naming ONE CRL.** Any mTLS context built on a
  different PKI breaks under it. Harmless in production; a trap for any future test or tool.
  **The durable fix — refuse or warn on a CRL-issuer/CA-bundle mismatch at construction — is
  reported, not built**, because it changes a security-critical path and §0 authorised no such
  change.
* **Consensus + warm-up compose** (§1.1): an attack at w0 lasting exactly 3 windows has two
  independent reasons never to page. Accepted by the user; recorded so P5 does not read it as
  a detector failure.
* **`ZT_READY_STRICT` must not be paired with the RAW front-end** (§2/F13).

---

## 8. P5 IS NOW A CHECKLIST

1. **`python tools/preflight.py` FIRST** — names every missing non-repo artefact in one command.
2. **TWELVE flags are live, not nine, not four.** **`setx` writes the hive and NEVER reaches a
   running shell** — open a NEW shell or carry all twelve explicitly, or P5 measures the
   pre-promotion configuration while claiming otherwise. *(Hit again this session, in §5's
   first attempt: the band read `active: False` until the value was carried explicitly.)*
3. **RECORD THE CONFIGURATION MEASURED.** Three flags landed after P4.6's rehearsal, and one of
   them — consensus — **changes what "an alert" means**. P5's alert numbers are **NOT**
   comparable to P4.6's without saying so.
4. **Arm the RAW front-end PROCESS-SCOPED** via `ZT_BOARD_SERIAL` → `boards.yaml`, as run
   `6afaf3f` did. On real silicon this is **required** (FP 1.0 → 0.011). **This is an arm, not
   a promotion** — `ZT_RAW_FRONTEND` is never promotable here. **Do not pair it with
   `ZT_READY_STRICT`.**
5. **Do not arm everything.** ALL_ON is a broken configuration (`ready: false`, benign 0/24).
6. **Read the DEGRADED list, not the `ready` boolean** — and it now carries `severity`, so
   `broken` entries are distinguishable from `degraded` ones at a glance.
7. **`--check` cannot see `ZT_PKI_STRICT` or `ZT_BOARD_SERIAL`. The SUITE is the instrument.**
8. Run with **`--alert-webhook`** (P4.5/Q1), and pass **ALL FOUR** `MonitoringPipeline` args or
   delivery silently no-ops (F9).
9. **The queue now has a producer** (§3). A depth of 0 in P5 is, for the first time, a
   **measurement** rather than an artefact of configuration — but only if the band is carried
   into the run (see 2).
10. **Measure alert delivery under CONSENSUS specifically** (F17). P5's alert-chain numbers
    are the first live ones taken under a policy that **withholds** pages. A page count lower
    than P4.6's is the expected, deliberate result — **not** a delivery regression — and the
    run must say which policy produced it. Report **`alerts_withheld` alongside `alerts`**, or
    a withheld page and a lost page look identical in the artefact.

---

## 9. PROCESS

**The advisor consult HAPPENED, twice, as §7 required** — once before committing to the
approach and once before declaring done. It was owed from P4.6 and P4.7 and did not occur in
either; P4.7's result doc briefly claimed it had, and retracted it. **This session is the first
time the requirement was actually met.**

It was not ceremonial. The first consult changed the work in five places, and two of them
would have been outright errors:

* **(c) — I was about to stop and report**, on reasoning that contained a factual error about
  what the `os.environ` assertion proved. The consult caught the error; the item was closable
  all along.
* **F15 — I was about to fall back to a hardcoded baseline-vs-ALL_ON regression test** after
  correctly finding the plan's gate false. The (capability, health) invariant is strictly
  stronger and no harder to write.
* **(a) — I was about to arm a window rung on the shared `pipeline()` fixture**, which would
  have silently deleted `test_process_trace_normal`'s single-trace coverage.
* **(b) — the DN-vs-signature distinction, the revocation-count guard, `index.txt.attr`, and
  the `CRL has expired` vs `unable to get certificate CRL` requirement** all came from the
  consult; without the last one I would have proven the wrong thing and called it a pass.
* **F13 — the undecidability** was a footnote in my plan and is the finding.

**One process failure, disclosed:** I rotated the three device leaves **while the first consult
was still running**, which is exactly the "consult before committing" rule I was executing.
Nothing was harmed — the rotation was routine and the consult confirmed it clean — but the
sequencing was wrong and the second consult was held properly.

---

## 10. WHAT WAS NOT DONE, DELIBERATELY

* **P5 was NOT run.** It is board-bound and is a separate session.
* **The gateway leaf was not rotated** — 66 days out, outside the warn window, not in scope.
* **`check_pki()` was not widened** — the user ruled reissue-only.
* **The 30-day recurrence was not unilaterally "fixed"** by raising `default_crl_days`. That is
  a revocation-freshness policy change wearing a maintenance costume, and it is §7.1's decision.
* **No promotion beyond the three §0 authorised.** `ZT_READY_STRICT`, `ZT_HSM_BACKEND`,
  `ZT_PKI_STRICT`, `ZT_RAW_FRONTEND`, `ZT_BOARD_SERIAL`, `ZT_HSM_PKCS11_LIB` and
  `ZT_ALERT_WEBHOOK_URL` remain held, each for the reason P4.7 recorded.
