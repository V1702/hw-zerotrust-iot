import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


CHECKER = Path(__file__).resolve().parents[2] / "scripts/ci/check_cocotb_results.py"


@pytest.mark.parametrize(
    ("xml", "accepted"),
    [
        ('<testsuites><testsuite><testcase name="good"/></testsuite></testsuites>', True),
        ('<testsuite><testcase name="bad"><failure/></testcase></testsuite>', False),
        ('<testsuite><testcase name="bad"><error/></testcase></testsuite>', False),
        ('<testsuite><testcase name="missing"><skipped/></testcase></testsuite>', False),
        ("<testsuites/>", False),
        ("<testsuites", False),
        (None, False),
    ],
    ids=["pass", "assertion", "error", "all-skipped", "empty", "invalid", "missing"],
)
def test_cocotb_result_checker(tmp_path, xml, accepted):
    result = tmp_path / "results.xml"
    if xml is not None:
        result.write_text(xml, encoding="utf-8")
    run = subprocess.run([sys.executable, str(CHECKER), str(result)], capture_output=True)
    assert run.returncode == (0 if accepted else 1), run.stderr.decode()


MAKE_BIN = shutil.which("make") or shutil.which("mingw32-make")
PASSING = '<testsuite><testcase name="good"/></testsuite>'
STUB = """import os, sys
from pathlib import Path
if os.environ["STUB_WRITES"] in " ".join(sys.argv):
    Path(sys.argv[sys.argv.index("-C") + 1], "results.xml").write_text(os.environ["PASSING"])
"""


# A simulator that exits 0 without writing results must not be judged on an older report.
@pytest.mark.skipif(MAKE_BIN is None, reason="GNU make not installed")
@pytest.mark.parametrize(
    ("target", "writes", "accepted"),
    [
        ("sim-heartbeat", "never", False),
        ("sim-puf", "never", False),
        ("sim-crypto", "MODULE=test_sha256", False),  # AES must not reuse an old report
        ("sim-crypto", "MODULE=test_aes256", False),  # SHA must not reuse the AES report
        ("sim-heartbeat", "-C", True),
        ("sim-puf", "-C", True),
        ("sim-crypto", "-C", True),
    ],
    ids=["heartbeat-stale", "block-stale", "aes-stale", "sha-stale",
         "heartbeat-good", "block-good", "crypto-good"],
)
def test_make_sim_ignores_an_older_results_xml(tmp_path, target, writes, accepted):
    tb = tmp_path / "tb"
    tb.mkdir()
    (tb / "results.xml").write_text(PASSING, encoding="utf-8")
    stub = tmp_path / "stub.py"
    stub.write_text(STUB, encoding="utf-8")
    python = Path(sys.executable).as_posix()
    overrides = {name: tb.as_posix() for name in ("MISC_TB", "PUF_TB", "CRYPTO_TB")}
    overrides.update(
        IN_DOCKER="1",
        SIM_DIR=(tmp_path / "sim").as_posix(),
        RPT_DIR=(tmp_path / "reports").as_posix(),
        MAKE=f"{python} {stub.as_posix()}",
        CHECK_COCOTB=f"{python} '{CHECKER.as_posix()}'",
    )
    run = subprocess.run(
        [MAKE_BIN, target, *(f"{k}={v}" for k, v in overrides.items())],
        cwd=CHECKER.parents[2] / "vlsi",
        env={**os.environ, "STUB_WRITES": writes, "PASSING": PASSING},
        capture_output=True, text=True,
    )
    assert (run.returncode == 0) is accepted, run.stdout + run.stderr
