"""P5 (2026-09-10) — pins for the two harness defects the live run hit.

1. ``live_traffic_run.main()`` wrote its per-window file to a HARD-CODED path,
   the committed ``live_traffic_windows.jsonl``, opened ``"w"`` — so a new run
   truncated committed evidence whatever ``--runs-dir``/``--out`` said. The path
   is now ``--jsonl``; these pins keep it a flag and keep the default unchanged.
2. A positive control on this host must forge ``window_alert``, never
   ``is_attack``: ``ZT_ALERT_POLICY=consensus`` keys dispatch on
   ``window_alert`` alone, so an ``is_attack`` control is inert (P4.12).
"""
from __future__ import annotations

import inspect


def test_the_per_window_file_is_a_flag_not_a_hard_coded_path():
    from models.robustness import live_traffic_run

    src = inspect.getsource(live_traffic_run.main)
    assert 'ap.add_argument("--jsonl", default=str(JSONL)' in src, (
        "the per-window path must be a flag whose default is unchanged")
    assert "open(args.jsonl," in src, "main() must open the flag's path"
    assert "open(JSONL," not in src, (
        "opening the module constant ignores --jsonl and truncates the "
        "COMMITTED live_traffic_windows.jsonl on every new run")


def test_the_p5_positive_control_forges_window_alert_and_never_is_attack():
    from models.robustness import p5_positive_control as pc

    src = inspect.getsource(pc.main)
    assert 'forge(engine, {"window_alert": True})' in src
    assert '"is_attack": True' not in src, (
        "an is_attack-forced control is INERT under consensus (P4.12)")


def test_the_p5_positive_control_redacts_the_topic_from_logs(monkeypatch):
    """The alerter logs the full webhook URL on every delivered page."""
    import io
    import sys

    from loguru import logger

    from models.robustness import p5_positive_control as pc

    buf = io.StringIO()
    monkeypatch.setattr(sys, "stderr", buf)
    secret = "https://ntfy.example/not-a-real-topic-p5-test"
    try:
        pc.redact_logs(secret)
        logger.info(f"[webhook->{secret}] DELIVERED HTTP 200")
    finally:
        logger.remove()
        logger.add(sys.__stderr__)
    out = buf.getvalue()
    assert secret not in out and pc.REDACTED in out


def test_the_live_run_records_the_webhook_state_but_not_its_topic(monkeypatch):
    """P5's report carried the full pager URL in ``deployed_flags``."""
    from models.robustness import live_traffic_run as ltr

    assert "_flag_shown(f) for f in ALL_DEPLOYMENT_FLAGS" in inspect.getsource(
        ltr.main)
    secret = "not-a-real-topic-p5-flags"
    monkeypatch.setenv("ZT_ALERT_WEBHOOK_URL", f"https://ntfy.example/{secret}")
    shown = ltr._flag_shown("ZT_ALERT_WEBHOOK_URL")
    assert shown and secret not in shown and "ntfy.example" in shown
    monkeypatch.delenv("ZT_ALERT_WEBHOOK_URL")
    assert ltr._flag_shown("ZT_ALERT_WEBHOOK_URL") is None, "unset stays null"
    monkeypatch.setenv("ZT_WINDOW_ALERT", "10:3")
    assert ltr._flag_shown("ZT_WINDOW_ALERT") == "10:3", "other flags verbatim"
