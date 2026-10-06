"""Measure the R1 broker's behaviour with an EXPIRED CRL (R1 close-out, item 2).

    python deployment/r1/crl_expiry_probe.py

Runs the R1 broker image (iegomez/mosquitto-go-auth) with the R1 TLS listener
settings (8883, TLS 1.3, require_certificate, crlfile) and NO auth plugin, so the
outcome is decided by the TLS/CRL layer alone. For each CRL case a valid client
certificate and a revoked one try to connect with mosquitto_pub from the
ztiot-r1:dev image. Result: deployment/r1/out/crl_expiry_probe.json.
"""
from __future__ import annotations

import datetime
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

BROKER_IMAGE = "iegomez/mosquitto-go-auth:latest"
CLIENT_IMAGE = "ztiot-r1:dev"
NET = "ztiot-crlprobe"
OUT = Path(__file__).resolve().parent / "out" / "crl_expiry_probe.json"
NOW = datetime.datetime.now(datetime.timezone.utc)
DAY = datetime.timedelta(days=1)

CONF = """per_listener_settings false
allow_anonymous true
listener 8883
protocol mqtt
cafile /pki/ca.crt
certfile /pki/broker.crt
keyfile /pki/broker.key
crlfile /pki/crl.pem
require_certificate true
use_identity_as_username false
tls_version tlsv1.3
log_dest stdout
log_type all
connection_messages true
persistence false
"""


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _pem(obj):
    return obj.public_bytes(serialization.Encoding.PEM)


def _key_pem(k):
    return k.private_bytes(serialization.Encoding.PEM,
                           serialization.PrivateFormat.TraditionalOpenSSL,
                           serialization.NoEncryption())


def build(d: Path) -> dict:
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca = (x509.CertificateBuilder().subject_name(_name("probe-ca"))
          .issuer_name(_name("probe-ca")).public_key(ca_key.public_key())
          .serial_number(1).not_valid_before(NOW - 60 * DAY)
          .not_valid_after(NOW + 365 * DAY)
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True,
                                       True, False, False), True)
          .add_extension(ski, False)
          .sign(ca_key, hashes.SHA256()))
    (d / "ca.crt").write_bytes(_pem(ca))
    serials = {}

    def leaf(name, cn, eku, san):
        k = ec.generate_private_key(ec.SECP256R1())
        sn = x509.random_serial_number()
        c = (x509.CertificateBuilder().subject_name(_name(cn)).issuer_name(ca.subject)
             .public_key(k.public_key()).serial_number(sn)
             .not_valid_before(NOW - 60 * DAY).not_valid_after(NOW + 90 * DAY)
             .add_extension(x509.ExtendedKeyUsage([eku]), False)
             .add_extension(x509.SubjectAlternativeName(san), False)
             .add_extension(x509.AuthorityKeyIdentifier
                            .from_issuer_subject_key_identifier(ski), False)
             .sign(ca_key, hashes.SHA256()))
        (d / f"{name}.crt").write_bytes(_pem(c))
        (d / f"{name}.key").write_bytes(_key_pem(k))
        serials[name] = sn

    leaf("broker", "broker", ExtendedKeyUsageOID.SERVER_AUTH, [x509.DNSName("broker")])
    leaf("good", "device-good", ExtendedKeyUsageOID.CLIENT_AUTH, [x509.DNSName("good")])
    leaf("revoked", "device-revoked", ExtendedKeyUsageOID.CLIENT_AUTH,
         [x509.DNSName("revoked")])

    def crl(fname, last, nxt):
        b = (x509.CertificateRevocationListBuilder().issuer_name(ca.subject)
             .last_update(last).next_update(nxt)
             .add_extension(x509.AuthorityKeyIdentifier
                            .from_issuer_subject_key_identifier(ski), False)
             .add_revoked_certificate(x509.RevokedCertificateBuilder()
                                      .serial_number(serials["revoked"])
                                      .revocation_date(last).build()))
        (d / fname).write_bytes(_pem(b.sign(ca_key, hashes.SHA256())))
        return {"last_update": last.isoformat(), "next_update": nxt.isoformat()}

    return {"fresh": crl("crl_fresh.pem", NOW - DAY, NOW + 30 * DAY),
            "expired": crl("crl_expired.pem", NOW - 40 * DAY, NOW - 10 * DAY)}


def sh(args, check=False, timeout=60):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError(f"{args}: {p.stderr}")
    return p


def attempt(pki: Path, who: str) -> dict:
    vol = f"{pki.as_posix()}:/pki:ro"
    p = sh(["docker", "run", "--rm", "--network", NET, "-v", vol, CLIENT_IMAGE,
            "mosquitto_pub", "-h", "broker", "-p", "8883", "--cafile", "/pki/ca.crt",
            "--cert", f"/pki/{who}.crt", "--key", f"/pki/{who}.key",
            "--tls-version", "tlsv1.3", "-t", "probe", "-m", "x", "-q", "1",
            "-d"], timeout=60)
    text = (p.stdout + p.stderr).strip()
    return {"returncode": p.returncode, "connected": "CONNACK" in text and p.returncode == 0,
            "client_output_tail": text[-400:]}


def main() -> int:
    sh(["docker", "network", "rm", NET])
    sh(["docker", "network", "create", NET], check=True)
    result = {"what": "R1 broker TLS/CRL layer with fresh vs expired CRL",
              "broker_image": BROKER_IMAGE,
              "broker_image_id": sh(["docker", "image", "inspect", "-f", "{{.Id}}",
                                     BROKER_IMAGE]).stdout.strip(),
              "listener": "8883 tlsv1.3 require_certificate crlfile; auth plugin "
                          "removed so only TLS/CRL decides",
              "measured_utc": NOW.isoformat(), "cases": {}}
    try:
        with tempfile.TemporaryDirectory(dir=OUT.parent.parent) as tmp:
            d = Path(tmp)
            result["crls"] = build(d)
            (d / "mosquitto.conf").write_text(CONF)
            for case in ("fresh", "expired"):
                (d / "crl.pem").write_bytes((d / f"crl_{case}.pem").read_bytes())
                sh(["docker", "rm", "-f", "crlprobe-broker"])
                sh(["docker", "run", "-d", "--name", "crlprobe-broker",
                    "--network-alias", "broker", "--network", NET,
                    "-v", f"{d.as_posix()}:/pki:ro",
                    "-v", f"{(d / 'mosquitto.conf').as_posix()}:/etc/mosquitto/mosquitto.conf:ro",
                    BROKER_IMAGE], check=True)
                time.sleep(3)
                running = sh(["docker", "inspect", "-f", "{{.State.Running}}",
                              "crlprobe-broker"]).stdout.strip() == "true"
                res = {"broker_running": running,
                       "good_client": attempt(d, "good"),
                       "revoked_client": attempt(d, "revoked")}
                res["broker_log_tail"] = sh(["docker", "logs", "crlprobe-broker"]
                                            ).stdout[-1500:]
                result["cases"][case] = res
                print(case, "good:", res["good_client"]["connected"],
                      "revoked:", res["revoked_client"]["connected"], flush=True)
    finally:
        sh(["docker", "rm", "-f", "crlprobe-broker"])
        sh(["docker", "network", "rm", NET])
    e = result["cases"].get("expired", {})
    result["finding"] = (
        "REJECT ALL" if e and not e["good_client"]["connected"]
        and not e["revoked_client"]["connected"] else
        "ACCEPT ALL" if e and e["good_client"]["connected"]
        and e["revoked_client"]["connected"] else
        "MIXED: see cases")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2))
    print("expired CRL ->", result["finding"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
