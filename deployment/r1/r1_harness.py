"""R1 in-container harness: the real gateway, real devices, real state.

    python -m deployment.r1.r1_harness        (inside the gateway container)

THIS PROCESS IS THE GATEWAY: it serves the real FastAPI app over TLS on 8443
(device side, 10.0.1.1) and the broker-auth app on 8081 (broker side), with the
real singletons from gateway.api.dependencies, and arms the real monitoring
pipeline via gateway.startup.start_monitoring(). The verification driver runs in
the same process so one monotonic clock (time.perf_counter_ns) spans
consensus -> enforcement. Device behaviour happens in Linux network namespaces
(one per device) behind the gateway, which is their router; the broker is a
separate container (mosquitto + go-auth) sharing this PID namespace.

Evidence tiers:
  SW-SYNTHETIC  attack DETECTION (synthetic DPA signature on recorded benign
                captures)
  MEASURED-HW   the benign captures themselves (Nexys A7 ILA, real silicon)
  SW-MEASURED   loop mechanics, enforcement effects, latency (software, Linux)

Writes /out/verify_r1_raw.json. verify_r1.py (host) adds the static scan, the
freeze checks and the gate.
"""
from __future__ import annotations

import hashlib
import datetime
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

REPO = Path("/repo")
OUT = Path("/out")
PKI = Path("/pki")
DEV_ROOT = Path("/tmp/r1dev")
SOFTHSM_LIB = "/usr/lib/softhsm/libsofthsm2.so"
HSM_LABEL, HSM_PIN = "ztiot-token", "1234"
GW_DEV_IP = "10.0.1.1"
LATENCY_RUNS = int(os.environ.get("ZT_R1_LATENCY_RUNS", "200"))
# R3 latency A/B only: the CRL deferral off ("off") or the production value ("on")
CRL_DEFER = os.environ.get("ZT_R1_CRL_DEFER", "on")
assert CRL_DEFER in ("on", "off"), CRL_DEFER
# capture-time geometry (v84 campaign: 2048 samples in 711.6 ms; windows 128/64)
SAMPLE_S = 0.7116 / 2048
WIN_LEN, WIN_STRIDE = 128, 64
FRESH_DIR = REPO / "vlsi" / "reports" / "r1_fresh_benign"
OPERATOR = "r1-verify-operator"

# --------------------------------------------------------------------------- #
# deployed flags, PROCESS-SCOPED, set before any gateway import
# --------------------------------------------------------------------------- #
DEPLOYED_FLAGS = {
    "ZT_MODEL_VERSION": "v6", "ZT_WINDOW_ALERT": "10:3",
    "ZT_WINDOW_ALERT_LONG": "100:8", "ZT_WARMUP_EXCLUDE": "2",
    "ZT_WARMUP_ALERT": "3", "ZT_TRIAGE_BAND": "0.0:0.20",
    "ZT_ALERT_POLICY": "consensus",
}
R1_ENV = {
    # the real pager is NOT armed here: 400+ verdicts must not page a phone
    "ZT_ALERT_CHANNELS": "websocket",
    "ZT_HSM_BACKEND": "pkcs11", "ZT_HSM_PKCS11_LIB": SOFTHSM_LIB,
    "HSM_TOKEN_LABEL": HSM_LABEL, "HSM_PIN": HSM_PIN,
    # R2 item 0: the gateway binds the project INTERMEDIATE to its HSM and uses the
    # single revocation ledger; it creates no CA of its own. R2 Step 4: start-up
    # reads no key file -- init_softhsm() provisions the lab token once.
    "ZT_CA_CERT_PATH": str(PKI / "intermediate.crt"),
    "ZT_CA_CHAIN_PATH": str(PKI / "ca-chain.crt"),
    "ZT_CA_LEDGER_PATH": str(PKI / "crl-db" / "index.txt"),
    "ZT_R1_CRL_PATH": str(PKI / "crl.pem"),
}
for _k in ("ZT_TRIAGE_PERSIST", "ZT_ALERT_WEBHOOK_URL", "ZT_PKI_CRL",
           "ZT_RAW_FRONTEND", "ZT_BOARD_SERIAL", "ZT_BITSTREAM_SHA256"):
    os.environ.pop(_k, None)
os.environ.update(DEPLOYED_FLAGS)
os.environ.update(R1_ENV)
sys.path.insert(0, str(REPO))

import numpy as np                                            # noqa: E402
from loguru import logger                                     # noqa: E402

ERROR_LOG: list[str] = []


def install_log_sinks() -> None:
    """(Re)install the harness sinks. gateway.api.main calls logger.remove() at
    import, which silently drops them -- so this runs again once the gateway is
    serving, or ERROR-level evidence would never be captured."""
    logger.remove()
    logger.add(sys.stderr, level="WARNING")
    logger.add(lambda m: ERROR_LOG.append(str(m)), level="ERROR")


install_log_sinks()


# --------------------------------------------------------------------------- #
# shell + system set-up
# --------------------------------------------------------------------------- #
def sh(cmd: list[str], check: bool = True, input: str | None = None,
       timeout: float = 30) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, text=True, capture_output=True, input=input,
                       timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} -> rc={p.returncode}: {p.stderr.strip()[:400]}")
    return p


def init_softhsm(provision_ca: bool = True) -> dict:
    sh(["softhsm2-util", "--init-token", "--free", "--label", HSM_LABEL,
        "--pin", HSM_PIN, "--so-pin", "5678"])
    out = {"module": SOFTHSM_LIB, "token": HSM_LABEL,
           "version": sh(["softhsm2-util", "--version"]).stdout.strip()}
    if provision_ca:
        out["ca_import"] = provision_lab_ca()
    return out


def provision_lab_ca() -> str:
    """The lab's one-time CA import (what deployment/ca/ca.sh import-once does
    for the real token): the THROWAWAY lab intermediate goes into the token,
    then gateway start-up finds it there. Start-up itself never reads a key."""
    from core.hsm.hsm_interface import HSMInterface
    from core.zerotrust.ca_signer import CA_HSM_LABEL, import_ca_key_once
    hsm = HSMInterface(pkcs11_lib_path=SOFTHSM_LIB, token_label=HSM_LABEL, pin=HSM_PIN)
    hsm.connect()
    try:
        if hsm.find_key(CA_HSM_LABEL) is not None:
            return "already-held"
        import_ca_key_once(hsm, (PKI / "intermediate.key").read_bytes(),
                           PKI / "intermediate.crt", PKI / "ca-chain.crt")
        return "imported"
    finally:
        hsm.disconnect()


BR0_MAC = "02:5a:74:00:01:01"   # locally administered, fixed for the run
#: R2 item 1 switch. ON (the fix): br0 is created with BR0_MAC and every port
#: attach asserts it did not move. OFF: br0 is created unpinned -- the
#: pre-1a715f8 behaviour -- kept ONLY for the ARP mutation control.
FIX_BRIDGE_MAC = True


def make_bridge(fix_bridge_mac: bool = True) -> None:
    """Create br0 with the gateway's device-side address. Pinned when
    *fix_bridge_mac*; unpinned, a Linux bridge takes the lowest MAC of its
    ports, so attaching (or deleting) a random-MAC veth re-addresses the gateway
    and devices that already cached 10.0.1.1 go dark (the b24cf69 / 3b341e7
    readiness FAILs; captured in 522def7 run 5: neigh 16:68:e4.. vs br0 06:04:63..)."""
    global FIX_BRIDGE_MAC
    FIX_BRIDGE_MAC = fix_bridge_mac
    sh(["ip", "link", "add", "br0", *(["address", BR0_MAC] if fix_bridge_mac else []),
        "type", "bridge"])
    sh(["ip", "addr", "add", f"{GW_DEV_IP}/16", "dev", "br0"])
    sh(["ip", "link", "set", "br0", "up"])


def setup_network(fix_bridge_mac: bool = True) -> dict:
    sh(["sysctl", "-w", "net.ipv4.ip_forward=1"])
    make_bridge(fix_bridge_mac)
    sh(["nft", "-f", "-"], input=(
        "table ip ztnat {\n"
        "  chain post { type nat hook postrouting priority 100; "
        "ip saddr 10.0.0.0/16 oifname \"eth0\" masquerade; }\n}\n"))
    return {"bridge": "br0", "bridge_mac": _br0_mac(), "gateway_device_side": GW_DEV_IP,
            "fix_bridge_mac": fix_bridge_mac,
            "nat": "masquerade 10.0.0.0/16 -> eth0"}


def token_objects() -> list[dict]:
    """INDEPENDENT read of the SoftHSM token: pkcs11-tool, its own session."""
    out = sh(["pkcs11-tool", "--module", SOFTHSM_LIB, "--token-label", HSM_LABEL,
              "--login", "--pin", HSM_PIN, "--list-objects"]).stdout
    objs, cur = [], None
    for line in out.splitlines():
        if not line.startswith(" ") and "Object;" in line:
            cur = {"kind": line.split("Object;")[0].strip()}
            objs.append(cur)
        elif cur is not None and ":" in line:
            k, v = line.strip().split(":", 1)
            cur[k.strip().lower()] = v.strip().strip('"')
    return objs


def in_quarantine_set(ruleset_text: str, ip: str) -> bool:
    """Independent TEXT read-back: is ``ip`` listed in the elements of the
    gateway's @zt_quarantine set in ``nft list ruleset``?"""
    import re as _re
    m = _re.search(r"set zt_quarantine \{(.*?)\n\s*\}", ruleset_text, _re.S)
    if not m:
        return False
    em = _re.search(r"elements = \{([^}]*)\}", m.group(1), _re.S)
    return bool(em) and ip in {e.strip() for e in em.group(1).split(",")}


def token_ids_for(label: str) -> set[str]:
    return {o.get("id", "").lower() for o in token_objects() if o.get("label") == label}


# --------------------------------------------------------------------------- #
# the gateway
# --------------------------------------------------------------------------- #
class Gateway:
    def __init__(self):
        from models.robustness import live_traffic_run as L
        self.L = L
        self.front_end = L.arm_front_end()             # registry, asserted live
        from gateway.api import dependencies as deps
        from gateway import startup
        self.deps, self.startup = deps, startup
        self.enforcer = deps.get_net_enforcer()
        self.enforcer.ensure_table()
        self.summary = startup.bootstrap()
        mon = startup.start_monitoring([])
        if not mon.get("pipeline"):
            raise RuntimeError(f"start_monitoring failed: {mon}")
        self.pipe = startup.get_monitoring_pipeline()
        self.engine = deps.get_inference_engine()
        if getattr(self.engine, "_backend", None) is None:
            self.engine.load_model()
        self.fe = deps.get_feature_extractor()
        self.resp = deps.get_response_engine()
        self.trust = deps.get_trust_states()
        self.auth = deps.get_auth_engine()
        self.policy = deps.get_policy_engine()
        self.identity = deps.get_identity_manager()
        self.puf = deps.get_puf_registry()
        self.schr = deps.get_schr_service()
        self.r2store = deps.get_r2_store()
        self.keys = deps.get_key_manager()
        self.seg = deps.get_micro_seg()
        self.sla = deps.get_sla_monitor()
        self.registry = deps.get_device_registry()
        self.gain = self.fe.raw_frontend.gain
        self.preds: list = []
        self._next_ts: dict[str, float] = {}
        self.last_ts: dict[str, float] = {}
        L.tap_predictions(self.engine, self.preds)

    def serve(self) -> dict:
        import uvicorn
        from gateway.api.main import app
        from gateway.api.mqtt_auth import app as mqtt_app
        broker_side_ip = socket.gethostbyname("gateway")

        def run(application, host, port, **ssl):
            server = uvicorn.Server(uvicorn.Config(
                application, host=host, port=port, log_level="warning", **ssl))
            server.install_signal_handlers = lambda: None
            threading.Thread(target=server.run, daemon=True).start()

        run(app, "0.0.0.0", 8443, ssl_certfile=str(PKI / "gateway.crt"),
            ssl_keyfile=str(PKI / "gateway.key"))
        run(mqtt_app, broker_side_ip, 8081)
        for host, port in ((GW_DEV_IP, 8443), (broker_side_ip, 8081), ("broker", 8883)):
            deadline = time.time() + 60
            while not _tcp_ok(host, port):
                if time.time() > deadline:
                    raise RuntimeError(f"{host}:{port} never came up")
                time.sleep(0.2)
        return {"https_api": f"{GW_DEV_IP}:8443 (TLS)",
                "mqtt_auth_backend": f"{broker_side_ip}:8081 (broker side only)",
                "broker": f"broker:8883 ({socket.gethostbyname('broker')})"}

    # ------------------------------------------------------------- traces
    def feed(self, device_id: str, windows: np.ndarray, stop=None,
             new_capture: bool = True, capture_start: float | None = None) -> int:
        """Serve windows through the REAL pipeline. Returns windows served.

        Every window carries its CAPTURE timestamp (``capture_ts``): window s
        of a capture ends at start + (s*64 + 128) samples of the v84 sample
        clock (711.6 ms per 2048 samples). ``capture_start`` is the recorded
        campaign start (fresh host-link captures); without one the device's
        capture clock runs on contiguously from its previous window (old
        captures carry no timestamp: labelled CONTIGUOUS capture time)."""
        if new_capture:
            self.pipe.begin_capture(device_id)
        if capture_start is not None:
            nxt = capture_start + WIN_LEN * SAMPLE_S
        else:
            nxt = self._next_ts.get(device_id, time.time())
        for i, row in enumerate(windows):
            self._next_ts[device_id] = nxt + WIN_STRIDE * SAMPLE_S
            self.pipe.process_trace(SimpleNamespace(
                device_id=device_id, samples=np.asarray(row, dtype=np.float32),
                capture_ts=nxt))
            self.last_ts[device_id] = nxt
            nxt += WIN_STRIDE * SAMPLE_S
            if stop is not None and stop():
                return i + 1
        return len(windows)


def _tcp_ok(host, port) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# devices
# --------------------------------------------------------------------------- #
def _br0_mac() -> str:
    return Path("/sys/class/net/br0/address").read_text().strip()


#: br0's MAC before/after every veth attach (diagnostic for the readiness FAILs)
BR0_MAC_LOG: list[dict] = []


def attach_port(idx: int, ns: str, ip: str, label: str) -> dict:
    """netns *ns* behind br0 on veth va<idx>/vb<idx>, address *ip*, default
    route via the gateway. Logs br0's MAC around the attach; with the fix ON a
    moved MAC raises."""
    a, b = f"va{idx}", f"vb{idx}"
    sh(["ip", "netns", "add", ns])
    sh(["ip", "link", "add", a, "type", "veth", "peer", "name", b])
    mac_before = _br0_mac()
    sh(["ip", "link", "set", a, "master", "br0"])
    BR0_MAC_LOG.append({"device": label, "veth": a, "before": mac_before,
                        "after": _br0_mac(),
                        "veth_mac": Path(f"/sys/class/net/{a}/address").read_text().strip()})
    if FIX_BRIDGE_MAC and BR0_MAC_LOG[-1]["after"] != BR0_MAC:
        raise RuntimeError(f"br0 MAC moved on attaching {a}: {BR0_MAC_LOG[-1]}")
    sh(["ip", "link", "set", a, "up"])
    sh(["ip", "link", "set", b, "netns", ns])
    sh(["ip", "-n", ns, "addr", "add", f"{ip}/16", "dev", b])
    sh(["ip", "-n", ns, "link", "set", b, "up"])
    sh(["ip", "-n", ns, "link", "set", "lo", "up"])
    sh(["ip", "-n", ns, "route", "add", "default", "via", GW_DEV_IP])
    hosts = Path("/etc/netns") / ns
    hosts.mkdir(parents=True, exist_ok=True)
    (hosts / "hosts").write_text(
        f"127.0.0.1 localhost\n{socket.gethostbyname('broker')} broker\n"
        f"{GW_DEV_IP} gateway\n")
    return BR0_MAC_LOG[-1]


class Device:
    _next = 0

    def __init__(self, gw: Gateway, device_id: str):
        self.gw, self.id = gw, device_id
        self.idx = Device._next
        Device._next += 1
        self.ns = f"n{self.idx}"
        self.ip = f"10.0.{2 + self.idx // 250}.{2 + self.idx % 250}"
        self.dir = DEV_ROOT / device_id
        self.token: str | None = None
        self.serial: int | None = None

    # -- enrolment: identity (cert), session key on SoftHSM, trust record,
    #    segment + address, network namespace, then a JWT over real HTTPS.
    def enroll(self, with_token: bool = True) -> "Device":
        """R2: the device is an EMULATOR (SW-SYNTHETIC origin) with its own key
        token; enrolment, the certificate (against an enrolment proof) and the
        first SCHR all go through the production verifier."""
        from hw_sim.emulated_device import EmulatedDevice, config_digest
        gw = self.gw
        self.dir.mkdir(parents=True, exist_ok=True)
        birth = EmulatedDevice.manufacture(self.id)
        self.emu = birth.device
        gw.puf.enrol(birth.bundle)
        self.config_digest = config_digest(self.id, "00" * 32, {"r1": True})
        gw.r2store.register_config(self.id, self.config_digest.hex())
        gw.schr.track(self.id)
        (self.dir / "key.pem").write_bytes(self.emu.private_key_pem())
        proof = self.emu.enrolment_proof(gw.puf.challenge(self.id, "enrol"))
        cert = gw.identity.issue_device_certificate(
            self.id, self.emu.public_key_pem(), proof, validity_days=30)
        self.serial = cert.serial
        (self.dir / "cert.pem").write_bytes(cert.cert_pem)
        gw.keys.provision_session_key(self.id)
        gw.registry.enroll(self.id, device_class="nexys_a7", cert_thumbprint=cert.thumbprint)
        gw.policy.register_device(self.id, "temperature_sensor")
        gw.trust.enroll(self.id, cert.serial)
        gw.seg.assign_device(self.id, "segment_sensor")
        gw.seg.set_device_ip(self.id, self.ip)
        self._netns()
        self.ready = self.wait_ready()
        if with_token:
            self.token = self.fetch_token()
        return self

    def _netns(self) -> None:
        attach_port(self.idx, self.ns, self.ip, self.id)

    def wait_ready(self, deadline_s: float = 30.0) -> dict:
        """Readiness probe: block until this netns reaches BOTH the broker
        (broker:8883) and the gateway API (gateway:8443) over TCP, so a cold
        Docker start can't surface as a check-time timeout. Raises if not
        ready within the deadline, so the run fails loudly as a harness error."""
        t0, attempts, last = time.perf_counter(), 0, {}
        while time.perf_counter() - t0 < deadline_s:
            attempts += 1
            last = {"broker": self.probe("tcp", host="broker", port=8883, timeout=1.0),
                    "gateway": self.probe("tcp", host=GW_DEV_IP, port=8443, timeout=1.0)}
            if all(v.get("connected") for v in last.values()):
                return {"ready": True, "attempts": attempts,
                        "ms": round((time.perf_counter() - t0) * 1e3, 1)}
            time.sleep(0.25)
        diag = {"ns": self.net_diag(), "br0_mac_now": _br0_mac(),
                "br0_mac_log": BR0_MAC_LOG,
                "host_neigh": sh(["ip", "neigh"], check=False).stdout[-3000:],
                "bridge_fdb": sh(["bridge", "fdb", "show", "br", "br0"],
                                 check=False).stdout[-3000:],
                "bridge_links": sh(["bridge", "link"], check=False).stdout[-2000:],
                "nft": sh(["nft", "list", "ruleset"], check=False).stdout[-4000:]}
        raise RuntimeError(f"{self.id} netns {self.ns} not ready after "
                           f"{deadline_s}s ({attempts} attempts): {last} "
                           f"DIAG={json.dumps(diag)}")

    def net_diag(self) -> dict:
        """Namespace-side network state, captured when a probe fails."""
        def run(*a):
            p = self.in_ns(list(a), timeout=10)
            return (p.stdout or p.stderr).strip()[-2000:]
        return {"addr": run("ip", "-br", "addr"), "route": run("ip", "route"),
                "neigh": run("ip", "neigh"), "link": run("ip", "-s", "link"),
                "host_link": sh(["ip", "-d", "link", "show", f"va{self.idx}"],
                                check=False).stdout.strip()[-1500:],
                "retry_tcp": self.probe("tcp", host="broker", port=8883, timeout=2.0)}

    def remove_netns(self) -> None:
        sh(["ip", "netns", "del", self.ns], check=False)
        shutil.rmtree(Path("/etc/netns") / self.ns, ignore_errors=True)

    def in_ns(self, args: list[str], timeout: float = 20) -> subprocess.CompletedProcess:
        return sh(["ip", "netns", "exec", self.ns, *args], check=False, timeout=timeout)

    def probe(self, name: str, **kw) -> dict:
        p = self.in_ns([sys.executable, "-m", "deployment.r1.probes", name,
                        json.dumps(kw)], timeout=30)
        if p.returncode != 0:
            return {"probe_error": p.stderr.strip()[-400:]}
        return json.loads(p.stdout.strip().splitlines()[-1])

    # -- device-side actions over the real network
    def report_schr(self) -> None:
        """The device reports a valid SCHR (nonce -> signed record -> verifier)."""
        from tests.r2_support import sample_windows
        nonce = self.gw.schr.challenge(self.id)
        res = self.gw.schr.submit(self.emu.schr_frame(
            nonce, self.config_digest, sample_windows(self.idx)))
        if not res.accepted:
            raise RuntimeError(f"{self.id} SCHR rejected: {res.reason}")

    def _post(self, path: str, payload: dict) -> dict:
        body = self.dir / "post.json"
        body.write_text(json.dumps(payload))
        p = self.in_ns(["curl", "-sS", "--max-time", "10", "--cacert", str(PKI / "ca.crt"),
                        "-H", "Content-Type: application/json", "-d", f"@{body}",
                        f"https://{GW_DEV_IP}:8443{path}"])
        if p.returncode != 0:
            raise RuntimeError(f"{self.id} POST {path} failed: {p.stderr}")
        return json.loads(p.stdout)

    def fetch_token(self) -> str:
        """Report an SCHR, then authenticate over the real network: challenge ->
        PUF proof (computed by the emulated device) -> /auth/device."""
        self.report_schr()
        cert_pem = (self.dir / "cert.pem").read_bytes()
        nonce = bytes.fromhex(self._post("/api/v1/auth/challenge",
                                         {"device_id": self.id})["nonce"])
        out = self._post("/api/v1/auth/device", {
            "device_id": self.id, "cert_pem": cert_pem.decode(),
            "puf_nonce": nonce.hex(),
            "puf_response": self.emu.puf_proof(cert_pem, nonce).hex()})
        if "access_token" not in out:
            raise RuntimeError(f"{self.id} authentication refused: {out}")
        return out["access_token"]

    def http(self, path: str, token: str | None = None) -> int:
        tok = token if token is not None else self.token
        p = self.in_ns(["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
                        "--max-time", "6", "--cacert", str(PKI / "ca.crt"),
                        "-H", f"Authorization: Bearer {tok}",
                        f"https://{GW_DEV_IP}:8443{path}"])
        return int(p.stdout or 0)

    def broker_tcp(self) -> dict:
        return self.probe("tcp", host="broker", port=8883, timeout=2.0)

    def mqtt(self, token: str | None = None, from_gateway: bool = False,
             cert: Path | None = None) -> dict:
        args = dict(host="broker", port=8883, ca=str(PKI / "ca.crt"),
                    cert=str(cert or self.dir / "cert.pem"), key=str(self.dir / "key.pem"),
                    client_id=self.id, username=self.id,
                    password=token if token is not None else self.token)
        if from_gateway:
            from deployment.r1.probes import mqtt_connect
            return mqtt_connect(**args)
        return self.probe("mqtt_connect", **args)

    def mqtt_session(self, publish_topic: str, subscribe_topic: str) -> dict:
        return self.probe("mqtt_session", host="broker", port=8883,
                          ca=str(PKI / "ca.crt"), cert=str(self.dir / "cert.pem"),
                          key=str(self.dir / "key.pem"), client_id=self.id,
                          username=self.id, password=self.token,
                          publish_topic=publish_topic, subscribe_topic=subscribe_topic)

    def tls_cert_probe(self) -> dict:
        """mTLS with THIS device's cert from the gateway side (not isolated),
        no MQTT credentials: TLS accepted => CONNACK rc 5; cert revoked =>
        refused AT THE TLS LAYER."""
        from deployment.r1.probes import mqtt_connect
        return mqtt_connect(host="broker", port=8883, ca=str(PKI / "ca.crt"),
                            cert=str(self.dir / "cert.pem"), key=str(self.dir / "key.pem"),
                            client_id=f"{self.id}-tlsprobe", timeout=3.0)

    # -- gateway-side state reads
    @property
    def state(self) -> str:
        return self.gw.trust.state(self.id).value

    def nft_rules(self) -> list[dict]:
        return self.gw.enforcer.device_rules(self.id)

    def policy(self, action: str) -> dict:
        return self.gw.policy.evaluate(self.id, action,
                                       {"trust_level": "hardware"}).to_dict()


SENSITIVE = "subscribe:config/sensors/{id}"
PLAIN = "publish:sensors/{id}/temperature"


# --------------------------------------------------------------------------- #
# inputs
# --------------------------------------------------------------------------- #
def benign_corpus(L) -> dict:
    """ALL recorded MEASURED-HW benign captures, de-duplicated by content,
    admissibility-filtered by the project's unrelaxed census bar. Every capture
    must carry the (serial, bitstream) pair whose registered transform is the
    one the live extractor was armed with; otherwise the run is refused."""
    from core.sidechannel import feature_extractor as fx
    armed = fx.lookup_calibration(L.BOARD_SERIAL, L.BITSTREAM_SHA256)
    dirs = ["live_traffic_runs", "p2_fp_runs", "p5_live_runs", "factor3_runs"]
    seen: dict[str, Path] = {}
    per_dir, rejected = {}, []
    for d in dirs:
        paths = sorted((REPO / "vlsi" / "reports" / d).glob("run*.csv"))
        per_dir[d] = len(paths)
        for p in paths:
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            if h in seen:
                continue
            adm = L.admissible(p)
            if not adm.get("admissible"):
                rejected.append({"capture": f"{d}/{p.name}", **adm})
                continue
            fx.frontend_for_capture(p, calibration_path=armed)    # raises if not
            seen[h] = p
    caps = sorted(seen.values(), key=lambda p: (p.parent.name, p.name))
    return {"paths": caps, "files_per_dir": per_dir,
            "n_unique_admissible": len(caps), "rejected": rejected}


def attack_windows(L, gain: float, capture: Path, seed: int) -> np.ndarray:
    """SW-SYNTHETIC: the training DPA signature (real_trace_ood.superimpose_dpa)
    mapped into the board's RAW units (delta / front-end gain), superimposed on
    a RECORDED benign capture. After the live front-end it equals training DPA
    on the real substrate."""
    from models.robustness import real_trace_ood as rto
    W = L.windows_from_capture(capture)
    delta = rto.superimpose_dpa(np.zeros_like(W), np.random.default_rng(seed))
    return W + delta / gain


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def pct(xs: list[float]) -> dict:
    a = np.asarray(xs, dtype=float)
    return {"n": int(a.size), "p50": round(float(np.percentile(a, 50)), 3),
            "p95": round(float(np.percentile(a, 95)), 3),
            "p99": round(float(np.percentile(a, 99)), 3),
            "max": round(float(a.max()), 3), "mean": round(float(a.mean()), 3)}


def cp_upper(k: int, n: int, alpha: float = 0.05) -> float:
    """One-sided 95% Clopper-Pearson upper bound (k=0: 1 - alpha**(1/n))."""
    from scipy.stats import beta
    return 1.0 if k >= n else float(beta.ppf(1 - alpha, k + 1, n - k))


def check(results: dict, name: str, ok: bool, tier: str, /, **evidence) -> bool:
    results[name] = {"pass": bool(ok), "tier": tier, "evidence": evidence}
    print(f"[r1] {'PASS' if ok else 'FAIL'} {name}", flush=True)
    return bool(ok)


def until_state(dev: Device, *states: str):
    return lambda: dev.state in states


def crl_serials() -> list[int]:
    from cryptography import x509
    return [r.serial_number for r in x509.load_pem_x509_crl((PKI / "crl.pem").read_bytes())]


def crl_openssl_text() -> str:
    return sh(["openssl", "crl", "-in", str(PKI / "crl.pem"), "-noout", "-text"]).stdout


def find_mocks(obj, seen=None, path="engine", depth=0) -> list[str]:
    """Walk the ResponseEngine's object graph; report any unittest.mock object."""
    from unittest import mock
    seen = seen if seen is not None else set()
    if id(obj) in seen or depth > 4:
        return []
    seen.add(id(obj))
    if isinstance(obj, mock.NonCallableMock):
        return [path]
    hits = []
    for k, v in list(getattr(obj, "__dict__", {}).items()):
        if isinstance(v, (str, bytes, int, float, bool, type(None))):
            continue
        if isinstance(v, (list, tuple, set)) or isinstance(v, dict):
            continue
        hits += find_mocks(v, seen, f"{path}.{k}", depth + 1)
    return hits


# --------------------------------------------------------------------------- #
# the run
# --------------------------------------------------------------------------- #
def main() -> int:
    R: dict = {"meta": {"started": time.time(), "git_sha": os.environ.get("ZT_R1_GIT_SHA"),
                        "python": sys.version, "deployed_flags": DEPLOYED_FLAGS,
                        "r1_env": {k: v for k, v in R1_ENV.items() if "PIN" not in k}},
               "checks": {}, "latency": {}, "benign": {}, "negative_controls": {},
               "not_done": {}}
    C = R["checks"]
    try:
        R["meta"]["softhsm"] = init_softhsm()
        R["meta"]["network"] = setup_network()
        gw = Gateway()
        gw.resp._crl_defer = CRL_DEFER == "on"        # harness-only, see R3 A/B
        R["meta"]["crl_defer"] = CRL_DEFER
        R["meta"]["latency_runs"] = LATENCY_RUNS
        R["meta"]["front_end"] = {k: v for k, v in gw.front_end.items() if k != "status"}
        R["meta"]["serving"] = gw.serve()
        # NO re-install here: the gateway no longer removes other handlers on
        # import (fix round item 6); log_sink_survives_gateway_import proves it.
        R["meta"]["bootstrap"] = gw.summary
        run_checks(gw, R, C)
    except Exception as exc:                                   # noqa: BLE001
        # Not a swallow: the harness's own crash is RECORDED as a failed run
        # and the exit code says so. (Harness, not core/ or gateway/.)
        R["harness_error"] = f"{type(exc).__name__}: {exc}"
        R["harness_traceback"] = traceback.format_exc()
        print(R["harness_traceback"], flush=True)
    R["meta"]["finished"] = time.time()
    R["br0_mac_log"] = BR0_MAC_LOG
    R["error_log_lines"] = ERROR_LOG[-200:]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "verify_r1_raw.json").write_text(json.dumps(R, indent=1, default=str))
    print(f"[r1] wrote {OUT / 'verify_r1_raw.json'}", flush=True)
    return 0 if "harness_error" not in R else 3


def run_checks(gw: Gateway, R: dict, C: dict) -> None:
    from core.ai_defense.response_engine import EnforcementError, ResponseEngine
    from core.ai_defense.sla_monitor import SLAMonitor
    from core.hsm.key_manager import KeyManager
    from core.zerotrust.auth_engine import AuthEngine
    from core.zerotrust.consensus import ConsensusTracker
    from core.zerotrust.crl_publisher import CRLPublisher
    from core.zerotrust.identity_manager import IdentityManager
    from core.zerotrust.micro_seg import MicroSegmentation
    from core.zerotrust.net_enforcer import NftEnforcer
    from core.zerotrust.policy_engine import PolicyEngine
    from core.zerotrust import trust_state as ts
    from core.zerotrust.trust_state import IllegalTransition, TrustStateMachine

    L = gw.L
    corpus = benign_corpus(L)
    caps = corpus["paths"]
    R["inputs"] = {"benign_files_per_dir": corpus["files_per_dir"],
                   "benign_unique_admissible_captures": corpus["n_unique_admissible"],
                   "benign_rejected": corpus["rejected"],
                   "attack": "SW-SYNTHETIC: training DPA (superimpose_dpa) / front-end "
                             "gain, on RECORDED benign captures",
                   "front_end_gain": gw.gain}

    # ------------------------------------------------------ log handlers (item 6)
    n0 = len(ERROR_LOG)
    logger.error("r1-log-sink-probe: an external ERROR sink must survive the gateway import")
    check(C, "log_sink_survives_gateway_import",
          "gateway.api.main" in sys.modules
          and any("r1-log-sink-probe" in m for m in ERROR_LOG[n0:]),
          "SW-MEASURED", gateway_main_imported="gateway.api.main" in sys.modules,
          harness_sink_reinstalled_after_serve=False,
          captured=[m for m in ERROR_LOG[n0:] if "r1-log-sink-probe" in m][:1])

    # ------------------------------------------------------ G runtime types
    e = gw.resp
    real = {"key_manager": (e._keys, KeyManager), "policy_engine": (e._policy, PolicyEngine),
            "auth_engine": (e._auth, AuthEngine), "micro_seg": (e._seg, MicroSegmentation),
            "net_enforcer": (e.net_enforcer, NftEnforcer),
            "identity_manager": (e.identity_manager, IdentityManager),
            "crl_publisher": (e.crl_publisher, CRLPublisher),
            "sla_monitor": (e.sla_monitor, SLAMonitor),
            "trust_states": (e.trust_states, TrustStateMachine),
            "consensus": (e.consensus, ConsensusTracker)}
    types = {k: f"{type(o).__module__}.{type(o).__qualname__}" for k, (o, _) in real.items()}
    exact = {k: type(o) is cls for k, (o, cls) in real.items()}
    shared = {"pipeline_response_engine_is_gateway_singleton": gw.pipe._response is e,
              "pipeline_consensus_is_engine_consensus": gw.pipe._consensus is e.consensus,
              "policy_trust_is_engine_trust": gw.policy._trust is e.trust_states,
              "auth_trust_is_engine_trust": gw.auth._trust is e.trust_states}
    mocks = find_mocks(e) + find_mocks(gw.pipe, path="pipeline")
    hsm_backend = gw.keys.hsm.backend
    check(C, "runtime_real_collaborators",
          all(exact.values()) and all(shared.values()) and not mocks
          and hsm_backend == "native-pkcs11" and type(e) is ResponseEngine,
          "SW-MEASURED", types=types, exact_type=exact, shared=shared,
          mock_objects_found=mocks, hsm_backend=hsm_backend,
          response_engine=f"{type(e).__module__}.{type(e).__qualname__}")

    # ------------------------------------------------------ broker hardening
    probe_dev = Device(gw, "r1-broker-probe").enroll()
    from deployment.r1.probes import mqtt_connect, tcp
    b = {"from_device_ns": {p: probe_dev.probe("tcp", host="broker", port=p, timeout=2.0)
                            for p in (1883, 9001)},
         "from_gateway_ns": {p: tcp("broker", p, 2.0) for p in (1883, 9001)},
         "anonymous_8883_valid_cert_no_credentials": mqtt_connect(
             host="broker", port=8883, ca=str(PKI / "ca.crt"),
             cert=str(probe_dev.dir / "cert.pem"), key=str(probe_dev.dir / "key.pem"),
             client_id="anon"),
         "no_client_cert_8883": mqtt_connect(host="broker", port=8883,
                                             ca=str(PKI / "ca.crt"), cert=None, key=None,
                                             client_id="nocert", username=probe_dev.id,
                                             password=probe_dev.token),
         "valid_mtls_and_jwt_8883": probe_dev.mqtt()}
    check(C, "broker_hardened",
          not any(v["connected"] for v in b["from_device_ns"].values())
          and not any(v["connected"] for v in b["from_gateway_ns"].values())
          and not b["anonymous_8883_valid_cert_no_credentials"]["accepted"]
          and not b["no_client_cert_8883"]["accepted"]
          and b["valid_mtls_and_jwt_8883"].get("accepted") is True,
          "SW-MEASURED", **b,
          config=(REPO / "deployment/r1/mosquitto.r1.conf").read_text())

    # ------------------------------------------------------ main scenario A
    A = Device(gw, "r1-dev-a").enroll()
    pre = {"state": A.state, "broker_tcp": A.broker_tcp(),
           "http_verify": A.http("/api/v1/auth/verify"),
           "http_protected": A.http("/api/v1/monitoring/sla"),
           "mqtt": A.mqtt(),
           "mqtt_session_plain_pub_sensitive_sub": A.mqtt_session(
               f"sensors/{A.id}/temperature", f"config/sensors/{A.id}"),
           "policy_sensitive": A.policy(SENSITIVE.format(id=A.id)),
           "policy_plain": A.policy(PLAIN.format(id=A.id)),
           "session_key_ids_on_token": sorted(token_ids_for(f"session-{A.id}")),
           "risk": gw.trust.get(A.id).risk_score,
           "credential_lifetime_s": gw.trust.credential_lifetime_s(A.id),
           "nft_rules": A.nft_rules()}
    jtis_before = gw.auth.device_jtis(A.id)
    attackA = attack_windows(L, gw.gain, caps[0], seed=101)
    served = gw.feed(A.id, attackA, stop=until_state(A, "DEGRADED", "QUARANTINED"))
    degraded = {"windows_to_degraded": served, "state": A.state,
                "policy_sensitive": A.policy(SENSITIVE.format(id=A.id)),
                "policy_plain": A.policy(PLAIN.format(id=A.id)),
                "credential_lifetime_s": gw.trust.credential_lifetime_s(A.id),
                "http_verify_token_younger_than_cap": A.http("/api/v1/auth/verify"),
                "verdict": gw.pipe.last_response(A.id).verdict}
    check(C, "degraded_effects",
          degraded["state"] == "DEGRADED"
          and not degraded["policy_sensitive"]["allow"] and degraded["policy_plain"]["allow"]
          and degraded["credential_lifetime_s"] == gw.trust.config.credential_lifetime_s["DEGRADED"],
          "SW-MEASURED (loop) / SW-SYNTHETIC (detection)", **degraded)
    served2 = gw.feed(A.id, attackA[served:], stop=until_state(A, "QUARANTINED"),
                      new_capture=False)
    resA = gw.pipe.last_response(A.id)
    rules = A.nft_rules()
    ids_after = token_ids_for(f"session-{A.id}")
    post = {"windows_to_quarantined": served + served2, "state": A.state,
            "response": resA.to_dict() if hasattr(resA, "to_dict") else str(resA),
            "jwt_jtis_blacklisted": all(gw.auth.is_jti_revoked(j) for j in jtis_before),
            "http_verify_old_token": A.http("/api/v1/auth/verify"),
            "http_protected_old_token": A.http("/api/v1/monitoring/sla"),
            "mgmt_path_tcp_8443_from_device": A.probe("tcp", host=GW_DEV_IP, port=8443),
            "mqtt_old_jwt_from_gateway_side": A.mqtt(from_gateway=True),
            "broker_tcp_from_device_ns": A.broker_tcp(),
            "policy_sensitive": A.policy(SENSITIVE.format(id=A.id)),
            "policy_plain": A.policy(PLAIN.format(id=A.id)),
            "nft_device_rules_readback": rules,
            "nft_list_ruleset": gw.enforcer.ruleset_text(),
            "session_key_ids_before": pre["session_key_ids_on_token"],
            "session_key_ids_after": sorted(ids_after),
            "hsm_list_keys_session": [k for k in gw.keys.hsm.list_keys()
                                      if k["label"] == f"session-{A.id}"],
            "risk_before": pre["risk"], "risk_after": gw.trust.get(A.id).risk_score,
            "side_channel_term": gw.trust.get(A.id).side_channel_term,
            "serial_in_crl": A.serial in crl_serials()}
    check(C, "pre_quarantine_baseline",
          pre["state"] == "TRUSTED" and pre["broker_tcp"]["connected"]
          and pre["http_verify"] == 200 and pre["mqtt"].get("accepted") is True
          and pre["policy_sensitive"]["allow"] and pre["policy_plain"]["allow"]
          and len(pre["session_key_ids_on_token"]) == 1 and not pre["nft_rules"],
          "SW-MEASURED", **pre)
    check(C, "quarantine_trust_level_changed", post["state"] == "QUARANTINED",
          "SW-MEASURED (loop) / SW-SYNTHETIC (detection)", state=post["state"],
          history=gw.trust.get(A.id).history, windows=post["windows_to_quarantined"])
    check(C, "quarantine_jwt_rejected",
          post["jwt_jtis_blacklisted"] and post["http_verify_old_token"] in (401, 403)
          and post["http_protected_old_token"] in (401, 403)
          and post["mgmt_path_tcp_8443_from_device"].get("connected") is True
          and post["mqtt_old_jwt_from_gateway_side"].get("accepted") is False
          and post["mqtt_old_jwt_from_gateway_side"].get("layer") == "mqtt",
          "SW-MEASURED", **{k: post[k] for k in (
              "jwt_jtis_blacklisted", "http_verify_old_token", "http_protected_old_token",
              "mgmt_path_tcp_8443_from_device", "mqtt_old_jwt_from_gateway_side")})
    check(C, "quarantine_policy_deny",
          not post["policy_sensitive"]["allow"] and not post["policy_plain"]["allow"],
          "SW-MEASURED", policy_sensitive=post["policy_sensitive"],
          policy_plain=post["policy_plain"])
    check(C, "quarantine_network_isolation",
          pre["broker_tcp"]["connected"] and not post["broker_tcp_from_device_ns"]["connected"]
          and len(rules) == 4 and in_quarantine_set(post["nft_list_ruleset"], A.ip),
          "SW-MEASURED", device_ip=A.ip,
          device_ip_in_quarantine_set=in_quarantine_set(post["nft_list_ruleset"], A.ip),
          broker_tcp_before=pre["broker_tcp"],
          broker_tcp_after=post["broker_tcp_from_device_ns"],
          nft_device_rules_readback=rules, nft_list_ruleset=post["nft_list_ruleset"])
    check(C, "quarantine_session_key_rotated",
          len(ids_after) == 1 and not (set(pre["session_key_ids_on_token"]) & ids_after),
          "SW-MEASURED", before=pre["session_key_ids_on_token"], after=sorted(ids_after),
          hsm_list_keys=post["hsm_list_keys_session"])
    check(C, "quarantine_risk_has_side_channel_term",
          post["risk_after"] > post["risk_before"] and post["side_channel_term"] == 1.0,
          "SW-MEASURED", risk_before=post["risk_before"], risk_after=post["risk_after"],
          side_channel_term=post["side_channel_term"])
    check(C, "quarantine_does_not_touch_crl", not post["serial_in_crl"], "SW-MEASURED",
          note="Section K scope note 1: CRL belongs to REVOKED")

    # no automatic restore: a benign run after QUARANTINED
    nb = sum(gw.feed(A.id, L.windows_from_capture(c)) for c in caps[1:4])
    check(C, "no_automatic_restore", A.state == "QUARANTINED", "SW-MEASURED",
          benign_windows_after_quarantine=nb, state=A.state)

    # idempotency (QUARANTINED): 10 more consensus verdicts -> still ONE rule set
    v0 = gw.pipe.get_device_stats(A.id)["consensus_verdicts"]
    gw.feed(A.id, attack_windows(L, gw.gain, caps[4], seed=102),
            stop=lambda: gw.pipe.get_device_stats(A.id)["consensus_verdicts"] - v0 >= 10)
    nverd = gw.pipe.get_device_stats(A.id)["consensus_verdicts"] - v0
    check(C, "idempotent_quarantine", nverd >= 10 and len(A.nft_rules()) == 4
          and gw.trust.get(A.id).quarantine_count == 1, "SW-MEASURED",
          extra_verdicts=nverd, rules=len(A.nft_rules()),
          quarantine_count=gw.trust.get(A.id).quarantine_count)

    # explicit operator restore: re-issues credentials and logs it
    old_serial = A.serial
    restore = gw.resp.restore_device(A.id, OPERATOR, fresh_record_valid=True)
    (A.dir / "cert.pem").write_text(restore["new_cert_pem"])
    A.serial = restore["new_cert_serial"]
    A.token = A.fetch_token()
    after_restore = {"restore": {k: v for k, v in restore.items() if k != "new_cert_pem"},
                     "state": A.state, "nft_rules": A.nft_rules(),
                     "broker_tcp": A.broker_tcp(), "mqtt_new_token": A.mqtt(),
                     "http_verify_new_token": A.http("/api/v1/auth/verify"),
                     "audit": gw.trust.get(A.id).history[-1],
                     "nft_list_ruleset": gw.enforcer.ruleset_text()}
    after_restore["device_ip_in_quarantine_set"] = in_quarantine_set(
        after_restore["nft_list_ruleset"], A.ip)
    check(C, "operator_restore", after_restore["state"] == "TRUSTED"
          and not after_restore["nft_rules"]
          and after_restore["device_ip_in_quarantine_set"] is False
          and after_restore["broker_tcp"]["connected"]
          and after_restore["mqtt_new_token"].get("accepted") is True
          and after_restore["http_verify_new_token"] == 200
          and restore["new_cert_serial"] != old_serial
          and OPERATOR in after_restore["audit"]["reason"], "SW-MEASURED", **after_restore)

    # repeated quarantine -> REVOKED (Section K row 4)
    t_fed = gw.feed(A.id, attack_windows(L, gw.gain, caps[5], seed=103),
                    stop=until_state(A, "REVOKED"))
    resR = gw.pipe.last_response(A.id)
    refused = wait_broker_refuses(A)
    txt = crl_openssl_text()
    serial_hex = format(A.serial, "X")
    rev = {"windows": t_fed, "state": A.state,
           "response": resR.to_dict() if hasattr(resR, "to_dict") else str(resR),
           "crl_serials": [str(s) for s in crl_serials()],
           "openssl_crl_text_contains_serial": serial_hex in txt.replace(":", "").upper(),
           "openssl_crl_text": txt, "broker_refusal": refused,
           "session_key_ids_on_token": sorted(token_ids_for(f"session-{A.id}")),
           "hsm_list_keys_device": [k for k in gw.keys.hsm.list_keys() if A.id in k["label"]],
           "http_verify": A.http("/api/v1/auth/verify"),
           "policy_plain": A.policy(PLAIN.format(id=A.id))}
    check(C, "revoked_by_repeated_quarantine_crl_and_keys",
          rev["state"] == "REVOKED" and A.serial in crl_serials()
          and rev["openssl_crl_text_contains_serial"]
          and refused.get("refused") is True and refused["last"].get("layer") in ("tls", "tls-or-mqtt")
          and not rev["session_key_ids_on_token"] and not rev["hsm_list_keys_device"]
          and rev["http_verify"] in (401, 403) and not rev["policy_plain"]["allow"],
          "SW-MEASURED", **rev)

    # R2 follow-ups Round 4 (B): accept-good at the APPLICATION layer on the SAME broker
    # in the SAME run, right after the refusal. The production policy gives a sensor no
    # topic it may both publish and subscribe (no loopback), so the round trip is: the
    # TRUSTED sensor gets CONNACK 0, SUBACK granted on config/sensors/<id>, and PUBLISHes
    # a nonce on sensors/<id>/temperature, which an independent subscriber holding the
    # gateway_management policy (subscribe:sensors/#) receives through the broker. The
    # revoked device must never see a CONNACK.
    import os as _os
    from deployment.r1.probes import mqtt_listen_start, mqtt_roundtrip
    mon = Device(gw, "r1-app-monitor").enroll()
    gw.policy.register_device(mon.id, "gateway")
    probe_dev.token = probe_dev.fetch_token()
    nonce = _os.urandom(8).hex()
    lst = mqtt_listen_start(host="broker", port=8883, ca=str(PKI / "ca.crt"),
                            cert=str(mon.dir / "cert.pem"), key=str(mon.dir / "key.pem"),
                            client_id=mon.id, username=mon.id, password=mon.token,
                            topic=f"sensors/{probe_dev.id}/temperature")
    good = probe_dev.probe("mqtt_pub_sub_check", host="broker", port=8883,
                           ca=str(PKI / "ca.crt"), cert=str(probe_dev.dir / "cert.pem"),
                           key=str(probe_dev.dir / "key.pem"), client_id=probe_dev.id,
                           username=probe_dev.id, password=probe_dev.token,
                           sub_topic=f"config/sensors/{probe_dev.id}",
                           pub_topic=f"sensors/{probe_dev.id}/temperature", nonce_hex=nonce)
    app = {"good": good, "independent_subscriber": lst["wait"](bytes.fromhex(nonce)),
           "revoked": mqtt_roundtrip(host="broker", port=8883, ca=str(PKI / "ca.crt"),
                                     cert=str(A.dir / "cert.pem"), key=str(A.dir / "key.pem"),
                                     client_id=A.id, username=A.id, password=A.token,
                                     topic=f"sensors/{A.id}/temperature"),
           "good_state": probe_dev.state, "nonce": nonce}
    check(C, "app_accept_good_and_revoked_before_connack",
          good.get("connack_rc") == 0 and good.get("reached") == "published"
          and app["independent_subscriber"]["received_nonce"] is True
          and app["revoked"].get("connack_seen") is False
          and app["revoked"].get("roundtrip") is False
          and "REVOKED" in str(app["revoked"].get("error", "")).upper(),
          "SW-MEASURED", **app)

    # idempotency (REVOKED): 10 more verdicts -> one CRL entry, one rule set
    v0 = gw.pipe.get_device_stats(A.id)["consensus_verdicts"]
    gw.feed(A.id, attack_windows(L, gw.gain, caps[6], seed=104),
            stop=lambda: gw.pipe.get_device_stats(A.id)["consensus_verdicts"] - v0 >= 10)
    nverd = gw.pipe.get_device_stats(A.id)["consensus_verdicts"] - v0
    n_entries = sum(1 for s in crl_serials() if s == A.serial)
    check(C, "idempotent_revoked", nverd >= 10 and n_entries == 1 and len(A.nft_rules()) == 4,
          "SW-MEASURED", extra_verdicts=nverd, crl_entries_for_serial=n_entries,
          rules=len(A.nft_rules()))

    # ------------------------------------------------------ state machine both ways
    sm = state_machine_checks(gw, ts, IllegalTransition, TrustStateMachine)
    check(C, "state_machine_transitions", sm["ok"], "SW-MEASURED", **sm)

    # ------------------------------------------------------ cross-device
    cross = cross_device(gw, L, caps, prefix="r1-x")
    check(C, "cross_device_isolation", cross["ok"], "SW-MEASURED", **cross)

    # ------------------------------------------------------ E fail closed
    fc = fail_closed(gw, L, caps, EnforcementError)
    check(C, "fail_closed_nft_failure", fc["ok"], "SW-MEASURED", **fc)

    # ------------------------------------------------------ benign (MEASURED-HW input)
    fresh = fresh_benign_run(gw, L)
    R["benign"] = fresh
    check(C, "benign_no_state_change", fresh["ok"],
          "MEASURED-HW input (FRESH, host link, after A1) / SW-MEASURED loop",
          **{k: v for k, v in fresh.items() if k != "per_capture"})
    seen = benign_run(gw, L, caps, "r1-benign-seen")
    seen["label"] = "post-amendment, seen data, not gating"
    R["benign_seen_data"] = seen          # reported, NOT a check

    # ------------------------------------------------------ hold timer (capture time)
    hr = hold_timer_replay(gw, L, caps)
    R["hold_timer_replay"] = hr
    check(C, "hold_restores_after_quiet_hold_capture_time", hr["a_restore_after_quiet_hold"]["ok"],
          "SW-MEASURED (loop) / SW-SYNTHETIC (detection)", **hr["a_restore_after_quiet_hold"])
    check(C, "hold_alert_during_hold_resets_it", hr["b_alert_resets_hold"]["ok"],
          "SW-MEASURED (loop) / SW-SYNTHETIC (detection)", **hr["b_alert_resets_hold"])

    # ------------------------------------------------------ latency
    lat = latency_runs(gw, L, caps)
    lat["before_run1"] = json.loads(
        (REPO / "deployment" / "r1" / "latency_baseline_run1.json").read_text())
    R["latency"] = lat
    check(C, "latency_measured_200_runs",
          lat["quarantine_chain"]["n_runs"] >= 200 and lat["revoked_chain"]["n_runs"] >= 200,
          "SW-MEASURED", n_quarantine=lat["quarantine_chain"]["n_runs"],
          n_revoked=lat["revoked_chain"]["n_runs"])
    qt = lat["quarantine_chain"]["total_to_quarantined_ms"]
    rt = lat["revoked_chain"]["total_to_broker_refuses_ms"]
    check(C, "latency_critical_p99_under_100ms",
          lat["quarantine_chain"]["n_runs"] >= 200 and lat["revoked_chain"]["n_runs"] >= 200
          and not lat["failures"] and qt["p99"] < 100.0 and rt["p99"] < 100.0,
          "SW-MEASURED",
          target_ms=100.0, statistic="p99 over >= 200 runs; threshold unchanged, REVOKED "
          "endpoint moved by the R3 design change (refusal no longer waits on the CRL)",
          quarantine_endpoint="quarantined (after nft readback + session key rotation)",
          quarantine_p99_ms=qt["p99"], quarantine_max_ms=qt["max"],
          revoked_endpoint="broker refuses the device's CONNECT via the live check "
          "(R3; CRL-in-force reported ungated in revoked_chain.crl_after_ack)",
          revoked_p99_ms=rt["p99"], revoked_max_ms=rt["max"],
          failures=lat["failures"])
    R["sla_target"] = {"CRITICAL_ms": 100.0,
                       "quarantine_chain_p99_ms": lat["quarantine_chain"]["total_to_quarantined_ms"]["p99"],
                       "quarantine_chain_max_ms": lat["quarantine_chain"]["total_to_quarantined_ms"]["max"],
                       "revoked_chain_p99_ms": lat["revoked_chain"]["total_to_broker_refuses_ms"]["p99"]}

    # ------------------------------------------------------ SLA endpoint = real data
    x = Device(gw, "r1-sla-reader").enroll()
    p = x.in_ns(["curl", "-sS", "--max-time", "10", "--cacert", str(PKI / "ca.crt"),
                 "-H", f"Authorization: Bearer {x.token}",
                 f"https://{GW_DEV_IP}:8443/api/v1/monitoring/sla?last_n=1000000"])
    sla_http = json.loads(p.stdout)
    results = gw.sla.get_results()
    check(C, "sla_endpoint_real_data",
          sla_http["report"]["total"] == len(results) > 0
          and sla_http["report"]["failed"] == sum(r.failed for r in results) >= 1,
          "SW-MEASURED", endpoint_report=sla_http["report"],
          monitor_records=len(results), monitor_failed=sum(r.failed for r in results),
          severities=dict(Counter(r.severity for r in results)))

    # ------------------------------------------------------ G negative controls
    R["negative_controls"] = negative_controls(gw, L, caps, ts, IllegalTransition,
                                               TrustStateMachine, ConsensusTracker)
    rc = refusal_controls(gw, L, caps)
    R["negative_controls"]["revocation_off_nft_on"] = rc["a_revocation_off_nft_on"]
    R["refusal_attribution_nft_off"] = rc["b_nft_off_revocation_on"]
    check(C, "revoked_refusal_without_nft_is_live_check", rc["b_nft_off_revocation_on"]["ok"],
          "SW-MEASURED", **rc["b_nft_off_revocation_on"])
    check(C, "negative_controls_fail_when_broken",
          all(v["failed_as_expected"] for v in R["negative_controls"].values()),
          "SW-MEASURED", **{k: v["failed_as_expected"] for k, v in R["negative_controls"].items()})

    # ------------------------------------------------------ global consistency
    bad = []
    for dev_id, rec in gw.trust.all_records().items():
        n = len(gw.enforcer.device_rules(dev_id))
        if rec["state"] in ("QUARANTINED", "REVOKED") and n != 4:
            bad.append({"device": dev_id, "state": rec["state"], "rules": n})
    check(C, "no_isolated_claim_without_rule", not bad, "SW-MEASURED",
          violations=bad, devices=len(gw.trust.all_records()))

    R["not_done"] = {
        "device_side_ack": "device-side acknowledgement over the host link: NOT-DONE (R3)",
        "graded_response_levels_on_hardware": "NOT-DONE (R3)",
        "invalid_or_stale_record_producer": "NOT-DONE (R2); state-machine input tested by direct call",
        "configuration_mismatch_producer": "NOT-DONE (R2); state-machine input tested by direct call",
        "tamper_event_producer": "NOT-DONE (R10); state-machine input tested by direct call",
        "failed_unlock_limit_producer": "NOT-DONE (R10); state-machine input tested by direct call",
        "fresh_valid_record_on_restore": "operator-asserted in R1; attested record is R2",
        "keys_zeroized": "SoftHSM keys destroyed (SW-MEASURED), NOT device zeroize",
    }


# --------------------------------------------------------------------------- #
def wait_live_refusal(dev: Device, timeout_s: float = 10.0) -> dict:
    """R3 endpoint: the device's own CONNECT (its cert, username, last token) is refused
    by the broker -- at the MQTT auth layer by the live check, or earlier."""
    t0 = time.perf_counter_ns()
    attempts = 0
    while True:
        attempts += 1
        r = dev.mqtt(from_gateway=True)
        if r.get("layer") in ("mqtt", "tls", "tls-or-mqtt") and not r.get("accepted"):
            return {"refused": True, "attempts": attempts, "last": r,
                    "t_refused_ns": time.perf_counter_ns(), "t_start_ns": t0,
                    "wait_ms": (time.perf_counter_ns() - t0) / 1e6}
        if (time.perf_counter_ns() - t0) / 1e9 > timeout_s:
            return {"refused": False, "attempts": attempts, "last": r}


def refusal_reason(r: dict) -> str:
    """Why a probe was refused: TLS certificate_revoked / CONNACK rc / RST / closed / tcp."""
    if r.get("layer") == "mqtt":
        return f"connack_rc_{r.get('connack_rc')}"
    err = str(r.get("error", ""))
    if r.get("layer") == "tls":
        return "tls_certificate_revoked" if "REVOKED" in err.upper() else f"tls:{err}"
    if "Reset" in err:
        return "rst"
    if "closed by broker" in err:
        return "closed_before_connack"
    return f"{r.get('layer')}:{err}"


def wait_broker_refuses(dev: Device, timeout_s: float = 10.0) -> dict:
    t0 = time.perf_counter_ns()
    attempts = 0
    while True:
        attempts += 1
        r = dev.tls_cert_probe()
        if r.get("layer") in ("tls", "tls-or-mqtt") and not r.get("accepted"):
            return {"refused": True, "attempts": attempts, "last": r,
                    "t_refused_ns": time.perf_counter_ns(),
                    "wait_ms": (time.perf_counter_ns() - t0) / 1e6}
        if (time.perf_counter_ns() - t0) / 1e9 > timeout_s:
            return {"refused": False, "attempts": attempts, "last": r}


def state_machine_checks(gw, ts, IllegalTransition, TrustStateMachine) -> dict:
    T = ts.TrustState
    legal_ok, illegal_ok, bad = 0, 0, []
    for frm in T:
        for to in T:
            if frm is to:
                continue
            m = TrustStateMachine(gw.trust.config)
            m.enroll("s", 1)
            path = {T.TRUSTED: [], T.DEGRADED: [T.DEGRADED],
                    T.QUARANTINED_PENDING: [T.QUARANTINED_PENDING],
                    T.QUARANTINED: [T.QUARANTINED_PENDING, T.QUARANTINED],
                    T.REVOKED: [T.REVOKED]}[frm]
            for s in path:
                m.transition("s", s, "setup")
            should = to in ts.LEGAL[frm] and (frm, to) not in ts.GUARDED
            try:
                m.transition("s", to, "check")
                raised = False
            except IllegalTransition:
                raised = True
            if should and not raised:
                legal_ok += 1
            elif not should and raised:
                illegal_ok += 1
            else:
                bad.append(f"{frm.value}->{to.value}")
    m = TrustStateMachine(gw.trust.config)
    m.enroll("r", 1)
    m.transition("r", T.REVOKED, "x")
    try:
        m.transition("r", T.TRUSTED, "should raise")
        revoked_to_trusted_raises = False
    except IllegalTransition:
        revoked_to_trusted_raises = True
    return {"ok": not bad and revoked_to_trusted_raises, "legal_transitions_ok": legal_ok,
            "illegal_transitions_raised": illegal_ok, "mismatches": bad,
            "revoked_to_trusted_raises": revoked_to_trusted_raises}


def cross_device(gw, L, caps, prefix: str) -> dict:
    """3 devices, attack ONE with the windows INTERLEAVED with benign windows of
    the other two (one shared engine, so a global consensus would bleed)."""
    devs = [Device(gw, f"{prefix}{i}").enroll() for i in (1, 2, 3)]
    atk = attack_windows(L, gw.gain, caps[7], seed=201)
    ben = [L.windows_from_capture(caps[8]), L.windows_from_capture(caps[9])]
    # re-probe every device netns right before the test starts
    pre_ready = {d.id: d.wait_ready() for d in devs}
    for d in devs:
        gw.pipe.begin_capture(d.id)
    for i in range(len(atk)):
        gw.feed(devs[0].id, atk[i:i + 1], new_capture=False)
        for j, d in enumerate(devs[1:]):
            gw.feed(d.id, ben[j][i % len(ben[j]):i % len(ben[j]) + 1], new_capture=False)
        if devs[0].state == "QUARANTINED":
            break
    ruleset = gw.enforcer.ruleset_text()
    out = {"attacked": {"id": devs[0].id, "state": devs[0].state,
                        "broker_tcp": devs[0].broker_tcp(), "ip": devs[0].ip,
                        "ip_in_quarantine_set": in_quarantine_set(ruleset, devs[0].ip)},
           "nft_list_ruleset": ruleset, "pre_test_readiness": pre_ready}
    ok = devs[0].state == "QUARANTINED" and not out["attacked"]["broker_tcp"]["connected"]         and out["attacked"]["ip_in_quarantine_set"] is True
    for d in devs[1:]:
        info = {"state": d.state, "broker_tcp": d.broker_tcp(),
                "http_verify": d.http("/api/v1/auth/verify"), "mqtt": d.mqtt(),
                "nft_rules": len(d.nft_rules()), "ip": d.ip,
                "ip_in_quarantine_set": in_quarantine_set(ruleset, d.ip),
                "trust_history": gw.trust.get(d.id).history}
        if not (info["broker_tcp"]["connected"] and info["http_verify"] == 200):
            info["net_diag"] = d.net_diag()
        out[d.id] = info
        ok = ok and info["state"] == "TRUSTED" and info["broker_tcp"]["connected"] \
            and info["http_verify"] == 200 and info["mqtt"].get("accepted") is True \
            and info["nft_rules"] == 0 and info["ip_in_quarantine_set"] is False             and len(info["trust_history"]) == 1
    out["ok"] = ok
    return out


_CAP_NET_ADMIN = 12


def _thread_net_admin(on: bool) -> None:
    """Raise/lower CAP_NET_ADMIN in THIS thread's effective set (capset(2) is
    per-thread; the permitted set keeps it, so it can be raised again)."""
    import ctypes

    class Hdr(ctypes.Structure):
        _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]

    class Data(ctypes.Structure):
        _fields_ = [("effective", ctypes.c_uint32), ("permitted", ctypes.c_uint32),
                    ("inheritable", ctypes.c_uint32)]

    libc = ctypes.CDLL(None, use_errno=True)
    hdr, data = Hdr(0x20080522, 0), (Data * 2)()
    if libc.capget(ctypes.byref(hdr), data) != 0:
        raise OSError(ctypes.get_errno(), "capget")
    bit = 1 << _CAP_NET_ADMIN
    data[0].effective = (data[0].effective | bit) if on else (data[0].effective & ~bit)
    if libc.capset(ctypes.byref(hdr), data) != 0:
        raise OSError(ctypes.get_errno(), "capset")


def fail_closed(gw, L, caps, EnforcementError) -> dict:
    """Planted fault: the gateway's nft context loses CAP_NET_ADMIN. The calling
    thread drops it from its effective set and the enforcer's libnftables
    context (its netlink socket) is re-opened under those credentials."""
    F = Device(gw, "r1-dev-faulty").enroll()
    sla_before = len(gw.sla.get_results())
    log_before = len(ERROR_LOG)
    _thread_net_admin(False)
    gw.enforcer.reopen()
    try:
        try:
            gw.enforcer.ruleset_text()
            proof = SimpleNamespace(returncode=0,
                                    stderr="list ruleset SUCCEEDED without CAP_NET_ADMIN")
        except Exception as exc:  # noqa: BLE001 - proof that the fault is live
            proof = SimpleNamespace(returncode=1, stderr=str(exc))
        gw.feed(F.id, attack_windows(L, gw.gain, caps[10], seed=301),
                stop=lambda: gw.pipe.get_device_stats(F.id)["enforcement_failures"] >= 1)
    finally:
        _thread_net_admin(True)                         # revert the planted fault
        gw.enforcer.reopen()
    last = gw.pipe.last_response(F.id)
    sla_new = gw.sla.get_results()[sla_before:]
    logged = [m for m in ERROR_LOG[log_before:] if "ENFORCEMENT FAILED" in m or
              "enforcement FAILED" in m]
    out = {"fault": "CAP_NET_ADMIN dropped from the gateway thread; libnftables "
                    "context re-opened under it",
           "fault_probe_rc": proof.returncode,
           "fault_probe_error": proof.stderr.strip()[:200],
           "error_type": type(last).__name__,
           "error": str(last), "stage": getattr(last, "stage", None),
           "state": F.state,
           "policy_sensitive": F.policy(SENSITIVE.format(id=F.id)),
           "policy_plain": F.policy(PLAIN.format(id=F.id)),
           "http_verify_old_token": F.http("/api/v1/auth/verify"),
           "nft_rules_present": len(F.nft_rules()),
           "sla_records": [{"failed": r.failed, "compliant": r.compliant,
                            "ms": r.response_time_ms, "severity": r.severity} for r in sla_new],
           "error_logged": logged[:3]}
    ok = (proof.returncode != 0 and isinstance(last, EnforcementError)
          and F.state == "QUARANTINED_PENDING" and F.state != "QUARANTINED"
          and not out["policy_sensitive"]["allow"] and not out["policy_plain"]["allow"]
          and out["http_verify_old_token"] in (401, 403)
          and out["nft_rules_present"] == 0
          and any(r["failed"] for r in out["sla_records"]) and bool(logged))
    # recovery once the fault is gone: next verdict retries -> QUARANTINED
    gw.feed(F.id, attack_windows(L, gw.gain, caps[11], seed=302),
            stop=until_state(F, "QUARANTINED"))
    out["after_fault_removed"] = {"state": F.state, "nft_rules": len(F.nft_rules())}
    out["ok"] = ok and F.state == "QUARANTINED" and len(F.nft_rules()) == 4
    return out


def benign_run(gw, L, caps, device_id: str, starts: dict | None = None) -> dict:
    """MEASURED-HW benign captures on ONE device through the real pipeline.
    ``starts`` maps capture -> recorded campaign start (unix s); without it the
    device's capture clock runs contiguously (old captures have no timestamp)."""
    d = Device(gw, device_id).enroll()
    before = {"jwt": d.http("/api/v1/auth/verify"), "broker_tcp": d.broker_tcp()}
    serial = d.serial
    per_cap, windows = [], 0
    for c in caps:
        n0 = len(gw.preds)
        start = starts.get(c) if starts else None
        windows += gw.feed(d.id, L.windows_from_capture(c), capture_start=start)
        ps = gw.preds[n0:]
        per_cap.append({"capture": f"{c.parent.name}/{c.name}", "windows": len(ps),
                        "capture_start_unix": start,
                        "raw_attack_windows": sum(1 for p in ps if p.get("withheld_is_attack")
                                                  or p["is_attack"]),
                        "adjudicated_attack_windows": sum(1 for p in ps if p["is_attack"]),
                        "state_after": d.state})
    hist = gw.trust.get(d.id).history
    changes = [h for h in hist if h["from"] is not None]
    isolations = [h for h in changes if h["to"] in ("QUARANTINED", "QUARANTINED_PENDING",
                                                     "REVOKED")]
    after = {"state": d.state, "jwt": d.http("/api/v1/auth/verify"),
             "broker_tcp": d.broker_tcp(),
             "policy_sensitive": d.policy(SENSITIVE.format(id=d.id)),
             "nft_rules": len(d.nft_rules()), "serial_in_crl": serial in crl_serials()}
    n_caps = len(caps)
    ok = (not changes and after["state"] == "TRUSTED" and after["jwt"] == 200
          and after["broker_tcp"]["connected"] and after["policy_sensitive"]["allow"]
          and after["nft_rules"] == 0 and not after["serial_in_crl"])
    return {"ok": ok, "device": d.id, "captures": n_caps, "windows": windows,
            "trust_changes": changes, "false_isolations": len(isolations),
            "false_degraded": sum(1 for h in changes if h["to"] == "DEGRADED"),
            "false_isolation_rate_upper95_per_window": round(cp_upper(len(isolations), windows), 6),
            "false_isolation_rate_upper95_per_capture": round(cp_upper(
                len({h['ts'] for h in isolations}), n_caps), 6),
            "raw_attack_windows_total": sum(p["raw_attack_windows"] for p in per_cap),
            "adjudicated_attack_windows_total": sum(p["adjudicated_attack_windows"]
                                                    for p in per_cap),
            "before": before, "after": after, "per_capture": per_cap}


def fresh_benign_run(gw, L) -> dict:
    """The R1 benign GATE: fresh captures taken over the UART host link AFTER
    amendment A1, on hl_cap_top, scored with the transform
    registered for the captures' own (serial, bitstream) pair, resolved from
    their metadata and never named here. The front-end is swapped for this run
    only and restored after."""
    from core.sidechannel import feature_extractor as fx
    caps = sorted(FRESH_DIR.glob("run*.csv"))
    metas = {c: json.loads(c.with_suffix(".json").read_text()) for c in caps}
    adm = {c.name: bool(L.admissible(c).get("admissible")) for c in caps}
    caps = [c for c in caps if adm[c.name]]
    session = json.loads((FRESH_DIR / "session.json").read_text())
    idents = {(i["board_serial"], i["bitstream_sha256"])
              for i in (fx.capture_identity(c) for c in caps)}
    if len(idents) != 1:
        raise RuntimeError(f"fresh captures span several (serial, bitstream) pairs: {idents}")
    (serial, digest), = idents
    cal = fx.lookup_calibration(serial, digest)
    fe = fx.frontend_for_capture(caps[0])
    saved = gw.fe.raw_frontend
    gw.fe.raw_frontend = fe
    try:
        ben = benign_run(gw, L, caps, "r1-benign-fresh",
                         starts={c: metas[c]["campaign_start_unix"] for c in caps})
    finally:
        gw.fe.raw_frontend = saved
    ben["source"] = {"dir": str(FRESH_DIR.relative_to(REPO)),
                     "link": "UART host link (vlsi/hostlink, hl_cap_top), not JTAG/ILA",
                     "bitstream_sha256": session["bitstream_sha256"],
                     "captured_utc": [session["started_utc"], session["finished_utc"]],
                     "capture_start_utc": {c.name: metas[c]["campaign_start_seen_utc"]
                                           for c in caps},
                     "admissible": adm,
                     "front_end_calibration": str(Path(cal).relative_to(REPO)),
                     "front_end_pair": {"board_serial": serial, "bitstream_sha256": digest},
                     "front_end_restored": gw.fe.raw_frontend is saved,
                     "after_commit_A1": "bc96101"}
    ben["n_fresh_captures"] = len(caps)
    ben["ok"] = bool(ben["ok"] and len(caps) >= 30)
    return ben


def hold_timer_replay(gw, L, caps, prefix="r1-hold") -> dict:
    """Section K [0055] in REPLAY, on capture time. (a) DEGRADED -> TRUSTED once
    the hold elapsed with no alert; (b) an alert during the hold restarts it.
    The replay runs far faster than capture time, so a wall-clock hold could
    never restore inside it -- that is the point of the check."""
    hold = gw.trust.config.degraded_hold_s
    step = WIN_STRIDE * SAMPLE_S
    filler = list(caps)[:80]

    def drive(dev_id, inject_at_s=None, seed=777):
        d = Device(gw, dev_id).enroll()
        t_wall0 = time.perf_counter()
        gw.feed(d.id, attack_windows(L, gw.gain, caps[2], seed=seed),
                stop=until_state(d, "DEGRADED"))
        if d.state != "DEGRADED":
            return {"entered_degraded": False, "state": d.state}
        t_deg = gw.trust.get(d.id).hold_started
        log, injected, restored_at = [], None, None
        for c in filler:
            gw.pipe.begin_capture(d.id)
            for w in L.windows_from_capture(c):
                gw.feed(d.id, w[None, :], new_capture=False)
                rec = gw.trust.get(d.id)
                log.append((gw.last_ts[d.id], rec.state.value, rec.hold_started))
                if rec.state.value != "DEGRADED":
                    restored_at = gw.last_ts[d.id] if rec.state.value == "TRUSTED" else None
                    break
            if log[-1][1] != "DEGRADED":
                break
            if (inject_at_s is not None and injected is None
                    and gw.last_ts[d.id] - t_deg >= inject_at_s):
                h0 = gw.trust.get(d.id).hold_started
                gw.feed(d.id, attack_windows(L, gw.gain, caps[3], seed=seed + 1),
                        stop=lambda: ((gw.trust.get(d.id).hold_started or 0) > h0
                                      or d.state != "DEGRADED"))
                injected = {"hold_before": h0,
                            "hold_after": gw.trust.get(d.id).hold_started,
                            "state": d.state}
        holds = [h for _, st, h in log if st == "DEGRADED" and h is not None]
        last_alert = max(holds) if holds else t_deg
        before = [x for x in log if x[0] < last_alert + hold]
        return {"entered_degraded": True, "degraded_at_capture_ts": t_deg,
                "last_alert_capture_ts": last_alert, "restored_at_capture_ts": restored_at,
                "final_state": d.state,
                "restore_minus_last_alert_s": (None if restored_at is None
                                               else round(restored_at - last_alert, 4)),
                "windows_replayed": len(log),
                "wall_s": round(time.perf_counter() - t_wall0, 2),
                "capture_s_replayed": round(log[-1][0] - t_deg, 2) if log else 0.0,
                "degraded_throughout_hold": all(st == "DEGRADED" for _, st, _ in before),
                "injected": injected, "history": gw.trust.get(d.id).history}

    def within(x):
        r = x.get("restore_minus_last_alert_s")
        return r is not None and hold <= r < hold + 2 * step

    a = drive(f"{prefix}-a")
    a["ok"] = bool(a.get("entered_degraded") and within(a)
                   and a["degraded_throughout_hold"] and a["wall_s"] < hold)
    b = drive(f"{prefix}-b", inject_at_s=hold * 2 / 3, seed=787)
    inj = b.get("injected") or {}
    b["ok"] = bool(b.get("entered_degraded") and inj.get("state") == "DEGRADED"
                   and (inj.get("hold_after") or 0) > (inj.get("hold_before") or 0)
                   and b["restored_at_capture_ts"] is not None
                   and b["restored_at_capture_ts"] >= inj["hold_before"] + hold + 1.0
                   and within(b) and b["degraded_throughout_hold"])
    return {"a_restore_after_quiet_hold": a, "b_alert_resets_hold": b,
            "hold_s": hold, "clock": "capture time (each window's capture_ts)"}


def latency_runs(gw, L, caps) -> dict:
    """>= 200 fresh devices: attack -> QUARANTINED (chain 1); operator restore;
    attack -> REVOKED via repeated quarantine (chain 2, incl. CRL + broker)."""
    q_stages = ["trust_change", "jwt_blacklisted", "nft_applied", "nft_readback",
                "session_key_rotated", "quarantined"]
    # R3: the order _enter_revoked runs them; the CRL half runs after the ack
    r_stages = ["trust_change", "cert_revoked", "jwt_blacklisted", "nft_applied",
                "nft_readback", "keys_zeroized"]
    crl_stages = ["keys_zeroized", "crl_start", "crl_built", "crl_signed", "crl_written", "crl_staged",
                  "crl_published", "broker_reload_sent", "broker_tls_refuses_cert"]
    q_rows, r_rows, failures = [], [], []
    for i in range(LATENCY_RUNS):
        d = Device(gw, f"r1-lat-{i:03d}").enroll()
        cap = caps[i % len(caps)]
        gw.feed(d.id, attack_windows(L, gw.gain, cap, seed=1000 + i),
                stop=until_state(d, "QUARANTINED", "QUARANTINED_PENDING"))
        res = gw.pipe.last_response(d.id)
        if d.state != "QUARANTINED" or not hasattr(res, "stamps"):
            failures.append({"run": i, "chain": "quarantine", "state": d.state,
                             "capture": cap.name, "last": str(res)})
            d.remove_netns()
            continue
        q_rows.append(res.stamps)
        restore = gw.resp.restore_device(d.id, OPERATOR, fresh_record_valid=True)
        (d.dir / "cert.pem").write_text(restore["new_cert_pem"])
        d.serial = restore["new_cert_serial"]
        d.token = d.fetch_token()               # its credentials, outside the timed window
        good = d.mqtt(from_gateway=True)        # accept-good: the live check admits it
        gw.feed(d.id, attack_windows(L, gw.gain, cap, seed=5000 + i),
                stop=until_state(d, "REVOKED"))
        res = gw.pipe.last_response(d.id)
        refused = wait_live_refusal(d)
        gw.resp.refusal_in_force(d.id)          # R3: the deferred CRL may start now
        try:
            crl_st = gw.resp.wait_crl()
        except Exception as exc:                # noqa: BLE001  recorded as a failure
            crl_st = {"_crl_error": f"{type(exc).__name__}: {exc}"}
        tls = wait_broker_refuses(d)
        if (d.state != "REVOKED" or not hasattr(res, "stamps") or not good.get("accepted")
                or not refused["refused"] or not tls["refused"] or "_crl_error" in crl_st):
            failures.append({"run": i, "chain": "revoked", "state": d.state,
                             "accept_good": good, "refused": refused, "tls": tls,
                             "crl": crl_st.get("_crl_error"), "last": str(res)})
        else:
            st = {**crl_st, **res.stamps}
            st["broker_refuses_old_cert"] = refused["t_refused_ns"]
            st["broker_tls_refuses_cert"] = tls["t_refused_ns"]
            st["_probe_attempts"] = refused["attempts"]
            st["_refusal_reason"] = refusal_reason(refused["last"])
            st["probe_start"] = refused["t_start_ns"]
            st["_refusing_probe_ms"] = refused["last"].get("ms")
            st["_crl_build_before_refusal"] = st.get("crl_built", 1 << 62) < refused["t_refused_ns"]
            st["_serial_in_crl"] = d.serial in crl_serials()
            st["_run"] = i
            # wall clock AT the refusal (the CRL + TLS waits ran after it)
            st["_utc"] = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
                microseconds=(time.perf_counter_ns() - refused["t_refused_ns"]) / 1e3)).isoformat()
            r_rows.append(st)
        d.remove_netns()
        if i % 25 == 0:
            print(f"[r1] latency run {i}/{LATENCY_RUNS}", flush=True)

    def chain(rows, stages, total_key, last):
        out = {"n_runs": len(rows), "stage_order": ["consensus"] + stages}
        prev = "consensus"
        for s in stages:
            out[f"{prev}->{s}_ms"] = pct([(r[s] - r[prev]) / 1e6 for r in rows])
            prev = s
        out[total_key] = pct([(r[last] - r["consensus"]) / 1e6 for r in rows])
        # diagnostics: WHICH stage the slowest runs spent their time in (a p99 is
        # a handful of runs; the aggregate per-stage p99s cannot say)
        order = ["consensus"] + stages
        slow = sorted(rows, key=lambda r: r[last] - r["consensus"], reverse=True)[:5]
        out["slowest_5_runs_stage_ms"] = [
            {"total_ms": round((r[last] - r["consensus"]) / 1e6, 1),
             **{f"{a}->{b}": round((r[b] - r[a]) / 1e6, 1)
                for a, b in zip(order, order[1:])}} for r in slow]
        return out

    q = chain(q_rows, q_stages, "total_to_quarantined_ms", "quarantined")
    q["total_to_nft_readback_confirmed_ms"] = pct(
        [(r["nft_readback"] - r["consensus"]) / 1e6 for r in q_rows])
    q["sla_CRITICAL_100ms_pass_p99"] = q["total_to_quarantined_ms"]["p99"] < 100.0
    q["sla_CRITICAL_100ms_runs_over"] = sum(
        1 for r in q_rows if (r["quarantined"] - r["consensus"]) / 1e6 >= 100.0)
    r = chain(r_rows, r_stages + ["broker_refuses_old_cert"], "total_to_broker_refuses_ms",
              "broker_refuses_old_cert")
    r["total_to_keys_zeroized_ms"] = pct([(x["keys_zeroized"] - x["consensus"]) / 1e6
                                          for x in r_rows])
    # R3: NOT gated -- the CRL is published after the refusal is in force
    r["crl_after_ack"] = {f"{a}->{b}_ms": pct([(x[b] - x[a]) / 1e6 for x in r_rows])
                          for a, b in zip(crl_stages, crl_stages[1:])}
    r["crl_after_ack"]["total_to_crl_tls_refusal_ms"] = pct(
        [(x["broker_tls_refuses_cert"] - x["consensus"]) / 1e6 for x in r_rows])
    r["endpoint"] = ("R3: the broker refuses the device's CONNECT (its cert + credentials) "
                     "through the live check; the signed CRL follows the ack")
    r["broker_probe_attempts"] = pct([x["_probe_attempts"] for x in r_rows])
    # R3: what the probe->refusal stage measures -- the reason per event, and the
    # duration of the one probe attempt that was refused (mTLS + CONNECT + live check)
    r["keys_zeroized->probe_start_ms"] = pct([(x["probe_start"] - x["keys_zeroized"]) / 1e6
                                              for x in r_rows])
    r["probe_start->broker_refuses_old_cert_ms"] = pct(
        [(x["broker_refuses_old_cert"] - x["probe_start"]) / 1e6 for x in r_rows])
    r["refusal_reasons"] = dict(Counter(x["_refusal_reason"] for x in r_rows))
    r["refusing_probe_ms"] = pct([x["_refusing_probe_ms"] for x in r_rows
                                  if x["_refusing_probe_ms"] is not None])
    r["crl_build_before_refusal_n"] = sum(x["_crl_build_before_refusal"] for x in r_rows)
    r["crl_start_minus_refusal_ms"] = pct([(x["crl_start"] - x["broker_refuses_old_cert"]) / 1e6
                                           for x in r_rows if "crl_start" in x])
    r["crl_build_minus_refusal_ms"] = pct([(x["crl_built"] - x["broker_refuses_old_cert"]) / 1e6
                                           for x in r_rows if "crl_built" in x])
    r["all_serials_in_crl"] = all(x["_serial_in_crl"] for x in r_rows)
    r["sla_CRITICAL_100ms_pass_p99"] = r["total_to_broker_refuses_ms"]["p99"] < 100.0
    # R2 Step 7: EVERY event over 100 ms, with its wall-clock timestamp (UTC, taken
    # when the broker refusal was observed), not only the slowest five
    order = ["consensus"] + r_stages + ["broker_refuses_old_cert"]
    r["events_over_100ms"] = [
        {"run": x["_run"], "utc": x["_utc"],
         "total_ms": round((x["broker_refuses_old_cert"] - x["consensus"]) / 1e6, 3),
         **{f"{a}->{b}": round((x[b] - x[a]) / 1e6, 1) for a, b in zip(order, order[1:])}}
        for x in r_rows if (x["broker_refuses_old_cert"] - x["consensus"]) / 1e6 > 100.0]
    r["gate_p99_le_100ms"] = r["total_to_broker_refuses_ms"]["p99"] <= 100.0
    # R3 quiet-host report: every event, so each can be matched to its 1 s CPU window
    r["events_all"] = [{"run": x["_run"], "utc": x["_utc"],
                        "total_ms": round((x["broker_refuses_old_cert"] - x["consensus"]) / 1e6, 3)}
                       for x in r_rows]
    return {"tier": "SW-MEASURED", "clock": "time.perf_counter_ns, one process "
            "(the gateway); the broker-refusal stage is observed by an in-process "
            "TLS probe from the gateway namespace",
            "quarantine_chain": q, "revoked_chain": r, "failures": failures,
            "device_side_ack": "device-side acknowledgement over the host link: NOT-DONE (R3)",
            "scope": "software enforcement inside one Linux host (containers); NOT "
                     "end-to-end-to-hardware"}


def negative_controls(gw, L, caps, ts, IllegalTransition, TrustStateMachine,
                      ConsensusTracker) -> dict:
    """Each negative check, deliberately broken ONCE, must FAIL; then revert."""
    import dataclasses
    out = {}
    # 1. consensus threshold 1 window -> the benign run must flag
    broken_cfg = dataclasses.replace(gw.trust.config, short_threshold=1, long_threshold=1)
    saved = gw.pipe._consensus
    gw.pipe._consensus = ConsensusTracker(broken_cfg)
    try:
        ben = benign_run(gw, L, caps, "r1-benign-broken")
    finally:
        gw.pipe._consensus = saved
    out["benign_run_with_threshold_1"] = {
        "check_passed": ben["ok"], "failed_as_expected": not ben["ok"],
        "trust_changes": len(ben["trust_changes"]), "false_isolations": ben["false_isolations"],
        "reverted": gw.pipe._consensus is saved}

    # 2. one GLOBAL consensus key -> the cross-device check must fail
    class GlobalTracker(ConsensusTracker):
        def observe(self, device_id, **kw):
            v = super().observe("__ALL__", **kw)
            v.device_id = device_id
            return v
    gw.pipe._consensus = GlobalTracker(gw.trust.config)
    try:
        cross = cross_device(gw, L, caps, prefix="r1-xb")
    finally:
        gw.pipe._consensus = saved
    out["cross_device_with_global_consensus"] = {
        "check_passed": cross["ok"], "failed_as_expected": not cross["ok"],
        "bystander_states": {k: v["state"] for k, v in cross.items()
                             if k.startswith("r1-xb") and isinstance(v, dict)},
        "reverted": gw.pipe._consensus is saved}

    # 3. REVOKED -> TRUSTED made legal -> the illegal-transition check must fail
    T = ts.TrustState
    original = ts.LEGAL[T.REVOKED]
    ts.LEGAL[T.REVOKED] = frozenset({T.TRUSTED})
    try:
        sm = state_machine_checks(gw, ts, IllegalTransition, TrustStateMachine)
    finally:
        ts.LEGAL[T.REVOKED] = original
    # 4. hold timer on WALL clock -> the capture-time hold check must fail
    saved_now = gw.trust._now
    gw.trust._now = lambda at: time.time()
    try:
        hr = hold_timer_replay(gw, L, caps, prefix="r1-nc4-hold")
    finally:
        gw.trust._now = saved_now
    out["hold_timer_on_wall_clock"] = {
        "check_passed": hr["a_restore_after_quiet_hold"]["ok"],
        "failed_as_expected": not hr["a_restore_after_quiet_hold"]["ok"],
        "final_state": hr["a_restore_after_quiet_hold"].get("final_state"),
        "wall_s": hr["a_restore_after_quiet_hold"].get("wall_s"),
        "reverted": gw.trust._now == saved_now}
    out["illegal_transition_with_revoked_to_trusted_allowed"] = {
        "check_passed": sm["ok"], "failed_as_expected": not sm["ok"],
        "mismatches": sm["mismatches"], "reverted": ts.LEGAL[T.REVOKED] == original}
    return out


def refusal_controls(gw, L, caps) -> dict:
    """R3: WHICH mechanism broker_refuses_old_cert observes. The probe runs from the
    gateway namespace, which the device's nftables rules do not cover.
    (a) revocation OFF (live check admits this device, no CRL), nft ON -> must FAIL.
    (b) nft OFF, revocation ON -> the refusal still occurs, with the live-check reason."""
    resp, auth = gw.resp, gw.auth

    def revoke(dev_id: str, seed: int, patch) -> Device:
        d = Device(gw, dev_id).enroll()
        cap = caps[seed % len(caps)]
        gw.feed(d.id, attack_windows(L, gw.gain, cap, seed=seed),
                stop=until_state(d, "QUARANTINED", "QUARANTINED_PENDING"))
        restore = resp.restore_device(d.id, OPERATOR, fresh_record_valid=True)
        (d.dir / "cert.pem").write_text(restore["new_cert_pem"])
        d.serial = restore["new_cert_serial"]
        d.token = d.fetch_token()
        patch(d)                                 # broken for the REVOKED half only
        gw.feed(d.id, attack_windows(L, gw.gain, cap, seed=seed + 4000),
                stop=until_state(d, "REVOKED"))
        return d

    out = {}
    real_validate = auth.validate_token

    def revocation_off(d):
        auth.validate_token = lambda tok: real_validate(tok) or {"sub": d.id}
        resp._publish_crl = lambda dev, serial, stamps: stamps
    try:
        d = revoke("r1-nc5-revocation-off", 9100, revocation_off)
        ref = wait_live_refusal(d, timeout_s=3.0)
        state, rules = d.state, len(d.nft_rules())
    finally:
        vars(auth).pop("validate_token", None)
        vars(resp).pop("_publish_crl", None)
    resp._publish_crl(d.id, d.serial, {})        # the ledger revocation reaches the CRL
    out["a_revocation_off_nft_on"] = {
        "check_passed": ref["refused"], "failed_as_expected": not ref["refused"],
        "state": state, "nft_rules": rules, "attempts": ref["attempts"], "last": ref["last"],
        "reverted": "validate_token" not in vars(auth) and "_publish_crl" not in vars(resp)}
    d.remove_netns()

    def nft_off(d):
        resp._isolate_network = lambda dev, reason, stamps, actions: stamps.update(
            nft_applied=time.perf_counter_ns(), nft_readback=time.perf_counter_ns())
    try:
        d = revoke("r1-nc6-nft-off", 9200, nft_off)
        ref = wait_live_refusal(d)
        gw.resp.refusal_in_force(d.id)
        rules = len(d.nft_rules())
        dev_side = d.mqtt()                      # from the device namespace, nothing in the way
    finally:
        vars(resp).pop("_isolate_network", None)
    resp._isolate_network(d.id, "R3 control: isolation re-applied after the nft-OFF run",
                          {}, [])
    resp.wait_crl()
    reason = refusal_reason(ref["last"]) if ref["refused"] else None
    out["b_nft_off_revocation_on"] = {
        "ok": bool(ref["refused"] and reason == "connack_rc_5" and rules == 0
                   and not dev_side.get("accepted")),
        "reason": reason, "nft_rules_during": rules, "attempts": ref.get("attempts"),
        "refusing_probe_ms": ref["last"].get("ms"),
        "device_side_probe": {k: dev_side.get(k) for k in ("layer", "accepted",
                                                            "connack_rc", "error")},
        "reverted": "_isolate_network" not in vars(resp)}
    d.remove_netns()
    return out


if __name__ == "__main__":
    sys.exit(main())
