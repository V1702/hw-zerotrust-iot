"""SCHR wire format version 2 (amendment A-R3-1): the on-chip record.

Spec: ``docs/schr.md`` section "Version 2 (A-R3-1)"; numbers in ``config/schr_v2.yaml``.
Only the CODEC and the feature definition live here. Verification (device/key, MAC,
nonce, config digest, feature-digest recompute, counter CAS) is the one frozen path in
:mod:`core.zerotrust.schr`; it dispatches here on the first byte.

v2 vs v1, and nothing else:

* the version is the FIRST byte (v1 starts with its u16 length, at most 284 bytes, so a
  v1 frame never starts with 0x02) and the first MAC'd byte; the MAC has no domain
  prefix -- the version byte plus the distinct key (HKDF info ``ztiot/schr-v2``) are
  the separation;
* ``features`` are M x K signed int32 square-wave spectral bins over the 14 per-round
  sensor snapshots of an AES-256 op (no float anywhere);
* ``feature_digest = SHA-256("ZTIOT-FDIG-v2" || features bytes)``.
"""
from __future__ import annotations

import hashlib
import re
import struct
from dataclasses import dataclass
from pathlib import Path

import yaml
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from core.zerotrust import key_hierarchy as kh

SCHEMA_V2_PATH = Path(__file__).resolve().parents[2] / "config" / "schr_v2.yaml"

VERSION = 2
ROUNDS = 14
HALF_PERIODS = (1, 2, 4, 7)
INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1


@dataclass(frozen=True)
class SchrV2Config:
    version: int
    max_frame: int
    min_frame: int
    m_vectors: int
    k_bins: int
    domain_fdig: bytes
    kdf_salt: bytes
    labels: dict
    pin_emulated: frozenset
    pin_hardware: frozenset

    @property
    def features_bytes(self) -> int:
        return self.m_vectors * self.k_bins * 4


def load_config_v2(path: str | Path | None = None) -> SchrV2Config:
    d = yaml.safe_load(Path(path or SCHEMA_V2_PATH).read_text(encoding="utf-8"))
    w, f, k, p = d["wire"], d["features"], d["keys"], d["pinning"]
    if int(f["rounds"]) != ROUNDS or int(f["k_bins"]) != 1 + len(HALF_PERIODS):
        raise ValueError("schr_v2.yaml disagrees with the feature definition in code")
    return SchrV2Config(
        version=int(w["version"]), max_frame=int(w["max_frame_bytes"]),
        min_frame=int(w["min_frame_bytes"]), m_vectors=int(f["m_vectors"]),
        k_bins=int(f["k_bins"]), domain_fdig=f["domain_fdig"].encode("ascii"),
        kdf_salt=k["salt"].encode("ascii"),
        labels={n: v.encode("ascii") for n, v in k["labels"].items()},
        pin_emulated=frozenset(int(v) for v in p["emulated"]),
        pin_hardware=frozenset(int(v) for v in p["hardware"]))


# --------------------------------------------------------------------------- #
# features (the bit-exact software reference of the on-chip extractor)
# --------------------------------------------------------------------------- #
def square_wave(h: int, r: int) -> int:
    return 1 if (r // h) % 2 == 0 else -1


def round_features(x) -> list[int]:
    """The K=5 bins of one op from its 14 per-round snapshots. Add/subtract only."""
    x = [int(v) for v in x]
    if len(x) != ROUNDS:
        raise ValueError(f"need {ROUNDS} per-round snapshots, got {len(x)}")
    out = [sum(x)]
    for h in HALF_PERIODS:
        out.append(sum(v if square_wave(h, r) > 0 else -v for r, v in enumerate(x)))
    for v in out:
        if not INT32_MIN <= v <= INT32_MAX:
            raise ValueError("feature bin out of int32 range")
    return out


def features_bytes(vectors) -> bytes:
    """M x K int32 big-endian, oldest vector first."""
    return b"".join(struct.pack(">i", int(v)) for vec in vectors for v in vec)


def feature_digest_v2(cfg: SchrV2Config, raw: bytes) -> bytes:
    return hashlib.sha256(cfg.domain_fdig + raw).digest()


# --------------------------------------------------------------------------- #
# keys
# --------------------------------------------------------------------------- #
def r3_key(cfg: SchrV2Config, ikm: bytes, label: str, device_id: str) -> bytes:
    """``HKDF-SHA256(salt, IKM = puf_response || second_secret, info = label/device_id)``."""
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=cfg.kdf_salt,
                info=cfg.labels[label] + b"/" + device_id.encode("ascii")).derive(ikm)


# --------------------------------------------------------------------------- #
# codec
# --------------------------------------------------------------------------- #
_ID_RE = re.compile(r"[A-Za-z0-9._-]+")


def encode_body_v2(cfg: SchrV2Config, *, device_id: str, counter: int, nonce: bytes,
                   config_digest: bytes, window_seq: int, vectors,
                   detection_state: int = 0, severity: int = 0, controller_state: int = 0,
                   tamper_status: int = 0, failed_unlock_count: int = 0,
                   version: int | None = None, feature_digest_override: bytes | None = None,
                   n_vec: int | None = None, n_bin: int | None = None,
                   length_override: int | None = None) -> bytes:
    """The v2 frame WITHOUT its MAC (overrides exist for the negatives)."""
    raw_id = device_id.encode("ascii")
    fraw = features_bytes(vectors)
    fd = feature_digest_override if feature_digest_override is not None \
        else feature_digest_v2(cfg, fraw)
    total = 1 + 2 + 1 + len(raw_id) + 8 + 16 + 32 + 8 + 1 + 1 + len(fraw) + 32 + 6 + kh.TAG_LEN
    body = struct.pack(">BHB", cfg.version if version is None else version,
                       total if length_override is None else length_override, len(raw_id))
    body += raw_id + struct.pack(">Q", counter) + nonce + config_digest
    body += struct.pack(">QBB", window_seq, cfg.m_vectors if n_vec is None else n_vec,
                        cfg.k_bins if n_bin is None else n_bin)
    body += fraw + fd
    body += struct.pack(">BBBBH", detection_state, severity, controller_state,
                        tamper_status, failed_unlock_count)
    return body


def parse_v2(v1cfg, cfg: SchrV2Config, frame: bytes):
    """Step 1 for a v2 frame. Same bounds discipline as v1; touches no key.

    Returns a :class:`core.zerotrust.schr.SchrRecord` with ``version == 2``; its
    ``stats_raw`` holds the int32 feature bytes."""
    from core.zerotrust.schr import SchrParseError, SchrRecord
    n = len(frame)
    if n > cfg.max_frame:
        raise SchrParseError("oversized")
    if n < cfg.min_frame:
        raise SchrParseError("truncated")
    version, length, id_len = struct.unpack_from(">BHB", frame, 0)
    if version != cfg.version:
        raise SchrParseError("unknown_version")
    if length != n:
        raise SchrParseError("length_mismatch")
    if not v1cfg.id_min <= id_len <= v1cfg.id_max:
        raise SchrParseError("bad_id_length")
    expect = 4 + id_len + 8 + 16 + 32 + 8 + 2 + cfg.features_bytes + 32 + 6 + kh.TAG_LEN
    if n != expect:
        raise SchrParseError("length_mismatch")
    off = 4
    try:
        device_id = bytes(frame[off:off + id_len]).decode("ascii")
    except UnicodeDecodeError as exc:
        raise SchrParseError("bad_id_charset") from exc
    if not _ID_RE.fullmatch(device_id):
        raise SchrParseError("bad_id_charset")
    off += id_len
    (counter,) = struct.unpack_from(">Q", frame, off); off += 8
    if counter > v1cfg.counter_max:
        raise SchrParseError("counter_out_of_range")
    nonce = bytes(frame[off:off + 16]); off += 16
    config_digest = bytes(frame[off:off + 32]); off += 32
    window_seq, n_vec, n_bin = struct.unpack_from(">QBB", frame, off); off += 10
    if window_seq > v1cfg.counter_max:
        raise SchrParseError("window_seq_out_of_range")
    if n_vec != cfg.m_vectors or n_bin != cfg.k_bins:
        raise SchrParseError("bad_stats_shape")
    fraw = bytes(frame[off:off + cfg.features_bytes]); off += cfg.features_bytes
    fdig = bytes(frame[off:off + 32]); off += 32
    det, sev, ctl, tmp, unlock = struct.unpack_from(">BBBBH", frame, off); off += 6
    if (det not in v1cfg.detection_states or sev not in v1cfg.severities
            or ctl not in v1cfg.controller_states or tmp not in v1cfg.tamper_states):
        raise SchrParseError("bad_enum")
    mac = bytes(frame[off:off + kh.TAG_LEN])
    return SchrRecord(device_id, counter, nonce, config_digest, window_seq, fraw, fdig,
                      det, sev, ctl, tmp, unlock, mac, bytes(frame[:n - kh.TAG_LEN]),
                      version=VERSION)


def decode_features(cfg: SchrV2Config, raw: bytes) -> list[list[int]]:
    vals = [v for (v,) in struct.iter_unpack(">i", raw)]
    return [vals[i * cfg.k_bins:(i + 1) * cfg.k_bins] for i in range(cfg.m_vectors)]
