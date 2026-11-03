"""R2 item 3: a REAL run of reissue_crl.sh's broker staging, into a temp tree.

Replaces the mocked ``_run`` test. The committed ``reissue_crl.sh`` is copied
into a throwaway repo layout (it derives every path from its own location) with
the ``core`` package -- the code it calls -- and a throwaway root -> intermediate
in ``certs/`` (since R2 FU4 the CRL is signed THROUGH THE HSM by
``core/zerotrust/reissue_crl.py``; here the emulated backend, in the Docker lab
SoftHSM). A real ``eclipse-mosquitto:2.0``
broker on the DEFAULT ``mosquitto.conf`` bind-mounts the temp
``config/mosquitto/certs``. Asserted:

* byte-identical: the broker copy equals the new ``certs/crl.pem``;
* atomic: the copy is a NEW file (os.replace), no ``.tmp`` is left behind,
  and the old copy was never truncated in place;
* SIGHUP sent AND acted on: ``device_002`` is revoked in the openssl ledger
  (``crl-db/index.txt``) but not in the staged CRL, so it connects before the
  run; after the run the SAME broker process (same StartedAt, never
  restarted) refuses it while ``device_001`` still connects. The default
  config logs notice+, and mosquitto logs "Reloading config" at info, so the
  reload is proven by its effect, not by a log line.

Skipped when Docker, bash or openssl is unavailable.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from tests.integration.test_default_broker_revocation import _connect, _free_port
from tests.pki_factory import build_test_pki

REPO = Path(__file__).resolve().parents[2]
IMAGE = "eclipse-mosquitto:2.0"

pytestmark = [pytest.mark.integration, pytest.mark.slow]


def _docker_ok() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True,
                              timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _bash() -> str:
    sys.path.insert(0, str(REPO / "deployment" / "scripts"))
    import pki_lifecycle
    return pki_lifecycle._bash()


if not _docker_ok():
    pytest.skip("docker engine not reachable", allow_module_level=True)


def _ledger_revoke(cert_path: str) -> str:
    """One openssl-ca index.txt line marking *cert_path* revoked."""
    import datetime
    from cryptography import x509
    c = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
    fmt = "%y%m%d%H%M%SZ"
    now = datetime.datetime.now(datetime.timezone.utc)
    dn = "".join(f"/{a.rfc4514_attribute_name}={a.value}" for a in c.subject)
    # openssl insists on an EVEN number of hex digits ("bad serial number length (39)"
    # otherwise); a random 159-bit serial has an odd count one time in eight, which
    # made this test fail one run in eight until the ledger line was padded as
    # openssl pads it (core/zerotrust/revocation_ledger.py does the same)
    serial = f"{c.serial_number:X}"
    serial = serial.zfill(len(serial) + len(serial) % 2)
    return "\t".join(["R", c.not_valid_after_utc.strftime(fmt), now.strftime(fmt),
                      serial, "unknown", dn]) + "\n"


def _tree(tmp: Path, port: int) -> dict:
    root = tmp / "repo"
    (root / "deployment" / "scripts").mkdir(parents=True)
    shutil.copy(REPO / "deployment" / "scripts" / "reissue_crl.sh",
                root / "deployment" / "scripts" / "reissue_crl.sh")
    # R2 FU4: the script now signs through the HSM (core/zerotrust/reissue_crl.py
    # -> ca_signer -> hsm_interface), so it needs the real core package
    for pkg in ("core", "hw_sim"):              # hw_sim/hsm_sim = the emulated token
        shutil.copytree(REPO / pkg, root / pkg,
                        ignore=shutil.ignore_patterns("__pycache__"))
    # a two-level throwaway hierarchy: load_ca refuses a self-signed "intermediate"
    pki = build_test_pki(tmp / "pki", with_intermediate=True)
    certs = root / "certs"
    (certs / "crl-db").mkdir(parents=True)
    ca = Path(pki["chain"])                     # what clients and the broker trust
    shutil.copy(pki["intermediate"], certs / "intermediate.crt")
    # R2 Step 4: reissue_crl never reads a key file and the emulated token is
    # in-process, so THIS throwaway tree provisions it at interpreter start (test
    # scaffolding in the temp copy only; production signs in the ztiot-ca-token).
    (root / "sitecustomize.py").write_text("".join(line + "\n" for line in [
        "from core.hsm import hsm_interface as _m",
        "_connect = _m.HSMInterface.connect",
        "def connect(self, *a, **k):",
        "    r = _connect(self, *a, **k)",
        "    from core.zerotrust.ca_signer import CA_HSM_LABEL, import_ca_key_once",
        "    if self.find_key(CA_HSM_LABEL) is None:",
        f"        import_ca_key_once(self, open({str(pki['intermediate_key'])!r}, 'rb').read(),",
        f"            {str(certs / 'intermediate.crt')!r}, {str(certs / 'ca-chain.crt')!r})",
        "    return r",
        "_m.HSMInterface.connect = connect"]))
    shutil.copy(ca, certs / "ca-chain.crt")
    shutil.copy(pki["crl"], certs / "crl.pem")
    (certs / "crl-db" / "index.txt").write_text(_ledger_revoke(pki["device_002_cert"]))
    (certs / "crl-db" / "crlnumber").write_text("1000\n")
    pki["ca"] = str(ca)                         # _connect trusts the chain
    bcerts = root / "config" / "mosquitto" / "certs"
    bcerts.mkdir(parents=True)
    shutil.copy(ca, bcerts / "ca.crt")
    shutil.copy(pki["gateway_cert"], bcerts / "server.crt")
    shutil.copy(pki["gateway_key"], bcerts / "server.key")
    shutil.copy(pki["crl"], bcerts / "crl.pem")       # the OLD list, staged
    for f in bcerts.iterdir():
        f.chmod(0o644)
    compose = root / "docker-compose.yml"
    compose.write_text(
        "services:\n  mosquitto:\n    image: " + IMAGE + "\n"
        f"    ports: [\"127.0.0.1:{port}:8883\"]\n    volumes:\n"
        f"      - {(REPO / 'config' / 'mosquitto' / 'mosquitto.conf').as_posix()}"
        ":/mosquitto/config/mosquitto.conf:ro\n"
        f"      - {bcerts.as_posix()}:/mosquitto/certs:ro\n")
    return {"root": root, "certs": certs, "bcerts": bcerts, "compose": compose,
            "pki": pki, "port": port}


def _started(cid: str) -> str:
    return subprocess.run(["docker", "inspect", "-f", "{{.State.StartedAt}}", cid],
                          capture_output=True, text=True).stdout.strip()


def _compose(t: dict, project: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", "-p", project, "-f", str(t["compose"]),
                           *args], capture_output=True, text=True, timeout=180)


def _labelled(project: str) -> list[str]:
    return subprocess.run(["docker", "ps", "-aq", "--filter",
                           f"label=com.docker.compose.project={project}"],
                          capture_output=True, text=True, timeout=60).stdout.split()


def _teardown(t: dict, project: str, run=subprocess.run, fallback: bool = True) -> None:
    """``down -v``; if it fails or times out, ``rm -f`` every container with the
    project label. A container left behind fails the test: a leaked broker blocked
    the R3 host pre-flight on 2026-11-02 (zt-stage-b9d956f4)."""
    try:
        ok = run(["docker", "compose", "-p", project, "-f", str(t["compose"]), "down", "-v"],
                 capture_output=True, text=True, timeout=180).returncode == 0
    except subprocess.TimeoutExpired:
        ok = False
    if not ok and fallback and (ids := _labelled(project)):
        subprocess.run(["docker", "rm", "-f", "-v", *ids], capture_output=True, timeout=120)
    left = _labelled(project)
    assert not left, f"teardown left containers for {project} (down ok={ok}): {left}"


def _planted(project: str) -> str:
    """A created (not started) container carrying the compose project label."""
    return subprocess.run(["docker", "create", "--label",
                           f"com.docker.compose.project={project}", IMAGE],
                          capture_output=True, text=True, timeout=120,
                          check=True).stdout.strip()


def _failing_down(*a, **k) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(a[0] if a else [], 1, "", "planted down failure")


def test_teardown_falls_back_when_down_fails(tmp_path: Path) -> None:
    project = f"zt-stage-{uuid.uuid4().hex[:8]}"
    _planted(project)
    _teardown({"compose": tmp_path / "none.yml"}, project, run=_failing_down)
    assert _labelled(project) == []


def test_teardown_without_fallback_reports_the_leak(tmp_path: Path) -> None:
    """Control: the fallback disabled, the planted container stays and is reported."""
    project = f"zt-stage-{uuid.uuid4().hex[:8]}"
    cid = _planted(project)
    try:
        with pytest.raises(AssertionError, match="teardown left containers"):
            _teardown({"compose": tmp_path / "none.yml"}, project,
                      run=_failing_down, fallback=False)
        assert _labelled(project) == [cid[:12]]
    finally:
        subprocess.run(["docker", "rm", "-f", cid], capture_output=True, timeout=120)


@pytest.mark.parametrize("reload", ["compose", "none"])
def test_reissue_crl_stages_atomically_and_sighups_the_broker(tmp_path: Path,
                                                               reload: str) -> None:
    """``none`` is the control: same staging, no SIGHUP -> the broker keeps the
    OLD list, so the refusal under ``compose`` is the reload, not a file watch."""
    t = _tree(tmp_path, _free_port())
    project = f"zt-stage-{uuid.uuid4().hex[:8]}"
    copy = t["bcerts"] / "crl.pem"
    old_bytes, old_ino = copy.read_bytes(), copy.stat().st_ino
    try:
        assert _compose(t, project, "up", "-d").returncode == 0
        deadline = time.time() + 30
        while "running" not in _compose(t, project, "ps", "--format",
                                        "{{.State}}").stdout:
            assert time.time() < deadline, _compose(t, project, "logs").stdout
            time.sleep(0.5)
        time.sleep(1.0)
        cid = _compose(t, project, "ps", "-q", "mosquitto").stdout.strip()
        started = _started(cid)
        pki, port = t["pki"], t["port"]
        pre1 = _connect(pki["ca"], pki["device_001_cert"], pki["device_001_key"], port, "d1")
        pre2 = _connect(pki["ca"], pki["device_002_cert"], pki["device_002_key"], port, "d2")
        assert pre1["accepted"] and pre2["accepted"], (pre1, pre2)   # old CRL: not revoked
        # the script's reload spec, pointed at THIS compose project
        env = {**__import__("os").environ, "PYTHON": sys.executable,
               "COMPOSE_PROJECT_NAME": project,
               "ZT_BROKER_RELOAD": (f"compose:{t['compose']}:mosquitto"
                                    if reload == "compose" else "none")}
        run = subprocess.run([_bash(), str(t["root"] / "deployment" / "scripts" /
                                           "reissue_crl.sh")],
                             capture_output=True, text=True, env=env, timeout=180)
        out = run.stdout + run.stderr
        assert run.returncode == 0, out
        new_auth = (t["certs"] / "crl.pem").read_bytes()
        assert new_auth != old_bytes, "reissue did not produce a new CRL"
        # byte-identical
        assert copy.read_bytes() == new_auth, out
        # atomic: a new file replaced the old one; nothing half-written left
        assert copy.stat().st_ino != old_ino, "copy rewritten in place, not replaced"
        assert not list(t["bcerts"].glob("*.tmp")), list(t["bcerts"].iterdir())
        assert ('"sent": true' in out) == (reload == "compose"), out
        post2 = _connect(pki["ca"], pki["device_002_cert"], pki["device_002_key"], port, "d2")
        post1 = _connect(pki["ca"], pki["device_001_cert"], pki["device_001_key"], port, "d1")
        logs = _compose(t, project, "logs", "--no-color").stdout
        if reload == "none":
            assert post2["accepted"], (post2, logs)        # stale list still served
            return
        assert post2["accepted"] is False and post2["layer"] != "mqtt", (post2, logs)
        assert post1["accepted"], (post1, logs)
        assert _started(cid) == started, "broker restarted: that is not a reload"
    finally:
        _teardown(t, project)
