"""R2 Step 4 proof: the CA key is off the host disk and every CA operation goes
through PKCS#11 in the CA container. TIER: SW-MEASURED (SoftHSM is a SOFTWARE
token; nothing here is hardware evidence).

    python -m deployment.ca.ca_proof --out DIR [--expect-key-file absent|present]

Checks (each a real run, no mocks):
  selftest      the gateway CA binds to the token key (signature self-test)
  start         gateway CA-dependent start-up (python -m gateway.startup) succeeds
  key_file      certs/intermediate.key is absent (after the deletion)
  issue+revoke  two throwaway client leaves signed IN the token; one revoked in the ledger
  crl           reissue-crl via PKCS#11: verifies against certs/ca-chain.crt, lists the
                revoked serial, gateway copy == broker copy (sha256, nextUpdate)
  broker        DEFAULT mosquitto.conf + config/mosquitto/certs: revoked leaf REFUSED,
                good leaf ACCEPTED; control: the revoked leaf was accepted BEFORE the reissue
  extract       CKR_ATTRIBUTE_SENSITIVE / CKR_KEY_UNEXTRACTABLE from the token
Mutations (each must FAIL CLOSED, create no CA, change nothing in certs/):
  m_keyfile     start-up pointed back at the key-file path (sim backend + ZT_CA_KEY_PATH)
  m_wrong_pin   wrong HSM_PIN
  m_no_volume   token volume missing (ca.sh pre-check, and compose itself without it)
  m_empty_token a fresh token without the CA key
  m_extractable control for `extract`: an extractable key on a scratch token IS read out
  m_no_session_volume    device-token volume missing -> ca.sh pre-check + compose refuse
  m_session_on_ca_token  device-token label unset (legacy single token) on a SCRATCH CA
                volume: the session key lands on the "CA" token -> session-proof FAILS
Round 4 (E) checks: the CA key reads back CKA_UNWRAP=false, CKA_DECRYPT=false, CKA_SIGN=true,
sensitive + not extractable; session-proof: the CA token's object list is EXACTLY the CA key
while a session key is provisioned on the device token.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import uuid
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

REPO = Path(__file__).resolve().parents[2]
CERTS = REPO / "certs"
BCERTS = REPO / "config" / "mosquitto" / "certs"
CONF = REPO / "config" / "mosquitto" / "mosquitto.conf"
CA_SH = REPO / "deployment" / "ca" / "ca.sh"
BROKER_IMAGE = "eclipse-mosquitto:2.0"


def _bash() -> str:
    sys.path.insert(0, str(REPO / "deployment" / "scripts"))
    import pki_lifecycle
    return pki_lifecycle._bash()


def ca(*args: str, env: dict | None = None, timeout: int = 600) -> dict:
    t0 = time.time()
    p = subprocess.run([_bash(), str(CA_SH), *args], cwd=str(REPO), capture_output=True,
                       text=True, timeout=timeout, env={**os.environ, **(env or {}),
                                                         "PYTHON": sys.executable})
    out = "\n".join(l for l in (p.stdout + p.stderr).splitlines()
                    if not l.lstrip().startswith(("Container ", "Network ")))
    stdout = p.stdout
    for pin in _pins():                  # the CA token's AND the device token's user PIN
        out = out.replace(pin, "<pin>")
        stdout = stdout.replace(pin, "<pin>")
    # stdout is kept on its own: "out" is stdout + stderr cut to its last 6000
    # characters, and the stderr log grows with every revocation in the ledger,
    # so a readiness report printed on stdout falls out of that window
    return {"cmd": ["ca.sh", *args], "rc": p.returncode, "s": round(time.time() - t0, 1),
            "out": out[-6000:], "stdout": stdout[-20000:]}


def _pin() -> str:
    f = REPO / "deployment" / "ca" / "ca.env"
    for line in f.read_text().splitlines() if f.exists() else []:
        if line.startswith("HSM_PIN="):
            return line.split("=", 1)[1].strip()
    return ""


def _pins() -> list[str]:
    env = HERE / "ca.env" if "HERE" in globals() else REPO / "deployment" / "ca" / "ca.env"
    if not env.exists():
        return []
    return [l.split("=", 1)[1].strip() for l in env.read_text().splitlines()
            if l.startswith(("HSM_PIN=", "ZT_SESSION_HSM_PIN=")) and l.split("=", 1)[1].strip()]


def _json_tail(out: str) -> dict | None:
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except ValueError:
                pass
    return None


def certs_snapshot() -> dict:
    return {p.relative_to(CERTS).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(CERTS.rglob("*")) if p.is_file()}


def ca_files_unchanged(before: dict, after: dict) -> dict:
    """A mutation must not touch the CA: no new key/cert files, CA certs unchanged."""
    ca = ("ca.crt", "intermediate.crt", "ca-chain.crt", "crl.pem", "crl-db/index.txt",
          "crl-db/crlnumber")
    new = sorted(set(after) - set(before))
    return {"new_files": new, "ca_files_identical": all(before.get(k) == after.get(k) for k in ca),
            "no_key_file_created": not any(n.endswith(".key") for n in new),
            "ok": not new and all(before.get(k) == after.get(k) for k in ca)}


def leaf(work: Path, name: str) -> dict:
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    (work / f"{name}.key").write_bytes(k.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    csr = (x509.CertificateSigningRequestBuilder().subject_name(x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "US"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ZTIOT"),
        x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "ZeroTrust-IoT"),
        x509.NameAttribute(NameOID.COMMON_NAME, name)])).sign(k, hashes.SHA256()))
    (work / f"{name}.csr").write_bytes(csr.public_bytes(serialization.Encoding.PEM))
    r = ca("sign-csr", "--csr", f"/work/{name}.csr", "--out", f"/work/{name}.crt",
           "--eku", "clientAuth", "--san", f"DNS:{name}.ztiot.local", "--days", "2",
           env={"ZT_CA_WORK_DIR": str(work)})
    r["result"] = _json_tail(r["out"])
    if r["rc"] == 0:
        # present leaf + intermediate: the broker's cafile may hold the root only
        (work / f"{name}.chain.crt").write_bytes((work / f"{name}.crt").read_bytes()
                                                + (CERTS / "intermediate.crt").read_bytes())
    return r


def crl_info(p: Path) -> dict:
    pem = p.read_bytes()
    c = x509.load_pem_x509_crl(pem)
    chain = x509.load_pem_x509_certificates((CERTS / "ca-chain.crt").read_bytes())
    inter = x509.load_pem_x509_certificate((CERTS / "intermediate.crt").read_bytes())
    root = next(x for x in chain if x.issuer == x.subject)
    inter.verify_directly_issued_by(root)                       # the SAME chain
    return {"sha256": hashlib.sha256(pem).hexdigest(),
            "next_update": c.next_update_utc.isoformat(),
            "last_update": c.last_update_utc.isoformat(),
            "issuer": c.issuer.rfc4514_string(),
            "signature_valid_vs_chain_intermediate": c.is_signature_valid(inter.public_key()),
            "intermediate_in_chain_and_issued_by_root": any(x == inter for x in chain),
            "serials": sorted(f"{r.serial_number:X}" for r in c)}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


HOST_COMPOSE = REPO / "docker-compose.yml"


def _dc(*a: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", "-f", str(HOST_COMPOSE), *a],
                          capture_output=True, text=True, timeout=180, cwd=str(REPO))


def host_broker_up() -> dict:
    """THE host default broker: docker-compose.yml `mosquitto`, 127.0.0.1:8883,
    mosquitto.conf + config/mosquitto/certs (what ca.sh reissue-crl SIGHUPs)."""
    was = bool(_dc("ps", "-q", "mosquitto").stdout.strip())
    _dc("up", "-d", "mosquitto")
    for _ in range(60):
        try:
            socket.create_connection(("127.0.0.1", 8883), timeout=1).close()
            break
        except OSError:
            time.sleep(0.5)
    time.sleep(0.5)
    cid = _dc("ps", "-q", "mosquitto").stdout.strip()
    return {"was_running": was, "container": cid, "port": 8883}


def host_broker_log(since: str) -> str:
    return _dc("logs", "--no-color", "--since", since, "mosquitto").stdout[-4000:]


def scratch_broker(certs_dir: Path) -> tuple[str, int]:
    port = _free_port()
    name = f"zt-ca-proof-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:8883",
                    "-v", f"{CONF}:/mosquitto/config/mosquitto.conf:ro",
                    "-v", f"{certs_dir}:/mosquitto/certs:ro", BROKER_IMAGE],
                   check=True, capture_output=True, timeout=120)
    for _ in range(60):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            time.sleep(0.5)
            return name, port
        except OSError:
            time.sleep(0.5)
    return name, port


def broker_down(name: str) -> str:
    logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True).stdout
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    return logs[-3000:]


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(work: Path, name: str, port: int) -> dict:
    """TLS 1.3 + client cert -> MQTT CONNECT -> CONNACK (the default broker)."""
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=str(CERTS / "ca-chain.crt"))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(str(work / f"{name}.chain.crt"), str(work / f"{name}.key"))
    b = name.encode()
    vh = b"\x00\x04MQTT\x04\x02\x00\x3c"
    payload = len(b).to_bytes(2, "big") + b
    pkt = bytes([0x10, len(vh) + len(payload)]) + vh + payload
    raw = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        with ctx.wrap_socket(raw, server_hostname="gateway.ztiot.local") as tls:
            tls.settimeout(5)
            tls.sendall(pkt)
            data = tls.recv(4)
            if len(data) < 4:
                return {"accepted": False, "layer": "tls-or-mqtt", "error": "closed before CONNACK"}
            return {"accepted": data[3] == 0, "layer": "mqtt", "connack_rc": data[3]}
    except ssl.SSLError as exc:
        return {"accepted": False, "layer": "tls", "error": str(exc)}
    except OSError as exc:
        return {"accepted": False, "layer": "socket", "error": f"{type(exc).__name__}: {exc}"}


def app_roundtrip(work: Path, name: str, port: int) -> dict:
    """APPLICATION LAYER: CONNACK 0 + SUBSCRIBE/PUBLISH of a nonce received back."""
    from deployment.r1.probes import mqtt_roundtrip
    return mqtt_roundtrip("127.0.0.1", port, str(CERTS / "ca-chain.crt"),
                          str(work / f"{name}.chain.crt"), str(work / f"{name}.key"),
                          client_id=name, topic=f"ztiot/ca-proof/{name}",
                          server_hostname="gateway.ztiot.local")


def scratch_volume(tag: str) -> str:
    v = f"ztiot-ca-proof-{tag}-{uuid.uuid4().hex[:6]}"
    subprocess.run(["docker", "volume", "create", "--label", "ztiot.purpose=ca-proof-scratch",
                    v], check=True, capture_output=True)
    return v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--expect-key-file", choices=["absent", "present"], default="absent")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = out / "ca_proof_work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    sha = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True,
                         text=True).stdout.strip() or "unknown"
    R: dict = {"tier": "SW-MEASURED (SoftHSM software token in Docker; never hardware)",
               "git_sha": sha, "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "checks": {}, "mutations": {}}
    C, M = R["checks"], R["mutations"]
    snap0 = certs_snapshot()

    r = ca("selftest"); r["result"] = _json_tail(r["out"]); R["selftest"] = r
    C["selftest_pkcs11"] = r["rc"] == 0 and (r["result"] or {}).get("hsm_backend") == "native-pkcs11"
    r = ca("start"); R["start"] = r
    C["gateway_ca_startup_ok"] = r["rc"] == 0 and '"ca_signing": "hsm"' in r["stdout"]
    key_file = (CERTS / "intermediate.key").exists()
    R["key_file_present"] = key_file
    C["key_file_" + a.expect_key_file] = key_file == (a.expect_key_file == "present")

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    good, bad = f"ca-proof-good-{stamp}", f"ca-proof-revoked-{stamp}"
    R["issue_good"], R["issue_revoked"] = leaf(work, good), leaf(work, bad)
    C["leaves_issued_in_token"] = R["issue_good"]["rc"] == 0 and R["issue_revoked"]["rc"] == 0
    bad_serial = (R["issue_revoked"].get("result") or {}).get("serial")

    hb = host_broker_up()
    R["host_broker"] = hb
    t0 = _now()                       # control: BEFORE the reissue the revoked leaf is in no CRL
    R["broker_before"] = {"good": connect(work, good, 8883), "revoked": connect(work, bad, 8883),
                          "app_revoked": app_roundtrip(work, bad, 8883)}
    R["broker_before"]["log"] = host_broker_log(t0)

    r = ca("revoke", "--cert", f"/work/{bad}.crt", env={"ZT_CA_WORK_DIR": str(work)})
    r["result"] = _json_tail(r["out"]); R["revoke"] = r
    r = ca("reissue-crl"); R["reissue_crl"] = r       # stages both copies, SIGHUPs the host broker
    C["reissue_crl_rc0_openssl_verified"] = r["rc"] == 0 and "verify OK" in r["out"]
    gw, br = crl_info(CERTS / "crl.pem"), crl_info(BCERTS / "crl.pem")
    R["crl"] = {"gateway_copy": gw, "broker_copy": br}
    C["crl_verifies_against_same_chain"] = (gw["signature_valid_vs_chain_intermediate"]
                                            and gw["intermediate_in_chain_and_issued_by_root"])
    C["crl_lists_revoked_serial"] = bad_serial is not None and bad_serial in gw["serials"]
    C["crl_copies_identical"] = (gw["sha256"] == br["sha256"]
                                 and gw["next_update"] == br["next_update"])
    time.sleep(1.0)
    t1 = _now()
    same = _dc("ps", "-q", "mosquitto").stdout.strip() == hb["container"]
    R["broker_after"] = {"good": connect(work, good, 8883), "revoked": connect(work, bad, 8883),
                         "same_broker_container_no_restart": same}
    R["broker_after"]["app_good"] = app_roundtrip(work, good, 8883)
    R["broker_after"]["app_revoked"] = app_roundtrip(work, bad, 8883)
    R["broker_after"]["log"] = log = host_broker_log(t1)
    # mosquitto logs only "certificate verify failed" (0A000086); the X.509 REASON
    # is the TLS alert the broker SENDS: certificate_revoked (44) for a CRL hit,
    # unknown_ca (48) for a foreign hierarchy (see m_june_ca_accept_good).
    reason = [l for l in log.splitlines() if "certificate verify failed" in l
              or "revoked" in l.lower() or "unknown ca" in l.lower()]
    R["broker_after"]["reason_lines"] = reason
    C["control_revoked_accepted_before_crl"] = R["broker_before"]["revoked"]["accepted"] is True
    C["control_good_accepted_before_crl"] = R["broker_before"]["good"]["accepted"] is True
    C["broker_accepts_good"] = R["broker_after"]["good"]["accepted"] is True
    C["broker_refuses_revoked"] = R["broker_after"]["revoked"]["accepted"] is False
    # application layer, same broker, same run: the good device completes CONNACK 0 +
    # a publish/subscribe round trip; the revoked one never sees a CONNACK
    # the "refused before CONNACK" check CAN fail: before the CRL lists it, the same
    # leaf completes the whole application round trip on the same broker
    C["control_revoked_app_roundtrip_before_crl"] = R["broker_before"]["app_revoked"].get("roundtrip") is True
    C["app_accept_good_roundtrip"] = R["broker_after"]["app_good"].get("roundtrip") is True
    C["app_revoked_refused_before_connack"] = (
        R["broker_after"]["app_revoked"].get("connack_seen") is False
        and R["broker_after"]["app_revoked"].get("roundtrip") is False)
    C["broker_refusal_reason_is_crl"] = (
        "CERTIFICATE_REVOKED" in str(R["broker_after"]["revoked"].get("error", ""))
        and any("certificate verify failed" in l for l in reason)
        and not any("unknown ca" in l.lower() for l in reason))
    if not hb["was_running"]:
        _dc("stop", "mosquitto")
        R["host_broker"]["stopped_again"] = True

    # mutation for the accept-good check: the JUNE ca.crt staged in a SCRATCH copy
    june = BCERTS / "ca.crt.20261013.bak"
    if june.exists():
        scr = out / "june_ca_scratch"
        shutil.rmtree(scr, ignore_errors=True)
        scr.mkdir()
        for f in ("server.crt", "server.key", "crl.pem"):
            shutil.copy(BCERTS / f, scr / f)
        shutil.copy(june, scr / "ca.crt")
        name, port = scratch_broker(scr)
        g = connect(work, good, port)
        ga = app_roundtrip(work, good, port)
        M["m_june_ca_accept_good"] = {"good": g, "good_app": ga, "log": broker_down(name)[-1500:],
                                      "check_detects_it": g["accepted"] is False
                                      and ga.get("roundtrip") is False
                                      and ga.get("connack_seen") is False}
        shutil.rmtree(scr, ignore_errors=True)
    else:
        M["m_june_ca_accept_good"] = {"skipped": "no June ca.crt backup", "check_detects_it": False}

    r = ca("extract"); r["result"] = _json_tail("".join(r["out"].split("\n")) if False else "")
    try:
        r["result"] = json.loads(r["out"][r["out"].index("{"):])
    except ValueError:
        r["result"] = None
    R["extract"] = r
    C["extraction_refused"] = r["rc"] == 0 and (r["result"] or {}).get("all_refused") is True

    r = ca("key-attrs")
    try:
        r["result"] = json.loads(r["stdout"][r["stdout"].index(chr(123) + chr(10)):])
    except ValueError:
        r["result"] = None
    R["key_attrs"] = r
    ka = ((r["result"] or {}).get("before")) or {}
    C["ca_key_unwrap_false_decrypt_false"] = (ka.get("CKA_UNWRAP") is False
                                              and ka.get("CKA_DECRYPT") is False
                                              and ka.get("CKA_SIGN") is True
                                              and ka.get("CKA_SENSITIVE") is True
                                              and ka.get("CKA_EXTRACTABLE") is False)
    r = ca("session-proof")
    try:
        r["result"] = json.loads(r["stdout"][r["stdout"].index(chr(123) + chr(10)):])
    except ValueError:
        r["result"] = None
    R["session_proof"] = r
    C["ca_token_holds_only_the_ca_key_device_keys_elsewhere"] = (
        r["rc"] == 0 and (r["result"] or {}).get("pass") is True)

    # ------------------------------------------------------------- mutations
    snap1 = certs_snapshot()
    r = ca("start", env={"ZT_CA_RUN_ENV": "ZT_HSM_BACKEND=sim ZT_CA_KEY_PATH=/certs/intermediate.key"})
    r["certs"] = ca_files_unchanged(snap1, certs_snapshot())
    M["m_keyfile"] = {**r, "fails_closed": r["rc"] != 0 and "CAConfigError" in r["out"]
                      and "holds no key" in r["out"] and r["certs"]["ok"]}
    r = ca("start", env={"ZT_CA_RUN_ENV": "HSM_PIN=0000-wrong-pin"})
    r["certs"] = ca_files_unchanged(snap1, certs_snapshot())
    M["m_wrong_pin"] = {**r, "fails_closed": r["rc"] != 0 and r["certs"]["ok"]
                        and "PIN_INCORRECT" in r["out"]}
    missing = f"ztiot-ca-token-missing-{uuid.uuid4().hex[:6]}"
    r1 = ca("start", env={"ZT_CA_TOKEN_VOLUME": missing})
    r2 = ca("start", env={"ZT_CA_TOKEN_VOLUME": missing, "ZT_CA_SKIP_PRECHECK": "1"})
    vol_created = subprocess.run(["docker", "volume", "inspect", missing],
                                 capture_output=True).returncode == 0
    M["m_no_volume"] = {"precheck": r1, "compose_only": r2, "volume_created": vol_created,
                        "certs": ca_files_unchanged(snap1, certs_snapshot()),
                        "fails_closed": r1["rc"] == 4 and r2["rc"] != 0 and not vol_created}
    M["m_no_volume"]["fails_closed"] &= M["m_no_volume"]["certs"]["ok"]
    smiss = f"ztiot-session-token-missing-{uuid.uuid4().hex[:6]}"
    s1 = ca("start", env={"ZT_SESSION_TOKEN_VOLUME": smiss})
    s2 = ca("start", env={"ZT_SESSION_TOKEN_VOLUME": smiss, "ZT_CA_SKIP_PRECHECK": "1"})
    s_created = subprocess.run(["docker", "volume", "inspect", smiss],
                               capture_output=True).returncode == 0
    M["m_no_session_volume"] = {"precheck": s1, "compose_only": s2, "volume_created": s_created,
                                "fails_closed": s1["rc"] == 4 and s2["rc"] != 0 and not s_created}
    v = scratch_volume("empty")
    try:
        env = {"ZT_CA_TOKEN_VOLUME": v}
        init = ca("init-token", env={**env, "ZT_CA_SO_PIN": uuid.uuid4().hex})
        r = ca("start", env=env)
        r["certs"] = ca_files_unchanged(snap1, certs_snapshot())
        crl = ca("reissue-crl", env=env)
        crl["certs"] = ca_files_unchanged(snap1, certs_snapshot())
        M["m_empty_token"] = {"init": init, "start": r, "reissue_crl": crl,
                              "fails_closed": init["rc"] == 0 and r["rc"] != 0
                              and "holds no key" in r["out"] and r["certs"]["ok"]
                              and crl["rc"] != 0 and crl["certs"]["ok"]}
        mk = ca("mut-extractable", env={**env, "ZT_CA_RUN_ENV": "ZT_CA_MUTATION=1"})
        ex = ca("extract", env={**env, "ZT_CA_RUN_ENV": "ZT_EXTRACT_LABEL=mut-extractable"})
        try:
            exr = json.loads(ex["out"][ex["out"].index("{"):])
        except ValueError:
            exr = None
        sp = ca("session-proof", env={**env, "ZT_CA_RUN_ENV": "ZT_SESSION_HSM_TOKEN_LABEL="})
        try:
            spr = json.loads(sp["stdout"][sp["stdout"].index(chr(123) + chr(10)):])
        except ValueError:
            spr = None
        M["m_session_on_ca_token"] = {"run": {**sp, "result": spr},
                                      "check_detects_it": sp["rc"] != 0 and spr is not None
                                      and spr["checks"]["session_key_not_on_ca_token"] is False}
        M["m_extractable"] = {"make": mk, "extract": {**ex, "result": exr},
                              "check_detects_it": mk["rc"] == 0 and ex["rc"] != 0
                              and exr is not None and exr.get("all_refused") is False}
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", v], capture_output=True)

    R["certs_snapshot_start"] = snap0
    R["mutations_pass"] = all(m.get("fails_closed", m.get("check_detects_it")) for m in M.values())
    R["checks_pass"] = all(C.values())
    R["pass"] = R["checks_pass"] and R["mutations_pass"]
    pin = _pin()
    blob = json.dumps(R, indent=1, default=str)
    if pin and pin in blob:
        raise SystemExit("ca_proof: the PIN leaked into the result; refusing to write it")
    (out / "ca_proof.json").write_text(blob)
    print(json.dumps({"checks": C, "mutations": {k: m.get("fails_closed", m.get("check_detects_it"))
                                                 for k, m in M.items()}, "pass": R["pass"]},
                     indent=1))
    return 0 if R["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
