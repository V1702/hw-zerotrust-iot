"""R2 Step 7: accept-good paired with refuse-revoked, and the CA-MISMATCH mutation,
for each LAB broker family (the host broker is covered by deployment/ca/ca_proof.py).

    python -m deployment.r2.broker_ca_mismatch --out DIR

Per family, two throwaway PKIs A and B (tests/pki_factory, device_002 revoked in A):
  paired     broker staged with A: device_001 (good) ACCEPTED, device_002 (on A's CRL)
             REFUSED with the broker-sent alert certificate_revoked
  mutation   same broker material but ca.crt from B: device_001 must be REFUSED with
             unknown_ca -- so the accept-good check can fail
Families:
  r2_default  eclipse-mosquitto:2.0 + config/mosquitto/mosquitto.conf (the R2 labs, the host)
  r1_goauth   iegomez/mosquitto-go-auth + deployment/r1/mosquitto.r1.conf. Its CONNECT is
              authorised by the gateway's HTTP backend, absent here, so "accepted" is the
              TLS layer only (handshake completes; MQTT CONNACK is not-authorised). Labelled.
              Its application-layer accept-good runs in verify_r1 (with the real backend).
Round 4 (B): r2_default ALSO checks the application layer -- the good device gets CONNACK 0
and a publish/subscribe round trip of a nonce, and under the CA-mismatch mutation it never
sees a CONNACK (both families).
TIER: SW-MEASURED.
"""
from __future__ import annotations

import argparse
import json
import shutil
import socket
import ssl
import subprocess
import sys
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from tests.pki_factory import build_test_pki          # noqa: E402

FAMILIES = {
    "r2_default": {"image": "eclipse-mosquitto:2.0", "conf": REPO / "config/mosquitto/mosquitto.conf",
                   "conf_at": "/mosquitto/config/mosquitto.conf", "certs_at": "/mosquitto/certs",
                   "names": {"ca": "ca.crt", "cert": "server.crt", "key": "server.key", "crl": "crl.pem"},
                   "accept_layer": "mqtt"},
    "r1_goauth": {"image": "iegomez/mosquitto-go-auth:latest", "conf": REPO / "deployment/r1/mosquitto.r1.conf",
                  "conf_at": "/etc/mosquitto/mosquitto.conf", "certs_at": "/pki",
                  "names": {"ca": "ca.crt", "cert": "broker.crt", "key": "broker.key", "crl": "crl.pem"},
                  "accept_layer": "tls"},
}


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def connect(ca: str, cert: str, key: str, port: int) -> dict:
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=ca)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(cert, key)
    vh = b"\x00\x04MQTT\x04\x02\x00\x3c"
    payload = b"\x00\x05probe"
    pkt = bytes([0x10, len(vh) + len(payload)]) + vh + payload
    raw = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        with ctx.wrap_socket(raw, server_hostname="localhost") as t:
            t.settimeout(5)
            t.sendall(pkt)
            data = t.recv(4)
            if len(data) < 4:
                return {"tls_ok": True, "accepted": False, "layer": "tls-or-mqtt",
                        "error": "closed before CONNACK"}
            return {"tls_ok": True, "accepted": data[3] == 0, "layer": "mqtt", "connack_rc": data[3]}
    except ssl.SSLError as e:
        return {"tls_ok": False, "accepted": False, "layer": "tls", "error": str(e)}
    except OSError as e:
        return {"tls_ok": False, "accepted": False, "layer": "socket", "error": str(e)}


def run_broker(fam: dict, certs: Path) -> tuple[str, int]:
    port, name = _port(), f"zt-camm-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:8883",
                    "-v", f"{fam['conf']}:{fam['conf_at']}:ro", "-v", f"{certs}:{fam['certs_at']}:ro",
                    fam["image"]], check=True, capture_output=True, timeout=120)
    for _ in range(60):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            time.sleep(0.5)
            return name, port
        except OSError:
            time.sleep(0.5)
    return name, port


def stop(name: str) -> str:
    log = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    return (log.stdout + log.stderr)[-2000:]


def stage(fam: dict, d: Path, a: dict, ca_from: dict) -> None:
    d.mkdir(parents=True)
    n = fam["names"]
    shutil.copy(ca_from["ca"], d / n["ca"])
    shutil.copy(a["gateway_cert"], d / n["cert"])
    shutil.copy(a["gateway_key"], d / n["key"])
    shutil.copy(a["crl"], d / n["crl"])
    for f in d.iterdir():
        f.chmod(0o644)


def family(name: str, fam: dict, work: Path) -> dict:
    a = build_test_pki(work / "A", revoked=("device_002",))
    b = build_test_pki(work / "B")
    good = lambda p: connect(a["ca"], a["device_001_cert"], a["device_001_key"], p)  # noqa: E731
    bad = lambda p: connect(a["ca"], a["device_002_cert"], a["device_002_key"], p)   # noqa: E731
    R: dict = {"image": fam["image"], "conf": str(fam["conf"].relative_to(REPO)),
               "accept_layer": fam["accept_layer"]}
    stage(fam, work / "certs_A", a, a)
    br, port = run_broker(fam, work / "certs_A")
    from deployment.r1.probes import mqtt_roundtrip
    app = lambda p: mqtt_roundtrip("127.0.0.1", p, a["ca"], a["device_001_cert"],  # noqa: E731
                                   a["device_001_key"], client_id="device_001",
                                   topic="ztiot/ca-mismatch/device_001",
                                   server_hostname="localhost")
    R["paired"] = {"good": good(port), "revoked": bad(port), "good_app": app(port)}
    R["paired"]["log"] = stop(br)
    stage(fam, work / "certs_Bca", a, b)
    br, port = run_broker(fam, work / "certs_Bca")
    R["mutation_ca_mismatch"] = {"good": good(port), "good_app": app(port)}
    R["mutation_ca_mismatch"]["log"] = stop(br)
    g, r, m = R["paired"]["good"], R["paired"]["revoked"], R["mutation_ca_mismatch"]["good"]
    accepted = g["accepted"] if fam["accept_layer"] == "mqtt" else g["tls_ok"]
    R["checks"] = {
        "accepts_good": accepted,
        "refuses_revoked_by_crl": (not r["tls_ok"]) and "CERTIFICATE_REVOKED" in r.get("error", ""),
        "mutation_ca_mismatch_refuses_good": (not m["tls_ok"]) and "UNKNOWN_CA" in m.get("error", ""),
        "mutation_ca_mismatch_no_connack": R["mutation_ca_mismatch"]["good_app"].get("connack_seen") is False,
    }
    if fam["accept_layer"] == "mqtt":
        R["checks"]["app_accept_good_roundtrip"] = R["paired"]["good_app"].get("roundtrip") is True
    R["pass"] = all(R["checks"].values())
    return R


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    work = out / "broker_ca_mismatch_work"
    shutil.rmtree(work, ignore_errors=True)
    R = {"tier": "SW-MEASURED", "git_sha": subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
        "families": {}}
    for n, f in FAMILIES.items():
        R["families"][n] = family(n, f, work / n)
    R["pass"] = all(f["pass"] for f in R["families"].values())
    shutil.rmtree(work, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    (out / "broker_ca_mismatch.json").write_text(json.dumps(R, indent=1))
    print(json.dumps({n: f["checks"] for n, f in R["families"].items()} | {"pass": R["pass"]}, indent=1))
    return 0 if R["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
