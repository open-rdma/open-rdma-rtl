"""M3 two-slot isolation: do not drain the first packet before both commits."""
import os
import cocotb
from cocotb.triggers import FallingEdge, RisingEdge
from openrdma_flow_tb.tx.bfm.m2 import payload_bytes
from openrdma_flow_tb.tx.bfm.m3 import TB, configure, send_packet, collect_commit, wait_egress
from openrdma_flow_tb.tx.model.m3 import EthPacket, expected_frame, frame_word_bytes
from tests.m3.test_scheduler import descriptor, CFG


@cocotb.test(timeout_time=100_000, timeout_unit='ns')
async def prequeued_frames(dut):
    tb = TB(dut)
    await tb.reset()
    await configure(tb, CFG, channel_enable=1)
    gaps = []
    for pair, length in enumerate((996, 128, 129, 256, 257, 995, 996, 2048, 4068)):
        first_id = 10 + pair * 2
        frames = []
        for i in (first_id, first_id + 1):
            payload = payload_bytes(length, seed=i)
            desc = descriptor(request_id=i, payload_length=length, psn=i)
            frames.append(expected_frame(desc, payload, CFG).data)
            await send_packet(tb, desc, payload)
        for i in range(2):
            commit = await collect_commit(tb)
            assert int(commit.requestId) == first_id + i and int(commit.channel) == 0
        data = bytearray()
        t = index = 0
        while index < 2:
            await FallingEdge(tb.clock)
            go = int(dut.RDY_channel0PipeOut_deq.value)
            dut.EN_channel0PipeOut_deq.value = go
            await RisingEdge(tb.clock)
            t += 1
            if not go:
                continue
            word = EthPacket.unpack(int(dut.channel0PipeOut_first.value))
            assert int(word.requestId) == first_id + index
            assert int(word.sof) == int(not data)
            if index == 1 and not data:
                gaps.append(t - eof - 1)
            data.extend(frame_word_bytes(word))
            if int(word.eof):
                assert data == frames[index]
                data.clear()
                eof = t
                index += 1
        dut.EN_channel0PipeOut_deq.value = 0
        await wait_egress(tb, 2 * (pair + 1))
        assert [int(e.requestId) for e in tb.egress_events[-2:]] == [first_id, first_id+1]
    dut._log.info('Prequeued gap cycles = %s', gaps)
    assert gaps == [int(os.environ.get('EXPECTED_GAP', '0'))] * len(gaps)
