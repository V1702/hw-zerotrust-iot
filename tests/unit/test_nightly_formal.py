"""C-03: the nightly formal collector. Synthetic formal_r3.json only (no tools, no Docker)."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/ci"))
import nightly_formal as nf  # noqa: E402

TRACE = {"b": ["t.vcd"]}


def _p1_cover_lines():
    props = (ROOT / "vlsi/r3/formal/r3_props.sv").read_text().splitlines()
    return [str(i + 1) for i, ln in enumerate(props) if "// P1 cover (" in ln]


def _cone(passed, after=None):
    return {"pass": passed, "secrets_in_read_cone_before_cut": {"s": 1},
            "secrets_in_read_cone_after_cut": after or {"s": 0}, "declassified_cut_points": {"c": 1}}


def _fail(task, key=None):
    return {"tasks": {task: "FAIL"}, "counterexample_traces": {task: ["t.vcd"]}, **(key or {})}


def good_set():
    """What a healthy nightly produces: none all-PASS, every mutant caught by its own rule."""
    tasks = {t: "PASS" for t in "p1 k1 p3 k3 p5 k5 p6 k6 p4 k4 p7 k7 p1k eq pd p9".split()}
    cov = {n: {"expected": 2, "reached": 2, "unreached": 0, "step_by_line": {ln: 3 for ln in _p1_cover_lines()}}
           for n in ("cover", "cover6", "eqcov", "pdcov", "fdcov")}
    s = {"none": {"tasks": tasks, "covers": cov, "P2": _cone(True), "P2F": _cone(True),
                  "P1path": {"pass": True, "sat_pass": True, "extra": [], "cone_sources": ["u_sha.hash", "zeroize_aes"]}}}
    for m in ("zeroize_removed", "zeroize_alarm_off"):
        s[m] = {"tasks": {"p1k": "FAIL", "b1": "FAIL"}, "counterexample_traces": {"b1": ["t.vcd"]}}
    for m in ("third_writer", "const_writer"):
        s[m] = {"P1path": {"pass": False, "sat_pass": False, "extra": []}}
    s["output_in_alarm"] = _fail("b6")
    s["key_guard_off"] = {"P2": _cone(False, {"s": 1})}
    s["real_rnd_exposed"] = {"P2": _cone(False, {"real_rnd": 1})}
    s["dummies_live"] = {"P2": _cone(False, {"u_aes.dummies": 1})}
    for m in ("diag_gate_drop", "status_ungate"):
        s[m] = _fail("p7")
    for m in ("diag_close_drop", "diag_mask_drop"):
        s[m] = _fail("b7")
    for m, t in (("uncal_trusted", "p3"), ("out_open_uncal", "p3"), ("out_open_no_con", "p3"),
                 ("per_op_gate_drop", "b6"), ("eq_cmoff_change", "eq"), ("op_hold_drop", "pd"),
                 ("no_switch_clear", "pd"), ("margin_late_clear", "p9")):
        s[m] = _fail(t)
    s["ev_exposed"] = {"P2F": _cone(False, {"ev_d": 1})}
    for m in ("vec_exposed", "cut_drop_direct"):
        s[m] = {"P2F": _cone(False, {"vec": 1})}
    s["encryptor_bypass"] = {"P2F": _cone(False, {"x": 1})}
    return s


def write(tmp_path, results, skip=()):
    for m, r in results.items():
        if m not in skip:
            (tmp_path / f"{m}.json").write_text(json.dumps(r))
    return tmp_path


def verdict(tmp_path):
    return nf.failed(nf.evaluate(tmp_path))


def test_mutant_list_is_the_verify_batch_list():
    assert nf.mutants()[0] == "none" and len(nf.mutants()) == 25
    assert set(good_set()) == set(nf.mutants())


def test_accepts_healthy_set(tmp_path):
    assert verdict(write(tmp_path, good_set())) == []


def test_rejects_failed_proof_on_unmutated_rtl(tmp_path):
    s = good_set(); s["none"]["tasks"]["p3"] = "FAIL"
    assert any(l["name"] == "formal_P3_unbounded" for l in verdict(write(tmp_path, s)))


def test_rejects_timeout_on_unmutated_rtl(tmp_path):
    s = good_set(); s["none"]["tasks"]["p6"] = "TIMEOUT"
    assert verdict(write(tmp_path, s))


def test_rejects_mutant_that_survives(tmp_path):
    s = good_set(); s["diag_gate_drop"]["tasks"]["p7"] = "PASS"
    assert any(l["name"] == "formal_mutation_diag_gate_drop_P7_cex" for l in verdict(write(tmp_path, s)))


def test_rejects_mutant_with_no_counterexample_trace(tmp_path):
    s = good_set(); s["zeroize_removed"]["counterexample_traces"] = {}
    assert verdict(write(tmp_path, s))


def test_rejects_vacuous_cover(tmp_path):
    s = good_set(); s["none"]["covers"]["cover6"]["unreached"] = 1
    assert any(l["name"] == "formal_vacuity_covers" for l in verdict(write(tmp_path, s)))


def test_rejects_missing_mutant_file(tmp_path):
    bad = verdict(write(tmp_path, good_set(), skip=("op_hold_drop",)))
    assert any(l["name"] == "run_op_hold_drop" for l in bad)


def test_rejects_unreadable_mutant_file(tmp_path):
    write(tmp_path, good_set())
    (tmp_path / "ev_exposed.json").write_text("{not json")
    assert any(l["name"] == "run_ev_exposed" for l in verdict(tmp_path))


def test_guard_disabled_lets_every_bad_set_through(tmp_path, monkeypatch):
    """Control: the rejection tests above are only meaningful because the guard is what rejects."""
    s = good_set(); s["none"]["tasks"]["p3"] = "FAIL"
    write(tmp_path, s, skip=("op_hold_drop",))
    assert verdict(tmp_path)
    monkeypatch.setattr(nf, "failed", lambda lines: [])
    assert nf.failed(nf.evaluate(tmp_path)) == []


def test_cli_exit_codes_and_report(tmp_path):
    write(tmp_path, good_set())
    run = lambda: subprocess.run([sys.executable, str(ROOT / "scripts/ci/nightly_formal.py"), "--dir", str(tmp_path)],
                                 capture_output=True, text=True)
    ok = run()
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert json.loads((tmp_path / "report.json").read_text())["failed"] == []
    (tmp_path / "none.json").unlink()
    assert run().returncode == 1
    assert json.loads((tmp_path / "report.json").read_text())["failed"]


def test_timing_is_reported(tmp_path):
    write(tmp_path, good_set())
    (tmp_path / "none.secs").write_text("100")
    (tmp_path / "ev_exposed.secs").write_text("20")
    assert nf.timing(tmp_path) == {"total_secs": 120, "per_run": {"none": 100, "ev_exposed": 20}}


# ---- sharding: the matrix runs the mutations in N jobs; together they must be exactly the full list ----
def _shards(n):
    return [nf.shard(i, n) for i in range(n)]


def test_shards_cover_every_mutation_exactly_once():
    for n in (1, 2, 3, 4):
        flat = [m for s in _shards(n) for m in s]
        assert sorted(flat) == sorted(nf.mutants()) and len(flat) == len(set(flat))


def test_shards_are_balanced_by_recorded_seconds():
    dur = json.loads((ROOT / "scripts/ci/nightly-formal-durations.json").read_text())
    loads = [sum(dur.get(m, nf.DEFAULT_SECS) for m in s) for s in _shards(3)]
    assert max(loads) <= max(dur.values()) + 60  # the slowest mutation alone sets the floor; nothing queues behind it


def test_cli_shard_prints_that_shards_mutations():
    r = subprocess.run([sys.executable, str(ROOT / "scripts/ci/nightly_formal.py"), "--shard", "1/3"],
                       capture_output=True, text=True, check=True)
    assert r.stdout.split() == nf.shard(1, 3)


def test_cli_rejects_a_bad_shard():
    for bad in ("3/3", "0/0", "x"):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/ci/nightly_formal.py"), "--shard", bad], capture_output=True, text=True)
        assert r.returncode != 0 and not r.stdout.strip()
