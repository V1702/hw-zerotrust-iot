"""Phase A.2 helper — fetch REAL silicon side-channel power traces for OOD eval.

The detector ``zerotrust_ai_v1`` was trained purely on SYNTHETIC traces
(``generate_dataset.py``). To test real-world / cross-domain efficacy we need
actual measured power traces from real hardware. This module downloads a small,
canonical, public real-trace set and hands it to the A.2 evaluation as a raw
``(B, n)`` float32 batch — exactly the shape ``batch_power_features`` consumes.

Sources (prioritised, first that succeeds wins):
  1. ASCAD v1 fixed-key ``desync0.h5`` (ANSSI ATMega8515 AES power traces, the
     canonical academic SCA benchmark), mirrored as a plain ~27 MB HDF5 on the
     HuggingFace Hub. Real silicon, h5py-readable, small enough to auto-fetch.
  2. ChipWhisperer-Husky captured demo array (``.npz``) — a much smaller real
     capture kept only as a secondary fallback.

Design:
  * NO new heavy dependency — stdlib ``urllib`` + already-present ``h5py``/``numpy``.
  * Downloads cache under ``data/real_traces/`` (gitignored; regenerable).
  * On total network failure, prints exact manual-download instructions and lets
    the caller supply any local ``.h5``/``.npy``/``.npz`` via ``--traces <path>``.
  * HONESTY: these are a DIFFERENT device / scale / trace-length distribution than
    v1's training substrate. Resampling + optional domain-matching happen in
    ``real_trace_ood.py`` and are reported as documented adaptations, not silicon
    re-validation.
"""
from __future__ import annotations

import argparse
import sys
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

CACHE_DIR = Path("data/real_traces")

# Prioritised sources. Each: (name, url, filename, kind). ``kind`` selects the
# reader below. Keep the auto-fetched payloads small; the multi-GB raw ASCAD zip
# is intentionally NOT here (it is listed in MANUAL_INSTRUCTIONS instead).
SOURCES = [
    {
        "name": "ASCAD_v1_fixed_desync0",
        "url": "https://huggingface.co/datasets/zarczynski/ASCAD/resolve/main/v1/fixed/desync0.h5",
        "filename": "ASCAD_v1_fixed_desync0.h5",
        "kind": "h5",
        "note": "ANSSI ASCAD v1 fixed-key, ATMega8515 AES, 700 samples/trace (~27 MB).",
    },
    {
        "name": "chipwhisperer_husky_demo",
        "url": "https://raw.githubusercontent.com/newaetech/chipwhisperer-jupyter/main/demos/data/husky_glitch_data.npz",
        "filename": "husky_glitch_data.npz",
        "kind": "npz",
        "note": "ChipWhisperer-Husky captured demo array (secondary, small).",
    },
]

MANUAL_INSTRUCTIONS = """\
================================================================================
Could not auto-download a real-trace set (offline / source moved). Options:

  A) Canonical ASCAD v1 fixed-key database (real ATMega8515 AES power traces):
       https://huggingface.co/datasets/zarczynski/ASCAD/resolve/main/v1/fixed/desync0.h5
     or the full ANSSI archive (4.4 GB):
       https://static.data.gouv.fr/resources/ascad/20180530-163000/ASCAD_data.zip
     Save the .h5 anywhere and pass it explicitly:
       python models/robustness/evaluate_ood.py --traces <path-to>.h5

  B) Any real power-trace file you have (.h5 / .npy / .npz) also works:
       python models/robustness/evaluate_ood.py --traces <path-to-file>

  A .h5 is read as the largest 2-D float dataset (ASCAD's Profiling_traces/traces
  is picked automatically); .npy/.npz are read as an (B, n) array (>2-D is
  flattened to (-1, last_axis)). Evaluation then proceeds identically.
================================================================================
"""


# --------------------------------------------------------------------------- #
# download
# --------------------------------------------------------------------------- #
def _download(url: str, dest: Path, timeout: float = 300.0) -> bool:
    """Stream ``url`` -> ``dest``. Returns True on success, False on any failure."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    # A UA header — some hosts (HF CDN) 403 the default urllib agent.
    req = urllib.request.Request(url, headers={"User-Agent": "ztiot-a2-fetch/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length", 0))
            got = 0
            while True:
                chunk = r.read(1 << 20)  # 1 MiB
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if total:
                    print(f"\r  {dest.name}: {got/1e6:6.1f}/{total/1e6:.1f} MB",
                          end="", flush=True)
        if total:
            print()
        if got == 0:
            tmp.unlink(missing_ok=True)
            return False
        tmp.replace(dest)
        return True
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        print(f"  download failed ({url}): {exc}")
        tmp.unlink(missing_ok=True)
        return False


def ensure_cached(cache_dir: Path = CACHE_DIR) -> Path | None:
    """Return a cached real-trace file, downloading the first reachable source."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    # already have something?
    for src in SOURCES:
        p = cache_dir / src["filename"]
        if p.exists() and p.stat().st_size > 1024:
            print(f"cache hit: {p} ({p.stat().st_size/1e6:.1f} MB)")
            return p
    # else fetch in priority order
    for src in SOURCES:
        p = cache_dir / src["filename"]
        print(f"fetching {src['name']}: {src['note']}")
        if _download(src["url"], p):
            print(f"  saved {p} ({p.stat().st_size/1e6:.1f} MB)")
            return p
    return None


# --------------------------------------------------------------------------- #
# readers -> (B, n) float32
# --------------------------------------------------------------------------- #
def _largest_2d_float_dataset(h5file) -> np.ndarray:
    """Pick the biggest 2-D numeric dataset in an HDF5 file (ASCAD: .../traces)."""
    import h5py
    best = None
    best_size = -1

    def visit(name, obj):
        nonlocal best, best_size
        if isinstance(obj, h5py.Dataset) and obj.ndim == 2 and obj.shape[0] > 1:
            size = int(obj.shape[0]) * int(obj.shape[1])
            # bias towards datasets literally named 'traces'
            if name.endswith("traces"):
                size *= 1000
            if size > best_size:
                best, best_size = name, size

    h5file.visititems(visit)
    if best is None:
        raise ValueError("no 2-D trace dataset found in HDF5 file")
    return best


def _read_h5(path: Path, max_traces: int) -> np.ndarray:
    import h5py
    with h5py.File(path, "r") as f:
        name = _largest_2d_float_dataset(f)
        ds = f[name]
        n = min(max_traces, ds.shape[0]) if max_traces else ds.shape[0]
        arr = ds[:n].astype(np.float32)
        print(f"  h5 dataset '{name}': using {arr.shape[0]} x {arr.shape[1]} traces")
    return arr


def _read_npy(path: Path, max_traces: int) -> np.ndarray:
    arr = np.load(path, allow_pickle=False).astype(np.float32)
    return _as_batch(arr, max_traces)


def _read_npz(path: Path, max_traces: int) -> np.ndarray:
    with np.load(path, allow_pickle=True) as z:
        # pick the largest array in the archive
        key = max(z.files, key=lambda k: np.asarray(z[k]).size)
        arr = np.asarray(z[key], dtype=np.float32)
    print(f"  npz key '{key}': raw shape {arr.shape}")
    return _as_batch(arr, max_traces)


def _as_batch(arr: np.ndarray, max_traces: int) -> np.ndarray:
    """Coerce any array to (B, n): flatten leading axes, keep last as samples."""
    if arr.ndim == 1:
        arr = arr[None, :]
    elif arr.ndim > 2:
        arr = arr.reshape(-1, arr.shape[-1])
    if max_traces and arr.shape[0] > max_traces:
        arr = arr[:max_traces]
    return arr.astype(np.float32)


def load_real_traces(path: str | None = None, max_traces: int = 2000,
                     cache_dir: Path = CACHE_DIR) -> np.ndarray:
    """Return a real-trace batch ``(B, n)`` float32 (finite-checked).

    ``path`` — explicit local file (.h5/.npy/.npz). If None, ensures the cache
    (downloading the first reachable public source) and reads that. Raises
    ``FileNotFoundError`` (with manual instructions already printed by the caller)
    if no data can be obtained.
    """
    if path is None:
        cached = ensure_cached(cache_dir)
        if cached is None:
            raise FileNotFoundError("no real-trace source reachable")
        src = cached
    else:
        src = Path(path)
        if not src.exists():
            raise FileNotFoundError(f"--traces path not found: {src}")

    suffix = src.suffix.lower()
    if suffix in (".h5", ".hdf5"):
        arr = _read_h5(src, max_traces)
    elif suffix == ".npy":
        arr = _read_npy(src, max_traces)
    elif suffix == ".npz":
        arr = _read_npz(src, max_traces)
    else:
        raise ValueError(f"unsupported trace file type: {suffix} (use .h5/.npy/.npz)")

    if arr.ndim != 2 or arr.shape[0] < 1 or arr.shape[1] < 8:
        raise ValueError(f"loaded traces have unusable shape {arr.shape}")
    if not np.isfinite(arr).all():
        arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    return arr


def main() -> int:
    ap = argparse.ArgumentParser(description="Fetch/verify real SCA power traces (Phase A.2).")
    ap.add_argument("--traces", default=None,
                    help="explicit local .h5/.npy/.npz to use instead of downloading")
    ap.add_argument("--max-traces", type=int, default=2000)
    args = ap.parse_args()
    try:
        arr = load_real_traces(args.traces, max_traces=args.max_traces)
    except (FileNotFoundError, ValueError) as exc:
        print(f"\nERROR: {exc}\n")
        print(MANUAL_INSTRUCTIONS)
        return 1
    print(f"\nOK: real-trace batch ready — shape {arr.shape}, "
          f"range [{arr.min():.4g}, {arr.max():.4g}], mean {arr.mean():.4g}")
    print(f"source: {'--traces ' + args.traces if args.traces else str(CACHE_DIR)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
