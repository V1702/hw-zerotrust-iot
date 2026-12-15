"""R3 board sessions on 6698a72d (docs/r3_board_session_plan_v2.md, K1): two sessions on separate days, each one
programming, 1 h checkpointed blocks, resume without reprogramming.
  A: hold-off 2 h, temperature steps, withheld-output recal cycles.   B: hold-off 0.5 h, 72 waster on/off pairs; it
  starts only from a complete, unstopped Session A raw of the same registration and plan, on another calendar day.

    python -m vlsi.r3.host.r3_session preflight           # every start check + the session tests; never programs (RC-R3-19)
    python -m vlsi.r3.host.r3_session start A|B [RAW_A]   # board: detached run (pid + log under vlsi/reports/)
    python -m vlsi.r3.host.r3_session run A|B [RAW_A]     # board: foreground (what `start` launches)
    python -m vlsi.r3.host.r3_session resume RAW          # board: after a host crash, no reprogram
    python -m vlsi.r3.host.r3_session plan A|B            # the block table, no board

One harness per board: an OS lock held for the life of the process (finding 9).

Every block starts with a header quoting the registration commit, the bitstream SHA-256 and the board serial. Each
readout is checked against the STOP rules (power or link loss, reprogram, serial or bitstream mismatch, on-die ALARM
or margin_q, state / calibration / output guard, die T outside 30-50 degC, 3 failed sysmon reads). Each block ends with
a checkpoint record and a line in RAW.sha256.jsonl holding the sha256 of the raw file up to and including it.
Stamping is fail-closed (RC-R3-8): SHA + nonce once, before anything is written or programmed; HEAD re-checked at
the end. The board code paths are only reached through HwIO; tests drive the same runner with ReplayIO (no board).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from vlsi.r3.host import drift_legs as DL
from vlsi.r3.host import prereg_oc_r3 as P
from vlsi.r3.host import validate_stamps as V
from vlsi.r3.host.cm_check_c import Recorder

_W0, _M0 = time.time(), time.monotonic()


def steady_clock() -> float:
    """Epoch seconds that never step inside a process: the wall clock once, at import, plus time.monotonic(). A time-sync
    step mid-run would otherwise move t_prog_s and trip same_boot (RC-R3-16). A resume is a new process and re-anchors."""
    return _W0 + (time.monotonic() - _M0)


BITSTREAM = V.REPO / "vlsi" / "r3" / "build" / "r3_prod.bit"
BITSTREAM_SHA = "6698a72d47d453beb88803f3a0cd15f495862d8a1f3429dba287170d982e8ad8"
ENROL_BIT = BITSTREAM.with_name("r3_enrol.bit")
SESSION_TESTS = ("tests/unit/test_r3_session.py", "tests/unit/test_r3_session_robust.py", "tests/unit/test_r3_session_soak.py",
                 "tests/unit/test_r3_session_clock.py", "tests/unit/test_r3_hw_split_reads.py")
SERIAL = "210292B578F2A"
REG_DOCS = ("docs/prereg_r3_effect_ladder_v2.md", "docs/prereg_r3_temp_step_v2.md", "docs/r3_board_session_plan_v2.md")
LOCK = Path(tempfile.gettempdir()) / "ztiot_r3_session.lock"     # outside the repo: never dirties the tree
STATE = "QUARANTINED"
SEED = 20261103
T_MIN, T_MAX, SYSMON_FAILS, LINK_FAILS = 30.0, 50.0, 3, 3
PLATEAU_S = 2070                       # 30 min plateau + 4.5 min transition share (temp-step plan 4.6 h / 8)
RECAL_R_MIN = (2, 5, 10, 5, 10, 2, 10, 2, 5)
SERVE_S = 15 * 60
INSTR = {1: "WARM: enclosure fitted, fan off", 0: "BASE: enclosure removed, fan off", -1: "COOL: fan on, enclosure removed"}
PAIR_BLOCKS = 3
RETRY_WAIT_S = (1.0, 2.0)              # RC-R3-17: between the LINK_FAILS tries; a USB or scheduler stall passes, a lost board does not
HEAD_TRIES, HEAD_WAIT_S = 3, 5.0       # RC-R3-17: the end HEAD check, as drift_legs.end_head_check
MONO_AGREE_S = 300.0                   # RC-R3-17: resume on QPC only if it and the wall clock agree this well since t0
DISK_MIN = 2 * 2 ** 30                 # RC-R3-17: free bytes where the raw is written (~90 MB per Session A)


class Stop(Exception):
    """A STOP rule fired: recorded, never retried in this session."""


class Busy(Exception):
    """Another harness holds the board lock (finding 9)."""


ID_CHECKS = (("serial", "serial", SERIAL, "board serial"),
             ("bitstream", "bitstream_sha", BITSTREAM_SHA, "bitstream sha256"))     # one check each, so a mutation switches off one


@contextlib.contextmanager
def single_instance():
    """Finding 9: one harness per board. An OS lock on an open handle, never a pidfile: it is released when the process
    dies, even killed, so resume after a crash is never blocked by a stale file."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    f = open(LOCK, "a+b")
    try:
        try:
            if sys.platform == "win32":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Busy(f"another harness holds {LOCK}") from exc
        yield
    finally:
        f.close()


def read_records(path: Path) -> list[dict]:
    """Every record of a raw file. A line that does not parse (a write torn by a kill) becomes a {"kind": "torn_line"}
    placeholder, so a torn tail never costs the data before it (finding 8); tampering is caught by the manifest hash."""
    out = []
    for ln in path.read_bytes().decode("utf-8", "replace").split("\n"):
        if ln.strip():
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                out.append({"kind": "torn_line", "bytes": len(ln)})
    return out


def final_attempt(recs: list[dict]) -> list[dict]:
    """Finding 7: a resumed block replays from its start, so the raw holds its abandoned partial readouts too. Analysis
    uses only the attempt of each block that reached its checkpoint."""
    done = {r["block"]: r["attempt"] for r in recs if r["kind"] == "checkpoint"}
    return [r for r in recs if r["kind"] not in ("readout", "segment") or done.get(r["block"]) == r["attempt"]]


def valid_readouts(recs: list[dict]) -> list[dict]:
    """Finding 11 (RC-R3-14-note-1): final_attempt without the readouts tagged overran_half, which ended past their pair
    half and so belong to neither half. The raw keeps them; the analysis (C-11) must read the raw through this."""
    return [r for r in final_attempt(recs) if not (r["kind"] == "readout" and r.get("overran_half"))]


def _loose(path: Path) -> list[dict]:
    return [r for r in read_records(path) if r["kind"] != "torn_line"]


def _a_ended(recs, hl, raw, reg_sha, scale, today):
    if not recs or recs[-1]["kind"] != "end" or any(r["kind"] == "stop" for r in recs):
        return "Session A did not end cleanly (no end record, or a STOP)"


def _a_manifest(recs, hl, raw, reg_sha, scale, today):
    n = raw.stat().st_size
    if not hl or hl[-1]["bytes"] != n or sha_prefix(raw, n) != hl[-1]["sha256"]:
        return "Session A raw does not match its hash manifest"


def _a_registration(recs, hl, raw, reg_sha, scale, today):
    if not recs or recs[0].get("registration_sha") != reg_sha:
        return "Session A ran under another registration"


def _a_plan(recs, hl, raw, reg_sha, scale, today):
    if not recs or recs[0].get("plan_sha256") != plan_sha(plan(scale, "A")):
        return "Session A's plan SHA is not the registered Session A plan's"


def _a_day(recs, hl, raw, reg_sha, scale, today):
    if not recs or recs[0].get("date_local") == today:
        return f"Session A ran on {today}: Session B needs another calendar day"


A_RULES = (("ended", _a_ended), ("manifest", _a_manifest), ("registration", _a_registration),
           ("plan", _a_plan), ("separate_day", _a_day))


def session_a_problems(raw_a: Path | None, reg_sha: str, scale: float, today: str) -> list[str]:
    """K1: why Session B may not start from this Session A raw ([] = it may). Each rule is its own table row."""
    if raw_a is None:
        return ["Session B needs the raw file of a complete Session A (RAW_A)"]
    hlp = raw_a.with_name(raw_a.name + ".sha256.jsonl")
    try:
        recs = _loose(raw_a)
        hl = [json.loads(x) for x in hlp.read_text(encoding="utf-8").splitlines() if x.strip()] if hlp.exists() else []
    except (OSError, json.JSONDecodeError) as exc:
        return [f"Session A raw unreadable: {exc}"]
    return [w for _, rule in A_RULES if (w := rule(recs, hl, raw_a, reg_sha, scale, today))]


# --------------------------------------------------------------------------- plan
def _cut(seg: str, phases: list[tuple], total: float, n: int) -> list[dict]:
    """Cut one segment's phase timeline (start_s, end_s, tags, stim, instruction) into n equal blocks."""
    out, L = [], total / n
    for j in range(n):
        a, b = j * L, (j + 1) * L
        ph = [(max(s, a) - a, min(e, b) - a, tg, st, ins if s >= a else None) for s, e, tg, st, ins in phases if s < b and e > a]
        out.append({"seg": seg, "dur_s": L, "phases": ph})
    return out


def plan(scale: float = 1.0, session: str = "A") -> list[dict]:
    """The registered block list of Session A or B. scale < 1 only for replay tests (never on the board)."""
    if session == "A":
        blocks = _cut("holdoff", [(0, 600, {"phase": "recal_at_programming"}, False, None),
                                  (600, 7200, {"phase": "holdoff"}, False, None)], 7200, 2)
        steps = [(p * PLATEAU_S, (p + 1) * PLATEAU_S, {"phase": "step", "plateau": p, "set": sp}, False, INSTR[sp])
                 for p, sp in enumerate(P.SCHEDULE)]
        blocks += _cut("steps", steps, PLATEAU_S * len(P.SCHEDULE), 5)
        rc, t = [], 0.0
        for c, R in enumerate(RECAL_R_MIN):
            rc += [(t, t + R * 60, {"phase": "recal", "cycle": c, "R_min": R}, False, None),
                   (t + R * 60, t + R * 60 + SERVE_S, {"phase": "serve", "cycle": c, "R_min": R}, False, None)]
            t += R * 60 + SERVE_S
        blocks += _cut("recal", rc, t, 4)
    elif session == "B":
        blocks = _cut("holdoff", [(0, 600, {"phase": "recal_at_programming"}, False, None),
                                  (600, 1800, {"phase": "holdoff"}, False, None)], 1800, 1)
        rng = np.random.default_rng(SEED)
        pr = []
        for j in range(P.N_PAIRS):
            on_first = bool(rng.random() < 0.5)
            a = j * 120
            for h, stim in ((0, on_first), (1, not on_first)):
                pr.append((a + 60 * h, a + 60 * (h + 1), {"phase": "pair", "pair": j, "half": "on" if stim else "off"}, stim, None))
        blocks += _cut("waster", pr, 120 * P.N_PAIRS, PAIR_BLOCKS)
    else:
        raise ValueError(f"session {session!r}: A or B")
    for i, b in enumerate(blocks):
        b["id"] = i
        b["dur_s"] *= scale
        b["phases"] = [(s * scale, e * scale, tg, st, ins) for s, e, tg, st, ins in b["phases"]]
    return blocks


def plan_sha(blocks: list[dict]) -> str:
    return hashlib.sha256(json.dumps(blocks, sort_keys=True, default=str).encode()).hexdigest()


def plan_hours(blocks: list[dict]) -> dict:
    by = {}
    for b in blocks:
        by[b["seg"]] = by.get(b["seg"], 0.0) + b["dur_s"] / 3600
    powered = sum(by.values()) + 0.25             # + close
    return {"by_segment_h": by, "blocks": len(blocks), "powered_h": powered, "total_h": powered + 1.0}     # + 1 h measured power-off


# --------------------------------------------------------------------------- guards
def _r_reprogram(st, base, cnt, cycles, t_prog_s, temps):
    if not DL.same_boot(cycles - int(base.get("cyc_off_s", 0.0) * DL.cm_check_c.CLK_MHZ * 1e6), t_prog_s):
        return f"reprogram or power loss: cycle counter {cycles} vs {t_prog_s:.0f} s since programming"


def _r_alarm(st, base, cnt, cycles, t_prog_s, temps):
    if st.state == "ALARM" or cnt["alarm_cnt"] > base["alarm_cnt"]:
        return f"on-die ALARM: state {st.state}, alarm_cnt {base['alarm_cnt']} -> {cnt['alarm_cnt']}"


def _r_margin(st, base, cnt, cycles, t_prog_s, temps):
    if cnt["margin_cnt"] > base["margin_cnt"]:
        return f"on-die margin_q: margin_cnt {base['margin_cnt']} -> {cnt['margin_cnt']}"


def _r_state(st, base, cnt, cycles, t_prog_s, temps):
    if st.calibrated or st.out_open or st.state != STATE or not st.cm:
        return f"guard: state {st.state} cm {st.cm} calibrated {st.calibrated} open {st.out_open}"


def _r_hot(st, base, cnt, cycles, t_prog_s, temps):
    if temps and temps[-1] is not None and not T_MIN <= temps[-1] <= T_MAX:
        return f"guard: die T {temps[-1]} outside {T_MIN}-{T_MAX} degC"


def _r_sysmon(st, base, cnt, cycles, t_prog_s, temps):
    if len(temps) >= SYSMON_FAILS and all(x is None for x in temps[-SYSMON_FAILS:]):
        return f"guard: {SYSMON_FAILS} consecutive sysmon read failures"


RULES = (("reprogram", _r_reprogram), ("alarm", _r_alarm), ("margin", _r_margin), ("state", _r_state),
         ("hot", _r_hot), ("sysmon", _r_sysmon))         # finding 12: one named rule each, so a mutation switches off ONE


def _fits_half(ph, rel: float, est: float) -> bool:
    """Finding 11: a readout in a Session B pair half starts only if it ends inside that half (est = the longest readout
    so far in this run). Other phases (all of Session A) are not touched."""
    return ph[2].get("phase") != "pair" or rel + est <= ph[1]


def _overran(ph, rel_end: float) -> bool:
    """The check on what happened, not the estimate: a pair-half readout whose end (block-relative, as the readout call
    returned) is past its half's end. 1 us of slack for clock arithmetic."""
    return ph[2].get("phase") == "pair" and rel_end > ph[1] + 1e-6


def _clean_readout(x: dict, retried: bool) -> bool:
    """RC-R3-17: only a readout with no retry and no sysmon restart sets the half-fit estimate. A recovery can take longer
    than a 60 s pair half (Vivado start), and counting it would let no later readout fit any half: Session B would run
    to its end with no data and no STOP. The slow readout itself is still flagged overran_half and dropped (finding 11)."""
    return not retried and "sysmon_restart" not in x["env"]


def guard(st, base: dict, cnt: dict, cycles: int, t_prog_s: float, temps: list) -> str | None:
    """The STOP rules (RULES, in order) on one readout or checkpoint. None = carry on. base["cyc_off_s"]: cycle-counter
    seconds minus wall seconds at programming (the counter starts at configuration, t0 is taken after boot)."""
    for _, rule in RULES:
        why = rule(st, base, cnt, cycles, t_prog_s, temps)
        if why:
            return why
    return None


def sha_prefix(path: Path, n: int) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read(n)).hexdigest()


# --------------------------------------------------------------------------- runner
class Session:
    def __init__(self, raw: Path, io, stamp: dict, reg_sha: str, blocks: list[dict], clock=steady_clock):
        self.raw, self.io, self.stamp, self.reg_sha, self.blocks, self.clock = raw, io, stamp, reg_sha, blocks, clock
        self.rec = Recorder(raw)
        self.retries = 0
        self.hashlog = raw.with_name(raw.name + ".sha256.jsonl")

    def manifest_line(self, block, what: str) -> None:
        n = self.raw.stat().st_size
        Recorder(self.hashlog).append({"block": block, "what": what, "bytes": n, "sha256": sha_prefix(self.raw, n)})

    def stop(self, reason: str, block) -> int:
        self.rec.append({"kind": "stop", **self.stamp, "block": block, "reason": reason})
        self.manifest_line(block, "stop")
        print("STOP:", reason, flush=True)
        return 3

    def _call(self, fn, *a):
        """A board call that keeps failing is a lost link or lost power: STOP, never a retry with a reprogram. RC-R3-17:
        between tries a pause (RETRY_WAIT_S, on the session's own wait) and a host-link reopen (never programs); every
        failed try is a `retry` record. A frozen freeze ring is the device's own margin_q / ALARM: a STOP at once."""
        err = None
        for k in range(LINK_FAILS):
            try:
                return fn(*a)
            except Stop:
                raise
            except DL.D.RingFrozen as exc:
                raise Stop(f"on-die freeze ring froze ({exc}): margin_q or ALARM") from exc
            except Exception as exc:                              # noqa: BLE001 -- counted, then a STOP
                err = f"{type(exc).__name__}: {exc}"
                self.retries += 1
                self.rec.append({"kind": "retry", "call": getattr(fn, "__name__", repr(fn)), "try": k + 1, "error": err,
                                 "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                if k + 1 < LINK_FAILS:
                    self.io.wait(RETRY_WAIT_S[k])
                    self._recover()
        raise Stop(f"power or link loss: {LINK_FAILS} consecutive failures ({err})")

    def _recover(self) -> None:
        fn = getattr(self.io, "recover", None)
        if fn is None:
            return
        try:
            fn()
        except Exception as exc:                                  # noqa: BLE001 -- recorded; the next try decides
            self.rec.append({"kind": "recover_failed", "error": f"{type(exc).__name__}: {exc}"})

    def identity(self) -> str | None:
        for _, call, want, what in ID_CHECKS:
            got = self._call(getattr(self.io, call))
            if got != want:
                return f"{what} {got!r} != {want}"
        return None

    def programme(self, io) -> float:
        """Programming, once. Any failure or interrupt is recorded first (finding 8). Owner ruling 2026-12-09: before t0
        no data exists, so it is an `abort`, not a final STOP. The raw is void (never resumed); a fresh `run` is allowed
        after the pre-flight again, segment 0 included (board unpowered >= 60 min)."""
        try:
            return io.program()
        except BaseException as exc:                              # noqa: BLE001 -- recorded, then re-raised if not an Exception
            why = f"programming did not complete: {type(exc).__name__}: {exc}"
            self.rec.append({"kind": "abort", **self.stamp, "before_t0": True, "reason": why})
            self.manifest_line(None, "abort")
            print(f"ABORTED before t0 (not a STOP; this raw is void): {why}. Power the board off >= 60 min, then run again.", flush=True)
            if not isinstance(exc, Exception):
                raise
            raise Stop("programming failed") from exc

    def run(self, t0: float, base: dict, start: int = 0, attempt: int = 0, i: int = 0) -> int:
        """base: the on-die counters read right after programming; any rise since is a STOP, crash gaps included."""
        temps, est = [], 0.0
        for blk in self.blocks[start:]:
            try:
                why = self.identity()
                if why:
                    return self.stop(why, blk["id"])
                self.rec.append({"kind": "segment", "block": blk["id"], "seg": blk["seg"], "attempt": attempt,
                                 "registration_sha": self.reg_sha, "bitstream_sha256": BITSTREAM_SHA, "serial": SERIAL,
                                 **self.stamp, "t_s": self.clock() - t0})
                tb, said = self.clock(), set()
                while (rel := self.clock() - tb) < blk["dur_s"]:
                    ph = next((p for p in blk["phases"] if p[0] <= rel < p[1]), blk["phases"][-1])
                    if not _fits_half(ph, rel, est):
                        self.io.wait(ph[1] - rel + 1e-6)           # workload off until the boundary (D.burst leaves it off)
                        continue
                    if ph[4] and ph[0] not in said:
                        said.add(ph[0])
                        self.rec.append({"kind": "instruction", "block": blk["id"], "t_s": self.clock() - t0, "text": ph[4], **ph[2]})
                        print("OPERATOR:", ph[4], flush=True)
                    t_r = self.clock() - t0
                    r0 = self.retries
                    x = self._call(self.io.readout, ph[3])
                    over = _overran(ph, self.clock() - tb)
                    st, cnt, cyc = self._call(self.io.status), self._call(self.io.counters), self._call(self.io.cycles)
                    t_s = self.clock() - t0
                    if _clean_readout(x, self.retries != r0):
                        est = max(est, t_s - t_r)
                    temps.append(x["env"].get("temp_c"))
                    self.rec.append({"kind": "readout", "i": i, "t_s": t_s, "state": st.state, "cm": st.cm, "calibrated": st.calibrated,
                                     "out_open": st.out_open, "env": x["env"], "w": x["w"], "block": blk["id"], "attempt": attempt,
                                     "stim": ph[3], **ph[2], **({"overran_half": True} if over else {})})
                    i += 1
                    why = guard(st, base, cnt, cyc, t_s, temps)
                    if why:
                        return self.stop(why, blk["id"])
                self._call(self.io.set_stim_off)
                st, cnt, cyc = self._call(self.io.status), self._call(self.io.counters), self._call(self.io.cycles)
                why = guard(st, base, cnt, cyc, self.clock() - t0, temps)      # a rise after the last readout is a STOP too
                if why:
                    return self.stop(why, blk["id"])
                self.rec.append({"kind": "checkpoint", "block": blk["id"], "attempt": attempt, "i": i, "t_s": self.clock() - t0,
                                 **cnt, "cycles": cyc})
                self.manifest_line(blk["id"], "checkpoint")
            except Stop as s:
                return self.stop(str(s), blk["id"])
        hc = self._head_check()
        self.rec.append(hc)
        if not hc["ok"]:
            return self.stop(f"HEAD at the end {hc['git_sha_at_end']} != stamp {self.stamp['git_sha']} (RC-R3-8)", None)
        self.rec.append({"kind": "end", **self.stamp, "t_s": self.clock() - t0})
        self.manifest_line(None, "end")
        return 0

    def _head_check(self) -> dict:
        """RC-R3-17: HEAD_TRIES git calls, HEAD_WAIT_S apart (git failed under low memory on 2026-11-02); a git call that
        keeps failing counts as moved."""
        err = None
        for k in range(HEAD_TRIES):
            try:
                h = self.io.head()
                return {"kind": "head_check", "git_sha_at_end": h, "ok": h == self.stamp["git_sha"]}
            except Exception as exc:                              # noqa: BLE001 -- retried, then a STOP
                err = f"{type(exc).__name__}: {exc}"
                if k + 1 < HEAD_TRIES:
                    self.io.wait(HEAD_WAIT_S)
        return {"kind": "head_check", "git_sha_at_end": None, "ok": False, "error": err}


# --------------------------------------------------------------------------- start / resume
def registration_sha() -> str:
    """The registration commit: the last commit touching the registered docs; refused if any is missing or changed
    since, or still a DRAFT."""
    for d in REG_DOCS:
        p = V.REPO / d
        if not p.exists() or "DRAFT" in p.name:
            raise RuntimeError(f"registered doc missing: {d}")
    sha = V._git("log", "-1", "--format=%H", "--", *REG_DOCS)
    if len(sha) != 40 or V._git("diff", "--name-only", sha, "--", *REG_DOCS):           # vs the working tree: commits and edits
        raise RuntimeError("registered docs changed since the registration commit")
    return sha


def run_checkout_problems() -> list[str]:
    """RC-R3-19: a session starts only from a clean checkout of exactly its registration commit, so it runs the
    registered harness and nothing older or newer (an older checkout is self-consistent with its own registration)."""
    try:
        reg = registration_sha()
        head = V._git("rev-parse", "HEAD")
        dirty = V._git("status", "--porcelain", "--untracked-files=no")
    except Exception as exc:                                  # noqa: BLE001 -- any doubt refuses
        return [f"checkout: {type(exc).__name__}: {exc}"]
    why = []
    if head != reg:
        why.append(f"HEAD {head[:7]} is not the registration commit {reg[:7]}: run from a checkout of exactly that commit")
    if dirty:
        why.append(f"tracked files changed in the run checkout: {dirty.splitlines()[:3]}")
    return why


def _pf_nonce() -> str | None:
    n = os.environ.get("ZT_BATCH_NONCE", "")
    return None if len(n) == 16 and all(c in "0123456789abcdef" for c in n) else "ZT_BATCH_NONCE unset or not 16 hex chars (secrets.token_hex(8))"


def _pf_bitstreams() -> str | None:
    if not BITSTREAM.exists() or hashlib.sha256(BITSTREAM.read_bytes()).hexdigest() != BITSTREAM_SHA:
        return f"{BITSTREAM.name} missing or its sha256 is not {BITSTREAM_SHA[:16]}"
    if not ENROL_BIT.exists():
        return f"{ENROL_BIT.name} missing (copy it with its .provenance.json from the build checkout)"
    return None


def _pf_serial() -> str | None:
    sn = HwIO.__new__(HwIO).serial()                         # enumerates ports only: never opens, programs or resets
    return None if sn == SERIAL else f"board serial {sn!r} is not {SERIAL}"


def _pf_tests() -> str | None:
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *SESSION_TESTS], cwd=V.REPO,
                       capture_output=True, text=True)
    return None if r.returncode == 0 else (r.stdout.strip().splitlines() or ["no output"])[-1]


PREFLIGHT_CHECKS = {                      # RC-R3-19: `preflight` runs each; a check returns None (ok) or why it fails
    "checkout": lambda: "; ".join(run_checkout_problems()) or None,
    "nonce": _pf_nonce,
    "host": lambda: "; ".join(DL.host_problems(DL.host_facts())) or None,
    "session host": lambda: "; ".join(session_host_problems()) or None,
    "bitstreams": _pf_bitstreams,
    "board serial": _pf_serial,
    "session tests": _pf_tests,
}


def preflight() -> int:
    bad = 0
    for name, check in PREFLIGHT_CHECKS.items():
        try:
            why = check()
        except Exception as exc:                              # noqa: BLE001 -- a check that cannot run is a FAIL
            why = f"{type(exc).__name__}: {exc}"
        bad += why is not None
        print(f"FAIL {name}: {why}" if why else f"ok   {name}", flush=True)
    print("PREFLIGHT NO GO" if bad else "PREFLIGHT GO: start the session from this checkout", flush=True)
    return 2 if bad else 0


def resume_point(recs: list[dict]) -> tuple[int, int, int]:
    """(next block, attempt, next readout index) after a crash. One resume per block; a STOP or an end is final."""
    if any(r["kind"] in ("stop", "end") for r in recs):
        raise Stop("the session already stopped or ended")
    if any(r["kind"] == "abort" and r.get("before_t0") for r in recs):
        raise Stop("programming aborted before t0: this raw is void; start a new run")
    cps = [r for r in recs if r["kind"] == "checkpoint"]
    nxt = cps[-1]["block"] + 1 if cps else 0
    if sum(r["kind"] == "resumed" and r["block"] == nxt for r in recs) >= 1:
        raise Stop(f"block {nxt} was resumed once already: one resume per block")
    i = max((r["i"] for r in recs if r["kind"] == "readout"), default=-1) + 1
    attempt = 1 + max((r["attempt"] for r in recs if r["kind"] in ("segment", "readout", "checkpoint")), default=-1)   # session-wide: a later crash must not reuse an attempt
    return nxt, attempt, i


def resume_clock(prog: dict, clock):
    """RC-R3-17: a resume is a new process, so steady_clock re-anchors to the wall clock, and a time-sync step between the
    crash and the resume would count against same_boot. QPC (time.monotonic) counts from host boot: while the host has
    not rebooted since programming (QPC not behind mono_t0, and it agrees with the wall clock within MONO_AGREE_S),
    time since programming is taken from it. After a reboot, or for a raw without mono_t0, the given clock."""
    m0 = prog.get("mono_t0")
    if clock is not steady_clock or m0 is None:
        return clock
    t0 = prog["t0"]
    el = time.monotonic() - m0
    if el < 0 or abs(el - (time.time() - t0)) > MONO_AGREE_S:
        return clock
    return lambda: t0 + (time.monotonic() - m0)


def resume_session(raw: Path, io, clock=steady_clock, blocks=None) -> int:
    try:
        with single_instance():
            return _resume(raw, io, clock, blocks)
    except Busy as exc:
        print(f"REFUSED: {exc}", flush=True)
        return 2


def _resume(raw: Path, io, clock, blocks) -> int:
    rec = Recorder(raw)
    hlp = raw.with_name(raw.name + ".sha256.jsonl")
    hl = [json.loads(x) for x in hlp.read_text(encoding="utf-8").splitlines() if x.strip()] if hlp.exists() else []
    if not hl or sha_prefix(raw, hl[-1]["bytes"]) != hl[-1]["sha256"]:     # before parsing: tampered bytes may not parse
        rec.append({"kind": "stop", "reason": "raw file differs from its last manifested checkpoint (or no manifest)"})
        print("STOP: raw file differs from its manifest", flush=True)
        return 3
    if raw.read_bytes()[-1:] not in (b"\n", b""):                           # a write torn by the crash: end its line, keep the bytes
        with open(raw, "ab") as f:
            f.write(b"\n")
            f.flush()
            os.fsync(f.fileno())
    recs = read_records(raw)
    start = recs[0]
    stamp = {k: start[k] for k in ("git_sha", "batch_nonce")}
    session = start.get("session", "A")
    s = Session(raw, io, stamp, start["registration_sha"], blocks or plan(start.get("scale", 1.0), session), clock)
    prog = next((r for r in recs if r["kind"] == "programmed"), None)
    if prog is None:                                      # killed during programming: the board state is unknown
        return s.stop("no programmed record: the board state is unknown, no resume (never reprogram to recover)", None)
    if blocks is None and start.get("plan_sha256") and plan_sha(s.blocks) != start["plan_sha256"]:
        return s.stop("the plan differs from the one this session started with", None)
    t0, base = prog["t0"], prog["counters"]
    given = clock
    s.clock = clock = resume_clock(prog, clock)
    blk = None
    try:
        if not s._head_check()["ok"]:                     # RC-R3-17: retried as at the end
            raise Stop("HEAD moved since the session stamp")
        blk, attempt, i = resume_point(recs)
        why = s.identity()
        if why:
            raise Stop(why)
        if not DL.same_boot(s._call(io.cycles) - int(base.get("cyc_off_s", 0.0) * DL.cm_check_c.CLK_MHZ * 1e6), clock() - t0):
            raise Stop("reprogram or power loss: not the same boot on resume")
        rec.append({"kind": "abandoned_partial", "block": blk, "attempt": attempt - 1, "after_i": i - 1})
        rec.append({"kind": "resumed", "block": blk, "attempt": attempt, "t_s": clock() - t0,
                    "clock": "monotonic" if clock is not given else ("wall" if given is steady_clock else "given")})
    except Stop as e:
        return s.stop(str(e), blk)
    return s.run(t0, base, blk, attempt, i)


# --------------------------------------------------------------------------- hardware IO (board only)
class _Stim:
    """D.burst sets the workload on with stim=False; this proxy keeps the waster bit (reg 0x0030 bit1) for on-halves."""

    def __init__(self, b, stim: bool):
        self._b, self._stim = b, stim

    def __getattr__(self, a):
        return getattr(self._b, a)

    def set_workload(self, on: bool, stim: bool = False) -> None:
        self._b.set_workload(on, stim=on and self._stim)


class HwIO:
    def __init__(self):
        from vlsi.r3.host import hw_stages
        self.R = hw_stages.Run(DL.REPORTS / "r3_drift_raw")
        self.R.raw.mkdir(parents=True, exist_ok=True)
        self.b, self.sm = None, None

    def program(self) -> float:
        from vlsi.r3.host import hw_stages, r3_ref
        from vlsi.r3.host.regime_char import Sysmon
        hw_stages.enrolment(self.R)
        self.R.boot(self.R.prod, self.R.helper)
        t0 = steady_clock()
        self.b = self.R.board
        self.b.diag(True)
        a = self.b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_QUARANTINED]))
        assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
        st = self.b.wait_state(STATE, 2.0)
        assert st.cm and not st.calibrated and not st.out_open, st.raw
        self.sm = Sysmon()
        return t0

    def attach(self) -> None:
        from vlsi.r3.host import r3_hw
        from vlsi.r3.host.regime_char import Sysmon
        self.b = r3_hw.R3Board.open()
        self.b.set_workload(False)
        self.sm = Sysmon()

    def recover(self) -> None:
        """RC-R3-17, between tries of a failed board call: reopen the host link (a dead COM handle never heals; the port
        is found again by VID/PID/channel, so a new COM number is fine). Never programs: a board that lost power or
        configuration fails the SYNC here or same_boot at the next readout."""
        from vlsi.r3.host import r3_hw
        old = self.b
        if old is None:
            return
        with contextlib.suppress(Exception):
            old.close()
        new = r3_hw.R3Board.open()                           # raises: self.b stays the closed handle, the next try fails
        new.k_ctl, new.ctl_seq = old.k_ctl, old.ctl_seq
        self.b = new

    def serial(self) -> str:
        from serial.tools import list_ports
        from hl_driver import find_port                      # sys.path set up by r3_hw
        port = find_port()
        sn = next((p.serial_number or "" for p in list_ports.comports() if p.device == port), "")
        if not sn:                                           # RC-R3-17: an enumeration miss is retried, a wrong serial is not
            raise RuntimeError("board not enumerated (no FT2232 channel-B port with a serial)")
        # RC-R3-15: the link is FT2232 channel B; the board is registered by its channel-A (JTAG) serial, as SERIAL is
        return sn[:-1] + "A" if sn[-1:].upper() in ("A", "B") else sn

    def bitstream_sha(self) -> str:
        return hashlib.sha256(BITSTREAM.read_bytes()).hexdigest()

    def readout(self, stim: bool) -> dict:
        from vlsi.r3.host import cm_check_d as D, drift_char as C
        w = D.burst(_Stim(self.b, stim), json.loads(DL.CFG_PATH.read_text())["readout"]["burst_s"])
        env = C.env_read(self.sm)
        if env["temp_c"] is None:
            env["sysmon_restart"] = self._restart_sysmon()
        return {"w": DL.compact(w), "env": env}

    def _restart_sysmon(self) -> str:
        """RC-R3-17: after a failed sysmon read, a new Vivado sysmon process (JTAG reads only, never programs). If Vivado
        or hw_server died, every later read would fail and SYSMON_FAILS of them STOP. The outcome is in the readout's env."""
        from vlsi.r3.host.regime_char import Sysmon
        with contextlib.suppress(Exception):
            self.sm.kill()
        try:
            self.sm = Sysmon()
            return "ok"
        except Exception as exc:                              # noqa: BLE001 -- the next read is a gap, the rule counts it
            self.sm = None
            return f"failed: {type(exc).__name__}: {exc}"

    def status(self):
        return self.b.status()

    def counters(self) -> dict:
        from vlsi.r3.host import r3_hw
        return {"alarm_cnt": self.b.rd(r3_hw.R_ALARM_CNT), "margin_cnt": self.b.rd(r3_hw.R_MARGIN_CNT)}

    def cycles(self) -> int:
        return self.b.cycles()

    def set_stim_off(self) -> None:
        self.b.set_workload(False)

    def wait(self, s: float) -> None:
        time.sleep(s)

    def head(self) -> str:
        return V._git("rev-parse", "HEAD")

    def close(self) -> None:
        for f in (lambda: self.sm and self.sm.close(), lambda: self.b and (self.b.set_workload(False), self.b.close())):
            try:
                f()
            except Exception as exc:                          # noqa: BLE001 -- a dead link must not lose the record
                print(f"close failed: {type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- replay IO (tests; SW-MEASURED, never evidence)
class _St:
    def __init__(self, state="QUARANTINED", cm=True, calibrated=False, out_open=False):
        self.state, self.cm, self.calibrated, self.out_open = state, cm, calibrated, out_open


class ReplayIO:
    """Replays RECORDED leg 1 readouts (manifest-checked) on a virtual clock. faults: {"name": readout_index} injects a
    STOP condition from that readout on. Tier SW-MEASURED replay: it never writes under results/ or vlsi/reports/."""

    RAW = "vlsi/reports/r3_drift_leg1_6698a72d47d453be_20261102T150113Z.jsonl"

    def __init__(self, now: float = 0.0, faults: dict | None = None, head_sha: str = "0" * 40, sleep_s: float = 0.0):
        raw = V.REPO / self.RAW
        want = next(r["sha256"] for r in V.manifest_rows() if r["file"] == self.RAW)
        if hashlib.sha256(raw.read_bytes()).hexdigest() != want:
            raise RuntimeError("leg 1 raw sha256 != manifest")
        self.rd = [r for r in map(json.loads, raw.read_text(encoding="utf-8").splitlines()) if r.get("kind") == "readout"]
        self.now, self.n, self.faults, self.head_sha, self.sleep_s = now, 0, faults or {}, head_sha, sleep_s
        self.period = float(np.median(np.diff([r["t_s"] for r in self.rd[:1000]])))

    def _f(self, name) -> bool:
        return name in self.faults and self.n >= self.faults[name]

    def clock(self) -> float:
        return self.now

    def program(self) -> float:
        return 0.0

    def serial(self) -> str:
        return "OTHERBOARD" if self._f("serial") else SERIAL

    def bitstream_sha(self) -> str:
        return "0" * 64 if self._f("bitstream") else BITSTREAM_SHA

    def readout(self, stim: bool) -> dict:
        if self._f("link"):
            raise OSError("host link gone")
        r = self.rd[self.n % len(self.rd)]
        self.n += 1
        self.now += self.period
        if self.sleep_s:
            time.sleep(self.sleep_s)
        env = dict(r["env"], temp_c=None) if self._f("sysmon") else (dict(r["env"], temp_c=55.0) if self._f("hot") else r["env"])
        return {"w": r["w"], "env": env}

    def status(self):
        return _St("ALARM" if self._f("alarm_state") else STATE, calibrated=self._f("calibrated"), out_open=self._f("open"))

    def counters(self) -> dict:
        return {"alarm_cnt": int(self._f("alarm_cnt")), "margin_cnt": int(self._f("margin"))}

    def cycles(self) -> int:
        return 0 if self._f("reprogram") else int(self.now * DL.cm_check_c.CLK_MHZ * 1e6)

    def set_stim_off(self) -> None:
        pass

    def wait(self, s: float) -> None:
        self.now += s

    def head(self) -> str:
        return self.head_sha


def _replay_dir_ok(d: Path) -> bool:
    d = d.resolve()
    return not any(d.is_relative_to((V.REPO / x).resolve()) for x in ("results", "vlsi/reports"))


def start_session(io, raw_dir: Path, scale: float = 1.0, clock=steady_clock, stamp: dict | None = None, reg_sha: str | None = None,
                  session: str = "A", after: Path | None = None, today: str | None = None) -> tuple[int, Path | None]:
    """Refusals (nothing written, nothing programmed) come first. Then stamp, raw header, one programming, the run."""
    try:
        with single_instance():
            return _start(io, raw_dir, scale, clock, stamp, reg_sha, session, after, today or time.strftime("%Y-%m-%d"))
    except Busy as exc:
        print(f"REFUSED: {exc}", flush=True)
        return 2, None


def _start(io, raw_dir, scale, clock, stamp, reg_sha, session, after, today) -> tuple[int, Path | None]:
    try:
        reg_sha = reg_sha or registration_sha()
        stamp = stamp or DL.leg_stamp()
        blocks = plan(scale, session)
    except Exception as exc:                                  # noqa: BLE001 -- refused before anything exists
        print(f"REFUSED: {type(exc).__name__}: {exc}")
        return 2, None
    if session == "B" and (why := session_a_problems(after, reg_sha, scale, today)):
        print("REFUSED:", "; ".join(why))
        return 2, None
    try:
        same = io.serial() == SERIAL and io.bitstream_sha() == BITSTREAM_SHA
    except Exception as exc:                                  # noqa: BLE001 -- no board: refused, nothing written
        print(f"REFUSED: board identity: {type(exc).__name__}: {exc}")
        return 2, None
    if not same:
        print("REFUSED: board serial or bitstream hash mismatch")
        return 2, None
    raw = raw_dir / f"r3_session{session}_{BITSTREAM_SHA[:16]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl"
    s = Session(raw, io, stamp, reg_sha, blocks, clock)
    s.rec.append({"kind": "start", **stamp, "registration_sha": reg_sha, "bitstream_sha256": BITSTREAM_SHA, "serial": SERIAL,
                  "scale": scale, "session": session, "plan_sha256": plan_sha(blocks), "date_local": today,
                  "session_a_raw_sha256": sha_prefix(after, after.stat().st_size) if after else None,
                  "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "pid": os.getpid()})
    s.manifest_line(None, "start")
    try:
        t0 = s.programme(io)
        base = dict(s._call(io.counters), cyc_off_s=s._call(io.cycles) / (DL.cm_check_c.CLK_MHZ * 1e6) - (clock() - t0))
    except Stop as e:
        if "programming failed" in str(e):                    # programme() recorded the abort: not a STOP
            return 4, raw
        s.stop(str(e), None)
        return 3, raw
    s.rec.append({"kind": "programmed", "t0": t0, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)), "counters": base,
                  "mono_t0": time.monotonic() - (clock() - t0)})      # RC-R3-17: QPC at t0, for resume_clock
    return s.run(t0, base), raw


def power_status() -> tuple[bool, int | None]:
    """(AC adapter in, battery percent or None when unknown). Raises when the OS cannot say (the callers fail closed)."""
    if sys.platform != "win32":
        return True, 100
    import ctypes

    class _S(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("pct", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                    ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
    s = _S()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        raise OSError("GetSystemPowerStatus failed")
    return s.ac == 1, (None if s.pct > 100 else s.pct)        # 255 = unknown


def _ac_online() -> bool:
    return power_status()[0]


def _reboot_pending() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    for k in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
              r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending"):
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, k))
            return True
        except FileNotFoundError:
            pass
    return False


def _free_bytes(p: Path) -> int:
    return shutil.disk_usage(p).free


SESSION_HOST_RULES = (                    # (name, rule, also on resume)
    ("ac", lambda: None if _ac_online() else "on battery: the AC adapter must be in for the whole session", True),
    ("reboot", lambda: "a Windows reboot is pending: it would restart the host mid-session" if _reboot_pending() else None, False),
    ("disk", lambda: None if (f := _free_bytes(DL.REPORTS)) >= DISK_MIN else f"free disk {f / 2 ** 30:.1f} GB < {DISK_MIN / 2 ** 30:.0f} GB", True),
)


def session_host_problems(resume: bool = False, rules=None) -> list[str]:
    """RC-R3-17, run and resume only (on top of DL.host_problems): host events that would end a 10.95 h session. A probe
    that fails is itself a problem (fail closed). One named rule each, so a mutation switches off one. A pending reboot
    is not checked on resume: clearing it needs a reboot, which can cut the board's USB power (a real STOP)."""
    why = []
    for name, rule, on_resume in rules or SESSION_HOST_RULES:
        if resume and not on_resume:
            continue
        try:
            w = rule()
        except Exception as exc:                                  # noqa: BLE001
            w = f"{name}: cannot check ({type(exc).__name__}: {exc})"
        if w:
            why.append(w)
    return why


def keep_awake() -> bool:
    """RC-R3-17: no idle sleep while this process runs the board. Per thread: called on the run's main thread, which lives
    as long as the run. Lid close and the power button still act (pre-flight)."""
    if sys.platform != "win32":
        return True
    import ctypes
    return bool(ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001))    # ES_CONTINUOUS | ES_SYSTEM_REQUIRED


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "plan" and len(argv) > 1 and argv[1] in ("A", "B"):
        b = plan(session=argv[1])
        print(json.dumps({"session": argv[1], "plan_sha256": plan_sha(b), "hours": plan_hours(b),
                          "blocks": [{"id": x["id"], "seg": x["seg"], "h": round(x["dur_s"] / 3600, 3)} for x in b]}, indent=1))
        return 0
    if cmd in ("replay-run", "replay-resume"):                 # tests only: SW-MEASURED replay into a scratch dir
        target = Path(argv[1])
        if not _replay_dir_ok(target.parent if cmd == "replay-resume" else target):
            print("REFUSED: replay output must not be under results/ or vlsi/reports/")
            return 2
        stamp = {"git_sha": "0" * 40, "batch_nonce": "replay"}
        if cmd == "replay-run":
            io = ReplayIO(sleep_s=float(argv[3]) if len(argv) > 3 else 0.0)
            rc, _ = start_session(io, target, float(argv[2]), io.clock, stamp, "1" * 40)
            return rc
        last = max(r.get("t_s", 0) for r in read_records(target))
        io = ReplayIO(now=last + 5.0)
        return resume_session(target, io, io.clock)
    if cmd == "preflight":
        return preflight()
    if cmd in ("start", "run") and (why := run_checkout_problems()):
        print("REFUSED: run checkout:", "; ".join(why))
        return 2
    if cmd == "start":                                        # detached: survives the terminal and the agent session
        log = DL.REPORTS / f"r3_session_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.log"
        flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if sys.platform == "win32" else 0
        p = subprocess.Popen([sys.executable, "-m", "vlsi.r3.host.r3_session", "run", *argv[1:]], cwd=V.REPO, stdout=open(log, "a"),
                             stderr=subprocess.STDOUT, creationflags=flags, start_new_session=sys.platform != "win32")
        print(json.dumps({"pid": p.pid, "log": str(log)}))
        return 0
    if cmd in ("run", "resume"):
        why = DL.host_problems(DL.host_facts()) + session_host_problems(resume=cmd == "resume")
        if why:
            print("REFUSED: host pre-flight:", "; ".join(why))
            return 2
        if not keep_awake():
            print("REFUSED: SetThreadExecutionState failed: the host could sleep mid-session")
            return 2
        if cmd == "run" and (argv[1:2] not in (["A"], ["B"]) or (argv[1] == "B") != (len(argv) > 2)):
            print("usage: run A | run B RAW_A")
            return 2
        io = HwIO()
        try:
            if cmd == "run":
                rc, raw = start_session(io, DL.REPORTS, session=argv[1], after=Path(argv[2]) if len(argv) > 2 else None)
            else:
                io.attach()
                rc = resume_session(Path(argv[1]), io)
        finally:
            io.close()
        return rc
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
