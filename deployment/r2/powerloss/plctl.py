"""Control + restore for the emulated power-loss shim (plshim.c). R2 FU1.

TIER: SW-MEASURED (emulated power loss), not a real power cut.

    python plctl.py init                 fresh shadow store, counter 0, disarmed
    python plctl.py snapshot             baseline: everything under the roots is durable
    python plctl.py arm <offset>         crash on the <offset>-th monitored op from now
    python plctl.py state                the shared control block, as JSON
    python plctl.py restore              THE POWER LOSS: rebuild every root from the
                                         durable record only; disarm

Always runs with PLSHIM_BYPASS=1 (it is the restore tool, not a process on the path).
"""
from __future__ import annotations

import ctypes
import json
import mmap
import os
import shutil
import struct
import sys
from pathlib import Path

os.environ["PLSHIM_BYPASS"] = "1"
SHADOW = Path(os.environ.get("PLSHIM_DIR", "/plshadow"))
ROOTS = [r for r in os.environ.get("PLSHIM_ROOTS", "/pki:/broker-certs:/state").split(":") if r]
SO = os.environ.get("PLSHIM_SO", "/usr/local/lib/plshim.so")
FMT = "<qqiiq"                    # ops, crash_at, crashed, mmap_write, durable_events
SIZE = struct.calcsize(FMT)


def _ctl(write: dict | None = None) -> dict:
    with open(SHADOW / "ctl", "r+b") as fh:
        m = mmap.mmap(fh.fileno(), SIZE)
        ops, at, crashed, mm, dur = struct.unpack(FMT, m[:SIZE])
        st = {"ops": ops, "crash_at": at, "crashed": crashed, "mmap_write": mm,
              "durable_events": dur}
        if write:
            st.update(write)
            m[:SIZE] = struct.pack(FMT, st["ops"], st["crash_at"], st["crashed"],
                                   st["mmap_write"], st["durable_events"])
            m.flush()
        m.close()
    return st


def enc(path: str) -> str:
    return "".join(f"%{ord(c):02X}" if c in "/%" else c for c in path)


def init() -> dict:
    if SHADOW.exists():
        shutil.rmtree(SHADOW)
    (SHADOW / "data").mkdir(parents=True)
    (SHADOW / "dirs").mkdir()
    (SHADOW / "ctl").write_bytes(b"\0" * SIZE)
    (SHADOW / "oplog").write_text("")
    return _ctl()


def snapshot() -> dict:
    lib = ctypes.CDLL(SO)
    lib.plshim_capture_path.argtypes = [ctypes.c_char_p]
    n = 0
    for root in ROOTS:
        if not os.path.isdir(root):
            continue
        for d, dirs, files in os.walk(root):
            for p in [d, *(os.path.join(d, f) for f in files)]:
                if os.path.islink(p) or not (os.path.isdir(p) or os.path.isfile(p)):
                    continue
                rc = lib.plshim_capture_path(p.encode())
                if rc != 0:
                    raise SystemExit(f"baseline capture of {p} failed rc={rc}")
                n += 1
    return {"captured": n, **_ctl()}


def arm(offset: int) -> dict:
    st = _ctl()
    return _ctl({"crash_at": st["ops"] + offset, "crashed": 0})


def _rebuild(d: str, report: dict) -> None:
    listing = SHADOW / "dirs" / enc(d)
    want: dict[str, tuple[str, int]] = {}
    if listing.exists():
        for ln in listing.read_text().splitlines():
            name, key, mode = ln.split("\t")
            want[name] = (key, int(mode, 8))
    else:
        report["dirs_without_durable_listing"].append(d)
    for name in sorted(os.listdir(d)):
        if name not in want:
            p = os.path.join(d, name)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.unlink(p)
            report["dropped"].append(p)
    for name, (key, mode) in sorted(want.items()):
        p = os.path.join(d, name)
        if (mode & 0o170000) == 0o040000:
            if os.path.exists(p) and not os.path.isdir(p):
                os.unlink(p)
            os.makedirs(p, exist_ok=True)
            _rebuild(p, report)
            continue
        if (mode & 0o170000) != 0o100000:
            continue                                   # symlinks etc.: left as they are
        data_f = SHADOW / "data" / key
        data = data_f.read_bytes() if data_f.exists() else b""
        if not data_f.exists():
            report["empty_no_durable_data"].append(p)
        cur = Path(p).read_bytes() if os.path.isfile(p) else None
        if cur != data:
            report["rolled_back"].append(p)
        if os.path.isdir(p):
            shutil.rmtree(p)
        tmp = p + ".plrestore"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode & 0o7777)
        os.replace(tmp, p)


def restore() -> dict:
    report = {"dropped": [], "rolled_back": [], "empty_no_durable_data": [],
              "dirs_without_durable_listing": []}
    for root in ROOTS:
        if os.path.isdir(root):
            _rebuild(root, report)
    st = _ctl()
    report["ctl_at_crash"] = st
    _ctl({"crash_at": 0, "crashed": 0})
    os.sync()                                          # the restored state IS the disk now
    return report


def main(argv: list[str]) -> int:
    cmd = argv[0]
    out = {"init": init, "snapshot": snapshot, "state": _ctl, "restore": restore}.get(cmd)
    if cmd == "arm":
        print(json.dumps(arm(int(argv[1]))))
        return 0
    if out is None:
        raise SystemExit(__doc__)
    print(json.dumps(out()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
