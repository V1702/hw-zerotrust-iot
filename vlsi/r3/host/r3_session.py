"""R3 combined board session on 6698a72d (docs/r3_board_session_plan.md): hold-off, temperature steps, recal cycles,
cooldown, waster pairs. One programming, 1 h checkpointed blocks, resume without reprogramming.

    python -m vlsi.r3.host.r3_session start            # board: detached run (pid + log under vlsi/reports/)
    python -m vlsi.r3.host.r3_session run              # board: foreground (what `start` launches)
    python -m vlsi.r3.host.r3_session resume RAW       # board: after a host crash, no reprogram
    python -m vlsi.r3.host.r3_session plan             # the block table, no board

Every block starts with a header quoting the registration commit, the bitstream SHA-256 and the board serial. Each
readout is checked against the STOP rules (power or link loss, reprogram, serial or bitstream mismatch, on-die ALARM
or margin_q, state / calibration / output guard, die T outside 30-50 degC, 3 failed sysmon reads). Each block ends with
a checkpoint record and a line in RAW.sha256.jsonl holding the sha256 of the raw file up to and including it.
Stamping is fail-closed (RC-R3-8): SHA + nonce once, before anything is written or programmed; HEAD re-checked at
the end. The board code paths are only reached through HwIO; tests drive the same runner with ReplayIO (no board).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from vlsi.r3.host import drift_legs as DL
from vlsi.r3.host import prereg_oc_r3 as P
from vlsi.r3.host import validate_stamps as V
from vlsi.r3.host.cm_check_c import Recorder

BITSTREAM = V.REPO / "vlsi" / "r3" / "build" / "r3_prod.bit"
BITSTREAM_SHA = "6698a72d47d453beb88803f3a0cd15f495862d8a1f3429dba287170d982e8ad8"
SERIAL = "210292B578F2A"
REG_DOCS = ("docs/prereg_r3_effect_ladder.md", "docs/prereg_r3_temp_step.md", "docs/r3_board_session_plan.md")
STATE = "QUARANTINED"
SEED = 20261103
T_MIN, T_MAX, SYSMON_FAILS, LINK_FAILS = 30.0, 50.0, 3, 3
PLATEAU_S = 2070                       # 30 min plateau + 4.5 min transition share (temp-step plan 4.6 h / 8)
RECAL_R_MIN = (2, 5, 10, 5, 10, 2, 10, 2, 5)
SERVE_S = 15 * 60
COOL_TOL_C, COOL_SLOPE, COOL_HOLD_S, COOL_CAP_S = 0.3, 0.05, 600, 3600
INSTR = {1: "WARM: enclosure fitted, fan off", 0: "BASE: enclosure removed, fan off", -1: "COOL: fan on, enclosure removed"}


class Stop(Exception):
    """A STOP rule fired: recorded, never retried in this session."""


# --------------------------------------------------------------------------- plan
def _cut(seg: str, phases: list[tuple], total: float, n: int) -> list[dict]:
    """Cut one segment's phase timeline (start_s, end_s, tags, stim, instruction) into n equal blocks."""
    out, L = [], total / n
    for j in range(n):
        a, b = j * L, (j + 1) * L
        ph = [(max(s, a) - a, min(e, b) - a, tg, st, ins if s >= a else None) for s, e, tg, st, ins in phases if s < b and e > a]
        out.append({"seg": seg, "dur_s": L, "phases": ph})
    return out


def plan(scale: float = 1.0) -> list[dict]:
    """The registered block list. scale < 1 only for replay tests (never on the board)."""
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
    blocks.append({"seg": "cooldown", "dur_s": COOL_CAP_S, "phases": [(0, COOL_CAP_S, {"phase": "cooldown"}, False, INSTR[0])]})
    rng = np.random.default_rng(SEED)
    pr = []
    for j in range(P.N_PAIRS):
        on_first = bool(rng.random() < 0.5)
        a = j * 120
        for h, stim in ((0, on_first), (1, not on_first)):
            pr.append((a + 60 * h, a + 60 * (h + 1), {"phase": "pair", "pair": j, "half": "on" if stim else "off"}, stim, None))
    blocks += _cut("waster", pr, 120 * P.N_PAIRS, 3)
    for i, b in enumerate(blocks):
        b["id"] = i
        b["dur_s"] *= scale
        b["phases"] = [(s * scale, e * scale, tg, st, ins) for s, e, tg, st, ins in b["phases"]]
    return blocks


def plan_hours(blocks: list[dict], cooldown_h: float = 0.5) -> dict:
    by = {}
    for b in blocks:
        by[b["seg"]] = by.get(b["seg"], 0.0) + (cooldown_h * 3600 if b["seg"] == "cooldown" else b["dur_s"]) / 3600
    powered = sum(by.values()) + 0.25             # + close
    return {"by_segment_h": by, "blocks": len(blocks), "powered_h": powered, "total_h": powered + 1.0,
            "total_h_cooldown_at_cap": powered + 1.0 + COOL_CAP_S / 3600 - cooldown_h}


# --------------------------------------------------------------------------- guards
def guard(st, base: dict, cnt: dict, cycles: int, t_prog_s: float, temps: list) -> str | None:
    """The STOP rules on one readout or checkpoint. None = carry on. base["cyc_off_s"]: cycle-counter seconds minus
    wall seconds at programming (the counter starts at configuration, t0 is taken after boot)."""
    if not DL.same_boot(cycles - int(base.get("cyc_off_s", 0.0) * DL.cm_check_c.CLK_MHZ * 1e6), t_prog_s):
        return f"reprogram or power loss: cycle counter {cycles} vs {t_prog_s:.0f} s since programming"
    if st.state == "ALARM" or cnt["alarm_cnt"] > base["alarm_cnt"]:
        return f"on-die ALARM: state {st.state}, alarm_cnt {base['alarm_cnt']} -> {cnt['alarm_cnt']}"
    if cnt["margin_cnt"] > base["margin_cnt"]:
        return f"on-die margin_q: margin_cnt {base['margin_cnt']} -> {cnt['margin_cnt']}"
    if st.calibrated or st.out_open or st.state != STATE or not st.cm:
        return f"guard: state {st.state} cm {st.cm} calibrated {st.calibrated} open {st.out_open}"
    if temps and temps[-1] is not None and not T_MIN <= temps[-1] <= T_MAX:
        return f"guard: die T {temps[-1]} outside {T_MIN}-{T_MAX} degC"
    if len(temps) >= SYSMON_FAILS and all(x is None for x in temps[-SYSMON_FAILS:]):
        return f"guard: {SYSMON_FAILS} consecutive sysmon read failures"
    return None


def cooled(ts: list[float], Ts: list[float], baseline: float) -> bool:
    """Within +-COOL_TOL_C of baseline and |slope| < COOL_SLOPE degC/min, both held over the last COOL_HOLD_S."""
    t, T = np.array(ts), np.array(Ts, float)
    m = t >= t[-1] - COOL_HOLD_S if t.size else t
    if not t.size or t[-1] - t[0] < COOL_HOLD_S or m.sum() < 3:
        return False
    return bool(np.all(np.abs(T[m] - baseline) <= COOL_TOL_C) and abs(np.polyfit(t[m] / 60, T[m], 1)[0]) < COOL_SLOPE)


def sha_prefix(path: Path, n: int) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read(n)).hexdigest()


# --------------------------------------------------------------------------- runner
class Session:
    def __init__(self, raw: Path, io, stamp: dict, reg_sha: str, blocks: list[dict], clock=time.time):
        self.raw, self.io, self.stamp, self.reg_sha, self.blocks, self.clock = raw, io, stamp, reg_sha, blocks, clock
        self.rec = Recorder(raw)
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
        """A board call that keeps failing is a lost link or lost power: STOP, never a retry with a reprogram."""
        err = None
        for _ in range(LINK_FAILS):
            try:
                return fn(*a)
            except Stop:
                raise
            except Exception as exc:                              # noqa: BLE001 -- counted, then a STOP
                err = f"{type(exc).__name__}: {exc}"
        raise Stop(f"power or link loss: {LINK_FAILS} consecutive failures ({err})")

    def identity(self) -> str | None:
        s = self._call(self.io.serial)
        if s != SERIAL:
            return f"board serial {s!r} != {SERIAL}"
        h = self._call(self.io.bitstream_sha)
        if h != BITSTREAM_SHA:
            return f"bitstream sha256 {h} != {BITSTREAM_SHA}"
        return None

    def run(self, t0: float, base: dict, start: int = 0, attempt: int = 0, i: int = 0) -> int:
        """base: the on-die counters read right after programming; any rise since is a STOP, crash gaps included."""
        baseline, temps = None, []
        for blk in self.blocks[start:]:
            try:
                why = self.identity()
                if why:
                    return self.stop(why, blk["id"])
                self.rec.append({"kind": "segment", "block": blk["id"], "seg": blk["seg"], "attempt": attempt,
                                 "registration_sha": self.reg_sha, "bitstream_sha256": BITSTREAM_SHA, "serial": SERIAL,
                                 **self.stamp, "t_s": self.clock() - t0})
                tb, said, cts, cTs = self.clock(), set(), [], []
                if blk["seg"] == "cooldown":
                    baseline = self.baseline()
                while (rel := self.clock() - tb) < blk["dur_s"]:
                    ph = next((p for p in blk["phases"] if p[0] <= rel < p[1]), blk["phases"][-1])
                    if ph[4] and ph[0] not in said:
                        said.add(ph[0])
                        self.rec.append({"kind": "instruction", "block": blk["id"], "t_s": self.clock() - t0, "text": ph[4], **ph[2]})
                        print("OPERATOR:", ph[4], flush=True)
                    x = self._call(self.io.readout, ph[3])
                    st, cnt, cyc = self._call(self.io.status), self._call(self.io.counters), self._call(self.io.cycles)
                    t_s = self.clock() - t0
                    temps.append(x["env"].get("temp_c"))
                    self.rec.append({"kind": "readout", "i": i, "t_s": t_s, "state": st.state, "cm": st.cm, "calibrated": st.calibrated,
                                     "out_open": st.out_open, "env": x["env"], "w": x["w"], "block": blk["id"], "attempt": attempt,
                                     "stim": ph[3], **ph[2]})
                    i += 1
                    why = guard(st, base, cnt, cyc, t_s, temps)
                    if why:
                        return self.stop(why, blk["id"])
                    if blk["seg"] == "cooldown" and temps[-1] is not None:
                        cts.append(t_s)
                        cTs.append(temps[-1])
                        if cooled(cts, cTs, baseline):
                            break
                self._call(self.io.set_stim_off)
                st, cnt, cyc = self._call(self.io.status), self._call(self.io.counters), self._call(self.io.cycles)
                why = guard(st, base, cnt, cyc, self.clock() - t0, temps)      # a rise after the last readout is a STOP too
                if why:
                    return self.stop(why, blk["id"])
                self.rec.append({"kind": "checkpoint", "block": blk["id"], "attempt": attempt, "i": i, "t_s": self.clock() - t0,
                                 **cnt, "cycles": cyc,
                                 **({"cooldown_reached": bool(cts) and cooled(cts, cTs, baseline), "baseline_c": baseline}
                                    if blk["seg"] == "cooldown" else {})})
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
        try:
            h = self.io.head()
        except Exception as exc:                                  # noqa: BLE001 -- a failed git call counts as moved
            return {"kind": "head_check", "git_sha_at_end": None, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"kind": "head_check", "git_sha_at_end": h, "ok": h == self.stamp["git_sha"]}

    def baseline(self) -> float:
        """Cooldown baseline: mean die T of the recal-segment readouts (last attempt of each block)."""
        recs = self.rec.records()
        ok = {(r["block"], r["attempt"]) for r in recs if r["kind"] == "checkpoint"}
        T = [r["env"]["temp_c"] for r in recs if r["kind"] == "readout" and r.get("phase") in ("recal", "serve")
             and (r["block"], r["attempt"]) in ok and r["env"].get("temp_c") is not None]
        if not T:
            raise Stop("no recal-segment temperature: cooldown baseline undefined")
        return float(np.mean(T))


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


def resume_point(recs: list[dict]) -> tuple[int, int, int]:
    """(next block, attempt, next readout index) after a crash. One resume per block; a STOP or an end is final."""
    if any(r["kind"] in ("stop", "end") for r in recs):
        raise Stop("the session already stopped or ended")
    cps = [r for r in recs if r["kind"] == "checkpoint"]
    nxt = cps[-1]["block"] + 1 if cps else 0
    if sum(r["kind"] == "resumed" and r["block"] == nxt for r in recs) >= 1:
        raise Stop(f"block {nxt} was resumed once already: one resume per block")
    i = max((r["i"] for r in recs if r["kind"] == "readout"), default=-1) + 1
    return nxt, 1 + sum(r["kind"] == "resumed" and r["block"] == nxt for r in recs), i


def resume_session(raw: Path, io, clock=time.time, blocks=None) -> int:
    rec = Recorder(raw)
    hlp = raw.with_name(raw.name + ".sha256.jsonl")
    hl = [json.loads(x) for x in hlp.read_text(encoding="utf-8").splitlines() if x.strip()] if hlp.exists() else []
    if not hl or sha_prefix(raw, hl[-1]["bytes"]) != hl[-1]["sha256"]:     # before parsing: tampered bytes may not parse
        rec.append({"kind": "stop", "reason": "raw file differs from its last manifested checkpoint (or no manifest)"})
        print("STOP: raw file differs from its manifest", flush=True)
        return 3
    recs = rec.records()                                  # a torn line raises: data lost, no resume
    start = recs[0]
    stamp = {k: start[k] for k in ("git_sha", "batch_nonce")}
    s = Session(raw, io, stamp, start["registration_sha"], blocks or plan(start.get("scale", 1.0)), clock)
    prog = next(r for r in recs if r["kind"] == "programmed")
    t0, base = prog["t0"], prog["counters"]
    blk = None
    try:
        if io.head() != stamp["git_sha"]:
            raise Stop("HEAD moved since the session stamp")
        blk, attempt, i = resume_point(recs)
        why = s.identity()
        if why:
            raise Stop(why)
        if not DL.same_boot(s._call(io.cycles) - int(base.get("cyc_off_s", 0.0) * DL.cm_check_c.CLK_MHZ * 1e6), clock() - t0):
            raise Stop("reprogram or power loss: not the same boot on resume")
        rec.append({"kind": "abandoned_partial", "block": blk, "attempt": attempt - 1, "after_i": i - 1})
        rec.append({"kind": "resumed", "block": blk, "attempt": attempt, "t_s": clock() - t0})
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
        t0 = time.time()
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

    def serial(self) -> str:
        from serial.tools import list_ports
        from hl_driver import find_port                      # sys.path set up by r3_hw
        port = find_port()
        sn = next((p.serial_number or "" for p in list_ports.comports() if p.device == port), "")
        return sn[:-1] if sn[-1:].upper() in ("A", "B") else sn      # FT2232 channel letter

    def bitstream_sha(self) -> str:
        return hashlib.sha256(BITSTREAM.read_bytes()).hexdigest()

    def readout(self, stim: bool) -> dict:
        from vlsi.r3.host import cm_check_d as D, drift_char as C
        w = D.burst(_Stim(self.b, stim), json.loads(DL.CFG_PATH.read_text())["readout"]["burst_s"])
        return {"w": DL.compact(w), "env": C.env_read(self.sm)}

    def status(self):
        return self.b.status()

    def counters(self) -> dict:
        from vlsi.r3.host import r3_hw
        return {"alarm_cnt": self.b.rd(r3_hw.R_ALARM_CNT), "margin_cnt": self.b.rd(r3_hw.R_MARGIN_CNT)}

    def cycles(self) -> int:
        return self.b.cycles()

    def set_stim_off(self) -> None:
        self.b.set_workload(False)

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

    def head(self) -> str:
        return self.head_sha


def _replay_dir_ok(d: Path) -> bool:
    d = d.resolve()
    return not any(d.is_relative_to((V.REPO / x).resolve()) for x in ("results", "vlsi/reports"))


def start_session(io, raw_dir: Path, scale: float = 1.0, clock=time.time, stamp: dict | None = None, reg_sha: str | None = None) -> tuple[int, Path | None]:
    """Refusals (nothing written, nothing programmed) come first. Then stamp, raw header, one programming, the run."""
    try:
        reg_sha = reg_sha or registration_sha()
        stamp = stamp or DL.leg_stamp()
    except Exception as exc:                                  # noqa: BLE001 -- refused before anything exists
        print(f"REFUSED: {type(exc).__name__}: {exc}")
        return 2, None
    if io.serial() != SERIAL or io.bitstream_sha() != BITSTREAM_SHA:
        print("REFUSED: board serial or bitstream hash mismatch")
        return 2, None
    raw = raw_dir / f"r3_session_{BITSTREAM_SHA[:16]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl"
    s = Session(raw, io, stamp, reg_sha, plan(scale), clock)
    s.rec.append({"kind": "start", **stamp, "registration_sha": reg_sha, "bitstream_sha256": BITSTREAM_SHA, "serial": SERIAL,
                  "scale": scale, "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "pid": os.getpid()})
    s.manifest_line(None, "start")
    t0 = io.program()
    base = dict(s._call(io.counters), cyc_off_s=s._call(io.cycles) / (DL.cm_check_c.CLK_MHZ * 1e6) - (clock() - t0))
    s.rec.append({"kind": "programmed", "t0": t0, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)), "counters": base})
    return s.run(t0, base), raw


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "plan":
        b = plan()
        print(json.dumps({"hours": plan_hours(b), "blocks": [{"id": x["id"], "seg": x["seg"], "h": round(x["dur_s"] / 3600, 3)} for x in b]}, indent=1))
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
        last = max(r.get("t_s", 0) for r in Recorder(target).records())
        io = ReplayIO(now=last + 5.0)
        return resume_session(target, io, io.clock)
    if cmd == "start":                                        # detached: survives the terminal and the agent session
        log = DL.REPORTS / f"r3_session_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.log"
        flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if sys.platform == "win32" else 0
        p = subprocess.Popen([sys.executable, "-m", "vlsi.r3.host.r3_session", "run"], cwd=V.REPO, stdout=open(log, "a"),
                             stderr=subprocess.STDOUT, creationflags=flags, start_new_session=sys.platform != "win32")
        print(json.dumps({"pid": p.pid, "log": str(log)}))
        return 0
    if cmd in ("run", "resume"):
        why = DL.host_problems(DL.host_facts())
        if why:
            print("REFUSED: host pre-flight:", "; ".join(why))
            return 2
        io = HwIO()
        try:
            if cmd == "run":
                rc, raw = start_session(io, DL.REPORTS)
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
