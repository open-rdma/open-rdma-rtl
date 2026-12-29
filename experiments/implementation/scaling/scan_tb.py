"""Module-local differential and capacity stimuli; no production files changed."""
import json
import os
import random
import re
from pathlib import Path
import cocotb
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time
from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeIn, PipeOut, ValueMethod
from openrdma_flow_tb.rx.bfm.common import reset_dut, pipe_put, pipe_get
from openrdma_flow_tb.retx.layouts import pack, unpack


def record(event, **values):
    with Path('events.jsonl').open('a') as f:
        f.write(json.dumps(dict(event=event,cycle=int(get_sim_time('ns'))//2,**values))+'\n')


async def table(dut):
    clk=dut.CLK
    rng=random.Random(771)
    cfg,query=[PipeIn(dut,f'{p}_request',clk) for p in ('cfg','query')]
    ack,resp=[PipeOut(dut,f'{p}_response',clk) for p in ('cfg','query')]
    for phase in range(3):
        if phase==2:
            dut.RST_N.value=0
            await ClockCycles(clk,4)
            dut.RST_N.value=1
            await ClockCycles(clk,4)
            assert not await resp.not_empty()
        for slot in range(16):
            value=(3<<217)|rng.getrandbits(217)
            await pipe_put(cfg,clk,slot<<219|value)
            assert int(await pipe_get(ack,clk))==1
            record('write',slot=slot,value=value)
        indices=list(range(16))+[rng.randrange(16) for _ in range(48)]
        async def produce():
            for idx in indices:
                await pipe_put(query,clk,idx)
                record('issue',slot=idx)
        task=cocotb.start_soon(produce())
        for j in range(len(indices)):
            if j%11==5:
                await ClockCycles(clk,15)
            result=int(await pipe_get(resp,clk))
            record('read',slot=result>>219,value=result&((1<<219)-1))
        await task
        await ClockCycles(clk,8)
        assert not await resp.not_empty()


async def journal(dut,w):
    clk=dut.CLK
    text=Path(os.environ['RETX_TYPES']).read_text()
    types={name:[(field,int(width)) for width,field in re.findall(r'Bit#\((\d+)\)\s+(\w+);',body)]
           for body,name in re.findall(r'typedef struct \{([^{}]+)\}\s+Retx(\w+) deriving',text)}
    def bits(name,**values):
        assert set(values)<={k for k,_ in types[name]}
        return pack(types[name],values,strict=True)
    async def put(port,name,**values):
        await pipe_put(PipeIn(dut,port,clk),clk,bits(name,**values),cycles=600)
        record(port,**values)
    async def get(port,name):
        row=unpack(types[name],int(await pipe_get(PipeOut(dut,port,clk),clk,cycles=800)))
        record(port,**row)
        return row
    start=0xfffffc
    for q in range(4):
        await ActionMethod(dut,'configureQpAt',clk)(idx=q,cfg=bits('QpConfigHw',qpn=q+10,qpEpoch=1,initialPsn=start,enable=1))
    # All four QPs cross PSN wrap. W+1 probes use valid records but invalid PSNs.
    for q in range(4):
        qp=dict(qpn=10+q,qpEpoch=1)
        await put('wqeRegisterIn','WqeRegisterHw',**qp,requestId=q,psnBase=start,packetCount=w+1,
                  psnCount=w+1,messageLength=(w+1)*128,remoteAddr=0x10000*(q+1))
        resp=await get('wqeRegisterRespOut','WqeRegisterRespHw')
        assert resp['ok']
        for i in [w,*range(w)]:
            psn=(start+i)&0xffffff
            await put('packetReserveIn','PacketReserveHw',**qp,psn=psn,requestId=q,packetCount=w+1,
                      packetIndex=i,messageOffset=i*128,messageLength=(w+1)*128,payloadLength=128,
                      first=int(i==0),last=int(i==w),recordHandle=resp['recordHandle'])
            grant=await get('packetGrantOut','PacketGrantHw')
            assert grant['ok']==int(i<w)
            if i<w:
                # BSC splits Tuple2.first into fst/snd methods; a single deq
                # consumes both values, which are stable while held at head.
                tag=int(await ValueMethod(dut,'replayAllocateOut_first_fst',clk)())
                length=int(await ValueMethod(dut,'replayAllocateOut_first_snd',clk)())
                await ActionMethod(dut,'replayAllocateOut_deq',clk)()
                record('allocation',handle=tag,length=length)
                await put('sentEventIn','SentEventHw',**qp,psn=psn,packetIndex=i,
                          recordHandle=resp['recordHandle'],replayHandle=grant['replayHandle'])
    for q in range(4):
        await put('snapshotReqIn','SnapshotReqHw',qpn=q+10,qpEpoch=1)
        header=await get('snapshotHdrOut','SnapshotHdrHw')
        assert header['holeCount']==w
        for _ in range(w):
            await get('snapshotEntryOut','HoleEntry')
    # Abstract owner only: echo each exact retirement handle, no store in this OOC top.
    async def retire():
        output=PipeOut(dut,'replayRetireOut',clk)
        reply=PipeIn(dut,'replayRetiredIn',clk)
        for _ in range(w*4):
            value=int(await pipe_get(output,clk,cycles=1500))
            record('retire',handle=value)
            await pipe_put(reply,clk,value)
    task=cocotb.start_soon(retire())
    for q in range(4):
        await put('feedbackIn','FeedbackEventHw',qpn=q+10,qpEpoch=1,ackPsn=(start+w-1)&0xffffff)
    for _ in range(w*4):
        await get('releaseOut','RecordTerminateHw')
    await task
    await ClockCycles(clk,80)
    for port in ('releaseOut','replayRetireOut','replayAllocateOut','packetGrantOut'):
        assert not int(await ValueMethod(dut,port+'_notEmpty',clk)())


@cocotb.test(timeout_time=60000,timeout_unit='ns')
async def capacity(dut):
    for p in dut:
        if p._name.startswith('EN_'):
            p.value=0
    await reset_dut(dut)
    window=int(os.environ['WINDOW'])
    if window:
        await journal(dut,window)
    else:
        await table(dut)
    record('terminal')
