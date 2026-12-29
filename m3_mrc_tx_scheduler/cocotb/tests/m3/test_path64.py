"""Boundary checks for the 64-entry two-level IPv4 Path Table."""
import cocotb
from cocotb.triggers import RisingEdge

from openrdma_flow_tb.tx.bfm.m2 import payload_bytes
from openrdma_flow_tb.tx.bfm.m3 import (
    TB, collect_commit, collect_frame, configure, configure_ev_entry, configure_path_entry,
    configure_ev_policy, configure_source_route, pipe_quiet, send_packet,
    send_path_feedback, wait_egress,
)
from openrdma_flow_tb.tx.model.m3 import (
    EV_FB_ECN, MrcEvEntryConfig, MrcPathFeedback, MrcPathTableEntry,
    expected_frame,
)
from tests.m3.test_mrc import configure_mrc, mrc_descriptor
from tests.m3.test_scheduler import CFG

# Two phases are required because the existing EV contract has only 8 slots per
# profile. This test proves all 64 Path Table addresses without pretending that
# 64 EV entries exist simultaneously.
PHASES = (
    (0, range(0, 32, 4)),
    (1, range(32, 64, 4)),
)


@cocotb.test(timeout_time=600_000, timeout_unit="ns")
async def every_two_level_path_id_0_to_63_is_addressable(dut):
    tb = TB(dut)
    await tb.reset()
    await configure_mrc(tb, channel_enable=0xF)
    await configure_source_route(tb, mrc_mask=0b0010)
    request_id = 8000
    for profile, path_ids in PHASES:
        for slot, path_id in enumerate(path_ids):
            level0, level1 = divmod(path_id, 8)
            assert path_id == 8 * level0 + level1
            await configure_ev_entry(tb, MrcEvEntryConfig(
                profileId=0, entryIndex=slot, valid=1, adminEnable=1,
                entropy=0x6400 + path_id, channel=path_id % 4,
                pathId=path_id,
            ))
            # Unique destination alias encodes the same two-level path.
            await configure_path_entry(tb, MrcPathTableEntry(
                pathId=path_id,
                outerDstIp=0x0A800000 + path_id,
                localPort=(level0 + level1) % 4,
                channel=path_id % 4,
                valid=1, adminEnable=1,
            ))
        for _ in range(16):
            await RisingEdge(tb.clock)
        for slot, path_id in enumerate(path_ids):
            payload = payload_bytes(65 + path_id, seed=0x9000 + path_id)
            desc = mrc_descriptor(
                request_id=request_id, payload_length=len(payload),
                psn=request_id, traffic_class=1, ev_profile_id=0,
            )
            request_id += 1
            await send_packet(tb, desc, payload, source="retry")
            commit = await collect_commit(tb)
            frame = await collect_frame(tb, path_id % 4)
            expected = expected_frame(
                desc, payload, CFG, entropy=0x6400 + path_id,
                outer_dst_ip=0x0A800000 + path_id,
            )
            assert frame.data == expected.data
            assert int.from_bytes(frame.data[30:34], "big") == 0x0A800000 + path_id
            assert int.from_bytes(frame.data[34:36], "big") == 0x6400 + path_id
            assert int(commit.channel) == path_id % 4
        # Invalidate the old phase before installing the next group. This also
        # checks that path IDs 32..63 are not aliases of IDs 0..31.
        for slot in range(8):
            await configure_ev_entry(tb, MrcEvEntryConfig(
                profileId=0, entryIndex=slot, valid=0, adminEnable=0,
                entropy=0, channel=0, pathId=0,
            ))
        for _ in range(16):
            await RisingEdge(tb.clock)


@cocotb.test(timeout_time=200_000, timeout_unit="ns")
async def high_path_id_feedback_skips_then_recovers(dut):
    tb = TB(dut)
    await tb.reset()
    await configure_mrc(tb, channel_enable=0xF)
    await configure_ev_policy(tb, skip_hold_cycles=32, probe_interval_cycles=64)
    await configure_ev_entry(tb, MrcEvEntryConfig(
        profileId=0, entryIndex=0, valid=1, adminEnable=1,
        entropy=0xABCD, channel=0, pathId=63,
    ))
    await configure_ev_entry(tb, MrcEvEntryConfig(
        profileId=0, entryIndex=1, valid=1, adminEnable=1,
        entropy=0xABCE, channel=1, pathId=62,
    ))
    await configure_path_entry(tb, MrcPathTableEntry(
        pathId=63, outerDstIp=0x0A80003F, localPort=0, channel=0,
        valid=1, adminEnable=1,
    ))
    await configure_path_entry(tb, MrcPathTableEntry(
        pathId=62, outerDstIp=0x0A80003E, localPort=1, channel=1,
        valid=1, adminEnable=1,
    ))
    for _ in range(16):
        await RisingEdge(tb.clock)
    first = mrc_descriptor(request_id=9001, payload_length=32, psn=1)
    payload = payload_bytes(32, seed=9001)
    await send_packet(tb, first, payload)
    frame = await collect_frame(tb, 0)
    assert frame.data == expected_frame(
        first, payload, CFG, entropy=0xABCD, outer_dst_ip=0x0A80003F,
    ).data
    await wait_egress(tb, 1)
    event = tb.egress_events[0]
    await send_path_feedback(tb, MrcPathFeedback(
        profileId=0, entryIndex=0, generation=int(event.evGeneration),
        kind=EV_FB_ECN, probeId=0,
    ))
    for _ in range(16):
        await RisingEdge(tb.clock)
    second = mrc_descriptor(request_id=9002, payload_length=32, psn=2)
    await send_packet(tb, second, payload)
    frame = await collect_frame(tb, 1)
    assert frame.data == expected_frame(
        second, payload, CFG, entropy=0xABCE, outer_dst_ip=0x0A80003E,
    ).data
