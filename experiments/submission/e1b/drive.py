"""Drive one independently reset case; save accepted port words, not predictions."""
import gzip
import json
from collections import deque
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge
from m0_chain_model import (MrCfgReq, MrEntry, PayloadSlot, PgtCfgReq, PteEntry,
                            QpCfgReq, QpEntry, SlotCfgReq, make_local_lkey)
from model_wqe import pack_wqe
from openrdma_flow_tb.tx.model.dma_phasea import DmaReadRequest, completion_beats
from openrdma_flow_tb.tx.model.m3 import EthPacket, MrcTxCfgReq
from workload import MAC, preparation, token, workload


class Port:
    def __init__(self, dut, name, write):
        self.name = name
        op = name + ('_enq' if write else '_deq')
        self.ready = getattr(dut, 'RDY_' + op)
        self.enable = getattr(dut, 'EN_' + op)
        self.data = getattr(dut, name + ('_enq_value' if write else '_first'))
        self.enable.value = 0
        self.active = False

    def drive(self, valid=True, data=None):
        accept = valid and bool(self.ready.value)
        if accept != self.active:
            self.enable.value = int(accept)
            self.active = accept
        if accept and data is not None:
            self.data.value = data

    def sample(self):
        assert self.ready.value and self.enable.value, self.name
        return int(self.data.value)


async def configure(dut, cfg, s):
    pages = (cfg.payload_size + 4095) // 4096
    mr = MrEntry(1, 7, 1, s.local_addr, pages * 4096, 0, 12)
    slot = PayloadSlot(1, 1, make_local_lkey(mr_index=0, key_part=7), 0,
                       s.remote_addr, cfg.payload_size, s.remote_key)
    writes = [('mrCfg', MrCfgReq(0, mr))]
    writes += [('pgtCfg', PgtCfgReq(i, PteEntry(1, s.local_addr + i * 4096)))
               for i in range(pages)]
    writes += [('slotCfg', SlotCfgReq(0, slot))]
    writes += [('qpCfg', QpCfgReq(i, QpEntry(1, cfg.pmtu, 0))) for i in range(cfg.qps)]
    writes += [('config', MrcTxCfgReq(MAC, 15, 4))]
    for stem, value in writes:
        for write in (True, False):
            suffix = ('PipeIn' if stem == 'config' else 'ReqPipeIn') if write else 'RespPipeOut'
            port = Port(dut, stem + suffix, write)
            for _ in range(256):
                await FallingEdge(dut.CLK)
                port.drive(data=value.pack() if write else None)
                await RisingEdge(dut.CLK)
                if port.active:
                    assert port.sample() == (value.pack() if write else 1)
                    port.enable.value = 0
                    break
            else:
                raise TimeoutError(port.name)


@cocotb.test()
async def shared_tx(dut):
    case = json.loads(Path('case.json').read_text())
    cfg, specs = workload(case)
    compact = case['path'] == 'B2'
    memory = b'' if compact else b''.join(map(pack_wqe, specs))
    inputs = [token(s) if compact else cfg.wqe_base + 128 * i for i, s in enumerate(specs)]
    submit = Port(dut, 'submissionPipeIn' if compact else 'wqeAddressIn', True)
    reply = Port(dut, 'wqeReadRespIn', True)
    completion = Port(dut, 'dmaCompletionPipeIn', True)
    dma = Port(dut, 'dmaReadReqPipeOut', False)
    fetch = Port(dut, 'wqeReadReqOut', False)
    sinks = [Port(dut, name + 'PipeOut', False) for name in
             ('probeRequest', 'txCommit', 'txEgress', 'dmaMessageDone',
              'channel0', 'channel1', 'channel2', 'channel3')]
    ports = [submit, reply, completion, dma, fetch, *sinks]
    dut.RST_N.value = 0
    for sig in dut:
        if sig._name.startswith('EN_'):
            sig.value = 0
    cocotb.start_soon(Clock(dut.CLK, 2, unit='ns').start())
    for _ in range(6):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    await configure(dut, cfg, specs[0])

    # Drive on falling edges, record only actual EN && RDY rising edges.
    # One independent 8-byte WQE word and one 128-byte DMA beat per cycle.
    reads, pending = deque(), deque()
    prep = preparation(case)
    earliest = prep
    issued = frames = 0
    packets = sum(s.psn_count for s in specs)
    stop = None
    limit = cfg.messages * (256 + ((cfg.payload_size + 1023) // 1024) * (cfg.dma_latency + 64))
    with gzip.open('edges.tsv.gz', 'wt', compresslevel=1) as log:
        for t in range(limit):
            await FallingEdge(dut.CLK)
            submit.drive(issued < cfg.messages and t >= earliest,
                         inputs[issued] if issued < cfg.messages else None)
            reply.drive(bool(reads), reads[0] if reads else None)
            ready = [i for i, (due, _) in enumerate(pending) if due <= t]
            blocked = cfg.stall == 'bounded' and t % cfg.stall_period == 0
            if ready and not blocked:
                selected = ready[-1] if cfg.completion_order == 'reverse_batch' else ready[0]
                completion.drive(data=pending[selected][1][0])
            else:
                completion.drive(False)
            dma.drive(len(pending) < cfg.dma_outstanding)
            fetch.drive()
            for port in sinks:
                port.drive()
            await RisingEdge(dut.CLK)
            for port in ports:
                if not port.active:
                    continue
                word = port.sample()
                log.write(f'{t}\t{port.name}\t{word:x}\n')
                if port is submit:
                    issued += 1
                    earliest = 39 * issued if case['mode'] == 'matched39' else t + 1 + prep
                elif port is reply:
                    reads.popleft()
                elif port is fetch:
                    off = word - cfg.wqe_base
                    assert 0 <= off < issued * 128 and not off % 8 and not compact
                    data = int.from_bytes(memory[off:off+8], 'little')
                    reads.append(((off // 8 % 16) << 64) | data)
                elif port is dma:
                    req = DmaReadRequest.unpack(word)
                    pending.append((t + cfg.dma_latency, deque(b.pack() for b in completion_beats(req))))
                elif port is completion:
                    pending[selected][1].popleft()
                    if not pending[selected][1]:
                        del pending[selected]
                elif port.name.startswith('channel') and int(EthPacket.unpack(word).eof):
                    frames += 1
                    assert frames <= packets
                    if frames == packets:
                        stop = t + 64
            if t == stop:
                assert issued == cfg.messages and not pending and not reads
                return
    raise TimeoutError((issued, frames, packets, len(reads), len(pending)))
