"""Byte-exact M3 channel-depth checks using production types/model/BFM."""
import json
import os
import random
from pathlib import Path
import cocotb
from cocotb.triggers import RisingEdge
from openrdma_flow_tb.tx.bfm.m2 import payload_bytes
from openrdma_flow_tb.tx.bfm.m3 import TB, collect_commit, collect_frame, configure, send_packet, wait_egress
from openrdma_flow_tb.tx.model.m2 import PacketDescriptor, OP_WRITE_ONLY, WIRE_LEGACY_PRIVATE
from openrdma_flow_tb.tx.model.m3 import MacIpConfig, expected_frame

OUT = Path(os.environ["E3_EVIDENCE_DIR"])
CFG = MacIpConfig(srcMac=0x020304050607, dstMac=0x0A0B0C0D0E0F, srcIp=0xC0A80101, dstIp=0xC0A80102)


def packet(index, length, seed):
    desc = PacketDescriptor(requestId=0x100+index, qpn=0x010203, destQpn=0x0A0B0C,
        slotId=index%16, debugSeq=index%16, pmtu=4, psn=(0xFFFFF0+index)&0xFFFFFF,
        packetIndex=0, packetCount=1, opcode=OP_WRITE_ONLY,
        remoteAddr=0x1122334455667788+index*0x10000, remoteKey=0x99AABBCC,
        messageOffset=0, payloadLength=length, messageLength=length, isFirst=1, isLast=1,
        trafficClass=0, wireProfile=WIRE_LEGACY_PRIVATE, evProfileId=0, mrcMsn=0, mrcMsnValid=0)
    return desc, payload_bytes(length, seed=seed+index)


def record(desc, payload, frame, channel):
    assert frame == expected_frame(desc, payload, CFG)
    return {"descriptor":{k:int(getattr(desc,k)) for k in desc._members_def},
            "payload_hex":payload.hex(),"frame_hex":frame.data.hex(),"channel":channel,
            "frame_identity":{"request_id":frame.request_id,"psn":frame.psn,"qpn":frame.qpn}}


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def byte_exact_interleaving_backpressure_and_reuse(dut):
    depth = int(os.environ["E3_M3_DEPTH"])
    seed = int(os.environ["E3_SEED"])
    rng = random.Random(seed)
    tb = TB(dut); await tb.reset(); await configure(tb, CFG, channel_enable=1)
    lengths = [1,10,11,26,27,31,32,33,127,128,129,4068] + [rng.randrange(1,4069) for _ in range(28)]
    packets = [packet(i,length,seed) for i,length in enumerate(lengths)]
    observations = []
    async def produce():
        for desc,payload in packets:
            for _ in range(rng.randrange(4)): await RisingEdge(tb.clock)
            await send_packet(tb,desc,payload)
    async def commits():
        for desc,_ in packets:
            actual = await collect_commit(tb)
            assert int(actual.requestId)==int(desc.requestId) and int(actual.psn)==int(desc.psn)
            assert int(actual.channel)==0
    async def frames():
        for desc,payload in packets:
            for _ in range(rng.randrange(1,40)): await RisingEdge(tb.clock)
            frame = await collect_frame(tb,0)
            observations.append(record(desc,payload,frame,0))
    tasks=[cocotb.start_soon(f()) for f in (produce,commits,frames)]
    for task in tasks: await task
    await wait_egress(tb,len(packets))
    assert [int(e.requestId) for e in tb.egress_events] == [int(d.requestId) for d,_ in packets]
    # Reconfigure to four channels; consume each frame before the next packet so
    # the arbitration sequence is deterministic even at one slot per channel.
    await configure(tb,CFG,channel_enable=15)
    for i in range(8):
        desc,payload=packet(40+i,130+i,seed)
        await send_packet(tb,desc,payload)
        commit=await collect_commit(tb); channel=int(commit.channel)
        assert channel == (i+1)%4
        observations.append(record(desc,payload,await collect_frame(tb,channel),channel))
    await wait_egress(tb,48)
    for _ in range(16):
        assert not await tb.commits.not_empty()
        for channel in tb.channels: assert not await channel.not_empty()
        await RisingEdge(tb.clock)
    (OUT/"m3-observations.json").write_text(json.dumps({"status":"PASS","depth":depth,"seed":seed,
        "packets":observations,"config":{k:int(getattr(CFG,k)) for k in CFG._members_def}},indent=2,sort_keys=True)+"\n")


@cocotb.test(timeout_time=500_000, timeout_unit="ns")
async def channel_capacity_does_not_overwrite_stalled_payload(dut):
    depth=int(os.environ["E3_M3_DEPTH"]); seed=int(os.environ["E3_SEED"])
    tb=TB(dut); await tb.reset(); await configure(tb,CFG,channel_enable=1)
    packets=[packet(100+i,129+i,seed) for i in range(depth+1)]
    async def produce():
        for desc,payload in packets: await send_packet(tb,desc,payload)
    producer=cocotb.start_soon(produce())
    commits=[await collect_commit(tb) for _ in range(depth)]
    assert [int(c.requestId) for c in commits]==[int(d.requestId) for d,_ in packets[:depth]]
    for _ in range(100):
        assert not await tb.commits.not_empty(), "packet exceeded real channel slot capacity"
        await RisingEdge(tb.clock)
    observations=[record(*packets[0],await collect_frame(tb,0),0)]
    extra=await collect_commit(tb)
    assert int(extra.requestId)==int(packets[-1][0].requestId)
    for desc,payload in packets[1:]: observations.append(record(desc,payload,await collect_frame(tb,0),0))
    await producer; await wait_egress(tb,depth+1)
    (OUT/"m3-capacity.json").write_text(json.dumps({"status":"PASS","depth":depth,
        "committed_before_drain":len(commits),"blocked_cycles":100,"packets":observations},indent=2,sort_keys=True)+"\n")
