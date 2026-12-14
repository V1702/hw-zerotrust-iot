"""L-07 (#8) board harness (C-40): acquisition only. It writes the records of docs/prereg_r3_l07_reverify.md and judges
nothing; verdicts come from l07_analyze.py on the committed raw. Only segment B1 is built.

    python -m vlsi.r3.host.l07_session start B1      # board: detached run (pid + log)
    python -m vlsi.r3.host.l07_session run B1        # board: foreground (what `start` launches)
    python -m vlsi.r3.host.l07_session resume RAW    # board: after a host crash, one retry per block
    python -m vlsi.r3.host.l07_session smoke         # board: connect/program/record/stop/resume; SMOKE - NOT EVIDENCE

One raw .jsonl per segment, fsynced line by line; after every block a checkpoint and the raw's sha256 in RAW.sha256.jsonl.
`start` and `run` need a clean checkout at the harness-pin commit. Keys live in process memory only.
"""
from __future__ import annotations

import hashlib
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

from vlsi.r3.host import drift_legs as DL
from vlsi.r3.host import r3_ref
from vlsi.r3.host import r3_session as S
from vlsi.r3.host.cm_check_c import Recorder

REPO = Path(__file__).resolve().parents[3]
REPORTS = REPO / "vlsi" / "reports"
BUILD = REPO / "vlsi" / "r3" / "build"
PIN_DOC = "docs/prereg_r3_l07_amendment_harness_pin.md"
CFG = json.loads((REPO / "config" / "r3_reverify_l07.json").read_text(encoding="utf-8"))
SMOKE_LABEL = "SMOKE - NOT EVIDENCE"
N_ENROL, N_BOOTS = 10, CFG["puf_reliability"]["n_boots"]
# record contract: field -> type, checked as written (no value is compared with anything)
FIELDS = {
    "ring_lock": {"lock": dict, "routed": dict},
    "puf_enrol": {"bitstream_sha256": str, "enrolled": bool, "helper_written": bool, "key_nonzero": bool},
    "puf_reliability": {"boot": int, "bitstream_sha256": str, "key_is_zero": int, "ack_mac_ok": bool},
}


def export_sha() -> str:
    """The prod ring-loop export's hash as the L-06 build record committed it (LF endings)."""
    res = json.loads((REPO / CFG["bitstream_source"].split()[0]).read_text(encoding="utf-8"))
    return next(c for c in res["lines"] if c["name"] == "post_route_reports_committed")["actual"]["sha256"]["r3_prod_ring_loops.txt"]


def ring_export(rig) -> bytes:
    return rig.build_file("r3_prod_ring_loops.txt").replace(b"\r\n", b"\n")


def identity_problem(rig) -> str | None:
    """Checked before start and resume write or program anything."""
    try:
        if rig.serial() != CFG["board_serial"]:
            return "board serial mismatch"
        if rig.sha("prod") != CFG["bitstream_sha256"] or rig.sha("enrol") != CFG["enrol_bitstream_sha256"]:
            return "bitstream hash mismatch"
        if hashlib.sha256(ring_export(rig)).hexdigest() != export_sha():
            return "r3_prod_ring_loops.txt is not the export of the L-06 build"
    except Exception as exc:                                # noqa: BLE001 -- any doubt refuses
        return f"{type(exc).__name__}: {exc}"
    return None


class Stop(Exception):
    """A device-side failure: recorded, final, no resume."""


class Ctx:
    def __init__(self, rec: Recorder, rig, smoke: bool):
        self.rec, self.rig, self.smoke = rec, rig, smoke
        self.helper: list[list[int]] | None = None
        self.keys: dict | None = None
        self.commit: str | None = None
        self.block, self.attempt = None, 0

    def put(self, kind: str, **kw) -> None:
        extra = {"label": SMOKE_LABEL} if self.smoke else {}
        self.rec.append({"kind": kind, "block": self.block, "attempt": self.attempt, **kw, **extra})

    def record(self, check: str, rec: dict) -> None:
        want = FIELDS[check]
        bad = sorted(k for k in set(want) | set(rec) if k not in rec or type(rec[k]) is not want.get(k))
        if bad:
            raise Stop(f"{check}: record does not match the contract: {bad}")
        self.put("record", check=check, rec=rec)


# --------------------------------------------------------------------------- B1
def read_counts(ctx: Ctx) -> list[list[int]]:
    return [ctx.rig.boot("enrol", None, None).puf_counts() for _ in range(N_ENROL)]


def keys_from(counts: list[list[int]], helper: list[list[int]]) -> tuple[dict, str]:
    """(keys, commitment): the commitment is public and tells a re-derivation that gave another response."""
    from core.zerotrust.key_hierarchy import commitment
    from vlsi.r3.host.hw_stages import DEVICE_ID
    mean = [statistics.fmean(c[i] for c in counts) for i in range(16)]
    resp = r3_ref.puf_response([round(m) for m in mean], helper)
    return r3_ref.derive(resp, DEVICE_ID), commitment(r3_ref.fingerprint(resp, DEVICE_ID), DEVICE_ID).hex()


def b_ring_lock(ctx: Ctx) -> None:
    from vlsi.r3.host.reverify_l07 import (
        fixed_nets,
        rings_from_export,
        rings_from_lock_tcl,
    )
    tcl = (REPO / "vlsi" / "r3" / "constraints" / "r3_ro_loop.tcl").read_text(encoding="utf-8")
    export = ring_export(ctx.rig)
    ctx.put("ring_export", sha256=hashlib.sha256(export).hexdigest(), bitstream_sha256=ctx.rig.sha("prod"))
    ctx.record("ring_lock", {"lock": rings_from_lock_tcl(tcl),
                             "routed": rings_from_export(export.decode("utf-8"), fixed_nets(tcl))})


def b_enrol(ctx: Ctx) -> None:
    from vlsi.r3.host import r3_hw
    counts = read_counts(ctx)
    mean = [statistics.fmean(c[i] for c in counts) for i in range(16)]
    ctx.helper = r3_ref.choose_helper(mean)
    ctx.keys, ctx.commit = keys_from(counts, ctx.helper)
    hb = r3_ref.helper_bytes(ctx.helper)
    b = ctx.rig.boot("enrol", ctx.helper, ctx.keys)
    written = b.rd(r3_hw.R_HELPER_HI).to_bytes(4, "big") + b.rd(r3_hw.R_HELPER_LO).to_bytes(4, "big") == hb
    ctx.put("enrolment", counts=counts, helper_public=hb.hex(), commitment=ctx.commit)    # public values only
    ctx.record("puf_enrol", {"bitstream_sha256": ctx.rig.sha("enrol"), "enrolled": len(counts) == N_ENROL,
                             "helper_written": written, "key_nonzero": b.rd(r3_hw.R_KEY_IS_ZERO) == 0})


def b_boot(ctx: Ctx, i: int) -> None:
    from vlsi.r3.host import r3_hw
    if ctx.keys is None:                  # resumed process: re-read the enrol boots under the STORED helper
        ctx.keys, got = keys_from(read_counts(ctx), ctx.helper)
        if got != ctx.commit:             # a key that cannot match would read as failed boots
            raise Stop("the re-read enrol response differs from the enrolment's commitment")
    b = ctx.rig.boot("prod", ctx.helper, ctx.keys)
    kz = b.rd(r3_hw.R_KEY_IS_ZERO)
    ack = b.ctl(r3_ref.CTL_COUNTER_FLOOR, bytes(8))
    ctx.record("puf_reliability", {"boot": i, "bitstream_sha256": ctx.rig.sha("prod"), "key_is_zero": kz,
                                   "ack_mac_ok": bool(ack["ack_mac_ok"])})


def plan(segment: str, n_boots: int = N_BOOTS) -> list[tuple]:
    """(block id, function, keeps_programming): a block that keeps_programming reads the board the previous block
    programmed, so a resume needs that same boot (cycle counter not behind the checkpoint) and never reprograms."""
    if segment != "B1":
        raise ValueError(f"segment {segment!r} is not built (only B1)")
    return [("ring_lock", b_ring_lock, False), ("enrol", b_enrol, False)] + [
        (f"boot_{i:02d}", lambda c, i=i: b_boot(c, i), False) for i in range(n_boots)]


# --------------------------------------------------------------------------- core
def hashlog(raw: Path) -> Path:
    return raw.with_name(raw.name + ".sha256.jsonl")


def seal(raw: Path, what: str, block) -> None:
    n = raw.stat().st_size
    Recorder(hashlog(raw)).append({"block": block, "what": what, "bytes": n, "sha256": S.sha_prefix(raw, n)})


def status(path: Path | None, raw: Path, line: str) -> None:
    if path is None:
        return
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(f"- {time.strftime('%Y-%m-%d %H:%M:%S')} {raw.name}: {line}; raw sha256 "
                f"{hashlib.sha256(raw.read_bytes()).hexdigest()}\n")


def run_blocks(ctx: Ctx, raw: Path, blocks: list[tuple], start: int, stat: Path | None, stop_after: str | None = None) -> int:
    for bid, fn, _ in blocks[start:]:
        ctx.block = bid
        ctx.put("block_start")
        try:
            fn(ctx)
            cyc = ctx.rig.cycles()
        except (Stop, TimeoutError) as exc:        # the board did not answer or did not reach its state: a real sample
            ctx.put("stop", reason=f"{type(exc).__name__}: {exc}")
            seal(raw, "stop", bid)
            status(stat, raw, f"STOP in {bid}: {exc}. No resume; ask the owner")
            return 3
        except Exception as exc:                   # noqa: BLE001 -- host side: one resume per block
            ctx.put("error", reason=f"{type(exc).__name__}: {exc}")
            status(stat, raw, f"host error in {bid}: {exc}. Next: resume {raw}")
            return 4
        ctx.put("checkpoint", cycles=cyc)
        seal(raw, "checkpoint", bid)
        print(f"checkpoint {bid}", flush=True)
        if bid == stop_after:
            return 0
    ctx.block = None
    ctx.put("end")
    seal(raw, "end", None)
    status(stat, raw, "segment complete. Next: commit raw + .sha256.jsonl (LFS) alone, then l07_analyze")
    return 0


def start_segment(rig, raw: Path, segment: str, stamp: dict, *, smoke: bool = False, blocks=None,
                  stat: Path | None = None, stop_after: str | None = None) -> int:
    blocks = blocks or plan(segment)
    if why := identity_problem(rig):
        print("REFUSED:", why)
        return 2
    ctx = Ctx(Recorder(raw), rig, smoke)
    ctx.put("start", segment=segment, blocks=[b[0] for b in blocks], serial=rig.serial(),
            bitstream_sha256=rig.sha("prod"), script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), pid=os.getpid(), **stamp)
    seal(raw, "start", None)
    return run_blocks(ctx, raw, blocks, 0, stat, stop_after)


def resume_segment(rig, raw: Path, *, head: str, blocks=None, stat: Path | None = None) -> int:
    log = hashlog(raw)
    hl = S.read_records(log) if log.exists() else []
    if why := identity_problem(rig):
        print("REFUSED:", why)
        return 2
    if not hl or S.sha_prefix(raw, hl[-1].get("bytes", 0)) != hl[-1].get("sha256"):
        print("STOP: raw differs from its last checkpoint (or no manifest). Nothing programmed, nothing written")
        return 3
    if raw.read_bytes()[-1:] not in (b"\n", b""):      # a write torn by the crash: end its line, keep the bytes
        with open(raw, "ab") as f:
            f.write(b"\n")
    recs = S.read_records(raw)
    start = next(r for r in recs if r["kind"] == "start")
    blocks = blocks or plan(start["segment"])
    # a wrong checkout is an operator mistake, not a board event: refuse, write nothing, run from the right one
    if head != start["git_sha"] or [b[0] for b in blocks] != start["blocks"]:
        print(f"REFUSED: resume from the checkout this segment started from ({start['git_sha'][:7]})")
        return 2
    done = [r for r in recs if r["kind"] == "checkpoint"]
    nxt = len(done)
    if any(r["kind"] in ("stop", "end") for r in recs):
        print("STOP: the segment already stopped or ended")
        return 3
    ctx = Ctx(Recorder(raw), rig, bool(start.get("label")))
    ctx.attempt = 1 + max(r["attempt"] for r in recs if "attempt" in r)

    def stop(reason: str) -> int:
        ctx.put("stop", reason=reason)
        seal(raw, "stop", ctx.block)
        status(stat, raw, f"STOP on resume: {reason}")
        return 3

    if nxt >= len(blocks):
        return run_blocks(ctx, raw, blocks, nxt, stat)
    ctx.block, _, keeps = blocks[nxt]
    if any(r["kind"] == "resumed" and r["block"] == ctx.block for r in recs):
        return stop(f"{ctx.block} was resumed once already: one retry per block")
    if keeps:
        try:
            now = rig.cycles()
        except Exception as exc:                        # noqa: BLE001
            return stop(f"cannot read the live boot: {type(exc).__name__}: {exc}")
        if not done or now is None or now < done[-1]["cycles"]:
            return stop("cycle counter behind the checkpoint: reprogrammed or power lost (never reprogram to recover)")
    enrol = [r for r in recs if r["kind"] == "enrolment" and any(c["block"] == "enrol" and c["attempt"] == r["attempt"] for c in done)]
    if enrol:
        ctx.helper = r3_ref.helper_from_bytes(bytes.fromhex(enrol[-1]["helper_public"]))
        ctx.commit = enrol[-1]["commitment"]
    ctx.put("abandoned_partial")
    ctx.put("resumed")
    return run_blocks(ctx, raw, blocks, nxt, stat)


# --------------------------------------------------------------------------- hardware (board only)
class Rig:
    def __init__(self, workdir: Path):
        from vlsi.r3.host import hw_stages
        workdir.mkdir(parents=True, exist_ok=True)
        self.R = hw_stages.Run(workdir)

    def serial(self) -> str:
        return S.HwIO.__new__(S.HwIO).serial()

    def sha(self, variant: str) -> str:
        return hashlib.sha256((BUILD / f"r3_{variant}.bit").read_bytes()).hexdigest()

    def build_file(self, name: str) -> bytes:
        return (BUILD / name).read_bytes()

    def boot(self, variant: str, helper, keys):
        """Program, open the link, write the helper, wait for UNCAL (hw_stages.Run.boot)."""
        self.R.keys = keys
        self.R.boot(BUILD / f"r3_{variant}.bit", helper)
        return self.R.board

    def cycles(self) -> int | None:
        """None before the first boot (ring_lock). shortcut: no attach to a live boot, add it with the first segment
        that has a keeps_programming block."""
        return None if self.R.board is None else self.R.board.cycles()

    def close(self) -> None:
        if self.R.board is not None:
            self.R.board.close()


def pin_problems() -> list[str]:
    try:
        if not (REPO / PIN_DOC).exists():
            return [f"no harness pin ({PIN_DOC}): no judged data before it"]
        pin = S.V._git("log", "-1", "--format=%H", "--", PIN_DOC)
        head = S.V._git("rev-parse", "HEAD")
        why = [] if head == pin else [f"HEAD {head[:7]} is not the harness-pin commit {pin[:7]}"]
        if S.V._git("status", "--porcelain", "--untracked-files=no"):
            why.append("tracked files changed in the run checkout")
        return why
    except Exception as exc:                            # noqa: BLE001 -- any doubt refuses
        return [f"checkout: {type(exc).__name__}: {exc}"]


def smoke(rig_cls, out: Path, stamp: dict) -> int:
    """Enrol, two boots, a deliberate stop after the first, resume. Fields and types only; nothing is judged."""
    if REPO / "results" in out.resolve().parents or REPORTS in out.resolve().parents:
        print("REFUSED: smoke output must be outside results/ and vlsi/reports/")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    raw = out / f"SMOKE_NOT_EVIDENCE_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl"
    blocks = plan("B1", n_boots=2)
    rig = rig_cls(out / "work")
    try:
        rc = start_segment(rig, raw, "B1", stamp, smoke=True, blocks=blocks, stop_after="boot_00")
    finally:
        rig.close()
    if rc:
        return rc
    rig = rig_cls(out / "work")                          # a fresh process state: keys gone, helper from the raw
    try:
        rc = resume_segment(rig, raw, head=stamp["git_sha"], blocks=blocks)
    finally:
        rig.close()
    print(f"{SMOKE_LABEL}: rc {rc}, records in {raw}")
    return rc


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd not in ("start", "run", "resume", "smoke") or (cmd != "smoke" and len(argv) != 2):
        print(__doc__)
        return 2
    if cmd in ("start", "run"):
        if argv[1] != "B1":
            print(f"REFUSED: segment {argv[1]!r} is not built (only B1)")
            return 2
        if why := pin_problems():
            print("REFUSED:", "; ".join(why))
            return 2
    why = DL.host_problems(DL.host_facts()) + S.session_host_problems(resume=cmd == "resume")
    if why or not S.keep_awake():
        print("REFUSED: host pre-flight:", "; ".join(why) or "cannot keep the host awake")
        return 2
    if cmd in ("start", "run") and not os.environ.get("ZT_BATCH_NONCE"):
        print("REFUSED: ZT_BATCH_NONCE is not set")
        return 2
    if cmd == "start":                                   # detached: survives the terminal and the agent session
        log = REPORTS / f"r3_l07_{argv[1]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.log"
        flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if sys.platform == "win32" else 0
        p = subprocess.Popen([sys.executable, "-m", "vlsi.r3.host.l07_session", "run", argv[1]], cwd=REPO,
                             stdout=open(log, "a"),   # noqa: SIM115 -- the child keeps it
                             stderr=subprocess.STDOUT, creationflags=flags,
                             start_new_session=sys.platform != "win32")
        print(json.dumps({"pid": p.pid, "log": str(log)}))
        return 0
    head = S.V._git("rev-parse", "HEAD")
    stat = REPO.parent / "L07_STATUS.md"
    with S.single_instance():
        if cmd == "smoke":
            return smoke(Rig, REPO.parent / "L07_smoke", {"git_sha": head, "batch_nonce": "smoke"})
        if cmd == "resume":
            raw, rig = Path(argv[1]).resolve(), Rig(REPORTS / "r3_l07_raw")
            try:
                return resume_segment(rig, raw, head=head, stat=stat)
            finally:
                rig.close()
        sha16 = CFG["bitstream_sha256"][:16]
        if old := sorted(REPORTS.glob(f"r3_l07_{argv[1]}_{sha16}_*.jsonl")):
            print(f"REFUSED: a {argv[1]} raw exists for this bitstream: {old[0].name} (resume it; no retry)")
            return 2
        stamp = DL.leg_stamp()
        raw = REPORTS / f"r3_l07_{argv[1]}_{sha16}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl"
        rig = Rig(REPORTS / "r3_l07_raw")
        try:
            return start_segment(rig, raw, argv[1], stamp, stat=stat)
        finally:
            rig.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
