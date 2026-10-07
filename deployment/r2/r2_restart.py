"""R2: the counter and the verifier's keys survive a gateway PROCESS restart.

    ZT_R2_PHASE=restart_a   enrol a device, accept records 1..5, leave state behind
    ZT_R2_PHASE=restart_b   a NEW process on the same PostgreSQL volume and the same
                            SoftHSM token volume: the device is still enrolled, its
                            keys are still in the token, the counter is where it was

Run by ``verify_r2.py`` as two separate ``docker compose run`` invocations (the
gateway container is gone between them; only the two volumes persist). The
nonce store is in memory ON PURPOSE, so every nonce issued before the restart is
unknown after it: a record captured before cannot be replayed into the new process
by its nonce, and not by its counter either.
"""
from __future__ import annotations

import json
import re
import time
import traceback

from deployment.r1 import r1_harness as H            # FIRST: process env + log sinks

STATE = H.OUT / "restart_state.json"


def init_token_once() -> dict:
    listing = H.sh(["softhsm2-util", "--show-slots"], check=False).stdout
    if re.search(rf"Label:\s+{re.escape(H.HSM_LABEL)}\s*$", listing, re.M):
        return {"reused": True}
    return {"reused": False, **H.init_softhsm()}


def phase_a() -> dict:
    from tests.r2_support import gateway_stack
    out = {"token": init_token_once()}
    stack = gateway_stack()
    rd = stack.provision("rst-1")
    accepted = [stack.submit(rd, counter=i).accepted for i in range(1, 6)]
    last = stack.frame(rd, counter=5)                  # a record with a LIVE nonce, never submitted
    pending = stack.frame(rd, counter=6)
    dev = rd.device
    STATE.write_text(json.dumps({
        "silicon_seed": dev.puf.silicon_seed.hex(), "helper": dev.helper.to_dict(),
        "cert_pem": rd.cert_pem.decode(), "config_digest": rd.config_digest.hex(),
        "last_counter": 5, "pending_frame_with_pre_restart_nonce": pending.hex(),
        "replayed_frame_with_pre_restart_nonce": last.hex()}))
    out.update(records_accepted=accepted, last_counter_in_db=stack.store.last_counter("rst-1"),
               backend=stack.store.backend)
    return out


def phase_b() -> dict:
    import numpy as np
    from core.zerotrust import schr
    from hw_sim.emulated_device import EmulatedDevice
    from hw_sim.sram_puf import HelperData, SimSramPuf
    from tests.r2_support import RigDevice, gateway_stack, sample_windows
    out = {"token": init_token_once()}
    st = json.loads(STATE.read_text())
    stack = gateway_stack()
    out["still_enrolled"] = stack.registry.is_enrolled("rst-1")
    out["last_counter_after_restart"] = stack.store.last_counter("rst-1")
    out["nonce_outstanding_after_restart"] = stack.registry.nonces.outstanding("rst-1", "schr")
    dev = EmulatedDevice("rst-1", SimSramPuf(bytes.fromhex(st["silicon_seed"])),
                         HelperData.from_dict(st["helper"]), stack.cfg)
    dev.boot()                       # the SAME chip reconstructs the SAME keys
    dev.counter = st["last_counter"]
    rd = RigDevice(dev, st["cert_pem"].encode(), 0, bytes.fromhex(st["config_digest"]),
                   sample_windows(1))
    r_old = stack.service.submit(bytes.fromhex(st["replayed_frame_with_pre_restart_nonce"]))
    r_pending = stack.service.submit(bytes.fromhex(st["pending_frame_with_pre_restart_nonce"]))
    r_equal = stack.submit(rd, counter=5)
    r_back = stack.submit(rd, counter=3)
    r_next = stack.submit(rd, counter=6)
    out.update(
        replay_of_pre_restart_frame=[r_old.accepted, r_old.reason],
        pending_pre_restart_nonce=[r_pending.accepted, r_pending.reason],
        equal_counter_fresh_nonce=[r_equal.accepted, r_equal.reason],
        rollback_fresh_nonce=[r_back.accepted, r_back.reason],
        next_counter=[r_next.accepted, r_next.reason],
        last_counter_final=stack.store.last_counter("rst-1"), backend=stack.store.backend)
    out["pass"] = bool(
        out["still_enrolled"] and out["last_counter_after_restart"] == 5
        and out["nonce_outstanding_after_restart"] == 0
        and not r_old.accepted and r_old.reason == "nonce_unknown"
        and not r_pending.accepted and r_pending.reason == "nonce_unknown"
        and not r_equal.accepted and r_equal.reason == "counter_replay"
        and not r_back.accepted and r_back.reason == "counter_rollback"
        and r_next.accepted and out["last_counter_final"] == 6
        and out["backend"] == "postgresql")
    return out


def main(phase: str) -> int:
    res = {"phase": phase, "started": time.time()}
    try:
        res.update(phase_a() if phase == "restart_a" else phase_b())
    except Exception as exc:                                   # noqa: BLE001
        # the harness's own crash is RECORDED and the exit code says so
        res["harness_error"] = f"{type(exc).__name__}: {exc}"
        res["harness_traceback"] = traceback.format_exc()
        print(res["harness_traceback"], flush=True)
    res["finished"] = time.time()
    H.OUT.mkdir(parents=True, exist_ok=True)
    (H.OUT / f"{phase}.json").write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps({k: v for k, v in res.items() if k != "harness_traceback"}, default=str),
          flush=True)
    ok = "harness_error" not in res and (phase == "restart_a" or res.get("pass"))
    return 0 if ok else 3
