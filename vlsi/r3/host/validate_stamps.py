"""Stamp validator: every output of a batch carries git_sha == HEAD and one batch_nonce.

    python -m vlsi.r3.host.validate_stamps [--data-commits-ok] FILE...
    python -m vlsi.r3.host.validate_stamps --manifest          # RC-R3-5: every raw present, its hash the recorded one
    python -m vlsi.r3.host.validate_stamps --close VERIFY.json # RC-R3-5: phase close, the re-analysis of every raw at HEAD

A .json file is stamped at its top level; a .jsonl file on its first record, and any record carrying a
batch_nonce must carry the batch's. Strict by default. --data-commits-ok (intermediate stamps only) also accepts a
stamp older than HEAD when every path changed since it is data or prose (RC-R3-10: results/**, vlsi/reports/**,
docs/**/*.md, current_state.md); any code, RTL, constraint, test or config path still fails. Under results/ and
vlsi/reports/ only DATA_EXT files count as data (RC-R3-10-note-1: a .py/.tcl/.sv/.sh/.ps1 there fails), and any
symlink, submodule or file-mode change (git diff --raw) fails. Phase close stays strict.

    python -m vlsi.r3.host.validate_stamps --pr-history BASE   # RC-R3-13: no results/ file deleted or edited in any commit

RC-R3-13 (C-32) retires a result without deleting it. A record in results/retired/*.json is either
"superseded" (the stale stamp stays; the record names its sha256 and a replacement stamped on a later commit, which
excuses its age and nothing else) or "withdrawn" (paths that left the tree, a commit that still holds them, and the
owner's disposition URL). --pr-history fails any results/ path deleted or edited in a non-merge commit of BASE..HEAD
unless HEAD holds the same bytes again or a withdrawal record covers it.
Exit 0 only if all PASS.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DATA_PATHS = ("results/", "vlsi/reports/")
ACQUISITION = ("smoke", "leg1", "leg2")     # RC-R3-6: the order of the raw files
MANIFEST = REPO / "results" / "r3" / "drift_raw_manifest.jsonl"


# RC-R3-10-note-1: under a data path only data extensions; .jsonl added because R3 raw legs and the manifest are .jsonl
DATA_EXT = (".json", ".jsonl", ".csv", ".bin", ".npz", ".png", ".svg", ".txt", ".log", ".rpt")
PLAIN_MODES = ("000000", "100644")    # absent, or a regular non-executable file


def after_stamp_ok(path: str) -> bool:
    """RC-R3-10: a path that may change after an intermediate stamp under --data-commits-ok."""
    if path.startswith(DATA_PATHS):
        return path.lower().endswith(DATA_EXT)
    return path == "current_state.md" or (path.startswith("docs/") and path.endswith(".md"))


def mode_ok(old: str, new: str) -> bool:
    """RC-R3-10-note-1: no symlink, submodule, executable bit or mode flip may ride a data commit."""
    return old in PLAIN_MODES and new in PLAIN_MODES


def changed_since(sha: str) -> list[tuple[str, str, str]]:
    """(old mode, new mode, path) for every path changed sha..HEAD; --no-renames so a rename lists its source too."""
    # -z raw is NUL tokens: ':old new a b S', path (R/C: src, dst). Walk tokens; a path may itself start with ':'
    tok, out, i = _git("diff", "--no-renames", "--raw", "-z", sha, "HEAD", "--").strip("\0").split("\0"), [], 0
    while i < len(tok) and tok[i]:
        meta = tok[i].lstrip(":").split()
        n = 2 if meta[-1][:1] in "RC" else 1
        out.append((meta[0], meta[1], tok[i + n]))     # a detected rename would keep its target only
        i += n + 1
    return out


VOID_LOG = REPO / "results" / "r3" / "void" / "void_log.jsonl"     # RC-R3-8: append-only; a listed file always FAILs


def _git(*a: str) -> str:
    """Fail closed (RC-R3-8): a failed git call raises, never reads as an empty answer."""
    r = subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"git {a[0]} failed, rc {r.returncode}: {r.stderr.strip()[:200]}")
    return r.stdout.strip()


def void_hashes(log: Path | None = None) -> dict:
    """sha256 -> cause, from the void log. By content, so a copy outside void/ is still void."""
    p = log or VOID_LOG
    rows = [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]  # missing log raises
    return {r["sha256"]: r["cause"] for r in rows}


def stamp_of(path: Path) -> tuple[str | None, str | None, list[str]]:
    """(git_sha, batch_nonce, problems)"""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        recs = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
        if not recs:
            return None, None, ["empty"]
        head = recs[0]
        other = {r["batch_nonce"] for r in recs if "batch_nonce" in r} - {head.get("batch_nonce")}
        return head.get("git_sha"), head.get("batch_nonce"), [f"records of another batch {sorted(other)}"] if other else []
    head = json.loads(text)
    return head.get("git_sha"), head.get("batch_nonce"), []


def _is_sha(sha) -> bool:
    return isinstance(sha, str) and len(sha) == 40 and not set(sha) - set("0123456789abcdef")


def _is_ancestor(sha: str) -> bool:
    """git merge-base --is-ancestor: rc 0 yes, 1 no; anything else (unknown commit) fails closed."""
    r = subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=REPO, capture_output=True, text=True)
    if r.returncode not in (0, 1):
        raise RuntimeError(f"git merge-base failed, rc {r.returncode}: {r.stderr.strip()[:200]}")
    return r.returncode == 0


def _ancestor_or_problem(sha: str, why: list) -> bool:
    try:
        if _is_ancestor(sha):
            return True
        why.append(f"git_sha {sha[:10]} is not an ancestor of HEAD")
    except RuntimeError as exc:
        why.append(f"git_sha {sha[:10]}: {exc}")
    return False


KINDS = {"superseded": ("file", "sha256", "superseded_by", "reason"),
         "withdrawn": ("paths", "kept_at", "authority", "reason")}


def retired_records(kind: str) -> list[dict]:
    """RC-R3-13: results/retired/*.json at REPO. A record of another kind or missing a field fails closed."""
    out = []
    for f in sorted((REPO / "results" / "retired").glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        if r.get("kind") not in KINDS or any(k not in r for k in KINDS[r["kind"]]):
            raise ValueError(f"{rel(f)}: a retired record needs kind in {sorted(KINDS)} and its fields")
        if r["kind"] == kind:
            out.append(r)
    return out


def _newer(rec: dict, path: Path, sha: str, void: dict) -> str | None:
    repl = REPO / rec["superseded_by"]
    if not repl.is_file():
        return None                 # "exists" owns that case
    new = stamp_of(repl)[0]
    try:
        later = _is_sha(new) and new != sha and _is_ancestor_of(sha, new)
    except RuntimeError as exc:
        return f"replacement {rec['superseded_by']}: {exc}"
    return None if later else f"replacement {rec['superseded_by']} is not stamped on a later commit than {sha[:10]}"


def _place(rec: dict, path: Path, sha: str, void: dict) -> str | None:
    """The replacement is a stamped, non-void result under results/ (no ../, no config file)."""
    repl = (REPO / rec["superseded_by"]).resolve()
    if not repl.is_file():
        return None                 # "exists" owns that case
    if not repl.is_relative_to((REPO / "results").resolve()) or sha256_of(repl) in void or not stamp_of(repl)[1]:
        return f"replacement {rec['superseded_by']} is not a stamped, non-void file under results/"
    return None


SUPERSEDE_CHECKS = {      # RC-R3-13: each one alone must hold; the tests drop one at a time
    "hash": lambda rec, path, sha, void: None if rec["sha256"] in eol_hashes(path) else f"superseded record sha256 {rec['sha256'][:12]} is not this file's",
    "exists": lambda rec, path, sha, void: None if (REPO / rec["superseded_by"]).is_file() else f"replacement {rec['superseded_by']} is missing",
    "newer": _newer,
    "place": _place,
}


def _is_ancestor_of(old: str, new: str) -> bool:
    r = subprocess.run(["git", "merge-base", "--is-ancestor", old, new], cwd=REPO, capture_output=True, text=True)
    if r.returncode not in (0, 1):
        raise RuntimeError(f"git merge-base failed, rc {r.returncode}: {r.stderr.strip()[:200]}")
    return r.returncode == 0


def supersession(path: Path, sha: str, void: dict) -> tuple[dict | None, list[str]]:
    """(the record for this path or None, its problems). Only a record with no problems excuses a stamp's age.
    shortcut: records are read from the working tree, so an uncommitted record counts locally; CI checks out HEAD."""
    recs = [r for r in retired_records("superseded") if r["file"] == rel(path)]
    if not recs:
        return None, []
    return recs[0], [w for f in SUPERSEDE_CHECKS.values() if (w := f(recs[0], path, sha, void))]


def check(paths: list[Path], data_commits_ok: bool = False, void_log: Path | None = None, strict_head: bool = False) -> list[dict]:
    """strict_head (phase close): a supersession record never excuses a stamp's age; git_sha must equal HEAD."""
    head, out, nonces, void = _git("rev-parse", "HEAD"), [], {}, void_hashes(void_log)
    if len(head) != 40 or set(head) - set("0123456789abcdef"):
        raise RuntimeError(f"git HEAD {head!r} is not a 40-hex SHA")
    for p in paths:
        sha, nonce, why = stamp_of(p)
        why, h = list(why), sha256_of(p)
        if h in void:
            why.append(f"void: {void[h]}")
        if not sha:
            why.append("no git_sha")
        elif not _is_sha(sha):
            why.append(f"git_sha {str(sha)[:20]!r} is not a 40-hex SHA")
        elif sha != head and not strict_head and (sup := supersession(p, sha, void))[0]:
            why += sup[1]
            _ancestor_or_problem(sha, why)
        elif sha != head:
            if not data_commits_ok:
                why.append(f"git_sha {sha[:10]} != HEAD {head[:10]}")
            elif _ancestor_or_problem(sha, why):
                changed = changed_since(sha)
                code = [c for o, n, c in changed if not after_stamp_ok(c)]
                modes = [c for o, n, c in changed if not mode_ok(o, n)]
                if code or not changed:
                    why.append(f"git_sha {sha[:10]} is stale: {len(code)} non-data paths changed since")
                if modes:
                    why.append(f"git_sha {sha[:10]} is stale: {len(modes)} symlink/mode changes since: {modes[:3]}")
        if not nonce:
            why.append("no batch_nonce")
        else:
            nonces.setdefault(nonce, []).append(p)
        rec = supersession(p, sha, void)[0] if _is_sha(sha) and sha != head and not strict_head else None
        out.append({"file": str(p), "git_sha": sha, "batch_nonce": nonce, "problems": why,
                    "superseded_by": rec and rec["superseded_by"]})
    if len(nonces) > 1:
        for r in out:
            r["problems"].append(f"{len(nonces)} batch_nonces in one batch")
    return out


_git_ok = _git           # the manifest checks' name for it: a git failure must not read as "nothing changed"


def acquisition_name(raw: Path) -> str | None:
    with open(raw, encoding="utf-8") as f:
        first = json.loads(f.readline() or "{}")
    return "smoke" if first.get("smoke") else f"leg{first['leg']}" if "leg" in first else None


def uncommitted(paths: list[Path]) -> list[str]:
    """Untracked paths: the history check can only protect what git already holds."""
    return [rel(p) for p in paths if not _git_ok("ls-files", "--", rel(p))]


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def eol_hashes(path: Path) -> set[str]:
    """RC-R3-13-note-3: a .json result's sha256 in its LF and its CRLF form, so a superseded record taken on a Windows
    (autocrlf) checkout holds on CI's LF checkout and back. Other files (raw .jsonl, manifests) stay exact bytes."""
    b = path.read_bytes()
    if path.suffix != ".json":
        return {hashlib.sha256(b).hexdigest()}
    lf = b.replace(b"\r\n", b"\n")
    return {hashlib.sha256(lf).hexdigest(), hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest()}


def rel(path: Path) -> str:
    p = path.resolve()
    return p.relative_to(REPO).as_posix() if p.is_relative_to(REPO) else str(p)


def manifest_rows(manifest: Path | None = None) -> list[dict]:
    m = manifest or MANIFEST
    return [json.loads(ln) for ln in m.read_text(encoding="utf-8").splitlines() if ln.strip()] if m.exists() else []


def append_manifest(raw: Path, verdict: str, manifest: Path | None = None) -> dict:
    """Record a raw file's hash, once. Seen again, the hash and verdict must be the recorded ones: ValueError if not."""
    m = manifest or MANIFEST
    git_sha, nonce, why = stamp_of(raw)
    if not git_sha or not nonce or why:
        raise ValueError(f"{raw}: not stamped with one acquisition SHA and nonce")
    sha = sha256_of(raw)
    for r in manifest_rows(m):
        if r["file"] == rel(raw):
            if r["sha256"] != sha:
                raise ValueError(f"{r['file']}: sha256 {sha[:12]} != recorded {r['sha256'][:12]}")
            if r["verdict"] != verdict:
                raise ValueError(f"{r['file']}: verdict {verdict} != recorded {r['verdict']}")
            return r
    row = {"file": rel(raw), "name": acquisition_name(raw), "sha256": sha, "git_sha": git_sha, "batch_nonce": nonce, "verdict": verdict}
    with open(m, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row) + "\n")
        f.flush()
        os.fsync(f.fileno())
    return row


def append_only_problems(versions: list[str]) -> list[str]:
    """Each version of the manifest must start with all of the one before it."""
    out = []
    for a, b in zip(versions, versions[1:]):
        x, y = a.splitlines(), b.splitlines()
        if y[:len(x)] != x:
            out.append("manifest rewritten: a later version does not start with the earlier one")
    return out


def sequence_problems(rows: list[dict], complete: bool) -> list[str]:
    """Smoke, leg 1, leg 2, each after a PASS. Complete: all three, or stopped at a verdict that was not a PASS."""
    names = [r.get("name") for r in rows]
    out = [] if names == list(ACQUISITION[:len(names)]) else [f"acquisition order {names}, must follow {list(ACQUISITION)}"]
    out += [f"{r['file']}: {r['verdict']} stops the run, but a later raw follows" for r in rows[:-1] if r["verdict"] != "PASS"]
    if complete and rows and rows[-1]["verdict"] == "PASS" and len(rows) < len(ACQUISITION):
        out.append(f"run incomplete: {names} PASS, no {ACQUISITION[len(rows)]}")
    return out


def check_manifest(manifest: Path | None = None, complete: bool = False) -> list[str]:
    """Every raw present and listed, hash and stamp as recorded, in order, one batch, only data commits across the acquisition."""
    m = manifest or MANIFEST
    rows, why = manifest_rows(m), []
    if not rows:
        return [f"manifest {m} empty or missing"]
    if len({r["file"] for r in rows}) != len(rows):
        why.append("a raw file is listed twice")
    for r in rows:
        raw = REPO / r["file"]
        if not raw.exists():
            why.append(f"{r['file']}: raw file missing")
            continue
        if sha256_of(raw) != r["sha256"]:
            why.append(f"{r['file']}: sha256 {sha256_of(raw)[:12]} != manifest {r['sha256'][:12]}")
        if stamp_of(raw)[:2] != (r["git_sha"], r["batch_nonce"]) or acquisition_name(raw) != r.get("name"):
            why.append(f"{r['file']}: its stamp is not the manifest's")
    if len({r["batch_nonce"] for r in rows}) > 1:
        why.append("more than one batch_nonce across the acquisition")
    why += sequence_problems(rows, complete)
    in_repo = m.resolve().is_relative_to(REPO)
    raw_dir = REPO / "vlsi" / "reports" if in_repo else m.parent
    listed = {(REPO / r["file"]).resolve() for r in rows}
    for pat in ("r3_drift_smoke_*.jsonl", "r3_drift_leg?_*.jsonl"):
        why += [f"{rel(p)}: raw on disk, not in the manifest" for p in sorted(raw_dir.glob(pat)) if p.resolve() not in listed]
    shas = [r["git_sha"] for r in rows]
    try:
        for a, b in zip(shas, shas[1:]):
            code = [c for c in _git_ok("diff", "--name-only", a, b).splitlines() if not c.startswith(DATA_PATHS)]
            if code:
                why.append(f"{len(code)} non-data paths changed between acquisitions {a[:10]} and {b[:10]}")
        if in_repo:
            path = rel(m)
            commits = _git_ok("log", "--reverse", "--format=%H", "--", path).splitlines()
            why += append_only_problems([_git_ok("show", f"{c}:{path}") for c in commits] + [m.read_text(encoding="utf-8")])
    except RuntimeError as exc:
        why.append(str(exc))
    return why


def check_close(verify: Path, manifest: Path | None = None) -> list[str]:
    """Phase close: the re-analysis is stamped at HEAD, covers every raw once, on the recorded bytes and to the same verdict."""
    m = manifest or MANIFEST
    why = list(check([verify], strict_head=True)[0]["problems"]) + check_manifest(m, complete=True)
    v = json.loads(verify.read_text(encoding="utf-8"))
    if m.exists() and v.get("manifest_sha256") != sha256_of(m):
        why.append("re-analysis was not run on this manifest")
    try:
        if m.resolve().is_relative_to(REPO) and (not _git_ok("ls-files", "--", rel(m)) or _git_ok("status", "--porcelain", "--", rel(m))):
            why.append("manifest not committed")
    except RuntimeError as exc:
        why.append(str(exc))
    done = {e["file"]: e for e in v.get("raw", [])}
    rows = manifest_rows(m)
    why += [f"{f}: re-analysed but not in the manifest" for f in sorted(set(done) - {r["file"] for r in rows})]
    for r in rows:
        e = done.get(r["file"])
        if e is None:
            why.append(f"{r['file']}: not re-analysed")
        elif e.get("sha256") != r["sha256"]:
            why.append(f"{r['file']}: re-analysed other bytes than the manifest's")
        elif e.get("verdict_closing") != r["verdict"]:
            why.append(f"{r['file']}: verdict {e.get('verdict_closing')} at close, {r['verdict']} at acquisition")
    return why


def _blob(rev: str, path: str) -> str | None:
    """'<mode> <blob>' of path at rev, or None: the mode counts, so a chmod is an edit."""
    out = _git("ls-tree", "-z", "--full-tree", rev, "--", path).strip("\0")
    return " ".join(out.split("\t", 1)[0].split()[::2]) if out else None


AUTHORITY = "https://github.com/V1702/hw-zerotrust-iot/"


def _kept(rec: dict, path: str, before: str) -> str | None:
    k = rec["kept_at"]
    if not _is_sha(k) or not _is_ancestor_of(k, "HEAD") or _blob(k, path) != before:
        return f"{str(k)[:10]} is not a 40-hex ancestor of HEAD holding it"
    return None


WITHDRAW_CHECKS = {      # RC-R3-13: each one alone must hold; the tests drop one at a time
    "covers": lambda rec, path, before: None if any(q.rstrip("/") != "results" and (path == q or (q.endswith("/") and path.startswith(q))) for q in rec["paths"]) else "not named",
    "kept": _kept,
    "authority": lambda rec, path, before: None if str(rec["authority"]).startswith(AUTHORITY) else "no owner disposition URL of this repository",
    "gone": lambda rec, path, before: None if _blob("HEAD", path) is None else "still in the tree: a withdrawal never excuses an edit",
}


def _touched(c: str, parents: list[str]) -> list[str]:
    """results/ paths deleted, edited or retyped by commit c against its first (the PR's) parent. In a merge, a path
    is excused only where the result is another parent's change: its bytes, or a deletion of a file the merge base had."""
    out = _git("diff-tree", "--no-commit-id", "-r", "-z", "--no-renames", "--name-only", "--diff-filter=DMT",
               parents[0], c, "--", "results/") if parents else ""
    paths = [p for p in out.split("\0") if p]
    for other in parents[1:]:
        mb = _git("merge-base", parents[0], other)
        paths = [p for p in paths if not (_blob(c, p) == _blob(other, p) and (_blob(c, p) is not None or _blob(mb, p) is not None))]
    return paths


def pr_history_problems(base: str) -> list[str]:
    """RC-R3-13: every results/ path deleted or edited in a non-merge commit of base..HEAD is back unchanged or withdrawn."""
    why, recs, first = [], retired_records("withdrawn"), {}
    for line in _git("rev-list", "--parents", "--reverse", f"{base}..HEAD").splitlines():
        c, *parents = line.split()
        for path in _touched(c, parents):
            first.setdefault(path, (c, _blob(parents[0], path)))     # the bytes before the range first touched it
    for path, (c, before) in first.items():
        if before is not None and _blob("HEAD", path) == before:
            continue
        if before is None or not any(all(f(r, path, before) is None for f in WITHDRAW_CHECKS.values()) for r in recs):
            why.append(f"{path}: deleted or edited in {c[:10]}, not restored byte-identical and no valid withdrawal record")
    return why


def main(argv: list[str]) -> int:
    if argv[:1] == ["--pr-history"]:
        why = pr_history_problems(argv[1])
        for w in why:
            print("FAIL", w)
        print("VALIDATOR", "FAIL" if why else "PASS")
        return 1 if why else 0
    if argv[:1] in (["--manifest"], ["--close"]):
        why = check_manifest() if argv[0] == "--manifest" else check_close(Path(argv[1]))
        for w in why:
            print("FAIL", w)
        for r in manifest_rows():
            print("ROW", r["file"], r["sha256"], r["git_sha"][:10], r["batch_nonce"], r["verdict"])
        print("VALIDATOR", "FAIL" if why else "PASS")
        return 1 if why else 0
    ok_data = "--data-commits-ok" in argv
    res = check([Path(a) for a in argv if a != "--data-commits-ok"], ok_data)
    for r in res:
        print(("FAIL" if r["problems"] else "PASS"), r["file"], (r["git_sha"] or "-")[:10], r["batch_nonce"] or "-", "; ".join(r["problems"]))
    good = bool(res) and not any(r["problems"] for r in res)
    print("VALIDATOR", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
