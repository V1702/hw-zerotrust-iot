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
