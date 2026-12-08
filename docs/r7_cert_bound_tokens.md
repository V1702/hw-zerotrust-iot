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
