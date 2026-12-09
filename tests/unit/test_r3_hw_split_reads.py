"""C-36: 48-bit registers read as two 32-bit words (cyc, *_ts) must not tear at a carry.

R3 Session A (2026-12-09, reg afc75b3) STOPped at t=4982 s with "reprogram or power loss": cycles() read
CYC_LO = 4294810783 (just below the wrap), the low word wrapped, then CYC_HI came back 29 instead of 28, so the
counter jumped by 2^32. The RTL decodes cyc[31:0] / cyc[47:32] live (r3_core.sv, no latch), so the host must
retry hi-lo-hi like seq64()."""
from vlsi.r3.host import r3_hw

M = 1 << 32


class _LiveHL:
    """cyc advances `step` clocks per register access; *_ts registers jump to `ts_new` after `ts_after` reads."""

    def __init__(self, cyc: int, step: int, ts_old: int = 0, ts_new: int = 0, ts_after: int = 1 << 30):
        self.cyc, self.step, self.n = cyc, step, 0
        self.ts_old, self.ts_new, self.ts_after = ts_old, ts_new, ts_after

    def read_reg(self, a: int) -> int:
        self.n += 1
        c = self.cyc
        self.cyc += self.step
        ts = self.ts_new if self.n > self.ts_after else self.ts_old
        return {r3_hw.R_CYC_LO: c % M, r3_hw.R_CYC_HI: c // M,
                r3_hw.R_ALARM_TS: ts % M, r3_hw.R_ALARM_TS_HI: ts // M}.get(a, 0)


def test_cycles_across_the_low_word_carry_is_not_torn():
    # the Session A values: true counter 28*2^32 + 4294810783, low word wraps before the next read
    true = 28 * M + 4294810783
    hl = _LiveHL(true, step=M - 4294810783)          # the second access lands exactly on the carry
    got = r3_hw.R3Board(hl).cycles()
    assert true <= got <= hl.cyc, (got, true)
    assert got - true < M                            # never the +2^32 that tripped same_boot


def test_cycles_monotonic_over_many_carries():
    hl = _LiveHL(5 * M - 100, step=333)              # first lo read 100 clocks before the carry, hi read after
    prev = hl.cyc
    b = r3_hw.R3Board(hl)
    for _ in range(50):
        c = b.cycles()
        assert prev <= c <= hl.cyc and c - prev < M
        prev = c


def test_timestamp_changing_between_word_reads_is_not_mixed():
    old, new = 3 * M + (M - 1), 4 * M + 2          # an event moves alarm_ts across a high-word boundary
    for after in range(4):                           # the event may land before/between/after any word read
        hl = _LiveHL(0, 1, ts_old=old, ts_new=new, ts_after=after)
        got = r3_hw.R3Board(hl).timestamps()["alarm"]
        assert got in (old, new), (after, got)
