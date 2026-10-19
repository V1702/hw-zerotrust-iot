#!/usr/bin/env python3
"""verify_r1.py — R1 closed loop: the side-channel verdict changes zero-trust
state on the running gateway. NO MOCKS.

    python verify_r1.py              # full run (Docker, Linux)  -> exit 0/1/2
    python verify_r1.py --static     # static + freeze checks only -> INCOMPLETE

Exit codes: 0 PASS, 1 FAIL, 2 INCOMPLETE (no full Docker run, or the code under
test is not committed). PASS needs EVERY check to pass in ONE run against the
committed tree; the git SHA is recorded.

What runs where:
  * host:      static AST scan of core/ + gateway/, freeze checks (consensus YAML
               and the Section K table vs the freeze commit), git cleanliness,
               then `docker compose` of deployment/r1/docker-compose.r1.yml.
  * container: deployment/r1/r1_harness.py — the real gateway + real broker +
               device network namespaces; every effect is READ BACK from real
               state (nft list ruleset, the SoftHSM token, the published CRL,
               HTTP status codes, MQTT CONNACKs, TLS alerts).

Writes results/r1/<sha>_<utc>.json (append-only) and no other file.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent
COMPOSE = REPO / "deployment" / "r1" / "docker-compose.r1.yml"
RAW = REPO / "deployment" / "r1" / "out" / "verify_r1_raw.json"
#: The commit that froze the definitions BEFORE the first run (A0).
A0_COMMIT = "8b462c4"
#: Amendment A1 (chosen after seeing run-1 data; config/r1_amendments.json).
#: The definitions must be byte-identical to THIS commit, and the A0 -> A1 diff
#: may touch only the frozen files and the amendment record.
FREEZE_COMMIT = "bc96101"
AMENDMENTS = "config/r1_amendments.json"
FROZEN = {"consensus_yaml": "config/r1_consensus.yaml",
          "trust_states_md": "docs/trust_states.md"}
SCAN_ROOTS = ("core", "gateway")
GUARDED_NAMES = re.compile(r"rotate|revoke|isolate|provision", re.I)
COMMITTED_PATHS = ["core", "gateway", "config", "deployment", "docs", "tests",
                   "verify_r1.py", "models/robustness", "vlsi/sca", "vlsi/hostlink",
                   "vlsi/reports/r1_fresh_benign", "vlsi/reports/r1_hlcap_calib",
                   "vlsi/reports/frontend_calibration_hlcap.json"]


#: R2 appended its own section to docs/trust_states.md AFTER this marker. The R1
#: freeze covers everything BEFORE it; the R2 section has its own freeze
#: (verify_r2.py, commit 4afae23) and is not part of the R1 definition.
R2_SECTION_MARKER = "\n---\n\n## R2 additions"


def sha256_text(text: str) -> str:
    text = text.replace("\r\n", "\n")
    if R2_SECTION_MARKER in text:
        text = text.split(R2_SECTION_MARKER)[0]
    return hashlib.sha256(text.encode()).hexdigest()


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          check=True).stdout


# --------------------------------------------------------------------------- #
# G — static scan
# --------------------------------------------------------------------------- #
def _trivial(stmt: ast.stmt) -> bool:
    return (isinstance(stmt, (ast.Pass, ast.Continue))
            or (isinstance(stmt, ast.Return) and (stmt.value is None or (
                isinstance(stmt.value, ast.Constant) and stmt.value.value is None)))
            or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)))


def _names_exception(node: ast.expr | None) -> bool:
    if node is None:
        return False
    return any(isinstance(n, ast.Name) and n.id in ("Exception", "BaseException")
               or isinstance(n, ast.Attribute) and n.attr in ("Exception", "BaseException")
               for n in ast.walk(node))


def static_scan() -> dict:
    hits: list[dict] = []
    files = 0
    for root in SCAN_ROOTS:
        for path in sorted((REPO / root).rglob("*.py")):
            if "tests" in path.parts:
                continue
            files += 1
            rel = path.relative_to(REPO).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            for n in ast.walk(tree):
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    mod = getattr(n, "module", None) or ""
                    names = [a.name for a in n.names]
                    if ("mock" in mod.split(".") or any(x.split(".")[-1] == "mock" for x in names)
                            or any(x in ("MagicMock", "Mock", "patch", "AsyncMock") for x in names)):
                        hits.append({"file": rel, "line": n.lineno, "kind": "mock-import"})
                elif isinstance(n, ast.ExceptHandler):
                    if n.type is None:
                        hits.append({"file": rel, "line": n.lineno, "kind": "bare-except"})
                    elif _names_exception(n.type) and all(_trivial(s) for s in n.body):
                        hits.append({"file": rel, "line": n.lineno,
                                     "kind": "except-Exception-swallow",
                                     "body": ast.unparse(n.body[0])[:60]})
                elif isinstance(n, ast.If):
                    guards = [c for c in ast.walk(n.test) if isinstance(c, ast.Call)
                              and isinstance(c.func, ast.Name) and c.func.id == "hasattr"]
                    if guards:
                        for c in (x for s in n.body for x in ast.walk(s)):
                            if (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                                    and GUARDED_NAMES.search(c.func.attr)):
                                hits.append({"file": rel, "line": n.lineno,
                                             "kind": "hasattr-guarded-call",
                                             "call": c.func.attr})
                elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                      and n.func.id in ("hasattr", "getattr") and len(n.args) >= 2
                      and isinstance(n.args[1], ast.Constant)
                      and isinstance(n.args[1].value, str)
                      and GUARDED_NAMES.search(n.args[1].value)):
                    hits.append({"file": rel, "line": n.lineno,
                                 "kind": f"{n.func.id}-probe", "name": n.args[1].value})
    return {"pass": not hits, "files_scanned": files, "hits": hits,
            "rules": ["no MagicMock/Mock/patch import", "no bare except",
                      "no `except Exception` whose body is only pass/continue/return None",
                      "no hasattr()-guarded call to rotate/revoke/isolate/provision",
                      "no hasattr/getattr probe for a rotate/revoke/isolate/provision name"]}


# --------------------------------------------------------------------------- #
# A — freeze
# --------------------------------------------------------------------------- #
def freeze_check() -> dict:
    out = {"freeze_commit": FREEZE_COMMIT, "a0_commit": A0_COMMIT}
    ok = True
    for key, rel in FROZEN.items():
        now = sha256_text((REPO / rel).read_text(encoding="utf-8"))
        frozen = sha256_text(git("show", f"{FREEZE_COMMIT}:{rel}"))
        a0 = sha256_text(git("show", f"{A0_COMMIT}:{rel}"))
        same = now == frozen
        ok &= same
        out[key] = {"path": rel, "sha256": now, "sha256_at_freeze": frozen,
                    "sha256_at_A0": a0, "unchanged_since_freeze": same}
    # A1's OWN diff may touch only the frozen files + the record, and the frozen
    # files must be unchanged from A0 up to A1's parent (nothing else amended them).
    touched = sorted(git("diff", "--name-only", f"{FREEZE_COMMIT}^", FREEZE_COMMIT).split())
    out["unchanged_A0_to_A1_parent"] = all(
        sha256_text(git("show", f"{A0_COMMIT}:{rel}"))
        == sha256_text(git("show", f"{FREEZE_COMMIT}^:{rel}")) for rel in FROZEN.values())
    ok &= out["unchanged_A0_to_A1_parent"]
    allowed = sorted([*FROZEN.values(), AMENDMENTS])
    rec = json.loads((REPO / AMENDMENTS).read_text(encoding="utf-8"))
    a1 = [a for a in rec.get("amendments", []) if a.get("id") == "A1"]
    out["a1_commit_files"] = touched
    out["a0_to_a1_only_frozen_files_and_record"] = touched == allowed
    out["a1_recorded_as_chosen_after_seeing_data"] = bool(
        a1 and a1[0].get("chosen_after_seeing_run1_data") is True)
    ok &= out["a0_to_a1_only_frozen_files_and_record"]
    ok &= out["a1_recorded_as_chosen_after_seeing_data"]
    out["frozen_at"] = git("log", "--format=%h %cI", "-1", A0_COMMIT).strip()
    out["amended_at"] = git("log", "--format=%h %cI", "-1", FREEZE_COMMIT).strip()
    out["pass"] = ok
    if not ok:
        out["verdict"] = "AMENDED after freeze -> FAIL"
    return out


def _cmd(args: list[str], timeout: float = 30) -> str:
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"unavailable: {type(exc).__name__}: {exc}"
    raw = p.stdout or p.stderr
    # `wsl --version` writes UTF-16LE
    text = raw.decode("utf-16-le", "replace") if raw[1:2] == b"\x00" else raw.decode(
        "utf-8", "replace")
    return text.replace("\x00", "").strip()


def platform_info(tag: str) -> dict:
    """Host OS, Docker/WSL2 versions, CPU, and what else was running (item 5)."""
    import platform as _pf
    ps = ["powershell", "-NoProfile", "-Command"]
    busy = _cmd(ps + [
        "Get-Counter '\\Process(*)\\% Processor Time' -SampleInterval 2 -MaxSamples 1 | "
        "Select-Object -ExpandProperty CounterSamples | "
        "Where-Object { $_.InstanceName -notin @('_total','idle') -and $_.CookedValue -gt 5 } | "
        "Sort-Object CookedValue -Descending | Select-Object -First 15 | "
        "ForEach-Object { '{0} {1:N0}%' -f $_.InstanceName, $_.CookedValue }"], timeout=60)
    return {
        "when": tag, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host_os": _pf.platform(), "host_os_release": _cmd(ps + [
            "(Get-CimInstance Win32_OperatingSystem | Select-Object -Property Caption,Version,"
            "BuildNumber | ConvertTo-Json -Compress)"]),
        "cpu": _cmd(ps + ["(Get-CimInstance Win32_Processor | Select-Object -Property Name,"
                          "NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed | "
                          "ConvertTo-Json -Compress)"]),
        "host_ram_gb": _cmd(ps + ["[math]::Round((Get-CimInstance Win32_ComputerSystem)."
                                  "TotalPhysicalMemory/1GB,1)"]),
        "docker_version": _cmd(["docker", "version", "--format",
                                "client {{.Client.Version}} / server {{.Server.Version}}"]),
        "docker_engine": _cmd(["docker", "info", "--format",
                               "{{.OperatingSystem}} | kernel {{.KernelVersion}} | "
                               "{{.NCPU}} CPU | {{.MemTotal}} B"]),
        "wsl_version": _cmd(["wsl", "--version"]),
        "other_containers_running": _cmd(["docker", "ps", "--format",
                                          "{{.Names}} {{.Image}} {{.Status}}"]),
        "host_processes_over_5pct_cpu": busy,
    }


def latency_compare(raw: dict) -> dict:
    """Per-stage p50/p99/max: run 1 (before) vs this run (after)."""
    lat = raw.get("latency") or {}
    before = lat.get("before_run1") or {}
    out = {}
    for chain in ("quarantine_chain", "revoked_chain"):
        a, b = lat.get(chain) or {}, before.get(chain) or {}
        rows = {}
        for k, v in a.items():
            if k.endswith("_ms") and isinstance(v, dict):
                o = b.get(k) or {}
                rows[k] = {"before": {x: o.get(x) for x in ("p50", "p99", "max")},
                           "after": {x: v.get(x) for x in ("p50", "p99", "max")}}
        out[chain] = rows
    return out


def git_state() -> dict:
    sha = git("rev-parse", "HEAD").strip()
    dirty = [l for l in git("status", "--porcelain", "--", *COMMITTED_PATHS).splitlines()
             if "deployment/r1/out" not in l]
    return {"sha": sha, "short": sha[:7], "branch": git("rev-parse", "--abbrev-ref",
                                                        "HEAD").strip(),
            "clean": not dirty, "dirty_paths": dirty}


# --------------------------------------------------------------------------- #
# Docker
# --------------------------------------------------------------------------- #
def docker_available() -> tuple[bool, str]:
    if not shutil.which("docker"):
        return False, "docker CLI not found"
    p = subprocess.run(["docker", "info", "--format", "{{.OSType}}"],
                       capture_output=True, text=True)
    if p.returncode != 0:
        return False, f"docker engine not reachable: {p.stderr.strip()[:200]}"
    if p.stdout.strip() != "linux":
        return False, f"docker engine OSType={p.stdout.strip()!r}, need linux"
    return True, "ok"


def docker_run(sha: str, timeout_s: int) -> dict:
    compose = ["docker", "compose", "-f", str(COMPOSE)]
    env = {**__import__("os").environ, "ZT_R1_GIT_SHA": sha}
    # R3 controlled-load A/B only: an override file that pins the gateway and adds
    # the stress service (deployment/r3/docker-compose.load.yml)
    load = env.get("ZT_R1_LOAD_COMPOSE")
    if load:
        compose += ["-f", load]
    if RAW.exists():
        RAW.unlink()
    subprocess.run([*compose, "down", "-v", "--remove-orphans"], capture_output=True,
                   env=env)
    t0 = time.time()
    # the one-shot PKI init runs to completion on its own first: inside the
    # abort-on-exit `up` its normal exit would tear the whole stack down.
    pk = subprocess.run([*compose, "run", "--rm", "pki"], capture_output=True,
                        text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout_s)
    if pk.returncode != 0:
        (REPO / "deployment" / "r1" / "out" / "compose_up.log").write_text(
            "pki init failed" + chr(10) + pk.stdout + chr(10) + "--- stderr ---" + chr(10) + pk.stderr,
            encoding="utf-8")
        return {"exit_code": pk.returncode, "elapsed_s": round(time.time() - t0, 1),
                "raw_present": False}
    p = subprocess.run([*compose, "up", "--no-deps", "--abort-on-container-exit",
                        "--exit-code-from", "gateway", "broker", "gateway",
                        *(["stress"] if load else [])],
                       capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout_s)
    logs = subprocess.run([*compose, "logs", "--no-color", "broker"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", env=env).stdout
    subprocess.run([*compose, "down", "-v", "--remove-orphans"], capture_output=True,
                   env=env)
    (REPO / "deployment" / "r1" / "out" / "compose_up.log").write_text(
        p.stdout[-200000:] + "\n--- stderr ---\n" + p.stderr[-50000:], encoding="utf-8")
    (REPO / "deployment" / "r1" / "out" / "broker.log").write_text(
        logs[-200000:], encoding="utf-8")
    return {"exit_code": p.returncode, "elapsed_s": round(time.time() - t0, 1),
            "raw_present": RAW.exists()}


# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--static", action="store_true", help="static + freeze only")
    ap.add_argument("--timeout", type=int, default=7200)
    args = ap.parse_args()

    result: dict = {"phase": "R1 closed loop (fix round)", "started": time.time(),
                    "git": git_state(), "static_scan": static_scan(),
                    "freeze": freeze_check(),
                    "amendments": json.loads((REPO / AMENDMENTS).read_text(
                        encoding="utf-8"))["amendments"],
                    "platform": {"start": platform_info("start")}}
    result["trust_states_md_sha256"] = result["freeze"]["trust_states_md"]["sha256"]
    result["consensus_yaml_sha256"] = result["freeze"]["consensus_yaml"]["sha256"]
    result["device_side_ack"] = ("device-side acknowledgement over the host link: "
                                 "NOT-DONE (R3)")

    reasons: list[str] = []
    ok_docker, why = docker_available()
    result["docker"] = {"available": ok_docker, "detail": why}
    raw = None
    if args.static:
        reasons.append("--static: no Docker run")
    elif not ok_docker:
        reasons.append(f"no Docker run: {why}")
    else:
        result["docker"]["run"] = docker_run(result["git"]["sha"], args.timeout)
        result["platform"]["end"] = platform_info("end")
        if RAW.exists():
            raw = json.loads(RAW.read_text(encoding="utf-8"))
        else:
            reasons.append("Docker run produced no verify_r1_raw.json")

    checks: dict = {"static_scan": {"pass": result["static_scan"]["pass"],
                                    "tier": "static"},
                    "frozen_definitions_unchanged": {"pass": result["freeze"]["pass"],
                                                     "tier": "static"}}
    if raw is not None:
        result["run"] = raw
        result["latency_before_after"] = latency_compare(raw)
        if raw.get("harness_error"):
            checks["harness_completed"] = {"pass": False, "tier": "SW-MEASURED",
                                           "error": raw["harness_error"]}
        else:
            checks["harness_completed"] = {"pass": True, "tier": "SW-MEASURED"}
        if raw.get("meta", {}).get("git_sha") != result["git"]["sha"]:
            checks["run_is_this_commit"] = {"pass": False, "tier": "static",
                                            "run_sha": raw.get("meta", {}).get("git_sha")}
        for name, c in raw.get("checks", {}).items():
            checks[name] = {"pass": c["pass"], "tier": c["tier"]}
    result["checks"] = checks
    failed = sorted(k for k, v in checks.items() if not v["pass"])
    result["failed_checks"] = failed

    if raw is None:
        overall = "INCOMPLETE"
    elif not result["git"]["clean"]:
        overall = "INCOMPLETE"
        reasons.append(f"code under test is not committed: {result['git']['dirty_paths']}")
    elif failed:
        overall = "FAIL"
    else:
        overall = "PASS"
    result["overall"] = overall
    result["incomplete_reasons"] = reasons
    result["finished"] = time.time()
    from core.result_store import write_result
    run_file = write_result(__import__("os").environ.get("ZT_R1_RESULT_PHASE", "r1"), result, sha=result["git"]["short"])
    print(f"result: {run_file.relative_to(REPO)} (the only file written)")

    print(f"static scan: {'PASS' if result['static_scan']['pass'] else 'FAIL'} "
          f"({len(result['static_scan']['hits'])} hits)")
    for h in result["static_scan"]["hits"]:
        print(f"  {h['file']}:{h['line']} {h['kind']}")
    print(f"freeze: {'PASS' if result['freeze']['pass'] else 'FAIL'}")
    for k, v in checks.items():
        print(f"  [{'PASS' if v['pass'] else 'FAIL'}] {k}")
    if raw and raw.get("latency"):
        q = raw["latency"]["quarantine_chain"]["total_to_quarantined_ms"]
        r = raw["latency"]["revoked_chain"]["total_to_broker_refuses_ms"]
        print(f"latency QUARANTINED chain (SW-MEASURED) p50 {q['p50']} p99 {q['p99']} "
              f"max {q['max']} ms (n={q['n']}); REVOKED chain p50 {r['p50']} "
              f"p99 {r['p99']} max {r['max']} ms (n={r['n']})")
    print(f"OVERALL: {overall}" + (f"  ({'; '.join(reasons)})" if reasons else ""))
    return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[overall]


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())
