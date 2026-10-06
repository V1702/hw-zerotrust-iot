"""Stage the CA's CRL into the broker's copy, reload the broker, compare (R2).

ONE implementation, three callers:

* ``CRLPublisher`` (the production REVOKED path: ``ResponseEngine`` ->
  ``IdentityManager.revoke_certificate`` -> publish -> **stage** -> **reload**);
* ``deployment/scripts/reissue_crl.sh`` (scheduled renewal) and
  ``config/mosquitto/prepare_certs.sh`` (first bring-up), via the CLI below;
* gateway readiness and ``pki_lifecycle.py``, via :func:`compare`.

Before R2 the shell scripts had their own ``cp; mv; cmp`` and the Python path
had none at all, so a revocation driven by a verdict never reached the default
broker's ``crlfile``. A stale broker copy means newly revoked certs still
connect, so every step here raises on failure.

    python -m core.zerotrust.crl_stage stage SRC DST [--reload SPEC|default]
    python -m core.zerotrust.crl_stage compare AUTHORITATIVE BROKER_COPY

Reload SPEC (``ZT_BROKER_RELOAD``):
  ``proc:<name>``                  SIGHUP every visible process named <name>
                                   (gateway shares the broker's PID namespace;
                                   none visible = error)
  ``compose:<file>:<service>``     ``docker compose -f <file> kill -s HUP
                                   <service>`` if that service is running;
                                   not running = nothing to reload
  ``none``                         do not reload
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from cryptography import x509

REPO = Path(__file__).resolve().parents[2]
DEFAULT_AUTHORITATIVE = REPO / "certs" / "crl.pem"
DEFAULT_BROKER_COPY = REPO / "config" / "mosquitto" / "certs" / "crl.pem"
DEFAULT_RELOAD = f"compose:{REPO / 'docker-compose.yml'}:mosquitto"
BROKER_CRL_ENV = "ZT_BROKER_CRL"
BROKER_RELOAD_ENV = "ZT_BROKER_RELOAD"


class CRLStageError(RuntimeError):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def crl_number(pem: bytes) -> int | None:
    """The CRL's crlNumber extension, or None if it has none."""
    crl = x509.load_pem_x509_crl(pem)
    try:
        return crl.extensions.get_extension_for_class(x509.CRLNumber).value.crl_number
    except x509.ExtensionNotFound:
        return None


def stage(src: str | Path, dst: str | Path) -> dict:
    """Atomically copy *src* to *dst* (temp file in dst's directory, then
    ``os.replace``) and read it back: *dst* must be byte-identical to *src*."""
    src, dst = Path(src), Path(dst)
    data = src.read_bytes()
    x509.load_pem_x509_crl(data)                     # never stage garbage
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o644)                             # broker runs as uid 1883
    # Windows refuses to replace a file another process has open (sharing
    # violation); a reader holds it for microseconds, so retry briefly, then raise.
    for attempt in range(50):
        try:
            os.replace(tmp, dst)
            break
        except PermissionError:
            if attempt == 49:
                raise
            import time
            time.sleep(0.01)
    if dst.read_bytes() != data:
        raise CRLStageError(f"{dst} differs from {src} after staging")
    return {"src": str(src), "dst": str(dst), "sha256": sha256(data),
            "crl_number": crl_number(data)}


def find_pids(process_name: str) -> list[int]:
    """PIDs whose /proc/<pid>/comm equals ``process_name`` (Linux)."""
    pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text().strip()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue    # the process exited between iterdir() and read: not ours
        if comm == process_name:
            pids.append(int(entry.name))
    return pids


def reload_spec() -> str:
    return os.environ.get(BROKER_RELOAD_ENV, "").strip() or DEFAULT_RELOAD


def reload_broker(spec: str | None = None, pids: list[int] | None = None) -> dict:
    """SIGHUP the broker so it re-reads ``crlfile``. See the module docstring."""
    spec = spec or reload_spec()
    kind, _, arg = spec.partition(":")
    if kind == "none":
        return {"method": "none", "sent": False}
    if kind == "proc":
        pids = pids if pids is not None else find_pids(arg or "mosquitto")
        if not pids:
            raise CRLStageError(f"no '{arg}' process visible to signal; the "
                                f"broker would keep serving the old CRL")
        for pid in pids:
            os.kill(pid, signal.SIGHUP)
        return {"method": "proc", "sent": True, "pids": pids}
    if kind == "compose":
        file, _, service = arg.rpartition(":")
        base = ["docker", "compose", "-f", file]
        ps = subprocess.run([*base, "ps", "-q", service], capture_output=True,
                            text=True, timeout=60)
        if ps.returncode != 0 or not ps.stdout.strip():
            return {"method": "compose", "sent": False,
                    "detail": f"{service} not running: nothing to reload"}
        k = subprocess.run([*base, "kill", "-s", "HUP", service],
                           capture_output=True, text=True, timeout=60)
        if k.returncode != 0:
            raise CRLStageError(f"docker compose kill -s HUP {service} failed: "
                                f"{k.stderr.strip()[:300]}")
        return {"method": "compose", "sent": True, "service": service}
    raise CRLStageError(f"unknown {BROKER_RELOAD_ENV} spec {spec!r}")


def compare(authoritative: str | Path, broker_copy: str | Path) -> dict:
    """Is the broker enforcing the authoritative CRL?

    ``state``: ``match`` | ``absent`` (no authoritative CRL: nothing to enforce)
    | ``missing`` (no broker copy: the broker will not start) | ``lower_number``
    (the copy is an OLDER CRL: newly revoked certs still connect) | ``differs``
    (same or unknown number, different bytes). Only ``match`` and ``absent``
    are ok. crlNumber is compared first, then bytes.
    """
    a, b = Path(authoritative), Path(broker_copy)
    out = {"authoritative": str(a), "broker_copy": str(b)}
    if not a.exists():
        return {**out, "state": "absent", "ok": True}
    auth = a.read_bytes()
    out["authoritative_sha256"] = sha256(auth)
    out["authoritative_crl_number"] = crl_number(auth)
    if not b.exists():
        return {**out, "state": "missing", "ok": False}
    copy = b.read_bytes()
    out["broker_sha256"] = sha256(copy)
    try:
        out["broker_crl_number"] = crl_number(copy)
    except ValueError as exc:
        return {**out, "state": "differs", "ok": False,
                "detail": f"broker copy unparseable: {exc}"}
    an, bn = out["authoritative_crl_number"], out["broker_crl_number"]
    if an is not None and bn is not None and bn < an:
        return {**out, "state": "lower_number", "ok": False}
    if copy != auth:
        return {**out, "state": "differs", "ok": False}
    return {**out, "state": "match", "ok": True}


def broker_copy_path() -> Path:
    return Path(os.environ.get(BROKER_CRL_ENV, "").strip() or DEFAULT_BROKER_COPY)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.zerotrust.crl_stage")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stage")
    s.add_argument("src")
    s.add_argument("dst")
    s.add_argument("--reload", default=None,
                   help="reload SPEC, or 'default' for $ZT_BROKER_RELOAD / compose")
    c = sub.add_parser("compare")
    c.add_argument("authoritative")
    c.add_argument("broker_copy")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "stage":
            out = stage(args.src, args.dst)
            spec = None if args.reload == "default" else args.reload
            out["reload"] = reload_broker(spec) if args.reload else None
            print(json.dumps(out))
            return 0
        out = compare(args.authoritative, args.broker_copy)
        print(json.dumps(out))
        return 0 if out["ok"] else 1
    except (CRLStageError, OSError, ValueError) as exc:
        print(f"crl_stage: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
