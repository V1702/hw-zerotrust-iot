#!/usr/bin/env python3
"""raw_ingest.py — the real-silicon RAW→features entry point (Workstream C1).

`FRONTEND_DEPLOYMENT_PLAN.md` §4.1. This is the ONLY new call-graph edge from
production code (`core/ai_defense/`) into `vlsi/sca/raw_frontend.py`, and it sits
strictly between "raw trace acquisition" and `batch_power_features` — exactly
where `hw_sim/hil_runner.py` and `models/robustness/evaluate_ood.Predictor`
already call `batch_power_features` directly.

WHY IT CANNOT LIVE ANY DEEPER
-----------------------------
By the time a caller reaches `InferenceEngine.predict()`, the raw amplitude
information (real RO counts ~2859 vs the synthetic ~1.6 the detector was
conditioned on) is already baked into 88 scalar features and cannot be un-mixed.
So the affine map has to run on the raw trace, BEFORE feature extraction.
`InferenceEngine`, `AttackClassifier` and `batch_power_features` are therefore
untouched by this module and stay 100% unaware that a front-end exists.

THE HAZARD, AND WHY THE DEFAULT IS None (plan §3, Scheme A)
-----------------------------------------------------------
Applying the map to already-normalised synthetic data is catastrophic:
`(1.6 − 2859.0)·0.118844 + 1.6004 ≈ −338.3`. Every synthetic gate would regress.
So the decision is EXPLICIT and structural, never inferred from the data:

  * `frontend=None` (the default) is a literal identity pass-through — byte-equal
    to calling `batch_power_features(raw, fv)` yourself (gate FD-6). Every
    existing synthetic call site is untouched unless it is deliberately edited.
  * A non-None `frontend` is only ever supplied by a caller that KNOWS it is on
    real silicon. On/off is a property of which code path you took, which is
    auditable in review; it is never a runtime guess about the numbers.

Auto-detection by scale, ambient calibration-file presence, and in-band sentinels
were all considered and REJECTED (plan §3.2 schemes B/C/D) — do not reintroduce.

RELATIONSHIP TO `core/sidechannel/feature_extractor.py` (Workstream B5)
-----------------------------------------------------------------------
B5 wired the same `AffineFrontEnd` into `FeatureExtractor.extract()` for the
SINGLE-TRACE gateway path (`MonitoringPipeline.process_trace`), resolved from the
`ZT_RAW_FRONTEND` env var. This module is the BATCH path used by harnesses and
HIL demos that call `batch_power_features` on `(B, n)` arrays. Same transform,
same pre-feature ordering, same calibration file — two call sites because the
repo genuinely has two shapes of ingestion. What is deliberately NOT shared is
the resolution policy: `FeatureExtractor` may read the env var because it is
constructed by the gateway; `features_from_raw` never touches `os.environ`, so no
offline harness can be silently switched on by ambient state (plan §4.2).

EVALUATE-ONLY with respect to the models: nothing here loads, writes or touches a
model artefact.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from loguru import logger

__all__ = ["features_from_raw", "load_calibration"]


def _resolve_feature_version(feature_version: int | None) -> int:
    """Never hardcode the feature width (Workstream §1 invariant 11).

    ``None`` resolves from ``core.model_registry.active_feature_version()``, the
    single switch that already decides 80-dim (v1) vs 88-dim (v4/v5/v6) for the
    live stack, so this module cannot drift out of sync with the served model.
    """
    if feature_version is None:
        from core.model_registry import active_feature_version
        return active_feature_version()
    return int(feature_version)


def load_calibration(path: str | Path, expected_board_serial: str | None = None):
    """Load a checked-in calibration JSON -> ``(AffineFrontEnd, info)``.

    FAIL LOUD (plan §3.3/§4.3). A missing file raises ``FileNotFoundError``; a
    malformed one raises ``KeyError``/``ValueError``/``JSONDecodeError``. There is
    deliberately no try/except that downgrades to a no-op: a silent fallback is
    operationally indistinguishable from a correctly-configured "off" device and
    would reproduce the measured benign FP = 1.0 with zero signal.

    ``expected_board_serial`` mismatch is WARN-tier, not fatal (plan §4.5): some
    fleets deliberately share one calibration across identical boards from the
    same lot. It is logged at ERROR and surfaced as ``info["board_serial_match"]``
    — never swallowed, never raised.
    """
    from vlsi.sca.raw_frontend import AffineFrontEnd

    p = Path(path)
    fe = AffineFrontEnd.from_calibration_file(p)   # raises on missing/malformed
    d = json.loads(p.read_text(encoding="utf-8"))
    serial = d.get("board_serial")

    match: bool | None = None
    if expected_board_serial is not None:
        match = (serial == expected_board_serial)
        if not match:
            # ERROR, once per load — a wrong-board calibration does NOT raise
            # (it produces plausible numbers), so this log is the only signal
            # before CALIB_DRIFT starts firing per-window.
            logger.error(
                f"BOARD_SERIAL_MISMATCH: calibration {p.name} was measured on "
                f"{serial!r} but the caller expects {expected_board_serial!r}; "
                "the transform will still be applied — verify this is intended")
    return fe, {"calibration_path": str(p), "board_serial": serial,
                "board_serial_match": match}


def features_from_raw(raw: np.ndarray,
                      feature_version: int | None = None,
                      frontend=None,
                      expected_board_serial: str | None = None,
                      despeckle=None,
                      ) -> tuple[np.ndarray, dict]:
    """``raw`` (B, n) or (n,) RO-count / power-proxy samples -> (B, feature_dim).

    Parameters
    ----------
    raw
        Native-length raw samples. A 1-D trace is treated as a batch of one.
    feature_version
        ``None`` (default) resolves from the live model switch; pass an int only
        to pin a harness to a specific contract.
    frontend
        ``None`` (default) -> NO-OP: the result is byte-identical to
        ``batch_power_features(raw, feature_version)`` (gate FD-6).
        An ``AffineFrontEnd``, or a path to a calibration JSON, selects the
        real-silicon deployment path.
    expected_board_serial
        Only meaningful when ``frontend`` is a path — see ``load_calibration``.
    despeckle
        ``None`` (default) resolves from ``ZT_DESPECKLE``, which is UNSET by
        default, so the identity guarantee above is unchanged. ``False`` opts
        out explicitly; a ``Despeckler`` is used as given. Applied at NATIVE
        length, before the front-end, for the reason given in
        ``core/sidechannel/despeckle.py``.

    Returns
    -------
    ``(features, meta)`` where meta always carries ``frontend_active`` and, on the
    real-silicon path, ``calib_drift_flags`` / ``calib_drift_rate`` /
    ``frontend_meta`` / ``board_serial_match``.

    Ordering on the real-silicon path is the one the offline bridge validated
    (``v5rs_raw_eval.frontend_cohorts``): transform at NATIVE length first, then
    resample to ``TRACE_LEN``, then extract. Affine and linear interpolation
    commute, so this changes no numbers — but it does mean the drift check sees
    the sensor's own samples rather than interpolated ones.
    """
    from models.training_data.generate_dataset import batch_power_features

    fv = _resolve_feature_version(feature_version)
    x = np.asarray(raw)
    if x.ndim == 1:
        x = x[None, :]

    meta: dict = {"frontend_active": frontend is not None, "feature_version": fv,
                  "n_windows": int(x.shape[0]), "native_length": int(x.shape[1])}

    from core.sidechannel.despeckle import default_despeckle
    ds = default_despeckle() if despeckle is None else (despeckle or None)
    meta["despeckle_active"] = ds is not None
    meta["despeckle_repaired_fraction"] = 0.0
    if ds is not None:
        repaired = np.asarray(ds.apply(x), dtype=np.float64)
        meta["despeckle_repaired_fraction"] = float(np.mean(repaired != np.asarray(x, dtype=np.float64)))
        meta["despeckle_meta"] = ds.meta()
        x = repaired

    if frontend is None:
        # Identity path. Nothing between the caller and the unchanged extractor.
        return batch_power_features(x, fv), meta

    from models.robustness.real_trace_ood import TRACE_LEN, resample_to

    fe = frontend
    if isinstance(fe, (str, Path)):
        fe, info = load_calibration(fe, expected_board_serial)
        meta.update(info)
    else:
        meta["board_serial_match"] = None

    flags = np.asarray(fe.drift_flags(x), dtype=bool)
    meta["calib_drift_flags"] = flags
    meta["calib_drift_rate"] = float(flags.mean()) if flags.size else 0.0
    meta["frontend_meta"] = fe.meta()
    if flags.any():
        # Advisory only — the flag NEVER alters the transform (non-adaptive by
        # design). Logged once per call, not per window (plan §4.4).
        logger.warning(
            f"CALIB_DRIFT: {int(flags.sum())}/{flags.size} windows exceed "
            f"{fe.drift_k}*sd_eff from mu_dev={fe.mu_dev:.4f} "
            f"(board={meta.get('board_serial', '?')}); recalibration recommended")

    normalized = resample_to(fe.transform(x), TRACE_LEN)
    return batch_power_features(normalized, fv), meta
