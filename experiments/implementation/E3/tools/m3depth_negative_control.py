"""Expected-failure malformed M3 packet control on the real scheduler top."""
import cocotb
from cocotb.triggers import RisingEdge
from openrdma_flow_tb.tx.bfm.m3 import TB, configure, send_packet
from openrdma_flow_tb.tx.model.m2 import PacketDescriptor, WIRE_LEGACY_PRIVATE
from openrdma_flow_tb.tx.model.m3 import MacIpConfig


@cocotb.test(timeout_time=100_000, timeout_unit="ns")
async def malformed_zero_payload_rejected(dut):
    tb = TB(dut)
    await tb.reset()
    cfg = MacIpConfig(srcMac=0x020000000001, dstMac=0x020000000002,
                      srcIp=0x0A000001, dstIp=0x0A000002)
    await configure(tb, cfg, channel_enable=1)
    # Inconsistent packetCount reaches the scheduler's descriptor well-formed
    # assertion even when a payload beat is present.
    desc = PacketDescriptor(requestId=1, qpn=0x010203, destQpn=0x0A0B0C,
        slotId=1, debugSeq=1, pmtu=4, psn=1, packetIndex=1, packetCount=1,
        opcode=2, remoteAddr=0x1122334455667788, remoteKey=0x99AABBCC,
        messageOffset=0, payloadLength=1, messageLength=1, isFirst=1, isLast=1,
        trafficClass=0, wireProfile=WIRE_LEGACY_PRIVATE, evProfileId=0,
        mrcMsn=0, mrcMsnValid=0)
    await send_packet(tb, desc, b"x")
    for _ in range(100):
        await RisingEdge(tb.clock)
    raise AssertionError("expected malformed descriptor assertion did not fire")
