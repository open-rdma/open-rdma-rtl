"""Saturating RX benchmark: accepted handshakes, checked bytes, model cycles."""
from collections import deque
from fractions import Fraction
import json
import os
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, ReadOnly, Timer

from tests.test_rx_top import RxTopTB, CFG, RKEY
from openrdma_flow_tb.rx.bfm.common import reset_dut
from openrdma_flow_tb.rx.model.types import RxQpConfig, RxNetworkConfig, RxDmaCompletion, RxDmaWriteRequest, RxDmaPayloadBeat, RxCompletion
from openrdma_flow_tb.rx.model.wire import build_frame, wire_beats, OP_WRITE_ONLY


def payload_bytes(lane, serial, size):
    block = bytes((i * 17 + lane * 43 + serial * 7) & 255 for i in range(256))
    return (block * ((size + 255) // 256))[:size]


def frame_pacing_ticks(frequency_mhz, aggregate_line_gbps):
    # GHz/Gb/s vs MHz: cycles/byte = 8 * MHz / (1000 * Gb/s/lane).
    byte_cycles = Fraction(str(frequency_mhz)) / (125 * Fraction(aggregate_line_gbps, 4))
    return byte_cycles.denominator, byte_cycles.numerator


async def scenario(dut, tb, size, lanes, delay, warmup, window):
    native = hasattr(dut, 'configureQp_index')
    # Every EN is kept idle during reset, including all output consumers.
    for signal in dut:
        if signal._name.startswith('EN_'):
            signal.value = 0
    dut.RST_N.value = 0
    for _ in range(6):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    for _ in range(6):
        await RisingEdge(dut.CLK)
    await tb.configure_epoch(value=1)
    await tb.configure_network(cfg=RxNetworkConfig(localMac=CFG.local_mac, localIp=CFG.local_ip,
                                                 peerMac=CFG.peer_mac, peerIp=CFG.peer_ip).pack())
    for lane in range(4):
        await tb.configure_qp[lane](cfg=RxQpConfig(valid=1, qpn=10 + lane, initialPsn=100,
            pmtu=4, rkey=RKEY, virtualBase=0x100000, physicalBase=0x800000,
            regionBytes=1 << 30, remoteWrite=1).pack())
    await tb.start_method()

    def get(name):
        return getattr(dut, name)

    inputs, requests, outputs, completions = [], [], [], []
    for lane in range(4):
        ip = f'ports_{lane}' if native else f'lane{lane}In'
        rq = f'dmaRequests_{lane}' if native else f'lane{lane}DmaRequest'
        pl = f'dmaPayloads_{lane}' if native else f'lane{lane}DmaPayload'
        cp = f'dmaCompletions_{lane}' if native else f'lane{lane}DmaCompletion'
        inputs.append((get(f'EN_{ip}_enq'), get(f'{ip}_enq_value'), get(f'RDY_{ip}_enq')))
        requests.append((get(f'EN_{rq}_deq'), get(f'{rq}_first'), get(f'RDY_{rq}_deq')))
        outputs.append((get(f'EN_{pl}_deq'), get(f'{pl}_first'), get(f'RDY_{pl}_deq')))
        completions.append((get(f'EN_{cp}_enq'), get(f'{cp}_enq_value'), get(f'RDY_{cp}_enq')))
    drains = [(get(f'EN_{n}_deq'), get(f'{n}_first'), get(f'RDY_{n}_deq'), n)
              for n in ('feedback', 'completion', 'ecn', 'txFeedback', 'errors', 'orderedCredit', 'flagDmaRequest')]
    expected = {}
    active = [None] * 4
    frames = [None] * 4
    positions = [0] * 4
    serials = [0] * 4
    pending = [deque() for _ in range(4)]
    seqs = set()
    submitted = finished = cqes = feedback = 0
    cycles = 0
    line_gbps = int(os.getenv("RX_BENCH_LINE_GBPS", "0"))
    assert line_gbps in (0, 50, 100, 200, 400)
    line_lane_gbps = line_gbps / 4
    frequency = Fraction(os.getenv("RX_BENCH_FREQUENCY_MHZ", "450"))
    assert 50 <= frequency <= 1000
    frequency_mhz = float(frequency)
    if line_gbps:
        cycle_ticks, byte_ticks = frame_pacing_ticks(frequency, line_gbps)
    next_frame_tick = [0] * 4
    end = warmup + window
    metrics = [dict(input_wire_bytes=0, input_packets=0, payload_bytes=0, payload_packets=0,
                    input_offer_lane_cycles=0, input_stall_lane_cycles=0, payload_ready_empty_lane_cycles=0)
               for _ in range(2)]
    epochs = []
    for bank in metrics:
        bank['payload_lane_bytes'] = [0] * 4
    while True:
        await FallingEdge(dut.CLK)
        in_fire, rq_fire, out_fire, cp_fire, drain_fire = [], [], [], [], []
        bucket = None if not warmup <= cycles < end else metrics[int(cycles >= warmup + window // 2)]
        for lane in range(4):
            en, data, ready = inputs[lane]
            if (lane < lanes and frames[lane] is None and cycles < end
                    and (not line_gbps or cycles * cycle_ticks >= next_frame_tick[lane])):
                serial = serials[lane]
                payload = payload_bytes(lane, serial, size)
                psn = 100 + serial
                address = 0x100000 + serial * 8192
                frame = build_frame(opcode=OP_WRITE_ONLY, qpn=10 + lane, psn=psn,
                                    payload=payload, remote_addr=address, rkey=RKEY, message_bytes=size)
                frames[lane] = wire_beats(frame)
                positions[lane] = 0
                expected[(10 + lane, psn)] = (payload, 0x800000 + serial * 8192)
                serials[lane] += 1
                if line_gbps:
                    # Charge FCS4+preamble8+IFG12 beyond the legacy frame.
                    next_frame_tick[lane] = (max(next_frame_tick[lane], cycles * cycle_ticks)
                                             + (len(frame) + 24) * byte_ticks)
            offered = frames[lane] is not None
            fire = offered and int(ready.value) == 1
            en.value = int(fire)
            if offered:
                data.value = frames[lane][positions[lane]].pack()
            in_fire.append(fire)
            if bucket is not None and lane < lanes:
                bucket['input_offer_lane_cycles'] += int(offered)
                bucket['input_stall_lane_cycles'] += int(offered and not fire)
            for ports, fired in ((requests, rq_fire), (outputs, out_fire)):
                deq, first, valid = ports[lane]
                ok = int(valid.value) == 1
                deq.value = int(ok)
                fired.append(int(first.value) if ok else None)
            en, data, ready = completions[lane]
            ok = bool(pending[lane] and pending[lane][0][0] <= cycles and int(ready.value))
            en.value = int(ok)
            if ok:
                data.value = pending[lane][0][1].pack()
            cp_fire.append(ok)
            if bucket is not None and lane < lanes:
                bucket['payload_ready_empty_lane_cycles'] += int(out_fire[-1] is None)
        for en, first, ready, name in drains:
            fire = int(ready.value) == 1
            en.value = int(fire)
            if fire:
                drain_fire.append((name, int(first.value)))
        await RisingEdge(dut.CLK)
        await ReadOnly()
        assert int(dut.faulted.value) == 0, f'RX fault at cycle {cycles}'
        for lane in range(4):
            if cp_fire[lane]:
                pending[lane].popleft()
            if in_fire[lane]:
                beat = frames[lane][positions[lane]]
                if bucket is not None:
                    bucket['input_wire_bytes'] += int(beat.be).bit_count()
                    bucket['input_packets'] += int(beat.eof)
                positions[lane] += 1
                if positions[lane] == len(frames[lane]):
                    submitted += 1
                    frames[lane] = None
            if rq_fire[lane] is not None:
                req = RxDmaWriteRequest.unpack(rq_fire[lane])
                key = (int(req.qpn), int(req.psn))
                assert key in expected, key
                payload, address = expected[key]
                assert int(req.addr) == address and int(req.bytes) == size and int(req.lane) == lane
                assert int(req.epoch) == 1 and int(req.globalSeq) not in seqs
                assert active[lane] is None
                seqs.add(int(req.globalSeq))
                active[lane] = [req, payload, 0, key]
            if out_fire[lane] is not None:
                assert active[lane] is not None
                req, payload, offset, key = active[lane]
                beat = RxDmaPayloadBeat.unpack(out_fire[lane])
                take = min(32, size - offset)
                assert int(beat.globalSeq) == int(req.globalSeq) and int(beat.epoch) == 1
                assert int(beat.be) == (1 << take) - 1
                assert int(beat.sop) == int(offset == 0) and int(beat.eop) == int(offset + take == size)
                assert int(beat.data).to_bytes(32, 'little')[:take] == payload[offset:offset + take]
                if bucket is not None:
                    bucket['payload_bytes'] += take
                    bucket['payload_lane_bytes'][lane] += take
                    bucket['payload_packets'] += int(beat.eop)
                active[lane][2] += take
                if int(beat.eop):
                    pending[lane].append((cycles + delay + 1, RxDmaCompletion(
                        globalSeq=int(req.globalSeq), epoch=1, lane=lane, success=1)))
                    finished += 1
                    del expected[key]
                    active[lane] = None
        for name, value in drain_fire:
            assert name not in ('errors', 'flagDmaRequest', 'orderedCredit', 'ecn', 'txFeedback'), (name, value)
            if name == 'completion':
                cqe = RxCompletion.unpack(value)
                assert int(cqe.success) and int(cqe.bytes) == size
                cqes += 1
            if name == 'feedback':
                feedback += 1
        cycles += 1
        if cycles >= end and all(x is None for x in frames) and finished == submitted and cqes == submitted and feedback == submitted and all(not q for q in pending):
            assert not expected and seqs == set(range(submitted))
            assert int(dut.retireHead.value) == submitted
            break
        assert cycles < end + 20000, f'drain timeout submitted={submitted} done={finished} CQE={cqes}'
    await FallingEdge(dut.CLK)
    for signal in dut:
        if signal._name.startswith('EN_'):
            signal.value = 0
    total = {k: sum(m[k] for m in metrics) for k in metrics[0] if k != 'payload_lane_bytes'}
    total['payload_lane_bytes'] = [sum(m['payload_lane_bytes'][lane] for m in metrics) for lane in range(4)]
    rate = total['payload_bytes'] * 8 * frequency_mhz / 1000 / window
    half_rates = [m['payload_bytes'] * 8 * frequency_mhz / 1000 / (window / 2) for m in metrics]
    result = dict(payload_size=size, active_lanes=lanes, qp_count=lanes, line_rate_gbps=line_gbps, completion_delay_cycles=delay,
                  frequency_mhz=frequency_mhz, line_lane_gbps=line_lane_gbps or None,
                  warmup_cycles=warmup, measurement_cycles=window, total_cycles_including_drain=cycles,
                  payload_gbps=rate, payload_vs_400g_percent=rate / 4,
                  payload_budget_gbps=(line_gbps * lanes / 4 * size / (size + 94) if line_gbps else None),
                  payload_vs_budget_percent=(100 * rate / (line_gbps * lanes / 4 * size / (size + 94))
                                             if line_gbps else None),
                  input_frame_gbps=total['input_wire_bytes'] * 8 * frequency_mhz / 1000 / window,
                  payload_gbps_at_450mhz=total['payload_bytes'] * 8 * 0.45 / window,
                  input_frame_gbps_at_450mhz=total['input_wire_bytes'] * 8 * 0.45 / window,
                  payload_vs_active_bus_percent=rate / (lanes * 256 * frequency_mhz / 1000) * 100,
                  half_window_payload_gbps=half_rates, submitted_packets=submitted,
                  completed_packets=finished, cqes=cqes, feedback=feedback, **total)
    dut._log.info('RX_THROUGHPUT %s', json.dumps(result))
    return result


@cocotb.test(timeout_time=30, timeout_unit='ms')
async def measure_rx_sustained_bandwidth(dut):
    tb = RxTopTB(dut)
    await reset_dut(dut)
    sizes = [int(x) for x in os.getenv('RX_BENCH_SIZES', '256,512,1500,4068').split(',')]
    lanes = [int(x) for x in os.getenv('RX_BENCH_LANES', '1,4').split(',')]
    delays = [int(x) for x in os.getenv('RX_BENCH_DELAYS', '0,20,100').split(',')]
    warmup = int(os.getenv('RX_BENCH_WARMUP', '4000'))
    window = int(os.getenv('RX_BENCH_WINDOW', '20000'))
    assert window > 0 and window % 2 == 0 and warmup >= 0
    results = []
    path = Path(os.environ['RX_BENCH_RESULT'])
    path.parent.mkdir(parents=True, exist_ok=True)
    for size in sizes:
        assert 0 < size <= 4068
        for count in lanes:
            assert count in (1, 4)
            for delay in delays:
                assert delay >= 0
                results.append(await scenario(dut, tb, size, count, delay, warmup, window))
                path.write_text(json.dumps(dict(scope='RTL cycle-model saturated WRITE_ONLY; NOT board throughput',
                    frequency_mhz=float(Fraction(os.getenv('RX_BENCH_FREQUENCY_MHZ', '450'))),
                    physical_line_gbps_reference=int(os.getenv('RX_BENCH_LINE_GBPS', '0')) or 400,
                    offered_load=(f"{int(os.getenv('RX_BENCH_LINE_GBPS', '0')) / 4:g}G/lane frame-start pacing charged FCS/preamble/IFG; no ICRC"
                                  if int(os.getenv('RX_BENCH_LINE_GBPS', '0')) else 'up to one256-bit beat per cycle per active lane; no Ethernet IFG/preamble/FCS/ICRC'),
                    dma_model='payload always ready; completion enqueued delay cycles after payload EOP plus endpoint handoff',
                    scenarios=results), indent=2) + '\n')
