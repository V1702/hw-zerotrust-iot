"""EXPLORATORY calibration-route stage 1: block judgement edge, window logic and capped tracking self-check holds."""
from vlsi.r3.host import calib_route_stage1 as S


def test_self_check_judgement_window_logic_and_cap():
    S._self_check()
