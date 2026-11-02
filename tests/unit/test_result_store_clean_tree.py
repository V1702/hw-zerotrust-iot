"""R2 pre-task 2: verify scripts refuse to run on a dirty tree."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from core.result_store import require_clean_tree

REPO = Path(__file__).resolve().parents[2]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.sv").write_text("module a; endmodule\n")
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "r.json").write_text("{}\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def test_clean_tree_passes(repo: Path) -> None:
    require_clean_tree(["src"], "t", repo=repo)


def test_modified_file_refused(repo: Path, capsys) -> None:
    (repo / "src" / "a.sv").write_text("module a; wire w; endmodule\n")
    with pytest.raises(SystemExit) as e:
        require_clean_tree(["src"], "t", repo=repo)
    assert e.value.code == 3
    assert "src/a.sv" in capsys.readouterr().out


def test_untracked_file_refused(repo: Path) -> None:
    (repo / "src" / "b.sv").write_text("module b; endmodule\n")
    with pytest.raises(SystemExit):
        require_clean_tree(["src"], "t", repo=repo)


def test_excluded_output_dir_does_not_refuse(repo: Path) -> None:
    (repo / "reports" / "r.json").write_text('{"new": 1}\n')
    require_clean_tree([".", ":(exclude)reports"], "t", repo=repo)


def test_verify_hl_refuses_before_any_work() -> None:
    src = (REPO / "verify_hl.py").read_text(encoding="utf-8")
    main = src[src.index("def main()"):]
    assert main.index("require_clean_tree(HL_SOURCE_PATHS") < main.index("REPORTS.mkdir")


# ---------------------------------------------------------------- R2 item 5
from core import result_store                                    # noqa: E402


@pytest.fixture(autouse=True)
def _no_leaked_tree_state(monkeypatch):
    monkeypatch.setattr(result_store, "TREE_STATE", None)


@pytest.fixture()
def repo5(repo: Path) -> Path:
    (repo / ".gitignore").write_text("*.tmp\n")
    (repo / "current_state.md").write_text("state\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "allowlisted files")
    return repo


def test_committed_tree_passes_and_records_head(repo5: Path) -> None:
    st = result_store.require_committed_tree("t", repo=repo5)
    assert st["allowlisted_diffs"] == {} and "-dirty" not in st["describe"]


def test_any_modified_tracked_file_refused(repo5: Path, capsys) -> None:
    (repo5 / "reports" / "r.json").write_text('{"x": 1}\n')     # anywhere, not just src/
    with pytest.raises(SystemExit) as e:
        result_store.require_committed_tree("verify_x.py", repo=repo5)
    assert e.value.code == 3
    out = capsys.readouterr().out
    assert "verify_x.py: REFUSED" in out and "reports/r.json" in out


def test_staged_modification_refused(repo5: Path) -> None:
    (repo5 / "src" / "a.sv").write_text("module a; wire w; endmodule\n")
    _git(repo5, "add", "src/a.sv")
    with pytest.raises(SystemExit):
        result_store.require_committed_tree("t", repo=repo5)


def test_allowlisted_diff_runs_and_its_hash_is_recorded(repo5: Path) -> None:
    import hashlib
    (repo5 / "current_state.md").write_text("state\nedited\n")
    st = result_store.require_committed_tree("t", repo=repo5)
    diff = subprocess.run(["git", "-C", str(repo5), "diff", "HEAD", "--",
                           "current_state.md"], capture_output=True, text=True).stdout
    assert st["allowlisted_diffs"] == {
        "current_state.md": hashlib.sha256(diff.encode()).hexdigest()}
    assert st["describe"].endswith("-dirty")


def test_untracked_files_do_not_refuse(repo5: Path) -> None:
    (repo5 / "new.txt").write_text("x\n")
    result_store.require_committed_tree("t", repo=repo5)


def test_write_result_records_the_tree(repo5: Path, tmp_path: Path, monkeypatch) -> None:
    import json
    st = result_store.require_committed_tree("t", repo=repo5)
    monkeypatch.setattr(result_store, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(result_store, "REPO", tmp_path)
    run = result_store.write_result("x", {"a": 1}, sha="abc")
    assert json.loads(run.read_text())["tree"] == st


def test_every_verify_script_calls_the_guard() -> None:
    scripts = sorted(REPO.glob("verify_*.py"))
    assert len(scripts) > 20
    missing = [p.name for p in scripts
               if "require_committed_tree(__file__)" not in p.read_text(encoding="utf-8")]
    assert missing == []


def test_write_result_writes_only_the_run_file(tmp_path: Path, monkeypatch) -> None:
    """R2 FU-E: a verify run must not modify a tracked file. write_result used to
    refresh verify_<phase>_result.json at the repo root on every run."""
    monkeypatch.setattr(result_store, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(result_store, "REPO", tmp_path)
    monkeypatch.setattr(result_store, "TREE_STATE", None)
    run = result_store.write_result("r1", {"a": 1}, sha="abc")
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*")
                   if p.is_file())
    assert files == [run.relative_to(tmp_path).as_posix()]
    assert files[0].startswith("results/r1/abc_")
    assert result_store.latest("r1") == run


def test_no_verify_script_writes_a_root_result_copy() -> None:
    """The three scripts on the result store name no root-level copy any more."""
    for name in ("verify_r1.py", "verify_r2.py", "verify_hl.py", "verify_r2_pretasks.py"):
        src = (REPO / name).read_text(encoding="utf-8")
        assert "latest_name" not in src and "copied to" not in src, name


def test_head_sha_fails_closed(monkeypatch):
    """RC-R3-8: a failed git call raises; it never names a result file 'nogit' or ''."""
    from core import result_store as rs
    assert len(rs.head_sha()) == 7 and len(rs.head_sha(short=False)) == 40   # control
    monkeypatch.setattr(rs, "_git", lambda *a, **k: "")
    with pytest.raises(SystemExit, match="40-hex"):
        rs.head_sha()
