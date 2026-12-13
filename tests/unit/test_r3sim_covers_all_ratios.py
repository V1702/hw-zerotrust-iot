"""Nightly R3 sim runs one runner per part: no CDC ratio and not the benches may drop out of the matrix."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_matrix_covers_benches_and_every_cdc_ratio():
    wf = (ROOT / ".github/workflows/nightly-r3-sim.yml").read_text(encoding="utf-8")
    parts = [p.strip() for p in re.search(r"part: \[([^\]]+)\]", wf).group(1).split(",")]
    src = (ROOT / "verify_r3.py").read_text(encoding="utf-8")
    ratios = re.findall(r'"([\d.]+)"', re.search(r"CDC_READS, CDC_RATIOS, CDC_PHYS = [^(]*\(([^)]*)\)", src).group(1))
    assert ratios
    assert sorted(parts) == sorted(["benches"] + [f"cdc {r}" for r in ratios])
