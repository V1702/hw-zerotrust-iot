"""Pre-push gate: the same lint / results / stamp verdict as the CI `lint-stamps` job, plus the unit tests
your diff touches and a forecast of what the cloud checks will do. Python 3 + ruff only: no Docker, gh or
laptop paths, so it runs the same on the laptop and in a cloud session.

    python scripts/ci/precheck.py [--base REF] [--upstream REF] [--no-tests] [--ci] [--install-hook]

--ci is what the `lint-stamps` job runs (lint + results + stamps, ruff required, no tests, no forecast).
CI never depends on you running this: reuse and the real checks run in the cloud regardless.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import inputs_hash  # noqa: E402

FORECAST_MIN = {"formal": 45, "rtl": 4, "suite": 20}  # measured job-minutes of a real run (docs/CI.md)
STAMP_PATHSPECS = ["results/*.json", "results/*.jsonl", "vlsi/reports/*.json", "vlsi/reports/*.jsonl", ":!results/retired/*"]


def _git(repo, *a, check=True):
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=check).stdout


def _names(repo, base, filt, *specs):
    out = _git(repo, "diff", "--name-only", "-z", f"--diff-filter={filt}", base, "HEAD", "--", *specs)
    return [f for f in out.split("\0") if f]


LFS_POINTER = re.compile(r"version https://git-lfs\.github\.com/spec/v1\r?\noid sha256:([0-9a-f]{64})\r?\nsize \d+\r?\n?")


def manifested_raw(repo, files):
    """C-33 (owner ruling, PR #59 round 2): a raw file listed in a committed results/**/*_SHA256SUMS is checked by its
    hash, not by the stamp validator (archived captures predate stamps; the manifest is their integrity record). CI has
    no LFS, so there the file is a pointer whose oid is that sha256; on the laptop it is the real bytes: same verdict.
    An unlisted LFS pointer fails (nothing to check it against). Returns (paths handled here, problems)."""
    listed = {}
    for m in filter(None, _git(repo, "ls-files", "-z", "--", "results/*_SHA256SUMS").split("\0")):
        for line in _git(repo, "show", f"HEAD:{m}").splitlines():
            h, _, p = line.partition(" ")
            listed.setdefault(p.strip().lstrip("*"), set()).add(h)
    handled, why = [], []
    for f in files:
        data = (Path(repo) / f).read_bytes()
        ptr = LFS_POINTER.fullmatch(data[:300].decode("ascii", "replace"))
        if f in listed:
            handled.append(f)
            if (ptr.group(1) if ptr else hashlib.sha256(data).hexdigest()) not in listed[f]:
                why.append(f"stamps: {f}: sha256 does not match its manifest line")
        elif ptr:
            handled.append(f)
            why.append(f"stamps: {f} is an LFS pointer with no committed sha256 manifest line")
    return handled, why


def _ruff():
    exe = shutil.which("ruff")
    if exe:
        return [exe]
    probe = subprocess.run([sys.executable, "-m", "ruff", "--version"], capture_output=True)
    return [sys.executable, "-m", "ruff"] if probe.returncode == 0 else None


def _validator():
    sys.path.insert(0, str(ROOT))
    from vlsi.r3.host import validate_stamps
    return validate_stamps


def affected_tests(repo, changed):
    repo = Path(repo)
    found = set()
    for f in changed:
        p = Path(f)
        if p.parts[:1] == ("tests",) and p.name.startswith("test_") and (repo / f).is_file():
            found.add(f)
        elif p.suffix == ".py":
            found.update(t.relative_to(repo).as_posix() for t in (repo / "tests").rglob(f"test_{p.stem}.py"))
    return sorted(found)


def forecast(repo, manifest, upstream):
    lines = []
    for check in ("formal", "rtl", "suite"):
        same = False
        if upstream:
            try:
                same = inputs_hash.inputs_hash(check, "HEAD", manifest, repo) == inputs_hash.inputs_hash(check, upstream, manifest, repo)
            except subprocess.CalledProcessError:
                same = False
        lines.append(f"FORECAST {check}: reuse likely (inputs equal to {upstream})" if same else f"FORECAST {check}: will run ~{FORECAST_MIN[check]} min")
    return lines


def run(repo=ROOT, base="main", manifest=None, upstream=None, run_tests=True, ci=False):
    repo = Path(repo)
    manifest = manifest or json.loads(inputs_hash.DEFAULT.read_text())
    rep, code = [], 0
    mb = _git(repo, "merge-base", base, "HEAD").strip()

    pys = _names(repo, mb, "AMR", "*.py")
    if pys:
        ruff = _ruff()
        if ruff is None:
            rep.append("lint: ruff not installed" + (" (required in --ci)" if ci else ", skipped (CI will run it)"))
            code = 1 if ci else code
        else:
            r = subprocess.run([*ruff, "check", "--isolated", "--select", "E9,F", *pys], cwd=repo, capture_output=True, text=True)
            rep.append(f"lint: {len(pys)} changed .py file(s): " + ("ok" if r.returncode == 0 else "FAILED"))
            if r.returncode:
                rep += r.stdout.splitlines()
                code = 1
    else:
        rep.append("lint: no .py changed")

    if base.removeprefix("origin/").startswith("phase-"):
        # RC-R3-13 (C-32): into phase-* every commit is checked; a deleted or edited result must be back byte-identical or withdrawn
        cwd = os.getcwd()
        os.chdir(repo)
        try:
            rc = _validator().main(["--pr-history", mb])
        except Exception as e:  # a validator that cannot run must fail the gate, not crash it
            rc = 1
            rep.append(f"results/: per-commit validator crashed: {type(e).__name__}: {e}")
        finally:
            os.chdir(cwd)
        rep.append("results/: per-commit history " + ("ok" if rc == 0 else "FAILED"))
        code = 1 if rc else code
    else:
        bad = _names(repo, mb, "MDR", "results/")
        if bad:
            rep += ["results/ is append-only; changed or removed:", *bad]
            code = 1
        else:
            rep.append("results/: append-only ok")

    stamps = _names(repo, mb, "A", *STAMP_PATHSPECS)
    pointers, why = manifested_raw(repo, stamps)
    if pointers:
        stamps = [f for f in stamps if f not in pointers]
        rep += why or [f"stamps: {len(pointers)} hash-manifested raw file(s) match a committed sha256 manifest"]
        code = 1 if why else code
    if stamps:
        v, groups, cwd = _validator(), {}, os.getcwd()
        os.chdir(repo)
        try:
            for f in stamps:
                groups.setdefault(v.stamp_of(Path(f))[0], []).append(f)
            rc = max([v.main(["--data-commits-ok", *fs]) for fs in groups.values()])
            rep.append(f"stamps: {len(stamps)} file(s) in {len(groups)} batch(es): " + ("ok" if rc == 0 else "FAILED"))
        except Exception as e:  # an unreadable stamped file must fail the gate, not crash it
            rc = 1
            rep.append(f"stamps: validator crashed: {type(e).__name__}: {e} (file: {f})")
        finally:
            os.chdir(cwd)
        code = 1 if rc else code
    elif not pointers:
        rep.append("stamps: no stamped result added")

    if not ci:
        changed = _names(repo, mb, "AMR", "*")
        tests = affected_tests(repo, changed)
        if run_tests and tests:
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests], cwd=repo)
            rep.append(f"tests: {len(tests)} affected file(s): " + ("ok" if r.returncode == 0 else "FAILED"))
            code = 1 if r.returncode else code
        else:
            rep.append(f"tests: {len(tests)} affected file(s) (heuristic: changed tests + test_<module>.py; CI runs or reuses the full suite)")
        rep += forecast(repo, manifest, upstream)
    return code, rep


def install_hook(repo=ROOT):
    repo = Path(repo)
    hook = Path(_git(repo, "rev-parse", "--git-path", "hooks/pre-push").strip())
    hook = hook if hook.is_absolute() else repo / hook
    hook.parent.mkdir(parents=True, exist_ok=True)
    line = 'cd "$(git rev-parse --show-toplevel)" && python scripts/ci/precheck.py || exit 1\n'
    text = hook.read_text() if hook.exists() else "#!/bin/sh\n"
    if "precheck.py" not in text:
        hook.write_text(text + line, newline="\n")
    hook.chmod(0o755)
    return hook


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base")
    ap.add_argument("--upstream")
    ap.add_argument("--no-tests", action="store_true")
    ap.add_argument("--ci", action="store_true")
    ap.add_argument("--install-hook", action="store_true")
    a = ap.parse_args(argv)
    if a.install_hook:
        print(f"installed {install_hook()}")
        return 0
    base = a.base
    if not base:
        name = os.environ.get("GITHUB_BASE_REF") or ("phase-r3-fixes" if _git(ROOT, "rev-parse", "--verify", "-q", "origin/phase-r3-fixes", check=False).strip() else "main")
        base = f"origin/{name}" if _git(ROOT, "rev-parse", "--verify", "-q", f"origin/{name}", check=False).strip() else name
    up = a.upstream or (_git(ROOT, "rev-parse", "--abbrev-ref", "@{upstream}", check=False).strip() or None)
    code, rep = run(ROOT, base, upstream=up, run_tests=not a.no_tests, ci=a.ci)
    print("\n".join(rep))
    print("PRECHECK " + ("FAILED" if code else "OK"))
    return code


if __name__ == "__main__":
    sys.exit(main())
