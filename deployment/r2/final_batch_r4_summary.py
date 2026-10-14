"""R2 follow-ups Round 4: judge the final batch and store it (append-only).

    python -m deployment.r2.final_batch_r4_summary <batch-out-dir>

Reads ONLY what final_batch_r4.sh wrote into the out-dir (incl. its stamped copies of
the three results/r1 files), applies every gate -- the evidence validator over every
JSON and its stale-file mutation are gates too -- then copies the raw directory to
results/r2_followups/<sha>_<utc>_raw/ with SHA256SUMS and writes
results/r2_followups/<sha>_<utc>.json. Never overwrites. Refuses if a PIN appears.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def J(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:                                          # noqa: BLE001
        return None


def suite(out: Path) -> dict:
    t = (out / "suite.txt").read_text(encoding="utf-8", errors="replace")
    m = re.findall(r"=+ (.*) in [\d.]+s", t)
    last = m[-1] if m else ""
    n = lambda k: int(re.search(rf"(\d+) {k}", last).group(1)) if re.search(rf"(\d+) {k}", last) else 0  # noqa: E731
    return {"line": last, "passed": n("passed"), "failed": n("failed"), "errors": n("error"),
            "pass": n("passed") > 0 and n("failed") == 0 and n("error") == 0}


def main(out: Path) -> int:
    sha = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    full = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    G: dict = {}
    G["suite"] = suite(out)
    rl = (out / "relogin_flood.txt").read_text(errors="replace")
    G["relogin_flood_and_mutations"] = {"pass": " failed" not in rl and " passed" in rl,
                                        "line": rl.strip().splitlines()[-1] if rl.strip() else ""}
    s0, s1 = J(out / "shim_validation_legacy0.json"), J(out / "shim_validation_legacy1.json")
    G["shim_validation"] = {"fix_on_pass": bool(s0 and s0["pass"]),
                            "legacy_mutation_fails": bool(s1) and not s1["pass"],
                            "unsynced_lost": s0 and s0.get("unsynced_write_lost"),
                            "synced_survives": s0 and s0.get("synced_write_survives")}
    G["shim_validation"]["pass"] = G["shim_validation"]["fix_on_pass"] and G["shim_validation"]["legacy_mutation_fails"]
    on, mut = J(out / "powerloss/campaign_recovery_on.json"), J(out / "powerloss/campaign_mut_norecovery.json")
    G["emulated_power_loss"] = {"seed": on and on.get("seed"), "on": on and on["summary"],
                                "mutation": mut and mut["summary"],
                                "sqlite_points": on and sum(1 for r in on["runs"]
                                                            if (r["summary"].get("path") or "").startswith("/state")),
                                "bystander_accepted_every_verify": on and all(
                                    ((r.get("verify") or {}).get("verify") or {}).get("bystander_accepted")
                                    for r in on["runs"] if (r.get("verify") or {}).get("verify"))}
    G["emulated_power_loss"]["pass"] = bool(
        on and on["summary"]["all_pass"] and on["summary"]["crash_points"] >= 20
        and on["summary"]["acked_then_crash_points"] >= 30
        and on["summary"]["acked_then_crash_points_lost"] == 0
        and mut and mut["summary"]["acked_then_crash_points_lost"] > 0
        and G["emulated_power_loss"]["bystander_accepted_every_verify"])
    vv = J(out / "vm/vm_validate.json")
    von, vmut = J(out / "vm/vm_campaign_recovery_on.json"), J(out / "vm/vm_campaign_mut_norecovery.json")
    G["vm_power_loss"] = {"tier": "SW-MEASURED (emulated power loss, VM, TCG)",
                          "validate": vv and {k: vv.get(k) for k in ("unsynced_lost", "synced_survives", "pass", "cache")},
                          "qemu_cmd_validate": vv and [vv.get("qemu_cmd"), vv.get("check_qemu_cmd")],
                          "qemu_cmd_every_boot_recorded": bool(von and vmut and all(
                              r.get("drive_qemu_cmd") and (r.get("verify_qemu_cmd") or r.get("error"))
                              for r in von["runs"] + vmut["runs"])),
                          "disk_cache_modes": sorted({a.split("cache=")[1].split(",")[0]
                                                      for r in ((von or {}).get("runs", []) + (vmut or {}).get("runs", []))
                                                      for c in (r.get("drive_qemu_cmd"), r.get("verify_qemu_cmd")) if c
                                                      for a in c if "cache=" in a}),
                          "seed": von and von.get("seed"), "golden_sha": von and von.get("git_sha"),
                          "crash_points": von and [{"n": r["n"], "label": r["label"], "pass": r["pass_"]} for r in von["runs"]],
                          "on": von and von["summary"], "mutation": vmut and vmut["summary"]}
    G["vm_power_loss"]["pass"] = bool(
        vv and vv["pass"] and von and von["summary"]["all_pass"] and von["summary"]["crash_points"] >= 20
        and von["summary"]["acked_then_crash_points"] >= 30
        and von["summary"]["acked_then_crash_points_lost"] == 0
        and von.get("git_sha") == sha and vmut and vmut["summary"]["acked_then_crash_points_lost"] > 0
        and G["vm_power_loss"]["qemu_cmd_every_boot_recorded"]
        and G["vm_power_loss"]["disk_cache_modes"] == ["writeback"])
    cw, cm = J(out / "crash_window_final.json"), J(out / "crash_window_mut_norecovery.json")
    G["sigkill_crash_window"] = {"on": cw and cw["summary"], "mutation": cm and cm["summary"],
                                 "pass": bool(cw and cw["summary"]["all_pass"] and cm
                                              and cm["summary"]["revocations_lost"] > 0)}
    fl = {m: J(out / f"flood_final_{m}.json") for m in ("none", "auth", "rate", "hdr")}
    G["nonce_flood"] = {m: (d or {}).get("pass") for m, d in fl.items()}
    G["nonce_flood"]["pass"] = fl["none"] is not None and fl["none"]["pass"] is True and all(
        fl[m] is not None and fl[m]["pass"] is False for m in ("auth", "rate", "hdr"))
    ch = J(out / "crl_hsm_proof.json")
    G["crl_via_pkcs11_lab"] = {"checks": ch and ch.get("checks"), "pass": bool(ch and ch.get("pass"))}
    cp = J(out / "ca_proof.json")
    G["ca_key_off_disk_host"] = {"checks": cp and cp["checks"],
                                 "mutations": cp and {k: v.get("fails_closed", v.get("check_detects_it"))
                                                      for k, v in cp["mutations"].items()},
                                 "pass": bool(cp and cp["pass"])}
    bm = J(out / "broker_ca_mismatch.json")
    G["broker_ca_mismatch_lab_families"] = {"families": bm and {k: v["checks"] for k, v in bm["families"].items()},
                                            "pass": bool(bm and bm["pass"])}
    # verify_r1 x3 at THIS sha (results/r1/<sha>_<utc>.json written by verify_r1.py)
    r1 = [out / f"verify_r1_{i}.json" for i in (1, 2, 3) if (out / f"verify_r1_{i}.json").exists()]
    runs = []
    for p in r1:
        d = J(p) or {}
        run = d.get("run") or {}
        rc = (run.get("latency") or {}).get("revoked_chain") or {}
        tot = rc.get("total_to_broker_refuses_ms") or {}
        hard = ((run.get("checks") or {}).get("broker_hardened") or {}).get("evidence") or {}
        ref = (((run.get("checks") or {}).get("revoked_by_repeated_quarantine_crl_and_keys") or {})
               .get("evidence") or {}).get("broker_refusal") or {}
        runs.append({"file": p.name, "overall": d.get("overall"),
                     "n": tot.get("n"), "p50": tot.get("p50"), "p95": tot.get("p95"),
                     "p99": tot.get("p99"), "max": tot.get("max"),
                     "events_over_100ms": rc.get("events_over_100ms"),
                     "gate_p99_le_100ms": tot.get("p99") is not None and tot["p99"] <= 100.0,
                     "accept_good_same_run": (hard.get("valid_mtls_and_jwt_8883") or {}).get("accepted") is True,
                     "refusal_alert_revoked": "CERTIFICATE_REVOKED" in str((ref.get("last") or {}).get("error")),
                     "app_accept_good_and_revoked_before_connack": (((run.get("checks") or {}).get(
                         "app_accept_good_and_revoked_before_connack") or {}).get("pass") is True)})
    G["verify_r1_x3"] = {"runs": runs, "pass": len(runs) == 3 and all(
        r["overall"] == "PASS" and (r["n"] or 0) >= 200 and r["gate_p99_le_100ms"]
        and r["events_over_100ms"] is not None and r["accept_good_same_run"]
        and r["refusal_alert_revoked"] and r["app_accept_good_and_revoked_before_connack"]
        for r in runs)}
    fo, fmu = J(out / "formal_results.json"), J(out / "formal_mutation_results.json")
    G["formal_P1_P5"] = {"tier": "FORMAL", "properties": fo and fo.get("properties"),
                         "reachability_covers": fo and fo.get("reachability_covers"),
                         "mutation_alarm_zeroize_removed": fmu and fmu.get("properties"),
                         "pass": bool(fo and fo.get("all_proven") is True and fmu
                                      and fmu["properties"].get("P1") == "FAIL"
                                      and fmu.get("all_proven") is False)}
    cpc = (cp or {}).get("checks") or {}
    G["ca_token_hardening"] = {
        "unwrap_false_decrypt_false": cpc.get("ca_key_unwrap_false_decrypt_false"),
        "ca_token_only_ca_key": cpc.get("ca_token_holds_only_the_ca_key_device_keys_elsewhere"),
        "key_attrs": ((cp or {}).get("key_attrs") or {}).get("result"),
        "ca_token_objects": (((cp or {}).get("session_proof") or {}).get("result") or {}).get("ca_objects_after"),
        "pass": cpc.get("ca_key_unwrap_false_decrypt_false") is True
        and cpc.get("ca_token_holds_only_the_ca_key_device_keys_elsewhere") is True}
    ev = J(out / "evidence_validation_rc.log") or {}
    G["evidence_validator"] = {"validator_rc": ev.get("validator_rc"),
                               "stale_json_mutation_rc": ev.get("mutation_rc"),
                               "report": (out / "evidence_validation.log").read_text(errors="replace")[-3000:],
                               "pass": ev.get("validator_rc") == 0 and ev.get("mutation_rc") == 1}
    tree0 = (out / "tree_at_start.txt").read_text().strip()
    tree1 = (out / "tree_at_end.txt").read_text().strip()
    failed = [k for k, v in G.items() if not v.get("pass")]
    utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    R = {"phase": "r2_followups", "round": 4, "batch_nonce": (out / ".nonce").read_text().strip(), "git_sha": full, "git_sha_short": sha,
         "utc": utc, "clean_tree_at_start": tree0 == "", "clean_tree_at_end": tree1 == "",
         "gates": G, "failed": failed, "pass": not failed and tree0 == "" and tree1 == ""}
    pins = []
    env = REPO / "deployment" / "ca" / "ca.env"
    if env.exists():
        pins += [l.split("=", 1)[1].strip() for l in env.read_text().splitlines() if l.startswith(("HSM_PIN=", "ZT_SESSION_HSM_PIN="))]
    raw = REPO / "results" / "r2_followups" / f"{sha}_{utc}_raw"
    dst = REPO / "results" / "r2_followups" / f"{sha}_{utc}.json"
    assert not raw.exists() and not dst.exists()
    shutil.copytree(out, raw, ignore=shutil.ignore_patterns("*.qcow2", "*.raw", "ca_proof_work",
                                                            "broker_ca_mismatch_work"))
    for f in raw.rglob("*"):
        if f.is_file() and any(p and p.encode() in f.read_bytes() for p in pins):
            raise SystemExit(f"PIN found in {f}: refusing to store")
    lines = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(raw).as_posix()}"
             for f in sorted(raw.rglob("*")) if f.is_file()]
    (raw / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    dst.write_text(json.dumps(R, indent=1, default=str))
    print(json.dumps({"pass": R["pass"], "failed": failed, "result": dst.name,
                      "clean_tree": [R["clean_tree_at_start"], R["clean_tree_at_end"]]}, indent=1))
    return 0 if R["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
