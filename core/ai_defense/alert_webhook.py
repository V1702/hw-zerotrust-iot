"""Alert WEBHOOK delivery — the leg that actually reaches a human (P3).

WHY THIS EXISTS
===============
Measured live (``LIVE_TRAFFIC_RESULT.md``), the alert chain was::

    5 detections -> 5 alert objects -> 3 past dedup -> 0 delivered to a human

and the cause was not one bug but three, none of which any test caught because
every one of them fails *silently*:

**A** ``gateway/api/dependencies.py`` builds ``SecurityAlerter()`` with no
arguments, so ``_ws is None`` and ``alerter.py:146`` falls through to the dev
fallback ``logger.info(f"[{channel}] ALERT ...")``. The ``[websocket] ALERT``
lines in the live log are **log lines**.

**B** ``RealtimeFeed.broadcast`` is ``async def`` while ``_dispatch`` calls it
synchronously from a sync ``process_trace``. Wiring A alone would have produced
an un-awaited coroutine -- a **second** silent no-op.

**C** the ``webhook`` branch only logged. It never performed an HTTP request,
while still appending itself to ``channels_sent`` and returning ``True``: a
channel that reported success while sending nothing.

This module closes C, which is the leg an **unattended** deployment can rely on.
A websocket delivers only into an open browser tab -- that is a console, not a
pager. A webhook POST leaves the process and reaches an endpoint that persists
it whether or not anybody is looking.

    ZT_ALERT_WEBHOOK_URL=https://hooks.example/…   # armed
    ZT_ALERT_WEBHOOK_URL=                          # <-- UNSET IS THE DEFAULT
                                                   #     AND THE ROLLBACK

**A URL, not a boolean** -- the ``ZT_PKI_CRL`` precedent (P1: "a path, not a
boolean"). Unset resolves to ``None``, which reproduces the dev-fallback log
line byte-for-byte.

THE TRAP, NAMED HERE BECAUSE IT WOULD DEFEAT THE WHOLE FLAG
-----------------------------------------------------------
Arming the URL is **not sufficient**. ``webhook`` must also appear in the
channel list, and ``MonitoringPipeline``'s default is ``["websocket"]``. The ON
configuration is **two** variables::

    ZT_ALERT_WEBHOOK_URL=<url>   AND   ZT_ALERT_CHANNELS=webhook

An armed URL that no channel list routes to is *armed with no producer* -- this
project's signature defect (§4.8's ``enqueue()`` with no caller; P2b's
``warmup_captures_seen == 0``). So it WARNS at construction rather than being
left to be inferred from a silence.

NOT PROMOTED. Default OFF. Choosing a destination is a deployment decision.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlparse

ENV_VAR = "ZT_ALERT_WEBHOOK_URL"

#: Seconds to wait for the receiving endpoint. Dispatch is SYNCHRONOUS and
#: blocks the serving loop for up to this long on a detection -- bounded by the
#: 60 s dedup window and the measured 0.48 % window FP rate, but real, and
#: written down here rather than discovered in production.
WEBHOOK_TIMEOUT_S = 3.0

VALID_SCHEMES = ("http", "https")

#: What every operator-facing surface shows in place of a webhook's path.
REDACTED = "<redacted>"


def redact_webhook_url(url: str | None) -> str | None:
    """``scheme://host[:port]`` plus a marker -- never the path, query or userinfo.

    P5 (2026-09-10). A push-relay webhook (ntfy, Slack, Discord, Teams) carries
    its CREDENTIAL IN THE PATH: whoever holds the full URL can post to the
    pager, and for ntfy can also SUBSCRIBE to it. The full URL was on ``/ready``
    (in ``PUBLIC_PREFIXES``, unauthenticated), in ``python -m gateway --check``,
    in the ARMED warning at construction, in every delivery error and in the
    INFO line of every delivered page. The host stays visible because an
    operator must still be able to tell WHICH destination is armed; the secret
    half does not.

    DISPLAY ONLY. Dispatch posts to the real URL; nothing here is posted to.
    Never raises.
    """
    if url is None:
        return None
    text = str(url).strip()
    if not text:
        return text
    try:
        p = urlparse(text)
        host = p.hostname or ""
        if p.port is not None:
            host = f"{host}:{p.port}"
    except ValueError:
        return REDACTED
    if not p.scheme or not host:
        return REDACTED
    secret = bool(p.path.strip("/") or p.query or p.fragment
                  or p.username or p.password)
    return f"{p.scheme}://{host}/{REDACTED}" if secret else f"{p.scheme}://{host}"


class AlertWebhookError(ValueError):
    """``ZT_ALERT_WEBHOOK_URL`` is not a usable destination.

    Raised at startup, deliberately, exactly as ``UnknownAlertChannelError`` is:
    a typo'd destination discovered at the moment a real attack needs reporting
    is a destination that already lost every earlier alert.
    """


class AlertDeliveryError(RuntimeError):
    """A dispatch attempt did not produce a receipt.

    Distinct from :class:`AlertWebhookError`: the configuration was fine, the
    delivery was not. Never fatal to the serving loop -- ``send_alert`` catches
    it, logs it, and counts it as an undelivered alert.
    """


def parse_webhook_url(value: str | None) -> str | None:
    """A well-formed http(s) URL -> itself; empty/None -> ``None``.

    Raises :class:`AlertWebhookError` on anything else.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    parsed = urlparse(text)
    if parsed.scheme not in VALID_SCHEMES:
        raise AlertWebhookError(
            f"{ENV_VAR}={value!r} has scheme {parsed.scheme!r}; expected one of "
            f"{', '.join(VALID_SCHEMES)}")
    if not parsed.netloc:
        raise AlertWebhookError(
            f"{ENV_VAR}={value!r} has no host; a webhook needs a destination")
    return text


def default_webhook_url() -> str | None:
    """Resolved destination from ``ZT_ALERT_WEBHOOK_URL``; None when unset."""
    return parse_webhook_url(os.environ.get(ENV_VAR))


def webhook_status() -> dict:
    """Resolved webhook configuration for readiness reports. Never raises.

    An operator must be able to SEE whether alerts have anywhere to go. A
    delivery channel that is misconfigured and does not say so in readiness is
    worse than no channel, because the log line looks identical either way.
    """
    raw = os.environ.get(ENV_VAR)
    status = {"alert_webhook": None, "alert_webhook_armed": False,
              "alert_webhook_error": None}
    if raw is None or not raw.strip():
        return status
    # REDACTED (P5): this dict is served on the unauthenticated /ready and
    # printed by --check. `alert_webhook_armed` is still computed from the
    # real value, so the readiness disclosure is unchanged.
    shown = redact_webhook_url(raw)
    try:
        resolved = parse_webhook_url(raw)
    except AlertWebhookError as exc:
        msg = str(exc)
        for s in {raw, raw.strip()}:
            if s:
                msg = msg.replace(s, shown)
        status["alert_webhook"] = shown
        status["alert_webhook_error"] = f"{type(exc).__name__}: {msg[:160]}"
        return status
    status["alert_webhook"] = shown
    status["alert_webhook_armed"] = resolved is not None
    return status


def post_alert(url: str, payload: dict, timeout: float = WEBHOOK_TIMEOUT_S) -> int:
    """POST one alert and return the HTTP status that RECEIPTED it.

    Only a 2xx counts as delivered. Anything else -- a 4xx/5xx, a refused
    connection, a timeout, a DNS failure -- raises :class:`AlertDeliveryError`,
    because the alternative is a channel that reports success while the page
    went nowhere, which is break C all over again.

    stdlib only, on purpose: an alert path that reaches a human must not acquire
    a new third-party dependency to do it.
    """
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "User-Agent": "ztiot-alerter/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = int(resp.status)
    except urllib.error.HTTPError as exc:
        raise AlertDeliveryError(
            f"webhook {redact_webhook_url(url)}rejected the alert: HTTP {exc.code}") from exc
    except Exception as exc:  # noqa: BLE001  (URLError, socket.timeout, OSError)
        raise AlertDeliveryError(
            f"webhook {redact_webhook_url(url)}unreachable: {type(exc).__name__}: "
            f"{str(exc)[:120]}") from exc
    if not 200 <= code < 300:
        raise AlertDeliveryError(
            f"webhook {redact_webhook_url(url)}answered HTTP {code}, which is not a receipt")
    return code


def unroutable_warning(url: str, channels) -> str:
    """The armed-but-unroutable message (see the module docstring's trap)."""
    return (f"{ENV_VAR} is ARMED ({redact_webhook_url(url)}) but 'webhook' is NOT in the alert "
            f"channel list {list(channels)} -- NOTHING WILL BE DELIVERED. "
            f"Set ZT_ALERT_CHANNELS=webhook as well; arming a destination with "
            f"no channel routing to it is a guardrail with no producer.")


def unarmed_warning(channels) -> str:
    """The routed-but-unarmed message — the MIRROR of :func:`unroutable_warning`.

    P4.10 / F16. ``unroutable_warning`` covers a URL armed with no channel
    routing to it. The DEPLOYED host is the other half of that pair:
    ``ZT_ALERT_CHANNELS=webhook`` is live while ``ZT_ALERT_WEBHOOK_URL`` is
    unset, so ``_dispatch`` falls through to the dev-fallback ``logger.info``
    line and returns no receipt. The accounting is honest -- ``delivered`` stays
    empty -- but ``send_alert`` still returns True and **nothing warns**, so the
    only signal that the pager is dead is an absence.

    ``readiness_report`` does disclose this (``degraded_capabilities``' first
    branch). The serving process did not, and readiness is not read at the
    moment an alert fires. Both halves of a two-variable ON must be loud when
    only one of them is set: this project's signature defect is the guardrail
    with no producer, and its exact inverse is the producer with no destination.
    """
    return (f"Alert channel 'webhook' is SELECTED (ZT_ALERT_CHANNELS={list(channels)}) "
            f"but {ENV_VAR} is UNSET -- NOTHING WILL BE DELIVERED. Webhook "
            f"dispatch will fall through to a local log line and produce no "
            f"receipt. Arming ON is TWO variables; set {ENV_VAR}=<url> as well.")


#: Marker key carried by every reachability probe payload. A destination that
#: pages a human on receipt must be able to tell a probe from a detection, and
#: the only way to guarantee that is to say so IN the payload rather than
#: relying on the operator to remember which POST was which.
PROBE_MARKER = "_ztiot_probe"


def probe_payload() -> dict:
    """The body :func:`probe_destination` sends. Unmistakably not an alert.

    No ``alert_id``, no ``severity``, no ``device_id`` -- a receiving relay that
    keys on those fields will not render this as a page, and one that renders
    everything will render something that says what it is.
    """
    return {
        PROBE_MARKER: True,
        "kind": "reachability_probe",
        "note": ("ZT-IoT gateway reachability probe -- NOT a security alert. "
                 "Sent once, by hand, before arming ZT_ALERT_WEBHOOK_URL."),
    }


def probe_destination(url: str, timeout: float = WEBHOOK_TIMEOUT_S) -> dict:
    """POST one marked probe and report whether the destination RECEIPTED it.

    WHY THIS IS NOT :func:`parse_webhook_url`. That function is **syntactic**:
    scheme plus netloc. It accepts ``https://hooks.example/nope`` cheerfully,
    and so did every pre-promotion check this project had. But dispatch is
    SYNCHRONOUS and blocks the serving loop for up to :data:`WEBHOOK_TIMEOUT_S`
    per detection, so **an armed URL at a dead endpoint is worse than an unarmed
    one**: it delivers exactly as little while costing 3 s of the serving loop
    on every alert, and -- the part that actually bites -- it makes
    ``readiness_report``'s ``alert delivery`` entry DISAPPEAR, because
    ``alert_webhook_armed`` is computed from the URL alone. That is F12/F15's
    lesson once more: the disclosure got quieter while the configuration got no
    better.

    Reachability cannot be inferred from a string, so it is measured. This is
    the pre-promotion gate: **probe, read a 2xx, then ``setx``** -- never the
    other way round.

    Never raises: a probe that raised would be a pre-flight check an operator
    has to wrap in try/except before they are allowed to learn the answer. The
    ``latency_ms`` is reported because it is the per-detection cost of this
    destination, and a destination that receipts in 2.9 s is a finding even
    though it passes.
    """
    import time

    out = {"url": redact_webhook_url(url), "reachable": False, "status": None,
           "latency_ms": None, "error": None, "timeout_s": timeout,
           "probe_was_marked": PROBE_MARKER}
    try:
        resolved = parse_webhook_url(url)
    except AlertWebhookError as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out
    if resolved is None:
        out["error"] = f"{ENV_VAR} is empty; there is no destination to probe"
        return out
    out["url"] = redact_webhook_url(resolved)
    t0 = time.perf_counter()
    try:
        out["status"] = post_alert(resolved, probe_payload(), timeout=timeout)
        out["reachable"] = True
    except AlertDeliveryError as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    if out["reachable"] and out["latency_ms"] and out["latency_ms"] > 1000:
        out["warning"] = (
            f"the destination receipted in {out['latency_ms']:.0f} ms and "
            f"dispatch is SYNCHRONOUS -- every detection will cost the serving "
            f"loop that long, up to the {timeout} s timeout")
    return out
