# Binding a real PKCS#11 token (HSM hardware bring-up)

Workstream D3. This document covers what the HSM layer is today, the exact
steps to bind a real token, and an honest statement of what is *not* hardware.

---

## Limitation: software-emulated root of trust

**The deployed system's root of trust is software-emulated, not hardware.**

On the development and evaluation host (Windows 11, no SoftHSM2, no PKCS#11
module), `ZT_HSM_BACKEND` resolves to `sim`. Key generation, storage, wrapping,
signing and PIN handling are performed by the in-repo `hw_sim` PKCS#11 bridge
together with the `cryptography` library. The cryptography itself is real and
standards-conformant — AES-256-GCM, RSA-4096, EC-P256; encrypt/decrypt
round-trips and signatures verify — but the **private key material lives in
ordinary process memory and on the ordinary filesystem**. It is not sealed in
tamper-resistant hardware, there is no secure element, and there is no
hardware-enforced non-exportability, no on-token PIN retry counter, and no
physical anti-tamper response.

Therefore every security property of this system that would ordinarily rest on
hardware key custody instead rests on the confidentiality of the host operating
system. An attacker with code execution or memory-read access on the gateway
host can extract the device-identity private keys. A real HSM is specifically
the control that prevents that, and it is absent.

All side-channel results, attack-detection accuracy figures and zero-trust
policy-enforcement results in this project are unaffected by this limitation —
they do not depend on key custody. What is affected is the key-compromise
threat model, and it should be read as: **emulated root of trust, hardware
migration path implemented and tested but not exercised against a physical
token.**

The readiness endpoint reports this without being asked. `GET /ready` and
`python -m gateway --check` return, for the HSM check:

```json
{"name": "hsm", "ok": true, "backend": "sim", "emulated": true,
 "detail": "software-emulated root of trust; see docs/HSM_HARDWARE_BRINGUP.md"}
```

`emulated: true` is the field to read. It is never suppressed and never
inferred — it is derived from the backend that actually opened.

---

## Backend selection

| variable | values | meaning |
|---|---|---|
| `ZT_HSM_BACKEND` | unset / `sim` / `pkcs11` | which backend to open. Unset = `sim` = pre-D3 behaviour, byte-identical. |
| `ZT_HSM_PKCS11_LIB` | path | filesystem path to the native PKCS#11 shared module. Required by `pkcs11`. |
| `HSM_TOKEN_LABEL` | string | token/slot label to bind. Default `ztiot-token`. |
| `HSM_PIN` | string | user PIN. In production this must not be a shipped dev literal — see D2. |

**There is no silent fallback.** If `ZT_HSM_BACKEND=pkcs11` and the PyKCS11
package, the module path, or the labelled token is missing, the gateway raises
`HSMBackendUnavailableError` and the readiness check fails with
`ok: false`. It will *not* quietly open the software bridge instead. This is
deliberate: a silent downgrade would render a green readiness report that
claims a hardware root of trust the deployment does not have. An unrecognised
value (a typo such as `pkcs-11`) is likewise an error, not a fallback.

Because a missing backend is a configuration fault rather than a transient
one, it is raised on the first attempt and bypasses `connect()`'s retry loop.

---

## E2 (2026-09-05): the state on THIS host, and the recommendation

Gate 0 of `PRODUCTION_ENABLEMENT_PLAN.md` asked whether a real PKCS#11 token is
on or reachable from this host. **Answer: no**, and the user asked for the
choice to be made and the ground prepared. So this section is the decision, and
the item closes as *documented*, not as degraded-by-accident.

### What was verified, not assumed

* `ZT_HSM_BACKEND` and `ZT_HSM_PKCS11_LIB` are **unset**; the backend resolves
  to `sim` and `check_hsm()` reports `emulated: true`.
* The **F15 branch still fires.** Armed with `ZT_HSM_BACKEND=pkcs11` on this
  tokenless host, readiness returns `ready: false` with
  `broken | root of trust | the hsm dependency did not come up` — the entry gets
  *louder*, not shorter, which is the property P4.7 added it to guarantee. The
  underlying error is `HSMBackendUnavailableError`, `emulated: false`,
  `ok: false`. **Do not "fix" that by relaxing it**; it is the correct response
  to a missing token.
* The first thing missing is not the token, it is the **package**: `PyKCS11` is
  not installed and is in no requirements file. It is now in
  `requirements-hsm.txt`, deliberately kept out of `requirements.txt` — see that
  file's header for why installing it by default would make the failure message
  *less* honest.

### There is no software rehearsal available on Windows

The SoftHSM2 rehearsal below is a Linux path. This host is Windows 11 with no
WSL, and SoftHSM2 has no supported Windows build, so **the `pkcs11` code path
cannot be exercised on this host at all** until real hardware arrives. That is
the honest limit: the migration is implemented and unit-tested, and it has never
opened a token.

### Recommendation: a Nitrokey HSM 2 (or a YubiKey 5, if one is already owned)

| option | ~cost | Windows PKCS#11 module | verdict |
|---|---|---|---|
| **Nitrokey HSM 2** | ~€79 | `opensc-pkcs11.dll` (OpenSC MSI installer) | **RECOMMENDED.** OpenSC ships a maintained Windows installer, the token is USB-CCID so no connector service is needed, and on-token EC P-256 keygen is exactly what the migration section below requires. |
| YubiKey 5 (PIV applet) | ~€55, often already owned | `ykcs11.dll` (YubiKey Manager / yubico-piv-tool) | Acceptable and cheapest **if one is already to hand**. The PIV applet caps you at a handful of key slots, which is fine for a gateway identity key and awkward for per-device keys. |
| YubiHSM 2 | ~€650 | `yubihsm_pkcs11.dll` | Best security envelope, and the only option here that needs the **`yubihsm-connector` service running** before the DLL will load — a Windows-specific failure mode the probe reports as `blocked_at: "lib_load"`. Not worth the cost at this stage. |
| Cloud KMS (Azure Key Vault / AWS CloudHSM) | subscription | vendor PKCS#11 provider | Deferred on purpose: it moves the root of trust off the box, which is a different architecture, not a bring-up. |

**Nothing has been purchased.** This is a recommendation with the ground
prepared, so that bring-up is a config act rather than a code change.

### Bring-up on this host once a token exists — probe FIRST

`ZT_HSM_BACKEND=pkcs11` is fail-closed: armed with no usable token it does not
degrade, it fails, and the targeted suite answers with 1 failed + 25 errors.
So the order matters, and there is now a probe that answers the question without
paying that price. It **never logs in**, so it cannot decrement the token's PIN
retry counter — the one irreversible thing a naive pre-flight could do.

```powershell
pip install -r requirements-hsm.txt

# 1. READ THE VERDICT FIRST. Exits 0 only when a labelled token is present.
python tools/preflight.py --probe-hsm
#    blocked at 'package'     -> the pip install above did not take
#    blocked at 'lib_path'    -> set ZT_HSM_PKCS11_LIB to the vendor .dll
#    blocked at 'lib_load'    -> 32-bit DLL under 64-bit Python, or a missing
#                                vendor connector service (YubiHSM 2)
#    blocked at 'slots'       -> the token is not plugged in
#    blocked at 'token_label' -> the labels it DID find are listed; match one

$env:ZT_HSM_PKCS11_LIB = "C:\Program Files\OpenSC Project\OpenSC\pkcs11\opensc-pkcs11.dll"
python tools/preflight.py --probe-hsm      # expect USABLE

# 2. Only now arm, and arm BOTH variables in one act.
setx ZT_HSM_PKCS11_LIB "C:\Program Files\OpenSC Project\OpenSC\pkcs11\opensc-pkcs11.dll"
setx ZT_HSM_BACKEND pkcs11
#    a NEW shell is required: setx writes the hive, not this process block.

# 3. Verify from the hive, not from the process, and read the DEGRADED list.
python -m gateway --check                  # expect backend pkcs11, emulated false
```

Rollback stays one line per variable: `setx ZT_HSM_BACKEND ""` and
`setx ZT_HSM_PKCS11_LIB ""`, then a new shell.

---

## Bring-up: SoftHSM2 (Linux, no purchase required)

SoftHSM2 is still software, so it does **not** clear the limitation above. It
is useful for exercising the real PyKCS11 code path end to end before spending
money on a token.

```bash
sudo apt-get install -y softhsm2 opensc
pip install PyKCS11

softhsm2-util --init-token --slot 0 --label ztiot-token \
              --pin 123456 --so-pin 12345678

export ZT_HSM_BACKEND=pkcs11
export ZT_HSM_PKCS11_LIB=/usr/lib/softhsm/libsofthsm2.so
export HSM_TOKEN_LABEL=ztiot-token
export HSM_PIN=<real-pin>

python -m gateway --check     # expect backend "pkcs11", emulated false
```

`emulated: false` here means "a real PKCS#11 module answered", not "tamper
resistant hardware". Record which module was used when reporting results.

## Bring-up: YubiHSM 2 or Nitrokey HSM (actual hardware)

```bash
# YubiHSM 2 — via the yubihsm-connector + PKCS#11 module
export ZT_HSM_PKCS11_LIB=/usr/lib/x86_64-linux-gnu/pkcs11/yubihsm_pkcs11.so
# Nitrokey HSM / SmartCard-HSM — via OpenSC
export ZT_HSM_PKCS11_LIB=/usr/lib/x86_64-linux-gnu/opensc-pkcs11.so

export ZT_HSM_BACKEND=pkcs11
export HSM_TOKEN_LABEL=ztiot-token
export HSM_PIN=<real-pin>

pkcs11-tool --module "$ZT_HSM_PKCS11_LIB" --list-slots   # confirm the label
python -m gateway --check
```

On Windows, point `ZT_HSM_PKCS11_LIB` at the vendor DLL and promote the
variables with `setx` (user scope), then open a new shell.

---

## Key migration

Keys created under `sim` live in process memory and the repo's simulated token
store; they are **not** transferable into a real HSM, and should not be. A real
token's value comes from keys that were generated on-token and have never
existed outside it.

1. Stand up the token and confirm `python -m gateway --check` reports
   `backend: "pkcs11", emulated: false`.
2. Generate device-identity keys **on the token** (non-exportable):
   ```bash
   pkcs11-tool --module "$ZT_HSM_PKCS11_LIB" --login --pin "$HSM_PIN" \
               --keypairgen --key-type EC:prime256v1 \
               --label ztiot-device-identity --id 01 \
               --usage-sign --private --sensitive
   ```
3. Issue fresh certificates against the new public keys
   (`deployment/scripts/gen_pki.sh`) and re-enrol devices.
4. **Revoke** every certificate issued against a `sim`-era key. Treat all of
   them as compromised — they were extractable by definition.
5. Destroy the `sim` key store and rotate `HSM_PIN` / `HSM_SO_PIN` away from
   the shipped development literals (D2 enforces this in production).

Do not attempt to import `sim` private keys into the token. Migration is
re-keying, not copying.

---

## Rollback

```
ZT_HSM_BACKEND unset      # or =sim
```

One line, and the software backend is restored exactly as it behaved before
D3. The `sim` path is unchanged by this workstream, including the
`software-pkcs11` backend string that `tests/unit/test_hsm.py` pins.
