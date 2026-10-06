"""R2 item 1: ARP mutation control for the br0 MAC fix (in the gateway container).

    python -m deployment.r1.arp_mutation [--cycles 50]

The fix (1a715f8) pins br0's MAC. The claim is that an UNPINNED br0 re-addresses
the gateway whenever ports come and go, leaving devices with a stale neighbour
entry for 10.0.1.1 and a dead broker connection. This runs the same port
churn with the fix OFF and ON, through the harness's own ``make_bridge`` /
``attach_port``, and counts the casualties.

One cycle, on a fresh br0 (so cycles are independent):
  1. attach observer A and port X;
  2. A opens a TCP connection to broker:8883 -> A caches 10.0.1.1's MAC;
  3. X leaves (its netns is deleted: the 522def7 pattern, devices removed);
  4. port B attaches;
  5. A is checked: is its neighbour entry for 10.0.1.1 still br0's MAC, and
     does a NEW TCP connect to broker:8883 succeed (2 s)?
A cycle FAILS if A is left stale or its connect fails. Unpinned, br0 takes the
lowest port MAC, so it moves in step 3 iff X's MAC was the lowest (~1/2).

Run 2 (after run 1 on d783fa6, where fix ON failed 1/50 with a CORRECT
neighbour entry): every cycle uses fresh addresses (run 1 reused 10.0.2.2-.4,
so the gateway's own neighbour entry for A could be another cycle's MAC), and a
failed connect records diagnostics -- a 5 s retry, the gateway's neighbour
entry for A, A's and br0's counters. Diagnostics never change the verdict.

Writes /out/arp_mutation_raw.json.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time

from deployment.r1 import r1_harness as H


def _ns_tcp(ns: str) -> dict:
    p = H.sh(["ip", "netns", "exec", ns, sys.executable, "-m", "deployment.r1.probes",
              "tcp", json.dumps({"host": "broker", "port": 8883, "timeout": 2.0})],
             check=False, timeout=30)
    if p.returncode != 0:
        return {"connected": False, "probe_error": p.stderr.strip()[-300:]}
    return json.loads(p.stdout.strip().splitlines()[-1])


def _neigh(ns: str) -> dict:
    out = H.sh(["ip", "-n", ns, "neigh", "show", H.GW_DEV_IP], check=False).stdout.strip()
    m = re.search(r"lladdr ([0-9a-f:]{17})", out)
    return {"raw": out, "lladdr": m.group(1) if m else None}


def _teardown(*nss: str) -> None:
    for ns in nss:
        H.sh(["ip", "netns", "del", ns], check=False)
    H.sh(["ip", "link", "del", "br0"], check=False)


def _diag(ns: str, ip: str) -> dict:
    retry = H.sh(["ip", "netns", "exec", ns, sys.executable, "-m", "deployment.r1.probes",
                  "tcp", json.dumps({"host": "broker", "port": 8883, "timeout": 5.0})],
                 check=False, timeout=30).stdout.strip().splitlines()[-1:]
    return {"retry_5s": json.loads(retry[0]) if retry else None,
            "gateway_neigh_for_a": H.sh(["ip", "neigh", "show", ip], check=False).stdout.strip(),
            "a_link": H.sh(["ip", "-n", ns, "-s", "link"], check=False).stdout[-1200:],
            "br0_link": H.sh(["ip", "-s", "link", "show", "br0"], check=False).stdout[-800:],
            "a_route": H.sh(["ip", "-n", ns, "route"], check=False).stdout.strip()}


def cycle(i: int, fix: bool) -> dict:
    tag = "on" if fix else "off"
    a, x, b = f"m{tag}a{i}", f"m{tag}x{i}", f"m{tag}b{i}"
    base = (1000 if fix else 500) + 3 * i
    net = 10 if fix else 20                       # fresh addresses every cycle
    ip_a, ip_x, ip_b = (f"10.0.{net + k}.{2 + i}" for k in range(3))
    _teardown(a, x, b)
    H.make_bridge(fix)
    try:
        H.attach_port(base, a, ip_a, "A")
        H.attach_port(base + 1, x, ip_x, "X")
        pre = _ns_tcp(a)
        pre_diag = None if pre.get("connected") else _diag(a, ip_a)
        mac_cached = _neigh(a)
        br_before = H._br0_mac()
        H.sh(["ip", "netns", "del", x])
        H.attach_port(base + 2, b, ip_b, "B")
        br_after = H._br0_mac()
        neigh = _neigh(a)
        post = _ns_tcp(a)
        post_diag = None if post.get("connected") else _diag(a, ip_a)
    finally:
        _teardown(a, x, b)
    stale = neigh["lladdr"] is not None and neigh["lladdr"] != br_after
    return {"cycle": i, "fix_bridge_mac": fix, "precondition_connect": pre.get("connected"),
            "neigh_before": mac_cached, "br0_before": br_before, "br0_after": br_after,
            "br0_moved": br_before != br_after, "neigh_after": neigh,
            "stale_neighbour": stale, "connect_after": post, "ip_a": ip_a,
            "precondition_diag": pre_diag, "connect_diag": post_diag,
            "failed": bool(stale or not post.get("connected"))}


def run(n: int, fix: bool) -> dict:
    rows = [cycle(i, fix) for i in range(n)]
    return {"fix_bridge_mac": fix, "cycles": n,
            "precondition_failed": sum(not r["precondition_connect"] for r in rows),
            "br0_moved": sum(r["br0_moved"] for r in rows),
            "stale_neighbour": sum(r["stale_neighbour"] for r in rows),
            "connect_failed": sum(not r["connect_after"].get("connected") for r in rows),
            "failed": sum(r["failed"] for r in rows), "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=50)
    args = ap.parse_args()
    H.sh(["sysctl", "-w", "net.ipv4.ip_forward=1"])
    H.sh(["nft", "-f", "-"], input=(
        "table ip ztnat {\n"
        "  chain post { type nat hook postrouting priority 100; "
        "ip saddr 10.0.0.0/16 oifname \"eth0\" masquerade; }\n}\n"))
    t0 = time.time()
    R = {"started": t0, "off": run(args.cycles, False), "on": run(args.cycles, True)}
    R["elapsed_s"] = round(time.time() - t0, 1)
    H.OUT.mkdir(parents=True, exist_ok=True)
    (H.OUT / "arp_mutation_raw.json").write_text(json.dumps(R, indent=1))
    for k in ("off", "on"):
        r = R[k]
        print(f"[arp] fix {k.upper()}: failed {r['failed']}/{r['cycles']} "
              f"(stale {r['stale_neighbour']}, connect_failed {r['connect_failed']}, "
              f"br0_moved {r['br0_moved']}, precondition_failed {r['precondition_failed']})",
              flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
