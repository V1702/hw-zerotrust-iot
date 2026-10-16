"""R2 item 2 (in the gateway container): REVOKED on the DEFAULT broker, end to end.

    python -m deployment.r2.revocation_e2e

No script revokes anything here. The real gateway (``deployment.r1.r1_harness``
Gateway: real FastAPI app, real monitoring pipeline, real ResponseEngine from
gateway.api.dependencies) is fed attack windows until the consensus verdict
drives the device to REVOKED the way production does -- QUARANTINED, operator
restore, attack again -> repeated quarantine -> REVOKED -- through
``ResponseEngine._enter_revoked`` -> ``IdentityManager.revoke_certificate`` ->
``CRLPublisher.publish`` (sign, write /pki/crl.pem, STAGE into the broker's
copy) -> ``reload_broker`` (SIGHUP, proc:mosquitto).

Two devices are enrolled. Asserted afterwards, from the gateway side (outside
the device netns, so the nftables quarantine is not what refuses):
  * the revoked device's current cert gets no CONNACK -- refused at TLS;
  * the bystander's cert is accepted (CONNACK 0);
  * the broker's copy is byte-identical to /pki/crl.pem and holds the serial.
Latency is the REVOKED verdict (consensus stamp) -> first refused handshake.

Writes /out/revocation_e2e_raw.json.
"""
from __future__ import annotations

import json
import os
import time
import traceback
from pathlib import Path

from deployment.r1 import r1_harness as H

BROKER_COPY = Path(os.environ.get("ZT_BROKER_CRL", "/broker-certs/crl.pem"))


def _accepted(r: dict) -> bool:
    return r.get("accepted") is True and r.get("layer") == "mqtt"


def run(R: dict) -> None:
    from cryptography import x509
    R["softhsm"] = H.init_softhsm()
    R["network"] = H.setup_network()
    gw = H.Gateway()
    R["serving"] = gw.serve()
    pub = gw.resp.crl_publisher
    R["publisher"] = {"type": f"{type(pub).__module__}.{type(pub).__qualname__}",
                      "crl_path": str(pub.crl_path), "broker_copy": str(pub.broker_copy),
                      "reload": pub.reload}
    caps = H.benign_corpus(gw.L)["paths"]
    a = H.Device(gw, "r2-rev-a").enroll()
    b = H.Device(gw, "r2-rev-b").enroll()
    R["baseline"] = {"a": a.tls_cert_probe(), "b": b.tls_cert_probe()}

    # attack -> QUARANTINED; operator restore; attack -> REVOKED (repeated quarantine)
    gw.feed(a.id, H.attack_windows(gw.L, gw.gain, caps[0], seed=9001),
            stop=H.until_state(a, "QUARANTINED", "QUARANTINED_PENDING"))
    R["after_first_attack"] = a.state
    restore = gw.resp.restore_device(a.id, H.OPERATOR, fresh_record_valid=True)
    (a.dir / "cert.pem").write_text(restore["new_cert_pem"])
    a.serial = restore["new_cert_serial"]
    R["restored_serial"] = a.serial
    R["after_restore_probe"] = a.tls_cert_probe()
    gw.feed(a.id, H.attack_windows(gw.L, gw.gain, caps[0], seed=9002),
            stop=H.until_state(a, "REVOKED"))
    res = gw.pipe.last_response(a.id)
    refused = H.wait_broker_refuses(a, timeout_s=15.0)
    crl_stamps = gw.resp.wait_crl() or {}           # R3: the CRL half runs after the ack
    R["state_a"], R["state_b"] = a.state, b.state
    R["response"] = {"actions": getattr(res, "actions_taken", None),
                     "stamps": {**(getattr(res, "stamps", None) or {}), **crl_stamps},
                     "success": getattr(res, "success", None)}
    R["refused"] = refused
    R["bystander_after"] = b.tls_cert_probe()
    auth, copy = (H.PKI / "crl.pem").read_bytes(), BROKER_COPY.read_bytes()
    crl = x509.load_pem_x509_crl(copy)
    R["broker_copy"] = {"byte_identical_to_authoritative": auth == copy,
                        "serial_in_broker_copy":
                            crl.get_revoked_certificate_by_serial_number(a.serial) is not None,
                        "crl_number": crl.extensions.get_extension_for_class(
                            x509.CRLNumber).value.crl_number}
    st = R["response"]["stamps"] or {}
    if refused.get("refused") and "consensus" in st:
        R["latency_ms"] = {
            "revoked_verdict_to_refusal": (refused["t_refused_ns"] - st["consensus"]) / 1e6,
            "trust_change_to_refusal": (refused["t_refused_ns"] - st["trust_change"]) / 1e6,
            "verdict_to_broker_reload_sent": (st["broker_reload_sent"] - st["consensus"]) / 1e6,
            "probe_attempts": refused["attempts"],
            "clock": "time.perf_counter_ns, one process (gateway)"}
    R["checks"] = {
        "baseline_both_accepted": _accepted(R["baseline"]["a"]) and _accepted(R["baseline"]["b"]),
        "restored_cert_accepted": _accepted(R["after_restore_probe"]),
        "revoked_by_response_engine": a.state == "REVOKED"
            and "cert_revoked" in (R["response"]["actions"] or [])
            and "broker_reload_sent" in (R["response"]["stamps"] or {}),   # R3: after the ack
        "revoked_cert_refused_at_tls": bool(refused.get("refused")),
        "bystander_still_accepted": b.state == "TRUSTED" and _accepted(R["bystander_after"]),
        "broker_copy_staged": R["broker_copy"]["byte_identical_to_authoritative"]
            and R["broker_copy"]["serial_in_broker_copy"],
    }


def main() -> int:
    R: dict = {"started": time.time(), "git_sha": os.environ.get("ZT_R1_GIT_SHA")}
    try:
        run(R)
    except Exception as exc:                                   # noqa: BLE001
        # recorded as a failed run, exit code says so (harness, not core/)
        R["harness_error"] = f"{type(exc).__name__}: {exc}"
        R["harness_traceback"] = traceback.format_exc()
        print(R["harness_traceback"], flush=True)
    R["finished"] = time.time()
    H.OUT.mkdir(parents=True, exist_ok=True)
    (H.OUT / "revocation_e2e_raw.json").write_text(json.dumps(R, indent=1, default=str))
    print(json.dumps({"checks": R.get("checks"), "latency_ms": R.get("latency_ms"),
                      "error": R.get("harness_error")}, indent=1), flush=True)
    return 0 if "harness_error" not in R and all(R.get("checks", {}).values()) else 3


if __name__ == "__main__":
    raise SystemExit(main())
