"""Preflight: does this host have everything the LIVE PATH needs? (P4.6 / F5.)

THE DEFECT THIS CLOSES
======================
A fresh checkout cannot run the live path, and **nothing said so**. ``certs/``
is entirely gitignored, the 94 REAL captures are untracked, the queue sqlite is
gitignored, and four deployment values live only in the registry hive. Each
absence failed obscurely, three layers down, at whichever call site touched it
first — a missing trust anchor as a TLS error, a missing DB as a dashboard 500,
an unpromoted flag as false positives P2b had already fixed.

So: **fail loudly, name what is missing, and say how to get it back.**

    python tools/preflight.py                 # check this host
    python tools/preflight.py --json          # machine-readable
    python tools/preflight.py --root <dir>    # check a DIFFERENT tree

Exit 0 when every artefact is present, **1 when any is missing**.

WHY IT READS A MANIFEST INSTEAD OF HARD-CODING THE LIST
=======================================================
``deployment/live_path_manifest.yaml`` is the single source of truth for both
the documentation and this check, so the list and the check cannot drift apart.
A documented dependency that nothing verifies is exactly how F5 happened.

THE ``--root`` FLAG IS NOT A CONVENIENCE
========================================
It is how this check gets **proved**. §4.8's ``enqueue()`` reported 0
quarantines and read as a clean result because it had no producer; a preflight
that has never returned a failure is the same defect. ``--root`` lets a
deliberately-incomplete tree be checked, so the failure path is exercised
**without moving the real certificates or the irreplaceable captures**.

Environment variables are always read from the real host (and from the
**registry hive**, not the process block — ``setx`` does not reach a running
shell), because there is no such thing as a scratch copy of a hive.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

MANIFEST = REPO / "deployment" / "live_path_manifest.yaml"


def load_manifest(path: Path | None = None) -> dict:
    import yaml

    src = path or MANIFEST
    if not src.exists():
        raise FileNotFoundError(
            f"the manifest itself is missing: {src}. Without it this check "
            f"cannot know what to look for, which is worse than F5.")
    return yaml.safe_load(src.read_text(encoding="utf-8"))


def _check_artefact(entry: dict, root: Path) -> dict:
    target = root / entry["path"]
    present = target.exists()
    detail = ""

    if present and entry.get("kind") == "dir":
        # A directory that exists but is empty is not a present artefact. The
        # 94 captures are the case that matters: an empty p2_fp_runs/ would
        # pass an exists() check and then produce a census of 0 admissible
        # captures, which reads as a corpus problem rather than a missing one.
        n = len(list(target.glob("*.csv")))
        minimum = entry.get("min_files", 1)
        if n < minimum:
            present = False
            detail = f"present but holds {n} CSVs, expected at least {minimum}"

    return {
        "id": entry["id"],
        "path": entry["path"],
        "class": entry["class"],
        "present": present,
        "what": " ".join(entry.get("what", "").split()),
        "required_for": " ".join(str(entry.get("required_for", "")).split()),
        "regenerate": " ".join(str(entry.get("regenerate", "")).split()),
        "detail": detail,
        "secret": bool(entry.get("secret")),
    }


def _check_env(entry: dict) -> dict:
    from core.config.hive import flag_state

    st = flag_state(entry["id"])
    # PROMOTED is the question, not in_effect: a value that governs only this
    # process is not a value the host has. The process reading is carried
    # alongside so the setx trap is visible rather than confusing.
    promoted = st["promoted"]
    expected = str(entry["expected"])
    return {
        "id": entry["id"],
        "class": entry["class"],
        "present": promoted == expected,
        "promoted": promoted,
        "in_effect": st["in_effect"],
        "expected": expected,
        "what": " ".join(entry.get("what", "").split()),
        "required_for": " ".join(str(entry.get("required_for", "")).split()),
        "regenerate": entry.get("regenerate", ""),
        "detail": ("" if promoted == expected else
                   f"hive says {promoted!r}, expected {expected!r}"
                   + ("  (the process has it but the HIVE does not: setx does "
                      "not reach a running shell, and a new logon would lose "
                      "it)" if st["in_effect"] == expected and not promoted
                      else "")),
    }


def preflight(root: Path | None = None, manifest_path: Path | None = None,
              check_env: bool = True) -> dict:
    """Every manifest entry, checked. Returns the full report."""
    root = Path(root) if root else REPO
    man = load_manifest(manifest_path)

    artefacts = [_check_artefact(e, root) for e in man.get("artefacts", [])]
    env = ([_check_env(e) for e in man.get("environment", [])]
           if check_env else [])

    missing = [c for c in artefacts + env if not c["present"]]
    irreplaceable = [c for c in missing if c["class"] == "IRREPLACEABLE"]

    return {
        "root": str(root),
        "ok": not missing,
        "n_checked": len(artefacts) + len(env),
        "n_missing": len(missing),
        "missing": missing,
        "missing_irreplaceable": [c["id"] for c in irreplaceable],
        "artefacts": artefacts,
        "environment": env,
        "hardware": man.get("hardware", []),
    }


def render(report: dict) -> str:
    lines = [f"preflight: {report['root']}"]
    for c in report["artefacts"] + report["environment"]:
        mark = "OK  " if c["present"] else "MISS"
        lines.append(f"  [{mark}] {c['id']:<24} {c['class']}")
        if not c["present"]:
            if c.get("detail"):
                lines.append(f"         {c['detail']}")
            lines.append(f"         needed for: {c['required_for']}")
            lines.append(f"         regenerate: {c['regenerate']}")

    if report["ok"]:
        lines.append(f"\nPREFLIGHT OK — {report['n_checked']} artefacts present.")
        return "\n".join(lines)

    lines.append(f"\nPREFLIGHT FAILED — {report['n_missing']} of "
                 f"{report['n_checked']} MISSING:")
    for c in report["missing"]:
        lines.append(f"  * {c['id']} ({c['class']}) — {c['what']}")
        lines.append(f"      regenerate: {c['regenerate']}")
    if report["missing_irreplaceable"]:
        lines.append(
            "\n  ONE OR MORE MISSING ARTEFACTS ARE **IRREPLACEABLE**: "
            + ", ".join(report["missing_irreplaceable"])
            + "\n  No command in this repository recreates them. They came "
              "from board time.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=None,
                    help="check a DIFFERENT tree. Exists so the FAILURE path "
                         "can be proved against a deliberately-incomplete "
                         "copy, without touching the real certificates or the "
                         "irreplaceable captures.")
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-env", action="store_true",
                    help="skip the registry-hive checks (a --root tree has no "
                         "environment of its own)")
    args = ap.parse_args(argv)

    report = preflight(
        root=args.root,
        manifest_path=Path(args.manifest) if args.manifest else None,
        check_env=not args.no_env)

    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
