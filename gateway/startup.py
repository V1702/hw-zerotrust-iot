"""Gateway integration bootstrap (Task 10.7).

Responsibilities:
  * Initialise all components in the correct dependency order.
  * Health-check every external dependency (PostgreSQL, MQTT, HSM, AI model).
  * Start the monitoring pipeline for all enrolled devices.
  * Provide the data backing the ``/health`` and ``/ready`` endpoints
    (the routes themselves live in gateway/api/main.py).

Every dependency check is non-fatal and short — a missing service degrades
readiness rather than crashing the gateway, so the API still serves liveness
and the local test-suite runs without Docker.
"""
from __future__ import annotations

import os
import socket
import ssl
from pathlib import Path
from typing import Optional

from loguru import logger

# --------------------------------------------------------------------------- #
# Dependency health checks
# --------------------------------------------------------------------------- #
def _check_tcp(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_database() -> dict:
    """PostgreSQL reachability (psycopg2)."""
    if not _check_tcp("localhost", 5432):
        return {"name": "postgresql", "ok": False, "detail": "tcp 5432 unreachable"}
    try:
        import psycopg2
        dsn = os.environ.get(
            "DATABASE_URL",
            "host=localhost port=5432 dbname=zerotrust_iot user=ztiot_user "
            "password=" + os.environ.get("DB_PASSWORD", ""))
        conn = psycopg2.connect(dsn, connect_timeout=2)
        conn.close()
        return {"name": "postgresql", "ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"name": "postgresql", "ok": False, "detail": str(exc)[:120]}


def check_mqtt() -> dict:
    """Mosquitto reachability (TLS 8883 preferred, plaintext 1883 fallback)."""
    if _check_tcp("localhost", 8883):
        return {"name": "mqtt", "ok": True, "port": 8883, "tls": True}
    if _check_tcp("localhost", 1883):
        return {"name": "mqtt", "ok": True, "port": 1883, "tls": False}
    return {"name": "mqtt", "ok": False, "detail": "tcp 1883/8883 unreachable"}


def check_influxdb() -> dict:
    ok = _check_tcp("localhost", 8086)
    return {"name": "influxdb", "ok": ok,
            **({} if ok else {"detail": "tcp 8086 unreachable"})}


def check_redis() -> dict:
    ok = _check_tcp("localhost", 6379)
    return {"name": "redis", "ok": ok,
            **({} if ok else {"detail": "tcp 6379 unreachable"})}


def check_hsm() -> dict:
    """HSM readiness, reporting the backend that was ACTUALLY resolved.

    Before D3 this returned ``backend: "pkcs11-bridge"`` unconditionally, which
    reads to an operator as a real PKCS#11 token even though the root of trust
    is software-emulated. It now reports the resolved ``ZT_HSM_BACKEND``
    selector and an explicit ``emulated`` flag, so nobody has to infer it.
    A requested backend that cannot be opened fails the check — it never
    degrades to the software bridge (see ``HSMBackendUnavailableError``).
    """
    from core.hsm.hsm_interface import (
        HSMBackendUnavailableError, backend_is_emulated, resolve_backend,
        BACKEND_PKCS11)

    try:
        selector = resolve_backend()
    except HSMBackendUnavailableError as exc:
        return {"name": "hsm", "ok": False, "backend": "invalid",
                "emulated": None, "error_type": type(exc).__name__,
                "detail": str(exc)[:200]}

    emulated = backend_is_emulated(selector)
    try:
        if selector == BACKEND_PKCS11:
            # Probe the LIVE session, never a second one: a PKCS#11 login is
            # per application, so a second login fails CKR_USER_ALREADY_LOGGED_IN
            # and its logout would log the CA's own session out under it.
            # The session is cached: one bound to another backend is not proof.
            from core.hsm.hsm_interface import HSMBackendUnavailableError
            from gateway.api.dependencies import get_key_manager
            live = get_key_manager().hsm
            if live.backend_selector != BACKEND_PKCS11:
                raise HSMBackendUnavailableError(
                    f"live HSM session is on {live.backend_selector!r}, not pkcs11")
            live.get_random(16)
        else:
            from hw_sim.hsm_sim import PKCS11Bridge
            bridge = PKCS11Bridge(pin=os.environ.get("HSM_PIN", "123456"))
            bridge.C_Initialize()
            bridge.C_Finalize()
        return {"name": "hsm", "ok": True, "backend": selector,
                "emulated": emulated,
                **({"detail": "software-emulated root of trust; "
                              "see docs/HSM_HARDWARE_BRINGUP.md"}
                   if emulated else {})}
    except Exception as exc:  # noqa: BLE001
        return {"name": "hsm", "ok": False, "backend": selector,
                "emulated": emulated, "error_type": type(exc).__name__,
                "detail": str(exc)[:200]}


#: Days before expiry at which check_pki() starts warning while still ok.
#: 30 days is one renewal cycle of slack against the 90-day leaves gen_pki.sh
#: now issues -- long enough to notice, short enough not to be background noise.
PKI_EXPIRY_WARN_DAYS = 30

#: Hours before the CRL's nextUpdate at which readiness reports it DEGRADED.
#: CRL checking fails CLOSED (ZT_PKI_CRL), so a CRL past nextUpdate is a host
#: that will refuse every mTLS handshake: that is FAILED, not a warning.
CRL_DEGRADED_HOURS = 24

#: Days before the CRL's nextUpdate at which the gateway WARNS at start-up. The
#: renewal job acts at < 12 days (pki_lifecycle.DEFAULT_CRL_THRESHOLD_DAYS), so a
#: CRL inside 7 days means renewal has failed or not run for at least 5 days.
CRL_WARN_DAYS = 7

#: A daily task whose last finished run is older than this has MISSED runs (laptop off,
#: nobody logged on, task disabled): 3 d = two missed days. Without it an old successful
#: status was accepted forever, which is how the 2026-11-22..12-03 lapse went unseen.
RENEWAL_STALE_DAYS = 3
RENEWAL_RECHECK_S = 6 * 3600          # a long-running gateway re-runs crl_startup_check this often

#: Written by deployment/scripts/run_pki_renewal.ps1 at the start and at the end
#: of every scheduled run; read at start-up so a failed or killed renewal is seen.
RENEWAL_STATUS = Path(__file__).resolve().parents[1] / "logs" / "pki_renewal_status.json"


def crl_freshness(path: str | None, now=None) -> dict:
    """``state`` is OK, DEGRADED (< CRL_DEGRADED_HOURS to nextUpdate) or FAILED.

    FAILED covers an expired CRL, one with no nextUpdate, and one that cannot
    be read or parsed: each one fails every handshake the same way. ``None``
    (ZT_PKI_CRL unset) is ``state: "UNCONFIGURED"``, which gates nothing.
    """
    import datetime
    if not path:
        return {"state": "UNCONFIGURED", "path": None}
    out: dict = {"path": path}
    try:
        from cryptography import x509
        crl = x509.load_pem_x509_crl(Path(path).read_bytes())
    except Exception as exc:  # noqa: BLE001
        return {**out, "state": "FAILED",
                "detail": f"CRL unreadable: {type(exc).__name__}: {str(exc)[:120]}"}
    nxt = crl.next_update_utc
    if nxt is None:
        return {**out, "state": "FAILED", "detail": "CRL has no nextUpdate"}
    now = now or datetime.datetime.now(datetime.timezone.utc)
    hours = (nxt - now).total_seconds() / 3600.0
    out.update(next_update=nxt.isoformat(), hours_remaining=round(hours, 2))
    if hours <= 0:
        return {**out, "state": "FAILED",
                "detail": f"CRL expired {nxt.isoformat()}: fail-closed revocation "
                          f"checking rejects every mTLS handshake"}
    if hours < CRL_DEGRADED_HOURS:
        return {**out, "state": "DEGRADED",
                "detail": f"CRL nextUpdate in {hours:.1f} h (< {CRL_DEGRADED_HOURS} h); "
                          f"run deployment/scripts/reissue_crl.sh"}
    return {**out, "state": "OK"}


#: (state, authoritative sha256, broker sha256) already alerted on, so a /ready
#: poll every few seconds pages once per distinct drift, not once per poll.
_BROKER_CRL_ALERTED: set[tuple] = set()


def _send_broker_crl_alert(report: dict) -> str:
    """Page about a stale broker CRL: ERROR log always, webhook when armed."""
    from core.ai_defense.alert_webhook import default_webhook_url, post_alert
    msg = (f"broker CRL copy {report['state']}: {report['broker_copy']} vs "
           f"{report['authoritative']} -- revoked certificates may still connect")
    logger.error(msg)
    url = default_webhook_url()
    if not url:
        return "logged (no webhook armed)"
    try:
        return f"webhook HTTP {post_alert(url, {'summary': msg, 'broker_crl': report})}"
    except OSError as exc:
        logger.error(f"broker CRL alert POST failed: {type(exc).__name__}: {exc}")
        return f"webhook FAILED: {type(exc).__name__}"


def check_broker_crl() -> dict:
    """Is the broker enforcing the authoritative CRL? (R2 item 4)

    The default broker reads its own copy (``ZT_BROKER_CRL``, else
    ``config/mosquitto/certs/crl.pem``) of the authoritative CRL (``ZT_PKI_CRL``,
    else ``certs/crl.pem``). Compared by crlNumber, then bytes
    (:func:`core.zerotrust.crl_stage.compare`): a LOWER number or DIFFERENT
    bytes means newly revoked certificates still connect, and a missing copy
    means the broker will not start. Each is FAILED (``ok: False``, readiness
    false) and alerts once per distinct drift. No authoritative CRL at all is
    UNCONFIGURED and gates nothing.
    """
    from core.zerotrust import crl_stage
    from core.zerotrust.mtls_config import resolve_trust_anchor
    auth = resolve_trust_anchor()["crl"] or crl_stage.DEFAULT_AUTHORITATIVE
    try:
        cmp = crl_stage.compare(auth, crl_stage.broker_copy_path())
    except (OSError, ValueError) as exc:
        cmp = {"authoritative": str(auth), "broker_copy": str(crl_stage.broker_copy_path()),
               "state": "unreadable", "ok": False,
               "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}
    if cmp["state"] == "absent":
        return {"name": "broker_crl", **cmp, "ok": True, "state": "UNCONFIGURED"}
    if cmp["ok"]:
        return {"name": "broker_crl", **cmp, "ok": True, "state": "OK"}
    report = {"name": "broker_crl", **cmp, "ok": False, "state": "FAILED",
              "drift": cmp["state"],
              "detail": {"missing": "broker CRL copy missing: the broker will not start",
                         "lower_number": "broker CRL copy is OLDER (lower crlNumber): "
                                         "newly revoked certificates still connect",
                         "differs": "broker CRL copy differs from the authoritative "
                                    "CRL: the broker enforces a different list",
                         }.get(cmp["state"], cmp.get("detail", cmp["state"]))
              + "; run deployment/scripts/reissue_crl.sh"}
    key = (cmp["state"], cmp.get("authoritative_sha256"), cmp.get("broker_sha256"))
    if key not in _BROKER_CRL_ALERTED:
        _BROKER_CRL_ALERTED.add(key)
        report["alert"] = _send_broker_crl_alert(report)
    return report


def check_pki() -> dict:
    """Trust-anchor and leaf-certificate readiness, shaped like ``check_hsm()``.

    Reports what an operator otherwise has to infer: which anchor was actually
    resolved, whether it is the development root, the subject CNs, and
    ``not_after`` plus **days remaining** for the gateway leaf and each chain
    certificate.

    Why it gates readiness (``core``, not ``services``): an expired anchor or
    leaf is not a degraded dependency, it is a gateway that will refuse every
    device connection at the TLS layer while cheerfully reporting itself ready.
    Before §2.7, "1-year leaves, no rotation automation" meant expiry presented
    as a fleet-wide outage with no prior signal anywhere in the system. This is
    that signal. The deliberate consequence: an expired-cert host now reports
    ``ready: false`` and ``python -m gateway --check`` exits non-zero.

    Expiring is not expired. Inside ``PKI_EXPIRY_WARN_DAYS`` the check stays
    ``ok: true`` and adds a ``warning`` field.

    A **missing** PKI is ``ok: true`` with ``configured: false``. The suite and
    a fresh checkout run without ``certs/``, and D4's plaintext-fallback path is
    deliberate; turning "no PKI" into "not ready" would be a different decision
    from the one this item is authorised to make.
    """
    from core.zerotrust.mtls_config import (
        ca_bundle_is_development_root, resolve_trust_anchor)

    paths = resolve_trust_anchor()
    report: dict = {
        "name": "pki",
        "anchor": paths["ca"],
        "gateway_cert": paths["cert"],
        "crl": paths["crl"],
    }

    if not Path(paths["ca"]).exists():
        return {**report, "ok": True, "configured": False,
                "detail": "no trust anchor on this host; TLS is not configured"}
    report["configured"] = True

    try:
        from cryptography import x509
    except ImportError:                                   # pragma: no cover
        return {**report, "ok": True,
                "detail": "cryptography unavailable; expiry not evaluated"}

    def _load(path: str) -> list:
        pem = Path(path).read_bytes()
        out = []
        for blob in pem.split(b"-----BEGIN CERTIFICATE-----")[1:]:
            out.append(x509.load_pem_x509_certificate(
                b"-----BEGIN CERTIFICATE-----" + blob))
        return out

    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    entries: list[dict] = []
    try:
        targets = [("anchor", p) for p in _load(paths["ca"])]
        if Path(paths["cert"]).exists():
            targets += [("gateway_leaf", c) for c in _load(paths["cert"])]
        for role, cert in targets:
            not_after = cert.not_valid_after_utc
            entries.append({
                "role": role,
                "subject_cn": next(
                    (a.value for a in cert.subject
                     if a.oid.dotted_string == "2.5.4.3"), ""),
                "not_after": not_after.isoformat(),
                "days_remaining": (not_after - now).days,
            })
    except Exception as exc:  # noqa: BLE001
        # A bundle that cannot be parsed is not a healthy bundle. Unlike
        # ca_bundle_is_development_root -- which falls back to a substring scan
        # and so reports the SAME answer for a malformed file as for a clean
        # non-dev one -- this fails visibly rather than guessing.
        return {**report, "ok": False, "error_type": type(exc).__name__,
                "detail": f"trust anchor could not be parsed: {str(exc)[:160]}"}

    report["is_development_root"] = ca_bundle_is_development_root(paths["ca"])
    report["certificates"] = entries
    report["crl_freshness"] = crl = crl_freshness(paths["crl"], now)
    if crl["state"] == "FAILED":
        return {**report, "ok": False, "detail": crl["detail"]}

    expired = [e for e in entries if e["days_remaining"] < 0]
    if expired:
        return {**report, "ok": False,
                "detail": "expired: " + ", ".join(
                    f"{e['role']}/{e['subject_cn']} ({e['days_remaining']}d)"
                    for e in expired)}

    soon = [e for e in entries if e["days_remaining"] < PKI_EXPIRY_WARN_DAYS]
    if soon:
        return {**report, "ok": True,
                "warning": "expiring: " + ", ".join(
                    f"{e['role']}/{e['subject_cn']} in {e['days_remaining']}d"
                    for e in soon)}
    return {**report, "ok": True}


def check_ai_model() -> dict:
    """AI defense model artefact present + loadable.

    The artefact comes from the single ZT_MODEL_VERSION switch
    (``core/model_registry.py``), which resolves to v1 when unset. The readiness
    payload reports the RESOLVED configuration — model version, feature width,
    open-set or not — so an operator can see what is actually being served
    rather than inferring it from a filename.
    """
    from core.model_registry import describe

    cfg = describe()
    candidates = [cfg["model_path"],
                  "models/trained/zerotrust_ai_v1.tflite",
                  "models/trained/zerotrust_ai.tflite"]
    path = next((p for p in candidates if Path(p).exists()), None)
    if path is None:
        return {"name": "ai_model", "ok": False, "detail": "no model artefact", **cfg}
    if path != cfg["model_path"]:
        return {"name": "ai_model", "ok": False, **cfg,
                "detail": f"configured artefact {cfg['model_path']} missing"}
    if cfg["raw_frontend_error"]:
        # Configured but unloadable: fail loudly rather than serve the
        # uncalibrated path, which measures at FP 1.0 on real silicon.
        return {"name": "ai_model", "ok": False, **cfg,
                "detail": f"ZT_RAW_FRONTEND {cfg['raw_frontend']}: "
                          f"{cfg['raw_frontend_error']}"}
    if cfg["window_alert_error"]:
        # Same rule for the third flag (C2.1): a guardrail configured with a
        # value that cannot arm must fail readiness, not degrade silently to
        # single-trace mode — the exact gap C2.1 exists to close.
        return {"name": "ai_model", "ok": False, **cfg,
                "detail": f"ZT_WINDOW_ALERT {cfg['window_alert']}: "
                          f"{cfg['window_alert_error']}"}
    return {"name": "ai_model", "ok": True, "artefact": path,
            "size_mb": round(Path(path).stat().st_size / 1e6, 3), **cfg}


#: Opt-in strict readiness. UNSET on the deployed host, and it stays unset:
#: the webhook is deliberately HELD (P4) and the HSM is deliberately EMULATED,
#: so making ``ready`` false here would break the deployed configuration in
#: order to fix a reporting bug. Armed, a non-empty ``degraded`` list makes the
#: verdict false and ``python -m gateway --check`` exit non-zero.
READY_STRICT_VAR = "ZT_READY_STRICT"


def webhook_channel_selected() -> bool:
    """Does the configured channel set actually route to the webhook? (F12)

    Deliberately reads the environment rather than calling
    ``default_alert_channels()``: this is a readiness *disclosure*, and it must
    never raise on an unparseable channel list. An unknown channel is reported
    as "not routing to the webhook", which is the truthful reading — a typo
    aborts ``--serve`` and certainly does not deliver.
    """
    import os as _os
    raw = _os.environ.get("ZT_ALERT_CHANNELS", "")
    return "webhook" in {c.strip().lower() for c in raw.split(",") if c.strip()}


def check_schr() -> dict:
    """R2: the CA binding, the SCHR verifier and its durable store.

    ``ok`` is False when the gateway has no usable CA (``CAConfigError``: it does
    not create one), the HSM cannot sign with it, or the SCHR store cannot be
    reached. ``r2_backend`` says whether the counter lives in PostgreSQL (the
    production backend) or SQLite (a dev box), and ``monitor_running`` whether
    the staleness sweeper thread is up."""
    from cryptography import x509
    from core.zerotrust.ca_signer import CAConfigError
    from core.zerotrust.r2_store import StoreUnavailable
    try:
        from gateway.api.dependencies import (
            get_identity_manager, get_r2_store, get_schr_config)
        idm = get_identity_manager()
        cfg = get_schr_config()
        store = get_r2_store()
        return {"name": "schr", "ok": True,
                "ca_subject": x509.load_pem_x509_certificate(
                    idm.get_ca_cert_pem()).subject.rfc4514_string(),
                "ca_signing": "hsm",
                "r2_backend": store.backend,
                "enrolled_devices": len(store.enrolled_devices()),
                "t_fresh_s": cfg.t_fresh_s, "t_stale_s": cfg.t_stale_s,
                "monitor_running": _SCHR_MONITOR is not None and _SCHR_MONITOR.is_alive()}
    except (CAConfigError, StoreUnavailable, OSError) as exc:
        return {"name": "schr", "ok": False, "error_type": type(exc).__name__,
                "detail": str(exc)[:200]}


#: the staleness sweeper thread (R2); None until ``start_schr_monitor()`` runs
_SCHR_MONITOR = None
_SCHR_STOP = None


def start_schr_monitor():
    """Start (idempotently) the daemon thread that runs ``SchrService.sweep()``
    every ``sweep_interval_s`` of the verifier's monotonic clock. Returns the
    thread. An exception inside a sweep is logged with its traceback and the
    loop continues: one device's failed enforcement must not stop the others'
    staleness checks."""
    import threading
    global _SCHR_MONITOR, _SCHR_STOP
    if _SCHR_MONITOR is not None and _SCHR_MONITOR.is_alive():
        return _SCHR_MONITOR
    from gateway.api.dependencies import get_schr_config, get_schr_service
    svc, interval = get_schr_service(), get_schr_config().sweep_interval_s
    _SCHR_STOP = threading.Event()

    def _loop(stop=_SCHR_STOP):
        while not stop.wait(interval):
            try:
                svc.sweep()
            except Exception:                                  # noqa: BLE001
                logger.exception("SCHR sweep failed; continuing")

    _SCHR_MONITOR = threading.Thread(target=_loop, name="schr-monitor", daemon=True)
    _SCHR_MONITOR.start()
    return _SCHR_MONITOR


def stop_schr_monitor() -> None:
    global _SCHR_MONITOR
    if _SCHR_STOP is not None:
        _SCHR_STOP.set()
    if _SCHR_MONITOR is not None:
        _SCHR_MONITOR.join(timeout=5)
    _SCHR_MONITOR = None


def degraded_capabilities(core: list[dict]) -> list[dict]:
    """Capabilities that are PRESENT but not fully operational (P4.6 / F7).

    ``check_*`` answers "did this dependency come up?", and on this host all
    three answer yes. But ``hsm`` says ``emulated: true``, ``pki`` says
    ``is_development_root: true`` and ``ai_model`` says
    ``alert_webhook_armed: false`` — a pager wired to nothing — and **none of
    them moved the top-level boolean.** An operator who read ``ready: true``
    and not the fields would field a system whose alerts reach nobody. *A
    readiness check that says ready while a channel is dead is the defect.*

    So the disclosure that already existed becomes an explicit list: one entry
    per degraded capability, each naming **the capability** and **why**, rather
    than leaving it to be reconstructed from three unrelated sub-fields.

    This function does **not** decide readiness. It is additional output; the
    verdict is unchanged unless ``ZT_READY_STRICT`` is armed. That separation
    is the point — the alternative was to fix a reporting bug by breaking a
    deployed configuration that is degraded **on purpose**.
    """
    by_name = {c.get("name"): c for c in core}
    out: list[dict] = []

    # ----------------------------------------------------------------- #
    # BROKEN capabilities come first, and they come first in BOTH senses:
    # they are listed before the merely-degraded, and they are computed
    # before them, because a check that FAILED must never fall out of the
    # disclosure on its way past the degraded branches below.
    #
    # P4.7 / F15. Arming ZT_HSM_BACKEND=pkcs11 on a host with no PKCS#11
    # token makes check_hsm() return ok: False with emulated: False -- and
    # the "root of trust" branch below keys on ``emulated``, so the entry
    # DISAPPEARED. The configuration got strictly worse (ready: true ->
    # ready: false) and the degraded list got SHORTER. At whole-config
    # scale that is what ALL_ON measured: 3 entries at baseline, 1 with
    # every flag armed, while strictly less healthy.
    #
    # This is F12's lesson at a larger scale, and it is the same lesson:
    # A READINESS DISCLOSURE MUST GET LOUDER AS THE CONFIGURATION GETS
    # WORSE. A capability may leave this list only by getting BETTER.
    #
    # ``ok is False``, not ``not ok``: a check that omits the key entirely
    # is a different defect and must not be silently reported as broken.
    for name, capability in (("hsm", "root of trust"),
                             ("ai_model", "AI detection"),
                             ("pki", "PKI trust anchor"),
                             ("broker_crl", "broker revocation list"),
                             ("schr", "device attestation (SCHR)")):
        entry = by_name.get(name, {})
        if entry.get("ok") is False:
            out.append({
                "capability": capability,
                "severity": "broken",
                "why": f"the {name} dependency did not come up — this is a "
                       f"FAILURE, not a degradation",
                "detail": entry.get("detail") or entry.get("error_type")
                or "see the corresponding entry under 'core'",
            })

    hsm = by_name.get("hsm", {})
    if hsm.get("emulated"):
        out.append({
            "capability": "root of trust",
            "severity": "degraded",
            "why": "HSM is software-emulated, not a hardware token",
            "detail": hsm.get("detail")
            or "keys live in process memory; see docs/HSM_HARDWARE_BRINGUP.md",
        })

    ai = by_name.get("ai_model", {})
    url_armed = ai.get("alert_webhook_armed") is not False
    channel_armed = webhook_channel_selected()
    if not url_armed:
        out.append({
            "capability": "alert delivery",
            "severity": "degraded",
            "why": "no webhook destination is armed — a page costs a log line "
                   "and reaches nobody",
            "detail": "set ZT_ALERT_WEBHOOK_URL *and* ZT_ALERT_CHANNELS="
                      "webhook; either alone delivers nothing",
        })
    elif not channel_armed:
        # P4.7 / F12. ``alert_webhook_armed`` is computed from the URL ALONE
        # (``alert_webhook.webhook_status``), so before this branch existed,
        # arming ZT_ALERT_WEBHOOK_URL by itself DELETED the entry above while
        # delivery still reached nobody: the default channel set is
        # ``["websocket"]``, and webhook dispatch requires ZT_ALERT_CHANNELS to
        # select it. The disclosure got QUIETER as the configuration got more
        # broken, and it contradicted its own detail string ("either alone
        # delivers nothing"). A half-armed pager is the case an operator is
        # most likely to believe in, so it is named rather than merged into
        # the branch above.
        out.append({
            "capability": "alert delivery",
            "severity": "degraded",
            "why": "a webhook URL is armed but no channel routes to it — "
                   "half-configured delivery still reaches nobody",
            "detail": "ZT_ALERT_WEBHOOK_URL is set while ZT_ALERT_CHANNELS "
                      "does not select 'webhook'; the channel set defaults to "
                      "['websocket']. Arming ON is TWO variables (P3 / F9)",
        })

    # P4.7 / F13. The RAW silicon front-end was invisible here: a correctly
    # spelled ZT_RAW_FRONTEND (or ZT_BOARD_SERIAL) gave ready: true, exit 0,
    # and readiness never mentioned the front-end at all -- while the LIVE
    # benign path collapsed to 0/24, every trace UNKNOWN.
    #
    # THE HARD PART IS THE DEFINITION, AND THE ANSWER IS THAT IT IS
    # UNDECIDABLE FROM CONFIGURATION. "Front-end active" is domain-CORRECT on
    # a board host (it takes benign FP from 1.0 to 0.011 on real silicon) and
    # domain-WRONG on synthetic traces (P4.7's 0/24 was synthetic traces put
    # through a calibration fitted to real ones). The two cases are
    # distinguished by WHAT IS ON THE WIRE, and readiness cannot see the wire.
    # ZT_BOARD_SERIAL is the only hint available, and it is not a discriminator:
    # if it is set the front-end is already resolving through the registry, so
    # the genuinely dangerous state -- a BOARD host with the front-end OFF, the
    # FP 1.0 configuration -- is INDISTINGUISHABLE from the correct synthetic
    # default. That is the finding, and no entry below can fix it.
    #
    # So this reports WHAT THE FRONT-END IS, not whether it is good: the
    # binding to one board's calibration is a real narrowing of what the
    # classifier is valid for, and an operator must be told which regime is
    # being served rather than inferring it from a filename. Emitted only when
    # ACTIVE, which is also what keeps this monotone (F15).
    ai = by_name.get("ai_model", {})
    if ai.get("raw_frontend_active"):
        source = ai.get("raw_frontend_source") or "explicit"
        serial = ai.get("raw_frontend_serial") or ""
        out.append({
            "capability": "trace domain",
            "severity": "degraded",
            "why": "the RAW silicon front-end is ACTIVE — traces are affine-"
                   "normalised by a per-board calibration, so classification "
                   "is valid ONLY for the board that calibration was fitted "
                   "to and is domain-WRONG on synthetic traces",
            "detail": (
                f"calibration={ai.get('raw_frontend')} source={source}"
                + (f" serial={serial}" if serial else "")
                + ". This is a NARROWING, not a fault: on the calibrated board "
                  "it takes benign FP from 1.0 to 0.011, and OFF on that same "
                  "board is the FP 1.0 configuration. Readiness CANNOT tell a "
                  "board host from a synthetic one, so it cannot warn you "
                  "about the OFF case — see docs/BOARD_BRINGUP.md."),
        })

    schr = by_name.get("schr", {})
    if schr.get("ok") and schr.get("r2_backend") == "sqlite":
        out.append({
            "capability": "device attestation (SCHR)",
            "severity": "degraded",
            "why": "the SCHR counter and PUF enrolments are in SQLite, not "
                   "PostgreSQL: they do not survive the host and are not shared",
            "detail": "set ZT_R2_DSN to a PostgreSQL DSN (docs/schr.md section 7)",
        })
    if schr.get("ok") and not schr.get("monitor_running"):
        out.append({
            "capability": "device attestation (SCHR)",
            "severity": "degraded",
            "why": "the staleness monitor is not running: a device that stops "
                   "reporting is never DEGRADED or QUARANTINED",
            "detail": "gateway.startup.start_schr_monitor() is started by "
                      "`python -m gateway --serve`",
        })

    pki = by_name.get("pki", {})
    if pki.get("is_development_root"):
        out.append({
            "capability": "PKI trust anchor",
            "severity": "degraded",
            "why": "the anchor is the DEVELOPMENT root generated by "
                   "deployment/scripts/gen_pki.sh",
            "detail": "docs/PKI_PRODUCTION.md — a production deployment "
                      "anchors on a CA whose key this repo has never held",
        })
    crl = pki.get("crl_freshness") or {}
    if crl.get("state") == "DEGRADED":
        out.append({
            "capability": "CRL freshness",
            "severity": "degraded",
            "why": crl["detail"],
            "detail": "past nextUpdate the CRL is FAILED and readiness is false",
        })
    if pki.get("warning"):
        # Expiring is not expired: check_pki() keeps ok: true and warns. That
        # warning is exactly a degraded capability and belongs in this list,
        # where an operator will actually see it.
        out.append({
            "capability": "PKI validity window",
            "severity": "degraded",
            "why": pki["warning"],
            "detail": f"re-issue before expiry; check_pki() warns "
                      f"{PKI_EXPIRY_WARN_DAYS} days out",
        })

    return out


def readiness_report() -> dict:
    """Aggregate readiness across all dependencies (backs ``/ready``).

    Core in-process dependencies (HSM, AI model, PKI) gate readiness; the
    external datastores (DB, MQTT, InfluxDB, Redis) are reported but only gate
    readiness when ``REQUIRE_SERVICES=1`` so the gateway can serve in dev
    without Docker.

    ``check_pki`` joined ``core`` in §2.7 — see its docstring for why an
    expired certificate is a readiness failure rather than a warning, and note
    that an ABSENT PKI stays ``ok: true``, so a host without ``certs/`` is
    unaffected by the change.
    """
    core = [check_hsm(), check_ai_model(), check_pki(), check_broker_crl(),
            check_schr()]
    services = [check_database(), check_mqtt(), check_influxdb(), check_redis()]
    require_services = os.environ.get("REQUIRE_SERVICES", "0") == "1"
    ready = all(c["ok"] for c in core) and (
        all(s["ok"] for s in services) if require_services else True)

    # F7. The list is computed unconditionally and gates NOTHING by default:
    # `ready` above is the same expression it has always been. Strict mode is
    # opt-in and unset on the deployed host, where the webhook hold and the
    # emulated HSM are deliberate.
    degraded = degraded_capabilities(core)
    strict = os.environ.get(READY_STRICT_VAR, "0") == "1"
    if strict and degraded:
        ready = False

    return {
        "ready": ready,
        "degraded": degraded,
        "ready_strict": strict,
        "HOW_TO_READ_READY": (
            "READ THE DEGRADED LIST, NOT THE BOOLEAN. `ready` means every "
            "dependency came UP; it does not mean every capability is fully "
            "operational. On a host where alert delivery is degraded, a "
            "detection still costs only a log line -- and `ready` will not "
            "tell you that. Under ZT_READY_STRICT=1 a non-empty list makes "
            "the verdict false; that mode is OFF here by decision."),
        "core": core,
        "services": services,
        "require_services": require_services,
    }


def crl_startup_check(now=None, status_path: Path | None = None) -> dict:
    """Start-up WARNING (never a refusal: fail-closed is crl_freshness's job) when the
    authoritative CRL is < CRL_WARN_DAYS from nextUpdate, or the last scheduled
    renewal failed or never finished."""
    import datetime
    import json as _json
    from core.zerotrust import crl_stage
    from core.zerotrust.mtls_config import resolve_trust_anchor
    now = now or datetime.datetime.now(datetime.timezone.utc)
    path = resolve_trust_anchor()["crl"] or str(crl_stage.DEFAULT_AUTHORITATIVE)
    fr = crl_freshness(path, now)
    out: dict = {"path": path, "state": fr.get("state"), "next_update": fr.get("next_update"),
                 "warnings": []}
    hrs = fr.get("hours_remaining")
    if hrs is not None:
        out["days_remaining"] = round(hrs / 24.0, 2)
        if hrs < CRL_WARN_DAYS * 24:
            out["warnings"].append(
                f"CRL nextUpdate {fr['next_update']} is {hrs / 24.0:.1f} days away "
                f"(< {CRL_WARN_DAYS} d): the scheduled renewal has not succeeded; "
                f"start Docker Desktop and run `bash deployment/ca/ca.sh reissue-crl`")
    elif fr.get("state") == "FAILED":
        out["warnings"].append(f"CRL check FAILED: {fr.get('detail')}")
    sp = status_path or RENEWAL_STATUS
    try:
        st = _json.loads(Path(sp).read_text(encoding="utf-8-sig"))
        out["renewal_status"] = st
        if st.get("mode") == "Check":                         # written before the C-07 Windows fix
            out["warnings"].append(f"the PKI renewal status was last written by a manual Check run, "
                                   f"not the daily Renew run: renewal health unknown (see {sp})")
        elif st.get("finished") is None:
            out["warnings"].append(f"the last PKI renewal run (started {st.get('started')}) "
                                   f"never finished: killed or logged off (see {sp})")
        elif st.get("exit") == 3:
            out["warnings"].append(f"the last PKI renewal run FAILED at {st.get('finished')} "
                                   f"(exit 3; logs/pki_lifecycle.log)")
        else:
            try:
                fin = datetime.datetime.fromisoformat(str(st["finished"]))
                if fin.tzinfo is None:
                    fin = fin.replace(tzinfo=datetime.timezone.utc)
                age = (now - fin).total_seconds() / 86400.0
            except (ValueError, TypeError):
                out["warnings"].append(f"the last PKI renewal run's finish time "
                                       f"{st.get('finished')!r} is unreadable (see {sp})")
            else:
                out["renewal_last_finished_days_ago"] = round(age, 2)
                if age > RENEWAL_STALE_DAYS:
                    out["warnings"].append(
                        f"no PKI renewal run has finished for {age:.1f} days (> {RENEWAL_STALE_DAYS} d): "
                        f"the daily task is not running (logged off, shut down or disabled); "
                        f"run `schtasks /Run /TN ZTIOT-PKI-Renewal` with Docker Desktop up")
    except FileNotFoundError:
        out["renewal_status"] = None
        out["warnings"].append(f"no PKI renewal status file ({sp}): the daily task has never run "
                               f"here or is not installed (docs/PKI_PRODUCTION.md, L-02)")
    except Exception as exc:                                  # noqa: BLE001
        out["warnings"].append(f"renewal status unreadable: {type(exc).__name__}")
    for w in out["warnings"]:
        logger.bind(event="crl_startup_check").warning("!!! " + w)
    return out


# --------------------------------------------------------------------------- #
# Component bootstrap
# --------------------------------------------------------------------------- #
def bootstrap() -> dict:
    """Initialise gateway components in dependency order. Returns a summary."""
    from gateway.api.dependencies import (
        get_identity_manager, get_policy_engine, get_micro_seg,
        get_auth_engine, get_alerter, get_sla_monitor, get_response_engine,
        get_device_registry,
    )
    logger.bind(event="bootstrap").info("initialising components")

    # 1. identity + policy first (auth depends on them)
    identity = get_identity_manager()
    policy = get_policy_engine()
    seg = get_micro_seg()
    # 2. auth engine (RS256 JWT) bound to identity + policy
    auth = get_auth_engine()
    # 3. defense stack
    alerter = get_alerter()
    sla = get_sla_monitor()
    response = get_response_engine()
    registry = get_device_registry()
    # R2 follow-up 1: roll every committed revocation forward BEFORE anything is
    # served. A kill can land between any two steps of the REVOKED path; the ledger
    # is the commit point and this makes the rest of it true again. Raises (the
    # gateway does not start) over a CRL it cannot trust.
    recovery = response.recover_revocations()
    try:
        crl_check = crl_startup_check()
    except Exception as exc:                                  # noqa: BLE001 -- warn only
        crl_check = {"error": f"{type(exc).__name__}: {exc}"}
        logger.bind(event="crl_startup_check").warning(f"!!! CRL start-up check error: {exc}")

    summary = {
        "identity_manager": identity is not None,
        "policy_engine": policy is not None,
        "micro_seg": seg is not None,
        "auth_engine": auth is not None,
        "alerter": alerter is not None,
        "sla_monitor": sla is not None,
        "response_engine": response is not None,
        "device_registry": registry is not None,
        "revocation_recovery": recovery,
        "crl_startup_check": crl_check,
    }
    logger.bind(event="bootstrap", components=summary).info("components ready")
    return summary


#: The pipeline constructed by the most recent successful ``start_monitoring()``.
#: Read-only for callers; ``/metrics`` (D5) reports its counters.
_MONITORING_PIPELINE = None


def get_monitoring_pipeline():
    """The live ``MonitoringPipeline``, or None if ``start_monitoring()`` has
    not run (or failed). Never constructs one as a side effect."""
    return _MONITORING_PIPELINE


def start_monitoring(devices: Optional[list[str]] = None) -> dict:
    """Start the side-channel monitoring pipeline for enrolled devices.

    Workstream D1: this used to call ``MonitoringPipeline()`` with **zero
    arguments** while its signature requires ``inference_engine`` and
    ``feature_extractor``, so it raised ``TypeError`` on every invocation, the
    bare ``except Exception`` swallowed it, and the function reported
    ``pipeline: false`` for the life of the project. The engine and extractor
    now come from the memoised providers in ``gateway.api.dependencies``; both
    resolve their artefact/width from ``core.model_registry`` rather than from a
    literal. ``window_alert`` is deliberately left None so ``ZT_WINDOW_ALERT``
    still resolves from the environment.

    The try/except stays — a missing model must degrade readiness, not crash the
    gateway — but it now logs and returns ``type(exc).__name__``. The bare
    swallow is exactly what hid the original bug.
    """
    global _MONITORING_PIPELINE
    from gateway.api.dependencies import get_device_registry
    registry = get_device_registry()
    ids = devices if devices is not None else [d.device_id for d in registry.list()]
    started: list[str] = []
    # Resolved OUTSIDE the try below, deliberately (D5). A misconfigured
    # ZT_ALERT_CHANNELS must abort startup, not be downgraded to
    # "pipeline: false" by the catch-all -- a gateway that silently monitors
    # with no working alert sink is worse than one that refuses to start.
    channels = default_alert_channels()
    try:
        from core.ai_defense.monitoring_pipeline import MonitoringPipeline
        from gateway.api.dependencies import (
            get_consensus_tracker, get_feature_extractor, get_inference_engine,
            get_response_engine)
        # R1: the consensus verdict now changes zero-trust state. Before R1 the
        # pipeline could only page; ResponseEngine was reachable from tests.
        pipeline = MonitoringPipeline(
            inference_engine=get_inference_engine(),
            feature_extractor=get_feature_extractor(),
            alerter=get_alerter_or_none(),
            alert_channels=channels,
            response_engine=get_response_engine(),
            consensus=get_consensus_tracker(),
        )
        _MONITORING_PIPELINE = pipeline
        for did in ids:
            started.append(did)
        logger.bind(event="monitoring", devices=started).info("monitoring armed")
        return {"started": started, "pipeline": True}
    except Exception as exc:  # noqa: BLE001
        _MONITORING_PIPELINE = None
        logger.bind(event="monitoring", error_type=type(exc).__name__).warning(
            f"monitoring pipeline unavailable: {type(exc).__name__}: {exc}")
        return {"started": started, "pipeline": False,
                "error_type": type(exc).__name__, "detail": str(exc)[:120]}


def get_alerter_or_none():
    """The shared ``SecurityAlerter`` singleton, or None to let
    ``MonitoringPipeline`` build its own (the pre-D1 behaviour)."""
    try:
        from gateway.api.dependencies import get_alerter
        return get_alerter()
    except Exception as exc:  # noqa: BLE001
        logger.bind(error_type=type(exc).__name__).warning(
            f"shared alerter unavailable, pipeline will build its own: "
            f"{type(exc).__name__}: {exc}")
        return None


def default_alert_channels():
    """Alert sinks for the live pipeline (D5).

    Resolves ``ZT_ALERT_CHANNELS``; None when unset, which leaves
    ``MonitoringPipeline`` on its own ``["websocket"]`` default. An unknown
    channel raises ``UnknownAlertChannelError`` here, at startup, rather than
    being discovered when the first real alert fails to dispatch.
    """
    from core.ai_defense.alerter import default_alert_channels as resolve
    return resolve()


# --------------------------------------------------------------------------- #
# Production TLS (uvicorn) — TLS 1.3 only
# --------------------------------------------------------------------------- #
def uvicorn_tls_kwargs() -> dict:
    """uvicorn kwargs that serve HTTPS with TLS 1.3 + mTLS for device auth.

    Used by the production launcher (not the in-process test client):
        uvicorn.run(app, host=..., port=8443, **uvicorn_tls_kwargs())

    §2.7 changed two things and deliberately did not change a third.

    **Paths come from ``resolve_trust_anchor()``** rather than from three
    independent ``os.environ.get`` calls, so the HTTPS listener, the MQTT
    broker and ``MTLSConfig`` cannot drift onto different anchors. With every
    variable unset the returned dict is byte-identical to the pre-§2.7 one.

    **Strict mode is now honoured here.** It previously gated
    ``MTLSConfig.generate_ssl_context()`` only, so ``ZT_PKI_STRICT=1`` broke
    ``hw_sim`` mTLS while uvicorn went on serving HTTPS on the dev root -- the
    "split posture" recorded three times and fixed zero. The gateway now
    refuses to start instead of serving.

    **``ssl_cert_reqs`` is unchanged, on purpose.** See the note below. C-20 adds the
    ``http``/``ws`` protocol keys, and only when ``ZT_CERT_BOUND_TOKENS`` is set.
    """
    from core.zerotrust.cert_binding import bound_tokens_enabled
    from core.zerotrust.mtls_config import (
        assert_pki_is_production_grade, resolve_trust_anchor)
    from gateway.api.peer_cert import peer_cert_protocols

    paths = resolve_trust_anchor()
    # Refuse before a listener trusting the dev root can exist. Unset -> no-op.
    assert_pki_is_production_grade(paths["ca"])
    return {
        "ssl_certfile": paths["cert"],
        "ssl_keyfile": paths["key"],
        "ssl_ca_certs": paths["ca"],
        # ssl.CERT_OPTIONAL, NOT CERT_REQUIRED. The old comment beside this line claimed
        # "mTLS required on device routes"; that was FALSE (measured 2026-08-08): nothing
        # enforced a client certificate, and the only consumer of client-cert identity
        # read the X-Client-Cert-CN *request header*, which any client can set.
        #
        # C-20 (R7) closes that without CERT_REQUIRED, which would still make the
        # dashboard unreachable (with ZT_TRIAGE_UI=1 a browser opens /ui as a top-level
        # navigation and cannot present a client certificate). Instead the handshake
        # certificate is handed to the app (gateway/api/peer_cert.py) and device tokens
        # are bound to it (RFC 8705 cnf / x5t#S256, core/zerotrust/cert_binding.py). The
        # header is no longer read. All of it is OFF unless ZT_CERT_BOUND_TOKENS=1, so
        # with the flag unset this dict is byte-identical to before; deploying it is L-17.
        "ssl_cert_reqs": ssl.CERT_OPTIONAL,
        # the protocol classes that put the handshake certificate in the ASGI scope
        **(peer_cert_protocols() if bound_tokens_enabled() else {}),
    }


if __name__ == "__main__":
    import json
    bootstrap()
    print(json.dumps(readiness_report(), indent=2))
