"""precheck.py: the same lint/stamp verdict as CI, runnable anywhere, plus a forecast (plan Task 7)."""
import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import precheck as pc  # noqa: E402

MANIFEST = {
    "formal": {"include": ["vlsi/r3/formal/**"], "exclude": [], "pins": []},
    "rtl": {"include": ["vlsi/rtl/**"], "exclude": [], "pins": []},
    "suite": {"include": ["**"], "exclude": ["docs/**"], "pins": [], "always_run": []},
}


# The suite shards in CI have no ruff (only the lint-stamps job installs it, and runs this script for real),
# so the lint wiring is tested with a stand-in that flags any file containing "import os" as F401.
FAKE_RUFF = [sys.executable, "-c", (
    "import sys, pathlib; "
    "bad = [a for a in sys.argv[1:] if a.endswith('.py') and 'import os' in pathlib.Path(a).read_text()]; "
    "print(chr(10).join(a + ': F401' for a in bad)); "
    "sys.exit(1 if bad else 0)")]


@pytest.fixture(autouse=True)
def fake_ruff(monkeypatch):
    monkeypatch.setattr(pc, "_ruff", lambda: FAKE_RUFF)


def git(repo, *a):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *a], check=True, capture_output=True)


def put(repo, rel, text):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode())


def commit(repo, msg="c"):
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", msg)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    put(tmp_path, "ok.py", "x = 1\n")
    put(tmp_path, "results/r/old.txt", "old\n")
    put(tmp_path, "docs/a.md", "a\n")
    put(tmp_path, "vlsi/rtl/a.sv", "module a; endmodule\n")
    commit(tmp_path)
    git(tmp_path, "checkout", "-qb", "feat")
    return tmp_path


def run(repo, **kw):
    return pc.run(repo=repo, base="main", manifest=MANIFEST, run_tests=False, **kw)


def test_clean_docs_only_change_passes(repo):
    put(repo, "docs/a.md", "edited\n")
    commit(repo)
    code, report = run(repo)
    assert code == 0, report


def test_lint_error_in_changed_py_fails(repo):
    put(repo, "bad.py", "import os\n")  # F401
    commit(repo)
    code, report = run(repo)
    assert code == 1 and "F401" in "\n".join(report)


def test_lint_error_in_untouched_py_is_not_flagged(repo):
    git(repo, "checkout", "-q", "main")
    put(repo, "legacy.py", "import os\n")
    commit(repo)
    git(repo, "checkout", "-q", "feat")
    git(repo, "merge", "-q", "main")
    put(repo, "docs/a.md", "edited\n")
    commit(repo)
    assert run(repo)[0] == 0


@pytest.mark.parametrize("how", ["edit", "delete"])
def test_results_is_append_only(repo, how):
    if how == "edit":
        put(repo, "results/r/old.txt", "changed\n")
    else:
        (repo / "results/r/old.txt").unlink()
    commit(repo)
    code, report = run(repo)
    assert code == 1 and "results/r/old.txt" in "\n".join(report)


def test_new_unstamped_result_file_is_allowed(repo):
    put(repo, "results/r/new.txt", "new\n")
    commit(repo)
    assert run(repo)[0] == 0


def test_added_stamps_go_to_the_validator_grouped_by_git_sha(repo, monkeypatch):
    put(repo, "results/a/x.json", "{}")
    put(repo, "results/b/y.json", "{}")
    put(repo, "results/c/z.json", "{}")
    commit(repo)
    calls = []

    class V:
        stamp_of = staticmethod(lambda p: ("sha1" if p.name != "z.json" else "sha2", None))
        main = staticmethod(lambda argv: calls.append(argv) or 0)

    monkeypatch.setattr(pc, "_validator", lambda: V)
    assert run(repo)[0] == 0
    assert sorted(len(c) - 1 for c in calls) == [1, 2] and all(c[0] == "--data-commits-ok" for c in calls)
    V.main = staticmethod(lambda argv: 1)
    assert run(repo)[0] == 1


H1, H2 = "a" * 64, "b" * 64


def pointer(oid):
    return f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize 123\n"


RAW = '{"legacy": "capture without a stamp"}\n'
RAW_SHA = hashlib.sha256(RAW.encode()).hexdigest()


def manifest_case(repo, monkeypatch, body, listed):
    """C-33: an added stamped-path file (an LFS pointer in CI, the real bytes on the laptop) and a committed manifest."""
    put(repo, "results/r3/x_raw/hw_a.json", body)
    put(repo, "results/r3/L03_raw_SHA256SUMS", f"{listed}  results/r3/x_raw/hw_a.json\n" if listed else "")
    commit(repo)
    calls = []

    class V:
        stamp_of = staticmethod(lambda p: ("sha1", None))
        main = staticmethod(lambda argv: calls.append(argv) or 1)  # these files carry no stamp: the validator fails them

    monkeypatch.setattr(pc, "_validator", lambda: V)
    code, report = run(repo)
    return code, "\n".join(report), calls


@pytest.mark.parametrize("body,listed", [(pointer(RAW_SHA), RAW_SHA), (RAW, RAW_SHA)], ids=["ci-pointer", "laptop-bytes"])
def test_manifested_raw_file_passes_by_hash_in_ci_and_on_the_laptop(repo, monkeypatch, body, listed):
    code, report, calls = manifest_case(repo, monkeypatch, body, listed)
    assert code == 0, report
    assert calls == [] and "1 hash-manifested raw file(s) match a committed sha256 manifest" in report


@pytest.mark.parametrize("body", [pointer(RAW_SHA), RAW], ids=["ci-pointer", "laptop-bytes"])
def test_manifested_raw_file_with_a_different_hash_fails(repo, monkeypatch, body):
    code, report, calls = manifest_case(repo, monkeypatch, body, H2)
    assert code == 1 and calls == [] and "results/r3/x_raw/hw_a.json: sha256 does not match its manifest line" in report


def test_unlisted_lfs_pointer_fails(repo, monkeypatch):
    code, report, calls = manifest_case(repo, monkeypatch, pointer(H1), None)
    assert code == 1 and calls == [] and "results/r3/x_raw/hw_a.json is an LFS pointer with no committed sha256 manifest line" in report


def test_unlisted_real_file_still_goes_to_the_validator(repo, monkeypatch):
    code, _, calls = manifest_case(repo, monkeypatch, "{} " + pointer(H1), None)
    assert code == 1 and calls == [["--data-commits-ok", "results/r3/x_raw/hw_a.json"]]


def test_forecast_reuse_when_inputs_equal_last_push(repo):
    git(repo, "branch", "pushed")
    put(repo, "docs/a.md", "edited\n")
    commit(repo)
    _, report = run(repo, upstream="pushed")
    text = "\n".join(report)
    assert "suite: reuse likely" in text and "formal: reuse likely" in text


def test_forecast_run_when_formal_input_changed(repo):
    git(repo, "branch", "pushed")
    put(repo, "vlsi/r3/formal/p.sby", "x\n")
    commit(repo)
    _, report = run(repo, upstream="pushed")
    text = "\n".join(report)
    assert "formal: will run ~45 min" in text and "rtl: reuse likely" in text


def test_forecast_run_when_nothing_pushed_yet(repo):
    _, report = run(repo, upstream=None)
    assert "formal: will run ~45 min" in "\n".join(report)


def test_never_calls_gh_or_docker(repo, monkeypatch):
    seen = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda argv, *a, **k: seen.append(argv[0]) or real(argv, *a, **k))
    put(repo, "docs/a.md", "edited\n")
    commit(repo)
    run(repo)
    assert seen and not {"gh", "docker"} & set(seen)


def test_crlf_checkout_gives_the_same_verdict(repo, tmp_path_factory):
    put(repo, "docs/a.md", "edited\n")
    commit(repo)
    clone = tmp_path_factory.mktemp("clone")
    subprocess.run(["git", "clone", "-q", "-c", "core.autocrlf=true", "-b", "feat", str(repo), str(clone)], check=True, capture_output=True)
    git(clone, "branch", "main", "origin/main")
    assert run(clone)[0] == run(repo)[0] == 0


def test_affected_tests_are_changed_tests_and_matching_modules(repo):
    put(repo, "tests/unit/test_foo.py", "def test_a(): pass\n")
    put(repo, "core/foo.py", "x = 1\n")
    put(repo, "core/other.py", "x = 1\n")
    commit(repo)
    git(repo, "checkout", "-q", "main"); git(repo, "merge", "-q", "feat"); git(repo, "checkout", "-qb", "feat2")
    put(repo, "core/foo.py", "x = 2\n")
    put(repo, "core/other.py", "x = 2\n")
    commit(repo)
    assert pc.affected_tests(repo, ["core/foo.py", "core/other.py"]) == ["tests/unit/test_foo.py"]
    assert pc.affected_tests(repo, ["tests/unit/test_foo.py"]) == ["tests/unit/test_foo.py"]


def test_install_hook_is_idempotent_and_points_at_precheck(repo):
    pc.install_hook(repo)
    pc.install_hook(repo)
    hook = Path(subprocess.run(["git", "-C", str(repo), "rev-parse", "--git-path", "hooks/pre-push"], capture_output=True, text=True, check=True).stdout.strip())
    hook = hook if hook.is_absolute() else repo / hook
    assert hook.read_text().count("precheck.py") == 1


def test_validator_crash_is_a_clean_failure_not_a_traceback(repo, monkeypatch):
    put(repo, "results/a/bad.jsonl", "ALL RUNS PASS: True\n")
    commit(repo)

    class V:
        @staticmethod
        def stamp_of(p):
            raise ValueError("Expecting value")
        main = staticmethod(lambda argv: 0)

    monkeypatch.setattr(pc, "_validator", lambda: V)
    code, report = run(repo)
    assert code == 1 and "stamps: validator crashed: ValueError" in "\n".join(report)


def test_missing_ruff_is_skipped_locally_but_fails_in_ci_mode(repo, monkeypatch):
    monkeypatch.setattr(pc, "_ruff", lambda: None)
    put(repo, "bad.py", "import os\n")
    commit(repo)
    assert pc.run(repo=repo, base="main", manifest=MANIFEST, run_tests=False)[0] == 0
    code, report = pc.run(repo=repo, base="main", manifest=MANIFEST, run_tests=False, ci=True)
    assert code == 1 and "required in --ci" in "\n".join(report)


# ---- RC-R3-13 (C-32): into phase-* the results/ rule is per commit, delegated to the validator; retired/ is not a stamp ----
def _phase_repo(repo):
    git(repo, "branch", "-m", "main", "phase-x")  # the fixture is already on `feat`


def test_phase_base_uses_the_per_commit_validator_for_results(repo, monkeypatch):
    _phase_repo(repo)
    put(repo, "results/r/old.txt", "edited\n")  # the net rule would fail this; per-commit is the validator's call
    commit(repo)
    calls = []

    class V:
        stamp_of = staticmethod(lambda p: ("s", None))
        main = staticmethod(lambda argv: calls.append(argv) or 0)

    monkeypatch.setattr(pc, "_validator", lambda: V)
    code, _ = pc.run(repo=repo, base="phase-x", manifest=MANIFEST, run_tests=False)
    assert code == 0 and [c[0] for c in calls] == ["--pr-history"]
    V.main = staticmethod(lambda argv: 1)
    assert pc.run(repo=repo, base="phase-x", manifest=MANIFEST, run_tests=False)[0] == 1


def test_non_phase_base_keeps_the_net_append_only_rule(repo, monkeypatch):
    monkeypatch.setattr(pc, "_validator", lambda: (_ for _ in ()).throw(AssertionError("validator must not run")))
    put(repo, "results/r/old.txt", "edited\n")
    commit(repo)
    assert run(repo)[0] == 1


def test_retired_records_are_not_stamps(repo, monkeypatch):
    calls = []

    class V:
        stamp_of = staticmethod(lambda p: ("s", None))
        main = staticmethod(lambda argv: calls.append(argv) or 0)

    monkeypatch.setattr(pc, "_validator", lambda: V)
    put(repo, "results/retired/withdrawn_x.json", "{}")
    commit(repo)
    assert run(repo)[0] == 0 and calls == []
