"""validate_stamps: a good batch passes; stale, unstamped and mixed-batch files fail."""
import json
import os
import subprocess

import pytest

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


# --------------------------------------------------------------------------- RC-R3-5
def raw(p, who="smoke", sha=HEAD, nonce="n"):
    start = {"kind": "start", "git_sha": sha, "batch_nonce": nonce} | ({"smoke": True, "leg": "2"} if who == "smoke" else {"smoke": False, "leg": who[-1]})
    p.write_text(json.dumps(start) + "\n" + json.dumps({"kind": "x"}) + "\n", newline="\n")
    return p


def test_manifest_clean_passes_and_a_raw_is_recorded_once(tmp_path):
    m, a = tmp_path / "m.jsonl", raw(tmp_path / "a.jsonl")
    r = V.append_manifest(a, "PASS", m)
    assert r["git_sha"] == HEAD and r["batch_nonce"] == "n" and r["sha256"] == V.sha256_of(a) and r["name"] == "smoke"
    assert V.append_manifest(a, "PASS", m) == r and len(V.manifest_rows(m)) == 1
    assert V.check_manifest(m) == []


def test_a_later_analysis_cannot_record_another_verdict(tmp_path):
    m, a = tmp_path / "m.jsonl", raw(tmp_path / "a.jsonl")
    V.append_manifest(a, "PASS", m)
    with pytest.raises(ValueError):
        V.append_manifest(a, "FAIL", m)
    assert len(V.manifest_rows(m)) == 1


def test_c_planted_hash_mismatch_fails_and_its_restore_passes(tmp_path):
    m, a = tmp_path / "m.jsonl", raw(tmp_path / "a.jsonl")
    V.append_manifest(a, "PASS", m)
    good = a.read_bytes()
    a.write_bytes(good + b'{"kind": "extra"}\n')
    assert "sha256" in V.check_manifest(m)[0]
    with pytest.raises(ValueError):
        V.append_manifest(a, "PASS", m)                 # nor can it be re-recorded
    a.write_bytes(good)
    assert V.check_manifest(m) == []


def test_c_planted_missing_raw_fails_and_its_restore_passes(tmp_path):
    m, a = tmp_path / "m.jsonl", raw(tmp_path / "a.jsonl")
    V.append_manifest(a, "PASS", m)
    good = a.read_bytes()
    a.unlink()
    assert "raw file missing" in V.check_manifest(m)[0]
    a.write_bytes(good)
    assert V.check_manifest(m) == []


def test_a_raw_on_disk_without_a_row_fails(tmp_path):
    m = tmp_path / "m.jsonl"
    V.append_manifest(raw(tmp_path / "a.jsonl"), "PASS", m)
    assert V.check_manifest(m) == []
    q = raw(tmp_path / "r3_drift_leg1_x.jsonl", "leg1")   # a crashed leg, never analysed
    assert "not in the manifest" in V.check_manifest(m)[0]
    q.unlink()
    assert V.check_manifest(m) == []


def test_unstamped_raw_is_refused_and_an_empty_manifest_fails(tmp_path):
    u = tmp_path / "u.jsonl"
    u.write_text(json.dumps({"kind": "start"}) + "\n")
    with pytest.raises(ValueError):
        V.append_manifest(u, "PASS", tmp_path / "m.jsonl")
    assert "empty or missing" in V.check_manifest(tmp_path / "m.jsonl")[0]


def test_a_second_nonce_or_a_code_commit_across_the_acquisition_fails(tmp_path):
    m = tmp_path / "m.jsonl"
    V.append_manifest(raw(tmp_path / "a.jsonl"), "PASS", m)
    V.append_manifest(raw(tmp_path / "b.jsonl", "leg1"), "PASS", m)
    assert V.check_manifest(m) == []
    n = tmp_path / "n.jsonl"
    V.append_manifest(raw(tmp_path / "a.jsonl"), "PASS", n)
    V.append_manifest(raw(tmp_path / "c.jsonl", "leg1", nonce="other"), "PASS", n)
    assert any("batch_nonce" in w for w in V.check_manifest(n))
    c = tmp_path / "c2.jsonl"
    V.append_manifest(raw(tmp_path / "d.jsonl", sha=ROOT), "PASS", c)
    V.append_manifest(raw(tmp_path / "e.jsonl", "leg1"), "PASS", c)
    assert any("non-data paths" in w for w in V.check_manifest(c))


def test_a_git_failure_is_a_problem_not_a_pass(tmp_path):
    m = tmp_path / "m.jsonl"
    V.append_manifest(raw(tmp_path / "a.jsonl", sha="0" * 40), "PASS", m)
    V.append_manifest(raw(tmp_path / "b.jsonl", "leg1"), "PASS", m)
    assert any("git diff failed" in w for w in V.check_manifest(m))


def test_sequence_order_stop_and_completeness():
    def rows(*x):
        return [{"file": n, "name": n, "verdict": v} for n, v in x]
    good = rows(("smoke", "PASS"), ("leg1", "PASS"), ("leg2", "PASS"))
    assert V.sequence_problems(good, True) == [] and V.sequence_problems(good[:2], False) == []
    assert "incomplete" in V.sequence_problems(good[:2], True)[0]
    assert V.sequence_problems(rows(("smoke", "PASS"), ("leg1", "INCONCLUSIVE")), True) == []       # a STOP is complete
    assert "stops the run" in V.sequence_problems(rows(("smoke", "FAIL"), ("leg1", "PASS")), False)[0]
    assert "order" in V.sequence_problems(rows(("leg1", "PASS"), ("smoke", "PASS")), False)[0]


def test_a_rewritten_manifest_history_fails():
    assert V.append_only_problems(["a\n", "a\nb\n", "a\nb\nc\n"]) == []
    assert V.append_only_problems(["a\nb\n", "a\nX\nc\n"])
    assert V.append_only_problems(["a\nb\n", "b\n"])


def _close(tmp_path, **over):
    m, rows = tmp_path / "m.jsonl", []
    for f, who in (("s", "smoke"), ("l1", "leg1"), ("l2", "leg2")):
        rows.append(V.append_manifest(raw(tmp_path / f"{f}.jsonl", who), "PASS", m))
    done = [{"file": r["file"], "sha256": r["sha256"], "verdict_closing": "PASS"} for r in rows]
    done[-1] |= over
    return put(tmp_path / "v.json", git_sha=HEAD, batch_nonce="c", manifest_sha256=V.sha256_of(m), raw=done), m


def test_b_good_close_passes_and_each_planted_fault_fails(tmp_path):
    v, m = _close(tmp_path)
    assert V.check_close(v, m) == []
    d = json.loads(v.read_text())
    for key, val, want in (("git_sha", OLD, "!= HEAD"), ("manifest_sha256", "0", "this manifest"), ("raw", [], "not re-analysed")):
        assert any(want in w for w in V.check_close(put(tmp_path / "x.json", **(d | {key: val})), m)), key
    extra = d["raw"] + [{"file": "other", "sha256": "0", "verdict_closing": "PASS"}]
    assert any("not in the manifest" in w for w in V.check_close(put(tmp_path / "x.json", **(d | {"raw": extra})), m))


@pytest.mark.parametrize("over,want", [({"sha256": "0"}, "other bytes"), ({"verdict_closing": "FAIL"}, "at close")])
def test_b_other_bytes_or_another_verdict_at_close_fail(tmp_path, over, want):
    v, m = _close(tmp_path, **over)
    assert any(want in w for w in V.check_close(v, m))


def test_cli_manifest_and_close(tmp_path, monkeypatch):
    v, m = _close(tmp_path)
    monkeypatch.setattr(V, "MANIFEST", m)
    assert V.main(["--manifest"]) == 0 and V.main(["--close", str(v)]) == 0
    (tmp_path / "s.jsonl").unlink()
    assert V.main(["--manifest"]) == 1 and V.main(["--close", str(v)]) == 1


def _git(*a, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *a], cwd=cwd, check=True, capture_output=True)


def test_in_a_real_repo_the_history_and_commit_checks_bite(tmp_path, monkeypatch):
    """The in-repo branch, on a throwaway repository: control first, then each planted fault."""
    repo = tmp_path.resolve()
    monkeypatch.setattr(V, "REPO", repo)
    _git("init", "-q", cwd=repo)
    _git("config", "core.autocrlf", "false", cwd=repo)
    rep = repo / "vlsi" / "reports"
    rep.mkdir(parents=True)
    (repo / "results").mkdir()
    m = repo / "results" / "m.jsonl"
    (repo / "seed").write_text("x")
    _git("add", "seed", cwd=repo)
    _git("commit", "-qm", "seed", cwd=repo)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    V.append_manifest(raw(rep / "r3_drift_smoke_a.jsonl", sha=sha), "PASS", m)
    assert V.uncommitted([m, rep / "r3_drift_smoke_a.jsonl"]) == ["results/m.jsonl", "vlsi/reports/r3_drift_smoke_a.jsonl"]
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "one", cwd=repo)
    assert V.uncommitted([m, rep / "r3_drift_smoke_a.jsonl"]) == []
    V.append_manifest(raw(rep / "r3_drift_leg1_a.jsonl", "leg1", sha=sha), "PASS", m)
    assert V.check_manifest(m) == []                    # appended, uncommitted: still append-only
    v = put(repo / "v.json", git_sha=sha, batch_nonce="c", manifest_sha256=V.sha256_of(m), raw=[])
    assert any("not committed" in w for w in V.check_close(v, m))
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "two", cwd=repo)
    assert V.check_manifest(m) == []
    good = m.read_text()
    m.write_text(good.splitlines()[1] + "\n", newline="\n")          # planted: the first row removed
    assert any("rewritten" in w for w in V.check_manifest(m))
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "rewrite", cwd=repo)
    assert any("rewritten" in w for w in V.check_manifest(m))           # committing it does not launder it


# --------------------------------------------------------------------------- RC-R3-8 void list
def test_a_void_listed_file_fails_wherever_it_is(tmp_path):
    good = put(tmp_path / "a.json", git_sha=HEAD, batch_nonce="n1")
    log = tmp_path / "void_log.jsonl"
    with pytest.raises(FileNotFoundError):                                      # a missing log fails closed
        probs(good, void_log=log)
    log.write_text("")
    assert probs(good, void_log=log) == [[]]                                    # control: not listed, passes
    log.write_text(json.dumps({"sha256": V.sha256_of(good), "cause": "planted"}) + "\n")
    assert "void: planted" in probs(good, void_log=log)[0]
    copy = tmp_path / "elsewhere.json"
    copy.write_bytes(good.read_bytes())
    assert "void: planted" in probs(copy, void_log=log)[0]


def test_the_real_void_file_fails():
    rows = [json.loads(x) for x in V.VOID_LOG.read_text(encoding="utf-8").splitlines() if x.strip()]
    for r in rows:
        p = V.REPO / r["file"]
        assert V.sha256_of(p) == r["sha256"]
        assert V.main([str(p)]) == 1 and any("void:" in w for w in probs(p)[0])


def test_a_malformed_head_fails_closed(monkeypatch, tmp_path):
    good = put(tmp_path / "a.json", git_sha=HEAD, batch_nonce="n1")
    monkeypatch.setattr(V, "_git", lambda *a: "")
    with pytest.raises(RuntimeError, match="40-hex"):
        V.check([good])


# --------------------------------------------------------------------------- RC-R3-10 data and prose after a stamp
def _stamped_repo(tmp_path, monkeypatch):
    """A throwaway repo: one code commit (the stamp), then the caller's later commits."""
    repo = (tmp_path / "r").resolve()
    repo.mkdir(parents=True)
    monkeypatch.setattr(V, "REPO", repo)
    _git("init", "-q", cwd=repo)
    for d in ("results", "docs/sub", "vlsi/r3/host", "vlsi/r3/rtl", "vlsi/r3/constraints", "tests"):
        (repo / d).mkdir(parents=True)
    (repo / "vlsi/r3/host/a.py").write_text("x = 1\n")
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "code", cwd=repo)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    res = put(repo / "results" / "r.json", git_sha=sha, batch_nonce="n")
    (tmp_path / "void.jsonl").write_text("")
    return repo, res, tmp_path / "void.jsonl"


def _commit(repo, rel_path, text="y\n"):
    (repo / rel_path).write_text(text)
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", rel_path, cwd=repo)


def test_rc_r3_10_a_docs_after_the_stamp_pass_relaxed(tmp_path, monkeypatch):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    for p in ("results/r.json", "docs/note.md", "docs/sub/deep.md", "current_state.md"):
        _commit(repo, p, (repo / p).read_text() + "\n" if (repo / p).exists() else "y\n")
    assert probs(res, data_commits_ok=True, void_log=void) == [[]]


@pytest.mark.parametrize("path", ["vlsi/r3/host/a.py", "vlsi/r3/rtl/x.sv", "vlsi/r3/constraints/c.xdc", "tests/test_x.py",
                                  "docs/script.py", "docs/data.json", "README.md", "config.json"])
def test_rc_r3_10_b_code_after_the_stamp_fails_and_fails_open_with_the_guard_off(tmp_path, monkeypatch, path):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    _commit(repo, "docs/note.md")
    _commit(repo, path)
    assert "stale" in probs(res, data_commits_ok=True, void_log=void)[0][0]
    monkeypatch.setattr(V, "after_stamp_ok", lambda p: True)                # mutation: the path guard off
    assert probs(res, data_commits_ok=True, void_log=void) == [[]]


def test_rc_r3_10_c_planted_stale_sha_fails_and_fails_open_with_the_guard_off(tmp_path, monkeypatch):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    old = json.loads(res.read_text())["git_sha"]
    _commit(repo, "vlsi/r3/host/a.py", "x = 2\n")                         # the code the planted stamp claims
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    _commit(repo, "docs/note.md")
    good = put(repo / "results" / "g.json", git_sha=sha, batch_nonce="n")
    assert probs(good, data_commits_ok=True, void_log=void) == [[]]         # control
    planted = put(repo / "results" / "p.json", git_sha=old, batch_nonce="n")
    assert "stale" in probs(planted, data_commits_ok=True, void_log=void)[0][0]
    monkeypatch.setattr(V, "after_stamp_ok", lambda p: True)
    assert probs(planted, data_commits_ok=True, void_log=void) == [[]]


def test_rc_r3_10_d_strict_fails_on_any_later_commit(tmp_path, monkeypatch):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    assert probs(res, void_log=void) == [[]]                                # control: the stamp's own commit
    _commit(repo, "docs/note.md")
    assert "!= HEAD" in probs(res, void_log=void)[0][0]
    assert probs(res, data_commits_ok=True, void_log=void) == [[]]          # guard off (relaxed mode): docs pass


def test_rc_r3_10_rename_or_delete_outside_the_allowlist_fails(tmp_path, monkeypatch):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    _git("mv", "vlsi/r3/host/a.py", "docs/a.md", cwd=repo)                 # code leaves the tree as prose
    _git("commit", "-qm", "rename", cwd=repo)
    assert "stale" in probs(res, data_commits_ok=True, void_log=void)[0][0]
    real = V._git
    monkeypatch.setattr(V, "_git", lambda *a: real(*[x for x in a if x != "--no-renames"]))   # mutation: renames detected
    assert probs(res, data_commits_ok=True, void_log=void) == [[]]
    monkeypatch.setattr(V, "_git", real)
    repo2, res2, void2 = _stamped_repo(tmp_path / "d", monkeypatch)
    _git("rm", "-q", "vlsi/r3/host/a.py", cwd=repo2)
    _git("commit", "-qm", "delete", cwd=repo2)
    assert "stale" in probs(res2, data_commits_ok=True, void_log=void2)[0][0]


def test_rc_r3_10_stamp_sha_must_be_a_hex_ancestor(tmp_path, monkeypatch):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    _commit(repo, "docs/note.md")
    for bad in ("HEAD~1", "--output=x", "abc"):
        assert "not a 40-hex" in probs(put(repo / "results" / "b.json", git_sha=bad, batch_nonce="n"), data_commits_ok=True, void_log=void)[0][0]
    _git("checkout", "-qb", "side", "HEAD~1", cwd=repo)                    # a sibling commit, docs-only apart from HEAD
    _commit(repo, "docs/side.md")
    side = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    _git("checkout", "-q", "-", cwd=repo)
    assert "not an ancestor" in probs(put(repo / "results" / "s.json", git_sha=side, batch_nonce="n"), data_commits_ok=True, void_log=void)[0][0]
    assert "rc 128" in probs(put(repo / "results" / "u.json", git_sha="0" * 40, batch_nonce="n"), data_commits_ok=True, void_log=void)[0][0]


# --------------------------------------------------------------------------- RC-R3-10-note-1
@pytest.mark.parametrize("path", ["results/r3/x.py", "results/x.tcl", "vlsi/reports/x.sv", "results/r3/run.sh",
                                  "vlsi/reports/a/run.ps1", "results/noext"])
def test_note1_non_data_extension_under_a_data_path_fails_and_fails_open_with_the_guard_off(tmp_path, monkeypatch, path):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    _commit(repo, path)
    assert "stale" in probs(res, data_commits_ok=True, void_log=void)[0][0]
    monkeypatch.setattr(V, "DATA_EXT", ("",))                              # mutation: any extension is data
    assert probs(res, data_commits_ok=True, void_log=void) == [[]]


@pytest.mark.parametrize("path", ["results/a.json", "results/r3/b.jsonl", "results/c.csv", "results/d.bin", "results/e.npz",
                                  "vlsi/reports/f.png", "vlsi/reports/g.svg", "vlsi/reports/h.txt", "vlsi/reports/i.log",
                                  "vlsi/reports/j.RPT"])
def test_note1_data_extensions_under_a_data_path_pass(tmp_path, monkeypatch, path):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    _commit(repo, path)
    assert probs(res, data_commits_ok=True, void_log=void) == [[]]


def _plant_index(repo, mode, path, text=b"target.json"):
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repo, input=text, capture_output=True).stdout.decode().strip()
    _git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}", cwd=repo)
    _git("commit", "-qm", f"{mode} {path}", cwd=repo)


@pytest.mark.parametrize("how", ["symlink", "chmod", "symlink_over_file"])
def test_note1_symlink_or_mode_change_fails_and_fails_open_with_the_guard_off(tmp_path, monkeypatch, how):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    if how == "symlink":
        _plant_index(repo, "120000", "results/link.json")                  # a data-named symlink (no filesystem symlink needed)
    elif how == "chmod":
        _commit(repo, "results/run.txt")
        _git("update-index", "--chmod=+x", "results/run.txt", cwd=repo)
        _git("commit", "-qm", "chmod", cwd=repo)
    else:
        _commit(repo, "results/x.json")
        _plant_index(repo, "120000", "results/x.json")
    p = probs(res, data_commits_ok=True, void_log=void)[0]
    assert any("symlink/mode" in w for w in p), p
    monkeypatch.setattr(V, "mode_ok", lambda o, n: True)                   # mutation: modes not checked
    assert probs(res, data_commits_ok=True, void_log=void) == [[]]


def test_note1_plain_add_modify_delete_of_data_pass_the_mode_check(tmp_path, monkeypatch):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    _commit(repo, "results/a.json")
    _commit(repo, "results/a.json", "z\n")
    _git("rm", "-q", "results/a.json", cwd=repo)
    _git("commit", "-qm", "rm", cwd=repo)
    assert [(o, n) for o, n, _ in V.changed_since(json.loads(res.read_text())["git_sha"])] == [("000000", "100644")]
    assert probs(res, data_commits_ok=True, void_log=void) == [[]]


@pytest.mark.parametrize("path,ok", [(":x.py", False), ("results/:x.py", False), ("results/:x.json", True),
                                     ("results/a b.py", False), ("results/a\tb.json", True), ("results/x.json.py", False),
                                     ("results/x.py.json", True), ("results/n\nl.py", False)])
def test_note2_odd_paths_parse_and_judge_correctly(tmp_path, monkeypatch, path, ok):
    repo, res, void = _stamped_repo(tmp_path, monkeypatch)
    _git("config", "core.protectNTFS", "false", cwd=repo)                 # throwaway repo only: allow ':' / tab / newline paths
    _commit(repo, "results/plain.json")                                   # a record before and after the odd one
    _plant_index(repo, "100644", path, b"y\n")                            # index-only: ':' and newlines are not valid on NTFS
    _plant_index(repo, "100644", "results/plain2.json", b"y\n")       # not _commit: add -A would drop the index-only path
    paths = [p for _, _, p in V.changed_since(json.loads(res.read_text())["git_sha"])]
    assert sorted(paths) == sorted([path, "results/plain.json", "results/plain2.json", "results/r.json"]), paths
    assert (probs(res, data_commits_ok=True, void_log=void) == [[]]) is ok


# --------------------------------------------------------------------------- RC-R3-13 retired results (C-32)
def _sha(repo):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()


def _superseded_repo(tmp_path, monkeypatch):
    """Stamp r.json at code commit 1, then a code commit 2 makes it stale; n.json is stamped at 2."""
    repo, old, void = _stamped_repo(tmp_path, monkeypatch)
    old_sha = json.loads(old.read_text())["git_sha"]
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "data 1", cwd=repo)
    _commit(repo, "vlsi/r3/host/a.py", "x = 2\n")
    new = put(repo / "results" / "n.json", git_sha=_sha(repo), batch_nonce="m")
    (repo / "results" / "retired").mkdir()
    rec = repo / "results" / "retired" / "r.json"
    return repo, old, new, rec, void, old_sha


def _record(rec, old, **over):
    body = {"kind": "superseded", "file": "results/r.json", "sha256": V.sha256_of(old),
            "superseded_by": "results/n.json", "reason": "stale after a later code commit"}
    rec.write_text(json.dumps({**body, **over}))


def test_rc_r3_13_a_stale_stamp_fails_without_a_record_and_passes_with_one(tmp_path, monkeypatch):
    repo, old, new, rec, void, _ = _superseded_repo(tmp_path, monkeypatch)
    for strict in (False, True):
        assert any("stale" in w or "!= HEAD" in w for w in probs(old, data_commits_ok=not strict, void_log=void)[0])
    _record(rec, old)
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "data 2", cwd=repo)
    res = V.check([old], data_commits_ok=True, void_log=void)                  # one batch per git_sha, as CI groups them
    assert res[0]["problems"] == [] and res[0]["superseded_by"] == "results/n.json"
    assert probs(new, data_commits_ok=True, void_log=void) == [[]]
    assert probs(old, void_log=void) == [[]]                    # strict: the age is excused, nothing else


@pytest.mark.parametrize("over, guard, want", [
    ({"sha256": "0" * 64}, "hash", "sha256"),                                   # the file is not the recorded one
    ({"superseded_by": "results/missing.json"}, "exists", "missing"),           # no replacement
    ({"superseded_by": "results/r.json"}, "newer", "not stamped on a later"),   # replacement no newer than the stale stamp
])
def test_rc_r3_13_b_a_bad_record_fails_and_fails_open_with_its_guard_off(tmp_path, monkeypatch, over, guard, want):
    repo, old, new, rec, void, old_sha = _superseded_repo(tmp_path, monkeypatch)
    _record(rec, old, **over)
    assert any(want in w for w in probs(old, data_commits_ok=True, void_log=void)[0])
    monkeypatch.setattr(V, "SUPERSEDE_CHECKS", {k: f for k, f in V.SUPERSEDE_CHECKS.items() if k != guard})
    assert probs(old, data_commits_ok=True, void_log=void) == [[]]              # mutation: that guard off


def _eol_file(old, eol: bytes) -> bytes:
    """Rewrite the stale result as multi-line JSON with the given line ending; return its LF bytes."""
    lf = (json.dumps(json.loads(old.read_text()), indent=1) + "\n").encode()
    old.write_bytes(lf.replace(b"\n", eol))
    return lf


@pytest.mark.parametrize("rec_eol, file_eol", [(b"\r\n", b"\n"), (b"\n", b"\r\n")])
def test_rc_r3_13_note3_a_record_matches_its_file_across_line_endings(tmp_path, monkeypatch, rec_eol, file_eol):
    """A record taken on a CRLF checkout (Windows, autocrlf) holds for the LF checkout CI uses, and back.
    Mutation: exact bytes only, the cross-checkout record fails."""
    import hashlib
    repo, old, new, rec, void, _ = _superseded_repo(tmp_path, monkeypatch)
    lf = _eol_file(old, file_eol)
    _record(rec, old, sha256=hashlib.sha256(lf.replace(b"\n", rec_eol)).hexdigest())
    assert probs(old, data_commits_ok=True, void_log=void) == [[]]
    monkeypatch.setattr(V, "eol_hashes", lambda p: {V.sha256_of(p)})
    assert any("sha256" in w for w in probs(old, data_commits_ok=True, void_log=void)[0])


@pytest.mark.parametrize("file_eol", [b"\n", b"\r\n"])
def test_rc_r3_13_note3_a_changed_content_byte_still_fails_in_either_form(tmp_path, monkeypatch, file_eol):
    import hashlib
    repo, old, new, rec, void, _ = _superseded_repo(tmp_path, monkeypatch)
    lf = _eol_file(old, b"\n")
    _record(rec, old, sha256=hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest())
    old.write_bytes(lf.replace(b'"batch_nonce"', b'"batch_nonCe"', 1).replace(b"\n", file_eol))
    assert any("sha256" in w for w in probs(old, data_commits_ok=True, void_log=void)[0])


def test_rc_r3_13_note3_only_json_is_line_ending_tolerant(tmp_path):
    p = tmp_path / "raw.jsonl"
    p.write_bytes(b"a\r\nb\r\n")
    assert V.eol_hashes(p) == {V.sha256_of(p)}
    j = tmp_path / "r.json"
    j.write_bytes(b"{\r\n}\r\n")
    assert len(V.eol_hashes(j)) == 2 and V.sha256_of(j) in V.eol_hashes(j)


def test_rc_r3_13_c_a_record_never_excuses_a_void_or_unstamped_file(tmp_path, monkeypatch):
    repo, old, new, rec, void, _ = _superseded_repo(tmp_path, monkeypatch)
    _record(rec, old)
    void.write_text(json.dumps({"sha256": V.sha256_of(old), "cause": "planted"}) + "\n")
    assert "void: planted" in probs(old, void_log=void)[0]
    void.write_text("")
    bare = put(repo / "results" / "r.json", batch_nonce="n")                    # same path, unstamped
    _record(rec, bare)
    assert "no git_sha" in probs(bare, void_log=void)[0]


def test_rc_r3_13_d_a_malformed_record_fails_closed(tmp_path, monkeypatch):
    repo, old, new, rec, void, _ = _superseded_repo(tmp_path, monkeypatch)
    rec.write_text(json.dumps({"kind": "moved", "file": "results/r.json"}))
    with pytest.raises(ValueError, match="kind"):
        probs(old, void_log=void)


def _history_repo(tmp_path, monkeypatch):
    """base: one commit; then the branch adds a batch (commit A) and deletes it (commit D)."""
    repo = (tmp_path / "h").resolve()
    repo.mkdir(parents=True)
    monkeypatch.setattr(V, "REPO", repo)
    _git("init", "-q", cwd=repo)
    (repo / "results" / "b_raw").mkdir(parents=True)
    _commit(repo, "seed")
    base = _sha(repo)
    (repo / "results" / "b.json").write_text('{"v": 1}\n')
    _commit(repo, "results/b_raw/log.txt", "log\n")
    added = _sha(repo)
    _git("rm", "-rq", "results/b.json", "results/b_raw", cwd=repo)
    _git("commit", "-qm", "withdraw", cwd=repo)
    return repo, base, added


def _withdraw(repo, **over):
    (repo / "results" / "retired").mkdir(parents=True, exist_ok=True)
    body = {"kind": "withdrawn", "paths": ["results/b.json", "results/b_raw/"], "kept_at": over.pop("kept_at"),
            "authority": "https://github.com/V1702/hw-zerotrust-iot/pull/1#issuecomment-1", "reason": "planted"}
    _commit(repo, "results/retired/b.json", json.dumps({**body, **over}))


def test_rc_r3_13_e_a_deletion_inside_the_range_fails_even_when_the_net_diff_is_clean(tmp_path, monkeypatch):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    why = V.pr_history_problems(base)
    assert len(why) == 2 and all("deleted or edited in" in w for w in why)
    assert V.main(["--pr-history", base]) == 1


def test_rc_r3_13_f_restoring_the_same_bytes_passes_and_other_bytes_fail(tmp_path, monkeypatch):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    _git("checkout", added, "--", "results/", cwd=repo)
    _git("commit", "-qm", "restore", cwd=repo)
    assert V.pr_history_problems(base) == []
    assert V.main(["--pr-history", base]) == 0
    _commit(repo, "results/b.json", '{"v": 2}\n')                              # an edit in place
    assert any("results/b.json" in w for w in V.pr_history_problems(base))


def test_rc_r3_13_g_a_withdrawal_record_covers_a_deletion(tmp_path, monkeypatch):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    _withdraw(repo, kept_at=added)
    assert V.pr_history_problems(base) == []


@pytest.mark.parametrize("over, guard", [
    ({"kept_at": "BASE"}, "kept"),                       # the named commit does not hold those bytes
    ({"authority": ""}, "authority"),                    # no owner disposition named
    ({"paths": ["results/other/"]}, "covers"),           # the record does not name the path
])
def test_rc_r3_13_h_a_bad_withdrawal_fails_and_fails_open_with_its_guard_off(tmp_path, monkeypatch, over, guard):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    over = {k: (base if v == "BASE" else v) for k, v in over.items()}
    _withdraw(repo, **{"kept_at": added, **over})
    assert V.pr_history_problems(base)
    monkeypatch.setattr(V, "WITHDRAW_CHECKS", {k: f for k, f in V.WITHDRAW_CHECKS.items() if k != guard})
    assert V.pr_history_problems(base) == []                                    # mutation: that guard off


def test_rc_r3_13_i_merge_commits_from_the_base_are_not_counted(tmp_path, monkeypatch):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    _git("checkout", added, "--", "results/", cwd=repo)
    _git("commit", "-qm", "restore", cwd=repo)
    tip = _sha(repo)
    _git("checkout", "-q", base, cwd=repo)
    _commit(repo, "elsewhere")                                                 # base moves on
    _git("checkout", "-q", tip, cwd=repo)
    _git("merge", "-q", "--no-edit", "HEAD@{2}", cwd=repo)
    assert V.pr_history_problems(base) == []


# --------------------------------------------------------------------------- RC-R3-13 review of PR #76
@pytest.mark.parametrize("name", ["results/é.json", pytest.param('results/q"x.json', marks=pytest.mark.skipif(
    os.name == "nt", reason="Windows file names cannot contain a double quote; covered on Linux CI"))])
def test_rc_r3_13_j_a_quoted_path_deleted_in_the_range_fails(tmp_path, monkeypatch, name):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    _git("checkout", added, "--", "results/", cwd=repo)
    _commit(repo, name, "{}\n")
    _git("rm", "-q", name, cwd=repo)
    _git("commit", "-qm", "delete", cwd=repo)
    assert len(V.pr_history_problems(base)) == 1


def test_rc_r3_13_k_a_merge_that_deletes_a_pr_file_fails(tmp_path, monkeypatch):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    _git("checkout", added, "--", "results/", cwd=repo)
    _git("commit", "-qm", "restore", cwd=repo)
    _commit(repo, "results/c.json", "{}\n")                                   # added in the PR, never deleted outside a merge
    tip = _sha(repo)
    _git("checkout", "-q", base, cwd=repo)
    _commit(repo, "elsewhere")
    other = _sha(repo)
    _git("checkout", "-q", tip, cwd=repo)
    _git("merge", "-q", "--no-commit", other, cwd=repo)
    _git("rm", "-q", "results/c.json", cwd=repo)                              # deleted while resolving the merge
    _git("commit", "-qm", "merge", cwd=repo)
    assert [w for w in V.pr_history_problems(base) if "results/c.json" in w]


def test_rc_r3_13_l_a_mode_change_in_the_range_fails(tmp_path, monkeypatch):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    _git("checkout", added, "--", "results/", cwd=repo)
    _git("update-index", "--add", "--chmod=+x", "results/b.json", cwd=repo)
    _git("commit", "-qm", "chmod", cwd=repo)
    assert any("results/b.json" in w for w in V.pr_history_problems(base))


@pytest.mark.parametrize("over, guard", [
    ({"kept_at": "HEAD~2"}, "kept"),                                            # the add commit, but not as a 40-hex SHA
    ({"authority": "https://example.com/x"}, "authority"),                      # not this repository
    ({"paths": ["results/"]}, "covers"),                                        # the whole results tree
])
def test_rc_r3_13_m_a_loose_withdrawal_fails_and_fails_open_with_its_guard_off(tmp_path, monkeypatch, over, guard):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    _withdraw(repo, **{"kept_at": added, **over})
    assert V.pr_history_problems(base)
    monkeypatch.setattr(V, "WITHDRAW_CHECKS", {k: f for k, f in V.WITHDRAW_CHECKS.items() if k != guard})
    assert V.pr_history_problems(base) == []


def test_rc_r3_13_n_a_withdrawal_never_excuses_an_edit_in_place(tmp_path, monkeypatch):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    _git("checkout", added, "--", "results/", cwd=repo)
    _commit(repo, "results/b.json", '{"v": 999}\n')
    _withdraw(repo, kept_at=added)
    assert any("results/b.json" in w for w in V.pr_history_problems(base))
    monkeypatch.setattr(V, "WITHDRAW_CHECKS", {k: f for k, f in V.WITHDRAW_CHECKS.items() if k != "gone"})
    assert V.pr_history_problems(base) == []                                    # mutation: "gone" off


@pytest.mark.parametrize("target, guard", [("cfg/c.json", "place"), ("../outside.json", "place"), ("results/v.json", "place")])
def test_rc_r3_13_o_a_replacement_outside_results_or_void_fails(tmp_path, monkeypatch, target, guard):
    repo, old, new, rec, void, _ = _superseded_repo(tmp_path, monkeypatch)
    dest = (repo / target).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(new.read_text())
    if target == "results/v.json":
        dest.write_text(json.dumps({**json.loads(new.read_text()), "x": 1}))
        void.write_text(json.dumps({"sha256": V.sha256_of(dest), "cause": "planted"}) + "\n")
    _record(rec, old, superseded_by=target)
    assert any("replacement" in w for w in probs(old, void_log=void)[0])
    monkeypatch.setattr(V, "SUPERSEDE_CHECKS", {k: f for k, f in V.SUPERSEDE_CHECKS.items() if k != guard})
    assert probs(old, void_log=void) == [[]]


def test_rc_r3_13_p_an_unknown_stale_sha_is_a_problem_not_a_crash(tmp_path, monkeypatch):
    repo, old, new, rec, void, _ = _superseded_repo(tmp_path, monkeypatch)
    old.write_text(json.dumps({"git_sha": "ab" * 20, "batch_nonce": "n"}))
    _record(rec, old)
    assert probs(old, void_log=void)[0]


# --------------------------------------------------------------------------- RC-R3-13-note-2 (second review of PR #76)
def test_rc_r3_13_q_phase_close_never_takes_a_superseded_verify(tmp_path, monkeypatch):
    repo, old, new, rec, void, _ = _superseded_repo(tmp_path, monkeypatch)
    _record(rec, old)
    monkeypatch.setattr(V, "VOID_LOG", void)
    assert probs(old, void_log=void) == [[]]                                    # retired: fine as an archive
    assert any("!= HEAD" in w for w in V.check_close(old, tmp_path / "m.jsonl"))   # never as the phase-close verify
    real = V.check
    monkeypatch.setattr(V, "check", lambda paths, *a, **k: real(paths, *a, **{**k, "strict_head": False}))
    assert not any("!= HEAD" in w for w in V.check_close(old, tmp_path / "m.jsonl"))  # mutation: the HEAD rule off


def test_rc_r3_13_r_an_edit_then_an_exact_restore_passes_and_other_bytes_fail(tmp_path, monkeypatch):
    repo, base, added = _history_repo(tmp_path, monkeypatch)
    _git("checkout", added, "--", "results/", cwd=repo)
    _git("commit", "-qm", "restore", cwd=repo)
    _commit(repo, "results/b.json", '{"v": 2}\n')                              # edited
    _commit(repo, "results/b.json", '{"v": 1}\n')                              # and restored byte-for-byte
    assert V.pr_history_problems(base) == []
    _commit(repo, "results/b.json", '{"v": 3}\n')                              # a changed final result
    assert any("results/b.json" in w for w in V.pr_history_problems(base))


# The CI lint step itself (scripts/ci/precheck.py --ci, as ci.yml runs it) on throwaway repos with the base on origin/<base>.
def _lint_step():
    import yaml
    wf = yaml.safe_load((V.REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = [s for j in wf["jobs"].values() for s in j.get("steps", []) if s.get("name", "").startswith("Lint, results append-only, stamps")]
    assert len(steps) == 1
    return steps[0]["run"]


def _ci_repo(tmp_path, base_ref):
    import shutil
    real = V.REPO
    repo = (tmp_path / "ci").resolve()
    (repo / "vlsi/r3/host").mkdir(parents=True)
    (repo / "scripts/ci").mkdir(parents=True)
    for f in ("vlsi/r3/__init__.py", "vlsi/r3/host/__init__.py", "vlsi/r3/host/validate_stamps.py",
              "scripts/ci/precheck.py", "scripts/ci/inputs_hash.py", "scripts/ci/check_inputs.json"):  # the step is scripts/ci/precheck.py --ci
        shutil.copy(real / f, repo / f)
    (repo / "results/r3/void").mkdir(parents=True)
    (repo / "results/r3/void/void_log.jsonl").write_text("")
    (repo / "results/a.txt").write_text("base result\n")
    _git("init", "-q", cwd=repo)
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "base", cwd=repo)
    for ref in {base_ref, "main"}:
        _git("update-ref", f"refs/remotes/origin/{ref}", "HEAD", cwd=repo)
    return repo


def _run_lint(repo, base_ref, script):
    import os
    env = {**os.environ, "GITHUB_BASE_REF": base_ref, "PYTHONPATH": str(repo)}
    return subprocess.run(["bash", "-c", script], cwd=repo, env=env, capture_output=True, text=True).returncode


def test_rc_r3_13_s_the_ci_step_takes_a_recorded_withdrawal_and_refuses_an_unrecorded_one(tmp_path):
    script = _lint_step()
    repo = _ci_repo(tmp_path, "phase-x")
    added = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    _git("rm", "-q", "results/a.txt", cwd=repo)
    _git("commit", "-qm", "delete", cwd=repo)
    assert _run_lint(repo, "phase-x", script) == 1                              # unrecorded deletion of a base result
    (repo / "results/retired").mkdir()
    (repo / "results/retired/a.json").write_text(json.dumps({"kind": "withdrawn", "paths": ["results/a.txt"], "kept_at": added,
        "authority": "https://github.com/V1702/hw-zerotrust-iot/pull/1#issuecomment-1", "reason": "planted"}))
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "record", cwd=repo)
    assert _run_lint(repo, "phase-x", script) == 0                              # recorded withdrawal passes the whole step
    assert _run_lint(repo, "main", script) == 1                                 # into main the net rule still refuses it


def test_rc_r3_13_t_the_ci_step_takes_an_edit_then_an_exact_restore(tmp_path):
    script = _lint_step()
    repo = _ci_repo(tmp_path, "phase-x")
    _commit(repo, "results/a.txt", "edited\n")
    assert _run_lint(repo, "phase-x", script) == 1
    _commit(repo, "results/a.txt", "base result\n")
    assert _run_lint(repo, "phase-x", script) == 0
