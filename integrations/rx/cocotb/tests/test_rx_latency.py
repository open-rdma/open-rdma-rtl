"""Unloaded RX latency at explicit RTL handshakes, not host/NIC loopback."""
import json
import math
import os
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, ReadOnly, Timer

from tests.test_rx_top import CFG, RKEY, RxTopTB
from openrdma_flow_tb.rx.bfm.common import reset_dut
from openrdma_flow_tb.rx.model.types import (
    RxCompletion, RxDmaCompletion, RxDmaPayloadBeat, RxDmaWriteRequest,
    RxNetworkConfig, RxQpConfig,
)
from openrdma_flow_tb.rx.model.wire import OP_WRITE_ONLY, build_frame, wire_beats


async def packet_latency(dut, tb, serial, size, delay):
    payload = bytes((i * 17 + serial * 7) & 255 for i in range(size))
    psn = 100 + serial
    frame = build_frame(opcode=OP_WRITE_ONLY, qpn=7, psn=psn, payload=payload,
                        remote_addr=0x100000, rkey=RKEY, message_bytes=size)
    beats = wire_beats(frame)
    position = offset = feedback = 0
    pending = None
    completion_sent = False
    timestamps = {}
    request = None
    drains = ('feedback', 'completion', 'errors', 'ecn', 'txFeedback',
              'flagDmaRequest', 'orderedCredit')
    for cycle in range(5000 + delay):
        await FallingEdge(dut.CLK)
        await Timer(1, unit='ps')
        input_fire = position < len(beats) and int(dut.RDY_ports_0_enq.value)
        dut.EN_ports_0_enq.value = int(bool(input_fire))
        if input_fire:
            dut.ports_0_enq_value.value = beats[position].pack()
        request_fire = int(dut.RDY_dmaRequests_0_deq.value)
        request_value = int(dut.dmaRequests_0_first.value) if request_fire else None
        dut.EN_dmaRequests_0_deq.value = request_fire
        payload_fire = int(dut.RDY_dmaPayloads_0_deq.value)
        payload_value = int(dut.dmaPayloads_0_first.value) if payload_fire else None
        dut.EN_dmaPayloads_0_deq.value = payload_fire
        completion_fire = (pending is not None and cycle >= pending[0]
                           and int(dut.RDY_dmaCompletions_0_enq.value))
        dut.EN_dmaCompletions_0_enq.value = int(bool(completion_fire))
        if completion_fire:
            dut.dmaCompletions_0_enq_value.value = pending[1].pack()
        drained = []
        for name in drains:
            ready = int(getattr(dut, f'RDY_{name}_deq').value)
            getattr(dut, f'EN_{name}_deq').value = ready
            if ready:
                drained.append((name, int(getattr(dut, f'{name}_first').value)))
        await RisingEdge(dut.CLK)
        await ReadOnly()
        assert int(dut.faulted.value) == 0
        if input_fire:
            if position == 0:
                timestamps['sof'] = cycle
            if int(beats[position].eof):
                timestamps['eof'] = cycle
            position += 1
        if request_fire:
            assert request is None
            request = RxDmaWriteRequest.unpack(request_value)
            assert int(request.globalSeq) == serial and int(request.epoch) == 1
            assert int(request.qpn) == 7 and int(request.psn) == psn
            assert int(request.bytes) == size and int(request.addr) == 0x800000
            timestamps['request'] = cycle
        if payload_fire:
            assert request is not None
            beat = RxDmaPayloadBeat.unpack(payload_value)
            take = min(32, size - offset)
            assert int(beat.globalSeq) == serial and int(beat.epoch) == 1
            assert int(beat.be) == (1 << take) - 1
            assert int(beat.sop) == int(offset == 0)
            assert int(beat.eop) == int(offset + take == size)
            assert int(beat.data).to_bytes(32, 'little')[:take] == payload[offset:offset + take]
            if offset == 0:
                timestamps['payload_first'] = cycle
            offset += take
            if int(beat.eop):
                timestamps['payload_eop'] = cycle
                # The adapter has one endpoint handoff cycle, plus explicit delay.
                pending = (cycle + 1 + delay, RxDmaCompletion(
                    globalSeq=serial, epoch=1, lane=0, success=1))
        if completion_fire:
            pending = None
            completion_sent = True
            timestamps['dma_completion'] = cycle
        for name, value in drained:
            assert name in ('feedback', 'completion'), (name, value)
            if name == 'feedback':
                feedback += 1
            else:
                cqe = RxCompletion.unpack(value)
                assert int(cqe.qpn) == 7 and int(cqe.lastPsn) == psn
                assert int(cqe.bytes) == size and int(cqe.success) == 1
                assert 'cqe' not in timestamps
                timestamps['cqe'] = cycle
        if 'cqe' in timestamps and feedback == 1:
            assert completion_sent and offset == size and position == len(beats)
            assert int(dut.retireHead.value) == serial + 1
            break
    else:
        raise AssertionError(f'Latency packet failed to complete: {timestamps}')
    await FallingEdge(dut.CLK)
    for signal in dut:
        if signal._name.startswith('EN_'):
            signal.value = 0
    # Empty all pipeline/release state between samples; this is not a bandwidth test.
    for _ in range(32):
        await RisingEdge(dut.CLK)
    return {f'{start}_to_{end}': timestamps[end] - timestamps[start]
            for start in ('sof', 'eof')
            for end in ('request', 'payload_first', 'payload_eop', 'dma_completion', 'cqe')}


@cocotb.test(timeout_time=30, timeout_unit='ms')
async def measure_unloaded_rx_latency(dut):
    tb = RxTopTB(dut)
    await reset_dut(dut)
    await tb.configure_epoch(value=1)
    await tb.configure_network(cfg=RxNetworkConfig(localMac=CFG.local_mac, localIp=CFG.local_ip,
                                                  peerMac=CFG.peer_mac, peerIp=CFG.peer_ip).pack())
    await tb.configure_qp[0](cfg=RxQpConfig(valid=1, qpn=7, initialPsn=100, pmtu=4, rkey=RKEY,
        virtualBase=0x100000, physicalBase=0x800000, regionBytes=1 << 30, remoteWrite=1).pack())
    await tb.start_method()
    sizes = [int(x) for x in os.environ.get('RX_LATENCY_SIZES', '1,64,256,512,1500,4068').split(',')]
    samples = int(os.environ.get('RX_LATENCY_SAMPLES', '64'))
    delay = int(os.environ.get('RX_LATENCY_DELAY', '0'))
    frequency = float(os.environ['RX_LATENCY_FREQUENCY_MHZ'])
    assert samples > 0 and delay >= 0
    results, serial = [], 0
    for size in sizes:
        assert 0 < size <= 4068
        observations = []
        for _ in range(samples):
            observations.append(await packet_latency(dut, tb, serial, size, delay))
            serial += 1
        stats = {}
        for name in observations[0]:
            values = sorted(row[name] for row in observations)
            assert values[0] >= 0
            cycles = dict(min=values[0], p50=values[math.ceil(samples * .5) - 1],
                          p99=values[math.ceil(samples * .99) - 1], max=values[-1])
            stats[name] = dict(cycles=cycles, ns={k: v * 1000 / frequency for k, v in cycles.items()})
        results.append(dict(payload_size=size, samples=samples, stats=stats, observations_cycles=observations))
    result = dict(scope='Unloaded lane0 RX RTL handshakes; NOT TX-RX, PCIe, GPU, PHY or RNIC loopback',
                  frequency_mhz=frequency, completion_extra_delay_cycles=delay,
                  endpoint_handoff_cycles=1, input_model='up to one 256-bit beat/cycle, no physical wire serialization',
                  sample_policy='one packet outstanding, 32 idle cycles between samples', scenarios=results)
    Path(os.environ['RX_LATENCY_RESULT']).write_text(json.dumps(result, indent=2) + '\n')
