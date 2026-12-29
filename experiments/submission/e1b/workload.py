"""E1 normalized workload and declared producer service assumptions."""
from dataclasses import replace

from m0_chain_model import GdrpDoorbellWrite, make_token
from model_wqe import (PRODUCER_CONSTRUCTION_INSTRUCTIONS, SimConfig, WQE_SIZE,
                       make_workload)
from openrdma_flow_tb.tx.model.m3 import MacIpConfig

MAC = MacIpConfig(0x020000000001, 0x020000000002, 0x0A000001, 0x0A000002)
PATHS = ('B0', 'B1', 'B2')


def workload(case):
    cfg = SimConfig(**case['workload'], dma_latency_scan=True)
    assert case['path'] in PATHS and case['mode'] in ('saturated', 'paced', 'matched39')
    assert 8 <= cfg.messages and cfg.payload_size <= 65536
    base = (cfg.payload_base + cfg.payload_lane_offset + 4095) & ~4095
    return cfg, [replace(s, slot_id=0, local_addr=base, remote_addr=cfg.remote_base,
                         remote_key=0x55667788) for s in make_workload(cfg).specs]


def preparation(case):
    # One cycle per abstract operation prior to the doorbell. This is not
    # CPU/GPU timing. Saturated bypasses all pacing on every path.
    if case['mode'] != 'paced' or case['path'] == 'B2':
        return 0
    return PRODUCER_CONSTRUCTION_INSTRUCTIONS + WQE_SIZE // 8 + 1 + 1


def token(s):
    data = make_token(slot_id=s.slot_id, length=s.payload_length, debug_seq=s.debug_seq)
    return GdrpDoorbellWrite(0x1000 + 8 * s.qpn, data, 8, 0xff).pack()
