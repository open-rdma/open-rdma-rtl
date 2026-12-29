"""Bounded V0 full-WQE differential cocotb test against frozen B0 pack/chunks."""
import json, os, random, hashlib
from pathlib import Path
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge
from openrdma_flow_tb.cocotb_bsv import Bits, Struct
from model_wqe import RequestSpec, pack_wqe, dma_chunks

class E3V0ReadResp(Struct):
    _members_def={'data':type('DataBits',(Bits,),{'_width':64}),'index':type('IndexBits',(Bits,),{'_width':4})}

OUT = Path(os.environ.get("E3_EVIDENCE_DIR", "."))

def fields(v):
    # BSC packs the first struct member into the most-significant bits. Keep
    # this order explicit: requestId is [335:320], isLast is bit 0.
    raw=int(v)
    names=['requestId','qpn','slotId','debugSeq','pmtu','startPsn','psnCount','messageLength','mrcProfile','dmaSeq','physicalAddr','remoteAddr','len','remoteKey','isFirst','isLast']
    widths=[16,24,18,4,3,24,18,25,1,16,64,64,25,32,1,1]
    assert 0 <= raw < (1 << sum(widths))
    out={}; pos=sum(widths)
    for n,w in zip(names,widths):
        pos -= w
        out[n]=(raw>>pos)&((1<<w)-1)
    assert pos == 0
    return out

async def enq(pipe, value):
    while True:
        await RisingEdge(cocotb.top.CLK)
        if int(pipe.not_full_method.dut._handle[pipe.not_full_method.name].value):
            pipe.enq_method(value=value); return
        await FallingEdge(cocotb.top.CLK)

async def memory_server(specs, rng):
    current = None; reads = 0; delay = 0; wqe_index = 0; next_index = 0; writes = 0; ticks = 0
    progress = os.environ.get("E3_V0_PROGRESS") == "1"
    while True:
        ticks += 1
        if progress and ticks % 2000 == 0:
            (OUT/"v0-memory-progress.json").write_text(json.dumps({"ticks":ticks,"sim_ns":cocotb.utils.get_sim_time("ns"),"reads":reads,"responses":writes,"current":None if current is None else int(current.index),"wqe_index":wqe_index,"next_index":next_index}))
        await FallingEdge(cocotb.top.CLK)
        if current is None and int(cocotb.top.readReqOut_notEmpty.value) and int(cocotb.top.RDY_readReqOut_deq.value):
            await RisingEdge(cocotb.top.CLK)
            if not int(cocotb.top.readReqOut_notEmpty.value):
                await FallingEdge(cocotb.top.CLK)
                continue
            address = int(cocotb.top.readReqOut_first.value)
            base = 0x400000000
            wqe_offset = address - base
            assert wqe_offset >= 0
            wqe_index = wqe_offset // 128
            assert wqe_index < len(specs), f"unexpected WQE address {address:#x}"
            word = (wqe_offset % 128)//8
            assert word < 16
            raw = pack_wqe(specs[wqe_index])
            if os.environ.get("E3_V0_CORRUPT_MAGIC") == "1":
                raw = bytes([raw[0] ^ 1]) + raw[1:]
            if os.environ.get("E3_V0_CORRUPT_VERSION") == "1":
                raw = raw[:4] + bytes([2]) + raw[5:]
            if os.environ.get("E3_V0_CORRUPT_RESERVED_TAIL") == "1":
                raw = raw[:64] + b"\x01" + raw[65:]
            if os.environ.get("E3_V0_CORRUPT_RANGE") == "1":
                raw = raw[:20] + b"\x05" + raw[21:]
            if os.environ.get("E3_V0_CORRUPT_PSN_COUNT") == "1":
                raw = raw[:20] + bytes([raw[20] ^ 1]) + raw[21:]
            response_index = next_index
            if os.environ.get("E3_V0_REORDER_INDEX") == "1":
                response_index = (next_index + 1) % 16
            current = E3V0ReadResp(data=int.from_bytes(raw[word*8:word*8+8], 'little'), index=response_index)
            cocotb.top.EN_readReqOut_deq.value = 1
            await RisingEdge(cocotb.top.CLK)
            cocotb.top.EN_readReqOut_deq.value = 0
            next_index = (next_index + 1) % 16
            delay = rng.randrange(0,3); reads += 1
        if current is not None:
            if delay: delay -= 1; continue
            if not int(cocotb.top.readRespIn_notFull.value) or not int(cocotb.top.RDY_readRespIn_enq.value): continue
            await FallingEdge(cocotb.top.CLK)
            if not int(cocotb.top.RDY_readRespIn_enq.value):
                await RisingEdge(cocotb.top.CLK)
            await FallingEdge(cocotb.top.CLK)
            cocotb.top.readRespIn_enq_value.value = int(current.data) | (int(current.index) << 64)
            cocotb.top.EN_readRespIn_enq.value = 1
            await RisingEdge(cocotb.top.CLK)
            cocotb.top.EN_readRespIn_enq.value = 0
            current = None
            writes += 1
            await RisingEdge(cocotb.top.CLK)

async def request_collector(expected):
    actual=[]
    while len(actual) < len(expected):
        await FallingEdge(cocotb.top.CLK)
        if int(cocotb.top.requestOut_notEmpty.value):
            actual.append(fields(cocotb.top.requestOut_first.value))
            cocotb.top.EN_requestOut_deq.value = 1
            await RisingEdge(cocotb.top.CLK)
            cocotb.top.EN_requestOut_deq.value = 0
    return actual

@cocotb.test(timeout_time=int(os.environ.get("E3_V0_TIMEOUT_NS", "2000000")), timeout_unit="ns")
async def v0_full_wqe(dut):
    cocotb.start_soon(Clock(cocotb.top.CLK, 10, unit="ns").start())
    dut.RST_N.value=0
    for _ in range(4): await RisingEdge(cocotb.top.CLK)
    dut.RST_N.value=1
    for _ in range(4): await RisingEdge(cocotb.top.CLK)
    rng=random.Random(7)
    specs=[RequestSpec(request_id=0x100+i,qpn=i%4,slot_id=i%16,debug_seq=i%16,
        payload_length=n,pmtu=2,start_psn=(0xFFFFF0+i)&0xFFFFFF,
        remote_addr=0x200000000000+i*0x10000,remote_key=0x30000000+i,
        local_addr=0x100000000000+i*0x10000+(0x3C0 if i%2 else 0))
        for i,n in enumerate((1,511,996,997,4096,4097,8192))]
    count = int(os.environ.get("E3_V0_WQE_COUNT", str(len(specs))))
    assert 1 <= count <= len(specs)
    specs = specs[:count]
    expected=[]
    for spec in specs:
        for c in dma_chunks(spec):
            expected.append({"requestId":spec.request_id,"qpn":spec.qpn,"slotId":spec.slot_id,
                "debugSeq":spec.debug_seq,"pmtu":spec.pmtu,"startPsn":spec.start_psn,
                "psnCount":spec.psn_count,"messageLength":spec.payload_length,"mrcProfile":0,
                "dmaSeq":c["dma_seq"],"physicalAddr":c["physical_addr"],"remoteAddr":c["remote_addr"],
                "len":c["length"],"remoteKey":spec.remote_key,"isFirst":c["is_first"],"isLast":c["is_last"]})
    # One consumer owns the request FIFO. Starting a background collector here
    # would race the foreground test and dequeue each request twice.
    progress = os.environ.get("E3_V0_PROGRESS") == "1"
    cocotb.start_soon(memory_server(specs,rng))
    actual=[]
    for i,spec in enumerate(specs):
        # Write diagnostics only when requested; the archived PASS package is
        # sealed after the runner exits and never overwritten by diagnostics.
        if progress:
            (OUT/"v0-progress.json").write_text(json.dumps({"phase":"submit","wqe":i,"expected_requests":len(expected)}))
        await FallingEdge(cocotb.top.CLK)
        while not int(dut.addressIn_notFull.value):
            await FallingEdge(cocotb.top.CLK)
        dut.addressIn_enq_value.value=0x400000000+i*128
        dut.EN_addressIn_enq.value=1
        await RisingEdge(cocotb.top.CLK)
        dut.EN_addressIn_enq.value=0
        one=[]
        wait_ticks = 0
        while len(one) < len(dma_chunks(spec)):
            wait_ticks += 1
            if wait_ticks % 2000 == 0 and progress:
                (OUT/"v0-progress.json").write_text(json.dumps({"phase":"collect","wqe":i,"requests":len(one),"required":len(dma_chunks(spec)),"total":len(actual)}))
            await FallingEdge(cocotb.top.CLK)
            if int(dut.requestOut_notEmpty.value):
                one.append(fields(dut.requestOut_first.value))
                if progress:
                    (OUT/"v0-collected-request.json").write_text(json.dumps({"wqe":i,"request":one[-1],"sim_ns":cocotb.utils.get_sim_time("ns")}))
                dut.EN_requestOut_deq.value=1
                await RisingEdge(cocotb.top.CLK)
                dut.EN_requestOut_deq.value=0
        actual.extend(one)
    assert actual==expected,json.dumps({"actual":actual,"expected":expected},indent=2)
    (OUT/"v0-semantic.json").write_text(json.dumps({"status":"PASS","request_count":len(actual),
        "request_sha256":hashlib.sha256(json.dumps(actual,sort_keys=True).encode()).hexdigest(),
        "requests":actual,"limitations":["SHA-256 control/payload fingerprints not checked"]},indent=2,sort_keys=True)+"\n")
