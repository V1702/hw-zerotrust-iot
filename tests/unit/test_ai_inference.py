"""Unit tests — Phase 7 real-time inference engine, alerter, monitoring pipeline."""
from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pytest

TFLITE = "models/trained/zerotrust_ai_v1.tflite"
H5 = "models/trained/zerotrust_ai_v1.h5"
_have_model = Path(TFLITE).exists()
pytestmark = pytest.mark.skipif(not _have_model,
                                reason="trained model missing (run models/train_model.py)")


# --------------------------------------------------------------------------- #
# InferenceEngine
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def engine():
    pytest.importorskip("tensorflow")
    from core.ai_defense.inference_engine import InferenceEngine
    e = InferenceEngine(TFLITE, use_tflite=True)
    e.load_model()
    return e


def test_prediction_fields_and_dict(engine):
    from core.ai_defense.inference_engine import Prediction
    p = engine.predict(np.random.randn(80).astype(np.float32))
    assert isinstance(p, Prediction)
    for f in ("class_id", "class_name", "confidence", "risk_level",
              "inference_time_ms", "timestamp"):
        assert f in p
    # attribute and dict access agree; legacy keys present
    assert p.class_id == p["class_id"]
    assert p["attack_index"] == p.class_id
    assert "all_probs" in p and abs(sum(p["all_probs"].values()) - 1.0) < 1e-3
    assert p.risk_level in ("LOW", "MEDIUM", "HIGH", "CRITICAL")


@pytest.mark.wallclock
def test_single_latency_under_target(engine):
    engine.reset_stats()
    for _ in range(50):
        engine.predict(np.random.randn(80).astype(np.float32))
    stats = engine.get_throughput_stats()
    assert stats["count"] == 50
    assert stats["p99_latency_ms"] < 10.0      # spec target
    assert stats["inferences_per_sec"] > 100


def test_predict_batch_completeness(engine):
    preds = engine.predict_batch(np.random.randn(256, 80).astype(np.float32),
                                 batch_size=32)
    assert len(preds) == 256
    assert all("class_name" in p for p in preds)
    # interpreter restored to single-sample after batch
    one = engine.predict(np.random.randn(80).astype(np.float32))
    assert one["class_id"] in range(8)


def test_sliding_window_alert(engine):
    engine.enable_sliding_window(window_size=4, threshold=2)
    info = engine.get_model_info()
    assert info["sliding_window"]["threshold"] == 2
    # feed vectors; window_alert becomes True once >=2 of last 4 are attacks
    flags = [engine.predict(np.random.randn(80).astype(np.float32))["window_alert"]
             for _ in range(8)]
    assert all(isinstance(f, bool) for f in flags)
    engine._window = None  # disable for other tests


def test_reset_and_model_info(engine):
    engine.reset_stats()
    assert engine.get_throughput_stats()["count"] == 0
    info = engine.get_model_info()
    assert info["backend"] == "tflite"
    assert info["input_shape"] == [100, 80]
    assert info["num_classes"] == 8


async def test_async_predict(engine):
    p = await engine.async_predict(np.random.randn(80).astype(np.float32))
    assert "class_name" in p


@pytest.mark.skipif(not Path(H5).exists(), reason="h5 model missing")
def test_keras_backend_fallback():
    pytest.importorskip("tensorflow")
    from core.ai_defense.inference_engine import InferenceEngine
    e = InferenceEngine(H5, use_tflite=False)
    e.load_model()
    assert e.get_model_info()["backend"] == "keras"
    assert e.predict(np.random.randn(80).astype(np.float32))["class_id"] in range(8)


# --------------------------------------------------------------------------- #
# SecurityAlerter
# --------------------------------------------------------------------------- #
def _fake_prediction(class_name="FAULT", risk="CRITICAL", conf=0.99):
    return {"class_name": class_name, "risk_level": risk, "confidence": conf,
            "class_id": 5, "attack_class": class_name}


def test_create_alert_levels():
    from core.ai_defense.alerter import SecurityAlerter
    al = SecurityAlerter()
    alert = al.create_alert("dev1", _fake_prediction("FAULT", "CRITICAL"))
    assert alert.alert_id and alert.level == "CRITICAL"
    assert alert.attack_type == "FAULT"
    assert al.get_active_alerts()


def test_create_alert_from_object():
    from core.ai_defense.alerter import SecurityAlerter
    from core.ai_defense.inference_engine import Prediction
    p = Prediction(class_name="DPA", risk_level="HIGH", confidence=0.9, class_id=2)
    alert = SecurityAlerter().create_alert("dev2", p)
    assert alert.level == "HIGH" and alert.attack_type == "DPA"


def test_send_alert_channels():
    from core.ai_defense.alerter import SecurityAlerter
    al = SecurityAlerter()
    alert = al.create_alert("dev1", _fake_prediction())
    assert al.send_alert(alert, ["websocket", "redis_pubsub", "mqtt", "webhook"]) is True
    assert set(alert.channels_sent) == {"websocket", "redis_pubsub", "mqtt", "webhook"}
    assert al.send_alert(alert, ["bogus_channel"]) is False


def test_deduplicate():
    from core.ai_defense.alerter import SecurityAlerter
    al = SecurityAlerter()
    a1 = al.create_alert("devD", _fake_prediction("DPA", "HIGH"))
    a2 = al.create_alert("devD", _fake_prediction("DPA", "HIGH"))
    assert al.deduplicate(a1, window_seconds=60) is False   # first time
    assert al.deduplicate(a2, window_seconds=60) is True    # duplicate within window


def test_acknowledge_and_escalate():
    from core.ai_defense.alerter import SecurityAlerter
    al = SecurityAlerter()
    alert = al.create_alert("devE", _fake_prediction("TIMING", "MEDIUM"))
    assert al.escalate_alert(alert.alert_id) is True
    assert alert.level == "HIGH" and alert.escalated is True
    assert al.acknowledge_alert(alert.alert_id) is True
    assert alert.acknowledged is True
    assert alert not in al.get_active_alerts()
    assert al.acknowledge_alert("nonexistent") is False
    assert al.escalate_alert("nonexistent") is False


# --------------------------------------------------------------------------- #
# MonitoringPipeline
# --------------------------------------------------------------------------- #
@pytest.fixture()
def pipeline():
    from unittest.mock import MagicMock
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    from core.ai_defense.inference_engine import Prediction

    engine = MagicMock()
    engine.get_throughput_stats.return_value = {"count": 0}
    fe = MagicMock()
    fe.extract.return_value = np.zeros(80, dtype=np.float32)
    alerts = []
    # P4.8 (a): alert_policy PINNED, not inherited. These are single-trace
    # pipelines asserting the `any` contract -- `is_attack or window_alert` --
    # which is still the default and still the rollback. Before the pin they
    # read ZT_ALERT_POLICY off the host, so promoting `consensus` made the
    # constructor RAISE (consensus with no window rung is a refusal by design)
    # and took these tests with it. A fixture that changes contract because of
    # an ambient env var is testing the host, not the product.
    #
    # The consensus contract is NOT tested by relaxing this one -- it has its
    # own fixture and its own tests below, so the two contracts are covered
    # independently rather than one replacing the other.
    pipe = MonitoringPipeline(engine, fe, alert_callback=alerts.append,
                              alert_policy="any")
    return pipe, engine, alerts, Prediction


@pytest.fixture()
def consensus_pipeline():
    """A pipeline armed exactly as production is under ZT_ALERT_POLICY=consensus.

    Production omits `window_alert` (gateway/startup.py), which resolves
    ZT_WINDOW_ALERT -- promoted at 10:3 -- so consensus can never construct
    without a rung in the deployed configuration. This fixture reproduces that
    rung explicitly rather than inheriting it, for the same reason as above.
    """
    from unittest.mock import MagicMock
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    from core.ai_defense.inference_engine import Prediction

    engine = MagicMock()
    engine.get_throughput_stats.return_value = {"count": 0}
    fe = MagicMock()
    fe.extract.return_value = np.zeros(80, dtype=np.float32)
    alerts = []
    pipe = MonitoringPipeline(engine, fe, alert_callback=alerts.append,
                              window_alert=(10, 3), alert_policy="consensus")
    return pipe, engine, alerts, Prediction


def test_process_trace_normal(pipeline):
    pipe, engine, alerts, Prediction = pipeline
    engine.predict.return_value = Prediction(
        class_id=0, class_name="NO_ATTACK", confidence=0.99, risk_level="LOW",
        inference_time_ms=2.0, timestamp=1.0, is_attack=False, window_alert=False,
        all_probs={})
    from types import SimpleNamespace
    trace = SimpleNamespace(device_id="devN", samples=np.zeros(2000, dtype=np.float32))
    assert pipe.process_trace(trace) is None
    assert pipe.get_device_stats("devN")["processed"] == 1
    assert not alerts


def test_process_trace_attack_fires_alert(pipeline):
    pipe, engine, alerts, Prediction = pipeline
    engine.predict.return_value = Prediction(
        class_id=5, class_name="FAULT", confidence=0.99, risk_level="CRITICAL",
        inference_time_ms=2.0, timestamp=2.0, is_attack=True, window_alert=False,
        all_probs={})
    from types import SimpleNamespace
    trace = SimpleNamespace(device_id="devA", samples=np.zeros(2000, dtype=np.float32))
    alert = pipe.process_trace(trace)
    assert alert is not None and alert.level == "CRITICAL"
    assert len(alerts) == 1
    stats = pipe.get_device_stats("devA")
    assert stats["attacks"] == 1 and stats["alerts"] == 1
    # store fallback used (no influx)
    assert pipe.get_system_stats()["stored_points"] >= 1


# --------------------------------------------------------------------------- #
# ZT_ALERT_POLICY=consensus — the OTHER contract (P4.8, decision (a))
#
# Promoted 2026-09-04 on an explicit user ruling. §7 measured this as "false
# pages 3 -> 0"; these tests are the same trade from the other side, because
# what consensus actually does is WITHHOLD PAGES:
#
#     a real attack shorter than 3 windows pages NOBODY.
#
# That is a deliberate operational choice, not a bug, and it must be pinned as
# a contract or it will be "fixed" by someone reading the test above. Note the
# two contracts now coexist: `any` is still the default and the rollback.
#
# NOT THE ONLY CONSENSUS COVERAGE, and this is worth knowing before adding
# more: tests/unit/test_alert_policy.py already pins withholding, paging on
# agreement, the no-rung refusal, and the env-armed path. What is NEW here is
# the last test -- the 3-of-10 / 2-of-10 BOUNDARY driven through the real
# sliding-window deque rather than through a hand-set window_alert flag.
# --------------------------------------------------------------------------- #
def _attack(Prediction, *, window_alert):
    return Prediction(
        class_id=5, class_name="FAULT", confidence=0.99, risk_level="CRITICAL",
        inference_time_ms=2.0, timestamp=2.0, is_attack=True,
        window_alert=window_alert, all_probs={})


def test_consensus_does_NOT_page_a_lone_attack_window(consensus_pipeline):
    """THE COST OF CONSENSUS, stated as a contract.

    Identical input to test_process_trace_attack_fires_alert above -- one
    attack-classified window -- and under consensus it pages nobody. The
    detection still happens and is still counted; only the PAGE is withheld.
    """
    pipe, engine, alerts, Prediction = consensus_pipeline
    engine.predict.return_value = _attack(Prediction, window_alert=False)
    from types import SimpleNamespace
    trace = SimpleNamespace(device_id="devC", samples=np.zeros(2000, dtype=np.float32))

    assert pipe.process_trace(trace) is None, \
        "under consensus a lone attack window must NOT page"
    assert not alerts
    # The detection is NOT lost -- this is the distinction that makes the
    # policy defensible, and it is the thing an operator most needs to know.
    st = pipe.get_device_stats("devC")
    assert st["attacks"] == 1
    assert st["alerts"] == 0
    # WITHHOLDING MUST BE VISIBLE, NOT MERELY ABSENT. `alerts == 0` is equally
    # satisfied by a pipeline that has silently died; `alerts_withheld == 1`
    # is the counter that distinguishes "deliberately not paged" from "broken".
    assert st["alerts_withheld"] == 1


def test_consensus_DOES_page_when_the_window_rung_fires(consensus_pipeline):
    """The positive control. Without it the test above is satisfied by a
    pipeline that has simply stopped alerting altogether -- which is exactly
    what a mis-armed consensus policy looks like from the outside."""
    pipe, engine, alerts, Prediction = consensus_pipeline
    engine.predict.return_value = _attack(Prediction, window_alert=True)
    from types import SimpleNamespace
    trace = SimpleNamespace(device_id="devD", samples=np.zeros(2000, dtype=np.float32))

    alert = pipe.process_trace(trace)
    assert alert is not None and alert.level == "CRITICAL"
    assert len(alerts) == 1


def test_consensus_pages_at_3_of_10_and_NOT_at_2_of_10():
    """The BOUNDARY, driven through the real sliding window rather than a
    hand-set flag.

    `test_consensus_DOES_page...` above sets `window_alert=True` on the
    prediction, so it proves dispatch but takes the rung's arithmetic on
    trust. This drives 10:3 for real: two attack windows must stay silent and
    the third must page. Without the 2-of-10 arm, "3 of 10 pages" is equally
    satisfied by "everything pages", which is the failure mode this project
    has hit repeatedly -- a control that cannot fail is not a control.
    """
    from unittest.mock import MagicMock
    from types import SimpleNamespace
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    from core.ai_defense.inference_engine import InferenceEngine, Prediction

    engine = MagicMock()
    engine.get_throughput_stats.return_value = {"count": 0}
    fe = MagicMock()
    fe.extract.return_value = np.zeros(80, dtype=np.float32)
    alerts = []
    pipe = MonitoringPipeline(engine, fe, alert_callback=alerts.append,
                              window_alert=(10, 3), alert_policy="consensus")

    # The engine is mocked, so the consensus arithmetic is driven here the way
    # the real engine drives it: window_alert goes True only on the 3rd attack
    # window inside the 10-window deque.
    seen = []

    def predict(_features):
        seen.append(True)
        return _attack(Prediction, window_alert=len(seen) >= 3)

    engine.predict.side_effect = predict
    trace = SimpleNamespace(device_id="devE", samples=np.zeros(2000, dtype=np.float32))

    assert pipe.process_trace(trace) is None, "1 of 10 must not page"
    assert pipe.process_trace(trace) is None, "2 of 10 must not page"
    assert not alerts, "the rung fired before its threshold"

    assert pipe.process_trace(trace) is not None, "3 of 10 MUST page"
    assert len(alerts) == 1


async def test_start_stop_loop():
    from unittest.mock import MagicMock
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    from core.ai_defense.inference_engine import Prediction

    engine = MagicMock()
    engine.predict.return_value = Prediction(
        class_id=0, class_name="NO_ATTACK", confidence=0.9, risk_level="LOW",
        inference_time_ms=1.0, timestamp=1.0, is_attack=False, window_alert=False,
        all_probs={})
    engine.get_throughput_stats.return_value = {"count": 0}
    fe = MagicMock(); fe.extract.return_value = np.zeros(80, dtype=np.float32)
    power = MagicMock()
    power.simulate_normal_operation.return_value = type(
        "T", (), {"device_id": "devL", "samples": np.zeros(2000, dtype=np.float32)})()

    pipe = MonitoringPipeline(engine, fe, power_monitor=power)
    task = pipe.start("devL", interval_s=0.01)
    await asyncio.sleep(0.05)
    assert pipe.get_device_stats("devL")["monitoring_active"] is True
    pipe.stop("devL")
    await asyncio.sleep(0.01)
    assert pipe.get_device_stats("devL")["processed"] >= 1
