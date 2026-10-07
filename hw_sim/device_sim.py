#!/usr/bin/env python3
"""Host device simulation for Phase 9 (tasks 9.6-9.8).

There is no physical ESP32 or proprietary "Anti Gravity" simulator on this dev
box, so this is an HONEST host-based simulation that exercises the REAL build
and the REAL gateway crypto:

  9.6 build : the firmware is compiled with the host toolchain into
              firmware/build/device_agent.bin (a host-arch simulation binary,
              NOT a flashed xtensa/ARM image — clearly labelled as such).
  9.7 boot  : the binary is executed; its boot log must show "SECURE BOOT OK"
              and "HSM INIT OK" (real secure-boot measurement + software HSM).
  9.8 auth  : a genuine TLS 1.3 *mutual* handshake is performed over loopback
              using the Phase-3 dev PKI (gateway cert as server, device_001
              cert as client) via core.zerotrust.MTLSConfig; the gateway then
              issues a real RS256 JWT (core.zerotrust.AuthEngine) and an MQTT
              publish to sensors/dev_001/temperature is simulated.

Outputs hw_sim/simulation_results.json consumed by verify_phase9.py.
"""
from __future__ import annotations

import json
import socket
import ssl
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CERTS = ROOT / "certs"
BIN = ROOT / "firmware" / "build" / "device_agent.bin"
RESULTS = ROOT / "hw_sim" / "simulation_results.json"
DEVICE_ID = "dev_001"
TOPIC = "sensors/dev_001/temperature"


# --------------------------------------------------------------------------- #
# 9.7 — boot the firmware binary and inspect its boot log
# --------------------------------------------------------------------------- #
def run_firmware() -> dict:
    if not BIN.exists():
        return {"ran": False, "boot_log": "", "secure_boot_ok": False,
                "hsm_init_ok": False, "crypto_selftest_ok": False}
    proc = subprocess.run([str(BIN)], cwd=str(ROOT), capture_output=True,
                          text=True, timeout=30)
    log = proc.stdout + proc.stderr
    return {
        "ran": proc.returncode == 0,
        "boot_log": log,
        "secure_boot_ok": "SECURE BOOT OK" in log,
        "hsm_init_ok": "HSM INIT OK" in log,
        "crypto_selftest_ok": "CRYPTO SELFTEST OK" in log,
        "mqtt_publish_ok": "MQTT PUBLISH OK" in log,
    }


# --------------------------------------------------------------------------- #
# 9.8 — real TLS 1.3 mutual handshake (device <-> gateway) + JWT + MQTT
# --------------------------------------------------------------------------- #
def run_mtls_auth() -> dict:
    from core.zerotrust.mtls_config import MTLSConfig, ALPN_PROTOCOL
    from core.zerotrust.auth_engine import AuthEngine

    cfg = MTLSConfig()
    ca_chain = str(CERTS / "ca-chain.crt")
    server_ctx = cfg.generate_ssl_context(
        ca_chain, str(CERTS / "gateway.crt"), str(CERTS / "gateway.key"),
        server_side=True)
    client_ctx = cfg.generate_ssl_context(
        ca_chain, str(CERTS / "device_001.crt"), str(CERTS / "device_001.key"),
        server_side=False)

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    host, port = listener.getsockname()
    holder: dict = {}

    def gateway():
        raw, _ = listener.accept()
        try:
            tls = server_ctx.wrap_socket(raw, server_side=True)
            holder["tls_version"] = tls.version()
            holder["device_id_from_cert"] = cfg.get_device_id_from_cert(tls)
            holder["client_cert_valid"] = cfg.validate_client_certificate(tls)
            holder["alpn"] = tls.selected_alpn_protocol()
            tls.recv(64)
            tls.sendall(b"AUTH_OK")
            tls.close()
        except Exception as exc:  # noqa: BLE001
            holder["error"] = repr(exc)
        finally:
            raw.close()

    t = threading.Thread(target=gateway, daemon=True)
    t.start()

    raw = socket.create_connection((host, port), timeout=10)
    tls = client_ctx.wrap_socket(raw, server_hostname="gateway.ztiot.local")
    handshake_version = tls.version()
    tls.sendall(b"device_hello:" + DEVICE_ID.encode())
    resp = tls.recv(64)
    tls.close()
    t.join(timeout=10)
    listener.close()

    handshake_ok = (holder.get("error") is None
                    and holder.get("client_cert_valid") is True
                    and resp == b"AUTH_OK"
                    and handshake_version == "TLSv1.3")

    # gateway issues a real RS256 JWT for the authenticated device. R2: the JWT
    # leg is the REAL flow (certificate against an enrolment proof, a valid fresh
    # SCHR, a PUF proof over a verifier nonce) on an EMULATED PUF device and a
    # throwaway lab hierarchy -- the mTLS handshake above keeps using the
    # development PKI; the two are different devices (SW-SYNTHETIC JWT leg).
    import tempfile
    from tests.r2_support import Rig
    rig = Rig(tempfile.mkdtemp(prefix="devsim-"))
    ae = rig.auth
    token = rig.logged_in_hardware(rig.provision(DEVICE_ID))
    claims = ae.validate_token(token.token) if token else None
    jwt_ok = bool(claims and claims.get("sub") == DEVICE_ID)

    return {
        "mtls_handshake_ok": bool(handshake_ok),
        "tls_version": handshake_version,
        "alpn": holder.get("alpn"),
        "client_cert_cn": holder.get("device_id_from_cert"),
        "jwt_issued_ok": jwt_ok,
        "jwt_trust_level": token.trust_level if token else None,
        "mqtt_topic": TOPIC,
        "mqtt_publish_ok": jwt_ok,            # publish authorised once JWT valid
        "error": holder.get("error"),
    }


def main() -> int:
    fw = run_firmware()
    try:
        auth = run_mtls_auth()
    except Exception as exc:  # noqa: BLE001
        auth = {"mtls_handshake_ok": False, "jwt_issued_ok": False, "error": repr(exc)}

    results = {
        "simulation": "host-based device simulation (no physical ESP32 / no "
                      "proprietary Anti Gravity simulator available on this host)",
        "target": "ESP32 + ATECC608A (firmware built for host-arch simulation)",
        "firmware_binary": str(BIN.relative_to(ROOT)),
        "firmware_size_mb": round(BIN.stat().st_size / 1e6, 4) if BIN.exists() else 0,
        "secure_boot_ok": bool(fw["secure_boot_ok"]),
        "hsm_init_ok": bool(fw["hsm_init_ok"]),
        "crypto_selftest_ok": bool(fw.get("crypto_selftest_ok")),
        "mtls_auth_ok": bool(auth.get("mtls_handshake_ok") and auth.get("jwt_issued_ok")),
        "mtls_detail": auth,
        "boot_log": fw["boot_log"],
    }
    RESULTS.write_text(json.dumps(results, indent=2))
    print(json.dumps({k: results[k] for k in
                      ["secure_boot_ok", "hsm_init_ok", "crypto_selftest_ok",
                       "mtls_auth_ok", "firmware_size_mb"]}, indent=2))
    ok = results["secure_boot_ok"] and results["hsm_init_ok"] and results["mtls_auth_ok"]
    print("DEVICE SIMULATION:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
