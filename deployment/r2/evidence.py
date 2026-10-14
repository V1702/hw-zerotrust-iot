"""Evidence stamping for the final batch: ONE helper every stage output passes through.

    python -m deployment.r2.evidence stamp    <dir> --since <epoch> --nonce <hex>
    python -m deployment.r2.evidence validate <dir> --nonce <hex>

stamp: every *.json under <dir> (recursive) that is not stamped yet gets
    evidence = {git_sha: HEAD (full), clean: <tree clean>, batch_nonce: <nonce>}
It REFUSES (exit 1) a file older than --since (a stale copy, not this stage's output),
a file whose producer recorded a git_sha that is not HEAD (incl. "unknown"/null), and
a dirty tree. validate: EVERY *.json under <dir> must carry evidence.git_sha == HEAD,
evidence.clean == true and evidence.batch_nonce == --nonce; anything else (missing
field, other SHA, other nonce, unparsable JSON) fails the batch (exit 1).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PRODUCER_SHA_KEYS = ("git_sha", "golden_sha")


def head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True,
                          text=True, check=True).stdout.strip()


def clean() -> bool:
    return subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO,
                          capture_output=True, text=True, check=True).stdout.strip() == ""


def _sha_ok(v, full: str) -> bool:
    return isinstance(v, str) and len(v) >= 7 and full.startswith(v)


def _producer_shas(d) -> list:
    """Every producer-recorded SHA at the top level of a stage JSON."""
    if not isinstance(d, dict):
        return []
    out = [d[k] for k in PRODUCER_SHA_KEYS if k in d]
    g = d.get("git")
    if isinstance(g, dict) and "sha" in g:
        out.append(g["sha"])
    return out


def files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.json") if p.is_file())


def stamp(root: Path, since: float, nonce: str, full: str | None = None,
          is_clean: bool | None = None) -> list[str]:
    full = full or head()
    is_clean = clean() if is_clean is None else is_clean
    errs: list[str] = []
    if not is_clean:
        return [f"tree is dirty at stamp time ({root})"]
    for p in files(root):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:                               # noqa: BLE001 -- reported
            errs.append(f"{p}: unparsable ({exc})")
            continue
        if isinstance(d, dict) and "evidence" in d:
            continue                                           # an earlier stage's file
        if p.stat().st_mtime < since:
            errs.append(f"{p}: older than this stage's start (stale copy?)")
            continue
        bad = [v for v in _producer_shas(d) if not _sha_ok(v, full)]
        if bad:
            errs.append(f"{p}: producer git_sha {bad} is not HEAD {full[:12]}")
            continue
        if not isinstance(d, dict):
            errs.append(f"{p}: top level is not an object")
            continue
        d["evidence"] = {"git_sha": full, "clean": is_clean, "batch_nonce": nonce}
        p.write_text(json.dumps(d, indent=1, default=str), encoding="utf-8")
    return errs


def validate(root: Path, nonce: str, full: str | None = None) -> dict:
    full, bad, n = full or head(), [], 0
    for p in files(root):
        n += 1
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:                               # noqa: BLE001 -- reported
            bad.append({"file": str(p.relative_to(root)), "why": f"unparsable: {exc}"})
            continue
        e = d.get("evidence") if isinstance(d, dict) else None
        why = []
        if not isinstance(e, dict):
            why.append("no evidence block")
        else:
            if e.get("git_sha") != full:
                why.append(f"git_sha {e.get('git_sha')!r} != HEAD")
            if e.get("clean") is not True:
                why.append("clean != true")
            if e.get("batch_nonce") != nonce:
                why.append(f"batch_nonce {e.get('batch_nonce')!r} != this run's")
        why += [f"producer git_sha {v!r} != HEAD" for v in _producer_shas(d)
                if not _sha_ok(v, full)]
        if why:
            bad.append({"file": str(p.relative_to(root)), "why": "; ".join(why)})
    return {"head": full, "nonce": nonce, "files_checked": n, "bad": bad,
            "pass": n > 0 and not bad}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["stamp", "validate"])
    ap.add_argument("dir")
    ap.add_argument("--nonce", required=True)
    ap.add_argument("--since", type=float, default=0.0)
    ap.add_argument("--report")
    a = ap.parse_args(argv)
    root = Path(a.dir)
    if a.mode == "stamp":
        errs = stamp(root, a.since, a.nonce)
        for e in errs:
            print("STAMP REFUSED:", e, file=sys.stderr)
        return 1 if errs else 0
    r = validate(root, a.nonce)
    if a.report:
        Path(a.report).write_text(json.dumps(r, indent=1), encoding="utf-8")
    print(json.dumps({k: r[k] for k in ("files_checked", "pass")} | {"bad": r["bad"][:20]},
                     indent=1))
    return 0 if r["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
