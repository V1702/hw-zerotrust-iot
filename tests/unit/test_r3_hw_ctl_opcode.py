"""r3_hw.ctl_raw must WRITE the mailbox and doorbell (it once sent OP_READ=1, so the board
answered SLVERR at 0x100 and no control frame was ever delivered)."""
import pytest

from vlsi.r3.host import r3_hw
from hl_proto import OP_WRITE


class _Stop(Exception):
    pass


class _FakeHL:
    def __init__(self):
        self.reqs = None

    def transact_many(self, reqs):
        self.reqs = list(reqs)
        raise _Stop                     # stop before the ack wait: only the requests matter


def test_ctl_raw_writes_mailbox_and_doorbell():
    hl = _FakeHL()
    with pytest.raises(_Stop):
        r3_hw.R3Board(hl).ctl_raw(bytes(53))
    assert len(hl.reqs) == 15
    assert {op for op, _, _ in hl.reqs} == {OP_WRITE}
    assert [a for _, a, _ in hl.reqs] == [r3_hw.R_MBOX + 4 * w for w in range(14)] + [r3_hw.R_DOORBELL]
