"""R2 follow-ups Round 5: the helpers and the judge of deployment/r2/followups_r5.sh.

    python -m deployment.r2.followups_r5_summary volume <out>
    python -m deployment.r2.followups_r5_summary crl <out> <t0-epoch> <log-lines-before>
    python -m deployment.r2.followups_r5_summary mutate-zeroize <secure_fsm.sv>
    python -m deployment.r2.followups_r5_summary mutate-vacuity <secure_fsm_props.sv>
    python -m deployment.r2.followups_r5_summary trace <out>
    python -m deployment.r2.followups_r5_summary guard <out> <docker-info-rc> <batch-rc>
    python -m deployment.r2.followups_r5_summary judge <out>

judge reads ONLY the out-dir, applies every gate (the evidence validator and its
stale-file mutation included), copies the raw dir to results/r2_followups/<sha>_<utc>_raw/
with SHA256SUMS and writes results/r2_followups/<sha>_<utc>.json. Never overwrites.
Refuses if a PIN appears anywhere in what it stores.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UTC = datetime.timezone.utc


def J(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:                                          # noqa: BLE001
        return None


def W(p: Path, d: dict) -> None:
    p.write_text(json.dumps(d, indent=1, default=str), encoding="utf-8")


def volume(out: Path) -> None:
    rows = [l.split(" ", 1) for l in (out / "ca_volume_listing.txt").read_text().splitlines() if l.strip()]
    tok = [n for k, n in rows if k == "token"]
    other = [n for k, n in rows if k != "token"]
    W(out / "ca_volume_listing.json", {"volume": "ztiot-ca-token", "entries": rows,
                                       "token_dirs": len(tok), "other_entries": other,
                                       "pass": len(tok) == 1 and other == []})


_WRAPPER_START = re.compile(r"^--- \S+  mode=\S+  START$")      # the wrapper's format only; child tools write src=/tool=
_RENEW_END = re.compile(r"^=== \S+  mode=Renew  exit=0  attempt=\d+/\d+$")


def renewal_run_logged(log: list[str], st: dict | None) -> bool:
    """The scheduled wrapper's OWN record of THIS run succeeding (C-07 review).

    Whole-line, anchored match on the wrapper's format, and the START line must carry the
    status file's `started` stamp, with an `exit=0` END line after it. A substring match on
    any line let a hand-run tool's label stand in for it.
    """
    if not (st and st.get("exit") == 0 and st.get("finished")):
        return False
    start = f"--- {st.get('started')}  mode=Renew  START"
    at = next((i for i, ln in enumerate(log) if ln.lstrip("\ufeff") == start), None)
    if at is None:
        return False
    for ln in log[at + 1:]:
        if _WRAPPER_START.match(ln.lstrip("\ufeff")):   # the next WRAPPER invocation began: stop
            return False
        if _RENEW_END.match(ln):
            return True
    return False


def crl(out: Path, t0: float, n0: int) -> None:
    status = REPO / "logs" / "pki_renewal_status.json"
    st = None
    for _ in range(120):                                       # <= 10 min
        time.sleep(5)
        try:
            st = json.loads(status.read_text(encoding="utf-8-sig"))
        except Exception:                                      # noqa: BLE001 -- mid-write
            continue
        started = datetime.datetime.fromisoformat(st["started"]).timestamp()
        if started >= t0 - 5 and st.get("finished"):
            break
    log = (REPO / "logs" / "pki_lifecycle.log").read_text(encoding="utf-8-sig",
                                                           errors="replace").splitlines()[n0:]
    task = subprocess.run(["powershell", "-NoProfile", "-Command",
                           "Get-ScheduledTaskInfo -TaskName ZTIOT-PKI-Renewal | "
                           "Select LastRunTime,LastTaskResult | ConvertTo-Json"],
                          capture_output=True, text=True).stdout
    copies = {}
    for name, rel in (("gateway", "certs/crl.pem"), ("broker", "config/mosquitto/certs/crl.pem")):
        p = REPO / rel
        q = lambda *a: subprocess.run(["openssl", "crl", "-in", str(p), "-noout", *a],  # noqa: E731
                                      capture_output=True, text=True)
        info = dict(l.split("=", 1) for l in q("-lastupdate", "-nextupdate", "-crlnumber").stdout.split("\n") if "=" in l)
        ver = q("-CAfile", str(REPO / "certs" / "ca-chain.crt"))
        copies[name] = {"path": rel, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                        "issuer": q("-issuer").stdout.strip(), **info,
                        "verify": (ver.stdout + ver.stderr).strip()}
    nu = datetime.datetime.strptime(copies["gateway"]["nextUpdate"],
                                    "%b %d %H:%M:%S %Y GMT").replace(tzinfo=UTC)
    R = {"status_file": st, "log_lines": log, "task_info": task, "copies": copies,
         "byte_identical": copies["gateway"]["sha256"] == copies["broker"]["sha256"],
         "next_update": nu.isoformat(),
         "next_update_after_2026_11_04": nu > datetime.datetime(2026, 11, 4, 23, 59, 59, tzinfo=UTC),
         "verified_against_chain": all(c["verify"].endswith("verify OK") for c in copies.values()),
         "issuer_is_token_ca": all("CN=ZTIOT Intermediate CA" in c["issuer"] for c in copies.values())}
    R["renewal_run_succeeded_and_logged"] = renewal_run_logged(log, st)
    R["pass"] = all(R[k] for k in ("byte_identical", "next_update_after_2026_11_04", "verified_against_chain",
                                   "issuer_is_token_ca", "renewal_run_succeeded_and_logged"))
    W(out / "live_crl_and_renewal.json", R)


def mutate_zeroize(p: Path) -> None:
    s = p.read_text()
    i = s.index("CTRL_ALARM: begin")
    k = "device_key            <= '0;"
    j = s.index(k, i)
    p.write_text(s[:j] + "device_key            <= device_key;  // MUTATION: ALARM zeroize removed" + s[j + len(k):])


def mutate_vacuity(p: Path) -> None:
    s = p.read_text()
    k = "    cover (state == S_ALARM);\n"
    assert s.count(k) == 1
    p.write_text(s.replace(k, k + "    cover (state == 4'd9);  // MUTATION: unreachable encoding\n"))


def vcd_rows(path: Path, names: list[str]) -> list[dict]:
    """Top-level wrapper signals of an sby counterexample VCD, one row per time step."""
    lines = path.read_text().splitlines()
    ids, scope = {}, []
    for l in lines:
        if l.startswith("$scope"):
            scope.append(l.split()[2])
        elif l.startswith("$upscope"):
            scope.pop()
        elif l.startswith("$var") and len(scope) == 1:
            f = l.split()
            if f[4] in names:
                ids[f[3]] = f[4]
    rows, cur, t = [], {}, None
    for l in lines:
        if l.startswith("#"):
            if t is not None:
                rows.append({"t": t, **cur})
            t = int(l[1:])
        elif t is not None and l and not l.startswith("$"):
            v, i = (l[1:].split() if l[0] == "b" else (l[0], l[1:]))
            if i in ids:
                cur[ids[i]] = v
    if t is not None:
        rows.append({"t": t, **cur})
    for r in rows:
        if "state" in r:
            r["state"] = int(r["state"], 2)
        if "device_key" in r:
            r["device_key"] = "0" if set(r["device_key"]) <= {"0"} else hex(int(r["device_key"], 2))[:12] + ".."
    return rows


def trace(out: Path) -> None:
    names = ["rst_n", "state", "cmd_tamper", "tamper_in", "sca_attack", "cmd_clear_alarm",
             "key_valid", "key_zeroized", "device_key"]
    rows = vcd_rows(out / "formal_mutation_p1_trace.vcd", names)
    log = (out / "formal_mutation_p1_logfile.txt").read_text(errors="replace")
    failed = re.findall(r"Assert failed in .*", log)
    st = [r for r in rows if r.get("rst_n") == "1"]
    R = {"engine": "abc pdr counterexample, replayed by smtbmc/yices", "assert_failed": failed,
         "rows": rows,
         "alarm_with_nonzero_key": any(r.get("state") == 8 and r.get("device_key") != "0" for r in st)}
    R["pass"] = bool(failed) and R["alarm_with_nonzero_key"]
    W(out / "formal_mutation_p1_trace.json", R)


def guard(out: Path, di: int, gr: int) -> None:
    g = out / "guard_mutation_batch"
    tl = (g / "timeline.txt").read_text() if (g / "timeline.txt").exists() else ""
    done = sorted(p.name for p in (g / ".done").glob("*")) if (g / ".done").exists() else []
    info = (out / "docker_info_while_stopped.txt").read_text(errors="replace")
    R = {"docker_info_rc_while_stopped": di, "docker_info_output_tail": info[-600:],
         "failed_to_connect_message": "failed to connect to the docker API" in info,
         "batch": "deployment/r2/final_batch_r4.sh", "batch_rc": gr, "timeline": tl.splitlines(),
         "steps_marked_done": done, "aborted_at_guard": "ABORT at docker guard (begin)" in tl}
    R["pass"] = (di == 1 and R["failed_to_connect_message"] and gr == 75
                 and R["aborted_at_guard"] and done == [])
    W(out / "docker_guard_mutation.json", R)


def suite(out: Path) -> dict:
    t = (out / "suite.txt").read_text(encoding="utf-8", errors="replace")
    m = re.findall(r"=+ (.*) in [\d.]+s", t)
    last = m[-1] if m else ""
    n = lambda k: int(re.search(rf"(\d+) {k}", last).group(1)) if re.search(rf"(\d+) {k}", last) else 0  # noqa: E731
    return {"line": last, "passed": n("passed"), "failed": n("failed"), "errors": n("error"),
            "pass": n("passed") > 0 and n("failed") == 0 and n("error") == 0}


def judge(out: Path) -> int:
    git = lambda *a: subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True).stdout.strip()  # noqa: E731
    sha, full = git("rev-parse", "--short", "HEAD"), git("rev-parse", "HEAD")
    G: dict = {"suite": suite(out)}
    ct = (out / "crl_tests.txt").read_text(errors="replace")
    G["b_crl_assertion_A_R2_8"] = {
        "exact_set_test": "test_the_shipped_crl_equals_the_ledgered_throwaways PASSED" in ct,
        "mutations_caught": len(re.findall(r"test_the_crl_check_fails_on_each_mutation\[\w+\] PASSED", ct)),
        "line": ct.strip().splitlines()[-1] if ct.strip() else ""}
    G["b_crl_assertion_A_R2_8"]["pass"] = (G["b_crl_assertion_A_R2_8"]["exact_set_test"]
                                           and G["b_crl_assertion_A_R2_8"]["mutations_caught"] == 6
                                           and " failed" not in G["b_crl_assertion_A_R2_8"]["line"])
    lc = J(out / "live_crl_and_renewal.json") or {}
    G["c_live_crl_and_renewal"] = {k: lc.get(k) for k in (
        "copies", "byte_identical", "next_update", "next_update_after_2026_11_04", "verified_against_chain",
        "issuer_is_token_ca", "renewal_run_succeeded_and_logged", "status_file")}
    G["c_live_crl_and_renewal"]["pass"] = lc.get("pass") is True
    cp = J(out / "ca_proof.json") or {}
    G["d_ca_proof_sibling_mounts"] = {"checks": cp.get("checks"),
                                      "mutations": {k: v.get("fails_closed", v.get("check_detects_it"))
                                                    for k, v in (cp.get("mutations") or {}).items()},
                                      "pass": cp.get("pass") is True}
    vl = J(out / "ca_volume_listing.json") or {}
    G["d_ca_volume_no_zt_session"] = {**vl, "pass": vl.get("pass") is True}
    G["d_docker_guard_mutation"] = J(out / "docker_guard_mutation.json") or {"pass": False}
    fo, fm, fv = (J(out / f) for f in ("formal_results.json", "formal_mutation_results.json",
                                       "formal_vacuity_mutation_results.json"))
    tr = J(out / "formal_mutation_p1_trace.json") or {}
    G["e_formal"] = {"tier": "FORMAL", "properties": fo and fo.get("properties"),
                     "reachability_covers": fo and fo.get("reachability_covers"),
                     "vacuity_excluded": fo and fo.get("vacuity_excluded"),
                     "zeroize_mutation": fm and fm.get("properties"),
                     "zeroize_mutation_trace": {k: tr.get(k) for k in ("assert_failed", "alarm_with_nonzero_key", "rows")},
                     "vacuity_mutation": fv and {"vacuity_excluded": fv.get("vacuity_excluded"),
                                                 "fsm_covers": fv["reachability_covers"]["fsm"]}}
    G["e_formal"]["pass"] = bool(
        fo and fo.get("all_proven") is True and fo.get("vacuity_excluded") is True
        and fm and fm["properties"].get("P1") == "FAIL" and tr.get("pass") is True
        and fv and fv.get("vacuity_excluded") is False)
    ev = J(out / "evidence_validation_rc.log") or {}
    G["evidence_validator"] = {"validator_rc": ev.get("validator_rc"), "stale_json_mutation_rc": ev.get("mutation_rc"),
                               "pass": ev.get("validator_rc") == 0 and ev.get("mutation_rc") == 1}
    tree0 = (out / "tree_at_start.txt").read_text().strip()
    tree1 = (out / "tree_at_end.txt").read_text().strip()
    failed = [k for k, v in G.items() if not v.get("pass")]
    utc = datetime.datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    R = {"phase": "r2_followups", "round": 5, "scope": "b, c, d, e of the APPROVED WITH NOTES brief (2026-10-16)",
         "batch_nonce": (out / ".nonce").read_text().strip(), "git_sha": full, "git_sha_short": sha, "utc": utc,
         "clean_tree_at_start": tree0 == "", "clean_tree_at_end": tree1 == "",
         "gates": G, "failed": failed, "pass": not failed and tree0 == "" and tree1 == ""}
    env = REPO / "deployment" / "ca" / "ca.env"
    pins = [l.split("=", 1)[1].strip() for l in env.read_text().splitlines()
            if l.startswith(("HSM_PIN=", "ZT_SESSION_HSM_PIN="))] if env.exists() else []
    raw = REPO / "results" / "r2_followups" / f"{sha}_{utc}_raw"
    dst = REPO / "results" / "r2_followups" / f"{sha}_{utc}.json"
    assert not raw.exists() and not dst.exists()
    blob = json.dumps(R, indent=1, default=str)
    shutil.copytree(out, raw, ignore=shutil.ignore_patterns("ca_proof_work", "formal_work"))
    for f in [*raw.rglob("*")]:
        if f.is_file() and any(p and p.encode() in f.read_bytes() for p in pins):
            raise SystemExit(f"PIN found in {f}: refusing to store")
    if any(p and p in blob for p in pins):
        raise SystemExit("PIN found in the summary: refusing to store")
    lines = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(raw).as_posix()}"
             for f in sorted(raw.rglob("*")) if f.is_file()]
    (raw / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    dst.write_text(blob)
    print(json.dumps({"pass": R["pass"], "failed": failed, "result": dst.name,
                      "clean_tree": [R["clean_tree_at_start"], R["clean_tree_at_end"]]}, indent=1))
    return 0 if R["pass"] else 1


def main(a: list[str]) -> int:
    cmd, rest = a[0], a[1:]
    if cmd == "volume":
        volume(Path(rest[0]))
    elif cmd == "crl":
        crl(Path(rest[0]), float(rest[1]), int(rest[2]))
    elif cmd == "mutate-zeroize":
        mutate_zeroize(Path(rest[0]))
    elif cmd == "mutate-vacuity":
        mutate_vacuity(Path(rest[0]))
    elif cmd == "trace":
        trace(Path(rest[0]))
    elif cmd == "guard":
        guard(Path(rest[0]), int(rest[1]), int(rest[2]))
    elif cmd == "judge":
        return judge(Path(rest[0]))
    else:
        raise SystemExit(f"unknown command {cmd}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
