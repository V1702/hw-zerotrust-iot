#!/usr/bin/env python3
"""pki_lifecycle.py -- inventory every PKI object and renew what is renewable.

    python deployment/scripts/pki_lifecycle.py --check
    python deployment/scripts/pki_lifecycle.py --check --json
    python deployment/scripts/pki_lifecycle.py --renew
    python deployment/scripts/pki_lifecycle.py --renew --threshold 45

WHY THIS EXISTS (P4.8 §7.1, option 2 -- the recurrence decision)
===============================================================
P4.8 armed ``ZT_PKI_CRL``, which makes revocation checking **fail closed**.
That is the correct posture and it bought a liability: when ``crl.pem``'s
``nextUpdate`` passes, EVERY mTLS handshake breaks, and the CRL's validity
window is 30 days. Leaves are 90. So the system now has recurring, dated,
fleet-wide outages on a timer, and the only thing standing between it and one
of them is a human remembering.

``reissue_crl.sh`` and ``reissue_leaf.sh`` already make each renewal safe. What
did not exist was anything that KNEW WHEN. This is that: a scheduler's payload.

WHAT IT WILL AND WILL NOT DO
----------------------------
It renews the two things that have a safe, verified tool:

  * the CRL          -> ``reissue_crl.sh``
  * any leaf         -> ``reissue_leaf.sh <name>``

It **refuses to renew the root (2036) or the intermediate (2031)**, and reports
them instead. There is no safe automated tool for those -- the only thing in the
repo that reissues them is ``gen_pki.sh``, which mints a NEW ROOT and
invalidates every enrolled device. An automation that reaches for that at 3 a.m.
because a number went below a threshold is worse than no automation, so the
refusal is structural: ``gen_pki.sh`` is not reachable from this file.

WHY IT DOES NOT USE ``check_pki()``
----------------------------------
``check_pki()`` is a **readiness probe** and is deliberately blind to 3 of the 5
leaves (P4.8 F10 -- the user ruled it stays that way). A readiness probe answers
"can this host serve now"; a renewal scheduler must answer "what is on a clock",
and those are different questions over different sets. This walks ``certs/``
itself so a device leaf cannot expire unseen by the thing whose whole job is to
see it.

EXIT CODES (these are the scheduler's interface -- do not renumber)
------------------------------------------------------------------
  0  nothing needs attention (or: everything that needed it was renewed)
  1  something needs attention and this tool CANNOT fix it (root/intermediate
     inside the window, an expired object, an unparseable file)
  2  --check found work that ``--renew`` would do. Not an error; a signal.
  3  a renewal was attempted and FAILED. The underlying script printed why.
     Takes precedence over 1: an expired CRL whose renewal failed is a 3.

FAILURES RAISE AND ALERT (R1 close-out)
--------------------------------------
From 2026-09-25 to 2026-10-05 every scheduled run exited 3 and the log said
why -- ``execvpe(/bin/bash) failed`` -- and nobody read it, so the CRL expired
on 2026-10-04. The cause: the task's PATH put ``System32/bash.exe``
(the WSL launcher) first, and since Docker Desktop the default WSL distro is
``docker-desktop``, which has no ``/bin/bash``. ``_bash()`` now refuses the WSL
launcher and finds Git Bash. And an exit code in a log is not an alert: a failed
renewal now raises :class:`RenewalFailed`, and ``--renew`` POSTs an alert to
``ZT_ALERT_WEBHOOK_URL`` for any outcome that needs a human (exit 1 or 3). If no
webhook is armed, or the POST fails, that is printed to stderr as well.

NOTE: ``certs/`` is gitignored and has never been committed. Everything this
touches is local to the host it runs on.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _crl_stage():
    """core.zerotrust.crl_stage: the same compare readiness uses (R2)."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from core.zerotrust import crl_stage
    return crl_stage
CERTS = ROOT / "certs"
#: The broker's copy of the CRL (bind-mounted as /mosquitto/certs/crl.pem; the
#: DEFAULT mosquitto.conf enforces it). It must stay byte-identical to
#: certs/crl.pem, or the broker enforces a stale revocation list (R2 pre-task 3).
BROKER_CRL = ROOT / "config" / "mosquitto" / "certs" / "crl.pem"

#: Renew a certificate with this many days left OR FEWER (``<=``). THE one renewal
#: constant. It must be strictly ABOVE ``gateway.startup.PKI_EXPIRY_WARN_DAYS`` (30)
#: and strictly below the 90-day leaf validity: at 30 (the old value, with ``<``) a
#: leaf with exactly 30 days left sat in the warn window and was not renewed
#: (P4.9, 2026-11-02), and a value >= 90 would renew a fresh leaf on every run.
#: ``days_remaining`` is whole days, floored.
DEFAULT_THRESHOLD_DAYS = 45

#: The CRL needs its OWN, SHORTER threshold, and this is not a nicety.
#: ``reissue_crl.sh`` issues a 30-day CRL, so a freshly renewed CRL is ALREADY
#: inside a 30-day window -- the tool would renew it on every single run,
#: forever, rewriting a security-critical file daily for no reason and burying
#: any real event in the noise. A renewal threshold must be strictly less than
#: the validity it renews. R2 follow-ups (2026-10-14): 12 days, so the FIRST daily
#: attempt lands at >= 11 days before nextUpdate (renewal "at least 10 days
#: before"), with 12 consecutive daily chances before the fail-closed outage and
#: the gateway's start-up warning (gateway.startup.CRL_WARN_DAYS = 7) in between.
DEFAULT_CRL_THRESHOLD_DAYS = 12

#: Filenames that are NOT leaves and must never be handed to reissue_leaf.sh.
_CA_STEMS = {"ca", "intermediate", "ca-chain"}


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _load_cert(path: Path):
    from cryptography import x509
    return x509.load_pem_x509_certificate(path.read_bytes())


def inventory(certs_dir: Path | None = None, now=None,
              broker_crl: Path | None = None) -> list[dict]:
    """Every certificate in *certs_dir*, plus the CRL, with days remaining.

    Each entry: ``{kind, name, path, not_after, days_remaining, renewable,
    tool}``. ``renewable`` is False for the CA objects -- see the module
    docstring. Sorted soonest-first so the caller reads the deadline first.
    """
    if broker_crl is None and certs_dir is None:
        broker_crl = BROKER_CRL
    certs_dir = certs_dir or CERTS
    now = now or _now()
    out: list[dict] = []
    if not certs_dir.is_dir():
        return out

    for path in sorted(certs_dir.glob("*.crt")):
        stem = path.stem
        if path.name.endswith(".bak") or ".bak." in path.name:
            continue
        is_ca = stem in _CA_STEMS
        try:
            cert = _load_cert(path)
        except Exception as exc:                          # noqa: BLE001
            out.append({"kind": "unparseable", "name": stem, "path": str(path),
                        "not_after": None, "days_remaining": None,
                        "renewable": False, "tool": None,
                        "error": f"{type(exc).__name__}: {str(exc)[:120]}"})
            continue
        not_after = cert.not_valid_after_utc
        out.append({
            "kind": "ca" if is_ca else "leaf",
            "name": stem,
            "path": str(path),
            "not_after": not_after.isoformat(),
            "days_remaining": (not_after - now).days,
            "renewable": not is_ca,
            "tool": None if is_ca else f"reissue_leaf.sh {stem}",
        })

    crl = certs_dir / "crl.pem"
    if crl.exists():
        try:
            from cryptography import x509
            parsed = x509.load_pem_x509_crl(crl.read_bytes())
            nxt = parsed.next_update_utc
            out.append({"kind": "crl", "name": "crl", "path": str(crl),
                        "not_after": nxt.isoformat(),
                        "days_remaining": (nxt - now).days,
                        "renewable": True, "tool": "reissue_crl.sh"})
        except Exception as exc:                          # noqa: BLE001
            out.append({"kind": "unparseable", "name": "crl", "path": str(crl),
                        "not_after": None, "days_remaining": None,
                        "renewable": False, "tool": None,
                        "error": f"{type(exc).__name__}: {str(exc)[:120]}"})
        # The broker's copy: missing or different = the broker is enforcing a
        # stale (or no) CRL. Drift has no clock (days_remaining None) and is
        # always due -- see classify(); reissue_crl.sh re-stages.
        if broker_crl is not None:
            staged = Path(broker_crl)
            state = _crl_stage().compare(crl, staged)["state"]
            if state not in ("match", "absent"):
                out.append({"kind": "crl_stage", "name": "broker_crl",
                            "path": str(staged), "not_after": f"copy {state}",
                            "days_remaining": None, "renewable": True,
                            "tool": "reissue_crl.sh", "stage_state": state})

    out.sort(key=lambda e: (e["days_remaining"] is None,
                            e["days_remaining"] if e["days_remaining"]
                            is not None else 0))
    return out


def _leaf_due(days: int, limit: int) -> bool:
    """Certificates (and CAs, which are only reported): inclusive, P4.9 fix."""
    return days <= limit


def _crl_due(days: int, limit: int) -> bool:
    """The CRL rule is NOT changed: renew below 12 d (owner ruling 2026-12-04)."""
    return days < limit


def _is_due(entry: dict, threshold: int, crl_threshold: int) -> bool:
    """The one place 'is this object due' is decided (classify AND the printout)."""
    if entry["kind"] == "crl_stage":          # broker-CRL drift: always due
        return True
    days = entry["days_remaining"]
    if days is None:
        return False
    if entry["kind"] == "crl":
        return _crl_due(days, crl_threshold)
    return _leaf_due(days, threshold)


def classify(entries: list[dict], threshold: int,
             crl_threshold: int = DEFAULT_CRL_THRESHOLD_DAYS) -> dict:
    """Split an inventory into what this tool can fix and what it cannot."""
    # broker-CRL drift is always due, whatever the thresholds or the clock
    due = [e for e in entries if _is_due(e, threshold, crl_threshold)]
    return {
        "renewable": [e for e in due if e["renewable"]],
        # An expired object is NOT quietly folded into "renewable": something
        # is already broken and an operator must know that renewal is a repair,
        # not maintenance.
        "expired": [e for e in due
                    if e["days_remaining"] is not None
                    and e["days_remaining"] < 0],
        "manual": [e for e in due if not e["renewable"]],
        "unparseable": [e for e in entries if e["kind"] == "unparseable"],
    }


class RenewalFailed(RuntimeError):
    """One or more renewals failed; ``results`` holds every attempt."""

    def __init__(self, results: list[dict]):
        self.results = results
        bad = [r for r in results if not r["ok"]]
        super().__init__("renewal FAILED: " + "; ".join(
            f"{r['name']} rc={r['returncode']}: {r['log'][-200:]}" for r in bad))


#: Launchers that run bash INSIDE WSL, not a Windows bash. Their /bin/bash is
#: whatever the default distro has -- on this host docker-desktop, i.e. none.
_WSL_LAUNCHER_DIRS = (r"\windows\system32", r"\microsoft\windowsapps")
_GIT_BASH_CANDIDATES = (r"C:\Program Files\Git\bin\bash.exe",
                        r"C:\Program Files\Git\usr\bin\bash.exe")


def _is_wsl_launcher(path: str) -> bool:
    return any(d in path.lower() for d in _WSL_LAUNCHER_DIRS)


def _tool_failure(log: str) -> RenewalFailed:
    return RenewalFailed([{"name": "bash", "kind": "tool", "ok": False,
                           "returncode": None, "log": log}])


def _bash() -> str:
    """A bash that runs the scripts on THIS host, never the WSL launcher."""
    if os.name != "nt":
        found = shutil.which("bash")
        if not found:
            raise _tool_failure("no bash on PATH")
        return found
    for d in os.environ.get("PATH", "").split(os.pathsep):
        cand = os.path.join(d, "bash.exe")
        if d and os.path.isfile(cand) and not _is_wsl_launcher(cand):
            return cand
    for cand in _GIT_BASH_CANDIDATES:
        if os.path.isfile(cand):
            return cand
    raise _tool_failure("no Windows bash found (only the WSL launcher); "
                        "install Git for Windows")


def send_alert(payload: dict) -> str:
    """POST *payload* to ZT_ALERT_WEBHOOK_URL. Returns a one-line outcome.

    Never raises: the caller is already on a failure path and its exit code
    must survive a dead pager. Every non-delivery is printed to stderr.
    """
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from core.ai_defense.alert_webhook import default_webhook_url, post_alert
    try:
        url = default_webhook_url()
    except Exception as exc:  # noqa: BLE001
        msg = f"ALERT NOT SENT: ZT_ALERT_WEBHOOK_URL unusable: {exc}"
    else:
        if not url:
            msg = "ALERT NOT SENT: ZT_ALERT_WEBHOOK_URL is not set"
        else:
            try:
                return f"alert delivered: HTTP {post_alert(url, payload)}"
            except Exception as exc:  # noqa: BLE001
                msg = f"ALERT NOT SENT: {exc}"
    print(msg, file=sys.stderr)
    return msg


#: R2 Step 4: the CRL is signed in the CA container through PKCS#11 (the key is
#: only in the ztiot-ca-token volume), never by a script on this host. Docker
#: not running -> ca.sh exits 4 -> the renewal FAILS (exit 3) and nothing is staged.
_IN_CA_CONTAINER = {"reissue_crl.sh": ("deployment/ca/ca.sh", "reissue-crl")}


def _docker_up(timeout: float = 30) -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True,
                              timeout=timeout).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


_DOCKER_DESKTOP = r"C:\Program Files\Docker\Docker\Docker Desktop.exe"


def _launch_docker_desktop() -> bool:
    """Start Docker Desktop (Windows only). True if a launch was attempted."""
    if os.name != "nt" or not os.path.isfile(_DOCKER_DESKTOP):
        return False
    try:
        subprocess.Popen([_DOCKER_DESKTOP], close_fds=True)
        return True
    except OSError:
        return False


def ensure_docker(wait_s: int | None = None, poll_s: int = 10, *, probe=None,
                  launch=None, sleep=None, clock=None) -> tuple[bool, str]:
    """Docker is a STATED dependency of every renewal (the CA key lives only in the
    token volume; there is no key-file fallback and there must never be one).

    Up -> go. Down -> try to start Docker Desktop once, poll every *poll_s* until a
    MONOTONIC deadline *wait_s* (``ZT_DOCKER_WAIT_S``, default 300) after entry, each
    probe's timeout capped to what is left, so a slow ``docker info`` cannot stretch the
    total past ``wait_s`` + 1 s. ``wait_s == 0`` probes once and never launches (the test
    suite's setting). Still down -> ``(False, reason)``: the caller exits 3 and alerts.
    """
    import time
    probe, launch = probe or _docker_up, launch or _launch_docker_desktop
    sleep, clock = sleep or time.sleep, clock or time.monotonic
    if wait_s is None:
        try:
            wait_s = int(os.environ.get("ZT_DOCKER_WAIT_S", "300"))
        except ValueError:
            wait_s = 300
    deadline = clock() + wait_s
    if probe(min(30, wait_s) if wait_s > 0 else 30):
        return True, "docker up"
    if wait_s > 0:
        launch()
        while clock() < deadline:
            sleep(min(poll_s, deadline - clock()))
            if probe(max(1, min(30, deadline - clock()))):
                return True, "docker up after waiting"
    return False, (f"Docker is not running and did not come up within {wait_s}s: "
                   "renewal needs Docker Desktop (the CA token volume); "
                   "start it and re-run `schtasks /Run /TN ZTIOT-PKI-Renewal`")


_CA_READY: tuple[bool, str] | None = None


def _ca_ready() -> tuple[bool, str]:
    """Once per process, so four leaves and the CRL do not each wait out the budget."""
    global _CA_READY
    if _CA_READY is None:
        _CA_READY = ensure_docker()
    return _CA_READY


def _run(script: str, *args: str) -> tuple[int, str]:
    ready, why = _ca_ready()
    if not ready:
        return 4, why             # 4 = ca.sh's own "fail closed, Docker down"
    if script in _IN_CA_CONTAINER:
        rel, sub = _IN_CA_CONTAINER[script]
        path, args = ROOT / rel, (sub, *args)
    else:
        path = ROOT / "deployment" / "scripts" / script
    # bash, not sh: both scripts are `set -euo pipefail` and use bashisms.
    # PYTHON: reissue_crl.sh stages the broker copy with core.zerotrust.crl_stage
    proc = subprocess.run([_bash(), str(path), *args], cwd=str(ROOT),
                          capture_output=True, text=True,
                          env={**os.environ, "PYTHON": sys.executable})
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def renew(targets: list[dict]) -> list[dict]:
    """Run the safe tool for each renewable *target*. Never gen_pki.sh."""
    results = []
    try:
        bash = _bash()
    except RenewalFailed as exc:
        raise RenewalFailed([{**exc.results[0], "name": e["name"],
                              "kind": e["kind"]} for e in targets]) from None
    del bash
    crl_done = False
    for entry in targets:
        if entry["kind"] in ("crl", "crl_stage") and crl_done:
            continue            # one reissue_crl.sh renews AND re-stages both copies
        if not entry["renewable"]:                        # pragma: no cover
            raise AssertionError(
                f"refusing to auto-renew {entry['name']}: no safe tool exists. "
                "The only script that reissues a CA is gen_pki.sh, which mints "
                "a NEW ROOT.")
        if entry["kind"] in ("crl", "crl_stage"):
            code, log = _run("reissue_crl.sh")
            crl_done = True
        else:
            code, log = _run("reissue_leaf.sh", entry["name"])
        results.append({"name": entry["name"], "kind": entry["kind"],
                        "ok": code == 0, "returncode": code,
                        "log": log.strip()})
    if any(not r["ok"] for r in results):
        raise RenewalFailed(results)
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="report only; change nothing (the default)")
    mode.add_argument("--renew", action="store_true",
                      help="renew everything inside the threshold that has a "
                           "safe tool")
    ap.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD_DAYS,
                    help=f"act on CERTIFICATES with this many days left or fewer "
                         f"(default {DEFAULT_THRESHOLD_DAYS})")
    ap.add_argument("--crl-threshold", type=int,
                    default=DEFAULT_CRL_THRESHOLD_DAYS,
                    help=f"days before expiry to act on the CRL, which has a "
                         f"much shorter validity window than a leaf "
                         f"(default {DEFAULT_CRL_THRESHOLD_DAYS})")
    ap.add_argument("--json", action="store_true",
                    help="machine-readable output for a scheduler's log")
    args = ap.parse_args(argv)

    entries = inventory()
    buckets = classify(entries, args.threshold, args.crl_threshold)
    report = {"generated": _now().isoformat(), "threshold_days": args.threshold,
              "crl_threshold_days": args.crl_threshold,
              "inventory": entries, **buckets, "renewals": []}

    failed = False
    if args.renew and buckets["renewable"]:
        try:
            report["renewals"] = renew(buckets["renewable"])
        except RenewalFailed as exc:
            report["renewals"] = exc.results
            failed = True
        failed = failed or any(not r["ok"] for r in report["renewals"])
        # Re-inventory: the point of the run is the state it LEAVES, not the
        # state it found. A renewal that silently no-ops shows up here.
        report["inventory_after"] = inventory()

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"PKI inventory ({len(entries)} objects), threshold "
              f"{args.threshold}d certs / {args.crl_threshold}d CRL")
        for e in entries:
            days = e["days_remaining"]
            due = _is_due(e, args.threshold, args.crl_threshold)
            flag = "->" if due else "  "
            print(f" {flag} {e['kind']:<12} {e['name']:<14} "
                  f"{days if days is not None else '??':>5}d  "
                  f"{e['not_after'] or e.get('error', '')}")
        for r in report["renewals"]:
            print(f"\n== renew {r['name']}: "
                  f"{'OK' if r['ok'] else 'FAILED'}\n{r['log']}")
        for e in buckets["manual"]:
            print(f"\n!! {e['name']} is inside the window and has NO safe "
                  f"automated tool. Renewing a CA is a fleet event; do it "
                  f"deliberately, not on a timer.")
        for e in buckets["unparseable"]:
            print(f"\n!! {e['name']} could not be parsed: {e.get('error')}")

    if failed:
        code = 3
    elif buckets["unparseable"] or buckets["manual"] or buckets["expired"]:
        code = 1
    else:
        code = None
    if code is not None:
        if args.renew:
            after = report.get("inventory_after", entries)
            send_alert({
                "source": "pki_lifecycle", "severity": "critical",
                "exit_code": code,
                "summary": ("PKI renewal FAILED" if code == 3 else
                            "PKI needs a human (expired / manual / unparseable)"),
                "failed": [{"name": r["name"], "returncode": r["returncode"],
                            "log_tail": r["log"][-300:]}
                           for r in report["renewals"] if not r["ok"]],
                "expired": [e["name"] for e in after
                            if (e.get("days_remaining") or 0) < 0],
                "manual": [e["name"] for e in buckets["manual"]],
                "generated": report["generated"]})
        return code
    if args.renew:
        return 0
    return 2 if buckets["renewable"] else 0


if __name__ == "__main__":                                # pragma: no cover
    sys.exit(main())
