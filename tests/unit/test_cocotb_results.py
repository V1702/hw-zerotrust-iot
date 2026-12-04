from pathlib import Path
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
