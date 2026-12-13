#!/usr/bin/env python3
"""One part of Nightly R3 sim, judged by verify_r3's own rules.

    r3sim_part.py benches        verify_r3 stage sim
    r3sim_part.py cdc <ratio>    verify_r3 stage cdc at that one ring/clk ratio (reads and rules unchanged)
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import verify_r3  # noqa: E402


def main(argv: list[str]) -> int:
    if argv == ["benches"]:
        stage = "sim"
    elif len(argv) == 2 and argv[0] == "cdc" and argv[1] in verify_r3.CDC_RATIOS:
        stage, verify_r3.CDC_RATIOS = "cdc", (argv[1],)
    else:
        print(f"usage: r3sim_part.py benches | cdc <{'|'.join(verify_r3.CDC_RATIOS)}>")
        return 2
    sys.argv = ["verify_r3.py", "--stages", stage]
    return verify_r3.main()


if __name__ == "__main__":
    from core.result_store import require_committed_tree
    require_committed_tree(verify_r3.__file__)
    sys.exit(main(sys.argv[1:]))
