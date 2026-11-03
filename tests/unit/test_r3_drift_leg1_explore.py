"""EXPLORATORY leg 1 analysis: its fit, time-below and Allan-deviation self-check holds."""
from vlsi.r3.host import drift_leg1_explore as X


def test_self_check_recovers_planted_decay_and_noise_slopes():
    X._self_check()
