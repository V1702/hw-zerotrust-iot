"""SCHR wire format version 3 (amendment A-R3-2): the on-chip record, per-op values ENCRYPTED.

Spec: ``docs/schr.md`` section "Version 3 (A-R3-2)"; numbers in ``config/schr_v3.yaml``.
Only the CODEC and the cipher arithmetic live here. Verification is the one frozen path in
:mod:`core.zerotrust.schr` (it dispatches here on the first byte) in the order
parse -> device/key -> CMAC over the ciphertext -> nonce -> config digest -> DECRYPT ->
feature-digest recompute -> counter CAS. Nothing is decrypted before the MAC verifies.

v3 vs v2:

* version byte 3; the same header (version, length, device_id, counter, nonce, config
  digest, window_seq, M, K) in clear -- the verifier needs it before decrypting -- and the
  same trailer (controller_state, tamper_status, failed_unlock_count) in clear;
* the 114-byte block ``features || feature_digest || detection_state || severity`` is
  AES-256-CTR encrypted under ``K_schr_v3_enc`` (HKDF info ``ztiot/schr-v3-enc``);
* the CMAC is over the WHOLE frame including the ciphertext, under ``K_schr_v3_mac``
  (``ztiot/schr-v3-mac``): encrypt-then-MAC, two keys, never one key for both;
* counter block ``J_i = nonce[0:11] || u32be(counter mod 2^32) || u8(i)``.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

import yaml
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from core.zerotrust import key_hierarchy as kh
from core.zerotrust import schr_v2

SCHEMA_V3_PATH = Path(__file__).resolve().parents[2] / "config" / "schr_v3.yaml"

VERSION = 3
NONCE_IV_BYTES = 11
CTR_BLOCKS = 8
ENC_BYTES = 4 * 5 * 4 + 32 + 2                         # features + fdig + det + sev = 114


@dataclass(frozen=True)
class SchrV3Config:
    version: int
    max_frame: int
    min_frame: int
    m_vectors: int
    k_bins: int
    enc_bytes: int
    ctr_blocks: int
    labels: dict
    pin_emulated: frozenset
    pin_hardware: frozenset
    v2: schr_v2.SchrV2Config

    @property
    def features_bytes(self) -> int:
        return self.m_vectors * self.k_bins * 4


def load_config_v3(path: str | Path | None = None) -> SchrV3Config:
    d = yaml.safe_load(Path(path or SCHEMA_V3_PATH).read_text(encoding="utf-8"))
    w, f, k, p = d["wire"], d["features"], d["keys"], d["pinning"]
    v2 = schr_v2.load_config_v2()
    cfg = SchrV3Config(
        version=int(w["version"]), max_frame=int(w["max_frame_bytes"]),
        min_frame=int(w["min_frame_bytes"]), m_vectors=int(f["m_vectors"]),
        k_bins=int(f["k_bins"]), enc_bytes=int(w["enc_bytes"]), ctr_blocks=int(w["ctr_blocks"]),
        labels={n: v.encode("ascii") for n, v in k["labels"].items()},
        pin_emulated=frozenset(int(v) for v in p["emulated"]),
        pin_hardware=frozenset(int(v) for v in p["hardware"]), v2=v2)
    if (cfg.version != VERSION or cfg.enc_bytes != ENC_BYTES or cfg.ctr_blocks != CTR_BLOCKS
            or (cfg.m_vectors, cfg.k_bins) != (v2.m_vectors, v2.k_bins)
            or f["domain_fdig"].encode() != v2.domain_fdig):
        raise ValueError("schr_v3.yaml disagrees with the v3 definition in code")
    if cfg.labels["schr_v3_enc"] == cfg.labels["schr_v3_mac"]:
        raise ValueError("v3 encryption and MAC keys must come from different HKDF labels")
    return cfg


# --------------------------------------------------------------------------- #
# keys and the cipher
# --------------------------------------------------------------------------- #
def r3_key(cfg: SchrV3Config, ikm: bytes, label: str, device_id: str) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=cfg.v2.kdf_salt,
                info=cfg.labels[label] + b"/" + device_id.encode("ascii")).derive(ikm)


def counter_blocks(nonce: bytes, counter: int, n: int = CTR_BLOCKS) -> bytes:
    """``J_i = nonce[0:11] || u32be(counter mod 2^32) || u8(i)`` for i = 0..n-1."""
    if len(nonce) != kh.NONCE_LEN:
        raise ValueError("nonce is 16 bytes")
    return b"".join(nonce[:NONCE_IV_BYTES] + struct.pack(">IB", counter & 0xFFFFFFFF, i)
                    for i in range(n))


def aes_ecb(key: bytes, blocks: bytes) -> bytes:
    """The keystream function of the SOFTWARE reference (the verifier uses its HSM's)."""
    e = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return e.update(blocks) + e.finalize()


def xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


def plaintext(cfg: SchrV3Config, vectors, *, detection_state: int, severity: int,
              feature_digest_override: bytes | None = None) -> bytes:
    fraw = schr_v2.features_bytes(vectors)
    fd = feature_digest_override if feature_digest_override is not None \
        else schr_v2.feature_digest_v2(cfg.v2, fraw)
    return fraw + fd + bytes([detection_state, severity])


def split_plaintext(cfg: SchrV3Config, pt: bytes) -> tuple[bytes, bytes, int, int]:
    fb = cfg.features_bytes
    return pt[:fb], pt[fb:fb + 32], pt[fb + 32], pt[fb + 33]


# --------------------------------------------------------------------------- #
# codec
# --------------------------------------------------------------------------- #
_ID_RE = re.compile(r"[A-Za-z0-9._-]+")


def frame_len(id_len: int) -> int:
    return 4 + id_len + 8 + 16 + 32 + 8 + 2 + ENC_BYTES + 4 + kh.TAG_LEN


def encode_body_v3(cfg: SchrV3Config, *, device_id: str, counter: int, nonce: bytes,
                   config_digest: bytes, window_seq: int, ciphertext: bytes,
                   controller_state: int = 0, tamper_status: int = 0,
                   failed_unlock_count: int = 0, version: int | None = None,
                   n_vec: int | None = None, n_bin: int | None = None,
                   length_override: int | None = None) -> bytes:
    """The v3 frame WITHOUT its MAC, around an ALREADY-ENCRYPTED block (overrides exist for
    the negatives)."""
    raw_id = device_id.encode("ascii")
    total = frame_len(len(raw_id))
    body = struct.pack(">BHB", cfg.version if version is None else version,
                       total if length_override is None else length_override, len(raw_id))
    body += raw_id + struct.pack(">Q", counter) + nonce + config_digest
    body += struct.pack(">QBB", window_seq, cfg.m_vectors if n_vec is None else n_vec,
                        cfg.k_bins if n_bin is None else n_bin)
    body += ciphertext
    body += struct.pack(">BBH", controller_state, tamper_status, failed_unlock_count)
    return body


def parse_v3(v1cfg, cfg: SchrV3Config, frame: bytes):
    """Step 1 for a v3 frame. Bounds only; touches no key and decrypts nothing.

    Returns a :class:`core.zerotrust.schr.SchrRecord` with ``version == 3`` whose
    ``ciphertext`` holds the encrypted block; ``stats_raw``, ``feature_digest``,
    ``detection_state`` and ``severity`` are filled only by the verifier, after the MAC."""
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
    if n != frame_len(id_len):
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
    ct = bytes(frame[off:off + ENC_BYTES]); off += ENC_BYTES
    ctl, tmp, unlock = struct.unpack_from(">BBH", frame, off); off += 4
    if ctl not in v1cfg.controller_states or tmp not in v1cfg.tamper_states:
        raise SchrParseError("bad_enum")
    mac = bytes(frame[off:off + kh.TAG_LEN])
    return SchrRecord(device_id, counter, nonce, config_digest, window_seq, b"", b"",
                      0, 0, ctl, tmp, unlock, mac, bytes(frame[:n - kh.TAG_LEN]),
                      version=VERSION, ciphertext=ct)
