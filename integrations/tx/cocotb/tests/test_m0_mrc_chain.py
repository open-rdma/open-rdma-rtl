"""Raw doorbell -> M0/M1 DMA -> M2/M3 experimental MRC (TX only)."""
import csv
import json
import os
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge

from openrdma_flow_tb.cocotb_bsv import ActionMethod
from m0_chain_bfm import (
    M0ChainTB, M0Submission, run_m0_chain_scenario,
)
from m0_chain_model import M0RefModel
from openrdma_flow_tb.tx.bfm.m3 import (
    configure_ev_entry, configure_path_entry, configure_source_route,
    update_port_status,
)
from openrdma_flow_tb.tx.model.m3 import (
    MacIpConfig, MrcEvEntryConfig, MrcPathTableEntry,
)
from tests.test_m0_chain import bring_up

CFG = MacIpConfig(srcMac=0x020000000001, dstMac=0x020000000002,
                  srcIp=0x0A000001, dstIp=0x0A000002)


@cocotb.test(timeout_time=5_000_000, timeout_unit="ns")
async def raw_doorbell_mrc_byte_exact(dut):
    from openrdma_flow_tb.provenance import source_state
    source_before = source_state()
    source_hash_before = source_before["source_sha256"]
    output = Path(os.environ.get("M0_MRC_OUTPUT",
        "/home/ziheng/rdma-ji/ns-3-sim/results/first-principles-20261221/m0-mrc")).resolve()
    output.mkdir(parents=True, exist_ok=True)
    (output / "evidence.json").unlink(missing_ok=True)
    tb = M0ChainTB(dut, doorbell_bar_offset=0x1000, mrc_controls=True)
    await tb.reset()
    await ActionMethod(dut, "configureProfile", tb.clock)(value=True)
    await ActionMethod(dut, "configureMrMetadata", tb.clock)(evProfile=0, msnBase=0x4000, step=7)
    model = M0RefModel()
    await bring_up(tb, model, qps={0: 2, 1: 3, 2: 4, 3: 1},
                   slots={i: (i * 0x4000, 0x4000) for i in range(4)},
                   psn_starts={0: 0xFFFFF0, 1: 0, 2: 0x100, 3: 0x1000})
    await configure_source_route(tb, mrc_mask=0xF)
    # Distinct channels make this byte-exact doorbell test independent of
    # channel-credit timing. Same-channel/different-IP routing is exercised by
    # the dedicated M3 path-export test, not inferred from this workload.
    channels = (0, 1, 2, 3)
    local_ports = (1, 2, 0, 3)
    for index in range(4):
        await configure_ev_entry(tb, MrcEvEntryConfig(
            profileId=0, entryIndex=index, valid=1, adminEnable=1,
            entropy=0x4100 + index, channel=channels[index], pathId=index))
        await configure_path_entry(tb, MrcPathTableEntry(
            pathId=index, outerDstIp=0x0A640001 + index,
            localPort=local_ports[index], channel=channels[index],
            valid=1, adminEnable=1))
    await update_port_status(tb, local_reachable=0xF, peer_reachable=0xF)
    for _ in range(12):
        await RisingEdge(tb.clock)
    messages = [M0Submission(i % 4, i % 4, length, debug_seq=i)
                for i, length in enumerate((4097, 1500, 1, 485, 8193, 2048, 32, 4096))]
    # M3 commits EV only on admission and may skip a full channel. Therefore the
    # oracle follows the actual commit's channel, but all other frame bytes and
    # packet identity remain derived independently from submissions/tables.
    from openrdma_flow_tb.tx.model.m2 import packet_lengths
    route_by_channel = {
        channels[path]: dict(entropy=0x4100 + path,
                             outer_dst_ip=0x0A640001 + path)
        for path in range(4)
    }
    packet_ids = []
    for message_id, message in enumerate(messages):
        count = len(packet_lengths(message.length, (2, 3, 4, 1)[message.qpn], 1))
        packet_ids.extend((message_id, packet_index) for packet_index in range(count))
    captured = []
    toggled = False
    async def change_profile_after_reserve(request, request_index):
        nonlocal toggled
        # First M0 DMA has been emitted; its PSN grant already used MRC. The
        # adapter must keep that snapshot rather than sample this new value.
        if not toggled and int(request.isFirst):
            toggled = True
            await ActionMethod(dut, "configureProfile", tb.clock)(value=False)
            await ActionMethod(dut, "configureProfile", tb.clock)(value=True)
            await ActionMethod(dut, "configureProfile", tb.clock)(value=False)
            await ActionMethod(dut, "configureProfile", tb.clock)(value=True)
    await run_m0_chain_scenario(tb, model, messages, CFG, mrc=True,
        route_by_channel=route_by_channel, captured_frames=captured,
        completion_order="reverse", timeout_ns=5_000_000,
        on_dma_request=change_profile_after_reserve)
    assert toggled
    assert len(captured) == len(packet_ids)
    actual_ids = [(row["message_id"], row["packet_index"]) for row in captured]
    assert sorted(actual_ids) == sorted(packet_ids)
    routes_by_id = {}
    for row in captured:
        message_id, packet_index = row["message_id"], row["packet_index"]
        assert row["time_ps"] > 0
        path = channels.index(row["channel"])
        packet = bytes.fromhex(row["actual_frame_hex"])
        assert int.from_bytes(packet[30:34], "big") == 0x0A640001 + path
        routes_by_id[(message_id, packet_index)] = dict(
            message_id=message_id, packet_index=packet_index,
            expected_path=path, channel=row["channel"])
    captured.sort(key=lambda row: (row["message_id"], row["packet_index"]))
    routes = [routes_by_id[packet_id] for packet_id in packet_ids]
    import hashlib
    with (output / "frames.tsv").open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("id", "time_ps", "channel", "expected_path", "frame_hex"))
        for index, row in enumerate(captured):
            writer.writerow((index, row["time_ps"], row["channel"], routes[index]["expected_path"], row["actual_frame_hex"]))
    (output / "routes.tsv").write_text(
        "destination_ipv4_uint\tpath_index\n"
        + "".join(f"{0x0A640001 + index}\t{index}\n" for index in range(4)))
    state = source_state()
    if state["source_sha256"] != source_hash_before:
        raise AssertionError("Active RTL/model sources changed during M0/MRC export")
    evidence = dict(
        scope="TX_only_raw_doorbell_M0_M1_M2_M3_MRC",
        source_state=state,
        frame_count=len(captured),
        message_count=len(messages),
        routes=routes,
        frame_sha256=[hashlib.sha256(bytes.fromhex(row["actual_frame_hex"])).hexdigest()
                      for row in captured],
        checks=["raw_8B_doorbell", "M0_MR_PTE_translation", "M1_tagged_DMA",
                "MRC_PSN_count", "per_frame_independent_oracle",
                "EV_entropy_path_outer_dst_channel", "port_not_channel"],
        limitations=["no experimental-wire RX", "not full-system E2E",
                     "route follows actual commit channel; no fixed credit-independent RR claim",
                     "same-channel/different-IP routing covered separately by M3 path export"])
    (output / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
    dut._log.info("M0/MRC integration evidence: %s", output)
