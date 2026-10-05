"""P4.8 §7.1 option 2 -- the PKI renewal scheduler's payload.

These tests exist because the thing being automated FAILS CLOSED. A renewal
scheduler that quietly does nothing is indistinguishable from a healthy one
right up until every mTLS handshake in the fleet breaks, so the properties that
matter are the ones nobody notices being wrong:

  * it must SEE every leaf, including the three ``check_pki()`` is blind to;
  * it must REFUSE to auto-renew a CA, because the only tool that would is
    ``gen_pki.sh`` and that mints a new root;
  * its CRL threshold must be strictly shorter than the CRL's validity, or it
    renews on every run forever and buries any real event in the churn;
  * an expired object must not be laundered into routine maintenance.
"""
from __future__ import annotations

import datetime
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "pki_lifecycle", ROOT / "deployment" / "scripts" / "pki_lifecycle.py")
pki_lifecycle = importlib.util.module_from_spec(_SPEC)
sys.modules["pki_lifecycle"] = pki_lifecycle
_SPEC.loader.exec_module(pki_lifecycle)


@pytest.fixture(autouse=True)
def _never_page_a_human(monkeypatch):
    """The deployed host arms ZT_ALERT_WEBHOOK_URL (a real pager) in the user
    environment the suite inherits. No test here may reach it."""
    monkeypatch.delenv("ZT_ALERT_WEBHOOK_URL", raising=False)


def _entry(kind, name, days, renewable=None):
    return {"kind": kind, "name": name, "path": f"/x/{name}",
            "not_after": "2026-01-01T00:00:00+00:00", "days_remaining": days,
            "renewable": (kind != "ca") if renewable is None else renewable,
            "tool": None}


# --------------------------------------------------------------------------- #
# The CA refusal. This is the one that would do fleet-wide damage.
# --------------------------------------------------------------------------- #
def test_a_ca_inside_the_window_is_reported_and_NEVER_auto_renewed():
    buckets = pki_lifecycle.classify(
        [_entry("ca", "intermediate", 5)], threshold=30)
    assert buckets["renewable"] == []
    assert [e["name"] for e in buckets["manual"]] == ["intermediate"]


def test_renew_refuses_a_non_renewable_target_rather_than_guessing():
    with pytest.raises(AssertionError, match="NEW ROOT"):
        pki_lifecycle.renew([_entry("ca", "ca", 5)])


def test_gen_pki_is_never_INVOKED_whatever_it_is_handed(monkeypatch):
    """The payload may NAME gen_pki.sh -- its refusal message does, and should.

    What must never happen is running it. This drives every renewable kind
    through ``renew()`` with the subprocess boundary captured, and asserts the
    set of scripts reached is exactly the two safe ones. A textual check would
    fail on the refusal message, which is the part worth keeping.
    """
    called: list[str] = []
    monkeypatch.setattr(pki_lifecycle, "_run",
                        lambda script, *a: (called.append(script), (0, ""))[1])
    pki_lifecycle.renew([_entry("crl", "crl", 1),
                         _entry("leaf", "gateway", 1),
                         _entry("leaf", "device_001", 1)])
    assert set(called) == {"reissue_crl.sh", "reissue_leaf.sh"}


def test_a_leaf_renewal_passes_the_leaf_NAME_through(monkeypatch):
    """reissue_leaf.sh with the wrong name rotates the wrong certificate."""
    seen: list[tuple] = []
    monkeypatch.setattr(pki_lifecycle, "_run",
                        lambda *a: (seen.append(a), (0, ""))[1])
    pki_lifecycle.renew([_entry("leaf", "device_002", 1)])
    assert seen == [("reissue_leaf.sh", "device_002")]


# --------------------------------------------------------------------------- #
# The threshold split -- the churn defect, caught by running it.
# --------------------------------------------------------------------------- #
def test_a_freshly_issued_crl_is_NOT_immediately_due_again():
    """reissue_crl.sh issues 30 days. A 30-day threshold renews it forever."""
    fresh = _entry("crl", "crl", 29)
    assert pki_lifecycle.classify([fresh], threshold=30)["renewable"] == []


def test_the_crl_threshold_is_strictly_shorter_than_the_crl_validity():
    assert pki_lifecycle.DEFAULT_CRL_THRESHOLD_DAYS < 30


def test_the_crl_IS_due_once_inside_its_own_shorter_window():
    due = _entry("crl", "crl", 9)
    assert [e["name"] for e in
            pki_lifecycle.classify([due], threshold=30)["renewable"]] == ["crl"]


def test_a_leaf_still_uses_the_certificate_threshold_not_the_crl_one():
    leaf = _entry("leaf", "gateway", 20)
    assert pki_lifecycle.classify([leaf], threshold=30)["renewable"] == [leaf]


# --------------------------------------------------------------------------- #
# Expiry is a repair, not maintenance.
# --------------------------------------------------------------------------- #
def test_an_already_expired_object_is_flagged_separately():
    buckets = pki_lifecycle.classify([_entry("leaf", "device_001", -3)],
                                     threshold=30)
    assert [e["name"] for e in buckets["expired"]] == ["device_001"]


def test_an_expired_object_makes_the_tool_exit_needs_a_human(tmp_path,
                                                             monkeypatch):
    monkeypatch.setattr(pki_lifecycle, "CERTS", tmp_path)
    monkeypatch.setattr(pki_lifecycle, "inventory",
                        lambda *a, **k: [_entry("leaf", "device_001", -3)])
    assert pki_lifecycle.main(["--check"]) == 1


# --------------------------------------------------------------------------- #
# Exit codes ARE the scheduler's interface.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("entries,argv,expected", [
    ([], ["--check"], 0),
    ([_entry("leaf", "gateway", 5)], ["--check"], 2),
    ([_entry("ca", "ca", 5)], ["--check"], 1),
    ([{"kind": "unparseable", "name": "crl", "path": "/x", "not_after": None,
       "days_remaining": None, "renewable": False, "tool": None,
       "error": "ValueError: bad"}], ["--check"], 1),
])
def test_exit_codes(monkeypatch, entries, argv, expected):
    monkeypatch.setattr(pki_lifecycle, "inventory", lambda *a, **k: entries)
    assert pki_lifecycle.main(argv) == expected


def test_a_failed_renewal_exits_3_and_does_not_report_success(monkeypatch):
    monkeypatch.setattr(pki_lifecycle, "inventory",
                        lambda *a, **k: [_entry("leaf", "gateway", 5)])
    monkeypatch.setattr(pki_lifecycle, "renew", lambda t: [
        {"name": "gateway", "kind": "leaf", "ok": False, "returncode": 1,
         "log": "boom"}])
    assert pki_lifecycle.main(["--renew"]) == 3


# --------------------------------------------------------------------------- #
# Inventory over the REAL certs/ -- skipped on a host without a PKI.
# --------------------------------------------------------------------------- #
pytestmark_certs = pytest.mark.skipif(
    not (ROOT / "certs" / "ca.crt").exists(),
    reason="no certs/ on this host; a fresh checkout has none")


@pytestmark_certs
def test_it_sees_every_leaf_including_the_three_check_pki_cannot():
    names = {e["name"] for e in pki_lifecycle.inventory()
             if e["kind"] == "leaf"}
    assert {"gateway", "device_001", "device_002", "device_003"} <= names


@pytestmark_certs
def test_the_root_and_intermediate_are_marked_NOT_renewable():
    for e in pki_lifecycle.inventory():
        if e["kind"] == "ca":
            assert e["renewable"] is False, e["name"]


@pytestmark_certs
def test_backups_are_not_mistaken_for_live_certificates():
    """reissue_leaf.sh leaves <name>.crt.<stamp>.bak next to the live one."""
    assert not [e for e in pki_lifecycle.inventory() if ".bak" in e["name"]]


@pytestmark_certs
def test_nothing_in_the_live_pki_is_expired():
    stale = [e for e in pki_lifecycle.inventory()
             if e["days_remaining"] is not None and e["days_remaining"] < 0]
    assert stale == [], f"expired PKI objects on this host: {stale}"


@pytestmark_certs
def test_days_remaining_is_measured_against_the_supplied_clock():
    """A scheduler that reads its own clock wrong renews nothing, silently."""
    future = datetime.datetime.now(datetime.timezone.utc) + \
        datetime.timedelta(days=5000)
    assert all(e["days_remaining"] < 0
               for e in pki_lifecycle.inventory(now=future)
               if e["days_remaining"] is not None)


# --------------------------------------------------------------------------- #
# R1 close-out: failures RAISE and ALERT; bash is never the WSL launcher.
# --------------------------------------------------------------------------- #
def test_the_wsl_launcher_is_never_chosen_as_bash(monkeypatch, tmp_path):
    if pki_lifecycle.os.name != "nt":
        pytest.skip("Windows-only resolution")
    fake = tmp_path / "Windows" / "System32"
    fake.mkdir(parents=True)
    (fake / "bash.exe").write_bytes(b"")
    monkeypatch.setenv("PATH", str(fake))
    monkeypatch.setattr(pki_lifecycle, "_GIT_BASH_CANDIDATES", ())
    with pytest.raises(pki_lifecycle.RenewalFailed, match="only the WSL launcher"):
        pki_lifecycle._bash()


def test_a_failing_renewal_script_RAISES(monkeypatch):
    monkeypatch.setattr(pki_lifecycle, "_run", lambda *a: (1, "execvpe failed"))
    with pytest.raises(pki_lifecycle.RenewalFailed) as ei:
        pki_lifecycle.renew([_entry("crl", "crl", 3)])
    assert ei.value.results[0]["ok"] is False


def test_no_bash_at_all_raises_for_every_target(monkeypatch):
    def nobash():
        raise pki_lifecycle._tool_failure("none")
    monkeypatch.setattr(pki_lifecycle, "_bash", nobash)
    with pytest.raises(pki_lifecycle.RenewalFailed) as ei:
        pki_lifecycle.renew([_entry("crl", "crl", 3), _entry("leaf", "gateway", 5)])
    assert [r["name"] for r in ei.value.results] == ["crl", "gateway"]


def _stub_server(status=200):
    import http.server
    import json
    import threading
    got = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(status)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, got


def test_a_failed_renewal_ALERTS_and_exits_3_even_when_also_expired(monkeypatch):
    srv, got = _stub_server()
    try:
        monkeypatch.setenv("ZT_ALERT_WEBHOOK_URL",
                           f"http://127.0.0.1:{srv.server_port}/hook")
        monkeypatch.setattr(pki_lifecycle, "inventory",
                            lambda *a, **k: [_entry("crl", "crl", -1)])
        monkeypatch.setattr(pki_lifecycle, "_run",
                            lambda *a: (1, "execvpe(/bin/bash) failed"))
        assert pki_lifecycle.main(["--renew", "--json"]) == 3
    finally:
        srv.shutdown()
    assert len(got) == 1
    assert got[0]["exit_code"] == 3 and got[0]["failed"][0]["name"] == "crl"
    assert "execvpe" in got[0]["failed"][0]["log_tail"]
    assert got[0]["expired"] == ["crl"]


def test_an_unarmed_pager_is_SAID_on_stderr_and_the_exit_code_survives(
        monkeypatch, capsys):
    monkeypatch.setattr(pki_lifecycle, "inventory",
                        lambda *a, **k: [_entry("crl", "crl", 3)])
    monkeypatch.setattr(pki_lifecycle, "_run", lambda *a: (1, "boom"))
    assert pki_lifecycle.main(["--renew", "--json"]) == 3
    assert "ALERT NOT SENT: ZT_ALERT_WEBHOOK_URL is not set" in capsys.readouterr().err


def test_a_dead_pager_does_not_mask_the_failure(monkeypatch, capsys):
    srv, _ = _stub_server(status=500)
    try:
        monkeypatch.setenv("ZT_ALERT_WEBHOOK_URL",
                           f"http://127.0.0.1:{srv.server_port}/hook")
        monkeypatch.setattr(pki_lifecycle, "inventory",
                            lambda *a, **k: [_entry("crl", "crl", 3)])
        monkeypatch.setattr(pki_lifecycle, "_run", lambda *a: (1, "boom"))
        assert pki_lifecycle.main(["--renew", "--json"]) == 3
    finally:
        srv.shutdown()
    assert "ALERT NOT SENT" in capsys.readouterr().err


def test_check_mode_never_alerts(monkeypatch):
    monkeypatch.setattr(pki_lifecycle, "inventory",
                        lambda *a, **k: [_entry("crl", "crl", -1)])
    monkeypatch.setattr(pki_lifecycle, "send_alert",
                        lambda p: pytest.fail("--check must not page"))
    assert pki_lifecycle.main(["--check"]) == 1
