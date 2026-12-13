"""C-07 (#28) -- the P4.9 renewal fix.

What the owner ruled (issue #28, correction 2026-12-04; vlsi/BUGS_FIXED.md):

  * P4.9 has ONE rule defect: the leaf renewal boundary equalled the warn window
    (renew ``< 30``, warn ``< 30``), so a leaf with exactly 30 days left was in
    the warning window and was not renewed. Fix: renew at ``<= 45`` days, one
    constant, strictly above the warn window and strictly below the leaf
    validity. The CRL rule (30 d lifetime, renew ``< 12``, warn ``< 7``) is NOT
    a defect and is not changed.
  * Manual tools (``reissue_leaf.sh``, ``ca.sh``) must log to
    ``logs/pki_lifecycle.log``.
  * Renewal must not silently depend on Docker Desktop being up and on an
    active logon (cause of the 2026-12-03 CRL lapse).
  * The task XML is generated in the repo; L-02 installs it.

Every negative check below is shown failing with its guard disabled, per rule:
the ``*_misses`` / ``*_problems`` helpers return the list of broken
expectations, the real code must return ``[]`` (the accepts-good case) and each
mutant must return a non-empty, specific list.

The boundary expectations carry the registered number (45) as a LITERAL, not by
reading the constant under test: a test that reads its own answer cannot fail.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from gateway.startup import PKI_EXPIRY_WARN_DAYS

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "deployment" / "scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pki_lifecycle = _load("pki_lifecycle_c07", SCRIPTS / "pki_lifecycle.py")

#: The registered renewal boundary (issue #28: "renew <= 45 d before expiry").
RENEW_WITHIN = 45
CRL_RENEW_BELOW = 12          # unchanged, owner ruling 2026-12-04


@pytest.fixture(autouse=True)
def _never_page_a_human(monkeypatch):
    monkeypatch.delenv("ZT_ALERT_WEBHOOK_URL", raising=False)


def _entry(kind, name, days):
    return {"kind": kind, "name": name, "path": f"/x/{name}",
            "not_after": "2026-01-01T00:00:00+00:00", "days_remaining": days,
            "renewable": kind != "ca", "tool": None}


def _due_by_default_cli(monkeypatch, capsys, kind, days) -> bool:
    """Is a *kind* object with *days* left due under the DEFAULT thresholds?

    Goes through ``main()`` so the argparse defaults (the constants) and the
    classification are both on the path being tested.
    """
    monkeypatch.setattr(pki_lifecycle, "inventory",
                        lambda *a, **k: [_entry(kind, "x", days)])
    pki_lifecycle.main(["--check", "--json"])
    return bool(json.loads(capsys.readouterr().out)["renewable"])


# --------------------------------------------------------------------------- #
# 1. The leaf boundary
# --------------------------------------------------------------------------- #
#: (days left, must be due). 30 and 31 are warn+0 and warn+1: the exact
#: 2026-11-02 case that was in the warn window and not renewed.
_LEAF_CASES = [(PKI_EXPIRY_WARN_DAYS, True), (PKI_EXPIRY_WARN_DAYS + 1, True),
               (RENEW_WITHIN - 1, True), (RENEW_WITHIN, True),
               (RENEW_WITHIN + 1, False), (89, False)]


def _leaf_boundary_misses(monkeypatch, capsys) -> list[tuple[int, bool]]:
    return [(d, want) for d, want in _LEAF_CASES
            if _due_by_default_cli(monkeypatch, capsys, "leaf", d) != want]


def test_leaf_boundary_day_before_of_and_after(monkeypatch, capsys):
    """44, 45 renewed; 46 not. ACCEPTS-GOOD."""
    assert _leaf_boundary_misses(monkeypatch, capsys) == []


def test_every_day_inside_the_warn_window_is_renewed_the_P49_gap(monkeypatch, capsys):
    """The defect, stated as a property: nothing the gateway WARNS about is left
    un-renewed by the scheduler."""
    gap = [d for d in range(0, PKI_EXPIRY_WARN_DAYS + 1)
           if not _due_by_default_cli(monkeypatch, capsys, "leaf", d)]
    assert gap == [], f"warned but not renewed at days_remaining={gap}"


@pytest.mark.parametrize("name,patch,expected_misses", [
    # R1: the constant is back at the warn window (the P4.9 defect itself)
    ("constant_30", lambda m: m.setattr(pki_lifecycle, "DEFAULT_THRESHOLD_DAYS", 30),
     [(31, True), (44, True), (45, True)]),
    # R2: the comparison is exclusive (off by one at the boundary day)
    ("exclusive_compare", lambda m: m.setattr(pki_lifecycle, "_leaf_due",
                                              lambda days, limit: days < limit),
     [(45, True)]),
    # R3: the rule is disabled outright
    ("never_due", lambda m: m.setattr(pki_lifecycle, "_leaf_due",
                                      lambda days, limit: False),
     [(30, True), (31, True), (44, True), (45, True)]),
    # R4: renews too early (churn side): the boundary moved up
    ("constant_60", lambda m: m.setattr(pki_lifecycle, "DEFAULT_THRESHOLD_DAYS", 60),
     [(46, False)]),
])
def test_leaf_boundary_is_caught_with_each_guard_disabled(
        monkeypatch, capsys, name, patch, expected_misses):
    patch(monkeypatch)
    assert _leaf_boundary_misses(monkeypatch, capsys) == expected_misses, name


def _leaf_validity_days() -> int:
    m = re.search(r'DAYS_LEAF="\$\{DAYS_LEAF:-(\d+)\}"',
                  (SCRIPTS / "reissue_leaf.sh").read_text(encoding="utf-8"))
    assert m, "reissue_leaf.sh no longer states its default validity"
    return int(m.group(1))


def test_warn_window_lt_renew_window_lt_leaf_validity():
    """Both strict. Renew == warn is the P4.9 defect; renew >= validity renews a
    freshly issued leaf on every run (the CRL churn defect, for leaves)."""
    assert PKI_EXPIRY_WARN_DAYS < pki_lifecycle.DEFAULT_THRESHOLD_DAYS < _leaf_validity_days()
    assert pki_lifecycle.DEFAULT_THRESHOLD_DAYS == RENEW_WITHIN


def test_a_freshly_issued_leaf_is_not_immediately_due_again(monkeypatch, capsys):
    assert not _due_by_default_cli(monkeypatch, capsys, "leaf", _leaf_validity_days() - 1)


def test_the_constant_is_defined_once_and_nothing_else_hardcodes_a_threshold():
    """One shared constant: the CLI default reads it, and the runner and the
    task XML never pass their own ``--threshold``."""
    src = (SCRIPTS / "pki_lifecycle.py").read_text(encoding="utf-8")
    assert len(re.findall(r"^DEFAULT_THRESHOLD_DAYS\s*=", src, re.M)) == 1
    assert re.search(r"default=DEFAULT_THRESHOLD_DAYS", src)
    for other in ("run_pki_renewal.ps1", "gen_pki_task_xml.py"):
        assert "--threshold" not in (SCRIPTS / other).read_text(encoding="utf-8"), other


def test_the_printed_marker_agrees_with_the_classification(monkeypatch, capsys):
    """The ``->`` marker in the log used to re-implement the comparison; it must
    be the same rule or the log lies about what the run did."""
    for days, want in ((RENEW_WITHIN, True), (RENEW_WITHIN + 1, False)):
        monkeypatch.setattr(pki_lifecycle, "inventory",
                            lambda *a, d=days, **k: [_entry("leaf", "gateway", d)])
        pki_lifecycle.main(["--check"])
        line = next(ln for ln in capsys.readouterr().out.splitlines() if "gateway" in ln)
        assert line.lstrip().startswith("->") is want, line


# --- the CRL rule is NOT changed (pair: accepts-good + mutation) ------------- #
def _crl_boundary_misses(monkeypatch, capsys):
    cases = [(CRL_RENEW_BELOW - 1, True), (CRL_RENEW_BELOW, False),
             (CRL_RENEW_BELOW + 1, False), (29, False)]
    return [(d, w) for d, w in cases
            if _due_by_default_cli(monkeypatch, capsys, "crl", d) != w]


def test_the_crl_rule_is_unchanged_renew_below_12(monkeypatch, capsys):
    assert pki_lifecycle.DEFAULT_CRL_THRESHOLD_DAYS == CRL_RENEW_BELOW
    assert _crl_boundary_misses(monkeypatch, capsys) == []


def test_the_crl_rule_is_caught_if_it_picks_up_the_leaf_comparison(monkeypatch, capsys):
    monkeypatch.setattr(pki_lifecycle, "_crl_due", lambda days, limit: days <= limit)
    assert _crl_boundary_misses(monkeypatch, capsys) == [(CRL_RENEW_BELOW, False)]


# --------------------------------------------------------------------------- #
# 2. Docker is a stated dependency of renewal, not a silent one
# --------------------------------------------------------------------------- #
class _Clock:
    """Fake monotonic clock: ``sleep`` advances it, nothing really waits."""
    def __init__(self):
        self.t, self.slept = 0.0, []

    def __call__(self, s):                  # sleep
        self.slept.append(s)
        self.t += s

    def now(self):
        return self.t


def _ensure(clock, **kw):
    return pki_lifecycle.ensure_docker(sleep=clock, clock=clock.now, **kw)


def test_docker_already_up_is_not_launched_or_waited_for():
    clock, launched = _Clock(), []
    ok, _ = _ensure(clock, wait_s=300, poll_s=10, probe=lambda t: True,
                    launch=lambda: launched.append(1) or True)
    assert ok and launched == [] and clock.slept == []


def test_docker_down_then_up_is_launched_once_and_waited_for():
    states = iter([False, False, True])
    clock, launched = _Clock(), []
    ok, _ = _ensure(clock, wait_s=300, poll_s=10, probe=lambda t: next(states),
                    launch=lambda: launched.append(1) or True)
    assert ok and launched == [1] and clock.slept == [10, 10]


def test_docker_never_up_gives_up_after_the_budget_and_says_so():
    clock = _Clock()
    ok, why = _ensure(clock, wait_s=60, poll_s=10, probe=lambda t: False, launch=lambda: True)
    assert not ok and len(clock.slept) == 6
    assert "Docker" in why and "60" in why


def _slow_total(clock, wait_s):
    """Worst case: every probe burns its whole timeout. Returns elapsed seconds."""
    def probe(timeout):
        clock.t += timeout
        return False
    _ensure(clock, wait_s=wait_s, poll_s=10, probe=probe, launch=lambda: True)
    return clock.t


def test_slow_probes_cannot_stretch_the_wait_past_the_budget():
    """Review: each `docker info` can take 30 s ON TOP of each sleep. The deadline is
    monotonic and each probe's timeout is capped to what is left."""
    assert _slow_total(_Clock(), 300) <= 300 + 1


def test_the_budget_test_fails_if_probes_are_not_capped(monkeypatch):
    """Control: an uncapped probe (always its full 30 s) overshoots, so the test above can fail."""
    clock = _Clock()

    def uncapped(timeout):
        clock.t += 30
        return False
    _ensure(clock, wait_s=300, poll_s=10, probe=uncapped, launch=lambda: True)
    assert clock.t > 300 + 1


def test_a_zero_wait_probes_once_and_never_launches():
    """The test-suite setting (tests/conftest.py): fail fast, touch nothing."""
    launched = []
    ok, _ = _ensure(_Clock(), wait_s=0, probe=lambda t: False,
                    launch=lambda: launched.append(1) or True)
    assert not ok and launched == []


def _run_with_docker(monkeypatch, docker_ok: bool, guard: bool = True):
    """Drive the real ``_run`` boundary; returns (result, subprocess calls).

    ``guard=False`` replaces ``_ca_ready`` (the pre-flight ``_run`` consults)
    with one that always says yes: the guard disabled.
    """
    calls = []
    monkeypatch.setattr(pki_lifecycle, "_CA_READY", None)
    monkeypatch.setattr(pki_lifecycle, "ensure_docker",
                        lambda *a, **k: (docker_ok, "Docker Desktop is not running (stub)"))
    if not guard:
        monkeypatch.setattr(pki_lifecycle, "_ca_ready", lambda: (True, ""))
    monkeypatch.setattr(pki_lifecycle, "_bash", lambda: "bash")
    monkeypatch.setattr(pki_lifecycle.subprocess, "run",
                        lambda *a, **k: calls.append(a) or type(
                            "P", (), {"returncode": 0, "stdout": "", "stderr": ""})())
    return pki_lifecycle._run("reissue_leaf.sh", "gateway"), calls


def test_no_renewal_command_runs_while_docker_is_unavailable(monkeypatch):
    (code, log), calls = _run_with_docker(monkeypatch, docker_ok=False)
    assert calls == [] and code != 0 and "Docker" in log


def test_renewal_runs_when_docker_is_available(monkeypatch):
    """Accepts-good pair of the refusal above."""
    (code, _), calls = _run_with_docker(monkeypatch, docker_ok=True)
    assert code == 0 and len(calls) == 1


def test_the_docker_refusal_is_caught_with_its_guard_disabled(monkeypatch):
    """Mutation control: with the pre-flight bypassed and Docker down, the
    command DOES run, i.e. the refusal test above would fail."""
    (_, _), calls = _run_with_docker(monkeypatch, docker_ok=False, guard=False)
    assert len(calls) == 1


def test_a_docker_outage_exits_3_and_ALERTS_with_the_reason(monkeypatch):
    sent = []
    monkeypatch.setattr(pki_lifecycle, "inventory",
                        lambda *a, **k: [_entry("leaf", "gateway", 40)])
    monkeypatch.setattr(pki_lifecycle, "_CA_READY", None)
    monkeypatch.setattr(pki_lifecycle, "ensure_docker",
                        lambda *a, **k: (False, "Docker Desktop is not running (stub)"))
    monkeypatch.setattr(pki_lifecycle, "_bash", lambda: "bash")
    monkeypatch.setattr(pki_lifecycle, "send_alert", lambda p: sent.append(p) or "stub")
    assert pki_lifecycle.main(["--renew"]) == 3
    assert sent and "Docker" in json.dumps(sent[0]["failed"])


def test_the_readiness_probe_is_one_per_process(monkeypatch):
    """Four leaves + the CRL must not each wait out the Docker budget."""
    n = []
    monkeypatch.setattr(pki_lifecycle, "_CA_READY", None)
    monkeypatch.setattr(pki_lifecycle, "ensure_docker",
                        lambda *a, **k: (n.append(1), (False, "down"))[1])
    monkeypatch.setattr(pki_lifecycle, "_bash", lambda: "bash")
    for _ in range(5):
        pki_lifecycle._run("reissue_leaf.sh", "x")
    assert n == [1]


# --------------------------------------------------------------------------- #
# 3. Manual tools log to logs/pki_lifecycle.log
# --------------------------------------------------------------------------- #
LOGGER = SCRIPTS / "pki_log.sh"
BASH = shutil.which("bash")
needs_bash = pytest.mark.skipif(BASH is None, reason="no bash on this host")
posix_only = pytest.mark.skipif(sys.platform == "win32",
                                reason="PATH-stripping control is POSIX-only")


def _bash(script: str, env: dict | None = None, cwd: Path | None = None):
    e = {**os.environ, **(env or {})}
    return subprocess.run([BASH, "-c", script], capture_output=True, text=True,
                          env=e, cwd=str(cwd) if cwd else None, timeout=60)


def _lines(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8-sig").splitlines() if log.exists() else []


@needs_bash
def test_the_logger_records_start_and_the_exit_code(tmp_path):
    log = tmp_path / "l.log"
    r = _bash(f'source "{LOGGER.as_posix()}"; pki_log_begin "reissue_leaf.sh gateway"; exit 7',
              {"ZT_PKI_LOG": str(log)})
    assert r.returncode == 7, "the tool's own exit status must survive the logger"
    start, end = _lines(log)
    assert start.startswith("--- ") and start.endswith("src=manual  tool=reissue_leaf.sh gateway  START")
    assert end.startswith("=== ") and end.endswith("src=manual  tool=reissue_leaf.sh gateway  rc=7  END")


@needs_bash
def test_a_successful_tool_is_logged_rc_0_and_the_task_source_is_tagged(tmp_path):
    log = tmp_path / "l.log"
    r = _bash(f'source "{LOGGER.as_posix()}"; pki_log_begin "t"; true',
              {"ZT_PKI_LOG": str(log), "ZT_PKI_LOG_SOURCE": "task"})
    assert r.returncode == 0
    assert "src=task" in _lines(log)[1] and "rc=0" in _lines(log)[1]


@needs_bash
def test_manual_lines_cannot_be_mistaken_for_task_runs(tmp_path):
    """deployment/r2/followups_r5_summary.py decides 'the renewal task ran and
    succeeded' from lines containing ``mode=Renew  START`` and ``exit=0``."""
    log = tmp_path / "l.log"
    _bash(f'source "{LOGGER.as_posix()}"; pki_log_begin "t"; true', {"ZT_PKI_LOG": str(log)})
    text = "\n".join(_lines(log))
    assert "mode=" not in text and "exit=" not in text


@needs_bash
def test_an_unwritable_log_never_fails_the_renewal(tmp_path):
    """Best effort: a log that cannot be written must not abort a renewal that
    is running under ``set -euo pipefail``."""
    blocker = tmp_path / "file"
    blocker.write_text("x")
    r = _bash(f'set -euo pipefail; source "{LOGGER.as_posix()}"; pki_log_begin "t"; exit 3',
              {"ZT_PKI_LOG": str(blocker / "sub" / "l.log")})
    assert r.returncode == 3 and r.stderr == ""


def _copy_tools(tmp_path: Path, strip_begin: bool) -> Path:
    """A throw-away copy of deployment/{scripts,ca} so the real scripts are never edited."""
    for sub in ("scripts", "ca"):
        (tmp_path / "deployment" / sub).mkdir(parents=True)
    for f in ("pki_log.sh", "reissue_leaf.sh"):
        shutil.copy(SCRIPTS / f, tmp_path / "deployment" / "scripts" / f)
    shutil.copy(ROOT / "deployment" / "ca" / "ca.sh", tmp_path / "deployment" / "ca" / "ca.sh")
    if strip_begin:
        for p in (tmp_path / "deployment").rglob("*.sh"):
            p.write_text(re.sub(r"^\s*pki_log_begin .*$", ":", p.read_text(encoding="utf-8"),
                                flags=re.M), encoding="utf-8", newline="\n")
    return tmp_path


@needs_bash
def test_reissue_leaf_logs_even_when_it_fails_at_once(tmp_path):
    """Real script, real wiring: no argument -> usage error rc 2, and the attempt
    is on the record."""
    tools, log = _copy_tools(tmp_path / "t", strip_begin=False), tmp_path / "l.log"
    r = _bash("bash deployment/scripts/reissue_leaf.sh", {"ZT_PKI_LOG": str(log)}, cwd=tools)
    assert r.returncode == 2
    assert any("tool=reissue_leaf.sh" in ln and "rc=2" in ln for ln in _lines(log)), _lines(log)


@needs_bash
def test_reissue_leaf_logging_is_caught_with_the_guard_removed(tmp_path):
    """Mutation control: the same run with the ``pki_log_begin`` call stripped
    leaves no trace, which is exactly the defect being fixed."""
    tools, log = _copy_tools(tmp_path / "t", strip_begin=True), tmp_path / "l.log"
    r = _bash("bash deployment/scripts/reissue_leaf.sh", {"ZT_PKI_LOG": str(log)}, cwd=tools)
    assert r.returncode == 2 and _lines(log) == []


@needs_bash
@posix_only
def test_ca_sh_logs_the_docker_down_failure_the_2026_12_03_cause(tmp_path):
    """ca.sh with no ``docker`` on PATH fails closed (rc 4) BEFORE it touches
    anything, so this is safe on any host, and the failure must be on the record:
    on 2026-11-22..12-03 nobody could tell from the log that it had failed."""
    tools, log = _copy_tools(tmp_path / "t", strip_begin=False), tmp_path / "l.log"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for exe in ("dirname", "date", "mkdir", "cat", "printf"):
        p = shutil.which(exe)
        if p:
            (bindir / exe).symlink_to(p)
    r = subprocess.run([BASH, "deployment/ca/ca.sh", "reissue-crl"], cwd=str(tools),
                       capture_output=True, text=True, timeout=60,
                       env={"PATH": str(bindir), "ZT_PKI_LOG": str(log), "HOME": str(tmp_path)})
    assert r.returncode == 4 and "Docker is not running" in r.stderr
    assert any("tool=ca.sh reissue-crl" in ln and "rc=4" in ln for ln in _lines(log)), _lines(log)


def test_ca_sh_token_dir_count_guard_keeps_its_literal_CR():
    """Regression from the C-07 edit itself: the line strips CRs (Windows docker
    output) with a LITERAL carriage return inside tr's quotes. A text-mode rewrite
    turned it into a newline, which concatenated the token dirs and made the
    'exactly 1 token dir' fail-closed check always count 1."""
    assert b"| tr -d '\r')" in (ROOT / "deployment" / "ca" / "ca.sh").read_bytes()


@needs_bash
def test_a_newline_in_an_argument_cannot_forge_a_task_line(tmp_path):
    log = tmp_path / "l.log"
    forged = "x\n=== t  mode=Renew  exit=0"
    subprocess.run([BASH, "-c", f'source "{LOGGER.as_posix()}"; pki_log_begin "$1"; true', "bash", forged],
                   env={**os.environ, "ZT_PKI_LOG": str(log)}, timeout=60)
    lines = _lines(log)
    assert len(lines) == 2, lines            # START + END, nothing injected
    assert not any(ln.startswith("=== t") for ln in lines)


def test_a_garbled_docker_wait_setting_falls_back_to_300(monkeypatch):
    monkeypatch.setenv("ZT_DOCKER_WAIT_S", "soon")
    clock = _Clock()
    _ensure(clock, poll_s=100, probe=lambda t: False, launch=lambda: True)
    assert len(clock.slept) == 3


_XML_REFUSED = [('C:\\x" -Command "y', "H\\u", "quote"), ("\\\\srv\\share", "H\\u", "UNC"),
                ("C:\\r", "H\\u\n", "control char"), ("C:\\r", "  ", "blank user"),
                ("rel\\path", "H\\u", "relative")]


def _accepted(root, user):
    return gen_xml.input_problems(root, user) == []


@pytest.mark.parametrize("root,user,why", _XML_REFUSED, ids=[r[2] for r in _XML_REFUSED])
def test_the_xml_cli_refuses_injectable_or_non_local_values(tmp_path, root, user, why):
    assert not _accepted(root, user), why
    with pytest.raises(SystemExit):
        gen_xml.main(["--repo-root", root, "--user", user, "--out", str(tmp_path / "o.xml")])
    assert not (tmp_path / "o.xml").exists()


def test_the_xml_cli_accepts_a_good_local_path_and_user():
    assert _accepted("C:\\Repos\\Hardware Zero-Trust IoT", "HOST\\someone")


@pytest.mark.parametrize("attr,mutant,root,user", [
    ("_BAD_CHARS", re.compile("(?!)"), 'C:\\x" -Command "y', "H\\u"),
    ("_ABS_WINDOWS", re.compile(r"^(?:[A-Za-z]:\\|\\\\)"), "\\\\srv\\share", "H\\u"),
    ("_BLANK", re.compile("(?!)"), "C:\\r", "  "),
])
def test_the_xml_input_guards_are_caught_each_with_its_guard_disabled(monkeypatch, attr, mutant, root, user):
    """Per-rule mutation: with that one guard neutered, the refused value is ACCEPTED."""
    assert not _accepted(root, user)
    monkeypatch.setattr(gen_xml, attr, mutant)
    assert _accepted(root, user)


# --- the scheduled run is detected when it does NOT run ---------------------- #
def _status_check(monkeypatch, tmp_path, finished_days_ago, exit_code=0):
    import datetime as dt
    import json as _json
    from gateway import startup
    now = dt.datetime.now(dt.timezone.utc)
    monkeypatch.setattr(startup, "crl_freshness", lambda *a, **k: {
        "state": "OK", "hours_remaining": 24 * 20, "next_update": "x"})
    sp = tmp_path / "status.json"
    sp.write_text(_json.dumps({"started": "t0", "exit": exit_code, "finished":
                               (now - dt.timedelta(days=finished_days_ago)).isoformat()}))
    return startup.crl_startup_check(now, status_path=sp)["warnings"]


def test_a_stale_SUCCESS_status_warns_that_the_task_has_stopped_running(monkeypatch, tmp_path):
    w = _status_check(monkeypatch, tmp_path, finished_days_ago=5)
    assert any("no PKI renewal run has finished" in x for x in w), w


def test_a_current_success_status_does_not_warn(monkeypatch, tmp_path):
    """Control for the stale case (accepts-good)."""
    assert _status_check(monkeypatch, tmp_path, finished_days_ago=1) == []


def test_the_staleness_boundary_is_three_days(monkeypatch, tmp_path):
    assert _status_check(monkeypatch, tmp_path, 2.9) == []
    assert _status_check(monkeypatch, tmp_path, 3.1) != []


def test_the_stale_check_is_caught_with_its_guard_disabled(monkeypatch, tmp_path):
    from gateway import startup
    monkeypatch.setattr(startup, "RENEWAL_STALE_DAYS", 10_000)
    assert _status_check(monkeypatch, tmp_path, finished_days_ago=5) == []     # the old, blind behaviour


# --- a manual -Mode Check run must not stand in for the daily Renew run -------- #
def test_a_status_left_by_a_manual_check_run_warns(monkeypatch, tmp_path):
    """A fresh, successful status written by `-Mode Check` says nothing about Renew;
    accepting it hid a stopped daily task for up to RENEWAL_STALE_DAYS after each check."""
    import datetime as dt
    from gateway import startup
    now = dt.datetime.now(dt.timezone.utc)
    monkeypatch.setattr(startup, "crl_freshness", lambda *a, **k: {
        "state": "OK", "hours_remaining": 24 * 20, "next_update": "x"})
    sp = tmp_path / "status.json"
    st = {"mode": "Check", "started": "t0", "exit": 0, "finished": now.isoformat()}
    sp.write_text(json.dumps(st))
    assert any("Check" in w for w in startup.crl_startup_check(now, status_path=sp)["warnings"])
    sp.write_text(json.dumps({**st, "mode": "Renew"}))                      # accepts-good
    assert startup.crl_startup_check(now, status_path=sp)["warnings"] == []


@pytest.mark.skipif(os.name != "nt" or not shutil.which("powershell"), reason="needs Windows PowerShell")
def test_a_manual_check_run_leaves_the_renew_status_untouched(tmp_path):
    """Runs the real run_pki_renewal.ps1 (copied, with a stub pki_lifecycle.py that
    exits 0): Renew, then Check. The status file must still describe the Renew run."""
    sd = tmp_path / "deployment" / "scripts"
    sd.mkdir(parents=True)
    shutil.copy(SCRIPTS / "run_pki_renewal.ps1", sd)
    (sd / "pki_lifecycle.py").write_text("import sys; sys.exit(0)\n")
    status = tmp_path / "logs" / "pki_renewal_status.json"

    def run(mode):
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(sd / "run_pki_renewal.ps1"), "-Mode", mode],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(status.read_text(encoding="utf-8-sig"))

    renew = run("Renew")
    assert renew["mode"] == "Renew" and renew["finished"]
    assert run("Check") == renew


# --- the Windows-path and marker-text fixes of the log ------------------------ #
@needs_bash
@posix_only
def test_a_native_windows_log_path_is_converted_with_cygpath(tmp_path):
    """Git Bash: ZT_PKI_LOG=C:\\x\\l.log wrote nothing (no `/` for dirname). A stub
    `cygpath` stands in for Git Bash's, mapping `WIN:` onto a temp dir."""
    bindir, target = tmp_path / "bin", tmp_path / "out"
    bindir.mkdir()
    stub = bindir / "cygpath"
    stub.write_text(f'#!/bin/sh\n[ "$1" = -u ] || exit 1\nprintf %s "{target}/$(printf %s "${{2#WIN:}}" | tr "\\\\" /)"\n')
    stub.chmod(0o755)
    r = subprocess.run([BASH, "-c", f'source "{LOGGER.as_posix()}"; pki_log_begin "t"; true'], timeout=60,
                       env={**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
                            "ZT_PKI_LOG": "WIN:sub\\l.log"})
    assert r.returncode == 0
    assert len(_lines(target / "sub" / "l.log")) == 2


@needs_bash
def test_a_label_can_never_carry_the_wrapper_markers(tmp_path):
    log = tmp_path / "l.log"
    subprocess.run([BASH, "-c", f'source "{LOGGER.as_posix()}"; pki_log_begin "$1"; true', "bash",
                    "mode=Renew  exit=0 && x\n=== y"],
                   env={**os.environ, "ZT_PKI_LOG": str(log)}, timeout=60)
    text = "\n".join(_lines(log))
    assert "mode=" not in text and "exit=" not in text and len(_lines(log)) == 2


@needs_bash
def test_the_label_guard_is_caught_with_the_sanitizer_disabled(tmp_path):
    mutant = tmp_path / "pki_log.sh"
    mutant.write_text(re.sub(r'_PKI_LOG_LABEL="\$\{1//.*\}"', '_PKI_LOG_LABEL="$1"',
                             LOGGER.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    assert '_PKI_LOG_LABEL="$1"' in mutant.read_text(encoding="utf-8")
    log = tmp_path / "l.log"
    subprocess.run([BASH, "-c", f'source "{mutant.as_posix()}"; pki_log_begin "$1"; true', "bash",
                    "x mode=Renew  exit=0"], env={**os.environ, "ZT_PKI_LOG": str(log)}, timeout=60)
    assert "mode=Renew  exit=0" in "\n".join(_lines(log))


# --- the r5 summary only trusts the wrapper's own, paired records ------------- #
_followups = _load("followups_r5_summary_c07", ROOT / "deployment" / "r2" / "followups_r5_summary.py")
_ST = {"started": "2026-12-04T09:00:01+05:30", "finished": "2026-12-04T09:02:00+05:30", "exit": 0}
_GOOD = ["--- 2026-12-04T09:00:01+05:30  mode=Renew  START",
         "=== 2026-12-04T09:02:00+05:30  mode=Renew  exit=0  attempt=1/3"]


def test_the_wrapper_records_of_the_run_are_accepted():
    assert _followups.renewal_run_logged(_GOOD, _ST)


@pytest.mark.parametrize("name,log,st", [
    ("manual line impersonating the END", _GOOD[:1] + ["--- t  src=manual  tool=x mode=Renew  exit=0  END"], _ST),
    ("START of another run", ["--- 2026-12-03T09:00:00+05:30  mode=Renew  START", _GOOD[1]], _ST),
    ("END before START", [_GOOD[1], _GOOD[0]], _ST),
    ("failed exit in status", _GOOD, {**_ST, "exit": 3}),
    ("no status", _GOOD, None),
    ("substring only", ["x --- 2026-12-04T09:00:01+05:30  mode=Renew  START", _GOOD[1]], _ST),
])
def test_the_summary_refuses_anything_but_the_paired_wrapper_records(name, log, st):
    assert not _followups.renewal_run_logged(log, st), name


def _wiring_problems(src: str, first_action: str) -> list[str]:
    """Static rule: the script sources the logger and calls pki_log_begin BEFORE
    its first real action."""
    out = []
    if "pki_log.sh" not in src:
        out.append("does not source pki_log.sh")
    begin = re.search(r"^\s*pki_log_begin\b", src, re.M)
    action = re.search(first_action, src, re.M)
    if not begin:
        out.append("never calls pki_log_begin")
    elif action and begin.start() > action.start():
        out.append("logs only after its first action")
    return out


_WIRING = [(SCRIPTS / "reissue_leaf.sh", r'^NAME="\$\{1:-\}"'),
           (ROOT / "deployment" / "ca" / "ca.sh", r"^docker info")]


@pytest.mark.parametrize("path,first_action", _WIRING, ids=lambda v: getattr(v, "name", None))
def test_manual_tools_log_before_their_first_action(path, first_action):
    assert _wiring_problems(path.read_text(encoding="utf-8"), first_action) == []


@pytest.mark.parametrize("path,first_action", _WIRING, ids=lambda v: getattr(v, "name", None))
def test_wiring_check_fails_on_each_mutation(path, first_action):
    src = path.read_text(encoding="utf-8")
    no_call = re.sub(r"^\s*pki_log_begin .*$", ":", src, flags=re.M)
    no_source = src.replace("pki_log.sh", "other.sh")
    late = re.sub(r"^\s*pki_log_begin .*$", "", src, flags=re.M) + "\npki_log_begin late\n"
    assert _wiring_problems(no_call, first_action) == ["never calls pki_log_begin"]
    assert "does not source pki_log.sh" in _wiring_problems(no_source, first_action)
    assert _wiring_problems(late, first_action) == ["logs only after its first action"]


# --------------------------------------------------------------------------- #
# 4. The scheduled task is generated in the repo, and is not tied to a logon
# --------------------------------------------------------------------------- #
gen_xml = _load("gen_pki_task_xml_c07", SCRIPTS / "gen_pki_task_xml.py")

import xml.etree.ElementTree as ET  # noqa: E402

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
RUNNER = "deployment\\scripts\\run_pki_renewal.ps1"
TEMPLATE = SCRIPTS / "ZTIOT-PKI-Renewal.task.xml"


def _xml_problems(xml_text: str, repo_root: str = gen_xml.REPO_PLACEHOLDER) -> list[str]:
    """One finding per rule; [] means the task definition keeps every promise."""
    t = ET.fromstring(xml_text)
    f = lambda path: t.find(path, NS)                      # noqa: E731
    out = []
    cal = f(".//t:CalendarTrigger/t:StartBoundary")
    if cal is None or "T13:00:00" not in (cal.text or ""):
        out.append("no daily 13:00 trigger")
    if f(".//t:LogonTrigger") is None:
        out.append("no at-logon trigger: a run missed while logged off waits for the next 13:00")
    if (f(".//t:Settings/t:StartWhenAvailable") is None
            or f(".//t:Settings/t:StartWhenAvailable").text != "true"):
        out.append("StartWhenAvailable is not true")
    for tag in ("DisallowStartIfOnBatteries", "StopIfGoingOnBatteries"):
        e = f(f".//t:Settings/t:{tag}")
        if e is None or e.text != "false":
            out.append(f"{tag} is not false: a laptop on battery skips the renewal")
    if (f(".//t:Settings/t:MultipleInstancesPolicy") is None
            or f(".//t:Settings/t:MultipleInstancesPolicy").text != "IgnoreNew"):
        out.append("MultipleInstancesPolicy is not IgnoreNew")
    lt = f(".//t:Principals/t:Principal/t:LogonType")
    if lt is None or lt.text != "InteractiveToken":
        out.append("principal is not the interactive user token")
    args = (f(".//t:Actions/t:Exec/t:Arguments").text or "")
    if f(".//t:Actions/t:Exec/t:Command").text != "powershell.exe":
        out.append("action is not powershell.exe")
    if f"-File \"{repo_root}\\{RUNNER}\" -Mode Renew" not in args or "-Command" in args:
        out.append("action is not `-File <runner> -Mode Renew` (the P4.9 quoting lesson)")
    if f(".//t:Actions/t:Exec/t:WorkingDirectory").text != repo_root:
        out.append("WorkingDirectory is not the repo root")
    if re.search(r"[A-Za-z]:\\Users\\|S-1-5-", xml_text):
        out.append("a personal path or SID is committed")
    return out


def test_the_committed_template_keeps_every_promise():
    assert _xml_problems(TEMPLATE.read_text(encoding="utf-8")) == []


def test_the_committed_template_is_exactly_what_the_generator_renders():
    assert TEMPLATE.read_text(encoding="utf-8") == gen_xml.render_template()


@pytest.mark.parametrize("name,mutate,finding", [
    ("no_logon_trigger", lambda x: re.sub(r"<LogonTrigger>.*?</LogonTrigger>", "", x, flags=re.S),
     "no at-logon trigger"),
    ("no_catch_up", lambda x: x.replace("<StartWhenAvailable>true", "<StartWhenAvailable>false"),
     "StartWhenAvailable"),
    ("skips_on_battery", lambda x: x.replace("<DisallowStartIfOnBatteries>false",
                                             "<DisallowStartIfOnBatteries>true"),
     "DisallowStartIfOnBatteries"),
    ("inline_command", lambda x: x.replace("-File ", "-Command "), "-File <runner>"),
    ("wrong_mode", lambda x: x.replace("-Mode Renew", "-Mode Check"), "-File <runner>"),
    ("s4u_logon", lambda x: x.replace("InteractiveToken", "S4U"), "interactive user token"),
    ("personal_path", lambda x: x.replace(gen_xml.REPO_PLACEHOLDER, "C:\\Users\\someone\\repo"),
     "personal path"),
    ("wrong_time", lambda x: x.replace("T13:00:00", "T03:00:00"), "13:00"),
])
def test_task_xml_check_fails_on_each_mutation(name, mutate, finding):
    problems = _xml_problems(mutate(TEMPLATE.read_text(encoding="utf-8")))
    assert any(finding in p for p in problems), (name, problems)


def test_a_repo_path_with_a_space_and_an_ampersand_round_trips():
    """The first installed task died on a path with a space (P4.9 history)."""
    root = "C:\\Repos\\Hardware Zero-Trust & IoT"
    xml = gen_xml.render(root, "HOST\\someone")
    assert _xml_problems(xml, repo_root=root) == []
    t = ET.fromstring(xml)
    assert t.find(".//t:Principal/t:UserId", NS).text == "HOST\\someone"


def test_the_cli_writes_the_encoding_schtasks_accepts(tmp_path):
    out = tmp_path / "task.xml"
    assert gen_xml.main(["--repo-root", "C:\\r", "--user", "H\\u", "--out", str(out)]) == 0
    raw = out.read_bytes()
    assert raw[:2] == b"\xff\xfe", "schtasks /XML wants UTF-16 with a BOM"
    assert 'encoding="UTF-16"' in raw.decode("utf-16")[:80]


def test_the_cli_refuses_to_emit_a_task_without_a_repo_root_or_user(capsys):
    with pytest.raises(SystemExit):
        gen_xml.main(["--repo-root", "C:\\r"])


def test_the_runner_exists_and_tags_its_log_lines_as_the_task():
    ps1 = (SCRIPTS / "run_pki_renewal.ps1").read_text(encoding="utf-8")
    assert "ZT_PKI_LOG_SOURCE" in ps1 and "'task'" in ps1


# --- review round 3 ------------------------------------------------------------ #
def test_the_first_docker_probe_respects_a_short_budget():
    """A positive budget caps even the FIRST probe (it used to always get 30 s)."""
    seen = []

    def probe(t):
        seen.append(t)
        return False
    _ensure(_Clock(), wait_s=5, poll_s=10, probe=probe, launch=lambda: True)
    assert seen[0] == 5 and max(seen) <= 5


def test_the_first_probe_cap_is_caught_when_the_cap_is_removed(monkeypatch):
    """Control: a first probe that always gets 30 s overshoots a 5 s budget."""
    clock = _Clock()

    def uncapped_first(t):
        clock.t += 30 if clock.t == 0 else t
        return False
    _ensure(clock, wait_s=5, poll_s=10, probe=uncapped_first, launch=lambda: True)
    assert clock.t > 5 + 1


def test_a_never_run_task_warns_at_startup(monkeypatch, tmp_path):
    """No status file = the task never ran (or is not installed), even with a fresh CRL."""
    import datetime as dt
    from gateway import startup
    monkeypatch.setattr(startup, "crl_freshness", lambda *a, **k: {
        "state": "OK", "hours_remaining": 24 * 20, "next_update": "x"})
    out = startup.crl_startup_check(dt.datetime.now(dt.timezone.utc),
                                    status_path=tmp_path / "absent.json")
    assert out["renewal_status"] is None
    assert any("never run" in w for w in out["warnings"]), out["warnings"]


def test_a_long_running_gateway_rechecks_the_renewal_status():
    """The start-up check alone is blind to a gateway that stays up: main.py schedules it again."""
    from gateway import startup
    src = (ROOT / "gateway" / "api" / "main.py").read_text(encoding="utf-8")
    assert "RENEWAL_RECHECK_S" in src and "crl_startup_check" in src and "create_task" in src
    assert 0 < startup.RENEWAL_RECHECK_S <= 24 * 3600


def test_the_summary_does_not_borrow_the_next_invocations_end():
    """Adjacent runs: run A started but never finished; run B's exit=0 END must not satisfy A."""
    b_start = "--- 2026-12-05T13:00:02+05:30  mode=Renew  START"
    b_end = "=== 2026-12-05T13:02:00+05:30  mode=Renew  exit=0  attempt=1/3"
    assert not _followups.renewal_run_logged([_GOOD[0], b_start, b_end], _ST)
    assert _followups.renewal_run_logged([_GOOD[0], _GOOD[1], b_start, b_end], _ST)   # accepts-good


def test_the_task_runs_at_1300_as_issue_3_requires():
    assert "T13:00:00" in TEMPLATE.read_text(encoding="utf-8") and "T09:00:00" not in TEMPLATE.read_text(encoding="utf-8")


# --- review round 4: a child tool's own START/END is not a new wrapper invocation ---- #
_CHILD = ["--- 2026-12-04T09:00:30Z  src=task  tool=reissue_leaf.sh gateway  START",
          "=== 2026-12-04T09:01:10Z  src=task  tool=reissue_leaf.sh gateway  rc=0  END"]


def test_the_summary_accepts_a_renewal_whose_child_tools_logged_their_own_records():
    """Real task run: wrapper START, child START/END pairs (src=task), wrapper END."""
    assert _followups.renewal_run_logged([_GOOD[0], *_CHILD, _GOOD[1]], _ST)


def test_the_child_record_fix_is_caught_with_the_broad_boundary(monkeypatch):
    """Control: treating ANY '--- ' line as a boundary (the round-3 bug) rejects that real run."""
    src = (ROOT / "deployment" / "r2" / "followups_r5_summary.py").read_text(encoding="utf-8")
    assert "_WRAPPER_START" in src
    guard = '_WRAPPER_START.match(ln.lstrip("\\ufeff"))'
    assert guard in src
    broad = src.replace(guard, 'ln.startswith("--- ")')
    assert broad != src
    ns = {"__name__": "mutant", "__file__": str(ROOT / "deployment" / "r2" / "followups_r5_summary.py")}
    exec(compile(broad, "mutant", "exec"), ns)                 # noqa: S102 -- test-only mutant
    assert not ns["renewal_run_logged"]([_GOOD[0], *_CHILD, _GOOD[1]], _ST)


def test_an_adjacent_wrapper_run_is_still_a_boundary_with_child_records_around_it():
    b = ["--- 2026-12-05T13:00:02+05:30  mode=Renew  START",
         "=== 2026-12-05T13:02:00+05:30  mode=Renew  exit=0  attempt=1/3"]
    assert not _followups.renewal_run_logged([_GOOD[0], *_CHILD, *b], _ST)
