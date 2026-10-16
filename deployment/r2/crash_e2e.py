"""R2 follow-up 1 (in the gateway container): SIGKILL the REVOKED path, restart, check.

    python -m deployment.r2.crash_e2e                      (supervisor; the container's main)
    python -m deployment.r2.crash_e2e child setup          (enrol the bystander)
    python -m deployment.r2.crash_e2e child drive <id> <spec-json>
    python -m deployment.r2.crash_e2e child verify <id> <committed 0|1>

The real gateway stack (``gateway.api.dependencies`` singletons, the real
``ResponseEngine``, SoftHSM token, ledger on disk, a real mosquitto broker with the
DEFAULT config) runs in a CHILD process. The supervisor kills that child with SIGKILL --
either after a random delay (uniform over the whole REVOKED path) or at a named step
boundary -- and then starts a NEW child, which boots through ``gateway.startup.bootstrap``
(the production start-up, including ``ResponseEngine.recover_revocations``) and is asked:

  (a) is the revoked serial still ENFORCED AT THE BROKER (TLS refused with that
      certificate, the bystander's accepted) and in the published CRL and the
      broker's copy?
  (b) does the NEXT re-issue keep it -- the gateway's own ``publish()`` and openssl's
      ``ca -gencrl`` from the ledger (whose number must be above the published one)?
  (c) is the device REVOKED, its keys gone, unable to authenticate?

A kill BEFORE the ledger commit leaves nothing durable (the device was never
acknowledged as revoked); that is classified ``pre_commit`` and must leave NO partial
state: certificate valid at the broker, no CRL change. Everything else is
``post_commit`` and must pass (a)(b)(c).

Writes /out/crash_e2e_raw.json.
"""
from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from deployment.r1 import r1_harness as H                      # FIRST: process env + log sinks

os.environ.setdefault("ZT_R2_SQLITE", "/state/r2.db")          # enrolments must outlive a child
BROKER_COPY = Path(os.environ.get("ZT_BROKER_CRL", "/broker-certs/crl.pem"))
LEDGER = H.PKI / "crl-db" / "index.txt"
AUTH_CRL = H.PKI / "crl.pem"
N_RANDOM = int(os.environ.get("ZT_CRASH_RANDOM_RUNS", "24"))
SEED = int(os.environ.get("ZT_CRASH_SEED", "20261007"))
KILL_WINDOW_MS = float(os.environ.get("ZT_CRASH_WINDOW_MS", "140"))
#: "window" = N kills drawn uniformly in [CRL published, +PUB_WINDOW_MS] (the reviewer's
#: window: after the CRL is out, before the background fsync has finished) + controls;
#: "legacy" = the first campaign (uniform over the whole path + named step boundaries).
MODE = os.environ.get("ZT_CRASH_MODE", "window")
PUB_WINDOW_MS = float(os.environ.get("ZT_CRASH_PUB_WINDOW_MS", "60"))
MAX_DRAWS = 3 * N_RANDOM
#: MUTATION CONTROL: the restarted gateway skips ResponseEngine.recover_revocations.
NO_RECOVERY = os.environ.get("ZT_CRASH_NO_RECOVERY") == "1"
OUT_NAME = os.environ.get("ZT_CRASH_OUT", "crash_e2e_raw.json")
STEP_LOG = Path(os.environ.get("ZT_CRASH_STEP_LOG", "/state/steps.log"))

#: named step boundaries: (where, owner, step). ``stage`` is crl_stage.stage (inside publish).
POINTS = [("before", "identity", "revoke_certificate"), ("after", "identity", "revoke_certificate"),
          ("after", "auth", "revoke_device"), ("after", "engine", "_isolate_network"),
          ("before", "crl_stage", "stage"), ("after", "pub", "publish"),
          ("after", "pub", "reload_broker"), ("after", "keys", "wipe_device_keys"),
          ("after", "puf", "destroy"), ("after", "identity", "flush_ledger_async"),
          ("before", "pub", "flush")]          # killed INSIDE the background fsync


def say(**kv) -> None:
    print("@@" + json.dumps(kv, default=str), flush=True)


# --------------------------------------------------------------------------- #
# the gateway "process"
# --------------------------------------------------------------------------- #
class Lite:
    """The gateway's real singletons, without the model / pipeline / HTTP servers."""

    def __init__(self):
        from gateway.api import dependencies as d
        from gateway import startup
        self.d = d
        d.get_net_enforcer().ensure_table()
        self.bootstrap = startup.bootstrap()            # includes recover_revocations
        self.resp = d.get_response_engine()
        self.identity = d.get_identity_manager()
        self.puf = d.get_puf_registry()
        self.schr = d.get_schr_service()
        self.r2store = d.get_r2_store()
        self.keys = d.get_key_manager()
        self.seg = d.get_micro_seg()
        self.trust = d.get_trust_states()
        self.auth = d.get_auth_engine()
        self.policy = d.get_policy_engine()
        self.registry = d.get_device_registry()
        self.pub = d.get_crl_publisher()


_IDX = [0]


def _probe(dev_id: str) -> dict:
    from deployment.r1.probes import mqtt_connect
    d = H.DEV_ROOT / dev_id
    return mqtt_connect(host="broker", port=8883, ca=str(H.PKI / "ca.crt"),
                        cert=str(d / "cert.pem"), key=str(d / "key.pem"),
                        client_id=f"{dev_id}-tlsprobe", timeout=3.0)


def _accepted(r: dict) -> bool:
    return r.get("accepted") is True and r.get("layer") == "mqtt"


def _refused(r: dict) -> bool:
    return r.get("layer") in ("tls", "tls-or-mqtt") and not r.get("accepted")


def enrol(gw: Lite, dev_id: str, ip: str) -> int:
    """Enrol an emulated device through the production calls (as H.Device.enroll does,
    minus the network namespace and the token fetch). Returns the certificate serial."""
    from hw_sim.emulated_device import EmulatedDevice, config_digest
    d = H.DEV_ROOT / dev_id
    d.mkdir(parents=True, exist_ok=True)
    birth = EmulatedDevice.manufacture(dev_id)
    emu = birth.device
    gw.puf.enrol(birth.bundle)
    digest = config_digest(dev_id, "00" * 32, {"crash": True})
    gw.r2store.register_config(dev_id, digest.hex())
    gw.schr.track(dev_id)
    (d / "key.pem").write_bytes(emu.private_key_pem())
    proof = emu.enrolment_proof(gw.puf.challenge(dev_id, "enrol"))
    cert = gw.identity.issue_device_certificate(dev_id, emu.public_key_pem(), proof,
                                                validity_days=30)
    (d / "cert.pem").write_bytes(cert.cert_pem)
    gw.keys.provision_session_key(dev_id)
    gw.registry.enroll(dev_id, device_class="nexys_a7", cert_thumbprint=cert.thumbprint)
    gw.policy.register_device(dev_id, "temperature_sensor")
    gw.trust.enroll(dev_id, cert.serial)
    gw.seg.assign_device(dev_id, "segment_sensor")
    gw.seg.set_device_ip(dev_id, ip)
    return cert.serial


# --------------------------------------------------------------------------- #
# child: setup / drive / verify
# --------------------------------------------------------------------------- #
def child_setup() -> int:
    gw = Lite()
    serial = enrol(gw, "crash-bystander", "10.7.0.2")
    say(event="bystander", serial=serial, probe=_probe("crash-bystander"))
    return 0


def _mark(line: str) -> None:
    """Append one line to the step log with a single write (survives the SIGKILL)."""
    fd = os.open(STEP_LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    try:
        os.write(fd, f"{time.time_ns()} {line}\n".encode())
    finally:
        os.close(fd)


def _kill_self() -> None:
    _mark("KILL")
    os.kill(os.getpid(), signal.SIGKILL)


_PUBLISHED = threading.Event()


def _track_steps(gw: "Lite") -> None:
    """Wrap every REVOKED-path step so the step log shows where a kill landed."""
    led = gw.identity.ledger
    for owner, name, step in (
            (gw.identity, "identity", "revoke_certificate"), (gw.auth, "auth", "revoke_device"),
            (gw.resp, "engine", "_isolate_network"), (gw.pub, "pub", "publish"),
            (gw.pub, "pub", "reload_broker"), (gw.keys, "keys", "wipe_device_keys"),
            (gw.identity.puf_registry, "puf", "destroy"),
            (gw.identity, "identity", "flush_ledger_async"), (gw.pub, "pub", "flush"),
            (led, "ledger", "flush"), (led, "ledger", "advance_crlnumber")):
        orig = getattr(owner, step)

        def wrapped(*a, _o=orig, _l=f"{name}.{step}", **k):
            _mark(f"enter {_l}")
            out = _o(*a, **k)
            _mark(f"exit {_l}")
            if _l == "pub.publish":
                _PUBLISHED.set()                      # the CRL is out (renamed into place)
            return out

        setattr(owner, step, wrapped)


def _arm_point(gw: Lite, where: str, owner: str, step: str) -> None:
    from core.zerotrust import crl_stage
    target = {"identity": gw.identity, "auth": gw.auth, "engine": gw.resp, "pub": gw.pub,
              "keys": gw.keys, "puf": gw.identity.puf_registry, "crl_stage": crl_stage}[owner]
    orig = getattr(target, step)

    def wrapped(*a, **k):
        if where == "before":
            _kill_self()
        out = orig(*a, **k)
        _kill_self()
        return out

    setattr(target, step, wrapped)


def child_drive(dev_id: str, spec: dict) -> int:
    from core.ai_defense.attack_classifier import AttackType
    from core.zerotrust.consensus import Verdict
    from core.zerotrust.trust_state import TrustState
    from types import SimpleNamespace
    gw = Lite()
    idx = int(dev_id.rsplit("-", 1)[1])
    serial = enrol(gw, dev_id, f"10.7.{1 + idx // 250}.{2 + idx % 250}")
    base = _probe(dev_id)
    say(event="enrolled", serial=serial, baseline_accepted=_accepted(base))
    _track_steps(gw)
    if spec["kind"] == "point":
        _arm_point(gw, spec["where"], spec["owner"], spec["step"])
    verdict = Verdict(dev_id, True, True, 10, 100, 0, 0.0, TrustState.REVOKED, ["crash-test"])
    clf = SimpleNamespace(attack_type=next(iter(AttackType)).name)
    say(event="armed", spec=spec)
    if spec["kind"] == "timer":
        t = threading.Timer(spec["delay_ms"] / 1000.0, _kill_self)
        t.daemon = True
        t.start()
    if spec["kind"] == "window":
        def _after_publish():
            _PUBLISHED.wait(30)
            time.sleep(spec["delay_ms"] / 1000.0)
            _kill_self()
        threading.Thread(target=_after_publish, daemon=True).start()
    t0 = time.perf_counter_ns()
    _mark("START")
    res = gw.resp._handle_consensus(dev_id, clf, verdict, t0)
    t1 = time.perf_counter_ns()
    say(event="ack", state=res.trust_state, ack_ms=(t1 - t0) / 1e6, success=res.success)
    gw.resp.wait_crl(30.0)                             # R3: the CRL lands after the ack
    ok = gw.identity.wait_durable(30.0)
    say(event="durable", ok=ok, durable_ms=(time.perf_counter_ns() - t0) / 1e6)
    if spec["kind"] == "after_durable":
        time.sleep(0.005)
        _kill_self()                                   # control: the fsync has landed
    return 0


def _serials_in(path: Path) -> set[int]:
    from cryptography import x509
    return {r.serial_number for r in x509.load_pem_x509_crl(path.read_bytes())}


def _reissue_with_openssl() -> dict:
    """What reissue_crl.sh does: ``openssl ca -gencrl`` from the ledger."""
    pki = H.PKI
    (pki / "crl.cnf").write_text(
        "[ ca ]\ndefault_ca = CA_default\n[ CA_default ]\ndir = .\n"
        "database = ./crl-db/index.txt\ncrlnumber = ./crl-db/crlnumber\n"
        "certificate = ./intermediate.crt\nprivate_key = ./intermediate.key\n"
        "default_md = sha256\ndefault_crl_days = 30\n")
    out = subprocess.run(
        ["openssl", "ca", "-config", "crl.cnf", "-gencrl", "-batch", "-out", "/tmp/reissued.crl"],
        cwd=pki, capture_output=True, text=True, timeout=60)
    from cryptography import x509
    crl = x509.load_pem_x509_crl(Path("/tmp/reissued.crl").read_bytes()) if out.returncode == 0 else None
    return {"rc": out.returncode, "stderr": out.stderr[-300:],
            # "is not None": a CRL with no entries has len 0 and is FALSY
            "serials": sorted(r.serial_number for r in crl) if crl is not None else None,
            "crl_number": (crl.extensions.get_extension_for_class(x509.CRLNumber)
                           .value.crl_number if crl is not None else None)}


def _boot_for_verify(committed) -> tuple:
    t_boot = time.perf_counter()
    if NO_RECOVERY:                                     # MUTATION CONTROL: recovery disabled
        from core.ai_defense.response_engine import ResponseEngine
        ResponseEngine.recover_revocations = lambda self: {
            "imported_from_crl": [], "republished": False, "broker_reloaded": False,
            "devices": [], "revoked": [], "DISABLED_BY_MUTATION": True}
    gw = Lite()                                         # production start-up incl. recovery
    boot_ms = (time.perf_counter() - t_boot) * 1e3
    rec = gw.bootstrap["revocation_recovery"]
    base = {"boot_ms": round(boot_ms, 1),
            "recovery": {k: rec[k] for k in ("imported_from_crl", "republished",
                                             "broker_reloaded", "revoked")}}
    return gw, base


def child_verify(dev_id: str, committed: bool) -> int:
    gw, base = _boot_for_verify(committed)
    say(**_check_target(gw, dev_id, committed, base))
    return 0


def child_verify_multi(pairs_json: str) -> int:
    """ONE production start-up, then every [dev_id, committed] pair checked as in
    child_verify (power loss with post-ack follow-on revocations)."""
    pairs = json.loads(pairs_json)
    gw, base = _boot_for_verify(None)
    res = [_check_target(gw, d, bool(c), base) for d, c in pairs]
    say(event="verify_multi", results=res, pass_=all(r["pass"] for r in res), **base)
    return 0


def _check_target(gw, dev_id: str, committed: bool, base: dict) -> dict:
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding
    out: dict = {"event": "verify", "dev_id": dev_id, "committed": committed, **base}
    bystander = _probe("crash-bystander")
    out["bystander_accepted"] = _accepted(bystander)
    cert = x509.load_pem_x509_certificate((H.DEV_ROOT / dev_id / "cert.pem").read_bytes())
    serial = cert.serial_number
    if not committed:
        r = _probe(dev_id)
        out.update(
            broker_still_accepts_cert=_accepted(r),
            serial_not_in_crl=serial not in _serials_in(AUTH_CRL)
            and serial not in _serials_in(BROKER_COPY),
            ledger_clean=not gw.identity.ledger.is_revoked(serial),
            still_enrolled=gw.puf.is_enrolled(dev_id),
            cert_valid=gw.identity.verify_certificate(cert.public_bytes(Encoding.PEM)).is_valid)
        out["pass"] = all(out[k] for k in ("bystander_accepted", "broker_still_accepts_cert",
                                           "serial_not_in_crl", "ledger_clean",
                                           "still_enrolled", "cert_valid"))
        return out
    # (a) enforced at the broker
    deadline = time.time() + 15
    refused = _probe(dev_id)
    while not _refused(refused) and time.time() < deadline:
        time.sleep(0.2)
        refused = _probe(dev_id)
    out["a_broker_refuses"] = _refused(refused)
    out["a_probe"] = refused
    auth_ser, copy_ser = _serials_in(AUTH_CRL), _serials_in(BROKER_COPY)
    out["a_in_published_crl"] = serial in auth_ser
    out["a_in_broker_copy"] = serial in copy_ser
    out["a_copy_identical"] = AUTH_CRL.read_bytes() == BROKER_COPY.read_bytes()
    pub_no = x509.load_pem_x509_crl(AUTH_CRL.read_bytes()).extensions.get_extension_for_class(
        x509.CRLNumber).value.crl_number
    # (b) the next re-issue keeps it: openssl from the ledger, then the gateway's own
    ssl = _reissue_with_openssl()
    out["b_openssl"] = ssl
    out["b_openssl_lists_it"] = ssl["serials"] is not None and serial in ssl["serials"]
    out["b_openssl_number_above_published"] = (ssl["crl_number"] or 0) > pub_no
    again = gw.pub.publish()
    gw.pub.reload_broker()
    out["b_gateway_publish_keeps_it"] = serial in again["revoked_serials"]
    time.sleep(0.5)
    out["b_broker_still_refuses_after_reissue"] = _refused(_probe(dev_id))
    # (c) the device is REVOKED, its keys are gone, it cannot authenticate
    out["c_trust_revoked"] = gw.trust.state(dev_id) is not None and gw.trust.state(dev_id).value == "REVOKED"
    out["c_enrolment_gone"] = not gw.puf.is_enrolled(dev_id)
    out["c_session_key_gone"] = gw.keys.hsm.find_key(gw.keys.session_label(dev_id)) is None
    try:
        gw.auth.issue_challenge(dev_id)
        out["c_no_challenge"] = False
    except Exception as exc:                               # NotEnrolled
        out["c_no_challenge"] = type(exc).__name__ == "NotEnrolled"
    out["c_auth_refused"] = gw.auth.authenticate_device(
        dev_id, cert.public_bytes(Encoding.PEM), bytes(16), bytes(16)) is None
    keys = [k for k in out if k[:2] in ("a_", "b_", "c_") and isinstance(out[k], bool)]
    out["pass"] = out["bystander_accepted"] and all(out[k] for k in keys)
    return out


# --------------------------------------------------------------------------- #
# supervisor
# --------------------------------------------------------------------------- #
def run_child(*args: str, timeout: float = 240) -> tuple[int, list[dict], str]:
    p = subprocess.run([sys.executable, "-m", "deployment.r2.crash_e2e", "child", *args],
                       capture_output=True, text=True, timeout=timeout, cwd="/repo")
    events = []
    for ln in p.stdout.splitlines():
        if ln.startswith("@@"):
            events.append(json.loads(ln[2:]))
    return p.returncode, events, (p.stderr[-1500:] if p.returncode not in (0, -9) else "")


def committed_state(serial: int | None) -> dict:
    from core.zerotrust.revocation_ledger import RevocationLedger
    led = RevocationLedger(LEDGER)
    return {"ledger": serial is not None and led.is_revoked(serial),
            "published_crl": serial in _serials_in(AUTH_CRL) if serial else None,
            "broker_copy": serial in _serials_in(BROKER_COPY) if serial else None}


def _step_trail() -> list[str]:
    try:
        return STEP_LOG.read_text().splitlines()
    except OSError:
        return []


def one_run(i: int, spec: dict) -> dict:
    dev_id = f"crash-{i}"
    STEP_LOG.unlink(missing_ok=True)
    rc, ev, err = run_child("drive", dev_id, json.dumps(spec))
    trail = _step_trail()
    kill_at = next((int(l.split()[0]) for l in trail if l.endswith(" KILL")), None)
    pub_at = next((int(l.split()[0]) for l in trail if l.endswith("exit pub.publish")), None)
    inflight = None
    if kill_at is not None:
        before = [l.split(" ", 1) for l in trail
                  if int(l.split()[0]) < kill_at and (" enter " in l or " exit " in l)]
        inflight = before[-1][1] if before else None
    by = {e["event"]: e for e in ev}
    row: dict = {"run": i, "spec": spec, "child_rc": rc, "killed": rc == -9,
                 "enrolled": "enrolled" in by, "acked": "ack" in by,
                 "ack_ms": by.get("ack", {}).get("ack_ms"),
                 "durable_ms": by.get("durable", {}).get("durable_ms"),
                 "stderr": err,
                 "kill_after_publish_ms": (round((kill_at - pub_at) / 1e6, 3)
                                           if kill_at and pub_at else None),
                 "kill_landed_after": inflight, "step_trail": trail}
    if "enrolled" not in by:
        row.update(error="child died before enrolment completed", **{"pass": False})
        return row
    serial = by["enrolled"]["serial"]
    row["serial"] = serial
    row["after_kill"] = committed_state(serial)
    row["committed"] = row["after_kill"]["ledger"]
    rc2, ev2, err2 = run_child("verify", dev_id, "1" if row["committed"] else "0")
    v = next((e for e in ev2 if e["event"] == "verify"), None)
    row["verify"] = v
    row["verify_rc"], row["verify_stderr"] = rc2, err2
    row["category"] = "post_commit" if row["committed"] else "pre_commit"
    # an ACK implies a commit: an acknowledged revocation must never be a pre_commit run
    row["ack_implies_commit"] = (not row["acked"]) or row["committed"]
    row["pass"] = bool(v and v.get("pass")) and row["ack_implies_commit"]
    return row


def supervisor() -> int:
    R: dict = {"started": time.time(), "git_sha": os.environ.get("ZT_R1_GIT_SHA"),
               "mode": MODE, "no_recovery_mutation": NO_RECOVERY, "pub_window_ms": PUB_WINDOW_MS,
               "seed": SEED, "kill_window_ms": KILL_WINDOW_MS, "runs": []}
    try:
        Path("/state").mkdir(exist_ok=True)
        R["softhsm"] = H.init_softhsm()
        rc, ev, err = run_child("setup")
        R["setup"] = {"rc": rc, "events": ev, "stderr": err}
        if not ev or not _accepted(ev[0]["probe"]):
            raise RuntimeError(f"bystander not accepted by the broker: {ev} {err}")
        rng = random.Random(SEED)
        controls = [{"kind": "point", "where": "before", "owner": "crl_stage", "step": "stage"},
                    {"kind": "point", "where": "after", "owner": "pub", "step": "publish"},
                    {"kind": "point", "where": "after", "owner": "identity",
                     "step": "flush_ledger_async"},
                    {"kind": "after_durable"}]

        def do(spec: dict) -> dict:
            row = one_run(len(R["runs"]), spec)
            R["runs"].append(row)
            print(f"run {row['run']:2d} {spec} -> killed={row.get('killed')} "
                  f"acked={row.get('acked')} landed_after={row.get('kill_landed_after')} "
                  f"{row.get('category')} pass={row['pass']}", flush=True)
            return row

        if MODE == "window":
            seen: set[float] = set()
            landed = 0
            # DISTINCT random kill points, drawn until N_RANDOM kills really landed
            # between "CRL published" and "background fsync finished" (a delay longer
            # than the path lets the process finish first: that is not a kill point)
            while landed < N_RANDOM and len(seen) < MAX_DRAWS:
                d = round(rng.uniform(0.0, PUB_WINDOW_MS), 2)
                if d in seen:
                    continue
                seen.add(d)
                row = do({"kind": "window", "delay_ms": d})
                row["in_window_kill"] = bool(row.get("killed") and row.get("durable_ms") is None
                                             and row.get("kill_after_publish_ms") is not None)
                landed += row["in_window_kill"]
            for spec in controls:
                do(spec)
        else:
            specs = [{"kind": "timer", "delay_ms": round(rng.uniform(0.0, KILL_WINDOW_MS), 2)}
                     for _ in range(N_RANDOM)]
            specs += [{"kind": "point", "where": w, "owner": o, "step": s} for w, o, s in POINTS]
            for spec in specs:
                do(spec)
        post = [r for r in R["runs"] if r.get("category") == "post_commit"]
        pre = [r for r in R["runs"] if r.get("category") == "pre_commit"]
        timers = [r for r in R["runs"] if r["spec"]["kind"] in ("timer", "window")]
        R["summary"] = {
            "runs": len(R["runs"]), "random_kill_runs": len(timers),
            "window_draws": sum(1 for r in R["runs"] if r["spec"]["kind"] == "window"),
            "window_kills_landed": sum(1 for r in R["runs"] if r.get("in_window_kill")),
            "distinct_window_delays": len({r["spec"]["delay_ms"] for r in R["runs"]
                                           if r["spec"]["kind"] == "window"}),
            "steps_hit": sorted({r["kill_landed_after"] for r in R["runs"]
                                 if r.get("in_window_kill") and r.get("kill_landed_after")}),
            "named_point_runs": len(R["runs"]) - len(timers),
            "killed": sum(1 for r in R["runs"] if r.get("killed")),
            "completed_before_kill": sum(1 for r in R["runs"] if not r.get("killed")),
            "post_commit": len(post), "post_commit_pass": sum(1 for r in post if r["pass"]),
            "pre_commit": len(pre), "pre_commit_pass": sum(1 for r in pre if r["pass"]),
            "acked": sum(1 for r in R["runs"] if r.get("acked")),
            "acked_but_lost": sum(1 for r in R["runs"]
                                  if r.get("acked") and not r.get("committed")),
            "revocations_lost": sum(1 for r in post if not r["pass"]),
            "ack_ms": _pct([r["ack_ms"] for r in R["runs"] if r.get("ack_ms")]),
            "durable_ms": _pct([r["durable_ms"] for r in R["runs"] if r.get("durable_ms")]),
            "all_pass": all(r["pass"] for r in R["runs"]),
        }
    except Exception as exc:                               # noqa: BLE001 -- recorded; exit code says so
        R["harness_error"] = f"{type(exc).__name__}: {exc}"
        R["harness_traceback"] = traceback.format_exc()
        print(R["harness_traceback"], flush=True)
    R["finished"] = time.time()
    H.OUT.mkdir(parents=True, exist_ok=True)
    (H.OUT / OUT_NAME).write_text(json.dumps(R, indent=1, default=str))
    print(json.dumps({"summary": R.get("summary"), "error": R.get("harness_error")}, indent=1),
          flush=True)
    return 0 if "harness_error" not in R and R["summary"]["all_pass"] else 3


def _pct(xs: list[float]) -> dict:
    if not xs:
        return {}
    s = sorted(xs)
    pick = lambda q: s[min(len(s) - 1, int(q * len(s)))]       # noqa: E731
    return {"n": len(s), "p50": round(pick(0.5), 2), "p99": round(pick(0.99), 2),
            "max": round(s[-1], 2)}


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "child":
        what = argv[1]
        if what == "setup":
            return child_setup()
        if what == "drive":
            return child_drive(argv[2], json.loads(argv[3]))
        if what == "verify":
            return child_verify(argv[2], argv[3] == "1")
        if what == "verify_multi":
            return child_verify_multi(argv[2])
        raise SystemExit(f"unknown child mode {what}")
    return supervisor()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
