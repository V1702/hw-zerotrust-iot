"""Production launcher for the zero-trust gateway (Workstream D1).

Before this module, ``uvicorn.run`` appeared in the repo **only inside a
docstring** (``gateway/startup.py``): the application had never been started
outside Starlette's in-process ``TestClient``. There was no way to answer "does
it actually serve?" other than by asserting that it should.

Two actions, and the safe one is the default:

    python -m gateway                 # --check: bootstrap, print readiness, exit
    python -m gateway --check         #   (identical; serves nothing)
    python -m gateway --serve         # bootstrap, arm monitoring, serve HTTPS

``--check`` is what CI calls (``verify_workstream_d.py``). ``--serve`` refuses
to start when the readiness verdict is false — an operator has to pass
``--force`` and see the failing check names logged first.

TLS comes from ``gateway.startup.uvicorn_tls_kwargs()``; it is not re-derived
here. ``--no-tls`` serves plain HTTP and exists for local development only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8443


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m gateway",
        description="Zero-Trust IoT gateway launcher.")
    action = p.add_mutually_exclusive_group()
    action.add_argument(
        "--check", action="store_true",
        help="bootstrap and print the readiness report as JSON, then exit "
             "0 (ready) or 1 (not ready). Serves nothing. THE DEFAULT.")
    action.add_argument(
        "--serve", action="store_true",
        help="bootstrap, arm the monitoring pipeline and serve the API.")
    p.add_argument("--host", default=None,
                   help=f"bind address (default: $GATEWAY_HOST, else {DEFAULT_HOST})")
    p.add_argument("--port", type=int, default=None,
                   help=f"bind port (default: $GATEWAY_PORT, else {DEFAULT_PORT})")
    p.add_argument("--no-tls", action="store_true",
                   help="serve plain HTTP. LOCAL DEVELOPMENT ONLY — the "
                        "production posture is HTTPS + mTLS.")
    p.add_argument("--force", action="store_true",
                   help="serve even when the readiness verdict is false.")
    return p


def resolve_host(arg: str | None, settings=None) -> str:
    """CLI flag > process env > ``.env`` (via settings) > built-in default."""
    return (arg or os.environ.get("GATEWAY_HOST")
            or (settings.GATEWAY_HOST if settings is not None else None)
            or DEFAULT_HOST)


def resolve_port(arg: int | None, settings=None) -> int:
    if arg is not None:
        return arg
    env = os.environ.get("GATEWAY_PORT")
    if env:
        return int(env)
    return int(settings.GATEWAY_PORT) if settings is not None else DEFAULT_PORT


def failing_checks(report: dict) -> list[str]:
    """Names of the checks that gate readiness and did not pass.

    Under ``ZT_READY_STRICT`` a degraded capability also gates, and it is named
    here rather than leaving the operator with "failing checks: unknown" —
    every check passed, and the verdict is still false. That was worth one
    branch: the whole point of F7 is that a verdict must say what produced it.
    """
    failing = [c.get("name", "?") for c in report.get("core", []) if not c.get("ok")]
    if report.get("require_services"):
        failing += [s.get("name", "?") for s in report.get("services", [])
                    if not s.get("ok")]
    if report.get("ready_strict"):
        failing += [f"degraded:{d['capability']}"
                    for d in report.get("degraded", [])]
    return failing


def load_settings_or_die(out=sys.stdout):
    """Resolve configuration before anything else (Workstream D2).

    In production this raises ``DevCredentialInProductionError`` when a shipped
    development credential is still configured. That abort is the point: a
    secrets mechanism that boots on dev creds has closed nothing.
    """
    from core.config import DevCredentialInProductionError, load_settings
    try:
        return load_settings()
    except DevCredentialInProductionError as exc:
        print(json.dumps({"ready": False, "error": type(exc).__name__,
                          "detail": str(exc), "offenders": exc.offenders},
                         indent=2), file=out)
        return None


def run_check(_args, out=sys.stdout) -> int:
    from gateway.startup import bootstrap, readiness_report
    if load_settings_or_die(out) is None:
        return 1
    bootstrap()
    report = readiness_report()
    print(json.dumps(report, indent=2, default=str), file=out)
    return 0 if report.get("ready") else 1


def run_serve(args, out=sys.stdout) -> int:
    import uvicorn
    from loguru import logger

    from gateway.api.main import app          # the one app; never build another
    from gateway.startup import (
        bootstrap, readiness_report, start_monitoring, start_schr_monitor,
        uvicorn_tls_kwargs)

    settings = load_settings_or_die(out)
    if settings is None:
        return 1
    logger.bind(event="config", **{k: str(v) for k, v in
                                   settings.deployment_flags().items()}).info(
        f"configuration loaded (ENVIRONMENT={settings.ENVIRONMENT})")

    bootstrap()
    start_schr_monitor()        # R2: a device that stops reporting must be noticed
    report = readiness_report()
    if not report.get("ready"):
        failing = failing_checks(report)
        logger.bind(event="launch", failing=failing).error(
            f"readiness verdict is false; failing checks: {', '.join(failing) or 'unknown'}")
        if not args.force:
            print(json.dumps(report, indent=2, default=str), file=out)
            logger.error("refusing to serve — pass --force to override")
            return 1
        logger.warning("--force given: serving despite a false readiness verdict")

    monitoring = start_monitoring()
    if not monitoring.get("pipeline"):
        # Not fatal: the gateway still authenticates and segments devices. But it
        # must be loud, because a silent 'pipeline: false' is the D1 bug itself.
        logger.bind(event="launch", **monitoring).error(
            "monitoring pipeline did NOT start — the side-channel detector is "
            "not running")

    host = resolve_host(args.host, settings)
    port = resolve_port(args.port, settings)
    tls_kwargs = {} if args.no_tls else uvicorn_tls_kwargs()
    scheme = "http" if args.no_tls else "https"
    if args.no_tls:
        logger.warning("--no-tls: serving PLAINTEXT. Development use only.")
    logger.bind(event="launch", host=host, port=port, tls=not args.no_tls,
                monitoring=monitoring.get("pipeline")).info(
        f"serving on {scheme}://{host}:{port}")

    uvicorn.run(app, host=host, port=port, **tls_kwargs)
    return 0


#: Host variables the CA container receives BY NAME (gateway configuration).
#: Anything the CA compose file pins itself -- HSM, CA, CRL paths -- is not passed.
PASS_ENV_PREFIXES = ("ZT_", "GATEWAY_", "ENVIRONMENT")
CA_PINNED_ENV = ("ZT_HSM_", "HSM_", "ZT_CA_", "ZT_CERTS_DIR", "ZT_PKI_CRL",
                 "ZT_BROKER_", "ZT_GATEWAY_IN_CA_CONTAINER", "ZT_GATEWAY_STDIN_WATCHDOG")


def must_hand_off() -> bool:
    """True on the host: the CA key lives ONLY in the token on the Docker volume
    ``ztiot-ca-token`` (R2 Step 4), so the gateway runs where that token is.

    A process already on a real PKCS#11 token (the CA container itself, or a lab
    container on its own token) runs here. There is no local fallback: the sim
    token holds no CA key, and nothing ever loads a key file."""
    from core.hsm.hsm_interface import BACKEND_PKCS11, resolve_backend
    if os.environ.get("ZT_GATEWAY_IN_CA_CONTAINER") == "1":
        return False
    return resolve_backend() != BACKEND_PKCS11


def pass_env_names(environ=os.environ) -> list[str]:
    return sorted(n for n in environ
                  if n.startswith(PASS_ENV_PREFIXES) and not n.startswith(CA_PINNED_ENV))


def hand_off(args) -> int:
    """Run this same launcher in the CA container via ``deployment/ca/ca.sh gateway``.

    FAIL CLOSED: ca.sh refuses without Docker, without the token volume or
    without ca.env, and the container refuses without the CA key in the token."""
    import subprocess
    import uuid
    from pathlib import Path
    repo = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(repo / "deployment" / "scripts"))
    import pki_lifecycle

    inner = ["--serve" if args.serve else "--check"]
    env = {**os.environ, "PYTHON": sys.executable}
    names = pass_env_names()
    name = f"ztiot-gw-{uuid.uuid4().hex[:8]}"
    env["ZT_CA_RUN_NAME"] = name
    if args.serve:
        host = resolve_host(args.host)
        port = resolve_port(args.port)
        # bind every interface INSIDE the container; the host side keeps the
        # operator's bind address
        inner += ["--host", "0.0.0.0", "--port", str(port)]
        inner += [f for f, on in (("--no-tls", args.no_tls), ("--force", args.force)) if on]
        env["ZT_CA_PUBLISH"] = f"{host}:{port}:{port}"
        env["ZT_GATEWAY_STDIN_WATCHDOG"] = "1"
        names.append("ZT_GATEWAY_STDIN_WATCHDOG")
    env["ZT_CA_PASS_ENV"] = " ".join(names)
    cmd = [pki_lifecycle._bash(), str(repo / "deployment" / "ca" / "ca.sh"), "gateway", *inner]
    # stdin stays an open, never-written pipe: if this process dies -- even by
    # TerminateProcess, which runs no handler -- the pipe closes, the container's
    # stdin reaches EOF and its watchdog stops the gateway (--serve)
    proc = subprocess.Popen(cmd, cwd=str(repo), env=env, stdin=subprocess.PIPE)
    try:
        return proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def _start_stdin_watchdog() -> None:
    """In the container: exit when the host launcher's stdin pipe closes."""
    import threading

    def watch():
        while sys.stdin.buffer.read(4096):
            pass
        os._exit(0)
    threading.Thread(target=watch, name="stdin-watchdog", daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if must_hand_off():
        return hand_off(args)
    if args.serve and os.environ.get("ZT_GATEWAY_STDIN_WATCHDOG") == "1":
        _start_stdin_watchdog()
    if args.serve:
        return run_serve(args)
    return run_check(args)          # --check is the default action


if __name__ == "__main__":
    raise SystemExit(main())
