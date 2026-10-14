"""R2 Step 3b, the HOST side (runs in the ztiot-vm-qemu container, volume
ztiot-vm-scratch at /vm, output at /out). QEMU in SOFTWARE EMULATION (TCG, no KVM).

    python /repo/deployment/r2/vm/run_vm_powerloss.py validate
    python /repo/deployment/r2/vm/run_vm_powerloss.py campaign [--no-recovery] [--seed N] [--n 24]

Each crash point: a fresh qcow2 overlay on the golden disk; boot `drive`; the guest
announces every durable op on ttyS1 and blocks; at the target the host SIGKILLs the
qemu process (the power cut); boot `verify` on the same disk. TIER: SW-MEASURED
(emulated power loss, VM, TCG). Durability only: no latency or rate numbers.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import random
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

VM, OUT = Path("/vm"), Path("/out")
CACHE = "writeback"          # never "unsafe"


def qemu_cmd(disk: Path, sock: Path, console: Path, mode: str, arg: str, norecov: bool) -> list[str]:
    append = (f"root=/dev/vda rw rootfstype=ext4 console=ttyS0 panic=-1 "
              f"init=/repo/deployment/r2/vm/guest_init.sh zt.mode={mode} zt.arg={arg or '-'}"
              + (" zt.norecov=1" if norecov else ""))
    # -smp 1: at 39679d8 two VERIFY boots of 22 panicked under TCG -smp 2 (int3 oops in
    # sched_clock while the kernel patched its own text across vCPUs) and ran no check
    return ["qemu-system-x86_64", "-accel", "tcg", "-machine", "q35", "-cpu", "max",
            "-m", "3072", "-smp", "1", "-nographic", "-no-reboot", "-nodefaults",
            "-kernel", str(VM / "vmlinuz"), "-initrd", str(VM / "initrd"), "-append", append,
            "-drive", f"file={disk},if=virtio,format=qcow2,cache={CACHE}",
            "-serial", f"file:{console}",
            "-chardev", f"socket,id=ctl,path={sock},server=on,wait=on",
            "-serial", "chardev:ctl"]


def boot(disk: Path, tag: str, mode: str, arg: str = "", on_step=None, kill_on=None,
         norecov: bool = False, timeout: float = 3600) -> dict:
    """One guest boot. on_step(n, label) -> True to SIGKILL qemu at that step."""
    rd = OUT / "boots"
    rd.mkdir(parents=True, exist_ok=True)
    sock, console = Path(f"/tmp/{tag}_{mode}.sock"), rd / f"{tag}_{mode}.console.log"
    sock.unlink(missing_ok=True)
    cmd = qemu_cmd(disk, sock, console, mode, arg, norecov)
    t0 = time.time()
    q = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=open(rd / f"{tag}_{mode}.qemu.err", "wb"))
    for _ in range(200):
        if sock.exists():
            break
        time.sleep(0.05)
    s = socket.socket(socket.AF_UNIX)
    s.connect(str(sock))
    f = s.makefile("rwb", buffering=0)
    R = {"mode": mode, "cmd": cmd, "events": [], "steps": [], "killed_at": None}
    try:
        while True:
            if time.time() - t0 > timeout:
                R["timeout"] = True
                q.kill()
                break
            line = f.readline()
            if not line:
                break
            line = line.decode(errors="replace").strip()
            if line.startswith("@@EV "):
                e = json.loads(line[5:])
                R["events"].append(e)
                if kill_on and kill_on(e):
                    os.kill(q.pid, signal.SIGKILL)
                    R["killed_at"] = e.get("event")
                    break
            elif line.startswith("@@STEP "):
                _, n, label = line.split(" ", 2)
                R["steps"].append(label)
                if on_step and on_step(int(n), label):
                    os.kill(q.pid, signal.SIGKILL)        # THE POWER CUT, guest blocked at step n
                    R["killed_at"] = {"n": int(n), "label": label}
                    break
                f.write(b"c\n")
    finally:
        q.wait()
        s.close()
    R["qemu_rc"], R["s"] = q.returncode, round(time.time() - t0, 1)
    return R


def overlay(tag: str) -> Path:
    d = VM / "runs"
    d.mkdir(exist_ok=True)
    p = d / f"{tag}.qcow2"
    p.unlink(missing_ok=True)
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-b", str(VM / "golden.raw"),
                    "-F", "raw", str(p)], check=True)
    return p


def _ev(R: dict, name: str) -> dict | None:
    return next((e for e in R["events"] if e.get("event") == name), None)


def validate() -> int:
    disk = overlay("validate")
    a = boot(disk, "validate", "validate", kill_on=lambda e: e.get("event") == "READY")
    b = boot(disk, "validate", "validate_check")
    res = _ev(b, "result") or {}
    out = {"tier": "SW-MEASURED (emulated power loss, VM, TCG)", "cache": CACHE,
           "qemu_cmd": a["cmd"], "kill": a["killed_at"], "kill_qemu_rc": a["qemu_rc"],
           "check": res, "unsynced_lost": res.get("unsynced_lost"),
           "synced_survives": res.get("synced_survives"),
           "pass": a["killed_at"] == "READY" and res.get("unsynced_lost") is True
           and res.get("synced_survives") is True}
    (OUT / "vm_validate.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("kill", "unsynced_lost", "synced_survives", "pass")}))
    disk.unlink(missing_ok=True)
    return 0 if out["pass"] else 1


def campaign(a) -> int:
    label = "mut_norecovery" if a.no_recovery else "recovery_on"
    cnt_file = OUT / "vm_count.json"
    if cnt_file.exists():
        count = json.loads(cnt_file.read_text())
    else:
        disk = overlay("count")
        c = boot(disk, "count", "drive")
        count = {"steps": c["steps"], "events": c["events"], "s": c["s"]}
        cnt_file.write_text(json.dumps(count, indent=1))
        disk.unlink(missing_ok=True)
        if not _ev(c, "durable"):
            print(json.dumps({"count_failed": c["events"][-3:]}))
            return 2
    steps = count["steps"]
    rng = random.Random(a.seed)
    idx = sorted(rng.sample(range(1, len(steps) + 1), min(a.n, len(steps))))
    R = {"tier": "SW-MEASURED (emulated power loss, VM, TCG)", "seed": a.seed,
         "label": label, "no_recovery_mutation": a.no_recovery, "cache": CACHE,
         "git_sha": (VM / "golden.sha").read_text().strip(), "n_steps": len(steps),
         "chosen": idx, "runs": []}
    for n in idx:
        tag = f"{label}_{n:03d}"
        disk = overlay(tag)
        d = boot(disk, tag, "drive", on_step=lambda k, _l, n=n: k == n)
        enrolled, ack = _ev(d, "enrolled"), _ev(d, "ack")
        row = {"n": n, "label": steps[n - 1], "killed_at": d["killed_at"],
               "acked": ack is not None, "drive_events": d["events"]}
        if enrolled is None or d["killed_at"] is None:
            row.update(pass_=False, error="drive did not reach the crash point")
        else:
            arg = base64.urlsafe_b64encode(json.dumps(
                {"serial": enrolled["serial"], "acked": ack is not None}).encode()).decode().rstrip("=")
            v = boot(disk, tag, "verify", arg=arg, norecov=a.no_recovery)
            res = _ev(v, "result") or {"error": _ev(v, "error")}
            row.update(verify=res, pass_=bool(res.get("pass")))
        disk.unlink(missing_ok=True)
        R["runs"].append(row)
        print(json.dumps({"n": n, "label": row["label"], "acked": row["acked"],
                          "pass": row["pass_"], "checks": (row.get("verify") or {}).get("checks")}),
              flush=True)
    rs = R["runs"]
    R["summary"] = {"crash_points": len(rs), "acked": sum(r["acked"] for r in rs),
                    "acked_lost": sum(1 for r in rs if r["acked"] and not r["pass_"]),
                    "fail": sum(not r["pass_"] for r in rs),
                    "all_pass": all(r["pass_"] for r in rs)}
    (OUT / f"vm_campaign_{label}.json").write_text(json.dumps(R, indent=1, default=str))
    print(json.dumps(R["summary"]))
    return 0 if R["summary"]["all_pass"] else 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["validate", "campaign"])
    ap.add_argument("--no-recovery", action="store_true")
    ap.add_argument("--seed", type=int, default=20261013)
    ap.add_argument("--n", type=int, default=24)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    return validate() if a.mode == "validate" else campaign(a)


if __name__ == "__main__":
    sys.exit(main())
