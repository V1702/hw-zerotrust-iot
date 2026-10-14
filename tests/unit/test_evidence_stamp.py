"""R2 follow-ups Round 4: the evidence stamp + validator (deployment/r2/evidence.py).

The c0c81a8 batch stored a crash stage with git_sha "unknown" and other stages with
no SHA, and the check that called it clean read only the top-level summary. These
pin the replacement: every JSON is stamped, and the validator fails the batch on any
file without this run's SHA and nonce -- shown failing on a planted stale file.
"""
from __future__ import annotations

import json
import os
import time

from deployment.r2 import evidence as E

HEAD = "c0ffee" + "0" * 34
OTHER = "8a8ae00" + "0" * 33
NONCE = "n1"


def _w(p, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d))


def test_stamp_then_validate_passes(tmp_path):
    _w(tmp_path / "a.json", {"git_sha": HEAD[:7], "x": 1})
    _w(tmp_path / "sub" / "b.json", {"no_sha": True})
    assert E.stamp(tmp_path, time.time() - 60, NONCE, full=HEAD, is_clean=True) == []
    r = E.validate(tmp_path, NONCE, full=HEAD)
    assert r["pass"] and r["files_checked"] == 2
    assert json.loads((tmp_path / "sub" / "b.json").read_text())["evidence"] == {
        "git_sha": HEAD, "clean": True, "batch_nonce": NONCE}


def test_planted_stale_json_fails_the_validator(tmp_path):
    _w(tmp_path / "a.json", {"x": 1})
    assert E.stamp(tmp_path, time.time() - 60, NONCE, full=HEAD, is_clean=True) == []
    _w(tmp_path / "stale.json", {"git_sha": OTHER[:7],
                                 "evidence": {"git_sha": OTHER, "clean": True, "batch_nonce": "old"}})
    r = E.validate(tmp_path, NONCE, full=HEAD)
    assert not r["pass"] and [b["file"] for b in r["bad"]] == ["stale.json"]


def test_unstamped_or_other_nonce_fails(tmp_path):
    _w(tmp_path / "a.json", {"x": 1})
    assert not E.validate(tmp_path, NONCE, full=HEAD)["pass"]
    E.stamp(tmp_path, time.time() - 60, "other-run", full=HEAD, is_clean=True)
    assert not E.validate(tmp_path, NONCE, full=HEAD)["pass"]


def test_stamp_refuses_unknown_sha_old_file_and_dirty_tree(tmp_path):
    _w(tmp_path / "u.json", {"git_sha": "unknown"})
    assert E.stamp(tmp_path, time.time() - 60, NONCE, full=HEAD, is_clean=True)
    (tmp_path / "u.json").unlink()
    _w(tmp_path / "old.json", {"x": 1})
    t = time.time() - 3600
    os.utime(tmp_path / "old.json", (t, t))
    assert E.stamp(tmp_path, time.time() - 60, NONCE, full=HEAD, is_clean=True)
    assert E.stamp(tmp_path, 0, NONCE, full=HEAD, is_clean=False)


def test_empty_dir_is_not_a_pass(tmp_path):
    assert not E.validate(tmp_path, NONCE, full=HEAD)["pass"]
