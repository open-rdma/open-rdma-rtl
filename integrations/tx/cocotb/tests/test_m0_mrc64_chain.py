"""TX-only raw-doorbell exports for all 64 two-level route IDs.

The EV ABI exposes eight candidates per profile, so each cocotb test resets the
DUT and exports one complete first-stage row of eight second-stage paths. The
separate collector combines the eight row artifacts without inventing traffic.
"""
import copy
import csv
import hashlib
import json
import os
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge

from openrdma_flow_tb.cocotb_bsv import ActionMethod
from openrdma_flow_tb.provenance import source_state
from openrdma_flow_tb.tx.bfm.m3 import (
    configure_ev_entry, configure_path_entry, configure_source_route,
    update_port_status,
)
from openrdma_flow_tb.tx.model.m2 import packetize
from openrdma_flow_tb.tx.model.m3 import (
    MacIpConfig, MrcEvEntryConfig, MrcPathTableEntry, expected_frame,
)
from m0_chain_bfm import M0ChainTB, M0Submission, expect_message, run_m0_chain_scenario
from m0_chain_model import M0RefModel
from tests.test_m0_chain import bring_up

CFG = MacIpConfig(srcMac=0x020000000001, dstMac=0x020000000002,
                  srcIp=0x0A000001, dstIp=0x0A000002)
# One packet per message makes the exercised EV choice unambiguous: M3 commits
# EV per packet, so multi-packet messages would intentionally rotate paths.
LENGTHS = tuple(1 + (index * 37) % 256 for index in range(8))


async def export_row(dut, level0: int) -> None:
    source_before = source_state()
    source_hash_before = source_before["source_sha256"]
    path_ids = tuple(range(8 * level0, 8 * level0 + 8))
    output = Path(os.environ.get(
        "M0_MRC64_OUTPUT",
        "/home/ziheng/rdma-ji/ns-3-sim/results/two-level-64/m0-mrc64",
    )).resolve() / f"level0-{level0}"
    output.mkdir(parents=True, exist_ok=True)
    (output / "evidence.json").unlink(missing_ok=True)
    tb = M0ChainTB(dut, doorbell_bar_offset=0x1000, mrc_controls=True)
    await tb.reset()
    await ActionMethod(dut, "configureProfile", tb.clock)(value=True)
    await ActionMethod(dut, "configureMrMetadata", tb.clock)(evProfile=0, msnBase=0x4000, step=7)
    model = M0RefModel()
    await bring_up(tb, model, qps={0: 2, 1: 3, 2: 4, 3: 1},
                   slots={i: (i * 0x4000, 0x4000) for i in range(16)},
                   psn_starts={0: 0xFFFFF0, 1: 0, 2: 0x100, 3: 0x1000})
    await configure_source_route(tb, mrc_mask=0xF)
    await update_port_status(tb, local_reachable=0xF, peer_reachable=0xF)
    for slot, path_id in enumerate(path_ids):
        await configure_ev_entry(tb, MrcEvEntryConfig(
            profileId=0, entryIndex=slot, valid=1, adminEnable=1,
            entropy=0x6400 + path_id, channel=path_id % 4, pathId=path_id,
        ))
        await configure_path_entry(tb, MrcPathTableEntry(
            pathId=path_id, outerDstIp=0x0A800000 + path_id,
            localPort=(level0 + path_id % 8) % 4, channel=path_id % 4,
            valid=1, adminEnable=1,
        ))
    for _ in range(16):
        await RisingEdge(tb.clock)

    oracle_model = copy.copy(model)
    runner_model = copy.copy(model)
    for candidate in (oracle_model, runner_model):
        candidate.slots = dict(model.slots)
        candidate.qps = dict(model.qps)
        candidate.mrs = dict(model.mrs)
        candidate.ptes = dict(model.ptes)
        candidate.next_psn = dict(model.next_psn)
    # One packet per message makes the exercised EV choice unambiguous: M3
    # commits EV per packet, so multi-packet messages rotate paths.
    messages = [M0Submission(0, slot, length, debug_seq=slot)
                for slot, length in enumerate(LENGTHS)]
    expected_frames = {}
    for message_index, message in enumerate(messages):
        expected_message = expect_message(oracle_model, message, mrc=True)
        path_id = path_ids[message_index]
        for packet_index, packet in enumerate(packetize(expected_message.context, expected_message.payload)):
            expected_frames[(message_index, packet_index)] = expected_frame(
                packet.descriptor, packet.payload, CFG,
                entropy=0x6400 + path_id, outer_dst_ip=0x0A800000 + path_id,
            )
    captured = []
    await run_m0_chain_scenario(
        tb, runner_model, messages, CFG, mrc=True,
        frame_options={message_index: dict(entropy=0x6400 + path_id,
                                           outer_dst_ip=0x0A800000 + path_id)
                       for message_index, path_id in enumerate(path_ids)},
        captured_frames=captured, completion_order="reverse", timeout_ns=8_000_000,
    )
    assert len(captured) == len(expected_frames)
    rows = []
    for row in captured:
        frame = bytes.fromhex(row["actual_frame_hex"])
        expected = expected_frames[(row["message_id"], row["packet_index"])]
        assert frame == expected.data, "frame differs from independent packet oracle"
        path_id = int.from_bytes(frame[30:34], "big") - 0x0A800000
        assert path_id in path_ids and row["channel"] == path_id % 4
        rows.append(dict(message_id=row["message_id"], packet_index=row["packet_index"],
                         time_ps=row["time_ps"], channel=row["channel"],
                         path_id=path_id, level0=level0, level1=path_id % 8,
                         frame_hex=frame.hex(), frame_sha256=hashlib.sha256(frame).hexdigest()))
    assert {row["path_id"] for row in rows} == set(path_ids)
    with (output / "frames.tsv").open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("id", "time_ps", "channel", "expected_path", "frame_hex"))
        for index, row in enumerate(rows):
            writer.writerow((index, row["time_ps"], row["channel"], row["path_id"], row["frame_hex"]))
    state = source_state()
    assert state["source_sha256"] == source_hash_before, "sources changed during export"
    evidence = {
        "scope": "TX_only_raw_doorbell_M0_M1_M2_M3_two_level_path_row",
        "source_state": state, "level0": level0, "path_ids": list(path_ids),
        "frame_count": len(rows), "packets": rows,
        "frames_sha256": hashlib.sha256((output / "frames.tsv").read_bytes()).hexdigest(),
        "checks": ["raw_8B_doorbell", "M0_MR_PTE_translation", "M1_tagged_DMA",
                   "per_frame_independent_oracle", "path_specific_outer_dst_entropy_channel"],
        "limitations": ["no experimental-wire RX", "one eight-path EV row per reset",
                        "no congestion closed loop or performance claim"],
    }
    (output / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
    dut._log.info("two-level path row evidence: %s", output)


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def level0_0(dut):
    await export_row(dut, 0)


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def level0_1(dut):
    await export_row(dut, 1)


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def level0_2(dut):
    await export_row(dut, 2)


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def level0_3(dut):
    await export_row(dut, 3)


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def level0_4(dut):
    await export_row(dut, 4)


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def level0_5(dut):
    await export_row(dut, 5)


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def level0_6(dut):
    await export_row(dut, 6)


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def level0_7(dut):
    await export_row(dut, 7)
