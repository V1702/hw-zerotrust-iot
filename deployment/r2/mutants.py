"""Mutation controls for the R2 negatives: prove each check is what rejects.

A negative test that passes proves nothing if the thing it feeds in would have
been rejected anyway by something else. The control: take the production source
of the module that owns the check, DISABLE exactly that check in an in-memory
COPY, load the copy as a separate module over the SAME HSM, PostgreSQL and nonce
store, feed it the same input -- and show the input is no longer rejected for the
expected reason (it is ACCEPTED, or it crashes the verifier, or it falls through
to a LATER, different check; each is recorded as such).

Nothing here writes to the repository or to any production module: the source
text is read, edited as a string, ``compile``d and ``exec``d into a throwaway
module object. The harness records the SHA-256 of every mutated source file
before and after the whole run, which is the "then reverted" -- it was never
changed.

Every edit must match the source EXACTLY ONCE; a mutation point that moved makes
the control raise :class:`MutationPointMoved`, loudly, instead of silently
turning into a no-op (a no-op mutant would "prove" nothing and look like a pass).
"""
from __future__ import annotations

import hashlib
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

SCHR = "core/zerotrust/schr.py"
SCHR_V2 = "core/zerotrust/schr_v2.py"
SCHR_V3 = "core/zerotrust/schr_v3.py"
REGISTRY = "core/zerotrust/puf_registry.py"
AUTH = "core/zerotrust/auth_engine.py"

#: id -> (file, exact old text, replacement)
POINTS: dict[str, tuple[str, str, str]] = {
    # ---- schr.py, parse (step 1)
    "parse_max_frame": (SCHR, "    if n > cfg.max_frame:", "    if False:"),
    "parse_min_frame": (SCHR, "    if n < cfg.min_frame:", "    if False:"),
    "parse_length": (SCHR, "    if length != n:", "    if False:"),
    "parse_version": (SCHR, "    if version != cfg.version:", "    if False:"),
    "parse_exact_size": (SCHR, "    if n != expect:", "    if False:"),
    # ---- schr.py, verifier (steps 2-7)
    "step2_enrolled": (SCHR, "            if not self._reg.is_enrolled(dev):", "            if False:"),
    "step3_mac": (SCHR, "        if not hmac.compare_digest(expected, rec.mac):", "        if False:"),
    "step4_nonce": (
        SCHR,
        '        if status != "ok":' + chr(10)
        + '            return SchrResult(False, _NONCE_REASON.get(status, "nonce_unknown"), dev, rec)',
        '        if False:' + chr(10)
        + '            return SchrResult(False, _NONCE_REASON.get(status, "nonce_unknown"), dev, rec)'),
    "step4_nonce_in_lock": (
        SCHR, '            if status != "ok":                     # lost a race, or expired while we waited',
        "            if False:"),
    "step4_consume": (
        SCHR, '            if not self._reg.nonces.consume(dev, purpose, rec.nonce):',
        "            if False:"),
    "step5_config": (
        SCHR, "            if not self._store.config_registered(dev, rec.config_digest.hex()):",
        "            if False:"),
    "step6_digest": (       # moved by A-R3-1: the recompute is version-specific, the guard is one
        SCHR, "        if not hmac.compare_digest(recomputed, rec.feature_digest):",
        "        if False:"),
    # ---- A-R3-1 (R3): SCHR v2 dispatch, version pinning, the v2 codec
    "step2_version_pin": (
        SCHR, "            if rec.version not in self._reg.schr_versions(dev):",
        "            if False:"),
    "step2_pin_not_enrolled": (
        SCHR, '''        except NotEnrolled:                               # revoked/destroyed between the calls
            return SchrResult(False, "unknown_device", dev, rec)
''', ""),
    "v2_dispatch": (
        SCHR, "            elif frame[:1] == bytes([self.cfg_v2.version]):", "            elif False:"),
    "v2_parse_max_frame": (SCHR_V2, "    if n > cfg.max_frame:", "    if False:"),
    "v2_parse_min_frame": (SCHR_V2, "    if n < cfg.min_frame:", "    if False:"),
    "v2_parse_version": (SCHR_V2, "    if version != cfg.version:", "    if False:"),
    "v2_parse_length": (SCHR_V2, "    if length != n:", "    if False:"),
    "v2_parse_exact_size": (SCHR_V2, "    if n != expect:", "    if False:"),
    # ---- A-R3-2 (R3): SCHR v3 dispatch, the v3 codec, decrypt-after-MAC, key separation
    "v3_dispatch": (
        SCHR, "            if frame[:1] == bytes([self.cfg_v3.version]):", "            if False:"),
    "v3_parse_max_frame": (SCHR_V3, "    if n > cfg.max_frame:", "    if False:"),
    "v3_parse_min_frame": (SCHR_V3, "    if n < cfg.min_frame:", "    if False:"),
    "v3_parse_version": (SCHR_V3, "    if version != cfg.version:", "    if False:"),
    "v3_parse_length": (SCHR_V3, "    if length != n:", "    if False:"),
    "v3_parse_exact_size": (SCHR_V3, "    if n != frame_len(id_len):", "    if False:"),
    "v3_enum_after_decrypt": (
        SCHR, "            if det not in cfg.detection_states or sev not in cfg.severities:",
        "            if False:"),
    "v3_mac_with_enc_key": (            # the verifier MACs with the decryption key
        SCHR, '                expected = self._reg.mac(dev, "schr_v3_mac", rec.signed_body)',
        '                expected = self._reg.mac(dev, "schr_v3_enc", rec.signed_body)'),
    "registry_ctr_kind": (REGISTRY, "        if kind not in CTR_KINDS:", "        if False:"),
    "step7_counter": (SCHR, "                if not won:", "                if False:"),
    # ---- schr.py, staleness tiering (R2 follow-up 4)
    "sweep_fresh_quarantines": (          # ONE missed T_fresh quarantines instead of degrading
        SCHR, '                self._degrade(dev, f"no valid SCHR for {age:.1f}s (> T_fresh "',
        '                self._quarantine(dev, f"no valid SCHR for {age:.1f}s (> T_fresh "'),
    "sweep_stale_only_degrades": (        # silence past T_stale never quarantines
        SCHR, '                self._quarantine(dev, f"no valid SCHR for {age:.1f}s (> T_stale "',
        '                self._degrade(dev, f"no valid SCHR for {age:.1f}s (> T_stale "'),
    # ---- puf_registry.py
    "registry_status": (
        REGISTRY, '        if row is not None and row["status"] == "active":',
        "        if row is not None:"),
    "registry_tag_guard": (
        REGISTRY, "        if not tag or len(tag) != kh.TAG_LEN or len(nonce) != kh.NONCE_LEN:",
        "        if False:"),
    "registry_tag_compare": (
        REGISTRY, "        if not hmac.compare_digest(expected, tag):", "        if False:"),
    "registry_default_key": (
        REGISTRY,
        '        row = self._enrolment(device_id)\n        if row is None:\n'
        '            raise NotEnrolled(device_id)\n        label = row["key_labels"].get(kind)',
        '        row = self._enrolment(device_id) or self._enrolment("r2-default-key")\n'
        '        if row is None:\n            raise NotEnrolled(device_id)\n'
        '        label = row["key_labels"].get(kind)'),
    # ---- auth_engine.py
    "auth_hardware_without_schr": (
        AUTH, '        trust_level = "hardware" if schr is not None else "software"',
        '        trust_level = "hardware"'),
}


class MutationPointMoved(RuntimeError):
    pass


def source_sha256(rel: str) -> str:
    return hashlib.sha256((REPO / rel).read_bytes()).hexdigest()


def load_mutant(rel: str, point_ids: list[str], tag: str) -> types.ModuleType:
    """A throwaway copy of ``rel`` with the named points disabled."""
    src = (REPO / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
    for pid in point_ids:
        file, old, new = POINTS[pid]
        if file != rel:
            raise ValueError(f"{pid} belongs to {file}, not {rel}")
        if src.count(old) != 1:
            raise MutationPointMoved(f"{pid}: {src.count(old)} matches in {rel}, need 1")
        src = src.replace(old, new)
    pkg = rel.rsplit("/", 1)[0].replace("/", ".")
    name = f"{pkg}._mutant_{tag}"
    mod = types.ModuleType(name)
    mod.__file__ = f"<mutant {tag} of {rel}>"
    mod.__package__ = pkg
    sys.modules[name] = mod                     # dataclasses look the module up
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    return mod
