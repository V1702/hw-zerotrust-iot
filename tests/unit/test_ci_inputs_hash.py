"""inputs_hash: the cache key that decides whether a green CI result may be reused (plan Task 2)."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import inputs_hash as ih  # noqa: E402

MANIFEST = {"chk": {"include": ["src/**", "tool.py"], "exclude": ["src/skip/**"], "pins": [".github/wf.yml"]}}


def git(repo, *a):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)


def put(repo, rel, text, nl="\n"):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.replace("\n", nl).encode())


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "core.autocrlf", "false")
    put(tmp_path, "src/a.sv", "a\n")
    put(tmp_path, "src/skip/x.txt", "x\n")
    put(tmp_path, "tool.py", "t\n")
    put(tmp_path, ".github/wf.yml", "w\n")
    put(tmp_path, "docs/readme.md", "d\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "c1")
    return tmp_path


def h(repo, rev="HEAD"):
    return ih.inputs_hash("chk", rev=rev, manifest=MANIFEST, repo=repo)


def commit_change(repo, rel, text):
    put(repo, rel, text)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "c")


def test_stable_and_hex(repo):
    assert h(repo) == h(repo) and re.fullmatch(r"[0-9a-f]{64}", h(repo))


def test_changes_when_included_file_changes(repo):
    before = h(repo)
    commit_change(repo, "src/a.sv", "a2\n")
    assert h(repo) != before


def test_changes_when_new_included_file_added(repo):
    before = h(repo)
    commit_change(repo, "src/deep/b.sv", "b\n")
    assert h(repo) != before


def test_unchanged_by_unlisted_and_excluded_files(repo):
    before = h(repo)
    commit_change(repo, "docs/readme.md", "changed\n")
    commit_change(repo, "src/skip/x.txt", "changed\n")
    assert h(repo) == before


def test_changes_when_pin_changes(repo):
    before = h(repo)
    commit_change(repo, ".github/wf.yml", "w2\n")
    assert h(repo) != before


def test_changes_when_only_the_exec_bit_changes(repo):
    before = h(repo)
    git(repo, "update-index", "--chmod=+x", "src/a.sv")
    git(repo, "commit", "-qm", "chmod")
    assert h(repo) != before


def test_pin_missing_then_added_changes_hash(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    put(tmp_path, "tool.py", "t\n")
    git(tmp_path, "add", "-A"); git(tmp_path, "commit", "-qm", "c")
    before = h(tmp_path)
    commit_change(tmp_path, ".github/wf.yml", "w\n")
    assert h(tmp_path) != before


def test_crlf_and_lf_checkouts_of_same_commit_hash_equal(repo, tmp_path_factory):
    other = tmp_path_factory.mktemp("clone")
    subprocess.run(["git", "clone", "-q", "-c", "core.autocrlf=true", str(repo), str(other)], check=True, capture_output=True)
    assert ih.inputs_hash("chk", rev="HEAD", manifest=MANIFEST, repo=other) == h(repo)


def test_rev_selects_the_tested_commit(repo):
    first = h(repo)
    commit_change(repo, "src/a.sv", "a2\n")
    assert h(repo, "HEAD~1") == first


def test_unknown_check_raises(repo):
    with pytest.raises(KeyError):
        ih.inputs_hash("nope", manifest=MANIFEST, repo=repo)


def test_check_name_is_part_of_the_hash(repo):
    m = {"a": MANIFEST["chk"], "b": MANIFEST["chk"]}
    assert ih.inputs_hash("a", manifest=m, repo=repo) != ih.inputs_hash("b", manifest=m, repo=repo)


# ---- the real manifest -------------------------------------------------------------------------
REAL = json.loads((ROOT / "scripts/ci/check_inputs.json").read_text())


def tracked():
    return subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, text=True, check=True).stdout.split("\0")[:-1]


@pytest.mark.parametrize("check", sorted(REAL))
def test_no_dead_globs_in_real_manifest(check):
    files = tracked()
    for g in REAL[check]["include"] + REAL[check]["pins"]:
        assert any(ih.glob_match(g, f) for f in files), f"{check}: glob matches no tracked file: {g}"


def _workflow_paths(name):
    text = (ROOT / ".github/workflows" / name).read_text()
    block = re.search(r"pull_request:.*?paths:\n((?:[ ]+- [^\n]*\n)+)", text, re.S).group(1)
    return [m.strip("'\"") for m in re.findall(r"- (\S+)", block)]


@pytest.mark.parametrize("check,wf", [("formal", "nightly-formal.yml"), ("rtl", "nightly-rtl.yml"), ("r3sim", "nightly-r3-sim.yml")])
def test_manifest_covers_every_workflow_trigger_path(check, wf):
    listed = set(REAL[check]["include"]) | set(REAL[check]["pins"])
    missing = [p for p in _workflow_paths(wf) if p not in listed]
    assert not missing, f"{check}: workflow triggers on paths the manifest does not hash: {missing}"


@pytest.mark.parametrize("check", ["formal", "rtl", "r3sim"])
def test_touching_any_real_input_changes_the_digest(check):
    files = [f for f in tracked() if ih.selected(check, f, REAL)]
    assert files
    base = dict.fromkeys(files, "0" * 40)
    ref = ih.digest(check, base)
    for f in files[::max(1, len(files) // 25)]:
        assert ih.digest(check, {**base, f: "1" * 40}) != ref, f


# ---- exclude_unreferenced: docs that no source file names cannot influence a test ----------------
UNREF = {"chk": {"include": ["**"], "exclude": [], "exclude_unreferenced": ["**/*.md"], "pins": []}}


def hu(repo):
    return ih.inputs_hash("chk", manifest=UNREF, repo=repo)


def test_unreferenced_md_does_not_change_hash(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    put(tmp_path, "t.py", "print(1)\n")
    put(tmp_path, "notes/loose.md", "x\n")
    git(tmp_path, "add", "-A"); git(tmp_path, "commit", "-qm", "c")
    before = hu(tmp_path)
    commit_change(tmp_path, "notes/loose.md", "edited\n")
    commit_change(tmp_path, "notes/new.md", "new\n")
    assert hu(tmp_path) == before


def test_md_named_by_a_source_file_changes_hash(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    put(tmp_path, "t.py", "open('notes/used.md')\n")
    put(tmp_path, "notes/used.md", "x\n")
    git(tmp_path, "add", "-A"); git(tmp_path, "commit", "-qm", "c")
    before = hu(tmp_path)
    commit_change(tmp_path, "notes/used.md", "edited\n")
    assert hu(tmp_path) != before


def test_md_under_results_is_never_excluded(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    put(tmp_path, "t.py", "print(1)\n")
    put(tmp_path, "results/r/README.md", "x\n")
    git(tmp_path, "add", "-A"); git(tmp_path, "commit", "-qm", "c")
    before = hu(tmp_path)
    commit_change(tmp_path, "results/r/README.md", "edited\n")
    assert hu(tmp_path) != before


def test_mentioning_a_loose_md_makes_it_count_again(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    put(tmp_path, "t.py", "print(1)\n")
    put(tmp_path, "loose.md", "x\n")
    git(tmp_path, "add", "-A"); git(tmp_path, "commit", "-qm", "c")
    commit_change(tmp_path, "t.py", "open('loose.md')\n")
    before = hu(tmp_path)
    commit_change(tmp_path, "loose.md", "edited\n")
    assert hu(tmp_path) != before


def test_real_suite_manifest_always_run_files_exist():
    for f in REAL["suite"]["always_run"]:
        assert (ROOT / f).is_file(), f
