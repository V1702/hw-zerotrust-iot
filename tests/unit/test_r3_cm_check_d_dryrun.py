"""cm_check_d end to end on a fake chip: `calibrate`, `run`, `finish` on the PASS path, and the saved-on-failure
paths (ring frozen in a direct boot, ALARM in a benign block). The board attempt is single-shot, so the
harness's normal path must have run before it. SW-SYNTHETIC; proves the harness, nothing about the chip."""
import json
import random
import struct
from pathlib import Path

import numpy as np
import pytest

from vlsi.r3.host import cm_check_c as C
from vlsi.r3.host import cm_check_d as D
from vlsi.r3.host import freeze_runs, gen_r3_consts, hw_stages, r3_hw, r3_ref, regime_char, rule_v2, sim_verify

REPO = Path(__file__).resolve().parents[2]
CFG = json.loads((REPO / "config" / "r3_cm_check_d.json").read_text())
CAL = {"rule": "v2", "check": "r3_cm_check_d", "median": 4622, "mad": 1, "k1": 12, "w": 16, "n": 4, "q": 3,
       "se2_q": 325, "sr2_q": 584, "con_q": round(4621.0 * 256)}
BY_CODE = {r3_ref.V_TRUSTED: "TRUSTED", r3_ref.V_DEGRADED: "DEGRADED", r3_ref.V_QUARANTINED: "QUARANTINED"}


class Chip:
    """The R3Board surface the harness uses. Host reads while ops run are allowed (the PC polls); DIAG is modelled."""

    def __init__(self, rng, freeze_direct=False, alarm_block=None):
        self.rng, self.state, self.cal, self.diag_open, self.wl, self.stim = rng, "UNCAL", None, False, False, False
        self.ops, self.rel, self.sup, self.alarm, self.margin, self.frozen = 0, 0, 0, 0, 0, False
        self.ring, self.t_last, self.ctl_n, self.seq, self.cyc = [], 0, 0, 0, 0
        self.freeze_direct, self.alarm_block, self.verdicts, self.hl = freeze_direct, alarm_block, 0, self
        self.k_ctl, self.ctl_seq = b"k", 0
        self.ts = {"stim": 0, "alarm": 0, "gate": 0, "sup": 0}

    def _advance(self, n=500):
        if not self.wl or self.state in ("ALARM", "REVOKED"):
            return
        self.ops += n
        if self._open():
            self.rel += n
        else:
            self.sup += n

    def _open(self):
        return (self.state == "TRUSTED" and bool(self.cal)) or (self.state == "DEGRADED" and bool(self.cal and self.cal.con_q))

    def _cm(self):
        return self.state in ("DEGRADED", "ALARM", "QUARANTINED", "REVOKED")

    def _refill(self):
        recs = []
        for _ in range(64):
            t = self.rng.randrange(3, 40) if self._cm() else 0
            self.cyc += 123 + (8 * t + 4 if self._cm() else 0)
            self.seq += 1
            b0 = int(np.random.default_rng(self.seq).normal(4621.0 if self._cm() else 4622.0, 5.8 if self._cm() else 2.1))
            x = [b0 // 14] * 14
            x[0] += b0 - sum(x)
            recs.append((self.seq, self.cyc, x, b0, abs(b0 - (self.cal.median if self.cal else 0))))
            self.t_last = t
        self.ring = recs

    def set_workload(self, on, stim=False):
        if self.wl and not on and self.alarm_block is not None and self.verdicts == self.alarm_block:
            self.ts["stim"] = self.cyc            # benign ALARM while ops run: on chip it needs ops
            self._enter_alarm(100)
        if self.wl and not on and self.state != "ALARM":
            self._advance(40000)
            if not self.frozen:
                self._refill()
        self.wl, self.stim = on, stim
        if stim and self.state != "ALARM":
            self.ts["stim"] = self.cyc
            self._enter_alarm(7000)

    def _enter_alarm(self, dt):
        self.state, self.diag_open, self.frozen = "ALARM", False, True
        self.alarm += 1
        self.ts["alarm"] = self.ts["stim"] + dt
        self.ts["gate"] = self.ts["alarm"] + 1
        self.ts["sup"] = self.ts["stim"] + 50

    def status(self):
        self._advance()
        code = r3_hw.S[self.state]
        return r3_hw.Status(code | int(self._cm()) << 31 | int(self._open()) << 30 | int(bool(self.cal)) << 29)

    def wait_state(self, name, t=5.0):
        st = self.status()
        if st.state != name:
            raise TimeoutError(f"state {st.state}, wanted {name}")
        return st

    def _gated(self):
        if not self.diag_open:
            raise RuntimeError("SLVERR: DIAG closed")

    def rd(self, a):
        self._advance()
        if a in (r3_hw.R_FZ_STATUS, r3_hw.R_FZ_COUNT, r3_hw.R_EV_CNT):
            self._gated()
        return {r3_hw.R_ID: r3_hw.ID_VAL, r3_hw.R_OPS: self.ops, r3_hw.R_REL: self.rel, r3_hw.R_SUP: self.sup,
                r3_hw.R_ALARM_CNT: self.alarm, r3_hw.R_MARGIN_CNT: self.margin, r3_hw.R_FUC: self.t_last,
                r3_hw.R_THR: self.cal.k1 * self.cal.mad if self.cal else 0, r3_hw.R_DIAG: int(self.diag_open),
                r3_hw.R_FZ_STATUS: int(self.frozen) << 31, r3_hw.R_FZ_COUNT: self.seq, r3_hw.R_EV_CNT: 0,
                r3_hw.R_STATUS: self.status().raw}.get(a, 0)

    def read_block(self, a, n):
        self._gated()
        out = []
        for seq, cyc, x, b0, dev in self.ring:
            pairs = [(x[i] << 16) | x[i + 1] for i in range(0, 14, 2)]
            w13 = (r3_hw.S[self.state] << 12) | 14
            out += [seq, cyc & 0xFFFFFFFF, (cyc >> 32) << 16 | 0x3FFF, *pairs, b0, dev, 0, w13, 0, 0]
        return out + [0] * (n - len(out))

    def rd_bytes(self, a, n):
        return r3_ref.config_digest(gen_r3_consts.rtl_hash(), self.cal)

    def ctl(self, typ, arg=b""):
        st = r3_ref.ACK_EXECUTED
        if typ == r3_ref.CTL_CALIB:
            self.cal, self.state = r3_ref.Calib(*struct.unpack(">IIBBBBHHi", arg[:20])), "TRUSTED"
        elif typ == r3_ref.CTL_VERDICT:
            want = BY_CODE[arg[0]]
            if want == "TRUSTED" and not self.cal:
                st = r3_ref.ACK_REFUSED
            else:
                self.state = want
                if want == "DEGRADED" and self.freeze_direct:
                    self.frozen, self.margin = True, self.margin + 1
                self.verdicts += 1
        elif typ == r3_ref.CTL_CLEAR:
            self.state = "DEGRADED"
        return {"status": st, "ack_mac_ok": True}

    def diag(self, open_):
        self.diag_open = open_

    def events(self, seen):
        self._gated()
        return 0, []

    def timestamps(self, sup=False):
        self._gated() if sup else None
        return dict(self.ts)

    def schr(self, nonce):
        return {"status": r3_ref.ACK_EXECUTED}, b"\x03" + nonce

    def close(self):
        pass


class FakeRun:
    prod = enrol = keyleak = Path("x.bit")
    chip_kw: dict = {}

    def __init__(self, raw):
        self.raw, self.board, self.helper, self.response, self.rng = Path(raw), None, [[0]], b"r", random.Random(11)
        self.boots = 0

    def boot(self, bit, helper=None, **kw):
        self.boots += 1
        self.board = Chip(self.rng, **FakeRun.chip_kw)
        return {}


class V:
    def __init__(self, *a, **k):
        self.store = type("S", (), {"last_counter": staticmethod(lambda d: -1)})()

    def issue(self):
        return b"n" * 16

    def register(self, d):
        pass

    def verify(self, f):
        rec = type("R", (), {"counter": 1, "window_seq": 10 ** 12, "detection_state": 0, "severity": 0, "controller_state": 1})()
        return type("Rs", (), {"accepted": True, "reason": "accepted", "record": rec})()


def small_cfg():
    cfg = json.loads(json.dumps(CFG))
    cfg["calibration"]["cm_on"] |= {"boots": 2, "ops_per_boot": 610, "min_ops": 1000, "burst_s": 0.0, "max_ops": 4000}
    cfg["procedure"] |= {"direct_boots": 2, "ops_per_boot": 610, "ref_ops_direct": 122, "ref_ops_benign": 122, "ref_burst_s": 0.0,
                         "blocks_per_mode": 2, "block_s": 0.0, "ops_per_mode_min": 1, "pc_runs": 1, "pc_n": 3, "pc_settle_s": 0.0,
                         "fail_closed_hold_s": 0.0}
    return cfg


@pytest.fixture
def rig(tmp_path, monkeypatch):
    cal = tmp_path / "cal.json"
    monkeypatch.setattr(D, "REPORTS", tmp_path)
    monkeypatch.setattr(D, "RESULTS", tmp_path)
    monkeypatch.setattr(D, "CAL_PATH", cal)
    monkeypatch.setattr(D, "DIRECT_MIN_OPS", 1000)
    monkeypatch.setattr(D, "preflight", lambda cfg: None)
    monkeypatch.setattr(D, "_git", lambda *a: "abc1234" + "0" * 33 if a[0] != "status" else "")
    monkeypatch.setattr(D, "power_check", lambda c, cfg: {"met": True, "k_max": {"off": 0, "on": 0}})
    monkeypatch.setattr(hw_stages, "Run", FakeRun)
    monkeypatch.setattr(hw_stages, "enrolment", lambda R: [])
    monkeypatch.setattr(hw_stages, "lookup_calibration", lambda *a, **k: str(cal))
    monkeypatch.setattr(sim_verify, "Verifier", V)
    monkeypatch.setattr(regime_char, "Sysmon", lambda: (_ for _ in ()).throw(RuntimeError("no vivado")))
    monkeypatch.setattr(freeze_runs.time, "sleep", lambda s: None)

    def load(R):
        R.boot(R.prod)
        R.board.ctl(r3_ref.CTL_CALIB, r3_ref.Calib.from_json(json.loads(cal.read_text())).arg())
        return [{"verdict": "PASS"}]
    monkeypatch.setattr(hw_stages, "calibrate_load", load)
    FakeRun.chip_kw = {}
    return tmp_path, cal


def results(tmp):
    r = list(tmp.glob("*_check_d.json"))
    assert len(r) == 1
    return json.loads(r[0].read_text())


def test_calibrate_end_to_end_stops_on_a_missed_bound(rig, monkeypatch):
    tmp, cal = rig
    monkeypatch.setattr(rule_v2, "capture_off", lambda R, b, s, out: None)
    fit = {k: CAL[k] for k in ("median", "mad", "k1", "w", "n", "q", "se2_q", "sr2_q")}
    monkeypatch.setattr(rule_v2, "fit", lambda o: {"calib": dict(fit), "boot_medians": [4622]})
    monkeypatch.setattr(rule_v2, "con_fit", lambda ops: {"half_width_ok": True, "residual_ok": False, "c_on": 1.0, "con_q": 256, "ci": {"half_width": 0.1},
                                                         "worst_bin_residual": 0.9, "n_ops": len(ops), "residual_by_t_bin": []})
    assert D.calibrate(small_cfg()) == 1              # residual bound missed: STOP, no c_on
    out = json.loads(cal.read_text())
    assert "con_q" not in out and out["con_stop"]


def test_calibrate_end_to_end_pass(rig, monkeypatch):
    tmp, cal = rig
    monkeypatch.setattr(rule_v2, "capture_off", lambda R, b, s, out: None)
    fit = {k: CAL[k] for k in ("median", "mad", "k1", "w", "n", "q", "se2_q", "sr2_q")}
    monkeypatch.setattr(rule_v2, "fit", lambda o: {"calib": dict(fit), "boot_medians": [4622]})
    monkeypatch.setattr(C, "CFG_PATH", D.CFG_PATH)
    monkeypatch.setattr(rule_v2, "CON_HALF_MAX", 5.0)   # the fake's few ops cannot meet 0.15: the bound itself is unit-tested
    monkeypatch.setattr(rule_v2, "CON_RESID_MAX", 5.0)
    assert D.calibrate(small_cfg()) == 0
    out = json.loads(cal.read_text())
    assert out["con_q"] == out["con"]["con_q"] and out["con"]["guard"]["boots"] >= 2
    assert out["con"]["guard"]["anchor_match_min"] == 1.0 and out["con"]["guard"]["released_delta"] == 0
    assert D.calibrate(small_cfg()) == 2              # one calibration session: a second is refused


def wide_gates(monkeypatch):
    monkeypatch.setattr(rule_v2, "CON_HALF_MAX", 5.0)
    monkeypatch.setattr(rule_v2, "CON_RESID_MAX", 5.0)
    monkeypatch.setattr(D, "HALF_MAX", 5.0)
    monkeypatch.setattr(D, "BOUND_MAX", 50.0)
    monkeypatch.setattr(D, "RESID_MAX", 5.0)


def test_run_end_to_end_pass_writes_the_result_and_reanalyzes(rig, monkeypatch):
    tmp, cal = rig
    wide_gates(monkeypatch)
    cal.write_text(json.dumps(CAL))
    assert D.run(small_cfg()) == 0
    r = results(tmp)
    assert r["verdict"]["verdict"] == "PASS"
    assert r["fail_closed_uncal"]["pass"] and r["fail_closed_no_con"]["pass"] and r["benign"]["pass"]
    assert r["direct_estimation"]["pass"] and r["positive_control"]["pass"]
    assert r["positive_control"]["alarm_cnt_delta"] == 3
    d = r["drift_reported"]
    assert set(d["named_means"]) == {"ref_start", "ref_mid", "ref_end", "ref_after_pc"} and d["same_boot_start_to_end"] is not None
    assert r["a2_hits_reported"]["predicted_from_ring_rate"]["blocks"] > 0
    assert r["a2_calib_registers_reported"]["cfg_digest_match"] and r["a2_calib_registers_reported"]["thr_match"]
    assert r["age_reported"]["n"] > 0 and r["schr_frames"]["accepted"] == r["schr_frames"]["blocks"] == 4
    raw = next(tmp.glob("r3_cm_check_d_6698*.jsonl"))
    for f in tmp.glob("*_check_d.json"):
        f.unlink()
    D.finish(raw)                                     # re-derives from the raw record alone
    r2 = results(tmp)
    assert r2["direct_estimation"] == r["direct_estimation"] and r2["drift_reported"] == r["drift_reported"]


def test_run_stops_when_the_ring_freezes_in_a_direct_boot_and_saves_everything(rig, monkeypatch):
    tmp, cal = rig
    wide_gates(monkeypatch)
    cal.write_text(json.dumps(CAL))
    FakeRun.chip_kw = {"freeze_direct": True}
    assert D.run(small_cfg()) == 1
    r = results(tmp)
    assert r["verdict"]["verdict"] == "FAIL" and r["verdict"]["stopped_at"] == "direct_estimation"
    assert "benign" not in r and "positive_control" not in r


def test_run_stops_on_an_alarm_in_a_benign_block_with_provenance_read(rig, monkeypatch):
    tmp, cal = rig
    wide_gates(monkeypatch)
    cal.write_text(json.dumps(CAL))
    FakeRun.chip_kw = {"alarm_block": 2}
    monkeypatch.setattr(Chip, "__init__", _alarm_only_after_load(Chip.__init__))
    assert D.run(small_cfg()) == 1
    r = results(tmp)
    assert r["verdict"]["stopped_at"] == "benign" and "stop" in r and not r["benign"]["pass"]
    assert isinstance(r["verdict"]["final_snapshot"]["events"], list)   # DIAG re-opened: the provenance is read


def _alarm_only_after_load(init):
    """Arm the alarm only on the benign boot: the boot where DIAG opens with ref_ops_benign pending."""
    boots = {"n": 0}

    def wrapped(self, rng, freeze_direct=False, alarm_block=None):
        boots["n"] += 1
        init(self, rng, freeze_direct, alarm_block if boots["n"] == 5 else None)
    return wrapped
