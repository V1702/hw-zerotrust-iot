"""Prove the shim before trusting it (R2 FU1). Run in the container with the shim
installed in /etc/ld.so.preload. Each case states what the POSIX contract says
must survive an emulated power loss, then the restored disk is compared.

    PLSHIM_ROOTS=/pltest python validate_shim.py      -> /out/powerloss_shim_validation.json
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path("/pltest/root")
HERE = Path(__file__).resolve().parent
BYPASS = {**os.environ, "PLSHIM_BYPASS": "1", "PLSHIM_ROOTS": "/pltest"}
ON = {**os.environ, "PLSHIM_ROOTS": "/pltest"}
ON.pop("PLSHIM_BYPASS", None)


def ctl(*a: str) -> dict:
    out = subprocess.run([sys.executable, str(HERE / "plctl.py"), *a], env=BYPASS,
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


WRITER = r'''
import os, sys
R = "/pltest/root"
def dsync():
    fd = os.open(R, os.O_RDONLY); os.fsync(fd); os.close(fd)
def put(name, data, sync):
    with open(f"{R}/{name}", "wb") as fh:
        fh.write(data); fh.flush()
        if sync: os.fsync(fh.fileno())
# a. written, never fsynced, but its NAME is made durable by (d)  -> exists, EMPTY
put("nosync_named.txt", b"A" * 100, False)
# b. written + fsynced, name durable by (d)                         -> "B"*100
put("synced.txt", b"B" * 100, True)
# c. O_SYNC descriptor, no fsync call, name durable by (d)          -> "C"*100
fd = os.open(f"{R}/osync.txt", os.O_WRONLY | os.O_CREAT | os.O_SYNC, 0o644)
os.write(fd, b"C" * 100); os.close(fd)
# c2. fdatasync instead of fsync                                     -> "D"*100
with open(f"{R}/fdatasync.txt", "wb") as fh:
    fh.write(b"D" * 100); fh.flush(); os.fdatasync(fh.fileno())
# d. directory fsync
dsync()
# h. tmp + fsync + rename + DIR fsync (the correct pattern)         -> "Q"*100
put("q.tmp", b"Q" * 100, True); os.replace(f"{R}/q.tmp", f"{R}/q.txt"); dsync()
# g. created after (h), fsynced, then the DIRECTORY is fdatasync'ed -> "G"*100
#    (Step 3a: SQLite syncs directories only with fdatasync)
put("g.txt", b"G" * 100, True)
fd = os.open(R, os.O_RDONLY); os.fdatasync(fd); os.close(fd)
# s1. SQLite, rollback journal, synchronous=EXTRA: commit, crash later -> row KEPT
import sqlite3
def sq(name, sync):
    c = sqlite3.connect(f"{R}/{name}", isolation_level=None)
    c.execute("PRAGMA synchronous=EXTRA")       # table creation made durable
    c.execute("CREATE TABLE t(v TEXT)")
    c.execute(f"PRAGMA synchronous={sync}")
    c.execute("INSERT INTO t VALUES ('revoked')")
    c.close()
sq("extra.db", "EXTRA")
# s2. the same with synchronous=FULL: the journal UNLINK (the commit point in
#     DELETE mode) is never dir-synced -> hot journal -> the commit ROLLS BACK
sq("full.db", "FULL")
# b2. overwrite synced.txt in place AFTER its fsync, no new fsync   -> still "B"*100
with open(f"{R}/synced.txt", "r+b") as fh:
    fh.write(b"X" * 100)
# e. created after the last dir fsync, never fsynced               -> ABSENT
put("late_nosync.txt", b"E" * 100, False)
# f. tmp + fsync + rename, NO dir fsync (the REVOKED path's CRL)    -> neither name
put("r.tmp", b"R" * 100, True); os.replace(f"{R}/r.tmp", f"{R}/r.txt")
# f2. rename-over of a durable name without dir fsync               -> q.txt keeps "Q"
put("q2.tmp", b"Z" * 100, True); os.replace(f"{R}/q2.tmp", f"{R}/q.txt")
# f3. unlink of a durable name without dir fsync                    -> fdatasync.txt back
os.unlink(f"{R}/fdatasync.txt")
# f4. ftruncate after the fsync, no fsync                          -> osync.txt keeps "C"
fd = os.open(f"{R}/osync.txt", os.O_WRONLY); os.ftruncate(fd, 0); os.close(fd)
print("ARMED_NEXT", flush=True)
sys.stdin.readline()                  # the supervisor arms the crash here
put("after_crash_point.txt", b"K", True)          # its open(O_CREAT) is the crash point
print("SURVIVED", flush=True)
'''


def main() -> int:
    out: dict = {"tier": "SW-MEASURED (emulated power loss)", "cases": {}}
    subprocess.run(["rm", "-rf", "/pltest"], check=True)
    ROOT.mkdir(parents=True)
    out["init"] = ctl("init")
    out["baseline"] = ctl("snapshot")
    p = subprocess.Popen([sys.executable, "-c", WRITER], env=ON, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "ARMED_NEXT"
    out["before_crash_listing"] = sorted(os.listdir(ROOT))
    out["armed"] = ctl("arm", "1")
    p.stdin.write("\n"); p.stdin.flush()
    rest = p.stdout.read()
    rc = p.wait()
    out["writer_rc"] = rc
    out["writer_killed_by_sigkill"] = rc == -9 and "SURVIVED" not in rest
    out["restore"] = ctl("restore")
    got = {n: (ROOT / n).read_bytes() for n in sorted(os.listdir(ROOT))}
    out["after_restore_listing"] = sorted(got)
    expect = {
        "nosync_named.txt": b"",            # name durable, data never fsynced: LOST
        "synced.txt": b"B" * 100,           # fsynced: SURVIVES; later unsynced overwrite LOST
        "osync.txt": b"C" * 100,            # O_SYNC write SURVIVES; later ftruncate LOST
        "fdatasync.txt": b"D" * 100,        # fdatasync SURVIVES; later unlink LOST
        "q.txt": b"Q" * 100,                # rename + dir fsync SURVIVES; rename-over LOST
        "g.txt": b"G" * 100,                # dir FDATASYNC makes the name durable (3a)
    }
    import sqlite3
    for db, rows in (("extra.db", 1), ("full.db", 0)):
        c = sqlite3.connect(ROOT / db)
        n = c.execute("SELECT count(*) FROM t").fetchone()[0] if db in got else None
        c.close()
        out["cases"][db] = {"expect_rows": rows, "got_rows": n,
                            "journal_after_restore": db + "-journal" in got,
                            "pass": n == rows}
    absent = ["late_nosync.txt", "r.tmp", "r.txt", "q.tmp", "q2.tmp", "after_crash_point.txt"]
    for n, data in expect.items():
        out["cases"][n] = {"expect_len": len(data), "expect_head": data[:1].decode() or "",
                           "got_len": len(got[n]) if n in got else None,
                           "pass": got.get(n) == data}
    for n in absent:
        out["cases"][n] = {"expect": "absent", "present": n in got, "pass": n not in got}
    out["unsynced_write_lost"] = out["cases"]["nosync_named.txt"]["pass"] and \
        out["cases"]["late_nosync.txt"]["pass"]
    out["synced_write_survives"] = out["cases"]["synced.txt"]["pass"] and \
        out["cases"]["q.txt"]["pass"]
    out["pass"] = out["writer_killed_by_sigkill"] and all(c["pass"] for c in out["cases"].values())
    oplog = Path("/plshadow/oplog").read_text().splitlines()
    out["oplog"] = oplog
    Path("/out").mkdir(exist_ok=True)
    Path("/out/powerloss_shim_validation.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps({k: out[k] for k in ("writer_rc", "writer_killed_by_sigkill",
                                          "unsynced_write_lost", "synced_write_survives",
                                          "pass")}, indent=1))
    print(json.dumps(out["cases"], indent=1))
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
