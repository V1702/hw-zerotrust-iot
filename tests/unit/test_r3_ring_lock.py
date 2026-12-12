"""L-06: the ring lock data covers the 16 PUF rings and the reference ring (index 16 = u_ref)."""
import re
from pathlib import Path

import verify_r3

CON = Path(__file__).resolve().parents[2] / "vlsi" / "r3" / "constraints"


def test_every_ring_loop_lut_is_locked_once():
    loops = re.findall(r"^lappend r3_loop \{(\d+) (\d) SLICE_", (CON / "r3_ro_loop.tcl").read_text(), re.M)
    assert sorted((int(i), int(j)) for i, j in loops) == [(i, j) for i in range(17) for j in range(3)]
    assert len(loops) == verify_r3.LOOP_LUTS


def test_reference_ring_routes_and_load_are_locked():
    routes = re.findall(r"^lappend r3_route \{\{u_core/u_ref/g_ring\[0\]\.ring\[(\d)\]\}", (CON / "r3_ro_loop.tcl").read_text(), re.M)
    assert sorted(routes) == ["0", "1", "2"]
    loc = (CON / "r3_ro_loc.xdc").read_text()       # ring[2] also clocks this flop: its fixed route needs the site
    for prop in ("BEL AFF", "LOC SLICE_X0Y10"):
        assert f"set_property {prop} [get_cells {{u_core/u_ref/g_ring[0].ripple_reg[0]}}]" in loc


def test_loc_file_has_no_cell_the_netlist_lost():
    assert "ripple[0]_i_2" not in (CON / "r3_ro_loc.xdc").read_text()
