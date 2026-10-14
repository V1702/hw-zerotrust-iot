"""A docker CLI outage mid-campaign must abort (EX_TEMPFAIL), not be scored as a failed point.

At c701707 the first final batch saw `docker compose` vanish mid-run ("unknown shorthand
flag: 'f' in -f", rc 125); 63 of 74 points were recorded as ordinary failures and the
stage was marked done, so a resume would never have redone it.
"""
import subprocess

from deployment.r2 import run_powerloss_e2e as r


def cp(rc: int, err: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["docker"], rc, "", err)


def test_compose_plugin_missing_is_infra():
    assert r.docker_cli_down(cp(125, "unknown shorthand flag: 'f' in -f"))
    assert r.docker_cli_down(cp(125, "error during connect: open //./pipe/docker_engine"))


def test_a_real_point_failure_is_not_infra():
    assert not r.docker_cli_down(cp(1, "verify: broker accepted a revoked cert"))
    assert not r.docker_cli_down(cp(0, ""))


def test_batch_aborts_on_infra_rc_without_marking_done():
    s = open("deployment/r2/final_batch_r4.sh", encoding="utf-8").read()
    assert "75|125|127)" in s and "NOT marked done" in s
    for step in ("4_build", "4_validate", "4_on", "4_mut"):
        assert f"todo {step}" in s and f"end_ {step}" in s
