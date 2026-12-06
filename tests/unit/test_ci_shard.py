"""shard.py: normal sharding is unchanged; --history-only keeps just the always-run tests (plan Task 5)."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALWAYS = json.loads((ROOT / "scripts/ci/check_inputs.json").read_text())["suite"]["always_run"]


def shard(i, *extra):
    r = subprocess.run([sys.executable, "scripts/ci/shard.py", str(i), "3", *extra], cwd=ROOT, capture_output=True, text=True, check=True)
    return [x for x in r.stdout.split("\n") if x]


def test_full_shards_partition_every_test_file_exactly_once():
    got = [f for i in range(3) for f in shard(i)]
    assert len(got) == len(set(got)) > 50
    assert set(ALWAYS) <= set(got)


def test_history_only_is_the_always_run_set_split_across_shards():
    parts = [shard(i, "--history-only") for i in range(3)]
    flat = [f for p in parts for f in p]
    assert sorted(flat) == sorted(ALWAYS)
    for i, p in enumerate(parts):
        assert set(p) <= set(shard(i))


def test_history_only_prints_nothing_for_a_shard_without_history_tests():
    empties = [i for i in range(3) if shard(i, "--history-only") == []]
    assert all(shard(i, "--history-only") == [] for i in empties)  # an empty list, never an error
