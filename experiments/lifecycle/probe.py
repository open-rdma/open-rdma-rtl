"""QP reset, outstanding copy, late writer and delayed physical retire ack."""
import json
import os
from pathlib import Path
import re

import cocotb
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time
from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeIn, PipeOut, ValueMethod
from openrdma_flow_tb.rx.bfm.common import reset_dut, pipe_put, pipe_get
from openrdma_flow_tb.retx.layouts import pack, unpack


def layouts():
    # Only generated flat Bit structs are used at these BSC ports, MSB first.
    text = Path(os.environ['RETX_GENERATED_DIR'], 'bsv/RetxTypes.bsv').read_text()
    return {name: [(field, int(width)) for width, field in re.findall(r'Bit#\((\d+)\)\s+(\w+);', body)]
            for body, name in re.findall(r'typedef struct \{([^{}]+)\}\s+(\w+) deriving', text)}


@cocotb.test(timeout_time=60000, timeout_unit='ns')
async def lifecycle(dut):
    for port in dut:
        if port._name.startswith('EN_'):
            port.value = 0
    clk = dut.CLK
    await reset_dut(dut)
    fields = layouts()
    path = Path(os.environ['LEDGER'])

    def event(kind, **attrs):
        with path.open('a') as f:
            f.write(json.dumps(dict(event=kind, time_ns=int(get_sim_time('ns')), epoch=epoch, **attrs))+'\n')

    def bits(name, **kwargs):
        layout = fields['Retx'+name]
        assert set(kwargs) <= {k for k,_ in layout}
        return pack(layout, kwargs, strict=True)

    async def put(port, name, **kwargs):
        await pipe_put(PipeIn(dut, 'manager_'+port, clk), clk, bits(name, **kwargs), cycles=500)
        event(port, **kwargs)

    async def get(port, name):
        value = await pipe_get(PipeOut(dut, 'manager_'+port, clk), clk, cycles=800)
        row = unpack(fields['Retx'+name], int(value))
        event(port, **row)
        return row

    async def capture(tag, index, byte):
        data = int.from_bytes(bytes([byte])*128, 'big')
        await pipe_put(PipeIn(dut, 'capture', clk), clk, tag<<1032 | index<<1024 | data)
        event('capture', tag=tag, index=index, data=data)

    async def reset():
        await ActionMethod(dut,'manager_resetQp',clk)(qpn=qpn)
        event('reset')
        release = await get('releaseOut','RecordTerminateHw')
        assert release['qpEpoch']==epoch and release['recordHandle']==handle

    async def held(stage):
        for _ in range(100):
            await ClockCycles(clk,1)
            assert not int(await complete(qpn=qpn)), stage
        event(stage, cycles=100)

    qpn, psn = 7, 100
    hold = ActionMethod(dut,'hold',clk)
    complete = ValueMethod(dut,'manager_resetComplete',clk)
    await ActionMethod(dut,'manager_configure',clk)(hostSession=0x1234,nicSession=0xbad)
    old = None
    for epoch in range(1,5):
        await hold(fetch=1,ack=1)
        await ActionMethod(dut,'manager_configureQpAt',clk)(idx=0,cfg=bits('QpConfigHw',
            qpn=qpn,qpEpoch=epoch,initialPsn=psn,enable=1))
        await ClockCycles(clk,6)
        common = dict(qpn=qpn,qpEpoch=epoch)
        await put('wqeRegisterIn','WqeRegisterHw',**common,requestId=epoch,psnBase=psn,psnCount=1,
                  packetCount=1,messageLength=256,opcode=9,pmtu=1,destQpn=qpn)
        resp = await get('wqeRegisterRespOut','WqeRegisterRespHw')
        assert resp['ok']
        handle=resp['recordHandle']
        await put('packetReserveIn','PacketReserveHw',**common,requestId=epoch,psn=psn,packetCount=1,
                  payloadLength=256,messageLength=256,opcode=9,first=1,last=1,recordHandle=handle)
        grant=await get('packetGrantOut','PacketGrantHw')
        assert grant['ok']
        tag=grant['replayHandle']
        if old is not None:
            assert old+64==tag
            await capture(old,0,0xee)
            await put('feedbackIn','FeedbackEventHw',qpn=qpn,qpEpoch=epoch-1,ackPsn=psn,sackBase=psn+1)
        await capture(tag,0,epoch*2)
        if epoch==1:
            await reset()  # cancel a partially written snapshot, no SENT yet
        else:
            await capture(tag,1,epoch*2+1)
            await put('sentEventIn','SentEventHw',**common,psn=psn,recordHandle=handle,replayHandle=tag)
            await ClockCycles(clk,24)
            await put('snapshotReqIn','SnapshotReqHw',**common,requestId=epoch)
            header=await get('reportHeaderOut','ReportHeader')
            assert header['hole_count']==1 and header['ack_psn']==99
            if epoch==3:
                # An outstanding M10 report still owes entry and notification.
                await reset()
            hole=await get('reportEntryOut','HoleEntry')
            note=await get('notificationOut','NotificationHw')
            assert hole['record_handle']==handle and note['qpEpoch']==epoch
            if epoch!=3:
                await put('retryIn','RetryEntry',retry_request_id=epoch,host_session_id=0x1234,qpn=qpn,
                          trigger_reason=2,qp_epoch=epoch,psn=psn,record_handle=handle,
                          report_generation=header['report_generation'],expected_request_id=epoch)
                assert (await get('resultOut','RetryResultHw'))['status']==1
                await reset()
                await held('lease_blocked')
                await hold(fetch=0,ack=1)
                event('resume_fetch')
                desc=await get('m3DescOut','M3DescHw')
                assert desc['psn']==psn and desc['qpEpoch']==epoch
                for i in range(2):
                    beat=await get('m3BeatOut','M3BeatHw')
                    assert beat['data'].to_bytes(128,'big')==bytes([epoch*2+i])*128
                assert (await get('resultOut','RetryResultHw'))['status']==2
                done=await pipe_get(PipeOut(dut,'manager_retryDoneOut',clk),clk,cycles=200)
                assert int(done)==tag
                event('lease_done', tag=int(done))
        await held('ack_blocked')
        await hold(fetch=0,ack=0)
        event('resume_ack')
        for _ in range(400):
            await ClockCycles(clk,1)
            if int(await complete(qpn=qpn)):
                break
        else:
            raise AssertionError('reset did not retire resources')
        event('reset_complete')
        old=tag
        await ClockCycles(clk,16)
        for port in ('releaseOut','retryDoneOut','resultOut','m3BeatOut','m3DescOut'):
            assert not int(getattr(dut,'manager_'+port+'_notEmpty').value),port
    event('terminal')
