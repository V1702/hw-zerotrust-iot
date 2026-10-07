#!/usr/bin/env python3
"""verify_r2.py -- R2: real PUF binding and the signed, freshness-bound Side-Channel
Health Record (SCHR). NO MOCKS, NO STUBS.

    python verify_r2.py            # the full run (Docker, Linux) -> exit 0 / 1 / 2
    python verify_r2.py --static   # static + freeze checks only  -> INCOMPLETE (2)

Exit codes: 0 PASS, 1 FAIL, 2 INCOMPLETE (no full Docker run, or the tree is not
committed). Tag ``r2`` only on an all-PASS run.

What runs where
  host       the AST scan of core/ + gateway/, the freeze check (docs/schr.md,
             config/r2_schema.yaml, docs/trust_states.md vs the freeze commit), the
             pre-R2 attack against ``git archive d49529b``, and the R1 re-run check
  container  deployment/r2/r2_harness.py, THREE independent times on fresh volumes
             (the real gateway + AI pipeline, a real SoftHSM token, a real
             PostgreSQL), then deployment/r2/r2_restart.py as two separate gateway
             PROCESSES on persistent volumes

Honesty labels (carried per check in the result): device = EMULATOR process with its
own key token (SW-SYNTHETIC origin); PUF = simulated SRAM PUF + fuzzy extractor
(SW-SYNTHETIC); SCHR payload = replayed MEASURED-HW captures; verifier logic =
SW-MEASURED. NOT-DONE is listed in the result, not implied by a PASS.

Writes results/r2/<sha>_<utc>.json (append-only); verify_r2_result.json is a copy.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import verify_r1 as R1                                  # the shared, already-reviewed scan + helpers

REPO = Path(__file__).resolve().parent
FREEZE_COMMIT = "4afae23"
OLD_COMMIT = "d49529b"                                  # the last tree with the nonce-only challenge
AMENDMENTS = "config/r2_amendments.json"
FROZEN = {"schema_yaml": "config/r2_schema.yaml", "spec_md": "docs/schr.md",
          "trust_states_md": "docs/trust_states.md"}
RUNS = 3
AUTH_PATH_FILES = (
    "core/zerotrust/auth_engine.py", "core/zerotrust/identity_manager.py",
    "core/zerotrust/puf_registry.py", "core/zerotrust/schr.py",
    "core/zerotrust/key_hierarchy.py", "core/zerotrust/nonce_store.py",
    "core/zerotrust/r2_store.py", "core/zerotrust/ca_signer.py",
    "core/zerotrust/revocation_ledger.py", "core/zerotrust/trust_state.py",
    "core/hsm/hsm_interface.py", "core/hsm/key_manager.py",
    "gateway/api/routes/auth.py", "gateway/api/routes/schr.py",
    "gateway/api/routes/devices.py", "gateway/api/dependencies.py")
SECURITY_DIRS = ("core/zerotrust", "core/hsm", "gateway/api")
MOCK_NAMES = {"Mock", "MagicMock", "AsyncMock", "PropertyMock", "patch", "monkeypatch"}
#: the seven negatives the R2 brief names, and the harness cases that cover them
SPEC_NEGATIVES = {"replay": "N01", "forged signature": "N02", "stale nonce": "N05",
                  "rolled-back counter": "N07", "unknown device": "N08",
                  "missing SCHR": "N12", "wrong config_digest": "N11"}


def _git(*a: str) -> str:
    return R1.git(*a)


def _h(text: str) -> str:
    """sha256 over the WHOLE text (line endings normalised): unlike
    ``verify_r1.sha256_text`` it does not stop at the R2 marker."""
    return hashlib.sha256(text.replace(chr(13) + chr(10), chr(10)).encode()).hexdigest()


# --------------------------------------------------------------------------- #
# static scan (R1's rules + the R2 additions)
# --------------------------------------------------------------------------- #
def static_scan() -> dict:
    base = R1.static_scan()                              # mock import, bare/Exception swallow,
    hits = list(base["hits"])                            # hasattr-guarded rotate/revoke/isolate/provision
    files = 0
    for root in R1.SCAN_ROOTS:
        for path in sorted((REPO / root).rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            for n in ast.walk(tree):
                if isinstance(n, ast.Name) and n.id in MOCK_NAMES:
                    hits.append({"file": rel, "line": n.lineno, "kind": "mock-name", "name": n.id})
                elif isinstance(n, ast.Attribute) and n.attr in MOCK_NAMES:
                    hits.append({"file": rel, "line": n.lineno, "kind": "mock-attr", "name": n.attr})
                elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                      and n.func.id == "hasattr"
                      and any(rel.startswith(d + "/") for d in SECURITY_DIRS)):
                    hits.append({"file": rel, "line": n.lineno,
                                 "kind": "hasattr-in-security-code"})
                elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                      and n.func.id == "getattr" and len(n.args) == 3
                      and isinstance(n.args[2], ast.Lambda)
                      and any(rel.startswith(d + "/") for d in SECURITY_DIRS)):
                    # getattr(x, "name", lambda: fallback)(...): a probe that silently
                    # substitutes a fallback for a missing security call
                    hits.append({"file": rel, "line": n.lineno,
                                 "kind": "getattr-with-fallback-call-in-security-code"})
            files += 1
    for rel in AUTH_PATH_FILES:
        for i, line in enumerate((REPO / rel).read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\bstub\b|dev stub", line, re.I):
                hits.append({"file": rel, "line": i, "kind": "stub-string-on-auth-path",
                             "text": line.strip()[:100]})
    return {"pass": not hits, "files_scanned": files, "hits": hits,
            "rules": base["rules"] + [
                "no Mock/MagicMock/patch/monkeypatch identifier in core/ or gateway/",
                "no hasattr() and no getattr(x, name, <lambda fallback>) in core/zerotrust, "
                "core/hsm, gateway/api",
                "no 'stub' string anywhere in the auth-path files",
                "no silent except (R1 rule: bare except, or `except Exception` whose "
                "body is only pass/continue/return None)"],
            "auth_path_files": list(AUTH_PATH_FILES)}


# --------------------------------------------------------------------------- #
# freeze
# --------------------------------------------------------------------------- #
def freeze_check() -> dict:
    out: dict = {"freeze_commit": FREEZE_COMMIT, "files": {}}
    rec = json.loads((REPO / AMENDMENTS).read_text(encoding="utf-8"))
    amended_files = {f for a in rec["amendments"] for f in a["files"]}
    ok = True
    for key, rel in FROZEN.items():
        now = R1.sha256_text((REPO / rel).read_text(encoding="utf-8")) if key != "trust_states_md" \
            else hashlib.sha256((REPO / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
                                .encode()).hexdigest()
        then_text = _git("show", f"{FREEZE_COMMIT}:{rel}")
        then = R1.sha256_text(then_text) if key != "trust_states_md" else hashlib.sha256(
            then_text.replace("\r\n", "\n").encode()).hexdigest()
        unchanged = now == then
        recorded = rel in amended_files
        out["files"][key] = {"path": rel, "sha256_now": now, "sha256_at_freeze": then,
                             "unchanged_since_freeze": unchanged,
                             "changed_and_recorded_as_amendment": (not unchanged) and recorded}
        ok &= unchanged or recorded
    out["amendments"] = rec["amendments"]
    out["amendments_all_found_before_any_run"] = all(
        a.get("chosen_after_seeing_data") is False for a in rec["amendments"])
    out["frozen_at"] = _git("log", "--format=%h %cI", "-1", FREEZE_COMMIT).strip()
    out["pass"] = bool(ok)
    return out


# --------------------------------------------------------------------------- #
# the pre-R2 attack, against the pre-R2 tree
# --------------------------------------------------------------------------- #
def old_attack() -> dict:
    with tempfile.TemporaryDirectory(prefix="r2_old_") as td:
        tar = Path(td) / "old.tar"
        p = subprocess.run(["git", "archive", "--format=tar", "-o", str(tar), OLD_COMMIT,
                            "core", "gateway", "hw_sim", "config"], cwd=REPO,
                           capture_output=True, text=True)
        if p.returncode != 0:
            return {"pass": False, "error": p.stderr.strip()[:300]}
        root = Path(td) / "tree"
        with tarfile.open(tar) as tf:
            tf.extractall(root, filter="data")
        probe = REPO / "deployment" / "r2" / "old_attack_probe.py"
        r = subprocess.run([sys.executable, str(probe)], cwd=root, capture_output=True,
                           text=True, timeout=300)
    last = [ln for ln in (r.stdout or "").splitlines() if ln.startswith('{"tree"')]
    res = json.loads(last[-1]) if last else {"error": (r.stderr or r.stdout)[-300:]}
    res["commit"] = OLD_COMMIT
    res["accepted_at_old_commit"] = bool(res.get("engine", {}).get("accepted")
                                         and res.get("http", {}).get("accepted"))
    res["pass"] = res["accepted_at_old_commit"]          # the finding: it WAS accepted
    return res


# --------------------------------------------------------------------------- #
# R1 re-run (the auth path changed)
# --------------------------------------------------------------------------- #
def r1_rerun(sha: str) -> dict:
    rows = []
    for f in sorted((REPO / "results" / "r1").glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict) and (d.get("git") or {}).get("sha") == sha:
            rows.append({"file": f.name, "overall": d.get("overall"),
                         "failed_checks": d.get("failed_checks")})
    passes = [r for r in rows if r["overall"] == "PASS"]
    return {"sha": sha, "runs_on_this_sha": rows, "passes": len(passes),
            "required": RUNS, "pass": len(passes) >= RUNS and len(passes) == len(rows)}


# --------------------------------------------------------------------------- #
def gate(run_raw: dict, i: int) -> list[str]:
    """Why run ``i`` fails, or []."""
    why = []
    if run_raw is None:
        return [f"run {i}: no raw result"]
    if run_raw.get("harness_error"):
        why.append(f"run {i}: harness error {run_raw['harness_error'][:120]}")
    for k, v in (run_raw.get("checks") or {}).items():
        if not v["pass"]:
            why.append(f"run {i}: check {k} FAILED")
    lat = run_raw.get("latency") or {}
    sv = lat.get("schr_verify_ms") or {}
    if not sv or not (sv.get("n", 0) >= 200 and sv.get("p99", 1e9) < 20.0):
        why.append(f"run {i}: SCHR verify p99 gate (n>=200, p99<20ms): {sv}")
    sq = lat.get("stale_to_quarantined_lag_s") or {}
    if not sq or not (sq.get("n", 0) >= 200 and sq.get("max", 1e9) <= 1.0):
        why.append(f"run {i}: stale->QUARANTINED gate (n>=200, max lag <= 1 s): {sq}")
    return why


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--static", action="store_true", help="static + freeze only (INCOMPLETE)")
    ap.add_argument("--runs", type=int, default=RUNS)
    args = ap.parse_args()
    from core.result_store import TREE_STATE, head_sha, write_result
    sha = head_sha()
    full_sha = _git("rev-parse", "HEAD").strip()
    result: dict = {
        "phase": "R2 real PUF binding + SCHR attestation", "started": time.time(),
        "git": {"sha": full_sha, "short": sha, "branch": _git("rev-parse", "--abbrev-ref",
                                                              "HEAD").strip()},
        "tree": TREE_STATE,
        "honesty_labels": {
            "device": "EMULATOR process with its own key token (SW-SYNTHETIC origin)",
            "puf": "simulated SRAM PUF + code-offset fuzzy extractor (SW-SYNTHETIC)",
            "schr_payload": "replayed MEASURED-HW captures (Nexys A7 ILA)",
            "verifier_logic": "SW-MEASURED"},
        "not_done": {
            "on_chip_schr_generation_and_signing": "NOT-DONE (R3)",
            "on_die_detection_state_and_controller_state": "NOT-DONE (R3)",
            "tamper_and_failed_unlock_sources": "NOT-DONE (R10)",
            "device_acknowledgement": "NOT-DONE (R3)",
            "schr_key_bound_to_encrypted_configuration": "NOT-DONE (R10)",
            "ecdsa_p256_alternative": "documented, not built"},
        "static_scan": static_scan(), "freeze": freeze_check(), "checks": {}}
    incomplete: list[str] = []
    result["checks"]["static_scan"] = {"pass": result["static_scan"]["pass"]}
    result["checks"]["freeze"] = {"pass": result["freeze"]["pass"]}
    ok_docker, why = R1.docker_available()
    result["docker"] = {"available": ok_docker, "detail": why}
    if args.static:
        incomplete.append("--static: no full run")
    elif not ok_docker:
        incomplete.append(f"docker unavailable: {why}")
    else:
        result["platform"] = R1.platform_info("start")
        result["old_attack_at_d49529b"] = old_attack()
        result["checks"]["old_attack_accepted_at_pre_r2_commit"] = {
            "pass": result["old_attack_at_d49529b"]["pass"], "tier": "SW-MEASURED"}
        from deployment.r2 import run_r2
        runs, why_fail = [], []
        for i in range(1, args.runs + 1):
            print(f"[verify_r2] container run {i}/{args.runs} ...", flush=True)
            r = run_r2.run_main(i, sha=sha)
            raw = r.get("raw")
            runs.append({"run": i, "exit_code": r.get("exit_code"),
                         "elapsed_s": r.get("elapsed_s"), "raw": raw,
                         "error": r.get("error")})
            why_fail += gate(raw, i)
            if raw and not raw.get("harness_error"):
                print(f"[verify_r2]   run {i}: "
                      f"{sum(1 for v in raw['checks'].values() if v['pass'])}/"
                      f"{len(raw['checks'])} checks pass", flush=True)
        result["runs"] = runs
        print("[verify_r2] restart check (two gateway processes) ...", flush=True)
        rs = run_r2.run_restart(sha=sha)
        result["restart"] = rs
        rb = (rs.get("restart_b") or {}).get("result") or {}
        result["checks"]["counter_and_keys_survive_a_gateway_restart"] = {
            "pass": bool(rb.get("pass")), "tier": "SW-MEASURED", "evidence": rb}
        result["checks"]["runs_independent_all_pass"] = {
            "pass": len(runs) >= RUNS and not why_fail, "tier": "SW-MEASURED",
            "runs": len(runs), "failures": why_fail}
        # headline numbers (taken from the LAST run; every run is held to the same gate)
        last = (runs[-1].get("raw") or {})
        negs = last.get("negatives") or []
        by_id = {n["id"]: n for n in negs}
        spec = {k: bool(by_id.get(v, {}).get("pass")) for k, v in SPEC_NEGATIVES.items()}
        fz = last.get("fuzz") or {}
        replay = last.get("valid_replay") or {}
        result["headline"] = {
            "spec_negatives_rejected": f"{sum(spec.values())}/{len(spec)}", "spec_detail": spec,
            "all_negatives_rejected_with_mutation_control":
                f"{sum(1 for n in negs if n.get('pass'))}/{len(negs)}",
            "valid_fresh_record_accepted": "1/1 (and "
                f"{replay.get('accepted')}/{replay.get('records')} replayed from captures)",
            "false_accepts_over_1000_mutations": f"{fz.get('accepted')}/{fz.get('n_mutations')}",
            "false_accept_95pct_upper_bound": fz.get("upper_bound_95"),
        }
        result["checks"]["headline_7_of_7_1_of_1_0_false_accepts"] = {
            "pass": all(spec.values()) and replay.get("accepted") == replay.get("records")
                    and fz.get("accepted") == 0 and fz.get("n_mutations", 0) >= 1000,
            "tier": "SW-MEASURED"}
        result["latency_table"] = [{
            "run": r["run"],
            "schr_verify_ms": {k: ((r.get("raw") or {}).get("latency", {}).get("schr_verify_ms") or {}).get(k)
                               for k in ("n", "p50", "p95", "p99", "max")},
            "stale_to_quarantined_lag_s": {
                k: ((r.get("raw") or {}).get("latency", {}).get("stale_to_quarantined_lag_s") or {}).get(k)
                for k in ("n", "p50", "p95", "p99", "max", "min_lag_s")}} for r in runs]
        result["r1_rerun"] = r1_rerun(full_sha)
        result["checks"]["r1_rerun_3x_same_sha_all_pass"] = {"pass": result["r1_rerun"]["pass"]}
        result["platform_end"] = R1.platform_info("end")
    failed = sorted(k for k, v in result["checks"].items() if not v["pass"])
    result["failed_checks"] = failed
    result["incomplete_reasons"] = incomplete
    result["overall"] = "INCOMPLETE" if incomplete else ("FAIL" if failed else "PASS")
    result["finished"] = time.time()
    run_file = write_result("r2", result, sha=sha)
    for k, v in result["checks"].items():
        print(f"  [{'PASS' if v['pass'] else 'FAIL'}] {k}")
    print(f"result: {run_file.relative_to(REPO)}\nOVERALL: {result['overall']}")
    return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[result["overall"]]


if __name__ == "__main__":
    from core.result_store import require_committed_tree
    require_committed_tree(__file__)
    sys.exit(main())
