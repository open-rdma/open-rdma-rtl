"""Regression for registered EV resolution and admission stage coherency."""
import cocotb
from cocotb.triggers import RisingEdge

from openrdma_flow_tb.tx.bfm.m2 import payload_bytes
from openrdma_flow_tb.tx.bfm.m3 import (
    TB, configure, configure_ev_entry, configure_path_entry,
    configure_source_route,
)
from openrdma_flow_tb.tx.model.m3 import MrcEvEntryConfig, MrcPathTableEntry
from tests.m3.test_mrc import mrc_descriptor, send_and_check
from tests.m3.test_scheduler import CFG


@cocotb.test(timeout_time=300_000, timeout_unit="ns")
async def cached_resolution_covers_all_profiles_and_slots(dut):
    tb = TB(dut)
    await tb.reset()
    await configure(tb, CFG)
    for profile in range(4):
        for slot in range(8):
            await configure_ev_entry(tb, MrcEvEntryConfig(
                profileId=profile, entryIndex=slot, valid=1, adminEnable=1,
                entropy=0xA000 + 16 * profile + slot, channel=slot % 4,
                pathId=31,
            ))
        await configure_source_route(tb, mrc_mask=1, first_profile=profile)
        for _ in range(12):
            await RisingEdge(tb.clock)
        # Two rotations catch stale cursor snapshots as well as profile aliases.
        for number in range(16):
            slot = number % 8
            request_id = 4000 + profile * 16 + number
            payload = payload_bytes(1 + number, seed=request_id)
            desc = mrc_descriptor(request_id=request_id, payload_length=len(payload),
                                  psn=request_id, ev_profile_id=profile)
            await send_and_check(tb, desc, payload, slot % 4,
                                 entropy=0xA000 + 16 * profile + slot)


@cocotb.test(timeout_time=200_000, timeout_unit="ns")
async def cached_path_changes_reach_every_referencing_ev(dut):
    tb = TB(dut)
    await tb.reset()
    await configure(tb, CFG)
    await configure_source_route(tb, mrc_mask=1)
    for slot in range(8):
        await configure_ev_entry(tb, MrcEvEntryConfig(
            profileId=0, entryIndex=slot, valid=1, adminEnable=1,
            entropy=0xB000 + slot, channel=0, pathId=31,
        ))
    for epoch in range(4):
        destination = 0x0A010200 + epoch
        await configure_path_entry(tb, MrcPathTableEntry(
            pathId=31, outerDstIp=destination, localPort=epoch,
            channel=epoch, valid=1, adminEnable=1,
        ))
        for _ in range(12):
            await RisingEdge(tb.clock)
        for slot in range(8):
            request_id = 5000 + 8 * epoch + slot
            payload = payload_bytes(33 + slot, seed=request_id)
            desc = mrc_descriptor(request_id=request_id, payload_length=len(payload),
                                  psn=request_id)
            await send_and_check(tb, desc, payload, epoch, entropy=0xB000 + slot,
                                 outer_dst_ip=destination)
