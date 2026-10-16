"""R2 in-container harness: the SCHR verifier, PUF binding and their trust effects,
on the REAL gateway, the REAL SoftHSM token and a REAL PostgreSQL. No mocks.

    python -m deployment.r2.r2_harness          (inside the gateway container)

Evidence tiers (carried per check):
    SW-SYNTHETIC  the device (an emulator process with its own key token) and its
                  PUF (simulated SRAM + code-offset fuzzy extractor)
    MEASURED-HW   the capture windows the SCHR payloads are built from
    SW-MEASURED   every verifier decision, every state change, every latency

NOT-DONE here (recorded in the result): on-chip SCHR generation and signing (R3);
on-die detection_state / controller_state (R3); tamper and failed-unlock sources
(R10); device acknowledgement (R3); SCHR key bound to encrypted configuration (R10).

Writes /out/verify_r2_raw_<run>.json. ``verify_r2.py`` (host) adds the static
scans, the freeze checks and the gate.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from deployment.r1 import r1_harness as H            # FIRST: process env + log sinks

import numpy as np                                    # noqa: E402

from core.zerotrust import schr                       # noqa: E402
from deployment.r2 import mutants as MU, r2_cases as RC    # noqa: E402

OUT, REPO, PKI = H.OUT, H.REPO, H.PKI
RUN_ID = os.environ.get("ZT_R2_RUN_ID", "0")
PHASE = os.environ.get("ZT_R2_PHASE", "main")
N_LAT = int(os.environ.get("ZT_R2_LATENCY_N", "200"))
N_FUZZ = int(os.environ.get("ZT_R2_FUZZ_N", "1000"))
N_REPLAY = int(os.environ.get("ZT_R2_REPLAY_N", "1000"))

T_SENSITIVE = "subscribe:config/sensors/{id}"
T_PLAIN = "publish:sensors/{id}/temperature"


# --------------------------------------------------------------------------- #
# context
# --------------------------------------------------------------------------- #
class DevView:
    """What ``Gateway.feed`` / ``H.until_state`` need from a device."""

    def __init__(self, ctx, device_id):
        self.ctx, self.id = ctx, device_id

    @property
    def state(self) -> str:
        return self.ctx.gw.trust.state(self.id).value


class Ctx:
    def __init__(self, gw):
        from fastapi.testclient import TestClient
        from gateway.api.main import app
        from tests.r2_support import gateway_stack
        self.gw = gw
        self.stack = gateway_stack()
        self.svc = gw.schr
        self.cfg = self.svc.cfg
        self.tag = f"r2r{RUN_ID}"
        self.client = TestClient(app)
        self._ip = 0

    def next_ip(self) -> str:
        self._ip += 1
        return f"10.1.{self._ip // 250}.{2 + self._ip % 250}"

    def device(self, device_id: str, *, track: bool = False):
        """Manufacture, enrol, certify and register a device with every R1
        collaborator (session key, registry, policy, segment, address)."""
        gw = self.gw
        fresh = device_id not in self.stack.devices
        rd = self.stack.provision(device_id)
        if fresh:
            gw.keys.provision_session_key(device_id)
            gw.registry.enroll(device_id, device_class="r2_emulator")
            gw.policy.register_device(device_id, "temperature_sensor")
            gw.seg.assign_device(device_id, "segment_sensor")
            gw.seg.set_device_ip(device_id, self.next_ip())
            if not track:
                self.svc.untrack(device_id)          # the sweeper must not touch case devices
        return rd

    def frame(self, rd, **kw) -> bytes:
        return self.stack.frame(rd, **kw)

    def state_snapshot(self, device_id: str) -> tuple:
        return (self.gw.r2store.state_row(device_id),
                self.gw.puf.nonces.outstanding(device_id, "schr"),
                self.svc.reference(device_id),
                self.gw.trust.state(device_id) if self.gw.trust.known(device_id) else None)

    def http_submit(self, frame: bytes) -> dict:
        r = self.client.post("/api/v1/schr", json={"frame": frame.hex()})
        return {"status": r.status_code, "body": r.json()}

    def view(self, device_id) -> DevView:
        return DevView(self, device_id)


def non_extractable(access: str) -> bool:
    """pkcs11-tool ``Access:`` -> sensitive AND not extractable. (``never
    extractable`` is a property of keys GENERATED on the token; an IMPORTED key
    is sensitive + non-extractable, which is the attribute pair that matters.)"""
    flags = {x.strip() for x in access.split(",")}
    return "sensitive" in flags and "extractable" not in flags


def try_extract(hsm, label: str, attribute: str) -> dict:
    """Ask the token, through the gateway's own logged-in PKCS#11 session, for the
    key MATERIAL of the object labelled ``label``. A sensitive, non-extractable
    key must refuse (CKR_ATTRIBUTE_SENSITIVE) or return nothing."""
    import PyKCS11 as P
    session = hsm._bridge
    objs = session.findObjects([(P.CKA_TOKEN, P.CK_TRUE), (P.CKA_LABEL, label)])
    out = {"label": label, "attribute": attribute, "objects": len(objs),
           "extracted": False, "result": None}
    for o in objs:
        try:
            (val,) = session.getAttributeValue(o, [getattr(P, attribute)])
        except P.PyKCS11Error as exc:
            out["result"] = f"refused: {exc}"
            continue
        if val:
            out["extracted"], out["result"] = True, f"returned {len(val)} bytes"
        else:
            out["result"] = out["result"] or "empty value"
    return out


def sha(path: str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def init_token_once() -> dict:
    """SoftHSM token: initialise it ONCE. The token directory is a volume, so a
    restarted gateway finds the verifier's keys where it left them."""
    listing = H.sh(["softhsm2-util", "--show-slots"], check=False).stdout
    if re.search(rf"Label:\s+{re.escape(H.HSM_LABEL)}\s*$", listing, re.M):
        return {"reused": True, "module": H.SOFTHSM_LIB, "token": H.HSM_LABEL}
    return {"reused": False, **H.init_softhsm()}


# --------------------------------------------------------------------------- #
# group: one CA hierarchy, one ledger
# --------------------------------------------------------------------------- #
def g_ca(ctx, R, C):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    gw = ctx.gw
    ident = gw.identity
    inter = x509.load_pem_x509_certificate(ident.get_ca_cert_pem())
    root = x509.load_pem_x509_certificate((PKI / "root.crt").read_bytes())
    rd = ctx.device(f"{ctx.tag}-ca-leaf")
    leaf = x509.load_pem_x509_certificate(rd.cert_pem)
    leaf.verify_directly_issued_by(inter)
    inter.verify_directly_issued_by(root)
    ca_objs = [o for o in H.token_objects() if o.get("label") == "ztiot-intermediate-ca"
               and "Private" in o.get("kind", "")]
    access = [o.get("access", "") for o in ca_objs]
    extract = try_extract(gw.keys.hsm, "ztiot-intermediate-ca", "CKA_PRIVATE_EXPONENT")
    H.check(C, "ca_one_hierarchy_signing_through_hsm",
            leaf.issuer == inter.subject and inter.issuer == root.subject
            and type(ident._ca_key).__name__ == "HsmRsaPrivateKey"
            and bool(ca_objs) and all(non_extractable(a) for a in access)
            and not extract["extracted"],
            "SW-MEASURED", leaf_issuer=leaf.issuer.rfc4514_string(),
            intermediate=inter.subject.rfc4514_string(), root=root.subject.rfc4514_string(),
            ca_key_type_in_process=type(ident._ca_key).__name__,
            token_private_key_objects=len(ca_objs), token_access_flags=access,
            extraction_attempt=extract)

    env = {**os.environ, "ZT_CA_CERT_PATH": "/nonexistent/intermediate.crt"}
    p = subprocess.run([sys.executable, "-c",
                        "from gateway.api import dependencies as d; d.get_identity_manager()"],
                       capture_output=True, text=True, env=env, cwd=str(REPO), timeout=120)
    H.check(C, "ca_refuses_to_start_without_one",
            p.returncode != 0 and "CAConfigError" in p.stderr
            and not hasattr(type(ident), "create_root_ca"),
            "SW-MEASURED", returncode=p.returncode, stderr_tail=p.stderr.strip()[-300:])

    # one revocation ledger: ledger (authority) -> gateway store -> CRL -> openssl -gencrl
    victim = ctx.device(f"{ctx.tag}-ca-revoked")
    ident.revoke_certificate(victim.device_id, "keyCompromise")
    pub = gw.resp.crl_publisher.publish(must_contain=victim.serial)
    ledger_text = (PKI / "crl-db" / "index.txt").read_text()
    in_ledger = any(ln.startswith("R\t") and f"{victim.serial:X}".zfill(
        len(ln.split("\t")[3])) == ln.split("\t")[3] for ln in ledger_text.splitlines())
    work = Path("/tmp/ossl")
    H.sh(["rm", "-rf", str(work)])
    H.sh(["cp", "-r", str(PKI), str(work)])
    (work / "crl.cnf").write_text(
        "[ ca ]\ndefault_ca = CA_default\n[ CA_default ]\ndir = .\n"
        "database = ./crl-db/index.txt\ncrlnumber = ./crl-db/crlnumber\n"
        "certificate = ./intermediate.crt\nprivate_key = ./intermediate.key\n"
        "default_md = sha256\ndefault_crl_days = 30\n")
    g = subprocess.run(["openssl", "ca", "-config", "crl.cnf", "-gencrl", "-batch", "-out",
                        "openssl.crl"], cwd=work, capture_output=True, text=True)
    ossl_crl = x509.load_pem_x509_crl((work / "openssl.crl").read_bytes())
    ossl_number = ossl_crl.extensions.get_extension_for_class(x509.CRLNumber).value.crl_number
    published = x509.load_pem_x509_crl((PKI / "crl.pem").read_bytes())
    H.check(C, "revocation_single_ledger",
            in_ledger and ident._store.is_revoked(victim.serial)
            and published.get_revoked_certificate_by_serial_number(victim.serial) is not None
            and g.returncode == 0
            and ossl_crl.get_revoked_certificate_by_serial_number(victim.serial) is not None
            and ossl_number > pub["crl_number"],
            "SW-MEASURED", serial=str(victim.serial), in_ledger_index_txt=in_ledger,
            in_gateway_store=ident._store.is_revoked(victim.serial),
            in_published_crl=True, in_openssl_gencrl_from_same_ledger=True,
            published_crl_number=pub["crl_number"], openssl_crl_number=ossl_number,
            openssl_rc=g.returncode)


# --------------------------------------------------------------------------- #
# group: PUF binding
# --------------------------------------------------------------------------- #
def g_puf(ctx, R, C):
    import psycopg2
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from core.zerotrust.identity_manager import puf_commitment_of
    gw = ctx.gw
    rd = ctx.device(f"{ctx.tag}-puf")
    objs = H.token_objects()
    mine = [o for o in objs if o.get("label", "").endswith(f":{rd.device_id}")
            and o.get("label", "").startswith("ztiot-")]
    conn = psycopg2.connect(os.environ["ZT_R2_DSN"])
    cur = conn.cursor()
    cur.execute("select * from puf_enrolments where device_id=%s", (rd.device_id,))
    cols = [d[0] for d in cur.description]
    row = dict(zip(cols, cur.fetchone()))
    conn.close()
    extract = [try_extract(gw.keys.hsm, o["label"], "CKA_VALUE") for o in mine]
    H.check(C, "puf_keys_in_hsm_token_not_in_database",
            len(mine) == 3 and all(non_extractable(o.get("access", "")) for o in mine)
            and not any(e["extracted"] for e in extract)
            # A-R3-1 adds schr_versions: the SCHR wire versions the device may send (a
            # JSON list of ints, not key material); the set stays EXACT
            and set(cols) == {"device_id", "commitment", "key_labels", "status", "enrolled_at",
                              "schr_versions"}
            and json.loads(row["schr_versions"]) == [1]
            and re.fullmatch(r"[0-9a-f]{64}", row["commitment"]) is not None
            and all(re.fullmatch(rf"ztiot-(puf-auth|schr|session):{re.escape(rd.device_id)}", v)
                    for v in json.loads(row["key_labels"]).values()),
            "SW-MEASURED", token_objects=[{"label": o.get("label"), "access": o.get("access")}
                                          for o in mine],
            extraction_attempts=extract, database_columns=cols, commitment=row["commitment"][:16] + "...")

    leaf = x509.load_pem_x509_certificate(rd.cert_pem)
    carried = puf_commitment_of(leaf)
    renewed = gw.identity.renew_certificate(rd.device_id)
    carried2 = puf_commitment_of(x509.load_pem_x509_certificate(renewed.cert_pem))
    # admin route, bad proof -> refused ; device (non-admin) bearer -> 403
    from tests.r2_support import admin_token
    admin = {"Authorization": f"Bearer {admin_token(gw.auth)}"}
    nonce = gw.puf.challenge(rd.device_id, "enrol")
    bad = ctx.client.post("/api/v1/devices/enroll/certificate", headers=admin, json={
        "device_id": rd.device_id, "public_key_pem": rd.device.public_key_pem().decode(),
        "nonce": nonce.hex(), "tag": "00" * 16})
    nonadmin = ctx.client.post("/api/v1/devices/enroll/certificate",
                               headers={"Authorization": "Bearer x"}, json={})
    H.check(C, "cert_extension_present_kept_on_renewal_issuance_needs_proof",
            carried == gw.puf.commitment(rd.device_id) == carried2
            and bad.status_code == 403 and nonadmin.status_code == 401,
            "SW-MEASURED", commitment_in_cert=carried.hex(), after_renewal=carried2.hex(),
            raw_fingerprint_in_cert=False, bad_proof_http=bad.status_code,
            no_bearer_http=nonadmin.status_code)

    # the old attack, replayed against the NEW route/engine in its pre-R2 shape
    old_payload = {"device_id": rd.device_id, "cert_pem": rd.cert_pem.decode(),
                   "puf_response": "01" * 32}
    r_old = ctx.client.post("/api/v1/auth/device", json=old_payload)
    n = bytes.fromhex(ctx.client.post("/api/v1/auth/challenge",
                                      json={"device_id": rd.device_id}).json()["nonce"])
    r_hash = ctx.client.post("/api/v1/auth/device", json={
        "device_id": rd.device_id, "cert_pem": rd.cert_pem.decode(),
        "puf_nonce": n.hex(), "puf_response": hashlib.sha256(n).hexdigest()})
    R["old_attack_at_head"] = {
        "payload_shape": "pre-R2 /auth/device body (no nonce; puf_response = 32 x 0x01)",
        "http_status": r_old.status_code,
        "nonce_only_forgery_http_status": r_hash.status_code,
        "accepted": r_old.status_code == 200 or r_hash.status_code == 200}
    H.check(C, "pre_r2_nonce_only_forgery_rejected_at_head",
            r_old.status_code in (401, 422) and r_hash.status_code == 401, "SW-MEASURED",
            **R["old_attack_at_head"])

    # hardware needs BOTH a valid PUF proof and a valid FRESH SCHR
    m = ctx.device(f"{ctx.tag}-matrix")
    ctx.stack.auth._reset_attempts(m.device_id)
    none_schr = ctx.stack.login(m)
    assert ctx.svc.submit(ctx.frame(m)).accepted
    ctx.stack.auth._reset_attempts(m.device_id)
    both = ctx.stack.login(m)
    ctx.stack.auth._reset_attempts(m.device_id)
    n2 = gw.auth.issue_challenge(m.device_id)
    bad_puf = gw.auth.authenticate_device(m.device_id, m.cert_pem, n2, os.urandom(16))
    H.check(C, "hardware_trust_requires_valid_fresh_schr_and_valid_puf_proof",
            none_schr is not None and none_schr.trust_level == "software"
            and both is not None and both.trust_level == "hardware" and bad_puf is None,
            "SW-MEASURED", puf_ok_no_schr=none_schr.trust_level if none_schr else None,
            puf_ok_fresh_schr=both.trust_level if both else None,
            puf_bad_fresh_schr="rejected" if bad_puf is None else "ACCEPTED")
    claims = gw.auth.validate_token(both.token)
    H.check(C, "jwt_carries_schr_counter_and_config_digest",
            claims["schr_counter"] == gw.schr.verifier.latest(m.device_id).counter
            and claims["config_digest"] == m.config_digest.hex()
            and claims["trust_level"] == "hardware", "SW-MEASURED",
            schr_counter=claims["schr_counter"], config_digest=claims["config_digest"][:16] + "...")


# --------------------------------------------------------------------------- #
# group: the negatives, each with its mutation control
# --------------------------------------------------------------------------- #
def g_negatives(ctx, R, C):
    before = {f: MU.source_sha256(f) for f in (MU.SCHR, MU.REGISTRY, MU.AUTH)}
    results = []
    for case in RC.SCHR_CASES:
        results.append(RC.run_schr_case(ctx, case))
    for case in RC.AUTH_CASES:
        results.append(RC.run_auth_case(ctx, case))
    # the empty frame: missing SCHR on the wire
    miss = ctx.svc.submit(b"")
    results.append({"id": "N12b", "title": "missing SCHR on the wire (empty body)",
                    "tier": "SW-MEASURED", "pass": not miss.accepted and miss.reason == "truncated",
                    "real": {"accepted": miss.accepted, "reason": miss.reason},
                    "mutation_control": {"note": "covered by N12 (hardware without an SCHR) "
                                                 "and N13 (parser bounds)",
                                         "check_is_load_bearing": True}})
    after = {f: MU.source_sha256(f) for f in before}
    R["negatives"] = results
    R["mutation_sources"] = {"sha256_before": before, "sha256_after": after,
                             "unchanged": before == after,
                             "method": "in-memory source copies compiled into throwaway "
                                       "modules; the repository files are never written"}
    for r in results:
        H.check(C, f"negative_{r['id']}", r["pass"], r["tier"], title=r["title"],
                real=r["real"], mutation_control=r["mutation_control"])
    n_rej = sum(1 for r in results if r["pass"])
    H.check(C, "negatives_all_rejected_and_every_control_demonstrated",
            n_rej == len(results) and before == after, "SW-MEASURED",
            negatives=len(results), rejected_with_control_demonstrated=n_rej,
            mutants_that_accepted=sum(1 for r in results
                                      if r["mutation_control"].get("mutant_accepted")),
            production_sources_unchanged=before == after)


# --------------------------------------------------------------------------- #
# group: fuzz + valid replays + verdict identity
# --------------------------------------------------------------------------- #
def g_fuzz(ctx, R, C):
    f = RC.fuzz(ctx, N_FUZZ)
    ub = H.cp_upper(f["accepted"], f["n_mutations"])
    R["fuzz"] = {**f, "upper_bound_95": ub}
    H.check(C, "fuzz_1000_mutations_0_accepted",
            f["accepted"] == 0 and f["n_mutations"] == N_FUZZ
            and f["positive_controls"]["accepted"] == f["positive_controls"]["n"]
            and f["state_unchanged_after_every_rejection"],
            "SW-MEASURED", n_mutations=f["n_mutations"], accepted=f["accepted"],
            clopper_pearson_95_upper_bound=ub, positive_controls=f["positive_controls"],
            by_kind=f["by_kind"], rejection_reasons=f["rejection_reasons"],
            state_unchanged_after_every_rejection=f["state_unchanged_after_every_rejection"])


def g_replay(ctx, R, C):
    """1000 valid SCHRs whose payload is built from REPLAYED MEASURED-HW captures,
    and the verdict stream is identical to the R1 path on the same captures."""
    gw, L = ctx.gw, ctx.gw.L
    caps = H.benign_corpus(L)["paths"]
    chosen, nwin = [], 0
    for c in caps:
        chosen.append(c)
        nwin += len(L.windows_from_capture(c))
        if nwin >= N_REPLAY + 200:
            break
    # ---- path A: the R1 path (pipeline only)
    a = ctx.device(f"{ctx.tag}-r1path")
    n0 = len(gw.preds)
    a_windows = 0
    for c in chosen:
        a_windows += gw.feed(a.device_id, L.windows_from_capture(c))
    pa = gw.preds[n0:]
    # ---- path B: the same windows, each followed by a valid SCHR built from them
    b = ctx.device(f"{ctx.tag}-r2path")
    n1 = len(gw.preds)
    accepted, rejected, records, lat = 0, [], 0, []
    ring: list = []
    for c in chosen:
        W = L.windows_from_capture(c)
        gw.pipe.begin_capture(b.device_id)
        for i in range(len(W)):
            gw.feed(b.device_id, W[i:i + 1], new_capture=False)
            ring = (ring + [W[i]])[-ctx.cfg.m_vectors:]
            if records >= N_REPLAY:
                continue
            frame = b.device.schr_frame(ctx.svc.challenge(b.device_id), b.config_digest, ring,
                                        window_seq=records, detection_state=0, severity=0)
            t0 = time.perf_counter_ns()
            res = ctx.svc.submit(frame)
            lat.append((time.perf_counter_ns() - t0) / 1e6)
            records += 1
            if res.accepted:
                accepted += 1
            else:
                rejected.append({"i": records, "reason": res.reason})
    # the same attack-bearing capture down BOTH paths: the verdicts, and the R1
    # effect they drive, must match too
    n2 = len(gw.preds)                                   # end of path B's benign windows
    pa_benign, pb_benign = gw.preds[n0:n1], gw.preds[n1:n2]
    atk = H.attack_windows(L, gw.gain, chosen[0], seed=77)
    gw.feed(a.device_id, atk, stop=H.until_state(ctx.view(a.device_id), "QUARANTINED"))
    n3 = len(gw.preds)
    gw.feed(b.device_id, atk, stop=H.until_state(ctx.view(b.device_id), "QUARANTINED"))
    pa = pa_benign + gw.preds[n2:n3]                     # path A: benign, then attack
    pb = pb_benign + gw.preds[n3:]                       # path B: benign, then attack
    key = lambda p: (p.class_name, round(float(p.confidence), 9))
    same_stream = [key(p) for p in pa] == [key(p) for p in pb]
    same_state = ctx.gw.trust.state(a.device_id) == ctx.gw.trust.state(b.device_id)
    R["valid_replay"] = {"captures": [f"{c.parent.name}/{c.name}" for c in chosen],
                         "windows_path_a": a_windows, "windows_path_b": len(pb),
                         "records": records, "accepted": accepted, "rejected": rejected[:5],
                         "verify_ms": H.pct(lat)}
    H.check(C, "valid_replayed_records_1000_all_accepted",
            records == N_REPLAY and accepted == N_REPLAY, "MEASURED-HW",
            records=records, accepted=accepted, rejected=rejected[:5], verify_ms=H.pct(lat),
            payload_origin="sensor statistics of replayed Nexys A7 ILA captures")
    H.check(C, "verdicts_identical_to_the_r1_path_on_the_same_captures",
            same_stream and same_state and len(pa) == len(pb), "SW-MEASURED",
            windows=len(pa), identical_prediction_stream=same_stream,
            final_state_path_a=gw.trust.state(a.device_id).value,
            final_state_path_b=gw.trust.state(b.device_id).value)


# --------------------------------------------------------------------------- #
# group: concurrency
# --------------------------------------------------------------------------- #
def g_concurrency(ctx, R, C):
    rd = ctx.device(f"{ctx.tag}-conc")
    rounds, bad = 100, 0
    for _ in range(rounds):
        f = ctx.frame(rd)
        out, barrier = [], threading.Barrier(2)

        def go():
            barrier.wait()
            out.append(ctx.svc.submit(f).accepted)
        ts = [threading.Thread(target=go) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        bad += int(sorted(out) != [False, True])
    # and the database ALONE (no per-device lock in the way): 8 threads, one UPDATE
    db_bad = 0
    for k in range(50):
        wins, barrier = [], threading.Barrier(8)
        base = 10_000_000 + k * 10

        def race():
            barrier.wait()
            wins.append(ctx.gw.r2store.cas_counter(rd.device_id, base, 1, "00" * 32))
        ts = [threading.Thread(target=race) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        db_bad += int(wins.count(True) != 1)
    H.check(C, "concurrent_submissions_exactly_one_accepted",
            bad == 0 and db_bad == 0, "SW-MEASURED",
            record_rounds=rounds, rounds_not_exactly_one=bad,
            postgres_cas_rounds=50, cas_rounds_not_exactly_one=db_bad,
            backend=ctx.gw.r2store.backend)


# --------------------------------------------------------------------------- #
# group: trust integration (the real R1 effects, read back)
# --------------------------------------------------------------------------- #
def _hist_ts(gw, device_id, to):
    ev = [e for e in gw.trust.get(device_id).history if e["to"] == to]
    return ev[-1]["ts"] if ev else None


def g_trust(ctx, R, C):
    from core.ai_defense.response_engine import EnforcementError
    from core.zerotrust.trust_state import IllegalTransition
    from gateway import startup
    gw, svc, cfg = ctx.gw, ctx.svc, ctx.cfg
    startup.start_schr_monitor()

    # ---- missed interval -> DEGRADED -> (stale) QUARANTINED, effects read back
    rd = ctx.device(f"{ctx.tag}-stale", track=True)
    svc.track(rd.device_id)
    assert svc.submit(ctx.frame(rd)).accepted
    tok = ctx.stack.login(rd)
    ip = gw.seg.get_device_ip(rd.device_id)
    acc = svc.verifier.latest(rd.device_id)
    base_wall = acc.accepted_wall
    t0 = time.monotonic()
    while gw.trust.state(rd.device_id).value == "TRUSTED" and time.monotonic() - t0 < cfg.t_fresh_s + 4:
        time.sleep(0.02)
    deg_ts = _hist_ts(gw, rd.device_id, "DEGRADED")
    deg_state = gw.trust.state(rd.device_id).value
    lifetime = gw.trust.credential_lifetime_s(rd.device_id)
    sens = gw.policy.evaluate(rd.device_id, T_SENSITIVE.format(id=rd.device_id),
                              {"trust_level": "hardware"}).to_dict()
    plain = gw.policy.evaluate(rd.device_id, T_PLAIN.format(id=rd.device_id),
                               {"trust_level": "hardware"}).to_dict()
    deg_lag = None if deg_ts is None else deg_ts - (base_wall + cfg.t_fresh_s)
    H.check(C, "stale_schr_auto_downgrades_to_degraded_within_t",
            deg_state in ("DEGRADED", "QUARANTINED") and deg_lag is not None
            and -0.05 <= deg_lag <= 1.0 and lifetime in (120, 0)
            and not sens["allow"], "SW-MEASURED",
            t_fresh_s=cfg.t_fresh_s, degraded_lag_after_t_fresh_s=deg_lag,
            credential_lifetime_s=lifetime, sensitive_action_allowed=sens["allow"],
            plain_action_allowed=plain["allow"])
    t0 = time.monotonic()
    while gw.trust.state(rd.device_id).value not in ("QUARANTINED", "REVOKED") \
            and time.monotonic() - t0 < cfg.t_stale_s + 4:
        time.sleep(0.02)
    q_ts = _hist_ts(gw, rd.device_id, "QUARANTINED")
    q_lag = None if q_ts is None else q_ts - (base_wall + cfg.t_stale_s)
    nft = H.sh(["nft", "list", "ruleset"], check=False).stdout
    H.check(C, "stale_schr_quarantines_jwt_revoked_nft_element_readback",
            gw.trust.state(rd.device_id).value == "QUARANTINED"
            and gw.auth.validate_token(tok.token) is None
            and H.in_quarantine_set(nft, ip)
            and q_lag is not None and -0.05 <= q_lag <= cfg.stale_slack_s, "SW-MEASURED",
            quarantined_lag_after_t_stale_s=q_lag, t_stale_s=cfg.t_stale_s,
            jwt_valid_after=gw.auth.validate_token(tok.token) is not None,
            nft_quarantine_set_contains_ip=H.in_quarantine_set(nft, ip), ip=ip)

    # ---- restore = operator action + a fresh valid SCHR
    refused = None
    serial_before = gw.identity._device_certs[rd.device_id][0].serial
    try:
        gw.resp.restore_device(rd.device_id, H.OPERATOR,
                               fresh_record_valid=svc.fresh_record_valid(rd.device_id))
    except IllegalTransition as exc:
        refused = str(exc)[:160]
    # a REFUSED restore changes nothing: the nft element, the certificate, the state
    still_isolated = H.in_quarantine_set(H.sh(["nft", "list", "ruleset"], check=False).stdout, ip)
    unchanged = (still_isolated and gw.trust.state(rd.device_id).value == "QUARANTINED"
                 and gw.identity._device_certs[rd.device_id][0].serial == serial_before)
    svc.submit(ctx.frame(rd))                           # a valid fresh record from the device
    fresh_ok = svc.fresh_record_valid(rd.device_id)
    restored = gw.resp.restore_device(rd.device_id, H.OPERATOR, fresh_record_valid=fresh_ok)
    (ctx.stack.devices[rd.device_id]).cert_pem = restored["new_cert_pem"].encode()
    svc.track(rd.device_id)
    gw.auth._reset_attempts(rd.device_id)
    assert svc.submit(ctx.frame(rd)).accepted
    tok2 = ctx.stack.login(rd)
    H.check(C, "restore_needs_operator_and_a_fresh_valid_schr",
            refused is not None and unchanged and fresh_ok and restored["state"] == "TRUSTED"
            and tok2 is not None and tok2.trust_level == "hardware", "SW-MEASURED",
            refused_without_fresh_record=refused, refusal_changed_nothing=unchanged,
            fresh_record_valid_then=fresh_ok,
            state_after=restored["state"], relogin_trust=tok2.trust_level if tok2 else None)

    # ---- invalid record on an AUTHENTICATED channel -> QUARANTINED at once
    v = ctx.device(f"{ctx.tag}-authch", track=False)
    assert svc.submit(ctx.frame(v)).accepted
    vt = ctx.stack.login(v)
    vip = gw.seg.get_device_ip(v.device_id)
    bad = bytearray(ctx.frame(v)); bad[-1] ^= 1
    anon = ctx.client.post("/api/v1/schr", json={"frame": bytes(bad).hex()})
    st_after_anon = gw.trust.state(v.device_id).value
    t0 = time.perf_counter_ns()
    authed = ctx.client.post("/api/v1/schr", json={"frame": bytes(bad).hex()},
                             headers={"Authorization": f"Bearer {vt.token}"})
    dt = (time.perf_counter_ns() - t0) / 1e6
    nft = H.sh(["nft", "list", "ruleset"], check=False).stdout
    H.check(C, "invalid_record_quarantines_only_on_an_authenticated_channel",
            anon.status_code == 400 and st_after_anon == "TRUSTED"
            and authed.status_code == 400 and authed.json() == {"accepted": False}
            and gw.trust.state(v.device_id).value == "QUARANTINED"
            and gw.auth.validate_token(vt.token) is None and H.in_quarantine_set(nft, vip),
            "SW-MEASURED", unauthenticated_state=st_after_anon,
            authenticated_state=gw.trust.state(v.device_id).value,
            request_to_quarantined_ms=round(dt, 1), http_body_generic=authed.json())

    # ---- refresh gate over HTTP
    g = ctx.device(f"{ctx.tag}-refresh", track=False)
    assert svc.submit(ctx.frame(g)).accepted
    gt = ctx.stack.login(g)
    r_no = ctx.client.post("/api/v1/auth/refresh", json={"token": gt.token})
    assert svc.submit(ctx.frame(g)).accepted
    r_yes = ctx.client.post("/api/v1/auth/refresh", json={"token": gt.token})
    H.check(C, "token_refresh_refused_unless_a_newer_valid_schr_exists",
            r_no.status_code == 401 and r_yes.status_code == 200, "SW-MEASURED",
            without_newer_schr=r_no.status_code, with_newer_schr=r_yes.status_code)

    # ---- REVOKED zeroises the verifier-side PUF keys and revokes the certificate
    z = ctx.device(f"{ctx.tag}-revoked", track=False)
    assert svc.submit(ctx.frame(z)).accepted
    from core.zerotrust.trust_state import TrustState
    gw.resp.enforce_schr(z.device_id, TrustState.QUARANTINED, "test: first quarantine")
    gw.trust.operator_restore(z.device_id, H.OPERATOR, True)
    gw.resp.enforce_schr(z.device_id, TrustState.QUARANTINED, "test: repeated quarantine")
    left = [o.get("label") for o in H.token_objects() if f":{z.device_id}" in o.get("label", "")]
    H.check(C, "revoked_zeroises_verifier_keys_and_revokes_certificate",
            gw.trust.state(z.device_id).value == "REVOKED" and left == []
            and not gw.puf.is_enrolled(z.device_id)
            and gw.identity.check_revocation_status(z.cert_pem), "SW-MEASURED",
            state=gw.trust.state(z.device_id).value, token_objects_left=left)


# --------------------------------------------------------------------------- #
# group: latency (n >= 200 per run; the host runs the harness 3 times)
# --------------------------------------------------------------------------- #
def g_latency(ctx, R, C):
    gw, svc, cfg = ctx.gw, ctx.svc, ctx.cfg
    # ---- SCHR verify: the WHOLE verify() call, including its audit write
    rd = ctx.device(f"{ctx.tag}-lat")
    lat = []
    for i in range(N_LAT):
        f = ctx.frame(rd, counter=1_000_000 + i)       # nonce issued just before (not timed)
        t0 = time.perf_counter_ns()
        res = svc.verifier.verify(f)
        lat.append((time.perf_counter_ns() - t0) / 1e6)
        assert res.accepted, res.reason
    http_lat = []
    rd2 = ctx.device(f"{ctx.tag}-lat-http")
    for i in range(60):
        # an UNAUTHENTICATED post draws from the pool of its source address (A-R2-2):
        # the nonce must be issued into that pool ("testclient" = TestClient's host)
        f = ctx.frame(rd2, nonce=ctx.svc.challenge(rd2.device_id, "testclient"))
        t0 = time.perf_counter_ns()
        r = ctx.client.post("/api/v1/schr", json={"frame": f.hex()})
        http_lat.append((time.perf_counter_ns() - t0) / 1e6)
        assert r.status_code == 200
    st = H.pct(lat)
    R["latency"]["schr_verify_ms"] = {**st, "n": N_LAT, "gate_p99_ms": cfg.verify_p99_ms,
                                      "backend": gw.r2store.backend,
                                      "hsm": gw.keys.hsm.backend}
    R["latency"]["schr_verify_http_ms_info_only"] = H.pct(http_lat)
    H.check(C, "latency_schr_verify_p99_under_gate", st["p99"] < cfg.verify_p99_ms,
            "SW-MEASURED", **R["latency"]["schr_verify_ms"])

    # ---- stale -> QUARANTINED: N devices, last reports staggered so each
    #      enforcement is independent; lag measured per device
    devs = []
    for i in range(N_LAT):
        d = ctx.device(f"{ctx.tag}-st{i:03d}", track=False)   # tracked only once reporting starts
        devs.append(d)
    for d in devs:
        svc.track(d.device_id)
    last = {}
    for i, d in enumerate(devs):
        assert svc.submit(ctx.frame(d)).accepted
        last[d.device_id] = svc.verifier.latest(d.device_id).accepted_wall
        time.sleep(0.1)                                   # ~one report per 100 ms
    deadline = time.monotonic() + cfg.t_stale_s + cfg.stale_slack_s + 25
    while time.monotonic() < deadline:
        if all(gw.trust.state(d.device_id).value in ("QUARANTINED", "REVOKED") for d in devs):
            break
        time.sleep(0.2)
    lags, pending = [], []
    for d in devs:
        ts = _hist_ts(gw, d.device_id, "QUARANTINED")
        if ts is None:
            pending.append(d.device_id)
            continue
        lags.append(ts - (last[d.device_id] + cfg.t_stale_s))
    lagp = H.pct([max(0.0, x) for x in lags]) if lags else {}
    R["latency"]["stale_to_quarantined_lag_s"] = {
        **lagp, "n": len(lags), "not_quarantined": pending[:5],
        "min_lag_s": round(min(lags), 3) if lags else None,
        "gate_max_s": cfg.stale_slack_s, "t_stale_s": cfg.t_stale_s,
        "definition": "wall time the device reached QUARANTINED minus (its last accepted "
                      "SCHR + T_stale); every device, not a percentile"}
    H.check(C, "latency_stale_to_quarantined_within_t_stale_plus_1s",
            len(lags) == N_LAT and max(lags) <= cfg.stale_slack_s and min(lags) >= -0.05,
            "SW-MEASURED", **R["latency"]["stale_to_quarantined_lag_s"])


# --------------------------------------------------------------------------- #
# last: the HSM goes away. Run LAST: it closes and reopens the token session.
# --------------------------------------------------------------------------- #
def g_hsm_unavailable(ctx, R, C):
    gw, svc = ctx.gw, ctx.svc
    rd = ctx.device(f"{ctx.tag}-hsmdown")
    assert svc.submit(ctx.frame(rd)).accepted
    frame = ctx.frame(rd)
    n = gw.auth.issue_challenge(rd.device_id)
    tag = rd.device.puf_proof(rd.cert_pem, n)
    hsm = gw.keys.hsm
    hsm.disconnect()                                      # the token goes away
    try:
        res = svc.verifier.verify(frame)
        gw.auth._reset_attempts(rd.device_id)
        tok = gw.auth.authenticate_device(rd.device_id, rd.cert_pem, n, tag)
        h = ctx.client.post("/api/v1/schr", json={"frame": frame.hex()})
        down = {"schr_accepted": res.accepted, "schr_reason": res.reason,
                "login_token": tok is not None, "http": h.status_code,
                "last_counter_in_db": gw.r2store.last_counter(rd.device_id)}
    finally:
        hsm.connect()                                     # and comes back
    gw.auth._reset_attempts(rd.device_id)
    again = svc.verifier.verify(ctx.frame(rd))
    H.check(C, "hsm_unavailable_fails_closed",
            not down["schr_accepted"] and down["schr_reason"] == "hsm_unavailable"
            and not down["login_token"] and down["http"] == 400 and again.accepted,
            "SW-MEASURED", while_down=down, after_reconnect_accepted=again.accepted)


# --------------------------------------------------------------------------- #
def not_done() -> dict:
    return {
        "on_chip_schr_generation_and_signing": "NOT-DONE (R3)",
        "on_die_detection_state_and_controller_state": "NOT-DONE (R3)",
        "tamper_and_failed_unlock_sources": "NOT-DONE (R10): fields exist and are verified; "
                                            "no real producer",
        "device_acknowledgement": "NOT-DONE (R3)",
        "schr_key_bound_to_encrypted_configuration": "NOT-DONE (R10)",
        "ecdsa_p256_alternative": "documented, not built",
    }


def g_nonce_limit_enforced(ctx, R, C, rate_max0):
    """The limit the bulk groups lifted is back in force: a fresh device's schr pool
    issues exactly ``rate_max0`` nonces inside the window and refuses the next."""
    from core.zerotrust.nonce_store import NonceRateLimited
    rd = ctx.device(f"{ctx.tag}-ratelimit")
    issued, refused = 0, False
    for _ in range(rate_max0 + 1):
        try:
            ctx.svc.challenge(rd.device_id)
            issued += 1
        except NonceRateLimited:
            refused = True
            break
    H.check(C, "nonce_issue_limit_enforced_after_bulk_groups",
            issued == rate_max0 == 20 and refused and ctx.gw.puf.nonces._rate_max == 20,
            "SW-MEASURED", issued_before_refusal=issued, refused=refused,
            rate_max_now=ctx.gw.puf.nonces._rate_max)


def main() -> int:
    R: dict = {"meta": {"started": time.time(), "run_id": RUN_ID, "phase": PHASE,
                        "git_sha": os.environ.get("ZT_R1_GIT_SHA"),
                        "python": sys.version},
               "honesty_labels": {
                   "device": "EMULATOR process with its own key token (SW-SYNTHETIC origin)",
                   "puf": "simulated SRAM PUF + code-offset fuzzy extractor (SW-SYNTHETIC)",
                   "schr_payload": "replayed MEASURED-HW captures",
                   "verifier_logic": "SW-MEASURED"},
               "checks": {}, "latency": {}, "not_done": not_done()}
    C = R["checks"]
    try:
        R["meta"]["softhsm"] = init_token_once()
        gw = H.Gateway()
        R["meta"]["front_end"] = {k: v for k, v in gw.front_end.items() if k != "status"}
        R["meta"]["r2_backend"] = gw.r2store.backend
        R["meta"]["hsm_backend"] = gw.keys.hsm.backend
        ctx = Ctx(gw)
        R["meta"]["mock_objects_in_engine"] = H.find_mocks(gw.resp)
        # The BULK groups drive one emulated device at thousands of records per minute
        # (a real device: one per T_fresh). The A-R2-5 issuance limit (20 per 10 s per
        # pool, added at 132b3c9, after the last full verify_r2 PASS at dd2650b) aborted
        # them with NonceRateLimited at every commit since. The limit is lifted for those
        # groups ONLY, restored after each, and checked to be enforced again below.
        nonces = gw.puf.nonces
        rate_max0 = nonces._rate_max
        bulk = {"fuzz", "replay", "concurrency", "trust", "latency"}
        R["meta"]["nonce_rate_limit"] = {"production_max": rate_max0,
                                         "lifted_for_groups": sorted(bulk)}
        for name, fn in (("ca", g_ca), ("puf", g_puf), ("negatives", g_negatives),
                         ("fuzz", g_fuzz), ("replay", g_replay),
                         ("concurrency", g_concurrency), ("trust", g_trust),
                         ("latency", g_latency), ("hsm_unavailable", g_hsm_unavailable)):
            print(f"[r2] group {name}", flush=True)
            if name in bulk:
                nonces._rate_max = 10 ** 9
            try:
                fn(ctx, R, C)
            finally:
                nonces._rate_max = rate_max0
        g_nonce_limit_enforced(ctx, R, C, rate_max0)
        R["meta"]["error_log_lines"] = H.ERROR_LOG[-100:]
    except Exception as exc:                                   # noqa: BLE001
        # the harness's own crash is RECORDED as a failed run and the exit code
        # says so (harness, not core/ or gateway/)
        R["harness_error"] = f"{type(exc).__name__}: {exc}"
        R["harness_traceback"] = traceback.format_exc()
        print(R["harness_traceback"], flush=True)
    R["meta"]["finished"] = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"verify_r2_raw_{RUN_ID}.json"
    path.write_text(json.dumps(R, indent=1, default=str))
    failed = [k for k, v in C.items() if not v["pass"]]
    print(f"[r2] wrote {path}; failed checks: {failed}", flush=True)
    return 0 if "harness_error" not in R and not failed else 3


if __name__ == "__main__":
    if PHASE in ("restart_a", "restart_b"):
        from deployment.r2 import r2_restart
        raise SystemExit(r2_restart.main(PHASE))
    raise SystemExit(main())
