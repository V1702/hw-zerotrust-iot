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
