"""R2 Step 3b, INSIDE the QEMU guest: the REVOKED path under a real kernel, ext4 and
virtio-blk, killed by a SIGKILL of the whole VM. TIER: SW-MEASURED (emulated power
loss, VM, TCG). Durability only -- no latency or rate number comes from here.

    python -m deployment.r2.vm.guest_e2e <mode> <arg>      (started by guest_init.sh)

Control channel = /dev/ttyS1 (a unix socket on the host). Lines:
    guest -> host  "@@EV {json}"        an event (enrolled, start, ack, durable, result)
    guest -> host  "@@STEP n label"     about to perform durable op n; BLOCKS for a reply
    host  -> guest "c"                  continue (the host SIGKILLs qemu instead at the target)

modes
  validate        write A (no sync) and B (fsync + dir fsync), then signal READY and block
  validate_check  report A and B after the kill + reboot
  drive           fresh lab: PKI, broker, token, bystander + target enrolled through the
                  production calls, os.sync(); then markers ON and the real
                  ResponseEngine revokes the target (publish -> SQLite -> fsync -> ack)
  verify          after the kill + reboot: broker up, production start-up (bootstrap incl.
                  recover_revocations unless ZT_CRASH_NO_RECOVERY=1), checks (1)-(5)
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

CTL = open("/dev/ttyS1", "r+b", buffering=0)
_LOCK = threading.Lock()
_N = [0]
_ON = [False]


def _line() -> str:
    b = bytearray()
    while not b.endswith(b"\n"):
        c = CTL.read(1)
        if c:
            b += c
    return b.decode().strip()


def ev(**kv) -> None:
    with _LOCK:
        CTL.write(("@@EV " + json.dumps(kv, default=str) + "\n").encode())


def step(label: str) -> None:
    if not _ON[0]:
        return
    with _LOCK:
        _N[0] += 1
        CTL.write(f"@@STEP {_N[0]} {label}\n".encode())
        _line()                                   # blocks; the target never gets a reply


def instrument(gw) -> None:
    """A step marker BEFORE every durability-relevant op of the REVOKED path:
    file creation (open for write), fsync / fdatasync / rename / replace / unlink
    of files under the lab state,
    and every mutating SQLite statement (R2Store, the PUF registry's store)."""
    roots = ("/pki", "/broker-certs", "/state", "/tmp/r1dev")

    def _p(x) -> str:
        if isinstance(x, int):
            try:
                return os.readlink(f"/proc/self/fd/{x}")
            except OSError:
                return f"fd{x}"
        return os.fsdecode(x)

    def wrap(name):
        real = getattr(os, name)

        def w(*a, **k):
            p = _p(a[0])
            if p.startswith(roots):
                step(f"{name}:{p}")
            return real(*a, **k)
        setattr(os, name, w)
    for n in ("fsync", "fdatasync", "replace", "rename", "unlink"):
        wrap(n)
    import builtins
    real_open = builtins.open

    def o_(file, mode="r", *a, **k):            # file CREATION (temp files of write_durable/stage)
        if isinstance(file, (str, bytes, os.PathLike)) and any(c in mode for c in "wxa"):
            p = os.fsdecode(file)
            if p.startswith(roots):
                step(f"create:{p}")
        return real_open(file, mode, *a, **k)
    builtins.open = o_

    class Cur:
        def __init__(self, c):
            self._c = c

        def execute(self, sql, *a):
            if sql.lstrip().split(None, 1)[0].upper() in ("INSERT", "UPDATE", "DELETE",
                                                          "REPLACE"):
                step("sqlite:" + " ".join(sql.split()[:3]))
            return self._c.execute(sql, *a)

        def __getattr__(self, k):
            return getattr(self._c, k)

    class Conn:
        def __init__(self, c):
            self._c = c

        def cursor(self, *a):
            return Cur(self._c.cursor(*a))

        def execute(self, sql, *a):
            return Cur(self._c).execute(sql, *a)

        def __getattr__(self, k):
            return getattr(self._c, k)
    if getattr(gw.r2store, "_sqlite", None) is not None:
        gw.r2store._sqlite = Conn(gw.r2store._sqlite)


# --------------------------------------------------------------------------- validation
VAL = Path("/state/val")


def validate(_arg: str) -> int:
    VAL.mkdir(parents=True, exist_ok=True)
    fd = os.open(VAL, os.O_RDONLY)
    os.fsync(fd)                                  # the directory itself exists durably
    os.close(fd)
    os.sync()
    time.sleep(1)
    with open(VAL / "unsynced.txt", "wb") as f:   # A: written, never synced
        f.write(b"A" * 4096)
    with open(VAL / "synced.txt", "wb") as f:     # B: fsync + directory fsync
        f.write(b"B" * 4096)
        f.flush()
        os.fsync(f.fileno())
    fd = os.open(VAL, os.O_RDONLY)
    os.fsync(fd)
    os.close(fd)
    ev(event="READY")
    _line()                                       # the host kills the VM here
    return 0


def validate_check(_arg: str) -> int:
    got = {}
    for n in ("unsynced.txt", "synced.txt"):
        p = VAL / n
        got[n] = {"exists": p.exists(), "len": p.stat().st_size if p.exists() else None,
                  "content_ok": p.exists() and p.read_bytes() == (b"A" if n[0] == "u" else b"B") * 4096}
    ev(event="result", files=got,
       unsynced_lost=not got["unsynced.txt"]["content_ok"],
       synced_survives=got["synced.txt"]["content_ok"])
    return 0


# --------------------------------------------------------------------------- the lab
def broker_up() -> None:
    for d in ("/mosquitto/config", "/mosquitto/data"):
        Path(d).mkdir(parents=True, exist_ok=True)
    if not Path("/mosquitto/certs").exists():
        os.symlink("/broker-certs", "/mosquitto/certs")
    subprocess.run(["chown", "-R", "mosquitto", "/mosquitto/data"], check=False)
    subprocess.Popen(["mosquitto", "-c", "/repo/config/mosquitto/mosquitto.conf"],
                     stdout=open("/state/broker.log", "ab"), stderr=subprocess.STDOUT)
    import socket
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", 8883), timeout=1).close()
            return
        except OSError:
            time.sleep(0.3)
    raise RuntimeError("broker did not come up")


def drive(_arg: str) -> int:
    from types import SimpleNamespace
    Path("/state").mkdir(exist_ok=True)
    Path("/out").mkdir(exist_ok=True)
    subprocess.run([sys.executable, "-m", "deployment.r2.revocation_pki", "/pki",
                    "/broker-certs"], check=True, cwd="/repo")
    broker_up()
    from deployment.r2 import powerloss_e2e as P             # softhsm on /state, env
    P._softhsm()
    X = P.X
    from core.ai_defense.attack_classifier import AttackType
    from core.zerotrust.consensus import Verdict
    from core.zerotrust.trust_state import TrustState
    gw = X.Lite()
    by = X.enrol(gw, "crash-bystander", "10.7.0.2")
    serial = X.enrol(gw, P.TARGET, "10.7.1.2")
    ev(event="enrolled", serial=serial, bystander_serial=by,
       baseline_accepted=X._accepted(X._probe(P.TARGET)),
       bystander_accepted=X._accepted(X._probe("crash-bystander")))
    gw.identity.wait_durable(30.0)
    os.sync()                                      # the disk is clean HERE
    time.sleep(2)
    os.sync()
    verdict = Verdict(P.TARGET, True, True, 10, 100, 0, 0.0, TrustState.REVOKED, ["vm"])
    clf = SimpleNamespace(attack_type=next(iter(AttackType)).name)
    instrument(gw)
    _ON[0] = True
    ev(event="start")
    res = gw.resp._handle_consensus(P.TARGET, clf, verdict, time.perf_counter_ns())
    step("ack")                                    # the ACK leaves the gateway after this
    ev(event="ack", state=res.trust_state, success=res.success)
    ok = gw.identity.wait_durable(30.0)
    step("durable")
    _ON[0] = False
    ev(event="durable", ok=ok, steps=_N[0])
    return 0


def verify(arg: str) -> int:
    """(1) broker refuses the serial  (2) the next re-issue contains it  (3) device
    REVOKED  (4) ledger has it  (5) no acked revocation lost -- plus the bystander
    accept-good control on the SAME broker (crash_e2e.child_verify)."""
    spec = json.loads(base64.urlsafe_b64decode(arg + "=" * (-len(arg) % 4)))
    from deployment.r2 import powerloss_e2e as P
    X = P.X
    from core.zerotrust.revocation_ledger import RevocationLedger
    broker_up()
    serial, acked = spec["serial"], spec["acked"]
    R: dict = {"event": "result", "spec": spec}
    led = RevocationLedger(X.LEDGER)
    R["ledger_has_it_before_start"] = led.is_revoked(serial)
    R["published_crl_has_it_before_start"] = X.AUTH_CRL.exists() and serial in X._serials_in(X.AUTH_CRL)
    R["broker_copy_has_it_before_start"] = X.BROKER_COPY.exists() and serial in X._serials_in(X.BROKER_COPY)
    trace = (R["ledger_has_it_before_start"] or R["published_crl_has_it_before_start"]
             or R["broker_copy_has_it_before_start"])
    expect = acked or trace
    R["expect_revoked"] = expect
    p = subprocess.run([sys.executable, "-m", "deployment.r2.crash_e2e", "child", "verify",
                        P.TARGET, "1" if expect else "0"], capture_output=True, text=True,
                       timeout=1800, cwd="/repo")
    evs = [json.loads(ln[2:]) for ln in p.stdout.splitlines() if ln.startswith("@@")]
    v = next((e for e in evs if e.get("event") == "verify"), None)
    R["verify"], R["verify_rc"] = v, p.returncode
    if v is None:
        R["verify_stderr"] = p.stderr[-2500:]
    after = RevocationLedger(X.LEDGER).is_revoked(serial)
    R["checks"] = {
        "1_broker_refuses": bool(v and v.get("a_broker_refuses")) if expect else None,
        "2_next_reissue_contains_it": bool(v and v.get("b_openssl_lists_it")
                                           and v.get("b_gateway_publish_keeps_it")) if expect else None,
        "3_device_revoked": bool(v and v.get("c_trust_revoked")) if expect else None,
        "4_ledger_has_it": after if expect else None,
        "5_acked_not_lost": (not acked) or bool(v and v.get("pass") and after),
        "bystander_accepted_same_broker": bool(v and v.get("bystander_accepted")),
    }
    R["pass"] = bool(v and v.get("pass")) and R["checks"]["5_acked_not_lost"] and (after if expect else True)
    ev(**R)
    return 0


def main(argv: list[str]) -> int:
    return {"validate": validate, "validate_check": validate_check, "drive": drive,
            "verify": verify}[argv[0]](argv[1] if len(argv) > 1 else "")


if __name__ == "__main__":
    try:
        rc = main(sys.argv[1:])
    except Exception as exc:                                  # noqa: BLE001 -- to the host
        import traceback
        ev(event="error", error=f"{type(exc).__name__}: {exc}", tb=traceback.format_exc()[-3000:])
        rc = 2
    sys.exit(rc)
