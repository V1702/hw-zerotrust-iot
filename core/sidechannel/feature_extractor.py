"""Side-channel feature engineering for the AI attack detector (Task 5.4).

Converts raw power / timing / EM traces into fixed-length feature vectors:

  * power  : 64 FFT bins + 8 DWT (db4) features + 8 statistical moments = 80
             (+ 8 energy/colour-preserving spectral descriptors        = 88
              when ``feature_version >= 2``)
  * timing : 12 statistical features + 8 histogram bins                = 20
  * em     : 64 FFT bins + 8 spectral descriptors                      = 72

This module feeds directly into the CNN/LSTM classifier, so every feature is
guaranteed finite (NaN/Inf are scrubbed) and reproducible.

FEATURE VERSIONS (Workstream B2)
--------------------------------
``feature_version=1`` (80-dim) is the v1/v2/v3 contract and is the default
whenever the live stack is configured for a v1-era model (see
``core/model_registry.py`` — the single ``ZT_MODEL_VERSION`` switch).
``feature_version=2`` (88-dim) is the v4/v5/v6 contract: it appends the eight
energy/colour-preserving spectral descriptors that the peak-normalised 64-bin
FFT throws away. Those descriptors are what make a spread-spectrum comb under
1/f camouflage separable (V4 hardening RC-A/RC-B), and v6's raw88 aux gate reads
them directly, so a v6 cutover is impossible without them.

The offline training/eval stack is the SOURCE OF TRUTH for this contract:
``models/training_data/generate_dataset.py::_spectral_extra_features``. The
implementation below is an exact clone (batch form, called with a single row)
rather than an import, so the runtime keeps no dependency on the training stack.
``tests/unit/test_feature_extractor_v2.py`` asserts byte-equality against
``batch_power_features(feature_version=2)`` and fails if the two ever drift.
"""
from __future__ import annotations

import os

import numpy as np
import pywt
import scipy.stats
from loguru import logger
from sklearn.preprocessing import StandardScaler

_EPS = 1e-12

POWER_DIM = 80
POWER_DIM_V2 = 88
TIMING_DIM = 20
EM_DIM = 72

POWER_DIM_BY_VERSION = {1: POWER_DIM, 2: POWER_DIM_V2}


def default_feature_version() -> int:
    """Feature width for the model the live stack is currently configured to serve.

    Resolved per-call (not cached at import) from ``core.model_registry`` so the
    B3 env switch takes effect without an import-order dance and tests can flip
    it with monkeypatch. Defaults to 1 (80-dim, v1) when nothing is set.
    """
    from core.model_registry import active_feature_version
    return active_feature_version()


def _spectral_extra_features(mag: np.ndarray) -> np.ndarray:
    """8 energy/colour-preserving descriptors from the rfft magnitude (B, F).

    EXACT CLONE of ``models/training_data/generate_dataset.py::_spectral_extra_features``
    (the training-side source of truth). Keep the two byte-identical — the parity
    test in ``tests/unit/test_feature_extractor_v2.py`` enforces it.

    All are scale-robust EXCEPT total_log_energy, which is intentionally the one
    absolute-energy channel (the LayerNorm input normaliser is per-step, so
    relative differences within a trace survive).
    """
    B, F = mag.shape
    psd = mag ** 2
    total_energy = psd.sum(axis=1)                       # Σ|FFT|²
    total_log_energy = np.log1p(total_energy)
    psd_n = psd / (total_energy[:, None] + _EPS)         # normalised PSD (sums 1)

    # spectral flatness: geo-mean / arith-mean of PSD (white≈1, tonal/comb≪1)
    log_psd = np.log(psd + _EPS)
    geo = np.exp(log_psd.mean(axis=1))
    arith = psd.mean(axis=1) + _EPS
    flatness = geo / arith

    # spectral slope: log-log PSD regression slope (1/f pink < 0, white ≈ 0)
    k = np.arange(1, F + 1, dtype=np.float64)
    lx = np.log(k)
    ly = np.log(psd + _EPS)
    lx_c = lx - lx.mean()
    ly_c = ly - ly.mean(axis=1, keepdims=True)
    slope = (ly_c * lx_c[None, :]).sum(axis=1) / ((lx_c ** 2).sum() + _EPS)

    # spectral centroid + spread (normalised bin index 0..1)
    idx = np.linspace(0.0, 1.0, F)
    centroid = (psd_n * idx[None, :]).sum(axis=1)
    spread = np.sqrt((psd_n * (idx[None, :] - centroid[:, None]) ** 2).sum(axis=1))

    # low/mid/high band-energy ratios (2 independent dims: low, high)
    e3 = edges3 = np.linspace(0, F, 4).astype(int)
    low = psd_n[:, e3[0]:max(e3[0] + 1, e3[1])].sum(axis=1)
    high = psd_n[:, e3[2]:max(e3[2] + 1, e3[3])].sum(axis=1)

    # spectral comb score: peak of PSD autocorrelation at nonzero lag — an
    # evenly-spaced comb makes the PSD self-similar under a lag shift
    pc = psd_n - psd_n.mean(axis=1, keepdims=True)
    ac = np.empty(B, dtype=np.float64)
    denom = (pc ** 2).sum(axis=1) + _EPS
    lags = np.arange(2, min(F, 40))
    best = np.zeros(B)
    for L in lags:
        c = (pc[:, :-L] * pc[:, L:]).sum(axis=1) / denom
        best = np.maximum(best, c)
    ac = best

    return np.stack([total_log_energy, flatness, slope, centroid, spread,
                     low, high, ac], axis=1)


#: Board selector for the fleet calibration registry (D6).
BOARD_SERIAL_ENV = "ZT_BOARD_SERIAL"
#: Bitstream selector: the registry is keyed by (serial, bitstream SHA-256).
BITSTREAM_ENV = "ZT_BITSTREAM_SHA256"
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
#: Registry mapping (board serial, bitstream SHA-256) -> calibration JSON.
BOARDS_REGISTRY = os.path.join(_REPO_ROOT, "config", "boards.yaml")
#: Directory -> (serial, digest) for captures that predate digest recording.
CAPTURE_IDENTITY = os.path.join(_REPO_ROOT, "config", "capture_identity.yaml")
#: (section, bitstream SHA-256) pairs whose calibration evidence is known to be INVALID; refused
#: even if re-registered. R3 detector medians from running (torn) RO-counter reads: every B0 =
#: 4621 + k*16384 (R3_PUF_LOCK_HANDOFF.md section 9).
REVOKED_CALIBRATIONS = {
    ("r3_detector", "9cf4e1c4e0c92f95c208983cc68f17519b117ac100eeb589422c77e856b6193a"),
    ("r3_detector", "9cf039b66560fe7c12eaafc6ca88a50d76ce6e0786185b48a92eeeafb3ba2bb3"),
}


class UnknownBoardError(RuntimeError):
    """``ZT_BOARD_SERIAL`` names a board with no registry entry.

    Deliberately fatal, with no fallback to "some other board's calibration"
    and no fallback to the uncalibrated path. The affine front-end is
    per-board: applying the wrong board's calibration inverts the defect it
    corrects (measured on this host: benign FP 0.02 -> 1.00, all 50 traces
    UNKNOWN). Guessing is the one behaviour that must never happen.
    """


class UnregisteredCalibrationError(UnknownBoardError):
    """The (serial, bitstream) pair has no registered transform, or the
    calibration offered is not the one registered for it.

    The same board running a different bitstream is a different sensor: on
    210292B578F2A, hl_cap_top reads 98 LSB below v84_ila. So a known serial
    is not enough, and v84's calibration on hl_cap_top data is refused.
    """


def _load_yaml(path: str) -> dict:
    import yaml

    try:
        with open(path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def load_board_registry(path: str | None = None) -> dict:
    """Load ``config/boards.yaml`` -> ``{serial: {calibrations: {sha256: ...}}}``.

    An absent or unreadable registry yields ``{}``; that is only ever reached
    when a serial was requested, and the caller turns it into UnknownBoardError
    rather than silently proceeding.
    """
    boards = _load_yaml(path or BOARDS_REGISTRY).get("boards") or {}
    return boards if isinstance(boards, dict) else {}


def _abs(path: str) -> str:
    if os.path.isabs(path):
        return path
    return os.path.join(_REPO_ROOT, path.replace("/", os.sep))


def registered_pairs(registry_path: str | None = None) -> list[dict]:
    """Every (serial, bitstream) pair with a transform. Aliases excluded."""
    out = []
    for serial, entry in load_board_registry(registry_path).items():
        if not isinstance(entry, dict) or entry.get("alias_of"):
            continue
        for digest, cal in (entry.get("calibrations") or {}).items():
            out.append({"serial": serial, "bitstream_sha256": str(digest),
                        **(cal if isinstance(cal, dict) else {})})
    return out


def lookup_calibration(serial: str, bitstream_sha256: str | None,
                       registry_path: str | None = None,
                       section: str = "calibrations") -> str:
    """Absolute calibration path for (serial, bitstream). Refuses anything else.

    *section* selects the per-board map: ``calibrations`` (RAW front-end transforms,
    the only map the front-end and ``registered_pairs`` read) or ``r3_detector`` (R3
    on-die detector median/MAD files, a different artifact the front-end must never load).
    """
    where = registry_path or BOARDS_REGISTRY
    if (section, (bitstream_sha256 or "").strip().lower()) in REVOKED_CALIBRATIONS:
        raise UnregisteredCalibrationError(
            f"({section!r}, bitstream {(bitstream_sha256 or '')[:16]}...) is REVOKED: its "
            f"calibration evidence is invalid (see REVOKED_CALIBRATIONS). Refused.")
    registry = load_board_registry(registry_path)
    entry = registry.get(serial)
    if isinstance(entry, dict) and entry.get("alias_of"):
        entry = registry.get(entry["alias_of"])
    if entry is None:
        raise UnknownBoardError(
            f"{BOARD_SERIAL_ENV}={serial!r} has no entry in {where}. Known boards: "
            f"{', '.join(sorted(registry)) or '(none)'}. A calibration is "
            f"per-board and must not be guessed -- capture this board's own "
            f"benign substrate and add an entry. See docs/BOARD_BRINGUP.md.")
    cals = entry.get(section) if isinstance(entry, dict) else None
    if not cals:
        raise UnknownBoardError(
            f"{BOARD_SERIAL_ENV}={serial!r} is listed but has no "
            f"{section!r} (per-bitstream calibration paths) in {where}.")
    digest = (bitstream_sha256 or "").strip().lower()
    if not digest:
        raise UnregisteredCalibrationError(
            f"board {serial!r} given with no bitstream SHA-256 ({BITSTREAM_ENV}). "
            f"A calibration is per (board, bitstream); registered bitstreams: "
            f"{', '.join(sorted(map(str, cals)))}.")
    cal = cals.get(digest)
    if cal is None:
        raise UnregisteredCalibrationError(
            f"(serial {serial!r}, bitstream {digest[:16]}...) has no registered "
            f"transform in {where}. Registered bitstreams for this board: "
            f"{', '.join(sorted(map(str, cals)))}. Calibrate this pair from its own "
            f"benign captures; another bitstream's calibration is refused.")
    path = cal.get("calibration") if isinstance(cal, dict) else cal
    if not path:
        raise UnknownBoardError(
            f"(serial {serial!r}, bitstream {digest[:16]}...) is listed but has no "
            f"'calibration' path in {where}.")
    return _abs(path)


def _same_file(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(_abs(a))) == os.path.normcase(
        os.path.abspath(_abs(b)))


def frontend_for(serial: str, bitstream_sha256: str | None,
                 calibration_path: str | None = None,
                 registry_path: str | None = None):
    """The registered AffineFrontEnd for (serial, bitstream).

    *calibration_path*, when given, must BE the registered transform for the
    pair -- this is what refuses v84's calibration on hl_cap_top data.
    """
    if calibration_path is not None and not (serial and bitstream_sha256):
        raise UnregisteredCalibrationError(
            f"calibration {calibration_path!r} given without a full (serial, "
            f"bitstream) pair. Refused.")
    path = lookup_calibration(serial, bitstream_sha256, registry_path)
    if calibration_path is not None and not _same_file(calibration_path, path):
        raise UnregisteredCalibrationError(
            f"calibration {calibration_path!r} is not the registered transform for "
            f"(serial {serial!r}, bitstream {(bitstream_sha256 or '')[:16]}...); "
            f"registered: {path!r}. Refused.")
    from vlsi.sca.raw_frontend import AffineFrontEnd
    return AffineFrontEnd.from_calibration_file(path)


def capture_identity(capture_path, identity_path: str | None = None) -> dict:
    """``{"board_serial", "bitstream_sha256", "source"}`` for a recorded capture.

    Order: the capture's sidecar (``runNN.json``), its directory's
    ``session.json``, then ``config/capture_identity.yaml`` per directory.
    Each field takes the first source that has it. Missing fields stay None.
    """
    import json
    from pathlib import Path

    p = Path(capture_path).resolve()
    found = {"board_serial": None, "bitstream_sha256": None, "source": []}
    candidates = [p.with_suffix(".json"), p.parent / "session.json"]
    for c in candidates:
        try:
            meta = json.loads(c.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for k in ("board_serial", "bitstream_sha256"):
            if found[k] is None and meta.get(k):
                found[k] = str(meta[k])
                found["source"].append(f"{c.name}:{k}")
    dirs = _load_yaml(identity_path or CAPTURE_IDENTITY).get("directories") or {}
    for rel, meta in dirs.items():
        if isinstance(meta, dict) and _same_file(rel, str(p.parent)):
            for k in ("board_serial", "bitstream_sha256"):
                if found[k] is None and meta.get(k):
                    found[k] = str(meta[k])
                    found["source"].append(f"capture_identity.yaml:{k}")
    return found


def frontend_for_capture(capture_path, calibration_path: str | None = None,
                         registry_path: str | None = None,
                         identity_path: str | None = None):
    """Load the registered transform for a recorded capture, or refuse.

    A capture with no recorded serial or bitstream digest is refused, as is a
    pair with no registered transform, as is a *calibration_path* that is not
    the registered one for the capture's pair.
    """
    ident = capture_identity(capture_path, identity_path)
    if not ident["board_serial"] or not ident["bitstream_sha256"]:
        raise UnregisteredCalibrationError(
            f"capture {capture_path} has no recorded "
            f"{'board serial' if not ident['board_serial'] else 'bitstream SHA-256'}"
            f"; its (serial, bitstream) pair cannot be established, so no "
            f"calibration may be applied to it.")
    return frontend_for(ident["board_serial"], ident["bitstream_sha256"],
                        calibration_path, registry_path)


def resolve_raw_frontend_path(registry_path: str | None = None):
    """Resolve the calibration path. Returns ``(path_or_None, source)``.

    Strict order (D6, pair-keyed since R1 close-out 2):
      1. ``ZT_RAW_FRONTEND``  -> ("<path>", "explicit") ONLY when a serial AND
         a digest are also set and the path IS the pair's registered one.
         An explicit path with no pair, a serial only, or a digest only is
         refused: an override can never select an unregistered transform.
      2. ``ZT_BOARD_SERIAL`` + ``ZT_BITSTREAM_SHA256`` -> ("<path>", "registry")
      3. neither              -> (None, "none")

    An unrecognised serial raises ``UnknownBoardError``; every other refusal
    above raises ``UnregisteredCalibrationError``.
    """
    explicit = os.environ.get("ZT_RAW_FRONTEND", "").strip()
    serial = os.environ.get(BOARD_SERIAL_ENV, "").strip()
    digest = os.environ.get(BITSTREAM_ENV, "").strip()
    if explicit:
        if not (serial and digest):
            missing = " and ".join(n for n, v in ((BOARD_SERIAL_ENV, serial),
                                                  (BITSTREAM_ENV, digest)) if not v)
            raise UnregisteredCalibrationError(
                f"ZT_RAW_FRONTEND={explicit!r} given without {missing}; an explicit "
                f"calibration is accepted only for a (serial, bitstream) pair whose "
                f"registered transform it is. Refused.")
        registered = lookup_calibration(serial, digest, registry_path)
        if not _same_file(explicit, registered):
            raise UnregisteredCalibrationError(
                f"ZT_RAW_FRONTEND={explicit!r} is not the registered transform "
                f"for (serial {serial!r}, bitstream {digest[:16]}...); "
                f"registered: {registered!r}. Refused.")
        return explicit, "explicit"

    if not serial:
        return None, "none"
    return lookup_calibration(serial, digest, registry_path), "registry"


def default_raw_frontend():
    """Affine RAW front-end, or None.

    Resolves through ``resolve_raw_frontend_path()``: an explicit
    ``ZT_RAW_FRONTEND`` path, else a ``ZT_BOARD_SERIAL`` registry lookup, else
    OFF -- so simulated/synthetic deployments are untouched. See
    ``FeatureExtractor`` for why it exists.
    """
    path, _source = resolve_raw_frontend_path()
    if not path:
        return None
    from vlsi.sca.raw_frontend import AffineFrontEnd
    return AffineFrontEnd.from_calibration_file(path)


def raw_frontend_status() -> dict:
    """Resolved RAW front-end configuration, for readiness reports. Never raises.

    The front-end is a SECOND cutover flag, independent of ZT_MODEL_VERSION, and
    on real silicon the two are not independent in effect: an open-set model
    serving raw RO edge counts with the front-end OFF measures at
    false_positive_rate 1.0 (see the class docstring). A half-applied cutover
    must therefore be visible to an operator rather than inferred, so this is
    reported alongside the model in ``core.model_registry.describe()``.

    ``error`` is non-None when ZT_RAW_FRONTEND names a file that cannot be
    loaded — configured-but-broken is a readiness failure, not a silent
    fallback to the uncalibrated path. D6 applies the same rule to an
    unrecognised ``ZT_BOARD_SERIAL``.

    The D6 keys (``raw_frontend_serial``, ``raw_frontend_source``) are emitted
    only when a board or an explicit path is actually configured. With nothing
    set the payload is byte-identical to the pre-D baseline, which Gate D6
    requires and ``verify_workstream_d.py`` checks.
    """
    serial = os.environ.get(BOARD_SERIAL_ENV, "").strip()
    try:
        path, source = resolve_raw_frontend_path()
    except UnknownBoardError as exc:
        explicit = os.environ.get("ZT_RAW_FRONTEND", "").strip() or None
        return {"raw_frontend": explicit, "raw_frontend_active": False,
                "raw_frontend_error": f"{type(exc).__name__}: {str(exc)[:200]}",
                "raw_frontend_serial": serial or None,
                "raw_frontend_source": "explicit" if explicit else "registry",
                "raw_frontend_bitstream": os.environ.get(BITSTREAM_ENV, "").strip() or None}

    status = {"raw_frontend": path or None, "raw_frontend_active": False,
              "raw_frontend_error": None}
    if source != "none":
        status["raw_frontend_serial"] = serial or None
        status["raw_frontend_bitstream"] = os.environ.get(BITSTREAM_ENV, "").strip() or None
        status["raw_frontend_source"] = source
    if not path:
        return status
    try:
        fe = default_raw_frontend()
    except Exception as exc:  # noqa: BLE001 — readiness must survive any cause
        status["raw_frontend_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        return status
    status["raw_frontend_active"] = True
    status["raw_frontend_gain"] = round(fe.gain, 6)
    status["raw_frontend_mu_dev"] = round(fe.mu_dev, 4)
    return status


class FeatureExtractor:
    """Trace -> feature vector.

    RAW SILICON FRONT-END (Workstream B5, opt-in via ``ZT_RAW_FRONTEND``)
    --------------------------------------------------------------------
    On real hardware the power proxy sensor emits RO edge counts with a DC of
    ~2860 LSB and sub-2-LSB ripple, while the detector was conditioned on
    synthetic benign traces with moments ~1.6 / ~0.18. Feeding raw counts
    straight in is a genuine, measured field defect, not a hypothetical:
    ``vlsi/reports/v5rs_realsilicon_zerotrust_ai_v6.json`` shows the RAW regime
    at false_positive_rate 1.0 with all 213 real benign windows classified
    UNKNOWN. The same captures under the calibrated affine map land at
    FP 0.0094 with 211/213 correctly NO_ATTACK.

    ``vlsi/sca/raw_frontend.AffineFrontEnd`` is therefore applied as a
    PRE-FEATURE stage, in the same order the offline bridge validated
    (transform -> features). It is sensor calibration, not model adaptation:
    deterministic constants from a checked-in benign-only calibration file,
    attack-blind, non-adaptive, and shape-exact (Pearson r == 1 per window).
    ``drift_flags`` is advisory and never alters the transform.
    """

    def __init__(self, sampling_rate: int = 1_000_000,
                 feature_version: int | None = None,
                 raw_frontend=None,
                 despeckle=None):
        self.sampling_rate = sampling_rate
        fv = default_feature_version() if feature_version is None else int(feature_version)
        if fv not in POWER_DIM_BY_VERSION:
            raise ValueError(f"unsupported feature_version: {fv!r} "
                             f"(supported: {sorted(POWER_DIM_BY_VERSION)})")
        self.feature_version = fv
        # None -> resolve from ZT_RAW_FRONTEND; False -> explicit opt-out even
        # when the env is set; an AffineFrontEnd instance -> use it as given.
        self.raw_frontend = (default_raw_frontend() if raw_frontend is None
                             else (raw_frontend or None))
        # None -> resolve from ZT_DESPECKLE; False -> explicit opt-out even when
        # the env is set; a Despeckler instance -> use it as given. Same
        # contract as raw_frontend above.
        from core.sidechannel.despeckle import default_despeckle
        self.despeckle = (default_despeckle() if despeckle is None
                          else (despeckle or None))
        #: True when the last power trace tripped CALIB_DRIFT — advisory only,
        #: telling an operator to recalibrate (temperature/voltage RO drift).
        self.last_drift = False
        #: Fraction of samples the despeckle stage repaired on the last power
        #: trace — advisory telemetry so an impulsive capture chain is visible
        #: rather than inferred. 0.0 while ZT_DESPECKLE is unset.
        self.last_repaired_fraction = 0.0

    @property
    def power_dim(self) -> int:
        """Width of the power feature vector this extractor emits (80 or 88)."""
        return POWER_DIM_BY_VERSION[self.feature_version]

    # ------------------------------ public --------------------------------- #
    def extract(self, trace, trace_type: str = "power") -> np.ndarray:
        """Extract a fixed-length feature vector from a trace object/array."""
        signal = self._as_signal(trace)
        if trace_type == "power" and self.despeckle is not None:
            # Capture repair BEFORE calibration: the affine front-end maps the
            # device's amplitude domain onto the detector's, and an impulse that
            # survives into that map is simply a calibrated impulse. Repairing
            # first also keeps the front-end's mu_dev/sd_dev meaningful.
            # See core/sidechannel/despeckle.py for the measured bars.
            repaired = np.asarray(self.despeckle.apply(signal), dtype=np.float64)
            self.last_repaired_fraction = float(np.mean(repaired != signal))
            signal = repaired
        else:
            self.last_repaired_fraction = 0.0
        if trace_type == "power" and self.raw_frontend is not None:
            # Pre-feature sensor calibration, same order the offline bridge
            # validated (vlsi/sca/v5rs_bridge.py: transform -> features).
            # float64 is restored immediately: the front-end casts to float32 for
            # the network, but every feature block below computes in float64.
            self.last_drift = bool(np.any(self.raw_frontend.drift_flags(signal)))
            if self.last_drift:
                logger.warning(
                    "CALIB_DRIFT: power trace mean deviates > "
                    f"{self.raw_frontend.drift_k}*sd_eff from the calibrated "
                    f"mu_dev={self.raw_frontend.mu_dev:.4f}; features are still "
                    "computed unchanged — recalibrate the RAW front-end")
            signal = np.asarray(self.raw_frontend.transform(signal), dtype=np.float64)
        if trace_type == "power":
            # rfft magnitude is shared by the 64 FFT bins and (v2) the 8 spectral
            # extras — computed once, exactly as the offline batch path does.
            mag = np.abs(np.fft.rfft(signal))
            blocks = [
                self._fft_features(signal, 64, mag=mag),
                self._dwt_features(signal),
                self._statistical_features(signal)[:8],
            ]
            if self.feature_version >= 2:
                # keep float64 into the concat; the single cast below mirrors
                # batch_power_features, which casts once at the end
                blocks.append(_spectral_extra_features(mag[None, :])[0])
            feats = np.concatenate(blocks)
        elif trace_type == "timing":
            feats = np.concatenate([
                self._statistical_features(signal),       # 12
                self._histogram_features(signal, 8),      # 8
            ])
        elif trace_type == "em":
            feats = np.concatenate([
                self._fft_features(signal, 64),
                self._spectral_features(signal),          # 8
            ])
        else:
            raise ValueError(f"unknown trace_type: {trace_type!r}")
        feats = np.nan_to_num(feats, nan=0.0, posinf=0.0, neginf=0.0)
        return feats.astype(np.float32)

    # --------------------------- feature blocks ---------------------------- #
    def _fft_features(self, signal: np.ndarray, n_bins: int = 64,
                      mag: np.ndarray | None = None) -> np.ndarray:
        """Magnitude spectrum binned into ``n_bins`` (normalised).

        ``mag`` may be supplied by the caller to avoid recomputing the rfft when
        another feature block needs the same spectrum (power/v2).
        """
        if mag is None:
            mag = np.abs(np.fft.rfft(signal))
        if len(mag) == 0:
            return np.zeros(n_bins, dtype=np.float32)
        # aggregate the spectrum into n_bins equal bands (mean per band)
        idx = np.linspace(0, len(mag), n_bins + 1).astype(int)
        bins = np.array([mag[idx[i]:max(idx[i] + 1, idx[i + 1])].mean()
                         for i in range(n_bins)], dtype=np.float64)
        peak = bins.max()
        return (bins / (peak + _EPS)).astype(np.float32)

    def _dwt_features(self, signal: np.ndarray) -> np.ndarray:
        """db4 wavelet, 3 levels -> energy + Shannon entropy per sub-band (8)."""
        if len(signal) < 8:
            signal = np.pad(signal, (0, 8 - len(signal)))
        coeffs = pywt.wavedec(signal, "db4", level=3)  # [cA3, cD3, cD2, cD1]
        feats: list[float] = []
        for c in coeffs:
            c = np.asarray(c, dtype=np.float64)
            energy = float(np.sum(c ** 2))
            p = (c ** 2) / (np.sum(c ** 2) + _EPS)
            entropy = float(-np.sum(p * np.log2(p + _EPS)))
            feats.extend([np.log1p(energy), entropy])
        return np.array(feats[:8], dtype=np.float32)

    def _statistical_features(self, signal: np.ndarray) -> np.ndarray:
        """12 statistical / shape features used for power & timing traces."""
        x = np.asarray(signal, dtype=np.float64)
        mean = float(np.mean(x))
        std = float(np.std(x))
        rms = float(np.sqrt(np.mean(x ** 2)))
        peak = float(np.max(np.abs(x)))
        abs_mean = float(np.mean(np.abs(x))) + _EPS
        crest = peak / (rms + _EPS)
        shape = rms / abs_mean
        impulse = peak / abs_mean
        margin = peak / (float(np.mean(np.sqrt(np.abs(x)))) ** 2 + _EPS)
        snr = self._compute_snr(x)
        thd = self._compute_thd(x)
        return np.array([
            mean, std,
            float(scipy.stats.skew(x)) if std > 0 else 0.0,
            float(scipy.stats.kurtosis(x)) if std > 0 else 0.0,
            rms, peak, crest, shape, impulse, margin, snr, thd,
        ], dtype=np.float32)

    def _histogram_features(self, signal: np.ndarray, n_bins: int = 8) -> np.ndarray:
        """Normalised histogram of the signal (probability per bin)."""
        x = np.asarray(signal, dtype=np.float64)
        hist, _ = np.histogram(x, bins=n_bins)
        total = hist.sum()
        return (hist / (total + _EPS)).astype(np.float32)

    def _spectral_features(self, signal: np.ndarray) -> np.ndarray:
        """8 spectral descriptors for EM traces."""
        x = np.asarray(signal, dtype=np.float64)
        mag = np.abs(np.fft.rfft(x))
        freqs = np.fft.rfftfreq(len(x), 1.0 / self.sampling_rate)
        msum = mag.sum() + _EPS
        prob = mag / msum
        centroid = float(np.sum(freqs * prob))
        spread = float(np.sqrt(np.sum(((freqs - centroid) ** 2) * prob)))
        # spectral roll-off (85% energy)
        cum = np.cumsum(mag)
        rolloff_idx = int(np.searchsorted(cum, 0.85 * cum[-1])) if cum[-1] > 0 else 0
        rolloff = float(freqs[min(rolloff_idx, len(freqs) - 1)])
        flatness = float(np.exp(np.mean(np.log(mag + _EPS))) / (np.mean(mag) + _EPS))
        entropy = float(-np.sum(prob * np.log2(prob + _EPS)))
        peak_idx = int(np.argmax(mag))
        peak_freq = float(freqs[peak_idx])
        peak_amp = float(mag[peak_idx] / msum)
        bandwidth = spread * 2.0
        return np.array([centroid, spread, rolloff, flatness, entropy,
                         peak_freq, peak_amp, bandwidth], dtype=np.float32)

    # ------------------------------ helpers -------------------------------- #
    def _compute_snr(self, signal: np.ndarray) -> float:
        """Signal-to-noise ratio (dB): power of mean vs power of residual."""
        x = np.asarray(signal, dtype=np.float64)
        sig_power = float(np.mean(x) ** 2)
        noise_power = float(np.var(x))
        if noise_power < _EPS:
            return 0.0
        return float(10.0 * np.log10((sig_power + _EPS) / noise_power))

    def _compute_thd(self, signal: np.ndarray) -> float:
        """Total harmonic distortion proxy from the magnitude spectrum."""
        mag = np.abs(np.fft.rfft(np.asarray(signal, dtype=np.float64)))
        if len(mag) < 3:
            return 0.0
        fundamental = float(np.max(mag[1:])) + _EPS
        harmonics = float(np.sqrt(np.sum(mag[2:] ** 2)))
        return float(harmonics / fundamental)

    def normalize(self, features: np.ndarray) -> np.ndarray:
        """StandardScaler normalisation of a feature vector (per-feature axis)."""
        feats = np.asarray(features, dtype=np.float64).reshape(-1, 1)
        scaled = StandardScaler().fit_transform(feats).ravel()
        return np.nan_to_num(scaled, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)

    # --------------------------- batch helper ------------------------------ #
    def batch_extract(self, traces, trace_type: str = "power") -> np.ndarray:
        return np.vstack([self.extract(t, trace_type) for t in traces])

    # ----------------------------- internals ------------------------------- #
    @staticmethod
    def _as_signal(trace) -> np.ndarray:
        if hasattr(trace, "samples"):
            return np.asarray(trace.samples, dtype=np.float64)
        return np.asarray(trace, dtype=np.float64)
