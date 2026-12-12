"""L-06: verify_r3.stage_resources. Every rule: the good build passes, one bad value fails, and the same bad value
passes once that rule alone is disabled (so it is that rule that caught it)."""
import hashlib
import json

import pytest

import verify_r3 as V

HEAD = "a" * 40
XING = "ring|class|from|to|worst_startpoint|worst_endpoint|exception|requirement_ns|slack_ns"
CLASSES = ("bin_to_gray", "snap_to_srd", "ack", "request", "count_gate")


def xing_rows():
    return [[str(i), c, "f", "t", "s", "e", "MaxDelay Path 5.000ns -datapath_only", "5.000", "1.2"] for i in range(17) for c in CLASSES]


def ring_rows():
    return [[str(i), str(j), f"SLICE_X{i}Y{j}", "SLICEL.A6LUT", "L0@A6", "SLICE_X1Y1/A6", "{ r }"] for i in range(17) for j in range(3)]


def write(b, v, build=None, prov=None, xing=None, ring=None):
    bit = f"bits {v}".encode()
    (b / f"r3_{v}.bit").write_bytes(bit)
    d = {"wns_ns": 1.0, "whs_ns": 0.01, "slice_luts": 21000, "slice_registers": 20000, "block_ram_tile": 0, "dsps": 19,
         "ro_loc_locked": True, "ro_loop_cells": 68, "ro_loop_cells_loc_fixed": 68, "ro_loop_luts": 51,
         "ro_loop_luts_match": 51, "ro_loop_pins": 68, "ro_loop_pins_match": 68, "ro_loop_routes_fixed": 12,
         "ro_loop_routes_match": 12, "xing_paths": 85, "xing_paths_ok": 85, "xing_exceptions_ignored": 0,
         "bus_skew_violated": 0, "bus_skew_met": 476} | (build or {})
    (b / f"r3_{v}_build.json").write_text(json.dumps(d))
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
    (XINGS, "XING_RULES", "rows_exception", {"xing": row(xing_rows(), 6, "")}),
    (XINGS, "XING_RULES", "rows_slack", {"xing": row(xing_rows(), 8, "-0.001")}),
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
