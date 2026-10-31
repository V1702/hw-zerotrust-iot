"""validate_stamps: a good batch passes; stale, unstamped and mixed-batch files fail."""
import json

from vlsi.r3.host import validate_stamps as V

HEAD = V._git("rev-parse", "HEAD")
OLD = V._git("rev-parse", "HEAD~1")
ROOT = V._git("rev-list", "--max-parents=0", "HEAD").splitlines()[0]


def put(p, **k):
    p.write_text(json.dumps(k))
    return p


def probs(*paths, **k):
    return [r["problems"] for r in V.check(list(paths), **k)]


def test_good_batch_passes(tmp_path):
    a = put(tmp_path / "a.json", git_sha=HEAD, batch_nonce="n1")
    b = tmp_path / "b.jsonl"
    b.write_text(json.dumps({"git_sha": HEAD, "batch_nonce": "n1"}) + "\n" + json.dumps({"batch_nonce": "n1", "x": 1}) + "\n")
    assert probs(a, b) == [[], []]
    assert V.main([str(a), str(b)]) == 0


def test_planted_stale_and_unstamped_fail(tmp_path):
    assert "!= HEAD" in probs(put(tmp_path / "s.json", git_sha=OLD, batch_nonce="n"))[0][0]
    assert "no git_sha" in probs(put(tmp_path / "u.json", batch_nonce="n"))[0]
    assert "no batch_nonce" in probs(put(tmp_path / "v.json", git_sha=HEAD))[0]
    assert V.main([str(tmp_path / "s.json")]) == 1


def test_mixed_batch_fails(tmp_path):
    a, b = put(tmp_path / "a.json", git_sha=HEAD, batch_nonce="n1"), put(tmp_path / "b.json", git_sha=HEAD, batch_nonce="n2")
    assert all(p for p in probs(a, b))
    j = tmp_path / "c.jsonl"
    j.write_text(json.dumps({"git_sha": HEAD, "batch_nonce": "n1"}) + "\n" + json.dumps({"batch_nonce": "n9"}) + "\n")
    assert "another batch" in probs(j)[0][0]


def test_data_commits_ok_still_rejects_code_changes(tmp_path):
    # the first commit is far behind HEAD: code changed since, so the relaxed mode must still fail it
    assert "stale" in probs(put(tmp_path / "s.json", git_sha=ROOT, batch_nonce="n"), data_commits_ok=True)[0][0]
    assert probs(put(tmp_path / "h.json", git_sha=HEAD, batch_nonce="n"), data_commits_ok=True) == [[]]
