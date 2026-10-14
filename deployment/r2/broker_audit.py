"""R2 follow-ups Round 4 (B): retroactive broker audit of every COMMITTED result.

    python -m deployment.r2.broker_audit [--json out.json] [--md out.md]

For every tracked results/**.json that claims "broker refuses revoked" or "broker
accepts good" (found by key, recursively): the family, the broker instance + config,
the CA hierarchy that broker trusted, whether an accept-good control ran IN THE SAME
RUN against the same broker (and at which layer: tls / mqtt CONNACK), and the verdict:
  can-fail          refusal claim + same-run accept-good on the same broker
  COULD-NOT-FAIL    refusal claim with no same-run accept-good (a broker that refuses
                    everything would also have passed)
  accept-only       accept-good claim, no refusal claim
Reads the files only; never edits them.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

R1_LAB = ("R1 lab broker: mosquitto + mosquitto-go-auth, deployment/r1/mosquitto.r1.conf "
          "(deployment/r1/docker-compose.r1.yml `broker`), 8883 mTLS + JWT",
          "per-run lab PKI (deployment/r1/pki_init.py), same CA as that run's gateway")
R2_LAB = ("R2 lab broker: eclipse-mosquitto:2.0, DEFAULT config/mosquitto/mosquitto.conf "
          "(crl_file, require_certificate) in that family's compose file",
          "per-run lab PKI (deployment/r2/revocation_pki.py), same CA as that run's gateway")
VM_LAB = ("R2 lab broker in the QEMU guest: mosquitto, DEFAULT config/mosquitto/mosquitto.conf",
          "per-run lab PKI (deployment/r2/revocation_pki.py) inside the guest")
HOST = ("HOST default broker: docker-compose.yml `mosquitto` (config/mosquitto/mosquitto.conf, "
        "certs staged by prepare_certs.sh), 8883",
        "certs/ hierarchy (2026-08-08 root + intermediate, key in ztiot-ca-token); re-staged "
        "2026-10-13 (it had trusted the retired 2026-06-19 hierarchy before)")
MISMATCH = ("BOTH lab families (r2_default eclipse-mosquitto default conf; r1_goauth "
            "mosquitto-go-auth) via deployment/r2/broker_ca_mismatch.py",
            "per-run lab PKI; mutation stages a DIFFERENT CA")

ACCEPT_KEYS = {"bystander_accepted", "bystander_after", "bystander_still_accepted",
               "broker_accepts_good", "broker_accepts_d1", "accepts_good",
               "valid_mtls_and_jwt_8883", "baseline_both_accepted",
               "bystander_accepted_same_broker", "control_good_accepted_before_crl",
               "bystander_accepted_every_verify", "accept_good_same_run",
               "app_accept_good"}
REFUSE_KEYS = {"a_broker_refuses", "broker_refuses", "broker_refuses_d2", "broker_refuses_revoked",
               "refused", "revoked_cert_refused_at_tls", "refuses_revoked_by_crl",
               "1_broker_refuses", "refusal_alert_revoked", "broker_refusal",
               "revoked_by_repeated_quarantine_crl_and_keys", "app_revoked_refused_before_connack"}


def walk(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield path + "." + k, k, v
            yield from walk(v, path + "." + k)
    elif isinstance(o, list):
        for i, v in enumerate(o[:400]):
            yield from walk(v, f"{path}[{i}]")


def truth(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, dict):
        for k in ("accepted", "refused", "pass"):
            if isinstance(v.get(k), bool):
                return v[k]
    return None


def layer_of(v):
    if isinstance(v, dict):
        if v.get("layer"):
            return v["layer"]
        if "connack_rc" in v or "connack" in v:
            return "mqtt"
        ev = v.get("evidence")
        if isinstance(ev, dict):
            return layer_of(ev)
    return None


def family(rel: str, d) -> tuple[str, tuple[str, str]]:
    keys = set(d) if isinstance(d, dict) else set()
    if "/verify_r1_result_run" in rel or rel.startswith("results/r1/") or \
            (rel.endswith(".json") and "/verify_r1_" in rel):
        return "verify_r1", R1_LAB
    if "revocation_default_broker" in keys:
        return "r2_revocation_default_broker", R2_LAB
    if rel.startswith("results/r2/"):
        return "verify_r2", R2_LAB
    if "ca_proof" in rel:
        return "ca_proof (host)", HOST
    if "broker_ca_mismatch" in rel:
        return "broker_ca_mismatch", MISMATCH
    if "crl_hsm" in rel:
        return "crl_hsm_proof", R2_LAB
    if "/vm" in rel or "vm_" in Path(rel).name:
        return "vm_power_loss", VM_LAB
    if "crash" in rel:
        return "crash_window", R2_LAB
    if "powerloss" in rel or "campaign_" in rel:
        return "power_loss", R2_LAB
    if "count_" in Path(rel).name:
        return "power_loss", R2_LAB
    if rel.startswith("results/r2_followups/") and Path(rel).parent.name == "r2_followups":
        return "batch_summary", ("(summary of the raw files)", "(see the raw files)")
    return "other", ("?", "?")


def audit_file(rel: str) -> dict | None:
    try:
        d = json.loads((REPO / rel).read_text(encoding="utf-8"))
    except Exception:                                          # noqa: BLE001
        return None
    acc, ref = [], []
    for p, k, v in walk(d):
        if k in ACCEPT_KEYS and truth(v) is not None:
            acc.append((p, truth(v), layer_of(v)))
        elif k in REFUSE_KEYS and truth(v) is not None:
            ref.append((p, truth(v), layer_of(v)))
    if not acc and not ref:
        return None
    fam, (broker, ca) = family(rel, d)
    any_good = any(t for _, t, _ in acc)
    layers = sorted({l for _, t, l in acc if t and l})
    if ref and acc and any_good:
        verdict = "can-fail"
    elif ref:
        verdict = "COULD-NOT-FAIL"
    else:
        verdict = "accept-only"
    return {"file": rel, "family": fam, "broker": broker, "ca_trusted": ca,
            "refusal_claims": len(ref), "refusal_true": sum(1 for _, t, _ in ref if t),
            "accept_good_controls": len(acc), "accept_good_true": sum(1 for _, t, _ in acc if t),
            "accept_good_layers": layers or ["not recorded"],
            "accept_good_same_run": any_good, "verdict": verdict}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--md")
    a = ap.parse_args(argv)
    files = subprocess.run(["git", "ls-files", "results"], cwd=REPO, capture_output=True,
                           text=True, check=True).stdout.split()
    rows = [r for r in (audit_file(f) for f in files if f.endswith(".json")) if r]
    out = {"n_files_with_broker_claims": len(rows),
           "could_not_fail": [r["file"] for r in rows if r["verdict"] == "COULD-NOT-FAIL"],
           "rows": rows}
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1), encoding="utf-8")
    if a.md:
        fams: dict = {}
        for r in rows:
            fams.setdefault((r["family"], r["broker"], r["ca_trusted"]), []).append(r)
        L = ["| family | files | broker instance + config | CA it trusted | same-run accept-good | layer | verdict |",
             "|---|---|---|---|---|---|---|"]
        for (f, b, c), rs in sorted(fams.items()):
            v = sorted({r["verdict"] for r in rs})
            same = sum(r["accept_good_same_run"] for r in rs)
            lay = sorted({l for r in rs for l in r["accept_good_layers"]})
            L.append(f"| {f} | {len(rs)} | {b} | {c} | {same}/{len(rs)} | {', '.join(lay)} | {', '.join(v)} |")
        L += ["", "COULD-NOT-FAIL files:"] + ([f"- {x}" for x in out["could_not_fail"]] or ["- none"])
        Path(a.md).write_text("\n".join(L) + "\n", encoding="utf-8")
    print(json.dumps({"n": len(rows), "could_not_fail": out["could_not_fail"],
                      "by_verdict": {v: sum(r["verdict"] == v for r in rows)
                                     for v in ("can-fail", "COULD-NOT-FAIL", "accept-only")}},
                     indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
