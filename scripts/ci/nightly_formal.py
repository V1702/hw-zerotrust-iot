#!/usr/bin/env python3
"""C-03 nightly formal gate.

Reads one formal_r3.json per mutation (written by nightly-formal.sh) and judges them with
verify_r3.stage_formal, so the PASS/FAIL rules, FORMAL tier strings and abstraction notes are
the verify batch's own, not a copy. Writes nothing under results/ (append-only, owner-stamped).

    nightly_formal.py --list              the mutation names, one per line
    nightly_formal.py --dir D             judge D/<mutation>.json (+ D/<mutation>.secs); exit 1 on any non-PASS
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import verify_r3  # noqa: E402


def mutants() -> list[str]:
    """The mutation names stage_formal runs, in its order ("none" first)."""
    seen: list[str] = []
    real, verify_r3.run_formal = verify_r3.run_formal, lambda m: seen.append(m) or {}
    try:
        verify_r3.stage_formal(Path(tempfile.gettempdir()))
    finally:
        verify_r3.run_formal = real
    return seen


def _load(d: Path, m: str) -> dict:
    try:
        r = json.loads((d / f"{m}.json").read_text())
    except (OSError, ValueError) as e:
        return {"error": f"{m}.json: {type(e).__name__}"}
    return r if isinstance(r, dict) else {"error": f"{m}.json: not an object"}


def evaluate(d: Path) -> list[dict]:
    d = Path(d)
    runs = {m: _load(d, m) for m in mutants()}
    real, verify_r3.run_formal = verify_r3.run_formal, lambda m: runs[m]
    try:
        with tempfile.TemporaryDirectory() as raw:
            lines = verify_r3.stage_formal(Path(raw))
    finally:
        verify_r3.run_formal = real
    # a run that produced no JSON must fail by name, not only through whatever line it feeds
    lines += [verify_r3.line(f"run_{m}", "formal_r3.json produced", r["error"], False, "FORMAL")
              for m, r in runs.items() if "error" in r]
    return lines


def failed(lines: list[dict]) -> list[dict]:
    return [l for l in lines if l["verdict"] != "PASS"]  # NOT-DONE is not a pass


def timing(d: Path) -> dict:
    per = {p.stem: int(p.read_text().strip()) for p in sorted(Path(d).glob("*.secs"))}
    return {"total_secs": sum(per.values()), "per_run": per}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", type=Path)
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list:
        print("\n".join(mutants()))
        return 0
    if not a.dir:
        ap.error("--dir or --list")
    lines = evaluate(a.dir)
    bad = failed(lines)
    rep = {"lines": lines, "failed": [l["name"] for l in bad], "timing": timing(a.dir),
           "note": "GitHub-runner wall time: a cost figure, not a design figure"}
    (a.dir / "report.json").write_text(json.dumps(rep, indent=1))
    for l in lines:
        print(f"{l['verdict']:8} {l['tier']:28} {l['name']}")
    print(f"\n{len(lines) - len(bad)}/{len(lines)} lines PASS; timing {rep['timing']['total_secs']} s")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
