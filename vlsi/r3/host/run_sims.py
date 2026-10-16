"""Run the R3 cocotb benches (RTL-SIM) in ztiot-vlsi:v9-r3. From the repo root:

    python -m vlsi.r3.host.run_sims [aes sha core ...]

Regenerates nothing: it REFUSES to run if vlsi/r3/rtl/r3_consts.svh is stale (the RTL hash
it carries must match the RTL being simulated). Writes vlsi/r3/tb/result_<tb>.json per bench
and prints a one-line verdict per bench; exit 0 iff every bench passed.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from vlsi.r3.host import gen_r3_consts

REPO = Path(__file__).resolve().parents[3]
TB = REPO / "vlsi" / "r3" / "tb"
IMAGE = "ztiot-vlsi:v9-r3"


def run(tb: str, extra_env: dict | None = None, timeout: int = 3600) -> dict:
    env = {"R3_REPO": "/repo", "PYTHONPATH": "/repo",
           "R3_RTL_HASH": gen_r3_consts.rtl_hash().hex(),
           "R3_TB_RESULT": f"/repo/vlsi/r3/tb/result_{tb}.json",
           "R3_VECTORS": "/repo/vlsi/r3/tb/vectors.json", **(extra_env or {})}
    res_path = TB / f"result_{tb}.json"
    res_path.unlink(missing_ok=True)
    cmd = ["docker", "run", "--rm", "-v", f"{REPO}:/repo", "-w", "/repo/vlsi/r3/tb"]
    for k, v in env.items():
        cmd += ["-e", f"{k}={v}"]
    make_vars = [f"{k}={v}" for k, v in (extra_env or {}).items()]
    cmd += [IMAGE, "sh", "-c", f"rm -rf build_{tb} results.xml && make TB={tb} "
            + " ".join(make_vars) + " 2>&1 | tail -40"]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    out = p.stdout + p.stderr
    fail = ("FAIL=0" not in out.replace(" ", "")) and ("FAIL" in out or "Error" in out)
    passed = "TESTS=" in out.replace(" ", "") and "FAIL=0" in out.replace(" ", "")
    result = json.loads(res_path.read_text()) if res_path.exists() else None
    return {"tb": tb, "pass": bool(passed and not fail), "elapsed_s": round(time.time() - t0, 1),
            "result": result, "log_tail": out[-3000:]}


def main(argv: list[str]) -> int:
    if gen_r3_consts.OUT.read_text(encoding="utf-8") != gen_r3_consts.render():
        print("REFUSED: vlsi/r3/rtl/r3_consts.svh is stale -- run python -m vlsi.r3.host.gen_r3_consts")
        return 2
    benches = argv or ["aes", "sha", "core"]
    ok = True
    for tb in benches:
        r = run(tb)
        ok &= r["pass"]
        print(f"[{'PASS' if r['pass'] else 'FAIL'}] {tb} ({r['elapsed_s']} s)")
        if not r["pass"]:
            print(r["log_tail"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
