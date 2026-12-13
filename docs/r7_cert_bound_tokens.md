# R7: certificate-bound tokens and handshake identity (C-20)

Closes the plan recorded in amendment A-R2-6 (`docs/r2_followups.md` section B5, `config/r2_amendments.json`):
a bearer token is not sender-constrained, and the only client-certificate identity the gateway used was the
`X-Client-Cert-CN` request header, which any client can set.

**Status: code and tests done, NOT promoted.** The flag is off by default. Deploying it and testing it on the host
stack is L-17 (#18). Evidence tier of every statement below: SW-MEASURED (unit tests and a loopback TLS test, in
process). Nothing here is a deployment, latency or hardware claim.

## What changed

| Piece | Where |
|---|---|
| One thumbprint helper: RFC 8705 `x5t#S256` (base64url, no padding, of SHA-256 over the DER) and the legacy hex `cert_thumbprint`, plus the flag `ZT_CERT_BOUND_TOKENS` | `core/zerotrust/cert_binding.py` |
| Login binds the token to the TLS handshake certificate; refresh carries the binding; every bearer path can check it | `core/zerotrust/auth_engine.py` |
| Per-connection uvicorn protocol subclass that puts the handshake certificate in the ASGI scope (http and websocket) | `gateway/api/peer_cert.py` |
| Binding checked in the middleware, `/auth/{device,refresh,revoke,verify}`, the re-login pool, `/schr/*`, the live websocket | `gateway/api/main.py`, `gateway/api/routes/*` |
| `X-Client-Cert-CN` is no longer read anywhere; the logged CN is the handshake certificate's | `gateway/api/main.py` |
| Protocol hook added to `uvicorn_tls_kwargs()` only when the flag is set | `gateway/startup.py` |

## Rules (each has its own test and its own mutation switch)

1. With the flag on, login needs a handshake certificate. A missing certificate is refused before the attempt
   counter, so certificate-less traffic cannot lock a device out.
2. The handshake certificate must be the certificate in the request body (equal thumbprint). A completed handshake
   alone proves nothing about revocation (the listener has no CRL); the existing `verify_certificate` (chain,
   validity, CRL, PUF binding, device id) then applies to that certificate.
3. The issued token carries `cnf = {"x5t#S256": ...}`.
4. A token that carries `cnf` is accepted only on a connection whose handshake certificate has that thumbprint,
   whatever the flag says.
5. With the flag on, a token without `cnf` is refused wherever the binding is checked.
6. Refresh needs the bound certificate and carries `cnf` into the new token.
7. Re-login pool: a token bound to another certificate opens nothing there.
8. Revoke: a token bound to a certificate is revocable only over that certificate (a thief revoking it is a DoS).

`tests/unit/test_c20_call_sites.py` fails if a gateway call that accepts a bearer omits `peer_cert_der=`.

## Decisions for the reviewer and owner

- **`CERT_OPTIONAL` stays.** `CERT_REQUIRED` would still make the `/ui` dashboard shell unreachable (a browser cannot
  present a client certificate). Binding the token gives the same protection to device routes without a second
  listener. A separate mTLS-only listener remains an option.
- **Flag default off.** Unset, behaviour is unchanged (the exact `uvicorn_tls_kwargs()` dict is pinned by the
  existing test). L-17 decides when to turn it on.
- **Certificate renewal.** After a leaf rotates, the old bound token no longer matches the new certificate, so it
  stops opening the device's own re-login pool and the device logs in again through the per-source pool.
  Security over availability: a copied expired token must never open that pool. This is the B2 lock-out surface
  that A-R2-6 closed, for that one login, per rotation. Tested in `test_relogin_after_certificate_rotation_...`.
- **Operator credentials.** With the flag on, a token without `cnf` is refused where the binding is checked, so a
  browser operator holding an unbound token (for example `scope=admin`) is refused on the data API. The shell is
  still public. No code in this repository mints such tokens today (only tests do). An operator credential path is
  a separate decision.
- **Tests that cannot log in with the flag on.** The in-process `TestClient` has no TLS handshake, so with
  `ZT_CERT_BOUND_TOKENS=1` the 75 tests that log in through it get a 401 by design (each is attributed in the
  PR); the real login over TLS is covered by `tests/security/test_c20_peer_cert_transport.py`.

## NOT done / NOT checked

- Deployment and live test: L-17. The Docker image starts uvicorn from the command line
  (`deployment/docker/Dockerfile.gateway`), which cannot take the protocol classes; it needs the `python -m gateway`
  launcher, so a request on that image has no peer certificate and a bound token is refused (fail closed).
- MQTT: `gateway/api/mqtt_auth.py` accepts the JWT as the broker password and is NOT bound (the broker does not
  forward the client certificate). The broker's own mTLS listener checks the certificate and CRL first.
  The file is allow-listed by name in the call-site test.
- TLS session resumption: whether a resumed TLS 1.3 session still exposes the peer certificate to the hook was NOT
  checked.
- Refresh does not re-check the certificate against the CRL (the listener has no CRL; only login runs
  `verify_certificate`). This was already true before C-20; the binding does not extend the CRL check. A revoked
  leaf holding a bound token can keep refreshing until the trust state denies it. Candidate follow-up: re-check the
  thumbprint on refresh, or cap the absolute session age.
- The HTTPS listener does not pin TLS 1.3 (`uvicorn_tls_kwargs` sets no `ssl_version`), although `gateway/api/main.py`
  says "TLS 1.3". The hook reads the certificate once per connection, so under TLS 1.2 a renegotiated certificate would
  not be seen; the scope can be stale but never elevated (fails closed). Pinning is a separate change.
- Rollout (L-17): turning the flag on refuses every existing unbound token, so each device loses its re-login pool and
  uses the per-source pool until it logs in again; devices behind one NAT contend. Stagger the rollout.
- The hook classes are built locally, so uvicorn `workers>1` or `reload` (subprocess spawn) would fail to pickle them.
  The gateway is launched single-process.
- The wsproto and h11 branches of `peer_cert_protocols` were NOT exercised over a real handshake (httptools and
  websockets, the installed ones, were).
- Call-site coverage is a static test, not a type guarantee: `validate_token(...)` still defaults to `UNCHECKED`
  for internal callers. The test now also refuses aliasing, `getattr`, `UNCHECKED` and `jwt.decode` in `gateway/`.
  Making the argument required would touch every internal caller and is a candidate follow-up.
- A mistyped `ZT_CERT_BOUND_TOKENS` value raises at start-up instead of reading as off.
- No latency, rate or durability figure was measured, and none is claimed.

## Owner decisions needed before L-17 turns the flag on

| # | Decision | Default taken here | Why it matters |
|---|---|---|---|
| D1 | Operator and dashboard tokens vs the live `ZT_TRIAGE_UI=1` | none (flag off) | With the flag on, a token without `cnf` is refused on the data API. A browser operator cannot present a client certificate, so the dashboard data calls would 401. The `/ui` shell stays public. |
| D2 | Rotation behaviour | a rotated leaf falls back to the per-source re-login pool once | Security over availability (a copied expired token must not open the pool). |
| D3 | Keep `CERT_OPTIONAL` and bind the token, or build a separate mTLS-only listener | keep, bind | `CERT_REQUIRED` would make `/ui` unreachable. |
| D4 | Bind the MQTT password token | not bound | The broker does not forward the client certificate; its own mTLS listener checks it. The R1 profile has `use_identity_as_username false`, so a copied JWT plus any valid certificate connects. Owner records the exception or asks for binding. |
| D5 | Make `peer_cert_der` a required argument | no (static call-site test) | Touches every internal caller. |
| D6 | Re-check the certificate against the CRL on refresh | no | Pre-existing gap; the binding does not extend it. |
| D7 | Pin TLS 1.3 on the listener | no | Separate change. |

## L-17 carry-over (#18): what must be done on the laptop

Nothing here has been run on the host stack. Everything above is SW-MEASURED in process.

1. **Decide D1 first.** Do not set the flag while `ZT_TRIAGE_UI=1` is live until D1 is answered.
2. **Launcher.** The Docker image `CMD` cannot take the protocol hook. Use `python -m gateway --check` (read
   `ready` and the DEGRADED list), then `python -m gateway --serve`.
3. **Trial scope.** Set the flag process-scoped only (`$env:ZT_CERT_BOUND_TOKENS='1'` in PowerShell 5.1). No `setx`
   until the live test below passes and the owner approves. After any later `setx`, read the value back from the
   `HKCU:\Environment` hive in a NEW shell (the hive trap).
4. **Live acceptance, no mocks** (record each as pass/fail with output):
   - login over real TLS with a device certificate returns a token carrying `cnf`;
   - the same token over a different certificate: 401; with no certificate: 401;
   - a forged `X-Client-Cert-CN` header changes nothing;
   - `/ui/triage` shell still loads;
   - refresh and revoke over the bound certificate work; revoke over another certificate does not;
   - MQTT CONNECT via `/mqtt/user` still works. Identify which broker profile L-17 exercises. The R1 hardened
     profile (`deployment/r1/mosquitto.r1.conf`, the one behind the go-auth `/mqtt/user` backend) has
     `require_certificate true` and `crlfile`, but `use_identity_as_username false`: the client sends
     username = device id and password = its gateway JWT, and `gateway/api/mqtt_auth.py` validates that JWT
     WITHOUT the certificate binding. The two Phase-10 profiles (`config/mosquitto/*.conf`) set
     `use_identity_as_username true`. The deployed broker config is NOT checked. So a copied JWT is still usable
     as an MQTT password by a client that holds a valid certificate of its own; sender constraint covers the
     HTTPS channel only until the owner decides D4;
   - certificate rotation: the device recovers through the per-source pool (D2).
5. **Rollout.** Every existing unbound token is refused once the flag is on: stagger device re-login.
6. **Rollback.** Unset the flag and restart the gateway (`python -m gateway --serve`). The startup hook is only
   installed when the flag is set, so after the restart no connection has a peer certificate: **every token that
   carries `cnf` is refused (401), whatever the connection, and each device must log in again** (login with the flag
   off works and issues an unbound token). Bound sessions are NOT preserved across a rollback. Re-enabling the flag
   makes the old bound tokens work again (same signing key) and refuses unbound ones. Measured over real TLS
   with the listener built by `uvicorn_tls_kwargs()`:
   `tests/security/test_c20_peer_cert_transport.py::test_rollback_over_the_production_startup_config`. Whether the
   signing key survives a real restart is NOT checked (the test restarts the listener in one process).
7. **Windows.** Not during a hardware-leg window; the PKI scheduled task must have run clean; no deployed-system change
   during a board window.

## Commands to re-run on the laptop (numbers measured here at 136fb9a, before the flag was registered)

```bash
python -m pytest -q                                   # alone. Here: 2316 passed, 85 skipped, 0 failed
python -m pytest -q tests/unit/test_c20_*.py tests/security/test_c20_peer_cert_transport.py
ZT_CERT_BOUND_TOKENS=1 python -m pytest -q            # process-scoped; here 76 failures (46 failed + 30 errors at 3cadb18):
                                                      # 75 logins through the in-process TestClient (no handshake) + the
                                                      # exact-dict pin test_uvicorn_kwargs_unset_*; recount, do not trust
python -m gateway --check
python scripts/ci/precheck.py
```
