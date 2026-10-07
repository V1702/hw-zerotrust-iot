"""R2: the SCHR codec, the seven-step verifier, and the trust effects."""
from __future__ import annotations

import struct
import threading

import numpy as np
import pytest

from core.zerotrust import schr
from core.zerotrust.trust_state import TrustState


# ------------------------------------------------------------------ the codec
def _frame(rig, rd, **kw):
    return rig.frame(rd, **kw)


def test_the_frozen_schema_loads_with_the_frozen_numbers():
    cfg = schr.load_config()
    assert (cfg.t_fresh_s, cfg.t_stale_s, cfg.nonce_ttl_s, cfg.enrolment_grace_s) == \
        (5.0, 15.0, 10.0, 30.0)
    assert (cfg.m_vectors, cfg.k_stats, cfg.max_frame, cfg.version) == (4, 8, 512, 1)
    assert cfg.domain == b"ZTIOT-SCHR-v1" and cfg.verify_p99_ms == 20.0


def test_a_maximal_frame_is_284_bytes_and_under_the_bound(rig):
    rd = rig.provision("x" * 32)
    assert len(_frame(rig, rd)) == 284 <= rig.cfg.max_frame


def test_round_trip_every_field(rig):
    rd = rig.provision("rt-1")
    nonce = rig.service.challenge("rt-1")
    frame = rd.device.schr_frame(nonce, rd.config_digest, rd.windows, window_seq=77,
                                 detection_state=2, severity=3, controller_state=1,
                                 tamper_status=0, failed_unlock_count=5, counter=41)
    rec = schr.parse(rig.cfg, frame)
    assert (rec.device_id, rec.counter, rec.nonce, rec.config_digest, rec.window_seq) == \
        ("rt-1", 41, nonce, rd.config_digest, 77)
    assert (rec.detection_state, rec.severity, rec.controller_state, rec.tamper_status,
            rec.failed_unlock_count) == (2, 3, 1, 0, 5)
    assert rec.feature_digest == schr.feature_digest(rig.cfg, rec.stats_raw)
    assert rec.signed_body == frame[:-16] and len(rec.mac) == 16


@pytest.mark.parametrize("mutate,reason", [
    (lambda f: f[:40], "truncated"),
    (lambda f: f + b"\x00", "length_mismatch"),
    (lambda f: f + b"\x00" * 600, "oversized"),
    (lambda f: b"", "truncated"),
    (lambda f: f[:2] + b"\x02" + f[3:], "unknown_version"),
    (lambda f: f[:2] + b"\x00" + f[3:], "unknown_version"),
    (lambda f: f[:3] + b"\x00" + f[4:], "bad_id_length"),
    (lambda f: f[:3] + b"\x21" + f[4:], "bad_id_length"),
])
def test_malformed_frames_are_rejected_at_step_one(rig, mutate, reason):
    rd = rig.provision("mf-1")
    f = _frame(rig, rd)
    with pytest.raises(schr.SchrParseError) as e:
        schr.parse(rig.cfg, mutate(f))
    assert e.value.reason == reason


def test_a_non_finite_statistic_an_unknown_enum_and_a_bad_id_are_rejected(rig):
    rd = rig.provision("mf-2")
    nonce = rig.service.challenge("mf-2")

    def body(**kw):
        return rd.device.sign_body(schr.encode_body(
            rig.cfg, device_id=kw.pop("device_id", "mf-2"), counter=9, nonce=nonce,
            config_digest=rd.config_digest, window_seq=1,
            stats=kw.pop("stats", rd.device.schr_stats(rd.windows)), **kw))
    bad = rd.device.schr_stats(rd.windows).copy()
    bad[0, 0] = np.nan
    with pytest.raises(schr.SchrParseError, match="non_finite_stat"):
        schr.parse(rig.cfg, body(stats=bad))
    with pytest.raises(schr.SchrParseError, match="bad_enum"):
        schr.parse(rig.cfg, body(detection_state=9))
    with pytest.raises(schr.SchrParseError, match="bad_id_charset"):
        schr.parse(rig.cfg, body(device_id="mf 2"))
    with pytest.raises(schr.SchrParseError, match="counter_out_of_range"):
        schr.parse(rig.cfg, rd.device.sign_body(schr.encode_body(
            rig.cfg, device_id="mf-2", counter=2 ** 63, nonce=nonce,
            config_digest=rd.config_digest, window_seq=1,
            stats=rd.device.schr_stats(rd.windows))))
    with pytest.raises(schr.SchrParseError, match="bad_stats_shape"):
        schr.parse(rig.cfg, body(n_vec=3))


# ------------------------------------------------------------- the verifier
def test_a_valid_fresh_record_is_accepted_and_recorded(rig):
    rd = rig.provision("v-1")
    res = rig.submit(rd, detection_state=1, severity=2)
    assert res.accepted and res.reason == "accepted"
    acc = rig.verifier.latest("v-1")
    assert acc.counter >= 1 and acc.detection_state == 1 and acc.severity == 2
    assert rig.store.last_counter("v-1") == acc.counter
    assert rig.service.fresh("v-1") is not None


def _reasons(rig, dev=None):
    return [r["reason"] for r in rig.store.audit_rows(dev, limit=50)]


def test_replay_of_a_spent_record_is_rejected(rig):
    rd = rig.provision("v-2")
    f = _frame(rig, rd)
    assert rig.service.submit(f).accepted
    assert rig.service.submit(f).reason == "nonce_reused"


def test_forged_mac_and_modified_payload_are_bad_mac(rig):
    rd = rig.provision("v-3")
    f = bytearray(_frame(rig, rd))
    f[-1] ^= 0x01                                     # forged tag
    assert rig.service.submit(bytes(f)).reason == "bad_mac"
    g = bytearray(_frame(rig, rd))
    g[30] ^= 0x01                                     # payload modified, tag kept
    assert rig.service.submit(bytes(g)).reason == "bad_mac"


def test_recompute_mismatch_with_a_valid_mac(rig):
    rd = rig.provision("v-4")
    res = rig.service.submit(_frame(rig, rd, feature_digest_override=b"\x11" * 32))
    assert not res.accepted and res.reason == "feature_digest_mismatch"


def test_stale_and_reused_nonces_and_a_foreign_nonce(rig):
    rd, other = rig.provision("v-5"), rig.provision("v-6")
    n = rig.service.challenge("v-5")
    rig.clock.advance(rig.cfg.nonce_ttl_s + 1)
    assert rig.service.submit(_frame(rig, rd, nonce=n)).reason == "nonce_expired"
    foreign = rig.service.challenge("v-6")                    # issued to v-6
    assert rig.service.submit(_frame(rig, rd, nonce=foreign)).reason == "nonce_unknown"
    assert rig.service.submit(_frame(rig, rd, nonce=bytes(16))).reason == "nonce_unknown"


def test_counter_rollback_and_equal_counter(rig):
    rd = rig.provision("v-7")
    assert rig.submit(rd, counter=10).accepted
    assert rig.submit(rd, counter=9).reason == "counter_rollback"
    assert rig.submit(rd, counter=10).reason == "counter_replay"
    assert rig.submit(rd, counter=11).accepted


def test_unknown_device_and_another_devices_key(rig):
    rd, other = rig.provision("v-8"), rig.provision("v-9")
    # a device that was never enrolled
    ghost = rig.provision("ghost-src", issue_cert=False)
    rig.registry.destroy("ghost-src")
    nonce = rig.nonces.issue("ghost-src", "schr")
    res = rig.service.submit(ghost.device.schr_frame(nonce, ghost.config_digest, ghost.windows))
    assert res.reason == "unknown_device"
    # v-9 signs a record that NAMES v-8
    nonce = rig.service.challenge("v-8")
    body = schr.encode_body(rig.cfg, device_id="v-8", counter=5, nonce=nonce,
                            config_digest=rd.config_digest, window_seq=1,
                            stats=rd.device.schr_stats(rd.windows))
    assert rig.service.submit(other.device.sign_body(body)).reason == "bad_mac"


def test_unregistered_config_digest(rig):
    rd = rig.provision("v-10")
    assert rig.submit(rd, config_digest=b"\x5a" * 32).reason == "config_unregistered"


def test_state_is_unchanged_after_any_rejected_record(rig):
    rd = rig.provision("v-11")
    assert rig.submit(rd, counter=20).accepted
    before = (rig.store.state_row("v-11"), rig.service.reference("v-11"),
              rig.nonces.outstanding("v-11", "schr"), rig.trust.state("v-11"))
    live = rig.service.challenge("v-11")
    before = (before[0], before[1], rig.nonces.outstanding("v-11", "schr"), before[3])
    for kw in ({"counter": 3}, {"config_digest": b"\x01" * 32},
               {"feature_digest_override": b"\x00" * 32}):
        assert not rig.service.submit(_frame(rig, rd, nonce=live, **kw)).accepted
    bad = bytearray(_frame(rig, rd, nonce=live)); bad[-1] ^= 1
    assert not rig.service.submit(bytes(bad)).accepted
    after = (rig.store.state_row("v-11"), rig.service.reference("v-11"),
             rig.nonces.outstanding("v-11", "schr"), rig.trust.state("v-11"))
    assert after == before
    assert rig.nonces.check("v-11", "schr", live) == "ok"      # the live nonce survived
    assert rig.service.submit(_frame(rig, rd, nonce=live, counter=21)).accepted


def test_the_counter_survives_a_gateway_restart(rig):
    from core.zerotrust.schr import SchrService, SchrVerifier
    rd = rig.provision("v-12")
    assert rig.submit(rd, counter=50).accepted
    # a NEW verifier + service on the SAME durable store (what a restart leaves)
    v2 = SchrVerifier(rig.cfg, rig.registry, rig.store, clock=rig.clock)
    s2 = SchrService(rig.cfg, v2, rig.trust, rig._degrade, rig._quarantine, clock=rig.clock)
    n = rig.registry.challenge("v-12", "schr")
    assert s2.submit(rd.device.schr_frame(n, rd.config_digest, rd.windows, counter=50)
                     ).reason == "counter_replay"
    n = rig.registry.challenge("v-12", "schr")
    assert s2.submit(rd.device.schr_frame(n, rd.config_digest, rd.windows, counter=51)).accepted


def test_two_concurrent_submissions_of_one_record_accept_exactly_one(rig):
    rd = rig.provision("v-13")
    f = _frame(rig, rd)
    results, barrier = [], threading.Barrier(2)

    def go():
        barrier.wait()
        results.append(rig.service.submit(f))
    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sorted(r.accepted for r in results) == [False, True]


def test_the_database_alone_picks_one_winner_for_a_counter(rig):
    """Bypass the verifier's own locks: 8 threads race ONE conditional UPDATE."""
    rig.provision("v-14")
    wins, barrier = [], threading.Barrier(8)

    def go():
        barrier.wait()
        wins.append(rig.store.cas_counter("v-14", 7, 1, "00" * 32))
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert wins.count(True) == 1


def test_hsm_unavailable_fails_closed(rig):
    rd = rig.provision("v-15")
    f = _frame(rig, rd)
    rig.hsm.disconnect()
    res = rig.service.submit(f)
    assert not res.accepted and res.reason == "hsm_unavailable"
    assert rig.verifier.latest("v-15") is None
    assert rig.store.last_counter("v-15") == -1


def test_database_unavailable_fails_closed(rig, monkeypatch):
    """A store that cannot be reached accepts NOTHING (test double in tests/ only)."""
    from core.zerotrust.r2_store import StoreUnavailable
    rd = rig.provision("v-db")
    frame = _frame(rig, rd)

    def down(*a, **k):
        raise StoreUnavailable("PostgreSQL: connection refused")
    monkeypatch.setattr(rig.store, "config_registered", down)
    res = rig.service.submit(frame)
    assert not res.accepted and res.reason == "db_unavailable"
    monkeypatch.undo()
    monkeypatch.setattr(rig.store, "cas_counter", down)
    res = rig.service.submit(_frame(rig, rd))
    assert not res.accepted and res.reason == "db_unavailable"
    assert rig.verifier.latest("v-db") is None


def test_the_auth_path_does_not_import_the_legacy_puf_measurement_model():
    """core/hsm/puf_engine.py derives its seed from the device id: it must stay off
    the authentication path."""
    import ast
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    for rel in ("core/zerotrust", "gateway"):
        for f in (root / rel).rglob("*.py"):
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for n in ast.walk(tree):
                mods = []
                if isinstance(n, ast.Import):
                    mods = [a.name for a in n.names]
                elif isinstance(n, ast.ImportFrom):
                    mods = [n.module or ""] + [f"{n.module}.{a.name}" for a in n.names]
                assert not any("puf_engine" in m or m.endswith("PUFEngine") for m in mods), f


def test_the_verify_result_never_carries_a_reason_to_the_device(rig):
    """The verifier returns a reason for the AUDIT LOG; the route turns every
    failure into the same 400 {"accepted": false}."""
    from fastapi.testclient import TestClient
    from gateway.api.main import app
    from tests.r2_support import device_token, gateway_stack
    gw = gateway_stack()
    auth = {"Authorization": f"Bearer {device_token('v-16')}"}   # the challenge needs the device's bearer
    rd = gw.devices["v-16"]
    with TestClient(app) as c:
        for frame in (b"", b"\x00" * 100, gw.frame(rd, counter=0)[:-1] + b"\x00"):
            r = c.post("/api/v1/schr", json={"frame": frame.hex()})
            assert r.status_code == 400 and r.json() == {"accepted": False}
        n = c.post("/api/v1/schr/challenge", json={"device_id": "v-16"}, headers=auth).json()["nonce"]
        ok = rd.device.schr_frame(bytes.fromhex(n), rd.config_digest, rd.windows)
        assert c.post("/api/v1/schr", json={"frame": ok.hex()}, headers=auth).json() == {"accepted": True}
        assert c.post("/api/v1/schr", json={"frame": "zz"}).json() == {"accepted": False}
        # FU3 audit: the AUTHENTICATED channel carries no reason either (an invalid
        # record there quarantines the device -- and still says only accepted: false)
        bad = gw.frame(rd, counter=0)[:-1] + b"\x00"
        r = c.post("/api/v1/schr", json={"frame": bad.hex()}, headers=auth)
        assert r.status_code == 400 and r.json() == {"accepted": False}


# ------------------------------------------------------------ trust effects
def test_missing_t_fresh_degrades_and_missing_t_stale_quarantines(rig):
    rd = rig.provision("t-1")
    assert rig.submit(rd).accepted
    rig.clock.advance(rig.cfg.t_fresh_s - 0.1)
    assert rig.service.sweep() == [] and rig.trust.state("t-1") is TrustState.TRUSTED
    rig.clock.advance(0.2)
    assert rig.service.sweep() == [("t-1", "degraded")]
    assert rig.trust.state("t-1") is TrustState.DEGRADED
    rig.clock.advance(rig.cfg.t_stale_s - rig.cfg.t_fresh_s)
    assert rig.service.sweep() == [("t-1", "quarantined")]
    assert rig.trust.state("t-1") is TrustState.QUARANTINED
    assert rig.service.sweep() == []                       # never re-enforces


def test_the_first_deadline_is_enrolment_plus_grace(rig):
    rig.provision("t-2")
    rig.clock.advance(rig.cfg.enrolment_grace_s + rig.cfg.t_fresh_s - 0.1)
    assert rig.service.sweep() == []
    rig.clock.advance(0.2)
    assert rig.service.sweep() == [("t-2", "degraded")]


def test_a_valid_record_resets_the_clock(rig):
    rd = rig.provision("t-3")
    for _ in range(5):
        assert rig.submit(rd).accepted
        rig.clock.advance(rig.cfg.t_fresh_s - 1)
        assert rig.service.sweep() == []


def test_hardware_trust_goes_stale_into_software(rig):
    rd = rig.provision("t-4")
    assert rig.logged_in_hardware(rd).trust_level == "hardware"
    rig.clock.advance(rig.cfg.t_fresh_s + 0.1)
    rig.auth._reset_attempts("t-4")
    tok = rig.login(rd)
    assert tok is not None and tok.trust_level == "software"       # not hardware


def test_invalid_record_quarantines_only_on_an_authenticated_channel(rig):
    a, b = rig.provision("t-5"), rig.provision("t-6")
    bad = bytearray(_frame(rig, a)); bad[-1] ^= 1
    assert not rig.service.submit(bytes(bad)).accepted                    # unauthenticated
    assert rig.trust.state("t-5") is TrustState.TRUSTED
    assert not rig.service.submit(bytes(bad), authenticated_device="t-6").accepted
    assert rig.trust.state("t-5") is TrustState.TRUSTED                    # wrong identity
    bad2 = bytearray(_frame(rig, a)); bad2[-1] ^= 1
    assert not rig.service.submit(bytes(bad2), authenticated_device="t-5").accepted
    assert rig.trust.state("t-5") is TrustState.QUARANTINED
    assert ("quarantine", "t-5", "invalid SCHR (bad_mac)") in rig.actions


@pytest.mark.parametrize("kw,reason", [
    ({"counter": 1}, "counter_rollback"),
    ({"config_digest": b"\x77" * 32}, "config_unregistered"),
    ({"feature_digest_override": b"\x00" * 32}, "feature_digest_mismatch"),
])
def test_each_quarantining_reason_quarantines_on_an_authenticated_channel(rig, kw, reason):
    rd = rig.provision("t-7")
    assert rig.submit(rd, counter=5).accepted
    res = rig.submit(rd, authenticated=True, **kw)
    assert res.reason == reason
    assert rig.trust.state("t-7") is TrustState.QUARANTINED


def test_non_attributable_failures_never_quarantine(rig):
    rd = rig.provision("t-8")
    for f in (_frame(rig, rd, nonce=bytes(16)), b"junk" * 30):      # unknown nonce, garbage
        rig.service.submit(f, authenticated_device="t-8")
    assert rig.trust.state("t-8") is TrustState.TRUSTED


def test_tamper_status_quarantines_even_when_the_record_is_valid(rig):
    rd = rig.provision("t-9")
    res = rig.submit(rd, tamper_status=1)
    assert res.accepted
    assert rig.trust.state("t-9") is TrustState.QUARANTINED


def test_a_degraded_device_recovers_after_the_hold(rig):
    rd = rig.provision("t-10")
    assert rig.submit(rd).accepted
    rig.clock.advance(rig.cfg.t_fresh_s + 0.1)
    rig.service.sweep()
    assert rig.trust.state("t-10") is TrustState.DEGRADED
    assert rig.submit(rd).accepted
    assert rig.trust.state("t-10") is TrustState.DEGRADED          # hold not elapsed
    rig.trust.config.__class__          # (config is frozen; the hold is degraded_hold_s)
    rig.trust.get("t-10").hold_started -= rig.trust.config.degraded_hold_s + 1
    assert rig.submit(rd).accepted
    assert rig.trust.state("t-10") is TrustState.TRUSTED


def test_refresh_needs_an_schr_newer_than_the_token(rig):
    rd = rig.provision("t-11")
    tok = rig.logged_in_hardware(rd)
    assert rig.auth.refresh_token(tok.token) is None
    assert rig.submit(rd).accepted
    assert rig.auth.refresh_token(tok.token) is not None
    rig.clock.advance(rig.cfg.t_fresh_s + 1)                       # newer but STALE
    assert rig.auth.refresh_token(tok.token) is None


def test_fresh_record_valid_gates_the_operator_restore(rig):
    rd = rig.provision("t-12")
    assert rig.submit(rd).accepted
    rig._quarantine("t-12", "test")
    assert rig.service.fresh_record_valid("t-12") is False         # predates the quarantine
    import time as _t
    _t.sleep(0.01)
    assert rig.submit(rd).accepted
    assert rig.service.fresh_record_valid("t-12") is True
    rig.clock.advance(rig.cfg.t_fresh_s + 1)
    assert rig.service.fresh_record_valid("t-12") is False         # stale again


def test_window_stats_are_the_eight_documented_statistics():
    x = np.arange(128, dtype=float)
    s = schr.window_stats(x)
    assert s.shape == (8,) and s.dtype == np.float32
    assert s[0] == pytest.approx(63.5) and s[2] == 0 and s[3] == 127
    assert s[7] == pytest.approx(1.0)


def test_one_missed_t_fresh_interval_degrades_and_never_quarantines(rig):
    """R2 follow-up 4. ONE missed interval -- the record is due at T_fresh and arrives
    after it -- is DEGRADED, exactly once, with no quarantine enforcement at any point,
    on the production sweep cadence (0.1 s). The device then reports, and the clock is
    reset: a further full T_stale of silence-free operation never quarantines it."""
    rd = rig.provision("t-one-miss")
    assert rig.submit(rd).accepted
    step = rig.cfg.sweep_interval_s
    swept = []
    t = 0.0
    while t < rig.cfg.t_fresh_s + 1.0:                 # the record is ~1 s late
        rig.clock.advance(step)
        t += step
        swept += rig.service.sweep()
    assert swept == [("t-one-miss", "degraded")]
    assert rig.trust.state("t-one-miss") is TrustState.DEGRADED
    assert [a[0] for a in rig.actions] == ["degrade"]          # no quarantine, ever
    assert rig.trust.state("t-one-miss") is not TrustState.QUARANTINED
    # the late record lands: the clock resets, the device is not quarantined afterwards
    assert rig.submit(rd).accepted
    for _ in range(int((rig.cfg.t_fresh_s - 0.5) / step)):
        rig.clock.advance(step)
        assert rig.service.sweep() == []
    assert [a[0] for a in rig.actions] == ["degrade"]
    assert rig.trust.state("t-one-miss") is not TrustState.QUARANTINED


# ---------------------------------------------------------------------------
# R2 follow-up 4, mutation control: break the tiering and the tests above must fail
# ---------------------------------------------------------------------------
def _tier_scenario(rig, service, dev: str):
    """One late interval, then continued silence to T_stale, on the production sweep
    cadence. Returns (actions after the first miss, final trust state, all actions)."""
    rd = rig.provision(dev)
    assert service.submit(rig.frame(rd)).accepted
    step = rig.cfg.sweep_interval_s
    t = 0.0
    while t < rig.cfg.t_fresh_s + 1.0:                 # ONE missed T_fresh
        rig.clock.advance(step)
        t += step
        service.sweep()
    after_first_miss = [a[0] for a in rig.actions]
    while t < rig.cfg.t_stale_s + 1.5:                 # ... and no record ever again
        rig.clock.advance(step)
        t += step
        service.sweep()
    return after_first_miss, rig.trust.state(dev), [a[0] for a in rig.actions]


def test_tiering_scenario_on_the_real_service(rig):
    """The two properties the mutants below break, stated once on the real code."""
    first, final, allacts = _tier_scenario(rig, rig.service, "t-tier-real")
    assert first == ["degrade"]                                # one miss: DEGRADED only
    assert final is TrustState.QUARANTINED and allacts == ["degrade", "quarantine"]


@pytest.mark.parametrize("point", ["sweep_fresh_quarantines", "sweep_stale_only_degrades"])
def test_tiering_mutation_control__the_scenario_FAILS_when_the_tiering_is_broken(rig, point):
    from deployment.r2 import mutants as MU
    mut = MU.load_mutant(MU.SCHR, [point], f"tier_{point}")
    ms = mut.SchrService(rig.cfg, rig.verifier, rig.trust, rig._degrade, rig._quarantine,
                         clock=rig.clock)
    first, final, allacts = _tier_scenario(rig, ms, f"t-tier-{point[:12]}")
    real_ok = (first == ["degrade"] and final is TrustState.QUARANTINED
               and allacts == ["degrade", "quarantine"])
    assert not real_ok, "the broken tiering passed the tiering scenario: the test cannot fail"
    if point == "sweep_fresh_quarantines":
        assert first == ["quarantine"]                         # quarantined on ONE miss
    else:
        assert final is TrustState.DEGRADED and "quarantine" not in allacts
