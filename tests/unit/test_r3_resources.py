"""L-06: verify_r3.stage_resources. Every rule: the good build passes, one bad value fails, and the same bad value
passes once that rule alone is disabled (so it is that rule that caught it)."""
import hashlib
import json
import sys

import pytest

import verify_r3 as V

HEAD = "a" * 40
XING = "ring|class|from|to|worst_startpoint|worst_endpoint|exception|requirement_ns|slack_ns"
REPORTS = ("timing_summary", "utilization", "utilization_hier", "drc", "clock_interaction", "methodology", "bus_skew",
           "exceptions_ignored")
CLASSES = ("bin_to_gray", "snap_to_srd", "ack", "request", "count_gate")


def xing_rows():
    return [[str(i), c, "f", "t", "s", "e", "MaxDelay Path 5.000ns -datapath_only", "5.000", "1.2"] for i in range(17) for c in CLASSES]


def ring_rows():
    return [[str(i), str(j), f"SLICE_X{i}Y{j}", "SLICEL.A6LUT", "L0@A6", "SLICE_X1Y1/A6", "{ r }"] for i in range(17) for j in range(3)]


def write(b, v, build=None, prov=None, xing=None, ring=None, dcp=None):
    bit = f"bits {v}".encode()
    (b / f"r3_{v}.bit").write_bytes(bit)
    d = {"wns_ns": 1.0, "whs_ns": 0.01, "slice_luts": 21000, "slice_registers": 20000, "block_ram_tile": 0, "dsps": 19,
         "ro_loc_locked": True, "ro_loop_cells": 68, "ro_loop_cells_loc_fixed": 68, "ro_loop_luts": 51,
         "ro_loop_luts_match": 51, "ro_loop_pins": 68, "ro_loop_pins_match": 68, "ro_loop_routes_fixed": 12,
         "ro_loop_routes_match": 12, "xing_paths": 85, "xing_paths_ok": 85, "xing_exceptions_ignored": 0,
         "bus_skew_violated": 0, "bus_skew_met": 476} | (build or {})
    (b / f"r3_{v}_build.json").write_text(json.dumps(d))
    (b / f"r3_{v}_routed.dcp").write_bytes(f"dcp {v}".encode() if dcp is None else dcp)
    for r in REPORTS:
        (b / f"r3_{v}_{r}.rpt").write_text(f"{r} {v}\n")
    p = {"bitstream_sha256": hashlib.sha256(bit).hexdigest(), "git_head": HEAD, "dirty": False} | (prov or {})
    (b / f"r3_{v}.bit.provenance.json").write_text(json.dumps(p))
    (b / f"r3_{v}_xing_classes.txt").write_text("\n".join([XING, *("|".join(r) for r in xing or xing_rows())]) + "\n")
    (b / f"r3_{v}_ring_loops.txt").write_text(
        "\n".join(["ring|net|loc|bel|pins|loads|route", *("|".join(r) for r in ring or ring_rows())]) + "\n")


@pytest.fixture
def stage(tmp_path, monkeypatch):
    (tmp_path / "build").mkdir()
    monkeypatch.setattr(V, "R3", tmp_path)
    monkeypatch.setattr(V, "git", lambda *a: HEAD)
    for v in V.VARIANTS:
        write(tmp_path / "build", v)

    def run():
        raw = tmp_path / "raw"
        raw.mkdir(exist_ok=True)
        return {x["name"]: x["verdict"] for x in V.stage_resources(raw)}
    run.build = tmp_path / "build"
    return run


def row(rows, col, value):
    rows[7][col] = value
    return rows


BUILDS, LOOPS, XINGS = "post_route_builds_all_variants", "puf_ring_loops_locked_all_variants", "ro_crossings_constrained_all_variants"
CASES = [
    (BUILDS, "BUILD_RULES", "wns", {"build": {"wns_ns": -0.001}}),
    (BUILDS, "BUILD_RULES", "whs", {"build": {"whs_ns": -0.001}}),
    (BUILDS, "BUILD_RULES", "luts", {"build": {"slice_luts": 24451}}),
    (BUILDS, "BUILD_RULES", "bitstream_hash", {"prov": {"bitstream_sha256": "0" * 64}}),
    (BUILDS, "BUILD_RULES", "built_at_head", {"prov": {"git_head": "b" * 40}}),
    (BUILDS, "BUILD_RULES", "built_clean", {"prov": {"dirty": True}}),
    (BUILDS, "BUILD_RULES", "checkpoint", {"dcp": b""}),
    (LOOPS, "LOOP_RULES", "cells_fixed", {"build": {"ro_loop_cells_loc_fixed": 67}}),
    (LOOPS, "LOOP_RULES", "lut_count", {"build": {"ro_loop_luts": 48}}),
    (LOOPS, "LOOP_RULES", "luts_match", {"build": {"ro_loop_luts_match": 50}}),
    (LOOPS, "LOOP_RULES", "pins_match", {"build": {"ro_loop_pins_match": 67}}),
    (LOOPS, "LOOP_RULES", "routes_match", {"build": {"ro_loop_routes_match": 11}}),
    (XINGS, "XING_RULES", "count", {"build": {"xing_paths": 84}}),
    (XINGS, "XING_RULES", "count_ok", {"build": {"xing_paths_ok": 84}}),
    (XINGS, "XING_RULES", "ignored", {"build": {"xing_exceptions_ignored": 1}}),
    (XINGS, "XING_RULES", "skew_violated", {"build": {"bus_skew_violated": 1}}),
    (XINGS, "XING_RULES", "skew_met", {"build": {"bus_skew_met": 0}}),
    (XINGS, "XING_RULES", "rows", {"xing": xing_rows()[:-1]}),
    (XINGS, "XING_RULES", "rows_fields", {"xing": row(xing_rows(), 5, "")}),
    (XINGS, "XING_RULES", "rows_exception", {"xing": row(xing_rows(), 6, "False Path")}),
    (XINGS, "XING_RULES", "rows_slack", {"xing": row(xing_rows(), 8, "-0.001")}),
    (XINGS, "XING_RULES", "rows_requirement", {"xing": row(xing_rows(), 7, "none")}),
]


def test_every_rule_has_a_case():
    assert {(t, r) for _, t, r, _ in CASES} == {(t, r) for t in ("BUILD_RULES", "LOOP_RULES", "XING_RULES") for r in getattr(V, t)}


def test_good_builds_pass_every_line(stage):
    got = stage()
    assert set(got.values()) == {"PASS"}, got


@pytest.mark.parametrize("variant", V.VARIANTS)
@pytest.mark.parametrize("name,table,rule,bad", CASES, ids=[c[2] for c in CASES])
def test_bad_value_fails_and_passes_only_with_its_rule_disabled(stage, monkeypatch, name, table, rule, bad, variant):
    write(stage.build, variant, **bad)
    assert stage()[name] == "FAIL"
    monkeypatch.setattr(V, table, {k: f for k, f in getattr(V, table).items() if k != rule})
    assert stage()[name] == "PASS"


@pytest.mark.parametrize("variant", ("enrol", "keyleak"))
def test_missing_variant_fails(stage, variant):
    (stage.build / f"r3_{variant}_build.json").unlink()
    got = stage()
    assert {got[n] for n in (BUILDS, LOOPS, XINGS, "ring_loops_identical_all_variants")} == {"FAIL"}


@pytest.mark.parametrize("variant", ("enrol", "keyleak"))
@pytest.mark.parametrize("col", range(2, 7))
def test_ring_comparison_sees_each_field(stage, monkeypatch, variant, col):
    write(stage.build, variant, ring=row(ring_rows(), col, "other"))
    assert stage()["ring_loops_identical_all_variants"] == "FAIL"
    monkeypatch.setattr(V, "ring_diff", lambda a, b: [])
    assert stage()["ring_loops_identical_all_variants"] == "PASS"


def test_ring_comparison_rejects_a_short_or_blank_table():
    good = [dict(zip(("ring", "net", "loc", "bel", "pins", "loads", "route"), r)) for r in ring_rows()]
    assert V.ring_diff(good, good) == []
    assert V.ring_diff(good[:-1], good[:-1]) == ["incomplete table"]
    blank = [dict(good[0], route="")] + good[1:]
    assert V.ring_diff(blank, blank) == ["incomplete table"]


@pytest.mark.parametrize("variant", V.VARIANTS)
def test_unknown_ring_does_not_stand_in_for_a_class(stage, monkeypatch, variant):
    rows = xing_rows()
    assert rows[-1][:2] == ["16", "count_gate"]
    rows[-1][0] = "17"
    write(stage.build, variant, xing=rows)
    assert stage()[XINGS] == "FAIL"
    monkeypatch.setattr(V, "XING_RULES", {k: f for k, f in V.XING_RULES.items() if k != "rows"})
    assert stage()[XINGS] == "PASS"


def drop_column(p, col):
    rows = [x.split("|") for x in p.read_text().splitlines()]
    i = rows[0].index(col)
    p.write_text("\n".join("|".join(r[:i] + r[i + 1:]) for r in rows) + "\n")


@pytest.mark.parametrize("col", ("loc", "bel", "pins", "loads", "route"))
def test_ring_column_missing_from_every_variant_fails(stage, monkeypatch, col):
    for v in V.VARIANTS:
        drop_column(stage.build / f"r3_{v}_ring_loops.txt", col)
    assert stage()["ring_loops_identical_all_variants"] == "FAIL"
    monkeypatch.setattr(V, "RING_COLS", V.RING_COLS - {col})
    assert stage()["ring_loops_identical_all_variants"] == "PASS"


@pytest.mark.parametrize("col", ("from", "to", "worst_startpoint", "worst_endpoint", "requirement_ns"))
def test_crossing_column_missing_fails(stage, monkeypatch, col):
    drop_column(stage.build / "r3_enrol_xing_classes.txt", col)
    assert stage()[XINGS] == "FAIL"
    off = "rows_requirement" if col == "requirement_ns" else None      # that column has a rule of its own too
    monkeypatch.setattr(V, "XING_RULES", {k: f for k, f in V.XING_RULES.items() if k not in ("rows_fields", off)})
    assert stage()[XINGS] == "PASS"


@pytest.mark.parametrize("variant", V.VARIANTS)
@pytest.mark.parametrize("name", [f"{r}.rpt" for r in REPORTS] + ["ring_loops.txt", "xing_classes.txt"])
def test_one_missing_or_empty_report_fails(stage, monkeypatch, name, variant):
    p = stage.build / f"r3_{variant}_{name}"
    rest = tuple(x for x in V.REPORT_FILES if x != name)
    p.write_text("")
    assert stage()["post_route_reports_committed"] == "FAIL"
    p.unlink()
    assert stage()["post_route_reports_committed"] == "FAIL"
    monkeypatch.setattr(V, "REPORT_FILES", rest)
    (stage.build.parent / "raw" / p.name).unlink(missing_ok=True)
    assert stage()["post_route_reports_committed"] == "PASS"


@pytest.mark.parametrize("variant", V.VARIANTS)
def test_missing_checkpoint_fails(stage, monkeypatch, variant):
    (stage.build / f"r3_{variant}_routed.dcp").unlink()
    assert stage()[BUILDS] == "FAIL"
    monkeypatch.setattr(V, "BUILD_RULES", {k: f for k, f in V.BUILD_RULES.items() if k != "checkpoint"})
    assert stage()[BUILDS] == "PASS"


INPUTS = "post_route_inputs_readable"


def edit(p, old, new):
    t = p.read_text()
    assert old in t
    p.write_text(t.replace(old, new, 1))


BAD_INPUTS = {     # id: (file, how it is broken, the line that must fail besides INPUTS)
    "xing_empty": ("xing_classes.txt", lambda p: p.write_text(""), XINGS),
    "xing_short_row": ("xing_classes.txt", lambda p: edit(p, "|5.000|1.2", ""), XINGS),
    "xing_header": ("xing_classes.txt", lambda p: edit(p, "ring|", "rung|"), XINGS),
    "xing_missing": ("xing_classes.txt", lambda p: p.unlink(), XINGS),
    "ring_empty": ("ring_loops.txt", lambda p: p.write_text(""), "ring_loops_identical_all_variants"),
    "ring_short_row": ("ring_loops.txt", lambda p: edit(p, "|{ r }", ""), "ring_loops_identical_all_variants"),
    "ring_header": ("ring_loops.txt", lambda p: edit(p, "ring|", "rung|"), "ring_loops_identical_all_variants"),
    "ring_not_text": ("ring_loops.txt", lambda p: p.write_bytes(b"\xff\xfe\x00"), "ring_loops_identical_all_variants"),
    "ring_missing": ("ring_loops.txt", lambda p: p.unlink(), "ring_loops_identical_all_variants"),
    "build_truncated": ("build.json", lambda p: p.write_text('{"wns_ns": 1.0'), BUILDS),
    "build_not_object": ("build.json", lambda p: p.write_text("[]"), BUILDS),
    "build_missing": ("build.json", lambda p: p.unlink(), BUILDS),
    "provenance_empty": ("provenance", lambda p: p.write_text(""), BUILDS),
    "provenance_missing": ("provenance", lambda p: p.unlink(), BUILDS),
}


def bad_input(build, variant, case):
    f, spoil, name = BAD_INPUTS[case]
    p = build / (f"r3_{variant}.bit.provenance.json" if f == "provenance" else f"r3_{variant}_{f}")
    spoil(p)
    return p.name, name


@pytest.mark.parametrize("variant", V.VARIANTS)
@pytest.mark.parametrize("case", BAD_INPUTS)
def test_unreadable_input_is_a_fail_that_names_variant_and_file(stage, tmp_path, variant, case):
    file, name = bad_input(stage.build, variant, case)
    (tmp_path / "raw").mkdir()
    got = {x["name"]: x for x in V.stage_resources(tmp_path / "raw")}
    assert got[INPUTS]["verdict"] == got[name]["verdict"] == "FAIL"
    assert list(got[INPUTS]["actual"]) == [variant] and list(got[INPUTS]["actual"][variant]) == [file]


@pytest.mark.parametrize("field,name", [("slice_luts", "post_route_LUT"), ("slice_registers", "post_route_FF"),
                                        ("block_ram_tile", "post_route_BRAM36"), ("dsps", "post_route_DSP"),
                                        ("wns_ns", "post_route_timing"), ("ro_loc_locked", "puf_ring_placement_locked")])
def test_field_missing_from_prod_fails_its_line(stage, field, name):
    p = stage.build / "r3_prod_build.json"
    d = json.loads(p.read_text())
    del d[field]
    p.write_text(json.dumps(d))
    assert stage()[name] == "FAIL"


def test_no_build_at_all_is_not_done(stage):
    for v in V.VARIANTS:
        (stage.build / f"r3_{v}_build.json").unlink()
    assert stage() == {"post_route_resources": "NOT-DONE"}


def run_main(tmp_path, monkeypatch):
    """verify_r3.py --stages resources: (exit code, lines by name) of the one summary, whose stamp must be valid."""
    monkeypatch.setattr(V, "REPO", tmp_path)
    monkeypatch.setattr(V.EV, "head", lambda: HEAD)
    monkeypatch.setattr(V.EV, "clean", lambda: True)
    monkeypatch.setattr(sys, "argv", ["verify_r3.py", "--stages", "resources"])
    rc = V.main()
    (out,) = (tmp_path / "results" / "r3").glob("*.json")
    d = json.loads(out.read_text())
    got = {x["name"]: x for x in d["lines"]}
    assert d["overall"] == {0: "PASS", 1: "FAIL"}[rc] and d["evidence"]["git_sha"] == HEAD
    assert got["evidence_stamped_and_validated"]["verdict"] == got["evidence_stale_file_fails_validator"]["verdict"] == "PASS"
    return rc, got


def test_good_batch_is_stamped_pass(stage, tmp_path, monkeypatch):
    assert run_main(tmp_path, monkeypatch)[0] == 0


@pytest.mark.parametrize("case", ("xing_empty", "ring_empty", "xing_short_row", "ring_header", "build_truncated"))
def test_failed_batch_is_stamped(stage, tmp_path, monkeypatch, case):
    """main() writes the batch as OVERALL FAIL, with the evidence stamp valid, instead of aborting."""
    bad_input(stage.build, "enrol", case)
    rc, got = run_main(tmp_path, monkeypatch)
    assert rc == 1 and got[INPUTS]["verdict"] == "FAIL"


def test_missing_bitstream_does_not_match_a_null_provenance_hash(stage):
    write(stage.build, "enrol", prov={"bitstream_sha256": None})
    (stage.build / "r3_enrol.bit").unlink()
    assert stage()[BUILDS] == "FAIL"


@pytest.mark.parametrize("value", (False, None, "x", -1))
def test_placement_lock_must_be_true(stage, value):
    write(stage.build, "prod", build={"ro_loc_locked": value})
    assert stage()["puf_ring_placement_locked"] == "FAIL"


@pytest.mark.parametrize("variant", V.VARIANTS)
@pytest.mark.parametrize("name,fails", [("_xing_classes.txt", INPUTS), ("_ring_loops.txt", INPUTS), ("_build.json", INPUTS),
                                        (".bit.provenance.json", INPUTS), (".bit", BUILDS), ("_routed.dcp", BUILDS),
                                        ("_drc.rpt", "post_route_reports_committed")])
def test_unreadable_file_is_a_stamped_fail(stage, tmp_path, monkeypatch, name, fails, variant):
    """A directory at the path: it exists, and reading it raises OSError."""
    p = stage.build / f"r3_{variant}{name}"
    p.unlink()
    p.mkdir()
    (p / "x").write_text("x")       # so st_size is not 0 everywhere
    rc, got = run_main(tmp_path, monkeypatch)
    assert rc == 1 and got[fails]["verdict"] == "FAIL"
    assert (variant if fails == BUILDS else p.name) in json.dumps(got[fails]["actual"])


def add_column(p, name):
    head, *rows = p.read_text().splitlines()
    p.write_text("\n".join([f"{head}|{name}", *(f"{r}|z" for r in rows)]) + "\n")


@pytest.mark.parametrize("variant", V.VARIANTS)
@pytest.mark.parametrize("column", ("extra", "ring"))       # "ring": a duplicate
@pytest.mark.parametrize("name", ("ring_loops.txt", "xing_classes.txt"))
def test_unexpected_column_is_a_stamped_fail(stage, tmp_path, monkeypatch, name, column, variant):
    add_column(stage.build / f"r3_{variant}_{name}", column)
    rc, got = run_main(tmp_path, monkeypatch)
    assert rc == 1 and list(got[INPUTS]["actual"]) == [variant]
    assert column in got[INPUTS]["actual"][variant][f"r3_{variant}_{name}"]


def test_ring_comparison_rejects_an_extra_column_on_either_side():
    good = [dict(zip(("ring", "net", "loc", "bel", "pins", "loads", "route"), r)) for r in ring_rows()]
    extra = [r | {"extra": "z"} for r in good]
    assert V.ring_diff(extra, good) == V.ring_diff(good, extra) == V.ring_diff(extra, extra) == ["incomplete table"]


MEASURED = ("wns_ns", "whs_ns", "slice_luts", "slice_registers", "block_ram_tile", "dsps", "ro_loop_cells",
            "ro_loop_cells_loc_fixed", "ro_loop_luts", "ro_loop_luts_match", "ro_loop_pins", "ro_loop_pins_match",
            "ro_loop_routes_fixed", "ro_loop_routes_match", "xing_paths", "xing_paths_ok", "xing_exceptions_ignored",
            "bus_skew_violated", "bus_skew_met")


@pytest.mark.parametrize("variant", V.VARIANTS)
@pytest.mark.parametrize("field", MEASURED)
def test_wrong_typed_measurement_fails_and_names_the_field(stage, tmp_path, variant, field):
    (tmp_path / "raw").mkdir()
    for value in (True, False, "1", None, [], float("inf"), float("nan")):
        write(stage.build, variant, build={field: value})
        got = {x["name"]: x for x in V.stage_resources(tmp_path / "raw")}
        assert got[INPUTS]["verdict"] == "FAIL", value
        assert list(got[INPUTS]["actual"]) == [variant] and field in json.dumps(got[INPUTS]["actual"]), value


@pytest.mark.parametrize("variant", V.VARIANTS)
@pytest.mark.parametrize("value", (None, 1, "true"))
def test_lock_flag_must_be_a_boolean(stage, variant, value):
    write(stage.build, variant, build={"ro_loc_locked": value})
    assert stage()[INPUTS] == "FAIL"


@pytest.mark.parametrize("variant", V.VARIANTS)
def test_blank_cell_is_not_filled(stage, variant):
    write(stage.build, variant, xing=row(xing_rows(), 2, " "))
    assert stage()[XINGS] == "FAIL"


def test_boolean_measurements_are_a_stamped_fail(stage, tmp_path, monkeypatch):
    write(stage.build, "prod", build={k: True for k in ("wns_ns", "whs_ns", "slice_luts", "slice_registers")})
    rc, got = run_main(tmp_path, monkeypatch)
    assert rc == 1
    assert {got[n]["verdict"] for n in (INPUTS, "post_route_LUT", "post_route_FF", "post_route_timing", BUILDS)} == {"FAIL"}


@pytest.mark.parametrize("build", ({"wns_ns": 1, "whs_ns": 0}, {"block_ram_tile": 12.5}))
def test_good_numbers_of_either_type_pass(stage, build):
    write(stage.build, "prod", build=build)
    assert set(stage().values()) == {"PASS"}


@pytest.mark.parametrize("slack", ("inf", "nan", "", "n/a"))
def test_crossing_slack_must_be_a_finite_number(stage, slack):
    write(stage.build, "enrol", xing=row(xing_rows(), 8, slack))
    assert stage()[XINGS] == "FAIL"


def test_any_other_exception_is_still_a_stamped_fail(stage, tmp_path, monkeypatch):
    def boom(*a):
        raise RuntimeError("boom")
    monkeypatch.setattr(V, "copy_reports", boom)
    rc, got = run_main(tmp_path, monkeypatch)
    assert rc == 1 and got["post_route_resources"]["actual"] == "RuntimeError"
