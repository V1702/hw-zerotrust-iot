"""proof.py: reuse an earlier green CI result only for byte-identical inputs (plan Task 4)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ci"))
import proof  # noqa: E402

H = "a" * 64


def art(name, expired=False, run_id=7):
    return {"name": name, "expired": expired, "workflow_run": {"id": run_id}}


def fake(*artifacts):
    return lambda repo, name: json.dumps({"artifacts": list(artifacts)})


def test_key_format():
    assert proof.key("formal", H) == f"proof-formal-{H}"


def test_hit_on_exact_live_artifact():
    r = proof.lookup("o/r", proof.key("formal", H), fake(art(proof.key("formal", H), run_id=42)))
    assert r == {"hit": True, "run_id": 42}


def test_miss_when_no_artifact():
    assert proof.lookup("o/r", proof.key("formal", H), fake())["hit"] is False


def test_miss_when_only_expired():
    assert proof.lookup("o/r", proof.key("formal", H), fake(art(proof.key("formal", H), expired=True)))["hit"] is False


def test_miss_for_other_hash_or_other_check():
    other = [art(proof.key("formal", "b" * 64)), art(proof.key("rtl", H))]
    assert proof.lookup("o/r", proof.key("formal", H), fake(*other))["hit"] is False


def test_api_failure_falls_back_to_real_run():
    def boom(repo, name):
        raise RuntimeError("HTTP 403")
    r = proof.lookup("o/r", proof.key("formal", H), boom)
    assert r["hit"] is False and "403" in r["error"]


def test_garbage_api_answer_falls_back_to_real_run():
    assert proof.lookup("o/r", "k", lambda repo, name: "<html>")["hit"] is False


def test_write_proof_roundtrip_and_refuses_failure(tmp_path):
    p = proof.write_proof("formal", H, run_id=9, status="success", outdir=tmp_path)
    d = json.loads(p.read_text())
    assert d["check"] == "formal" and d["inputs_hash"] == H and d["run_id"] == 9
    with pytest.raises(ValueError):
        proof.write_proof("formal", H, run_id=9, status="failure", outdir=tmp_path)


def test_summary_text_names_earlier_run_and_hash():
    t = proof.summary_text("formal", True, H, run_id=42)
    assert "reused" in t and "42" in t and H[:12] in t
    assert "ran the real check" in proof.summary_text("formal", False, H)


def test_cli_label_names_the_artifact_but_hashes_the_check(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(proof.inputs_hash, "inputs_hash", lambda check: H if check == "suite" else "bad")
    seen = {}
    monkeypatch.setattr(proof, "lookup", lambda repo, name: seen.setdefault("name", name) and {"hit": False})
    proof.main(["lookup", "suite", "--label", "suite-2"])
    assert seen["name"] == f"proof-suite-2-{H}"
    assert f"key=proof-suite-2-{H}" in capsys.readouterr().out
