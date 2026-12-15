"""L-07 harness, segment B1, against a fake board (no hardware; never evidence for any gate)."""
import hashlib
from pathlib import Path

import pytest

from vlsi.r3.host import l07_analyze as A
from vlsi.r3.host import l07_session as L
from vlsi.r3.host import r3_hw, r3_ref
from vlsi.r3.host import r3_session as S
from vlsi.r3.host.hw_stages import DEVICE_ID

REAL_EXPORT_SHA = L.export_sha
STAMP = {"git_sha": "0" * 40, "batch_nonce": "fake"}
COUNTS = [100_000 + 731 * i for i in range(16)]
TCL = (L.REPO / "vlsi" / "r3" / "constraints" / "r3_ro_loop.tcl").read_text(encoding="utf-8")


def export() -> bytes:
    """A routed export that matches the committed lock file exactly (ring 16 = u_ref)."""
    from vlsi.r3.host.reverify_l07 import rings_from_lock_tcl
    lines = ["ring|net|loc|bel|pins|loads|route"]
    for name, ring in rings_from_lock_tcl(TCL).items():
        i = "16" if name == "u_ref" else name
        routes = dict(r.split(":", 1) for r in ring["routes"])
        for lut in ring["luts"]:
            j, site = lut.split(":", 1)
            loc, bel = site.split("/", 1)
            pins = " ".join(p.split(":", 1)[1] for p in ring["pins"] if p.split(":", 1)[0] == j)
            lines.append(f"{i}|{j}|{loc}|{bel}|{pins}|x|{routes.get(j, 'r')}")
    return "\n".join(lines).encode()


@pytest.fixture(autouse=True)
def fake_export_is_the_build(monkeypatch):
    monkeypatch.setattr(L, "export_sha", lambda: hashlib.sha256(export()).hexdigest())


class Board:
    def __init__(self, rig, variant, helper, keys):
        self.rig, self.variant, self.helper, self.keys = rig, variant, helper, keys

    def puf_counts(self):
        assert self.variant == "enrol"
        return list(COUNTS)

    def rd(self, a):
        if a == r3_hw.R_KEY_IS_ZERO:
            return 0
        hb = r3_ref.helper_bytes(self.helper)
        return int.from_bytes(hb[:4] if a == r3_hw.R_HELPER_HI else hb[4:], "big")

    def ctl(self, typ, arg):
        want = r3_ref.derive(r3_ref.puf_response(COUNTS, self.helper), DEVICE_ID)["r3_ctl"]
        return {"ack_mac_ok": self.keys["r3_ctl"] == want}


class Rig:
    def __init__(self, fail=None, serial="210292B578F2A"):
        self.boots, self.fail, self._serial, self.cyc = [], dict(fail or {}), serial, 1000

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

    def cycles(self):
        return self.cyc

    def close(self):
        pass


def run(tmp_path, rig, **kw):
    raw = tmp_path / "raw.jsonl"
    return L.start_segment(rig, raw, "B1", STAMP, **kw), raw


def verdicts(raw):
    return {c: v["verdict"] for c, v in A.judge(A.final_records(raw)).items()}


ALL_PASS = {"ring_lock": "PASS", "puf_enrol": "PASS", "puf_reliability": "PASS"}
FIRST_PROD_BOOT = L.N_ENROL + 2                                 # 10 enrol boots, 1 verify boot, then prod


def test_every_record_is_accepted_by_its_judge(tmp_path):
    rc, raw = run(tmp_path, Rig(), stat=tmp_path / "L07_STATUS.md")
    assert rc == 0 and verdicts(raw) == ALL_PASS
    assert "segment complete" in (tmp_path / "L07_STATUS.md").read_text()
    assert not any("response" in line or "r3_ctl" in line for line in raw.read_text().splitlines())


def crash_after(tmp_path, boot_index):
    """A host error at the given boot (1-based), as a dead programming tool would raise."""
    rc, raw = run(tmp_path, Rig(fail={boot_index: OSError("usb")}))
    assert rc == 4
    return raw


def test_cut_file_resumes_and_keeps_the_partial_block(tmp_path):
    raw = crash_after(tmp_path, FIRST_PROD_BOOT + 3)
    with open(raw, "ab") as f:
        f.write(b'{"kind": "rec')                              # a torn write after the last checkpoint
    rig = Rig()
    assert L.resume_segment(rig, raw, head=STAMP["git_sha"]) == 0
    assert verdicts(raw) == ALL_PASS
    recs = S.read_records(raw)
    assert any(r["kind"] == "abandoned_partial" for r in recs) and any(r["kind"] == "torn_line" for r in recs)
    assert rig.boots.count("enrol") == L.N_ENROL               # keys re-read once, under the stored helper


def test_changed_byte_stops_and_programs_nothing(tmp_path):
    raw = crash_after(tmp_path, FIRST_PROD_BOOT + 3)
    data = bytearray(raw.read_bytes())
    data[20] ^= 1
    raw.write_bytes(bytes(data))
    rig = Rig()
    assert L.resume_segment(rig, raw, head=STAMP["git_sha"]) == 3 and rig.boots == []


def test_second_resume_of_a_block_stops(tmp_path):
    raw = crash_after(tmp_path, FIRST_PROD_BOOT + 3)
    assert L.resume_segment(Rig(fail={L.N_ENROL + 1: OSError("usb")}), raw, head=STAMP["git_sha"]) == 4
    rig = Rig()
    assert L.resume_segment(rig, raw, head=STAMP["git_sha"]) == 3 and rig.boots == []


def test_wrong_checkout_or_board_on_resume_refuses_without_burning_the_segment(tmp_path):
    raw = crash_after(tmp_path, FIRST_PROD_BOOT + 3)
    before = raw.read_bytes()
    for rig, head in ((Rig(), "1" * 40), (Rig(serial="X"), STAMP["git_sha"])):
        assert L.resume_segment(rig, raw, head=head) == 2 and rig.boots == [] and raw.read_bytes() == before
    assert L.resume_segment(Rig(), raw, head=STAMP["git_sha"]) == 0 and verdicts(raw) == ALL_PASS


def test_a_changed_response_on_resume_stops(tmp_path, monkeypatch):
    raw = crash_after(tmp_path, FIRST_PROD_BOOT + 3)
    real = L.keys_from
    monkeypatch.setattr(L, "keys_from", lambda c, h: (real(c, h)[0], "other"))
    assert L.resume_segment(Rig(), raw, head=STAMP["git_sha"]) == 3
    assert "commitment" in S.read_records(raw)[-1]["reason"]


def test_an_export_that_is_not_the_build_refuses_before_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "export_sha", REAL_EXPORT_SHA)
    assert len(L.export_sha()) == 64
    rc, raw = run(tmp_path, Rig())
    assert rc == 2 and not raw.exists()


@pytest.mark.parametrize("cycles,rc", [(2000, 0), (10, 3)])
def test_counter_behind_the_checkpoint_stops_without_programming(tmp_path, cycles, rc):
    state = {"die": True}

    def read(ctx):
        if state.pop("die", False):
            raise OSError("host died")

    blocks = [("prog", lambda c: c.rig.boot("prod", None, None), False), ("read", read, True)]
    raw = tmp_path / "raw.jsonl"
    assert L.start_segment(Rig(), raw, "B1", STAMP, blocks=blocks) == 4
    rig = Rig()
    rig.cyc = cycles
    assert L.resume_segment(rig, raw, head=STAMP["git_sha"], blocks=blocks) == rc and rig.boots == []


def test_a_device_timeout_is_final(tmp_path):
    rc, raw = run(tmp_path, Rig(fail={FIRST_PROD_BOOT + 2: TimeoutError("state BOOT")}))
    assert rc == 3 and verdicts(raw)["puf_reliability"] == "FAIL"
    rig = Rig()
    assert L.resume_segment(rig, raw, head=STAMP["git_sha"]) == 3 and rig.boots == []


def test_wrong_board_or_bitstream_writes_nothing(tmp_path):
    rc, raw = run(tmp_path, Rig(serial="X"))
    assert rc == 2 and not raw.exists()
    rig = Rig()
    rig.sha = lambda v: hashlib.sha256(b"other").hexdigest()
    rc, raw = run(tmp_path, rig)
    assert rc == 2 and not raw.exists()


def test_a_record_off_contract_is_refused():
    ctx = L.Ctx(None, None, False)
    with pytest.raises(L.Stop):
        ctx.record("puf_reliability", {"boot": 0, "bitstream_sha256": "a", "key_is_zero": False, "ack_mac_ok": True})


def test_smoke_stops_resumes_is_labelled_and_never_judged(tmp_path):
    rigs = []

    def make(_work):
        rigs.append(Rig())
        return rigs[-1]

    assert L.smoke(make, tmp_path / "smoke", STAMP) == 0 and len(rigs) == 2
    (raw,) = (p for p in (tmp_path / "smoke").glob("*.jsonl") if not p.name.endswith(".sha256.jsonl"))
    assert all(r["label"] == L.SMOKE_LABEL for r in S.read_records(raw))
    with pytest.raises(ValueError, match="never judged"):
        A.final_records(raw)
    src = Path(L.__file__).read_text(encoding="utf-8")
    assert "judge_" not in src and "import l07_analyze" not in src        # acquisition never calls a judge


def test_smoke_refuses_results(tmp_path):
    assert L.smoke(lambda _w: Rig(), L.REPO / "results" / "x", STAMP) == 2


def test_unbuilt_segments_and_missing_pin_are_refused(capsys, monkeypatch):
    assert L.main(["start", "B3"]) == 2 and "not built" in capsys.readouterr().out
    monkeypatch.setattr(L, "PIN_DOC", "docs/no_such_pin.md")      # independent of whether the repo holds the real pin
    assert L.main(["start", "B1"]) == 2 and "harness pin" in capsys.readouterr().out
