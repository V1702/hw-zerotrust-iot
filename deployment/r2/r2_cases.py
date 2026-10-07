"""R2 negative cases, their mutation controls, and the randomised mutation fuzz.

Imported by ``deployment.r2.r2_harness`` (in the gateway container, on the real
HSM token and the real PostgreSQL). Nothing here mocks a collaborator: every case
is a real record or a real login against the real verifier, and every control is
the SAME input against a source-level copy of the verifier with ONE check
disabled (``deployment.r2.mutants``).

Evidence tiers (carried into the result JSON by the caller):
    device / PUF .......... SW-SYNTHETIC (emulator process, simulated SRAM PUF)
    verifier logic ........ SW-MEASURED
    SCHR payload from
    captures .............. MEASURED-HW (replayed Nexys A7 captures)
"""
from __future__ import annotations

import hashlib
import os
import random
import struct
import time
from dataclasses import dataclass, field
from typing import Callable

from core.zerotrust import schr
from deployment.r2 import mutants as MU


# --------------------------------------------------------------------------- #
# outcome helpers
# --------------------------------------------------------------------------- #
def audit_reason(ctx, device_id: str) -> str | None:
    rows = ctx.gw.r2store.audit_rows(device_id, limit=1)
    return rows[0]["reason"] if rows else None


def classify(outcome, expect_reason: str) -> dict:
    """``outcome`` is a SchrResult, an AuthToken/None (login), or an exception."""
    if isinstance(outcome, BaseException):
        return {"outcome": f"CRASH:{type(outcome).__name__}", "accepted": False,
                "same_reason": False, "detail": str(outcome)[:200]}
    if hasattr(outcome, "accepted"):                                 # SchrResult
        if outcome.accepted:
            return {"outcome": "ACCEPTED", "accepted": True, "same_reason": False}
        same = outcome.reason == expect_reason
        return {"outcome": "REJECTED_SAME_REASON" if same
                else f"REJECTED_ELSEWHERE:{outcome.reason}",
                "accepted": False, "same_reason": same, "reason": outcome.reason}
    raise TypeError(type(outcome))


@dataclass
class Case:
    id: str
    title: str
    expect_reason: str                     # the audit-log reason the REAL verifier gives
    build: Callable                        # ctx -> (frame_bytes, device_id)
    schr_points: list = field(default_factory=list)       # mutation points in schr.py
    registry_points: list = field(default_factory=list)   # ... in puf_registry.py
    note: str = ""


def mutant_verifier(ctx, case: Case):
    """A SchrVerifier from (possibly) mutated source, over the REAL registry
    state: same HSM token, same PostgreSQL, same nonce store."""
    gw = ctx.gw
    schr_mod = MU.load_mutant(MU.SCHR, case.schr_points, case.id + "s") \
        if case.schr_points else schr
    reg = gw.puf
    if case.registry_points:
        reg_mod = MU.load_mutant(MU.REGISTRY, case.registry_points, case.id + "r")
        reg = reg_mod.PufRegistry(gw.keys.hsm, gw.r2store, gw.puf.nonces)
    return schr_mod.SchrVerifier(ctx.cfg, reg, gw.r2store)


# --------------------------------------------------------------------------- #
# the SCHR negatives
# --------------------------------------------------------------------------- #
def _mk(ctx, name):
    return ctx.device(f"{ctx.tag}-{name}")


def b_replay(ctx):
    rd = _mk(ctx, "n01")
    f = ctx.frame(rd)
    assert ctx.svc.submit(f).accepted                  # the original is accepted ...
    return f, rd.device_id                             # ... and this is its replay


def b_forged_mac(ctx):
    rd = _mk(ctx, "n02")
    f = bytearray(ctx.frame(rd))
    f[-1] ^= 0x01
    return bytes(f), rd.device_id


def b_payload_modified(ctx):
    rd = _mk(ctx, "n03")
    f = bytearray(ctx.frame(rd))
    id_len = f[3]
    f[4 + id_len + 8 + 16 + 32 + 7] ^= 0x01            # lowest byte of window_seq; tag kept
    return bytes(f), rd.device_id


def b_recompute_mismatch(ctx):
    rd = _mk(ctx, "n04")
    return ctx.frame(rd, feature_digest_override=b"\x11" * 32), rd.device_id


def b_stale_nonce(ctx):
    rd = _mk(ctx, "n05")
    n = ctx.svc.challenge(rd.device_id)
    time.sleep(ctx.cfg.nonce_ttl_s + 0.5)              # the VERIFIER'S clock, not the device's
    return ctx.frame(rd, nonce=n), rd.device_id


def b_reused_nonce(ctx):
    rd = _mk(ctx, "n06")
    n = ctx.svc.challenge(rd.device_id)
    assert ctx.svc.submit(ctx.frame(rd, nonce=n, counter=5)).accepted
    return ctx.frame(rd, nonce=n, counter=6), rd.device_id


def b_counter_rollback(ctx):
    rd = _mk(ctx, "n07")
    assert ctx.svc.submit(ctx.frame(rd, counter=10)).accepted
    return ctx.frame(rd, counter=9), rd.device_id


def b_unknown_device(ctx):
    dflt = ctx.device("r2-default-key")                 # what a flawed verifier falls back to
    ghost = "n08-ghost"
    nonce = ctx.gw.puf.nonces.issue(ghost, "schr")      # the nonce store does not ask who
    body = schr.encode_body(ctx.cfg, device_id=ghost, counter=3, nonce=nonce,
                            config_digest=dflt.config_digest, window_seq=1,
                            stats=dflt.device.schr_stats(dflt.windows))
    return dflt.device.sign_body(body), ghost


def b_another_devices_key(ctx):
    a, b = _mk(ctx, "n09a"), _mk(ctx, "n09b")
    nonce = ctx.svc.challenge(a.device_id)
    body = schr.encode_body(ctx.cfg, device_id=a.device_id, counter=4, nonce=nonce,
                            config_digest=a.config_digest, window_seq=1,
                            stats=a.device.schr_stats(a.windows))
    return b.device.sign_body(body), a.device_id        # names A, signed with B's key


def b_revoked_device(ctx):
    rd = _mk(ctx, "n10")
    f = ctx.frame(rd)                                   # valid, live nonce, BEFORE the revocation
    assert ctx.gw.puf.revoke(rd.device_id)
    return f, rd.device_id


def b_unregistered_config(ctx):
    rd = _mk(ctx, "n11")
    return ctx.frame(rd, config_digest=b"\x5a" * 32), rd.device_id


def b_truncated(ctx):
    rd = _mk(ctx, "n13")
    return ctx.frame(rd)[:40], rd.device_id            # cut off mid-header


def b_truncated_tail(ctx):
    rd = _mk(ctx, "n13b")
    return ctx.frame(rd)[:-4], rd.device_id            # the tail (part of the MAC) missing


def b_oversized(ctx):
    rd = _mk(ctx, "n14")
    return ctx.frame(rd) + b"\x00" * (2 * 1024 * 1024), rd.device_id   # 2 MiB of trailing bytes


def b_unknown_version(ctx):
    rd = _mk(ctx, "n15")
    return ctx.frame(rd, version=2), rd.device_id       # valid MAC over a version-2 body


SCHR_CASES = [
    Case("N01", "replay of an accepted record", "nonce_reused", b_replay,
         ["step4_nonce", "step4_nonce_in_lock", "step4_consume", "step7_counter"],
         note="the nonce AND the counter each catch a replay; both disabled"),
    Case("N02", "forged MAC", "bad_mac", b_forged_mac, ["step3_mac"]),
    Case("N03", "payload modified, tag kept", "bad_mac", b_payload_modified, ["step3_mac"]),
    Case("N04", "recompute mismatch (valid MAC, digest does not match the data)",
         "feature_digest_mismatch", b_recompute_mismatch, ["step6_digest"]),
    Case("N05", "stale nonce (older than the TTL)", "nonce_expired", b_stale_nonce,
         ["step4_nonce", "step4_nonce_in_lock", "step4_consume"],
         note="checked twice (before and inside the per-device lock) and consumed once; "
              "all three disabled"),
    Case("N06", "reused nonce", "nonce_reused", b_reused_nonce,
         ["step4_nonce", "step4_nonce_in_lock", "step4_consume"]),
    Case("N07", "counter rollback", "counter_rollback", b_counter_rollback, ["step7_counter"]),
    Case("N08", "unknown device", "unknown_device", b_unknown_device,
         ["step2_enrolled", "step5_config", "step7_counter"], ["registry_default_key"],
         note="no key exists for it; the verifier is made to fall back to a default key, "
              "and the enrolment, configuration and counter layers are disabled too"),
    Case("N09", "another device's key", "bad_mac", b_another_devices_key, ["step3_mac"]),
    Case("N10", "revoked device", "unknown_device", b_revoked_device, [],
         ["registry_status"]),
    Case("N11", "unregistered config_digest", "config_unregistered", b_unregistered_config,
         ["step5_config"]),
    Case("N13", "truncated frame (cut off mid-header)", "truncated", b_truncated,
         ["parse_length", "parse_exact_size", "parse_min_frame"],
         note="a truncated frame cannot carry a valid MAC, so it can never be ACCEPTED; with the "
              "parser's bounds disabled it makes the parser itself blow up (an exception on "
              "attacker-controlled input) -- recorded as CRASH"),
    Case("N13b", "frame truncated by 4 bytes (tail of the MAC missing)", "length_mismatch",
         b_truncated_tail, ["parse_length", "parse_exact_size", "parse_min_frame"],
         note="with the length checks disabled the rejection moves to the MAC check (bad_mac): "
              "defence in depth, recorded as REJECTED_ELSEWHERE"),
    Case("N14", "oversized frame (2 MiB of trailing bytes)", "oversized", b_oversized,
         ["parse_max_frame", "parse_length", "parse_exact_size"],
         note="the size bound is what stops the verifier doing a CMAC over 2 MiB of attacker "
              "bytes: the real rejection costs microseconds, the mutant's costs the MAC "
              "computation (elapsed_ms recorded for both) before it, too, says bad_mac"),
    Case("N15", "unknown-version frame", "unknown_version", b_unknown_version,
         ["parse_version"]),
]


def run_schr_case(ctx, case: Case) -> dict:
    frame, device_id = case.build(ctx)
    before = ctx.state_snapshot(device_id)
    t0 = time.perf_counter_ns()
    real = ctx.svc.submit(frame)                       # unauthenticated channel
    real_ms = (time.perf_counter_ns() - t0) / 1e6
    after = ctx.state_snapshot(device_id)
    # the row this very call wrote: the newest in the audit log. (A frame that
    # fails to PARSE names no device, so its row carries no device_id.)
    latest = ctx.gw.r2store.audit_rows(None, limit=1)
    audit = latest[0]["reason"] if latest else None
    http = ctx.http_submit(frame)
    out = {"id": case.id, "title": case.title, "tier": "SW-MEASURED",
           "expected_reason": case.expect_reason, "note": case.note,
           "real": {"accepted": bool(real.accepted), "reason": real.reason,
                    "audit_log_reason": audit, "http": http, "elapsed_ms": round(real_ms, 3),
                    "state_unchanged": before == after}}
    ok_real = (not real.accepted) and real.reason == case.expect_reason \
        and audit == case.expect_reason and http == {"status": 400, "body": {"accepted": False}} \
        and before == after
    mv = mutant_verifier(ctx, case)
    t0 = time.perf_counter_ns()
    try:
        mres = classify(mv.verify(frame), case.expect_reason)
    except Exception as exc:                                       # noqa: BLE001
        # the control's whole point is to see what the disabled check lets
        # through; a crash is a recorded outcome, not a harness failure
        mres = classify(exc, case.expect_reason)
    mutant_ms = (time.perf_counter_ns() - t0) / 1e6
    out["mutation_control"] = {
        "disabled": {"schr.py": case.schr_points, "puf_registry.py": case.registry_points},
        "elapsed_ms": round(mutant_ms, 3),
        **mres,
        "check_is_load_bearing": not mres["same_reason"],
        "mutant_accepted": mres["accepted"]}
    out["pass"] = bool(ok_real and out["mutation_control"]["check_is_load_bearing"])
    return out


# --------------------------------------------------------------------------- #
# the PUF / login negatives (auth path)
# --------------------------------------------------------------------------- #
@dataclass
class AuthCase:
    id: str
    title: str
    make: Callable                     # (ctx, rd, nonce) -> tag bytes
    registry_points: list = field(default_factory=list)
    auth_points: list = field(default_factory=list)
    with_schr: bool = True
    expect: str = "rejected"           # rejected | software


def _tag_wrong(ctx, rd, nonce): return os.urandom(16)
def _tag_empty(ctx, rd, nonce): return b""
def _tag_nonce_only(ctx, rd, nonce): return hashlib.sha256(nonce).digest()[:16]
def _tag_good(ctx, rd, nonce): return rd.device.puf_proof(rd.cert_pem, nonce)


AUTH_CASES = [
    AuthCase("N12", "missing SCHR: a valid PUF proof alone is not hardware trust",
             _tag_good, auth_points=["auth_hardware_without_schr"], with_schr=False,
             expect="software"),
    AuthCase("N16", "wrong PUF response", _tag_wrong, ["registry_tag_compare"]),
    AuthCase("N17", "empty PUF response", _tag_empty,
             ["registry_tag_guard", "registry_tag_compare"]),
    AuthCase("N18", "nonce-only forgery (the pre-R2 attack: a function of the nonce alone)",
             _tag_nonce_only, ["registry_tag_compare"]),
]


def run_auth_case(ctx, case: AuthCase) -> dict:
    gw = ctx.gw
    rd = ctx.device(f"{ctx.tag}-{case.id.lower()}")
    if case.with_schr:
        assert ctx.svc.submit(ctx.frame(rd)).accepted
    auth = gw.auth

    def attempt(engine, registry):
        nonce = registry.challenge(rd.device_id, "auth")
        tag = case.make(ctx, rd, nonce)
        engine._reset_attempts(rd.device_id)
        return engine.authenticate_device(rd.device_id, rd.cert_pem, nonce, tag)

    real = attempt(auth, gw.puf)
    real_level = real.trust_level if real else None
    audit = [e for e in auth.get_audit_log(10) if e["device_id"] == rd.device_id][-1]["event"]
    ok_real = (real is None) if case.expect == "rejected" else (real_level == "software")
    # control: the same attempt against an engine from mutated source
    from core.zerotrust.auth_engine import AuthEngine
    reg = gw.puf
    if case.registry_points:
        reg = MU.load_mutant(MU.REGISTRY, case.registry_points, case.id + "r").PufRegistry(
            gw.keys.hsm, gw.r2store, gw.puf.nonces)
    eng_cls = MU.load_mutant(MU.AUTH, case.auth_points, case.id + "a").AuthEngine \
        if case.auth_points else AuthEngine
    mut_engine = eng_cls(puf_registry=reg, identity_manager=gw.identity,
                         trust_states=gw.trust, schr_service=gw.schr)
    try:
        mtok = attempt(mut_engine, reg)
        mlevel = mtok.trust_level if mtok else None
        if case.expect == "rejected":
            outcome = "ACCEPTED" if mtok else "REJECTED_SAME_REASON"
        else:
            outcome = "ACCEPTED_AS_HARDWARE" if mlevel == "hardware" else "REJECTED_SAME_REASON"
    except Exception as exc:                                       # noqa: BLE001
        outcome, mlevel = f"CRASH:{type(exc).__name__}", None
    load_bearing = outcome != "REJECTED_SAME_REASON"
    return {"id": case.id, "title": case.title, "tier": "SW-MEASURED",
            "expected": case.expect,
            "real": {"trust_level": real_level, "token": real is not None,
                     "auth_audit_event": audit},
            "mutation_control": {
                "disabled": {"puf_registry.py": case.registry_points,
                             "auth_engine.py": case.auth_points},
                "outcome": outcome, "trust_level": mlevel,
                "check_is_load_bearing": load_bearing,
                "mutant_accepted": outcome.startswith("ACCEPTED")},
            "pass": bool(ok_real and load_bearing)}


# --------------------------------------------------------------------------- #
# randomised single-field / bit-flip mutations of VALID records
# --------------------------------------------------------------------------- #
def _field_offsets(f: bytes) -> dict:
    id_len = f[3]
    o = 4 + id_len
    return {"counter": o, "nonce": o + 8, "config_digest": o + 24, "window_seq": o + 56,
            "n_vec": o + 64, "n_stat": o + 65, "stats": o + 66,
            "digest": o + 66 + 128, "enums": o + 66 + 128 + 32}


def fuzz(ctx, n_total: int = 1000, seed: int = 0xC0FFEE) -> dict:
    """``n_total`` mutated records. Half are single BIT-FLIPS of a valid frame
    (no re-sign); half are single-FIELD mutations that the device then re-signs
    with its OWN key, so the MAC is valid and only the later steps stand between
    the record and acceptance. Fields that a valid record may legitimately vary
    (window_seq, severity, detection_state, ...) are deliberately not mutated:
    changing them yields another VALID record, not an attack. Interleaved
    positive controls (unmutated records) must ALL be accepted, so a harness
    that rejects everything cannot pass."""
    rnd = random.Random(seed)
    rd = ctx.device(f"{ctx.tag}-fuzz")
    other = ctx.device(f"{ctx.tag}-fuzz-other")
    base_counter = 1000
    assert ctx.svc.submit(ctx.frame(rd, counter=base_counter)).accepted
    last = base_counter
    accepted_mutants, controls_ok, controls = [], 0, 0
    by_kind: dict[str, int] = {}
    reasons: dict[str, int] = {}
    snapshots_ok = True
    i = step = 0                                           # i = mutations made
    while i < n_total:
        step += 1
        if step % 51 == 0:                                 # positive control (extra, not counted)
            last += 1
            controls += 1
            r = ctx.svc.submit(ctx.frame(rd, counter=last))
            controls_ok += int(r.accepted)
            continue
        fresh = ctx.frame(rd, counter=last + 1)            # valid, live nonce, next counter
        snap = ctx.state_snapshot(rd.device_id)
        off = _field_offsets(fresh)
        if i % 2 == 0:
            kind = "bitflip"
            pos = rnd.randrange(len(fresh))
            m = bytearray(fresh); m[pos] ^= 1 << rnd.randrange(8)
            mutated = bytes(m)
        else:
            kind = rnd.choice(["nonce", "config_digest", "feature_digest", "counter_low",
                               "counter_equal", "stats", "version", "foreign_id",
                               "n_vec", "enum_oob", "window_seq_huge", "length"])
            body = bytearray(fresh[:-16])
            if kind == "nonce":
                body[off["nonce"]:off["nonce"] + 16] = os.urandom(16)
            elif kind == "config_digest":
                body[off["config_digest"]:off["config_digest"] + 32] = os.urandom(32)
            elif kind == "feature_digest":
                body[off["digest"]:off["digest"] + 32] = os.urandom(32)
            elif kind == "counter_low":
                body[off["counter"]:off["counter"] + 8] = struct.pack(">Q", rnd.randrange(0, last))
            elif kind == "counter_equal":
                body[off["counter"]:off["counter"] + 8] = struct.pack(">Q", last)
            elif kind == "stats":
                j = off["stats"] + rnd.randrange(128)
                body[j] ^= 1 << rnd.randrange(8)           # digest left stale
            elif kind == "version":
                body[2] = rnd.choice([0, 2, 3, 255])
            elif kind == "foreign_id":
                fid = other.device_id.encode()      # names another device, signed by THIS one
                body = bytearray(struct.pack(">HBB", 0, fresh[2], len(fid))) + fid \
                    + bytearray(fresh[4 + fresh[3]:-16])
                body[0:2] = struct.pack(">H", len(body) + 16)
            elif kind == "n_vec":
                body[off["n_vec"]] = rnd.choice([0, 1, 3, 5, 255])
            elif kind == "enum_oob":
                body[off["enums"] + rnd.randrange(4)] = rnd.choice([4, 9, 200, 255])
            elif kind == "window_seq_huge":
                body[off["window_seq"]:off["window_seq"] + 8] = struct.pack(">Q", 2 ** 63 + 5)
            elif kind == "length":
                body[0:2] = struct.pack(">H", rnd.choice([0, 100, 283, 285, 600]))
            mutated = rd.device.sign_body(bytes(body))
        by_kind[kind] = by_kind.get(kind, 0) + 1
        i += 1
        res = ctx.svc.submit(mutated)
        reasons[res.reason] = reasons.get(res.reason, 0) + 1
        if res.accepted:
            accepted_mutants.append({"i": i, "kind": kind})
            last = max(last, res.record.counter)
        else:
            snapshots_ok &= (ctx.state_snapshot(rd.device_id) == snap)
    return {"n_mutations": i, "accepted": len(accepted_mutants),
            "accepted_detail": accepted_mutants[:10],
            "by_kind": by_kind, "rejection_reasons": reasons,
            "positive_controls": {"n": controls, "accepted": controls_ok},
            "state_unchanged_after_every_rejection": bool(snapshots_ok),
            "seed": seed}
