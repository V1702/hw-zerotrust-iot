"""L-07 harness, segment B2, against a fake board (no hardware; never evidence for any gate).

The fake models what B2 reads: a per-programming nonce, the blk_sel lock, the CALIB nonce/blk_sel check, the output gate,
the XADC register and hw_sysmon. Every refusal is shown failing with its guard switched off (`broken`) and is paired with the
accepts-good run.
"""
import hashlib
import random
import struct
import subprocess
from pathlib import Path

import pytest

from tests.unit.test_l07_session import COUNTS, STAMP, export
from vlsi.r3.host import l07_analyze as A
from vlsi.r3.host import l07_session as L
from vlsi.r3.host import r3_hw, r3_ref
from vlsi.r3.host import r3_session as S
from vlsi.r3.host.hw_stages import DEVICE_ID

MU = {0: 32790.0, 3: 32810.0}                  # the fake's mean b0_diff per block size
SMALL = 512                                    # ops per capture where the verdict under test is not the calibration
SEG = "B2"
PER = {"cal_0": 2, "cal_3": 2}                 # prod programmings per block; prog_NN, fc_* and xadc take one
CHECKS = {"calibration", "fail_closed", "recal_programming", "nonce_distinct", "xadc_vs_sysmon"}


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(L, "export_sha", lambda: hashlib.sha256(export()).hexdigest())
    monkeypatch.setattr(L, "HOLD_S", 0)


def first_boot(block_id: str, n_ops=SMALL) -> int:
    """1-based index of the first programming of a block: 10 enrol boots + 1 enrol-bitstream boot come first."""
    n = L.N_ENROL + 1
    for bid, _, _ in L.plan(SEG, n_ops=n_ops):
        if bid == block_id:
            return n + 1
        n += PER.get(bid, 0 if bid == "enrol" else 1)
    raise KeyError(block_id)


class Status:
    def __init__(self, b):
        self.state, self.out_open, self.calibrated, self.cm = b.state, b.out_open, b.calibrated, b.cm


class Board:
    def __init__(self, rig, variant, helper, keys):
        self.rig, self.variant, self.helper, self.keys = rig, variant, helper, keys
        self.idx = len(rig.boots)
        self.nonce = rig.new_nonce()
        self.pn_lock = self.idx not in rig.unlocked and "pn_lock" not in rig.broken
        self.blk, self.blk_lock, self.con = 0, False, 0
        self.state, self.calibrated, self.out_open, self.cm = "UNCAL", False, False, False
        self.wl, self.ops, self.rel = False, 0, 0
        self.shift = rig.shifts.get(self.idx, 0.0)
        self.bind_calib = lambda cal: r3_hw.R3Board.bind_calib(self, cal)

    # ---- registers
    def puf_counts(self):
        assert self.variant == "enrol"
        return list(COUNTS)

    def rd(self, a):
        if a == r3_hw.R_KEY_IS_ZERO:
            return 0
        if a in (r3_hw.R_HELPER_HI, r3_hw.R_HELPER_LO):
            hb = r3_ref.helper_bytes(self.helper)
            return int.from_bytes(hb[:4] if a == r3_hw.R_HELPER_HI else hb[4:], "big")
        if a == r3_hw.R_BLK:
            return self.pn_lock << 3 | self.blk_lock << 2 | self.blk
        if a in (r3_hw.R_PNONCE_HI, r3_hw.R_PNONCE_LO):
            n = self.nonce if self.pn_lock else 0
            return n >> 32 if a == r3_hw.R_PNONCE_HI else n & 0xFFFFFFFF
        if a == r3_hw.R_OPS:
            self.ops += 1000 * self.wl
            return self.ops
        if a == r3_hw.R_REL:
            self.rel += 1000 * (self.wl and self.out_open)
            return self.rel
        if a == r3_hw.R_XADC:
            return self.rig.xadc_word()
        raise KeyError(hex(a))

    def wr(self, a, v):
        if a == r3_hw.R_BLK and not self.blk_lock:
            self.blk = v & 3

    def status(self):
        return Status(self)

    def wait_state(self, name, timeout_s=5.0):
        if self.state != name:
            raise TimeoutError(f"timeout; last state {self.state}")
        return Status(self)

    def diag(self, open_):
        pass

    def set_workload(self, on, stim=False):
        self.wl = on

    # ---- control channel
    def ctl(self, typ, arg=b"", seq=None):
        br = self.rig.broken
        want = r3_ref.derive(r3_ref.puf_response(COUNTS, self.helper), DEVICE_ID)["r3_ctl"]
        st = r3_ref.ACK_EXECUTED
        if typ == r3_ref.CTL_CALIB:
            _med, _mad, _k1, _w, _n, _q, _se, _sr, con, pn, blk = struct.unpack(">IIBBBBHHiQB", arg[:29])
            self.rig.calibs.append((self.idx, pn, blk))
            if "nonce_check" not in br and not (self.pn_lock and pn == self.nonce and blk == self.blk):
                st = r3_ref.ACK_REFUSED
            else:
                self.calibrated, self.blk_lock, self.con = True, True, con
                self.state, self.out_open = "TRUSTED", True        # the probe's threshold is above the range: open
        elif typ == r3_ref.CTL_VERDICT:
            code = arg[0]
            if code == r3_ref.V_QUARANTINED:
                self.state, self.out_open = "QUARANTINED", False
            elif code == r3_ref.V_TRUSTED:
                if not self.calibrated and "uncal_gate" not in br:
                    st = r3_ref.ACK_REFUSED
                else:
                    self.state, self.out_open = "TRUSTED", True
            elif code == r3_ref.V_DEGRADED:
                self.state, self.cm = "DEGRADED", True
                self.out_open = self.con != 0 or "no_con_gate" in br
        return {"status": st, "ack_mac_ok": self.keys["r3_ctl"] == want, "state": 0, "seq": 1, "counter": 0, "type": typ}


class Rig:
    def __init__(self, fail=None, serial="210292B578F2A", broken=(), unlocked=(), shifts=None, cnt_step=1, bias=0.0,
                 nonce_mode="distinct", frozen=False, sysmon_dead=False, seed=7):
        self.boots, self.fail, self._serial, self.cyc = [], dict(fail or {}), serial, 1000
        self.broken, self.unlocked, self.shifts, self.cnt_step, self.bias = set(broken), set(unlocked), shifts or {}, cnt_step, bias
        self.nonce_mode, self.frozen, self.sysmon_dead = nonce_mode, frozen, sysmon_dead
        self.rng, self.calibs, self.i, self.cnt, self.sysmon_open = random.Random(seed), [], 0, 5, 0

    def serial(self):
        return self._serial

    def sha(self, variant):
        return L.CFG["bitstream_sha256" if variant == "prod" else "enrol_bitstream_sha256"]

    def build_file(self, name):
        return export()

    def boot(self, variant, helper, keys):
        self.boots.append(variant)
        if exc := self.fail.pop(len(self.boots), None):
            raise exc
        return Board(self, variant, helper, keys)

    def new_nonce(self):
        return 0xABCDEF if self.nonce_mode == "dup" else self.rng.getrandbits(63) + 1

    def cycles(self):
        return self.cyc

    def close(self):
        pass

    def window(self, b):
        if self.frozen:
            raise RuntimeError("by_margin_q True")
        dev = [round(self.rng.gauss(MU[b.blk] + b.shift, 1.2)) for _ in range(64)]
        return {"ok": [True] * 64, "dev": dev, "b0": dev, "both": 0, "margin_q": 0, "cyc": list(range(64)), "seq0": 0, "t_last": 0}

    def _temp(self):
        return 30.0 + 0.01 * self.i

    def xadc_word(self):
        self.i += 1
        self.cnt = (self.cnt + self.cnt_step) & 0xFFFF
        return self.cnt << 16 | round((self._temp() + 273.15) * 4096 / 503.975)

    def sysmon_c(self):
        self.sysmon_open += 1
        return None if self.sysmon_dead else round(self._temp() + self.bias + self.rng.gauss(0, 0.05), 3)

    def sysmon_close(self):
        self.sysmon_open = 0


def run(tmp_path, rig, n_ops=SMALL, **kw):
    raw = tmp_path / "raw.jsonl"
    blocks = L.plan(SEG, n_ops=n_ops)
    return L.start_segment(rig, raw, SEG, STAMP, blocks=blocks, **kw), raw, blocks


def verdicts(raw):
    return {c: v["verdict"] for c, v in A.judge(A.final_records(raw), SEG).items()}


def records(raw, check):
    return [r for r in S.read_records(raw) if r.get("kind") == "record" and r.get("check") == check]


GOOD = {c: "PASS" for c in CHECKS}
UNLOCK = {first_boot("fc_unlocked")}          # the one boot the fake reports pn_lock 0 on (no healthy board does this)


@pytest.fixture(scope="module")
def good_run(tmp_path_factory):
    """One full-size B2 run on a good board; everything that only reads it shares it."""
    tmp = tmp_path_factory.mktemp("b2good")
    raw = tmp / "raw.jsonl"
    rig = Rig(unlocked=UNLOCK)
    with pytest.MonkeyPatch.context() as mp:                  # the function-scoped autouse fixture is not available here
        mp.setattr(L, "export_sha", lambda: hashlib.sha256(export()).hexdigest())
        mp.setattr(L, "HOLD_S", 0)
        assert L.start_segment(rig, raw, SEG, STAMP, blocks=L.plan(SEG)) == 0
    return raw, rig


# ----------------------------------------------------------------------------- accepts-good
def test_every_record_is_accepted_by_its_judge(good_run):
    raw, _ = good_run
    assert verdicts(raw) == GOOD
    assert not any("response" in line or "r3_ctl" in line for line in raw.read_text().splitlines())


def test_the_registered_sample_sizes_are_collected(good_run):
    raw, _ = good_run
    recs = S.read_records(raw)
    assert [len(r["rec"]["ops"]) for r in records(raw, "calibration")] == [L.CFG["calibration"]["ops_min"]] * 2
    assert sorted(r["blk_sel"] for r in records(raw, "calibration")) == L.CFG["calibration"]["blk_sel"]
    assert len(records(raw, "programming")) == L.CFG["recal_programming"]["n_programmings"] == 24
    assert len(records(raw, "xadc_vs_sysmon")[0]["rec"]["pairs"]) == L.CFG["xadc_vs_sysmon"]["n_pairs_min"]
    assert sorted(r["rec"]["rule"] for r in records(raw, "fail_closed")) == sorted(L.FAIL_RULES)
    assert not any(r["kind"] == "record" and r["check"] == "puf_enrol" for r in recs)     # only B1 judges enrolment


def test_the_calibration_centre_comes_from_ops_the_judge_never_sees(good_run):
    raw, _ = good_run
    for r in records(raw, "calibration"):
        mean = sum(r["rec"]["ops"]) / len(r["rec"]["ops"])
        assert type(r["rec"]["centre"]) is float and r["rec"]["centre"] != mean         # a separate capture
    c = {r["blk_sel"]: r for r in S.read_records(raw) if r["kind"] == "committed_calibration"}
    assert set(c) == {0, 3} and c[0]["probe"]["median"] == 0 and c[0]["probe"]["con_q"] == 0 and "pnonce" not in c[0]["probe"]


def test_the_probe_carries_each_programmings_blk_sel(good_run):
    raw, rig = good_run
    by = {}
    for idx, _pn, blk in rig.calibs:
        by.setdefault(idx, set()).add(blk)
    assert set().union(*by.values()) == {0, 3} and all(len(v) == 1 for v in by.values())   # one blk_sel per programming


def test_stale_nonce_is_the_previous_programmings_and_differs_only_in_the_nonce(good_run):
    raw, rig = good_run
    progs = {r["rec"]["programming"]: r["rec"] for r in records(raw, "programming")}
    first = first_boot("prog_00", 32768)
    for i in range(1, 24):
        stale = [c for c in rig.calibs if c[0] == first + i][0]            # the first CALIB of that programming is the stale one
        assert stale[1] == progs[i - 1]["pnonce"] and stale[2] == (0, 3)[i % 2]


# ----------------------------------------------------------------------------- each guard off -> FAIL
def tiny(tmp_path, **rig_kw):
    rc, raw, _ = run(tmp_path, Rig(**({"unlocked": UNLOCK} | rig_kw)))
    assert rc == 0
    return verdicts(raw), raw


def test_tiny_good_run_fails_only_the_calibration_for_want_of_ops(tmp_path):
    v, _ = tiny(tmp_path)
    assert v == GOOD | {"calibration": "FAIL"}                             # ops_min is the judge's: 512 < 32768


@pytest.mark.parametrize("broken,failing", [
    ("nonce_check", {"recal_programming", "fail_closed"}),            # fail_closed's unlocked rule is the same nonce check
    ("uncal_gate", {"fail_closed"}), ("no_con_gate", {"fail_closed"})])
def test_a_broken_device_rule_fails_its_check(tmp_path, broken, failing):
    v, _ = tiny(tmp_path, broken={broken})
    assert all(v[c] == ("FAIL" if c in failing else "PASS") for c in CHECKS - {"calibration"})


def test_a_duplicate_nonce_fails_the_nonce_check(tmp_path):
    v, _ = tiny(tmp_path, nonce_mode="dup")
    assert v["nonce_distinct"] == "FAIL"


def test_a_nonce_that_never_locks_is_recorded_and_fails(tmp_path):
    progs = {first_boot(f"prog_{i:02d}") for i in range(24)}
    v, raw = tiny(tmp_path, unlocked=UNLOCK | progs)
    assert v["nonce_distinct"] == v["recal_programming"] == "FAIL"
    assert {r["rec"]["pnonce"] for r in records(raw, "programming")} == {0}      # a device result is data, not a host error


def test_a_nonce_that_never_locks_stops_the_calibration(tmp_path):
    rc, _, _ = run(tmp_path, Rig(broken={"pn_lock"}))                           # no CALIB can load: nothing to calibrate
    assert rc == 3


def test_a_healthy_board_passes_the_unlocked_rule_with_pn_lock_1(tmp_path):
    rc, raw, _ = run(tmp_path, Rig())                                        # pn_lock reads 1 everywhere, as on silicon
    assert rc == 0
    assert [r["rec"]["pn_lock"] for r in records(raw, "fail_closed")] == [1, 1, 1]
    r = A.judge(A.final_records(raw), SEG)["fail_closed"]
    assert r["verdict"] == "PASS" and all(r["rules"].values())


def test_a_capture_that_keeps_nothing_stops_instead_of_looping(tmp_path):
    rig = Rig()
    rig.window = lambda b: {"ok": [False] * 64, "dev": [0] * 64, "b0": [0] * 64, "both": 0, "margin_q": 0}
    rc, raw, _ = run(tmp_path, rig)
    assert rc == 3 and "bad ops" in S.read_records(raw)[-1]["reason"]


def test_a_calibration_off_its_centre_fails(tmp_path):
    rig = Rig(unlocked=UNLOCK, shifts={first_boot("cal_0", 32768) + 1: 1.0})   # the fresh capture of blk_sel 0 moves by one count
    rc, raw, _ = run(tmp_path, rig, n_ops=L.N_OPS)
    cal = A.judge(A.final_records(raw), SEG)["calibration"]
    assert rc == 0 and cal["verdict"] == "FAIL" and cal["per_blk"]["0"]["verdict"] == "FAIL" and cal["per_blk"]["3"]["verdict"] == "PASS"


def test_a_missing_block_size_is_a_fail(good_run):
    raw, _ = good_run
    recs = [r for r in A.final_records(raw) if not (r["kind"] == "record" and r["check"] == "calibration" and r["blk_sel"] == 3)]
    out = A.judge(recs, SEG)["calibration"]
    assert out["verdict"] == "FAIL" and out["missing"] == [3]


@pytest.mark.parametrize("kw,ok", [({}, True), ({"cnt_step": 40000}, True), ({"cnt_step": 0}, False), ({"bias": 1.6}, False),
                                    ({"sysmon_dead": True}, False)])
def test_xadc_pairs(tmp_path, kw, ok):
    """cnt_step 40000 wraps the 16-bit counter on every other read: the record carries the register as read, the judge works modulo 2^16."""
    v, raw = tiny(tmp_path, **kw)
    assert (v["xadc_vs_sysmon"] == "PASS") is ok
    assert all(0 <= p[2] < 1 << 16 for p in records(raw, "xadc_vs_sysmon")[0]["rec"]["pairs"])


def test_sysmon_is_open_only_inside_the_xadc_block(good_run):
    _, rig = good_run
    assert rig.sysmon_open == 0


# ----------------------------------------------------------------------------- device result vs host error
def test_a_frozen_ring_is_a_stop_not_a_resumable_host_error(tmp_path):
    rc, raw, _ = run(tmp_path, Rig(frozen=True))
    assert rc == 3 and S.read_records(raw)[-1]["kind"] == "stop"
    rig = Rig()
    assert L.resume_segment(rig, raw, head=STAMP["git_sha"], blocks=L.plan(SEG, n_ops=SMALL)) == 3 and rig.boots == []


def test_a_refused_diag_is_a_stop_not_a_host_error(tmp_path):
    class NoDiag(Board):
        def diag(self, open_):
            raise AssertionError("DIAG ack REFUSED")

    rig = Rig()
    rig.boot = lambda v, h, k: (rig.boots.append(v), NoDiag(rig, v, h, k))[1]
    rc, raw, _ = run(tmp_path, rig)
    assert rc == 3 and "DIAG" in S.read_records(raw)[-1]["reason"]


def test_a_programming_tool_failure_is_a_host_error(tmp_path):
    rc, _, _ = run(tmp_path, Rig(fail={first_boot("cal_0") + 1: OSError("usb")}))
    assert rc == 4


def test_a_board_that_does_not_reach_trusted_is_a_stop(tmp_path):
    class Dead(Board):
        def ctl(self, typ, arg=b"", seq=None):
            out = super().ctl(typ, arg, seq)
            if typ == r3_ref.CTL_CALIB:
                self.state = "UNCAL"
            return out

    rig = Rig()
    rig.boot = lambda v, h, k: (rig.boots.append(v), Dead(rig, v, h, k))[1]
    rc, _, _ = run(tmp_path, rig)
    assert rc == 3


# ----------------------------------------------------------------------------- resume (the core semantics hold for B2 blocks)
def crash_at(tmp_path, boot_index):
    rc, raw, blocks = run(tmp_path, Rig(unlocked=UNLOCK, fail={boot_index: OSError("usb")}))
    assert rc == 4
    return raw, blocks


def test_cut_file_resumes_and_rebuilds_the_stale_nonce_from_the_raw(tmp_path):
    raw, blocks = crash_at(tmp_path, first_boot("prog_05") + 0)
    with open(raw, "ab") as f:
        f.write(b'{"kind": "rec')
    rig = Rig(seed=11)
    assert L.resume_segment(rig, raw, head=STAMP["git_sha"], blocks=blocks) == 0
    progs = {r["rec"]["programming"]: r["rec"] for r in records(raw, "programming")}
    assert sorted(progs) == list(range(24)) and rig.calibs[0][1] == progs[4]["pnonce"]     # prog_05's stale CALIB carries prog_04's nonce
    assert any(r["kind"] == "abandoned_partial" for r in S.read_records(raw))
    assert {c: v["verdict"] for c, v in A.judge(A.final_records(raw), SEG).items() if c != "calibration" and c != "fail_closed"} == {
        c: "PASS" for c in CHECKS - {"calibration", "fail_closed"}}


def test_changed_byte_and_second_resume_stop_without_programming(tmp_path):
    raw, blocks = crash_at(tmp_path, first_boot("prog_05"))
    data = bytearray(raw.read_bytes())
    data[20] ^= 1
    changed = tmp_path / "changed.jsonl"
    changed.write_bytes(bytes(data))
    changed.with_name(changed.name + ".sha256.jsonl").write_bytes(raw.with_name(raw.name + ".sha256.jsonl").read_bytes())
    rig = Rig()
    assert L.resume_segment(rig, changed, head=STAMP["git_sha"], blocks=blocks) == 3 and rig.boots == []
    assert L.resume_segment(Rig(fail={L.N_ENROL + 1: OSError("usb")}), raw, head=STAMP["git_sha"], blocks=blocks) == 4
    rig = Rig()
    assert L.resume_segment(rig, raw, head=STAMP["git_sha"], blocks=blocks) == 3 and rig.boots == []


# ----------------------------------------------------------------------------- record contract, smoke, analysis, pin
def test_b2_records_off_contract_are_refused():
    ctx = L.Ctx(None, None, False)
    prog = {"programming": 0, "bitstream_sha256": "a", "out_open_before_calib": 0, "pn_lock": 1, "stale_calib_refused": True,
            "fresh_calib_trusted": True, "pnonce": 5}
    for check, rec in (("programming", prog | {"pn_lock": True}), ("programming", prog | {"extra": 1}),
                       ("calibration", {"ops": [1, 2], "centre": 3}), ("calibration", {"ops": (1, 2), "centre": 3.0}),
                       ("fail_closed", {"rule": "x"}), ("xadc_vs_sysmon", {"pairs": "none"})):
        with pytest.raises(L.Stop):
            ctx.record(check, rec)


def test_smoke_b2_stops_resumes_is_labelled_and_never_judged(tmp_path):
    rigs = []

    def make(_work):
        rigs.append(Rig(unlocked=UNLOCK_SMOKE))
        return rigs[-1]

    assert L.smoke(make, tmp_path / "smoke", STAMP, "B2") == 0 and len(rigs) == 2
    (raw,) = (p for p in (tmp_path / "smoke").glob("*.jsonl") if not p.name.endswith(".sha256.jsonl"))
    recs = S.read_records(raw)
    assert all(r["label"] == L.SMOKE_LABEL for r in recs) and recs[0]["segment"] == "B2"
    assert {"stop"} & {r["kind"] for r in recs} == set() and any(r["kind"] == "resumed" for r in recs)
    assert len(records(raw, "programming")) == 2 and len(records(raw, "xadc_vs_sysmon")[0]["rec"]["pairs"]) == 4
    with pytest.raises(ValueError, match="never judged"):
        A.final_records(raw)


def smoke_unlock():
    n = L.N_ENROL + 1
    for bid, _, _ in L.plan("B2", n_prog=2, n_ops=128, n_pairs=4):
        if bid == "fc_unlocked":
            return {n + 1}
        n += PER.get(bid, 0 if bid == "enrol" else 1)


UNLOCK_SMOKE = smoke_unlock()


def test_smoke_b2_refuses_results(tmp_path):
    assert L.smoke(lambda _w: Rig(), L.REPO / "results" / "x", STAMP, "B2") == 2


def test_b3_to_b6_stay_refused(capsys):
    for seg in ("B3", "B4", "B5", "B6"):
        assert L.main(["start", seg]) == 2 and "not built" in capsys.readouterr().out
    with pytest.raises(ValueError, match="not built"):
        L.plan("B3")


def test_a_pin_must_name_the_segment():
    b1 = "| Segment | **B1 only** (ring lock) |"
    assert L.pin_covers(b1, "B1") and not L.pin_covers(b1, "B2")
    assert L.pin_covers("| Segment | B1 (pinned earlier), **B2** (calibration) |", "B2")
    assert not L.pin_covers("B2 is mentioned outside the Segment row", "B2")


def test_analysis_is_per_segment_and_writes_its_own_file(good_run, tmp_path, monkeypatch):
    raw, _ = good_run
    (tmp_path / "repo" / "vlsi" / "reports").mkdir(parents=True)
    (tmp_path / "repo" / "results" / "r3").mkdir(parents=True)
    repo = (tmp_path / "repo").resolve()
    mine = repo / "vlsi" / "reports" / raw.name
    for src in (raw, raw.with_name(raw.name + ".sha256.jsonl")):
        (repo / "vlsi" / "reports" / src.name).write_bytes(src.read_bytes())
    monkeypatch.setattr(L, "REPO", repo)
    assert A.main([str(mine)]) == 0
    (out,) = (repo / "results" / "r3").glob("*_l07_b2.json")
    import json
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["check"] == "r3_l07_B2" and set(res["checks"]) == CHECKS and res["run_git_sha"] == STAMP["git_sha"]


def test_a_b2_bitstream_other_than_the_registered_is_refused(good_run):
    raw, _ = good_run
    recs = [dict(r, bitstream_sha256="0" * 64) if r["kind"] == "record" and r["check"] == "calibration" else r
            for r in A.final_records(raw)]
    from vlsi.r3.host.reverify_l07 import ReverifyConfigError
    with pytest.raises(ReverifyConfigError):
        A.judge(recs, SEG)


# ----------------------------------------------------------------------------- shared probe, kept Vivado output
def test_the_probe_is_the_testbenchs_probe():
    p = r3_ref.probe_calib(7, 3)
    assert (p.median, p.mad, p.k1, p.w, p.n, p.q, p.se2_q, p.sr2_q, p.con_q, p.pnonce, p.blk_sel) == (
        0, 1 << 23, 255, 16, 4, 3, 256, 256, 0, 7, 3)
    assert "r3_ref.probe_calib(" in (L.REPO / "vlsi" / "r3" / "tb" / "test_l07_readout.py").read_text(encoding="utf-8")
    assert L.probe_calib is r3_ref.probe_calib


def test_a_failed_programming_keeps_vivados_whole_output(tmp_path, monkeypatch):
    bit = tmp_path / "x.bit"
    bit.write_bytes(b"0")
    long = "line\n" * 2000 + "^C\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, long, ""))
    pr = r3_hw.program(bit, keep_dir=tmp_path / "keep")
    assert not pr["ok"] and Path(pr["log"]).read_text(encoding="utf-8") == long and len(pr["tail"]) < len(long)

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired(a, 1, output=b"partial output\n")

    monkeypatch.setattr(subprocess, "run", timeout)
    pr = r3_hw.program(bit, keep_dir=tmp_path / "keep")
    assert not pr["ok"] and "partial output" in Path(pr["log"]).read_text(encoding="utf-8") and "TimeoutExpired" in pr["tail"]
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "PROGRAMMED\nHW_TARGET x\n", ""))
    ok = r3_hw.program(bit, keep_dir=tmp_path / "keep2")
    assert ok["ok"] and "log" not in ok and not (tmp_path / "keep2").exists()
