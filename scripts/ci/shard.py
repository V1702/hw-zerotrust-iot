"""Print the test files of shard I of N, balanced by recorded seconds (scripts/ci/durations.json, from one full run).
A file not in the table counts 5 s. Usage: python scripts/ci/shard.py I N [--history-only]
--history-only: only this shard's files listed in check_inputs.json suite.always_run (tests that read git history; never reused).
"""
import json
import sys
from pathlib import Path

i, n = int(sys.argv[1]), int(sys.argv[2])
dur = json.loads((Path(__file__).parent / "durations.json").read_text())
files = sorted(p.as_posix() for p in Path("tests").rglob("*.py") if (p.name.startswith("test_") or p.name.endswith("_test.py")) and "perf" not in p.parts)
load, out = [0] * n, [[] for _ in range(n)]
for f in sorted(files, key=lambda f: -dur.get(f, 5)):          # longest first onto the lightest shard
    k = load.index(min(load))
    load[k] += dur.get(f, 5)
    out[k].append(f)
mine = sorted(out[i])
if "--history-only" in sys.argv[3:]:
    always = set(json.loads((Path(__file__).parent / "check_inputs.json").read_text())["suite"]["always_run"])
    mine = [f for f in mine if f in always]
print("\n".join(mine))
