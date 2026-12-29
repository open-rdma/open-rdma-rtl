"""TX-only EV/IPv4 Path Table evidence; no experimental RX support is implied.

Requires the ns-3 experiment's canonical provenance module on PYTHONPATH.
"""

import csv
import hashlib
import json
import os
import subprocess
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time

from openrdma_flow_tb.provenance import source_state
from openrdma_flow_tb.tx.bfm.m2 import payload_bytes
from openrdma_flow_tb.tx.bfm.m3 import (
    TB, collect_commit, collect_frame, configure_ev_policy, send_packet,
    send_path_feedback, update_port_status, wait_egress,
)
from openrdma_flow_tb.tx.model.m3 import EV_FB_ECN, MrcPathFeedback, expected_frame
from tests.m3.test_mrc import add_ev, add_path, configure_mrc, mrc_descriptor
from tests.m3.test_scheduler import CFG


@cocotb.test(timeout_time=100_000, timeout_unit="ns")
async def mrc_path_channel_is_not_a_port_reachability_index(dut):
    tb = TB(dut)
    await tb.reset()
    await configure_mrc(tb, channel_enable=0xF)
    await add_ev(tb, 0, 0, channel=1, entropy=0x1010, path_id=0)
    await add_path(tb, 0, 0x0A010002, local_port=0, channel=1)
    # Port 0 is healthy; port 1 is down. Channel 1 belongs to the healthy port 0.
    await update_port_status(tb, local_reachable=0b0001, peer_reachable=0xF)
    for _ in range(12):
        await RisingEdge(tb.clock)
    payload = payload_bytes(32, seed=61)
    desc = mrc_descriptor(request_id=901, payload_length=32, psn=901)
    await send_packet(tb, desc, payload)
    commit = await collect_commit(tb)
    assert int(commit.channel) == 1
    frame = await collect_frame(tb, 1)
    assert frame.data == expected_frame(
        desc, payload, CFG, entropy=0x1010, outer_dst_ip=0x0A010002
    ).data


@cocotb.test(timeout_time=200_000, timeout_unit="ns")
async def mrc_path_table_routing_export(dut):
    provenance = source_state()
    source_before = provenance["source_sha256"]
    tb = TB(dut)
    await tb.reset()
    await configure_mrc(tb, channel_enable=0xF)
    await configure_ev_policy(tb, skip_hold_cycles=10000, probe_interval_cycles=64)
    # Two destinations deliberately share channel 0. A router must follow the
    # actual IPv4 destination, not the monitor's channel or expected_path fields.
    channels = (0, 0, 2, 3)
    local_ports = (0, 2, 1, 3)
    paths = [
        {"path_id": i, "outer_dst_ip": 0x0A640001 + i,
         "local_port": local_ports[i], "channel": channels[i], "entropy": 0x4100 + i}
        for i in range(4)
    ]
    for path in paths:
        await add_ev(tb, 0, path["path_id"], channel=path["channel"],
                     entropy=path["entropy"], path_id=path["path_id"])
        await add_path(tb, path["path_id"], path["outer_dst_ip"],
                       local_port=path["local_port"], channel=path["channel"])
    for _ in range(12):
        await RisingEdge(tb.clock)

    rows = []
    packets = []

    async def emit(expected_path, phase):
        frame_id = len(rows)
        path = paths[expected_path]
        payload = payload_bytes(1024, seed=71 + frame_id)
        desc = mrc_descriptor(request_id=1000 + frame_id, payload_length=len(payload),
                              psn=0x1000 + frame_id)
        await send_packet(tb, desc, payload)
        commit = await collect_commit(tb)
        assert int(commit.channel) == path["channel"]
        frame = await collect_frame(tb, path["channel"])
        time_ps = int(get_sim_time(unit="ps"))
        expected = expected_frame(desc, payload, CFG, entropy=path["entropy"],
                                  outer_dst_ip=path["outer_dst_ip"])
        assert frame.data == expected.data
        await wait_egress(tb, frame_id + 1)
        event = tb.egress_events[frame_id]
        assert int(event.evIndex) == expected_path
        assert int(event.entropy) == path["entropy"]
        assert int(event.evValid) == 1
        rows.append((frame_id, time_ps, int(commit.channel), expected_path, frame.data.hex()))
        packets.append({"id": frame_id, "time_ps": time_ps, "phase": phase,
                        "expected_path": expected_path, "channel": int(commit.channel),
                        "expected_outer_dst_ip": path["outer_dst_ip"],
                        "observed_outer_dst_ip": int.from_bytes(frame.data[30:34], "big"),
                        "ev_index": int(event.evIndex),
                        "ev_generation": int(event.evGeneration),
                        "observed_ecn": frame.data[15] & 3,
                        "frame_sha256": hashlib.sha256(frame.data).hexdigest()})

    for index in range(12):
        await emit(index % 4, "round_robin")

    generation = packets[0]["ev_generation"]
    feedback_time_ps = int(get_sim_time(unit="ps"))
    await send_path_feedback(tb, MrcPathFeedback(
        profileId=0, entryIndex=0, generation=generation, kind=EV_FB_ECN, probeId=0,
    ))
    for _ in range(12):
        await RisingEdge(tb.clock)
    for expected_path in (1, 2, 3, 1):
        await emit(expected_path, "externally_injected_ecn_skip")
    for _ in range(10064):
        await RisingEdge(tb.clock)
    for expected_path in (2, 3, 0, 1):
        await emit(expected_path, "cooldown_recovered")

    output = Path(os.environ.get("M3_ROUTING_OUTPUT", "/tmp/openrdma-m3-routing")).resolve()
    output.mkdir(parents=True, exist_ok=True)
    with (output / "frames.tsv").open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("id", "time_ps", "channel", "expected_path", "frame_hex"))
        writer.writerows(rows)
    with (output / "routes.tsv").open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("destination_ipv4_uint", "path_index"))
        writer.writerows((path["outer_dst_ip"], path["path_id"]) for path in paths)
    root = Path(__file__).resolve().parents[3]
    project = root.parent
    provenance = source_state()
    source_before = provenance["source_sha256"]
    command = [
        "make", "-C", str(project / "m3_mrc_tx_scheduler"), "run", "SIM_TARGET=routing", "SUITE=short",
        f"PYTHON={os.environ.get('PYTHON', 'python3')}",
        f"BSC={os.environ.get('BSC', 'bsc')}",
        "MAKEFLAGS=OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0",
        f"M3_ROUTING_OUTPUT={output}",
    ]
    simulator_version = subprocess.run(
        [os.environ.get("SIM", "verilator"), "--version"],
        check=True, capture_output=True, text=True,
    )
    evidence = {
        "scope": "TX-only WIRE_MRC_IPV4_ECMP_NO_ICRC; no experimental-wire RX test",
        "ingress": "Direct M2 MessageContext + payload inputs to mkTestM3; not M0/raw doorbell",
        "feedback_origin": "testbench direct MrcPathFeedback injection, not network ECN/CNP",
        "rtl_congestion_feedback_connected": False,
        "rtl_receiver": False,
        "source_state": provenance,
        "simulation": {
            "hdl_toplevel": "mkTestM3",
            "simulator": os.environ.get("SIM", "verilator"),
            "suite": "short",
            "target": "routing",
            "python": os.environ.get("PYTHON", "unknown"),
            "test_module": "tests.m3.test_path_export",
            "clock_period_ps": 2000,
            "command": command,
            "environment": {
                "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
                "SIM": os.environ.get("SIM", "verilator"),
                "BSC": os.environ.get("BSC", "bsc"),
            },
            "simulator_version": (simulator_version.stdout + simulator_version.stderr).strip(),
            "source_sha256_before": source_before,
            "source_sha256_after": source_before,
        },
        "feedback_time_ps": feedback_time_ps,
        "paths": paths, "packets": packets,
    }
    provenance_after = source_state()
    evidence["simulation"]["source_sha256_after"] = provenance_after["source_sha256"]
    if provenance_after["source_sha256"] != source_before:
        raise AssertionError("Active RTL/model sources changed during M3 export")
    sources = [*sorted((root / "src").glob("*.bsv")), Path(__file__).resolve()]
    evidence["source_sha256"] = {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                                 for path in sources}
    evidence["artifact_sha256"] = {
        name: hashlib.sha256((output / name).read_bytes()).hexdigest()
        for name in ("frames.tsv", "routes.tsv")
    }
    (output / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
    dut._log.info("TX-only M3 path-routing artifacts: %s", output)
