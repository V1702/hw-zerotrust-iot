"""R2 FU4 (in the gateway container): reissue_crl.sh signs THROUGH SoftHSM, with
NO CA private key on disk, and the DEFAULT broker enforces the result.

    python -m deployment.r2.crl_hsm_proof          (docker-compose.crlhsm.yml)

1. lab PKI (root -> intermediate, intermediate.key on disk) staged for the broker;
   two client certificates issued by the intermediate (d1, d2).
2. SoftHSM token initialised; ``ca_signer.import_ca_key_once`` imports the intermediate key
   into it (label ``ztiot-intermediate-ca``). SAME KEY? the token object's public
   modulus is compared with intermediate.key and intermediate.crt, and its
   CKA_SENSITIVE / CKA_EXTRACTABLE attributes are read back.
3. intermediate.key is DELETED from disk.
4. d2 is revoked in the ledger; ``deployment/scripts/reissue_crl.sh`` runs with
   ZT_HSM_BACKEND=pkcs11 against /pki (ZT_CERTS_DIR) and stages to the broker copy.
5. The new CRL verifies against ca-chain.crt (openssl and cryptography), lists d2,
   numbers above the old one; the broker (SIGHUP) refuses d2 and accepts d1.
6. MUTATION CONTROL: an EMPTY token (no CA key) + no key file -> the reissue must
   FAIL, and the broker's CRL must be unchanged: the signature really came from
   the token.

Writes /out/crl_hsm_proof.json.
"""
from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from deployment.r1 import r1_harness as H                      # FIRST: env + log sinks

PKI = Path("/pki")
BCERTS = Path(os.environ.get("ZT_BROKER_CRL", "/broker-certs/crl.pem")).parent
REPO = Path("/repo")


def sh(cmd: list[str], env: dict | None = None, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300, **kw)


def client_cert(name: str) -> dict:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    ik = serialization.load_pem_private_key((PKI / "intermediate.key").read_bytes(), None)
    ic = x509.load_pem_x509_certificate((PKI / "intermediate.crt").read_bytes())
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .issuer_name(ic.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
                           critical=False)
            .sign(ik, hashes.SHA256()))
    d = Path("/tmp/clients") / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    (d / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return {"cert": str(d / "cert.pem"), "key": str(d / "key.pem"),
            "serial": cert.serial_number, "not_after": cert.not_valid_after_utc,
            "subject": cert.subject}


def probe(c: dict, tag: str) -> dict:
    from deployment.r1.probes import mqtt_connect
    return mqtt_connect(host="broker", port=8883, ca=str(PKI / "ca.crt"), cert=c["cert"],
                        key=c["key"], client_id=f"crlhsm-{tag}-{time.time_ns()}",
                        timeout=3.0)


def crl_info(path: Path) -> dict:
    from cryptography import x509
    crl = x509.load_pem_x509_crl(path.read_bytes())
    inter = x509.load_pem_x509_certificate((PKI / "intermediate.crt").read_bytes())
    ossl = sh(["openssl", "crl", "-in", str(path), "-CAfile", str(PKI / "ca-chain.crt"),
               "-noout", "-verify"])
    return {"sha256": __import__("hashlib").sha256(path.read_bytes()).hexdigest(),
            "crl_number": crl.extensions.get_extension_for_class(
                x509.CRLNumber).value.crl_number,
            "serials": sorted(r.serial_number for r in crl),
            "next_update": crl.next_update_utc.isoformat(),
            "issuer_is_intermediate": crl.issuer == inter.subject,
            "signature_valid_cryptography": crl.is_signature_valid(inter.public_key()),
            "openssl_verify": (ossl.stdout + ossl.stderr).strip()}


def token_key(label: str) -> dict:
    """The CA key object as the TOKEN reports it: pkcs11-tool's listing, and the
    attributes read straight off the PRIVATE object with PyKCS11 (the token holds
    no public object; CKA_MODULUS is a public attribute of a private RSA key and
    readable even when the key is sensitive). Not our HSMInterface code."""
    out = sh(["pkcs11-tool", "--module", H.SOFTHSM_LIB, "--token-label", label,
              "--login", "--pin", H.HSM_PIN, "--list-objects", "--type", "privkey"])
    import PyKCS11 as P
    lib = P.PyKCS11Lib()
    lib.load(H.SOFTHSM_LIB)
    slot = next(s_ for s_ in lib.getSlotList(tokenPresent=True)
                if lib.getTokenInfo(s_).label.strip() == label)
    sess = lib.openSession(slot)
    sess.login(H.HSM_PIN)
    try:
        objs = sess.findObjects([(P.CKA_CLASS, P.CKO_PRIVATE_KEY),
                                 (P.CKA_LABEL, "ztiot-intermediate-ca")])
        attrs = {}
        if len(objs) == 1:
            mod, sens, extr, priv = sess.getAttributeValue(
                objs[0], [P.CKA_MODULUS, P.CKA_SENSITIVE, P.CKA_EXTRACTABLE, P.CKA_PRIVATE])
            attrs = {"modulus": int.from_bytes(bytes(mod), "big"), "CKA_SENSITIVE": bool(sens),
                     "CKA_EXTRACTABLE": bool(extr), "CKA_PRIVATE": bool(priv)}
    finally:
        sess.logout()
        sess.closeSession()
    return {"list_objects": out.stdout[-2500:], "rc": out.returncode,
            "n_private_objects_with_label": len(objs),
            "public_modulus": attrs.pop("modulus", None), **attrs}


def run_reissue(label: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "ZT_CERTS_DIR": str(PKI), "BROKER_CRL": str(BCERTS / "crl.pem"),
           "ZT_BROKER_RELOAD": "proc:mosquitto", "PYTHON": sys.executable,
           "ZT_HSM_BACKEND": "pkcs11", "ZT_HSM_PKCS11_LIB": H.SOFTHSM_LIB,
           "HSM_TOKEN_LABEL": label, "HSM_PIN": H.HSM_PIN, "DAYS_CRL": "30"}
    return sh(["bash", str(REPO / "deployment" / "scripts" / "reissue_crl.sh")], env=env)


def main() -> int:
    R: dict = {"git_sha": os.environ.get("ZT_R1_GIT_SHA"), "started": time.time()}
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from core.hsm.hsm_interface import HSMInterface
        from core.zerotrust.ca_signer import CA_HSM_LABEL, import_ca_key_once, load_ca
        from core.zerotrust.revocation_ledger import RevocationLedger, openssl_dn
        R["softhsm"] = H.init_softhsm(provision_ca=False)   # step 2 imports, explicitly
        d1, d2 = client_cert("crlhsm-d1"), client_cert("crlhsm-d2")
        led = RevocationLedger(PKI / "crl-db" / "index.txt")
        for c in (d1, d2):
            led.record_issued(c["serial"], openssl_dn(c["subject"]), c["not_after"])
        R["before"] = {"crl": crl_info(BCERTS / "crl.pem"),
                       "d1": probe(d1, "d1"), "d2": probe(d2, "d2")}
        # 2. import into the token, through the production loader
        os.environ.update({"ZT_HSM_BACKEND": "pkcs11", "ZT_HSM_PKCS11_LIB": H.SOFTHSM_LIB,
                           "HSM_TOKEN_LABEL": H.HSM_LABEL, "HSM_PIN": H.HSM_PIN})
        hsm = HSMInterface(pkcs11_lib_path=H.SOFTHSM_LIB, token_label=H.HSM_LABEL,
                           pin=H.HSM_PIN)
        hsm.connect()
        R["token_had_key_before_import"] = hsm.find_key(CA_HSM_LABEL) is not None
        import_ca_key_once(hsm, (PKI / "intermediate.key").read_bytes(),
                           PKI / "intermediate.crt", PKI / "ca-chain.crt")
        load_ca(hsm, PKI / "intermediate.crt", PKI / "ca-chain.crt")
        hsm.disconnect()
        file_mod = serialization.load_pem_private_key(
            (PKI / "intermediate.key").read_bytes(), None).public_key().public_numbers().n
        cert_mod = x509.load_pem_x509_certificate(
            (PKI / "intermediate.crt").read_bytes()).public_key().public_numbers().n
        tk = token_key(H.HSM_LABEL)
        R["token_object"] = tk
        R["same_key"] = {"token_modulus_equals_file": tk["public_modulus"] == file_mod,
                         "file_modulus_equals_cert": file_mod == cert_mod,
                         "note": "the token object is an IMPORT of intermediate.key: "
                                 "one key, two copies until the file is deleted"}
        # 3. delete the on-disk CA key
        (PKI / "intermediate.key").unlink()
        R["key_file_deleted"] = not (PKI / "intermediate.key").exists()
        R["no_ca_key_files_left"] = sorted(str(p) for p in PKI.rglob("*.key")
                                           if "intermediate" in p.name or "root" in p.name)
        # 4. revoke d2 in the ledger, reissue through the token
        led.revoke(d2["serial"], openssl_dn(d2["subject"]), d2["not_after"], "keyCompromise")
        run = run_reissue(H.HSM_LABEL)
        R["reissue"] = {"rc": run.returncode, "out": (run.stdout + run.stderr)[-4000:]}
        time.sleep(1.0)
        after = crl_info(PKI / "crl.pem")
        R["after"] = {"crl": after, "broker_copy": crl_info(BCERTS / "crl.pem"),
                      "copy_identical": (PKI / "crl.pem").read_bytes()
                      == (BCERTS / "crl.pem").read_bytes(),
                      "d1": probe(d1, "d1b"), "d2": probe(d2, "d2b")}
        # 6. mutation control: an EMPTY token, no key file -> must not sign
        sh(["softhsm2-util", "--init-token", "--free", "--label", "empty-token",
            "--pin", H.HSM_PIN, "--so-pin", "5678"])
        before_mut = (BCERTS / "crl.pem").read_bytes()
        mut = run_reissue("empty-token")
        R["mutation_empty_token"] = {
            "rc": mut.returncode, "out": (mut.stdout + mut.stderr)[-1500:],
            "broker_copy_unchanged": (BCERTS / "crl.pem").read_bytes() == before_mut}
        b = R["before"]
        R["checks"] = {
            "before_d1_accepted": b["d1"].get("accepted") is True,
            "before_d2_accepted": b["d2"].get("accepted") is True,
            "token_modulus_equals_file_and_cert": all(
                R["same_key"][k] for k in ("token_modulus_equals_file",
                                           "file_modulus_equals_cert")),
            "token_key_sensitive_not_extractable": (tk.get("CKA_SENSITIVE") is True
                                                    and tk.get("CKA_EXTRACTABLE") is False),
            "key_file_deleted": R["key_file_deleted"],
            "reissue_rc0": run.returncode == 0,
            "reissue_signed_by_token": "HSM token key" in R["reissue"]["out"],
            "verifies_against_chain_openssl": "verify OK" in after["openssl_verify"],
            "verifies_against_intermediate": after["signature_valid_cryptography"],
            "issuer_is_intermediate": after["issuer_is_intermediate"],
            "lists_d2": d2["serial"] in after["serials"],
            "number_above_old": after["crl_number"] > b["crl"]["crl_number"],
            "copy_identical": R["after"]["copy_identical"],
            "broker_refuses_d2": (R["after"]["d2"].get("accepted") is not True
                                  and R["after"]["d2"].get("layer") != "mqtt"),
            "broker_accepts_d1": R["after"]["d1"].get("accepted") is True,
            "mutation_empty_token_fails": mut.returncode != 0,
            "mutation_broker_copy_unchanged": R["mutation_empty_token"]["broker_copy_unchanged"],
        }
        R["pass"] = all(R["checks"].values())
    except Exception as exc:                                 # noqa: BLE001 -- recorded
        R["harness_error"] = f"{type(exc).__name__}: {exc}"
        R["traceback"] = traceback.format_exc()
        R["pass"] = False
    H.OUT.mkdir(parents=True, exist_ok=True)
    (H.OUT / "crl_hsm_proof.json").write_text(json.dumps(R, indent=1, default=str))
    print(json.dumps({"checks": R.get("checks"), "pass": R["pass"],
                      "error": R.get("harness_error")}, indent=1, default=str))
    return 0 if R["pass"] else 3


if __name__ == "__main__":
    sys.exit(main())
