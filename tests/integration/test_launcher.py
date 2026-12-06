"""Workstream D1 — the production launcher (``python -m gateway``).

Before D1, ``uvicorn.run`` existed in this repo only inside a docstring: the app
had never been served over a real socket, only driven in-process by
``TestClient``. These tests start it as a real subprocess on a free port, prove
``/health`` and ``/ready`` answer, and then shut it down — leaving nothing
running.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# The gateway imports TensorFlow; a cold start on this host is slow.
BOOT_TIMEOUT_S = 300.0


def docker_stack_mark(environ=os.environ):
    """host_only (skipped under ZT_CI=1, so ``ci`` stays Docker-free) unless ZT_DOCKER_STACK=1: the C-04
    nightly Docker job sets it after building the stack and its test-grade CA token volumes."""
    if environ.get("ZT_DOCKER_STACK") == "1":
        return pytest.mark.docker_stack
    return pytest.mark.host_only("needs Docker and the CA token volume; covered by the C-04 nightly Docker job")


DOCKER_STACK = docker_stack_mark()
# The production volume name; the C-04 job names its scratch volume per run (ZT_CA_TOKEN_VOLUME).
CA_TOKEN_VOLUME = os.environ.get("ZT_CA_TOKEN_VOLUME", "ztiot-ca-token")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url: str, timeout: float = 5.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:            # 503 from /ready is data
        return exc.code, json.loads(exc.read().decode())


def _spawn_serve(port: int, log_path, extra: list[str] | None = None):
    """Start ``python -m gateway --serve`` with its output going to a FILE.

    Not ``subprocess.PIPE``: the gateway emits verbose structured JSON on
    startup and a Windows anonymous pipe has a small default buffer, so an
    undrained PIPE deadlocks the child before it ever binds the socket. Writing
    to a file keeps the child unblocked and still lets the test read its log.
    """
    handle = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "gateway", "--serve", "--no-tls",
         "--host", "127.0.0.1", "--port", str(port), *(extra or [])],
        cwd=REPO_ROOT, stdout=handle, stderr=subprocess.STDOUT, text=True)
    proc._log_handle = handle          # closed by _terminate()
    return proc


def _wait_until_up(proc, port: int, log_path) -> bool:
    deadline = time.time() + BOOT_TIMEOUT_S
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            _get(f"http://127.0.0.1:{port}/health", timeout=2.0)
            return True
        except (urllib.error.URLError, ConnectionError, socket.timeout, OSError):
            time.sleep(1.0)
    return False


def _terminate(proc) -> None:
    """Shut the launcher down and leave nothing running."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=30)
    handle = getattr(proc, "_log_handle", None)
    if handle is not None and not handle.closed:
        handle.close()


def _read_log(log_path) -> str:
    with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


# --------------------------------------------------------------------------- #
# Argument parsing — pure, no process spawned
# --------------------------------------------------------------------------- #
from gateway.__main__ import (                                       # noqa: E402
    build_parser, failing_checks, resolve_host, resolve_port)


def test_check_is_the_default_action():
    args = build_parser().parse_args([])
    assert args.serve is False


def test_check_and_serve_are_mutually_exclusive():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--check", "--serve"])


def test_host_and_port_default_from_the_environment(monkeypatch):
    monkeypatch.setenv("GATEWAY_HOST", "10.0.0.7")
    monkeypatch.setenv("GATEWAY_PORT", "9443")
    assert resolve_host(None) == "10.0.0.7"
    assert resolve_port(None) == 9443


def test_explicit_flags_beat_the_environment(monkeypatch):
    monkeypatch.setenv("GATEWAY_HOST", "10.0.0.7")
    monkeypatch.setenv("GATEWAY_PORT", "9443")
    assert resolve_host("127.0.0.1") == "127.0.0.1"
    assert resolve_port(1234) == 1234


def test_host_and_port_fall_back_to_builtin_defaults(monkeypatch):
    monkeypatch.delenv("GATEWAY_HOST", raising=False)
    monkeypatch.delenv("GATEWAY_PORT", raising=False)
    assert resolve_host(None) == "0.0.0.0"
    assert resolve_port(None) == 8443


def test_failing_checks_names_the_failing_core_checks():
    report = {"core": [{"name": "hsm", "ok": True},
                       {"name": "ai_model", "ok": False}],
              "services": [{"name": "postgresql", "ok": False}],
              "require_services": False}
    assert failing_checks(report) == ["ai_model"]


def test_failing_checks_includes_services_when_they_gate_readiness():
    report = {"core": [{"name": "hsm", "ok": True}],
              "services": [{"name": "postgresql", "ok": False},
                           {"name": "mqtt", "ok": True}],
              "require_services": True}
    assert failing_checks(report) == ["postgresql"]


# --------------------------------------------------------------------------- #
# --check as a real subprocess
# --------------------------------------------------------------------------- #
@pytest.mark.integration
@DOCKER_STACK
@pytest.mark.slow
def test_check_exits_zero_and_reports_ready():
    proc = subprocess.run([sys.executable, "-m", "gateway", "--check"],
                          cwd=REPO_ROOT, capture_output=True, text=True,
                          timeout=BOOT_TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-4000:]
    report = json.loads(proc.stdout)
    assert report["ready"] is True
    assert all(c["ok"] for c in report["core"])
    # --check serves nothing; the model config is still reported.
    # Looked up BY NAME, not by position: this asserted core[-1] and so broke
    # when §2.7 appended check_pki() to the core list, even though readiness
    # itself was unaffected. The set of core checks is allowed to grow.
    ai = next(c for c in report["core"] if c["name"] == "ai_model")
    assert ai["model_version"]
    # and the check that was added is present and reporting
    pki = next(c for c in report["core"] if c["name"] == "pki")
    assert pki["ok"] is True and pki["configured"] is True


@pytest.mark.integration
@DOCKER_STACK
@pytest.mark.slow
def test_bare_invocation_is_identical_to_check():
    bare = subprocess.run([sys.executable, "-m", "gateway"], cwd=REPO_ROOT,
                          capture_output=True, text=True, timeout=BOOT_TIMEOUT_S)
    assert bare.returncode == 0, bare.stderr[-4000:]
    assert json.loads(bare.stdout)["ready"] is True


# --------------------------------------------------------------------------- #
# --serve as a real subprocess — the headline D1 gate
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def served_gateway(tmp_path_factory):
    """ONE real gateway, shared by every --serve assertion below.

    Deliberately module-scoped rather than one server per test. Each boot loads
    TensorFlow in a child process, and on Windows a child of that size makes the
    OS trim the parent pytest process's working set -- which evicts the parent's
    own TFLite interpreter pages and inflates the wall-clock p99 that
    ``test_ai_inference.py`` and ``test_ai_response.py`` assert on later in a
    full run. Two boots instead of four halves that pressure. Every assertion
    the per-test version made is still made; they simply share one server.

    Yields ``(base_url, log_text_callable)``. Teardown asserts the child died.
    """
    port = _free_port()
    log_path = tmp_path_factory.mktemp("serve") / "serve.log"
    proc = _spawn_serve(port, log_path)
    try:
        assert _wait_until_up(proc, port, log_path), (
            f"gateway never came up:\n{_read_log(log_path)[-4000:]}")
        yield f"http://127.0.0.1:{port}", lambda: _read_log(log_path)
    finally:
        _terminate(proc)
    assert proc.poll() is not None, "the launcher subprocess is still running"


@pytest.mark.integration
@DOCKER_STACK
@pytest.mark.slow
def test_serve_answers_health_over_a_real_socket(served_gateway):
    """The headline D1 gate: the app answers over a REAL socket, not TestClient."""
    base, _ = served_gateway
    status, body = _get(base + "/health", timeout=5.0)
    assert status == 200
    assert body["status"] == "ok"
    assert body["service"] == "ztiot-gateway"


@pytest.mark.integration
@DOCKER_STACK
@pytest.mark.slow
def test_serve_reports_ready_with_the_resolved_model_config(served_gateway):
    base, _ = served_gateway
    status, report = _get(base + "/ready", timeout=30.0)
    assert status == 200, report
    assert report["ready"] is True
    assert any(c["name"] == "ai_model" and c["ok"] for c in report["core"])


@pytest.mark.integration
@DOCKER_STACK
@pytest.mark.slow
def test_serve_still_requires_a_bearer_on_a_protected_route(served_gateway):
    base, _ = served_gateway
    status, _body = _get(base + "/api/v1/devices", timeout=5.0)
    assert status == 401


@pytest.mark.integration
@DOCKER_STACK
@pytest.mark.slow
def test_serve_arms_the_monitoring_pipeline(served_gateway):
    """D1's other half: the launcher must call start_monitoring() and the
    pipeline must actually construct (it never did before D1)."""
    _base, log_text = served_gateway
    out = log_text()
    assert "monitoring armed" in out, out[-4000:]
    assert "monitoring pipeline did NOT start" not in out, out[-4000:]


# --------------------------------------------------------------------------- #
# R2 Step 4: the CA key lives ONLY in the token on the Docker volume
# ztiot-ca-token. On the host, python -m gateway hands off to the CA container
# (deployment/ca/ca.sh gateway) -- the same code path production runs.
# --------------------------------------------------------------------------- #
def _host_env(**over):
    env = {k: v for k, v in os.environ.items()
           if k not in ("ZT_CA_TOKEN_VOLUME", "ZT_CA_SKIP_PRECHECK",
                        "ZT_HSM_BACKEND", "ZT_GATEWAY_IN_CA_CONTAINER")}
    env.update(over)
    return env


def _volume_exists(name: str) -> bool:
    return subprocess.run(["docker", "volume", "inspect", name],
                          capture_output=True).returncode == 0


@pytest.mark.integration
@DOCKER_STACK
@pytest.mark.slow
def test_production_startup_signs_with_the_docker_ca_token():
    assert _volume_exists(CA_TOKEN_VOLUME), f"the CA token volume {CA_TOKEN_VOLUME} is missing"
    proc = subprocess.run([sys.executable, "-m", "gateway", "--check"], cwd=REPO_ROOT,
                          capture_output=True, text=True, timeout=BOOT_TIMEOUT_S,
                          env=_host_env(ZT_CA_TOKEN_VOLUME=CA_TOKEN_VOLUME))
    assert proc.returncode == 0, proc.stderr[-4000:]
    report = json.loads(proc.stdout)
    assert report["ready"] is True
    hsm = next(c for c in report["core"] if c["name"] == "hsm")
    assert hsm["ok"] is True and hsm["backend"] == "pkcs11", hsm
    schr = next(c for c in report["core"] if c["name"] == "schr")
    assert schr["ca_signing"] == "hsm", schr
    # the CA token, not a host token: the readiness probe logged on token ztiot-ca
    assert '"token": "ztiot-ca"' in proc.stderr, proc.stderr[-4000:]


@pytest.mark.integration
@DOCKER_STACK
@pytest.mark.slow
@pytest.mark.parametrize("action", ["--check", "--serve"])
def test_startup_fails_closed_when_the_token_volume_is_absent(action):
    import uuid
    absent = f"ztiot-ca-token-absent-{uuid.uuid4().hex[:8]}"
    assert not _volume_exists(absent)
    extra = ["--no-tls", "--host", "127.0.0.1", "--port", str(_free_port())] \
        if action == "--serve" else []
    proc = subprocess.run([sys.executable, "-m", "gateway", action, *extra],
                          cwd=REPO_ROOT, capture_output=True, text=True,
                          timeout=BOOT_TIMEOUT_S, env=_host_env(ZT_CA_TOKEN_VOLUME=absent))
    assert proc.returncode != 0, proc.stdout[-2000:]
    assert "FAIL CLOSED" in proc.stderr and absent in proc.stderr, proc.stderr[-2000:]
    assert '"ready": true' not in proc.stdout
    assert not _volume_exists(absent), "start-up created the missing token volume"
