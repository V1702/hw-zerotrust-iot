"""Workstream D5 — backup/restore round-trip and the manifest guard.

The contract under test: restore verifies the ENTIRE manifest before writing
anything. A partially applied restore of a model set leaves the deployed
detector as a mix of two builds with nothing downstream saying so.

These tests drive the real PowerShell script against a throwaway repo tree, so
what is verified is the shipped script rather than a Python re-implementation.
"""
import hashlib
import json
import os
import shutil
import subprocess

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(REPO_ROOT, "deployment", "scripts", "backup_restore.ps1")

V1_MD5 = "9A2F8F4B8F077E65AD695253A8FC908A"

pytestmark = pytest.mark.skipif(
    shutil.which("powershell") is None and shutil.which("pwsh") is None,
    reason="PowerShell not available")


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _run(args, cwd=None):
    shell = shutil.which("powershell") or shutil.which("pwsh")
    return subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", SCRIPT, *args],
        cwd=cwd or REPO_ROOT, capture_output=True, text=True, timeout=300)


@pytest.fixture
def fake_repo(tmp_path):
    """A miniature repo tree with the directory layout the script expects."""
    root = tmp_path / "repo"
    (root / "models" / "trained").mkdir(parents=True)
    (root / "certs").mkdir(parents=True)
    (root / "vlsi" / "reports").mkdir(parents=True)
    (root / "deployment" / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, root / "deployment" / "scripts" / "backup_restore.ps1")

    (root / "models" / "trained" / "model_a.bin").write_bytes(b"weights-A")
    (root / "models" / "trained" / "model_b.bin").write_bytes(b"weights-B")
    (root / "certs" / "ca.crt").write_bytes(b"-----CERT-----")
    (root / "vlsi" / "reports" / "run_calib.json").write_text('{"scale": 1.0}')
    return root


def _script_in(root):
    return str(root / "deployment" / "scripts" / "backup_restore.ps1")


def _run_in(root, args):
    shell = shutil.which("powershell") or shutil.which("pwsh")
    return subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", _script_in(root), *args],
        cwd=str(root), capture_output=True, text=True, timeout=300)


def _latest_backup(backup_root):
    entries = sorted(os.listdir(backup_root))
    assert entries, "no backup directory was created"
    return os.path.join(backup_root, entries[-1])


# --------------------------------------------------------------------------- #
# Backup
# --------------------------------------------------------------------------- #
@pytest.mark.host_only("backup_restore.ps1 is a Windows deployment script; under pwsh on Linux its manifest paths gain a leading '/'")
def test_backup_writes_a_manifest_with_an_md5_per_file(fake_repo, tmp_path):
    backups = tmp_path / "backups"
    proc = _run_in(fake_repo, ["-Action", "backup", "-BackupRoot", str(backups)])
    assert proc.returncode == 0, proc.stdout + proc.stderr

    snapshot = _latest_backup(str(backups))
    manifest = json.loads(open(os.path.join(snapshot, "manifest.json"),
                               encoding="utf-8-sig").read())
    assert manifest["count"] == 4, manifest
    paths = {e["path"] for e in manifest["files"]}
    assert "models/trained/model_a.bin" in paths
    assert "certs/ca.crt" in paths
    assert "vlsi/reports/run_calib.json" in paths
    for entry in manifest["files"]:
        assert len(entry["md5"]) == 32


def test_verify_passes_on_a_fresh_backup(fake_repo, tmp_path):
    backups = tmp_path / "backups"
    _run_in(fake_repo, ["-Action", "backup", "-BackupRoot", str(backups)])
    snapshot = _latest_backup(str(backups))
    proc = _run_in(fake_repo, ["-Action", "verify", "-BackupPath", snapshot])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "manifest OK" in proc.stdout


# --------------------------------------------------------------------------- #
# Round-trip — the gate
# --------------------------------------------------------------------------- #
def test_backup_restore_round_trips_md5_identical(fake_repo, tmp_path):
    backups = tmp_path / "backups"
    _run_in(fake_repo, ["-Action", "backup", "-BackupRoot", str(backups)])
    snapshot = _latest_backup(str(backups))

    originals = {p: _md5(str(fake_repo / p)) for p in (
        "models/trained/model_a.bin", "models/trained/model_b.bin",
        "certs/ca.crt", "vlsi/reports/run_calib.json")}

    # Corrupt every file in the working tree.
    for rel in originals:
        (fake_repo / rel).write_bytes(b"CORRUPTED")

    proc = _run_in(fake_repo, ["-Action", "restore", "-BackupPath", snapshot, "-Force"])
    assert proc.returncode == 0, proc.stdout + proc.stderr

    for rel, expected in originals.items():
        assert _md5(str(fake_repo / rel)) == expected, rel


def test_restore_without_force_changes_nothing(fake_repo, tmp_path):
    backups = tmp_path / "backups"
    _run_in(fake_repo, ["-Action", "backup", "-BackupRoot", str(backups)])
    snapshot = _latest_backup(str(backups))

    (fake_repo / "models" / "trained" / "model_a.bin").write_bytes(b"LOCAL-EDIT")
    proc = _run_in(fake_repo, ["-Action", "restore", "-BackupPath", snapshot])
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert (fake_repo / "models" / "trained" / "model_a.bin").read_bytes() == b"LOCAL-EDIT"


# --------------------------------------------------------------------------- #
# The guard: verify BEFORE writing
# --------------------------------------------------------------------------- #
def test_restore_refuses_and_writes_nothing_when_the_snapshot_is_corrupt(
        fake_repo, tmp_path):
    """The load-bearing test: a bad snapshot must not be applied at all --
    not even the files that would have verified."""
    backups = tmp_path / "backups"
    _run_in(fake_repo, ["-Action", "backup", "-BackupRoot", str(backups)])
    snapshot = _latest_backup(str(backups))

    # Corrupt ONE file inside the backup, leaving the manifest untouched.
    tampered = os.path.join(snapshot, "models", "trained", "model_b.bin")
    with open(tampered, "wb") as fh:
        fh.write(b"TAMPERED")

    marker = b"UNTOUCHED-WORKING-COPY"
    for rel in ("models/trained/model_a.bin", "models/trained/model_b.bin",
                "certs/ca.crt"):
        (fake_repo / rel).write_bytes(marker)

    proc = _run_in(fake_repo, ["-Action", "restore", "-BackupPath", snapshot, "-Force"])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "REFUSING TO RESTORE" in proc.stdout

    # Nothing was written -- including model_a, which WOULD have verified.
    for rel in ("models/trained/model_a.bin", "models/trained/model_b.bin",
                "certs/ca.crt"):
        assert (fake_repo / rel).read_bytes() == marker, rel


def test_restore_refuses_a_missing_file(fake_repo, tmp_path):
    backups = tmp_path / "backups"
    _run_in(fake_repo, ["-Action", "backup", "-BackupRoot", str(backups)])
    snapshot = _latest_backup(str(backups))
    os.remove(os.path.join(snapshot, "certs", "ca.crt"))

    proc = _run_in(fake_repo, ["-Action", "restore", "-BackupPath", snapshot, "-Force"])
    assert proc.returncode == 1
    assert "MISSING" in proc.stdout


def test_restore_refuses_a_snapshot_with_no_manifest(fake_repo, tmp_path):
    backups = tmp_path / "backups"
    _run_in(fake_repo, ["-Action", "backup", "-BackupRoot", str(backups)])
    snapshot = _latest_backup(str(backups))
    os.remove(os.path.join(snapshot, "manifest.json"))

    proc = _run_in(fake_repo, ["-Action", "restore", "-BackupPath", snapshot, "-Force"])
    assert proc.returncode != 0
    assert "manifest" in (proc.stdout + proc.stderr).lower()


# --------------------------------------------------------------------------- #
# Invariant 4 — the v1 rollback artefact
# --------------------------------------------------------------------------- #
def test_restore_refuses_a_v1_artefact_with_the_wrong_md5(fake_repo, tmp_path):
    """zerotrust_ai_v1.h5 is the permanent rollback target. Even a
    self-consistent manifest must not be allowed to replace it with
    something else."""
    (fake_repo / "models" / "trained" / "zerotrust_ai_v1.h5").write_bytes(b"NOT-THE-REAL-V1")
    backups = tmp_path / "backups"
    _run_in(fake_repo, ["-Action", "backup", "-BackupRoot", str(backups)])
    snapshot = _latest_backup(str(backups))

    # The manifest is internally consistent -- the md5 simply is not v1's.
    proc = _run_in(fake_repo, ["-Action", "verify", "-BackupPath", snapshot])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "FROZEN" in proc.stdout
    assert V1_MD5 in proc.stdout

    proc = _run_in(fake_repo, ["-Action", "restore", "-BackupPath", snapshot, "-Force"])
    assert proc.returncode == 1
    assert "REFUSING TO RESTORE" in proc.stdout


def test_the_script_hardcodes_the_v1_md5():
    text = open(SCRIPT, encoding="utf-8").read()
    assert V1_MD5 in text
    assert "zerotrust_ai_v1.h5" in text
