# PRODUCTION READINESS — the inputs only you can supply

**Written 2026-09-05, at the close of the production-enablement item (E1/E2/E3).**

Everything in that item that could be done without you **is done**. What is left
is a short list of things that are blocked on a value, a purchase or an account —
not on work. Each entry below says what is needed, why nothing else can
substitute, and what happens the moment it arrives.

Paste this whole file into a fresh session when you have any one of them. They
are independent: supplying one does not require the others.

---

## 1. A real alert destination — **the smallest and highest-value one**

**STATUS 2026-09-10: DONE.** Armed to an ntfy.sh topic (the URL lives in the
`HKCU:\Environment` hive only); the degraded list went 3 -> 2. P5 delivered a
positive-control page through it (`P5_RESULT.md`).

**What is needed:** one webhook URL you own that answers 2xx **to this
project's raw JSON body**. ntfy (what this host uses) or any endpoint that
accepts an arbitrary JSON POST will do.

**CORRECTION (2026-09-10) — a raw Slack, Teams or Discord incoming webhook is
NOT enough, and an earlier version of this line said it was.** `post_alert`
(`core/ai_defense/alert_webhook.py`) and `probe_payload()` POST the project's
own alert dict as raw JSON, with no `text` key (Slack) and no `content` key
(Discord). Those providers answer **HTTP 400**, so the probe refuses to arm and
every page would count as a delivery failure. A chat destination needs a
translating relay in front of it; no such shim exists in this repo.

**Why nothing else substitutes:** the delivery chain is *proven* — a detection
inside `MonitoringPipeline.process_trace` causes a real POST that leaves the
process, is receipted 2xx by a separate process, and is counted only on that
receipt (`models/robustness/reports/e1_alert_delivery.json`, gate PASS). What
cannot be proven without a real destination is that a **human** learns of a
detection. The local receiver reaches a file, not a person.

**Why the localhost URL was NOT promoted:** measured this session, an armed URL
at a dead endpoint costs the serving loop **2234 ms per detection** and — worse —
**removes** the `alert delivery` entry from the readiness degraded list, because
`alert_webhook_armed` is computed from the URL alone. A 127.0.0.1 URL is dead
whenever the receiver is not running, so promoting it would make the
configuration quieter without making it better. That is the one thing this
project's readiness rules forbid.

**When it arrives — three commands, in this order:**

```powershell
# 1. PROBE FIRST. Sends one clearly-marked non-alert payload. Exit 0 = receipted.
python tools/preflight.py --probe-webhook "https://hooks.example/YOUR/URL"

# 2. Only on a 2xx, arm it. ON IS TWO VARIABLES; the channel is already live.
setx ZT_ALERT_WEBHOOK_URL "https://hooks.example/YOUR/URL"
#    ZT_ALERT_CHANNELS=webhook is ALREADY promoted. Do not unset it.

# 3. New shell, then verify from the hive and read the DEGRADED list.
python -m gateway --check
```

**Two things to know before you paste a URL:**

* It lands in the **registry hive** (`HKCU:\Environment`). It must never be
  committed. Nothing in this repo writes it to a file.
* **The test suite POSTs about 2 real alerts** to whatever is armed. Do not run
  the suite with a production pager armed unless you want those pages.

**Expected effect:** the `alert delivery` degraded entry disappears — the only
one of the three that a single value closes outright.

---

## 2. A PKCS#11 hardware token — a purchase, ~€79

**What is needed:** a physical token, and the absolute path to its PKCS#11
`.dll`. **Recommendation, already made for you: a Nitrokey HSM 2** (~€79,
OpenSC ships a maintained Windows installer, no connector service, on-token
EC P-256 keygen). A YubiKey 5 you already own is an acceptable cheaper
substitute. Full comparison and per-vendor DLL paths:
`docs/HSM_HARDWARE_BRINGUP.md` §"E2 (2026-09-05)".

**Why nothing else substitutes:** the software backend's cryptography is real,
but the private keys live in ordinary process memory, so an attacker with
code execution on this host can extract the device-identity keys. A token is
specifically the control against that. And there is **no software rehearsal
available on this host**: SoftHSM2 has no Windows build and there is no WSL, so
the `pkcs11` code path cannot be exercised at all until hardware arrives.

**When it arrives:**

```powershell
pip install -r requirements-hsm.txt
python tools/preflight.py --probe-hsm        # READ THE VERDICT FIRST
setx ZT_HSM_PKCS11_LIB "<the vendor .dll>"   # then, and only then, arm
setx ZT_HSM_BACKEND pkcs11
```

The probe never logs in, so it cannot decrement the token's PIN retry counter,
and it names which of five stages blocked you. **Arming the backend before the
probe says USABLE is the mistake to avoid:** it is fail-closed by design, so the
gateway will simply not be ready, and the targeted suite answers with 1 failed
and 25 errors. Those 25 are correct and must not be relaxed.

**Also required, and not automatable:** keys must be generated **on the token**
and every certificate issued against a `sim`-era key must be revoked. Migration
is re-keying, not copying — `docs/HSM_HARDWARE_BRINGUP.md` §"Key migration".

---

## 3. A Certificate Authority — an account or a subscription

**What is needed:** one of

* **C2, the recommendation** — a managed private CA (AWS Private CA ≈ $400/month,
  or an internal corporate CA if your organisation already runs one). Needed:
  the CA's certificate chain, and a way to have leaves signed.
* **C3, ACME/Let's Encrypt** — needs a **public DNS name** the gateway does not
  currently have. Cheapest, and the only option that renews the gateway leaf
  with no human, so it becomes the right answer as soon as there is a hostname.
* **C1, your own offline root** — needs a ceremony and a custody commitment, not
  a purchase. The right answer only if an external anchor is unacceptable.

**Why nothing else substitutes:** the current anchor's private key sits on this
host's filesystem with no HSM, no passphrase and no custody record. Anyone who
can read `certs/` can mint a certificate this gateway trusts. No amount of local
work changes that; it needs a key this repo has never held.

**When it arrives — they promote together or not at all:**

```powershell
setx GATEWAY_CA   "<chain from the real CA>"
setx GATEWAY_CERT "<leaf signed by it>"
setx GATEWAY_KEY  "<its key>"
setx ZT_PKI_STRICT 1        # SAME ACT. Strict mode REFUSES the dev root, so
                            # there is no valid arm with one armed and not the other.
```

Then prove it with the existing positive control: a revoked leaf must be
rejected, an unrevoked one must connect, and it must connect again with checking
off.

**The decision recorded in the meantime:** stay on the development root **by
choice, dated 2026-09-05**, with C2 as the named target
(`docs/PKI_PRODUCTION.md` §"E3"). A chosen dev root is a different posture from
an inherited one, and readiness keeps disclosing it either way — the entry
describes the key custody, not the intent.

---

## What is NOT waiting on you

Recorded so a fresh session does not re-open any of it:

* **Alert delivery is proven end to end** across a process boundary, with a
  positive control, a negative control, and a control for the negative control.
  Gate PASS.
* **A reachability probe exists** for both a webhook (`--probe-webhook`) and a
  token (`--probe-hsm`), because in both cases the configuration can be checked
  for well-formedness without telling you whether it will work.
* **`PyKCS11` is packaged** in `requirements-hsm.txt`, kept out of the default
  install on purpose.
* **The PKI renewal task genuinely runs** — verified against the CRL it actually
  reissued, not merely against a green task history.
* **The dated PKI events are clear:** leaves to 2026-12-03 (89 days), CRL to
  2026-10-04 (29 days), nothing inside its renewal threshold.
* **The F15 louder-disclosure branch still fires** — armed with no token,
  readiness reports `broken | root of trust` and `ready: false`.

## The one limit that is not an input

The PKI renewal task runs only while this account is logged on. A laptop shut
for the last 10 days of the CRL window reaches a fail-closed outage anyway. That
is a property of hosting a fail-closed gateway on a laptop, and it is not fixed
by any value you can paste — it is fixed by a host that stays on.
