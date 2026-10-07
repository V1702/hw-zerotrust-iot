"""R2 follow-up 2 (LIVE): nonce issuance is not a DoS lever.

    python -m deployment.r2.run_nonce_flood            (host; brings the lab up)
    python -m deployment.r2.nonce_flood_e2e            (gateway container: the orchestrator)
    python -m deployment.r2.nonce_flood_e2e attacker <valid|anon>   (attacker containers)

Nothing is mocked. The gateway container runs the real stack (real SoftHSM token, real
ledger, the real FastAPI app on a real TCP port under uvicorn, the real staleness
sweeper thread on the real clock). Device X (``flood-x``) reports an SCHR every
``X_CADENCE_S`` seconds over HTTP with its bearer, exactly as a device does. Two attacker
CONTAINERS (their own IP addresses, so the gateway sees distinct sources) flood nonce
requests naming X for ``ZT_FLOOD_SECONDS``:

    attacker "valid" : holds a VALID bearer for ANOTHER device (flood-y)
    attacker "anon"  : no credentials at all

each with half its processes sending a FIXED forged ``X-Device-ID`` / ``X-Client-Cert-CN``
= flood-x and half ROTATING a random value per request (the forged header is what the
gateway's global limiter keys on). Paths: /api/v1/schr/challenge (X's SCHR nonce) and
/api/v1/auth/challenge (X's login nonce).

PASS needs ALL of: every X record accepted, X's own challenge answered 200 each time,
X stays TRUSTED (no degrade / quarantine enforcement call, state sampled every 50 ms),
every nonce X holds un-used stays valid for its whole TTL, no attacker SCHR nonce issued,
the attacker's login nonces bounded by the per-bucket limit, and the flood really ran.

MUTATION CONTROLS (``ZT_FLOOD_MUTATE``): ``auth`` = the channel-identity check is
disabled (everybody draws from X's pool); ``rate`` = the issuance rate limit is disabled;
``hdr`` = the global limiter is keyed on the caller-chosen header again (the defect the
first live run found). Each must turn the verdict to FAIL.

Writes /out/<ZT_FLOOD_OUT>.
"""
from __future__ import annotations

import http.client
import json
import multiprocessing as mp
import os
import random
import string
import sys
import threading
import time
import traceback
from pathlib import Path

from deployment.r1 import r1_harness as H                      # FIRST: process env + log sinks

os.environ.setdefault("ZT_R2_SQLITE", "/state/r2.db")

PORT = 18443
FLOOD_S = float(os.environ.get("ZT_FLOOD_SECONDS", "45"))
BASE_S = float(os.environ.get("ZT_FLOOD_BASELINE_SECONDS", "12"))
PROCS = int(os.environ.get("ZT_FLOOD_PROCS", "4"))
MUTATE = os.environ.get("ZT_FLOOD_MUTATE", "none")
OUT_NAME = os.environ.get("ZT_FLOOD_OUT", "nonce_flood_raw.json")
X_CADENCE_S = 2.5            # T_fresh is 5 s: one missed report is NOT a margin we use
SHARED = Path("/shared")
OUT = Path("/out")
X, Y = "flood-x", "flood-y"


# --------------------------------------------------------------------------- #
# tiny HTTP client (one persistent connection per caller)
# --------------------------------------------------------------------------- #
class Client:
    def __init__(self, host: str, port: int, headers: dict | None = None):
        self.host, self.port, self.headers = host, port, headers or {}
        self.conn = http.client.HTTPConnection(host, port, timeout=10)

    def call(self, path: str, body: dict, extra: dict | None = None) -> tuple[int, dict, float]:
        raw = json.dumps(body)
        hdr = {"Content-Type": "application/json", **self.headers, **(extra or {})}
        t0 = time.perf_counter()
        try:
            self.conn.request("POST", path, raw, hdr)
            r = self.conn.getresponse()
            data = r.read()
            status = r.status
        except (OSError, http.client.HTTPException):
            self.conn.close()
            self.conn = http.client.HTTPConnection(self.host, self.port, timeout=10)
            return -1, {}, (time.perf_counter() - t0) * 1e3
        try:
            js = json.loads(data) if data else {}
        except ValueError:
            js = {}
        return status, js, (time.perf_counter() - t0) * 1e3


def pct(xs: list[float]) -> dict:
    if not xs:
        return {}
    s = sorted(xs)
    pick = lambda q: s[min(len(s) - 1, int(q * len(s)))]       # noqa: E731
    return {"n": len(s), "p50": round(pick(0.5), 2), "p95": round(pick(0.95), 2),
            "p99": round(pick(0.99), 2), "max": round(s[-1], 2)}


# --------------------------------------------------------------------------- #
# the attackers
# --------------------------------------------------------------------------- #
def _flood_proc(kind: str, rotate: bool, target: str, token: str, until: float, q) -> None:
    c = Client(target, PORT)
    counts: dict[str, int] = {}
    n = 0
    rnd = random.Random(os.getpid())
    while time.time() < until:
        n += 1
        path = "/api/v1/auth/challenge" if n % 10 < 3 else "/api/v1/schr/challenge"
        ident = ("".join(rnd.choices(string.ascii_lowercase, k=12)) if rotate else X)
        hdr = {"X-Device-ID": ident, "X-Client-Cert-CN": ident}
        if kind == "valid":
            hdr["Authorization"] = f"Bearer {token}"
        st, _, _ = c.call(path, {"device_id": X}, hdr)
        k = f"{path}|{st}|{'rot' if rotate else 'fix'}"
        counts[k] = counts.get(k, 0) + 1
    q.put(counts)


def attacker(kind: str) -> int:
    target = os.environ.get("ZT_FLOOD_TARGET", "gateway")
    go = SHARED / "go.json"
    while not go.exists():
        time.sleep(0.02)
    cfg = json.loads(go.read_text())
    token = (SHARED / "ytoken.txt").read_text().strip() if kind == "valid" else ""
    while time.time() < cfg["start"]:
        time.sleep(0.005)
    q: mp.Queue = mp.Queue()
    until = cfg["start"] + cfg["seconds"]
    procs = [mp.Process(target=_flood_proc, args=(kind, i % 2 == 1, target, token, until, q))
             for i in range(PROCS)]
    t0 = time.time()
    for p in procs:
        p.start()
    totals: dict[str, int] = {}
    for _ in procs:
        for k, v in q.get().items():
            totals[k] = totals.get(k, 0) + v
    for p in procs:
        p.join()
    dur = time.time() - t0
    n = sum(totals.values())
    out = {"kind": kind, "procs": PROCS, "seconds": round(dur, 2), "requests": n,
           "rps": round(n / dur, 1), "counts": totals}
    (OUT / f"nonce_flood_attacker_{kind}.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out), flush=True)
    return 0


# --------------------------------------------------------------------------- #
# the gateway + device X (orchestrator)
# --------------------------------------------------------------------------- #
def enrol_dev(gw, dev_id: str, ip: str):
    from hw_sim.emulated_device import EmulatedDevice, config_digest
    d = H.DEV_ROOT / dev_id
    d.mkdir(parents=True, exist_ok=True)
    birth = EmulatedDevice.manufacture(dev_id)
    emu = birth.device
    gw.puf.enrol(birth.bundle)
    digest = config_digest(dev_id, "00" * 32, {"flood": True})
    gw.r2store.register_config(dev_id, digest.hex())
    gw.schr.track(dev_id)
    proof = emu.enrolment_proof(gw.puf.challenge(dev_id, "enrol"))
    cert = gw.identity.issue_device_certificate(dev_id, emu.public_key_pem(), proof,
                                                validity_days=30)
    gw.keys.provision_session_key(dev_id)
    gw.registry.enroll(dev_id, device_class="nexys_a7", cert_thumbprint=cert.thumbprint)
    gw.policy.register_device(dev_id, "temperature_sensor")
    gw.trust.enroll(dev_id, cert.serial)
    gw.seg.assign_device(dev_id, "segment_sensor")
    gw.seg.set_device_ip(dev_id, ip)
    return emu, cert.cert_pem, digest


def login(c: Client, emu, cert_pem: bytes, dev_id: str) -> str:
    st, js, _ = c.call("/api/v1/auth/challenge", {"device_id": dev_id})
    assert st == 200, (st, js)
    nonce = bytes.fromhex(js["nonce"])
    st, js, _ = c.call("/api/v1/auth/device", {
        "device_id": dev_id, "cert_pem": cert_pem.decode(), "puf_nonce": nonce.hex(),
        "puf_response": emu.puf_proof(cert_pem, nonce).hex()})
    assert st == 200, (st, js)
    return js["access_token"]


def orchestrate() -> int:
    from tests.r2_support import sample_windows
    R: dict = {"started": time.time(), "git_sha": os.environ.get("ZT_R1_GIT_SHA"),
               "mutation": MUTATE, "flood_seconds": FLOOD_S, "baseline_seconds": BASE_S,
               "x_cadence_s": X_CADENCE_S}
    try:
        Path("/state").mkdir(exist_ok=True)
        SHARED.mkdir(exist_ok=True)
        for f in SHARED.glob("*"):
            f.unlink()
        R["softhsm"] = H.init_softhsm()
        from gateway import startup
        from gateway.api import dependencies as d
        d.get_net_enforcer().ensure_table()
        startup.bootstrap()

        class Gw:
            pass
        gw = Gw()
        gw.puf, gw.schr, gw.r2store = d.get_puf_registry(), d.get_schr_service(), d.get_r2_store()
        gw.identity, gw.keys, gw.registry = (d.get_identity_manager(), d.get_key_manager(),
                                             d.get_device_registry())
        gw.policy, gw.trust, gw.seg = d.get_policy_engine(), d.get_trust_states(), d.get_micro_seg()
        gw.resp = d.get_response_engine()
        cfg = d.get_schr_config()
        R["schr_cfg"] = {"t_fresh_s": cfg.t_fresh_s, "t_stale_s": cfg.t_stale_s,
                         "nonce_ttl_s": cfg.nonce_ttl_s,
                         "nonce_max_outstanding": cfg.nonce_max_outstanding,
                         "sweep_interval_s": cfg.sweep_interval_s}
        emu_x, cert_x, dig_x = enrol_dev(gw, X, "10.7.0.10")
        emu_y, cert_y, dig_y = enrol_dev(gw, Y, "10.7.0.11")
        windows = sample_windows(7)

        # ---- mutation controls (each disables exactly one defence, in this process)
        if MUTATE == "auth":
            import gateway.api.routes.schr as route
            route.channel_scope = lambda request, authorization, device_id: ""
        elif MUTATE == "rate":
            gw.puf.nonces._rate_max = 10 ** 9
        elif MUTATE == "hdr":                   # the OLD global-limiter key: the claimed header
            import gateway.api.main as gm
            gm._rate_keys = lambda request, claims, relogin=None: [
                (gm._client_identity(request), gm.RATE_LIMIT_PER_MIN)]
        R["nonce_rate"] = {"max": gw.puf.nonces._rate_max,
                           "window_s": gw.puf.nonces._rate_window_s}

        # ---- the real enforcement is observed, not replaced
        enforced: list[dict] = []
        orig_enforce = gw.resp.enforce_schr

        def spy(device_id, target, reason):
            enforced.append({"t": time.time(), "device": device_id, "target": str(target),
                             "reason": reason})
            return orig_enforce(device_id, target, reason)
        gw.resp.enforce_schr = spy
        startup.start_schr_monitor()

        import uvicorn
        from gateway.api.main import app
        server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="warning"))
        server.install_signal_handlers = lambda: None
        threading.Thread(target=server.run, daemon=True).start()
        for _ in range(300):
            try:
                Client("127.0.0.1", PORT).conn.connect()
                break
            except OSError:
                time.sleep(0.1)

        # initial SCHRs in-process (a device cannot have a bearer before its first record
        # is on file only if login demanded one; it does not), then login over HTTP
        for dev, emu, dig in ((X, emu_x, dig_x), (Y, emu_y, dig_y)):
            res = gw.schr.submit(emu.schr_frame(gw.schr.challenge(dev), dig, windows))
            assert res.accepted, (dev, res.reason)
        xc = Client("127.0.0.1", PORT, {"X-Device-ID": X})
        tok_x = login(xc, emu_x, cert_x, X)
        tok_y = login(Client("127.0.0.1", PORT, {"X-Device-ID": Y}), emu_y, cert_y, Y)
        (SHARED / "ytoken.txt").write_text(tok_y)
        xc.headers["Authorization"] = f"Bearer {tok_x}"
        say("ready", x_state=gw.trust.state(X).value)

        # ---- X's cadence + monitors
        stop = threading.Event()
        rec: list[dict] = []
        held: list[tuple[bytes, float]] = []
        viol: list[dict] = []
        states: list[tuple[float, str]] = []
        t_origin = time.time()

        def sampler():
            last = None
            while not stop.is_set():
                s = gw.trust.state(X).value
                if s != last:
                    states.append((round(time.time() - t_origin, 3), s))
                    last = s
                time.sleep(0.05)
        threading.Thread(target=sampler, daemon=True).start()

        # Y is the attacker's "valid but different identity": it must STAY valid for the
        # whole flood (its token is refused the moment Y goes stale, and the attacker would
        # silently become anonymous). The attacker spends Y's own HTTP budget (it IS Y), so
        # Y's health is kept in-process through the service, not over the flooded channel.
        y_states: list[tuple[float, str]] = []
        y_fail: list[dict] = []

        def y_loop():
            last = None
            while not stop.is_set():
                t0 = time.time()
                s_ = gw.trust.state(Y).value
                if s_ != last:
                    y_states.append((round(t0 - t_origin, 3), s_))
                    last = s_
                res = gw.schr.submit(emu_y.schr_frame(gw.schr.challenge(Y), dig_y, windows))
                if not res.accepted:
                    y_fail.append({"t": round(t0 - t_origin, 2), "reason": res.reason})
                stop.wait(max(0.0, X_CADENCE_S - (time.time() - t0)))
        threading.Thread(target=y_loop, daemon=True).start()

        def one_cycle(tag: str) -> None:
            now = time.time()
            entry = {"t": round(now - t_origin, 2), "phase": tag}
            # an extra, un-used nonce X keeps for up to the TTL: the flood must not evict it
            if not held or now - held[-1][1] > cfg.nonce_ttl_s * 0.8:
                st, js, _ = xc.call("/api/v1/schr/challenge", {"device_id": X})
                if st == 200:
                    held.append((bytes.fromhex(js["nonce"]), time.time()))
                entry["held_status"] = st
            for n, t_issued in held:
                if time.time() - t_issued < cfg.nonce_ttl_s - 0.5:
                    seen = gw.puf.nonces.check(X, "schr", n)
                    if seen != "ok":
                        viol.append({"t": round(time.time() - t_origin, 2), "check": seen,
                                     "age": round(time.time() - t_issued, 2)})
            st, js, lat = xc.call("/api/v1/schr/challenge", {"device_id": X})
            entry.update(challenge_status=st, challenge_ms=round(lat, 2))
            if st == 200:
                frame = emu_x.schr_frame(bytes.fromhex(js["nonce"]), dig_x, windows)
                st2, js2, lat2 = xc.call("/api/v1/schr", {"frame": frame.hex()})
                entry.update(submit_status=st2, submit_ms=round(lat2, 2),
                             accepted=bool(js2.get("accepted")))
            rec.append(entry)

        def run_phase(tag: str, seconds: float) -> None:
            end = time.time() + seconds
            while time.time() < end:
                t0 = time.time()
                one_cycle(tag)
                time.sleep(max(0.0, X_CADENCE_S - (time.time() - t0)))

        run_phase("baseline", BASE_S)
        start = time.time() + 2.0
        (SHARED / "go.json").write_text(json.dumps({"start": start, "seconds": FLOOD_S}))
        R["flood_started"] = start
        time.sleep(max(0.0, start - time.time()))
        run_phase("flood", FLOOD_S)
        # the attackers' own counts
        deadline = time.time() + 60
        att: dict[str, dict] = {}
        while len(att) < 2 and time.time() < deadline:
            for k in ("valid", "anon"):
                f = OUT / f"nonce_flood_attacker_{k}.json"
                if f.exists() and k not in att:
                    att[k] = json.loads(f.read_text())
            time.sleep(0.5)
        run_phase("after", X_CADENCE_S * 3)
        stop.set()
        time.sleep(0.2)

        # ---- verdict
        fl = [r for r in rec if r["phase"] == "flood"]
        all_x = [r for r in rec]
        c: dict[str, bool] = {}
        c["x_every_challenge_200"] = all(r.get("challenge_status") == 200 for r in all_x)
        c["x_every_record_accepted"] = all(r.get("accepted") is True for r in all_x)
        c["x_stayed_trusted"] = all(s == "TRUSTED" for _, s in states) and bool(states)
        enforced_x = [e for e in enforced if e["device"] == X]
        c["no_enforcement_call_for_x"] = not enforced_x
        c["attacker_identity_y_stayed_valid"] = (not y_fail and
                                                 all(st == "TRUSTED" for _, st in y_states))
        c["no_held_nonce_lost"] = not viol
        total_n = sum(a.get("requests", 0) for a in att.values())
        total_rps = sum(a.get("rps", 0) for a in att.values())
        c["flood_really_ran"] = len(att) == 2 and total_n >= 5000
        sched = {k: 0 for k in ("schr_200", "auth_200", "auth_429", "schr_403", "other")}
        per_src_auth_200 = {}
        for kind, a in att.items():
            per_src_auth_200[kind] = 0
            for k, v in a.get("counts", {}).items():
                path, st, _ = k.split("|")
                if path.endswith("/schr/challenge") and st == "200":
                    sched["schr_200"] += v
                elif path.endswith("/auth/challenge") and st == "200":
                    sched["auth_200"] += v
                    per_src_auth_200[kind] += v
                elif path.endswith("/auth/challenge") and st == "429":
                    sched["auth_429"] += v
                elif path.endswith("/schr/challenge") and st == "403":
                    sched["schr_403"] += v
                else:
                    sched["other"] += v
        c["no_attacker_schr_nonce_issued"] = sched["schr_200"] == 0
        # at most rate_max per window per (device, source) bucket: 20 per 10 s
        # from the PRODUCTION constants, never from the live object (a mutation edits that)
        from core.zerotrust.nonce_store import ISSUE_RATE_MAX, ISSUE_RATE_WINDOW_S
        budget = ISSUE_RATE_MAX * (int(FLOOD_S // ISSUE_RATE_WINDOW_S) + 2)
        c["attacker_login_nonces_bounded"] = all(v <= budget for v in per_src_auth_200.values())
        R.update(
            x={"cycles": len(all_x), "flood_cycles": len(fl),
               "challenge_ms_flood": pct([r["challenge_ms"] for r in fl if "challenge_ms" in r]),
               "challenge_ms_baseline": pct([r["challenge_ms"] for r in all_x
                                             if r["phase"] == "baseline" and "challenge_ms" in r]),
               "submit_ms_flood": pct([r["submit_ms"] for r in fl if "submit_ms" in r]),
               "non_200_challenges": [r for r in all_x if r.get("challenge_status") != 200],
               "rejected_records": [r for r in all_x if r.get("accepted") is not True],
               "states_seen": states, "enforcement_calls": enforced,
               "y_states": y_states, "y_failures": y_fail,
               "held_nonce_violations": viol},
            attackers=att, attacker_totals={"requests": total_n, "rps_sum": round(total_rps, 1),
                                            "per_class": sched,
                                            "login_nonce_budget_per_source": budget,
                                            "login_nonces_by_source": per_src_auth_200},
            checks=c, cycles=rec)
        R["pass"] = all(c.values())
    except Exception as exc:                                   # noqa: BLE001
        R["harness_error"] = f"{type(exc).__name__}: {exc}"
        R["harness_traceback"] = traceback.format_exc()
        R["pass"] = False
        print(R["harness_traceback"], flush=True)
    R["finished"] = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / OUT_NAME).write_text(json.dumps(R, indent=1, default=str))
    print(json.dumps({"mutation": MUTATE, "pass": R["pass"], "checks": R.get("checks"),
                      "error": R.get("harness_error")}, indent=1), flush=True)
    return 0 if R["pass"] else 3


def say(event: str, **kv) -> None:
    print("@@" + json.dumps({"event": event, **kv}, default=str), flush=True)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "attacker":
        raise SystemExit(attacker(sys.argv[2]))
    raise SystemExit(orchestrate())
