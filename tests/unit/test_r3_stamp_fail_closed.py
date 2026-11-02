"""RC-R3-8: cm_check_c and regime_char stamp through D.head_sha(); a planted git failure raises before
any raw file exists. No board, no Vivado: the run is stubbed up to the stamp."""
from __future__ import annotations

import hashlib

import pytest

from vlsi.r3.host import cm_check_c as C
from vlsi.r3.host import cm_check_d as D
from vlsi.r3.host import hw_stages, regime_char as RC

REAL_GIT = D._git


class Reached(Exception):
    """The run got past its stamp to the first raw write."""


@pytest.fixture
def rig(tmp_path, monkeypatch):
    prod = tmp_path / "prod.bit"
    prod.write_bytes(b"bitstream")
    cal = tmp_path / "cal.json"
    cal.write_text('{"con_q": 1}')

    class FakeRun:
        def __init__(self, raw):
            self.raw, self.prod, self.board = tmp_path / "raw", prod, None

    made = []

    def recorder(path):
        made.append(path)
        raise Reached(path)

    monkeypatch.setattr(hw_stages, "Run", FakeRun)
    monkeypatch.setattr(hw_stages, "lookup_calibration", lambda *a, **k: cal)
    monkeypatch.setattr(C, "power_check", lambda *a: {"met": True})
    monkeypatch.setattr(C, "Recorder", recorder)
    cfg = {"procedure": {}, "ops": {}, "bitstream_sha256": hashlib.sha256(b"bitstream").hexdigest()}
    return cfg, made, tmp_path


def clean_tree(empty_head=False):
    """Status reads clean (the dev tree is not); rev-parse is real, or returns '' as under low memory."""
    def g(*a):
        if a[0] == "status":
            return ""
        return "" if empty_head else REAL_GIT(*a)
    return g


RUNS = [pytest.param(C.run, id="cm_check_c"), pytest.param(RC.run, id="regime_char")]


@pytest.mark.parametrize("run", RUNS)
def test_good_head_reaches_the_first_raw_write(rig, monkeypatch, run):
    cfg, made, _ = rig
    monkeypatch.setattr(D, "_git", clean_tree())
    with pytest.raises(Reached):                                            # control: stamp accepted
        run(cfg)
    assert len(made) == 1


@pytest.mark.parametrize("run", RUNS)
def test_empty_rev_parse_raises_and_writes_nothing(rig, monkeypatch, run):
    cfg, made, tmp = rig
    monkeypatch.setattr(D, "_git", clean_tree(empty_head=True))
    with pytest.raises(RuntimeError, match="40-hex"):
        run(cfg)
    assert made == [] and not any((tmp / "raw").glob("*.jsonl"))


@pytest.mark.parametrize("run", RUNS)
def test_dead_git_raises_and_writes_nothing(rig, monkeypatch, run):
    cfg, made, tmp = rig
    monkeypatch.setenv("GIT_DIR", str(tmp / "no_such_git_dir"))
    with pytest.raises(RuntimeError, match="failed"):
        run(cfg)
    assert made == [] and not any((tmp / "raw").glob("*.jsonl"))
