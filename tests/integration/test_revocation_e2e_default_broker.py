"""R2 item 2: REVOKED via the real ResponseEngine is enforced by the DEFAULT broker.

Runs deployment/r2/docker-compose.revocation.yml: eclipse-mosquitto:2.0 on the
committed default mosquitto.conf + the real gateway (R1 image). Two devices
enrolled; one is driven to REVOKED by attack windows through the real pipeline
(no revocation script). Then a NEW TLS connect with the revoked cert is refused,
the bystander's is accepted, and the broker's CRL copy was staged by the
publisher. See deployment/r2/revocation_e2e.py.

Skipped when Docker or the ztiot-r1:dev image is unavailable. Slow (~minutes).
"""
from __future__ import annotations

import subprocess

import pytest

from deployment.r2 import run_revocation_e2e

pytestmark = [pytest.mark.integration, pytest.mark.slow]


def _image_ok() -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", "ztiot-r1:dev"],
                              capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


if not _image_ok():
    pytest.skip("docker / ztiot-r1:dev image not available", allow_module_level=True)


def test_revoked_device_refused_bystander_accepted_on_default_broker() -> None:
    r = run_revocation_e2e.run()
    raw = r.get("raw") or {}
    assert "harness_error" not in raw, raw.get("harness_traceback") or r
    checks = raw["checks"]
    assert all(checks.values()), (checks, r["broker_log_tail"])
    lat = raw["latency_ms"]
    assert lat["revoked_verdict_to_refusal"] > 0
    assert raw["publisher"]["broker_copy"] == "/broker-certs/crl.pem"
