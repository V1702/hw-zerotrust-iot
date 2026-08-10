"""Single switch point for which detector the live stack serves (Workstream B3).

Before B3, the deployed model was hardcoded in three unrelated places
(``gateway/startup.py`` candidates, ``InferenceEngine.__init__`` default,
``attack_classifier.DEFAULT_MODEL``) and the feature width in a fourth
(``core/sidechannel/feature_extractor.py``). Flipping to v6 by editing four
constants gives no rollback story. This module makes the cutover ONE
environment variable, and rollback ONE line.

    ZT_MODEL_VERSION=v6     # serve the v6 open-set detector (88-dim, 9 heads)
    ZT_MODEL_VERSION=v1     # <-- THE ROLLBACK. Also the default when unset.

``v1`` remains the rollback target forever: ``models/trained/zerotrust_ai_v1.h5``
is never deleted (``verify_phase12_FINAL.py:68`` hardcodes its existence).

Escape hatches, for tests and for pinning one axis without the other:
    ZT_MODEL_PATH=...       # override the artefact path only
    ZT_FEATURE_VERSION=1|2  # override the feature width only

Nothing here promotes anything on its own: with no env set, the resolved
configuration is byte-identical to the pre-B3 behaviour (v1, 80-dim).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

#: Rollback target. Never remove this entry, and never delete its artefacts.
ROLLBACK_VERSION = "v1"


@dataclass(frozen=True)
class ModelSpec:
    version: str
    stem: str            # artefact path without suffix
    feature_version: int  # 1 -> 80-dim power features, 2 -> 88-dim
    n_classes: int       # 8 closed-set, 9 open-set (8 = UNKNOWN)

    @property
    def feature_dim(self) -> int:
        return 88 if self.feature_version >= 2 else 80

    @property
    def open_set(self) -> bool:
        return self.n_classes >= 9

    def path(self, prefer_tflite: bool = True) -> Path:
        """Artefact to load: TFLite (the primary edge backend) if present, else h5."""
        tfl, h5 = Path(f"{self.stem}.tflite"), Path(f"{self.stem}.h5")
        if prefer_tflite and tfl.exists():
            return tfl
        return h5 if h5.exists() else tfl


REGISTRY: dict[str, ModelSpec] = {
    "v1": ModelSpec("v1", "models/trained/zerotrust_ai_v1", 1, 8),
    "v2": ModelSpec("v2", "models/trained/zerotrust_ai_v2", 1, 8),
    "v4": ModelSpec("v4", "models/trained/zerotrust_ai_v4", 2, 9),
    "v5": ModelSpec("v5", "models/trained/zerotrust_ai_v5", 2, 9),
    "v6": ModelSpec("v6", "models/trained/zerotrust_ai_v6", 2, 9),
}


def active_version() -> str:
    v = os.environ.get("ZT_MODEL_VERSION", ROLLBACK_VERSION).strip().lower()
    if v not in REGISTRY:
        raise ValueError(f"ZT_MODEL_VERSION={v!r} is not a known model "
                         f"(known: {sorted(REGISTRY)})")
    return v


def active_spec() -> ModelSpec:
    return REGISTRY[active_version()]


def active_model_path(prefer_tflite: bool = True) -> str:
    """Artefact the live stack should load. ``ZT_MODEL_PATH`` overrides.

    Returned POSIX-style (forward slashes) even on Windows, matching every
    hardcoded model path elsewhere in the repo — several callers compare these
    strings, and ``Path()`` accepts either form on both platforms.
    """
    override = os.environ.get("ZT_MODEL_PATH")
    if override:
        return override
    return active_spec().path(prefer_tflite).as_posix()


def active_feature_version() -> int:
    """Power-feature contract width. ``ZT_FEATURE_VERSION`` overrides.

    Resolved from the active model so the two can never silently disagree —
    feeding v6 an 80-dim vector, or v1 an 88-dim one, is the failure mode this
    whole module exists to prevent.
    """
    override = os.environ.get("ZT_FEATURE_VERSION")
    if override:
        return int(override)
    return active_spec().feature_version


def describe() -> dict:
    """Resolved configuration, for readiness reports and cutover evidence.

    Covers ALL THREE deployment flags — the model (ZT_MODEL_VERSION), the RAW
    silicon front-end (ZT_RAW_FRONTEND) and campaign-level sliding-window
    alerting (ZT_WINDOW_ALERT) — so a half-applied cutover cannot look healthy
    and no guardrail can be silently absent.
    """
    # Imported lazily: feature_extractor resolves its width through this module.
    from core.sidechannel.feature_extractor import raw_frontend_status
    from core.ai_defense.window_alert import window_alert_status
    from core.ai_defense.alert_policy import alert_policy_status
    from core.ai_defense.alert_webhook import webhook_status
    from core.ai_defense.triage_band import triage_band_status
    from core.ai_defense.triage_persist import triage_persist_status
    from core.ai_defense.warmup_exclude import warmup_exclude_status

    spec = active_spec()
    path = Path(active_model_path())
    return {
        **raw_frontend_status(),
        **window_alert_status(),
        **alert_policy_status(),
        # P3. An operator must be able to SEE whether alerts have anywhere to
        # go: with no destination armed, a page and a dropped page produce the
        # same log line, which is how the live run reported three alerts and
        # delivered none.
        **webhook_status(),
        **triage_band_status(),
        **triage_persist_status(),
        **warmup_exclude_status(),
        "model_version": spec.version,
        "model_path": path.as_posix(),
        "artefact_exists": path.exists(),
        "backend": "tflite" if path.suffix == ".tflite" else "keras",
        "feature_version": active_feature_version(),
        "feature_dim": 88 if active_feature_version() >= 2 else 80,
        "n_classes": spec.n_classes,
        "open_set": spec.open_set,
        "rollback": f"ZT_MODEL_VERSION={ROLLBACK_VERSION}",
    }
