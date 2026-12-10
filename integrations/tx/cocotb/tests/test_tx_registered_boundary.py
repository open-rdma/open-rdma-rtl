"""Real registered TX boundary: raw doorbells, DMA reorder, packet and reset checks."""
import os
import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from m0_chain_bfm import M0ChainTB, M0Submission, run_m0_chain_scenario
from m0_chain_model import M0RefModel
from tests.test_m0_chain import CFG, bring_up


def start_ram_contract_monitor(tb):
    if os.environ.get("TX_BRAM2_MONITOR") != "1":
        return None
    core = tb.dut.dut if hasattr(tb.dut, "dut") else tb.dut
    memories = [getattr(core.chain, f"scheduler_encoder{i}_payloadMem") for i in range(4)]
    stats = {"reads": 0, "writes": 0, "held_outputs": 0, "mixed_collisions": 0}

    async def monitor():
        shadow = [{} for _ in memories]
        last = [None] * len(memories)
        while True:
            await FallingEdge(tb.clock)
            await Timer(1, unit="ps")
            reads, writes = [], []
            for i, ram in enumerate(memories):
                assert int(ram.WEB.value) == 0, "TX port B must remain read-only"
                write = int(ram.ENA.value) and int(ram.WEA.value)
                read = int(ram.ENB.value)
                wa, ra = int(ram.ADDRA.value), int(ram.ADDRB.value)
                assert not (write and read and wa == ra), "Live packet-slot read/write collision"
                if read:
                    assert ra in shadow[i], "RAM read before payload commit"
                    reads.append(shadow[i][ra])
                    stats["reads"] += 1
                else:
                    reads.append(last[i])
                    if last[i] is not None:
                        stats["held_outputs"] += 1
                writes.append((wa, int(ram.DIA.value)) if write else None)
                stats["writes"] += int(bool(write))
            await RisingEdge(tb.clock)
            await Timer(1, unit="ps")
            for i, ram in enumerate(memories):
                if reads[i] is not None:
                    assert int(ram.DOB.value) == reads[i], "RAM latency/enable/output-hold mismatch"
                    last[i] = reads[i]
                if writes[i] is not None:
                    address, value = writes[i]
                    shadow[i][address] = value

    cocotb.start_soon(monitor())
    return stats


def check_ram_contract_stats(tb, stats):
    if stats is not None:
        assert stats["reads"] > 0 and stats["writes"] > 0 and stats["held_outputs"] > 0
        tb.dut._log.info("BRAM2_CONTRACT_VERIFIED %s", stats)


class StalledOutput:
    """Hold a valid FIFO head without dequeuing and verify its stability."""
    def __init__(self, pipe, clock, cycles):
        self.pipe, self.clock, self.cycles = pipe, clock, cycles

    async def not_empty(self):
        return await self.pipe.not_empty()

    async def first(self):
        expected = await self.pipe.first()
        for _ in range(self.cycles):
            await RisingEdge(self.clock)
            assert await self.pipe.not_empty()
            assert await self.pipe.first() == expected, "FIFO head changed while stalled"
        return expected

    async def deq(self):
        await self.pipe.deq()


@cocotb.test(timeout_time=6_000_000, timeout_unit="ns")
async def registered_boundary_multi_page_psn_wrap_and_backpressure(dut):
    tb = M0ChainTB(dut, doorbell_bar_offset=0x1000)
    await tb.reset()
    ram_stats = start_ram_contract_monitor(tb)
    tb.channels = [StalledOutput(pipe, tb.clock, 7) for pipe in tb.channels]
    tb.commits = StalledOutput(tb.commits, tb.clock, 3)
    tb.done = StalledOutput(tb.done, tb.clock, 11)
    model = M0RefModel()
    await bring_up(tb, model, qps={0: 0, 1: 1, 2: 2, 3: 4},
                   slots={0: (0, 0x10000), 1: (0x1000, 0x10000)},
                   psn_starts={0: 0xFFFFFE, 1: 0x100, 2: 0x200, 3: 0x300})
    lengths = [1, 228, 229, 484, 485, 4095, 4096, 4097, 8192, 16385]
    specs = [M0Submission(i % 4, i % 2, length, debug_seq=i & 15) for i, length in enumerate(lengths)]
    await run_m0_chain_scenario(tb, model, specs, CFG, completion_order="reverse",
                               request_latency_cycles=31, channel_enable=0b0101)
    check_ram_contract_stats(tb, ram_stats)


@cocotb.test(timeout_time=6_000_000, timeout_unit="ns")
async def registered_boundary_reset_and_channel_reconfiguration(dut):
    tb = M0ChainTB(dut, doorbell_bar_offset=0x1000)
    await tb.reset()
    ram_stats = start_ram_contract_monitor(tb)
    for epoch, mask in enumerate((0b1010, 0b1111)):
        if epoch:
            # Keep the existing clock and egress consumer across reset.
            tb.resetn.value = 0
            for _ in range(4):
                await RisingEdge(tb.clock)
            tb.resetn.value = 1
            for _ in range(8):
                await RisingEdge(tb.clock)
        model = M0RefModel()
        await bring_up(tb, model, qps={0: 2}, slots={0: (0, 0x8000)})
        specs = [M0Submission(0, 0, size, debug_seq=i) for i, size in enumerate((64, 996, 997, 4097))]
        await run_m0_chain_scenario(tb, model, specs, CFG, channel_enable=mask,
                                   completion_order="round_robin", request_latency_cycles=17)
    check_ram_contract_stats(tb, ram_stats)
