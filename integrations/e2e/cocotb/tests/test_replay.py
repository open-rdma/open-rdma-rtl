"""Independent byte/identity oracles for replay lifetime and backpressure."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles
from openrdma_flow_tb.retx.bfm import recv, reset, send
from openrdma_flow_tb.retx.layouts import pack, unpack

WRITE = [("replayHandle", 32), ("beatIndex", 8), ("data", 1024)]
FETCH = [("fetchId", 16), ("replayHandle", 32), ("offset", 25),
         ("length", 13), ("token", 32)]
BEAT = [("fetchId", 16), ("data", 1024), ("keep", 128), ("sop", 1),
        ("eop", 1), ("valid", 1), ("last", 1)]


async def allocate(dut, handle, length):
    # The old store has no allocation port. Keeping this adapter permits the
    # same byte/readiness assertions to reproduce its failure on baseline RTL.
    if hasattr(dut, "allocateIn_notFull"):
        await send(dut, "allocateIn", (handle << 13) | length)


async def retire(dut, handle):
    if hasattr(dut, "retireIn_notFull"):
        await send(dut, "retireIn", handle)
        assert await recv(dut, "retiredOut") == handle


async def write(dut, handle, index, byte):
    await send(dut, "writeIn", pack(WRITE, dict(
        replayHandle=handle, beatIndex=index,
        data=int.from_bytes(bytes([byte]) * 128, "little"))))


async def fetch(dut, handle, length, fetch_id=1):
    await send(dut, "fetchReqIn", pack(FETCH, dict(
        fetchId=fetch_id, replayHandle=handle, length=length)))


@cocotb.test()
async def test_snapshot_is_not_readable_until_committed(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await allocate(dut, 64, 256)
    await write(dut, 64, 0, 0x35)
    await fetch(dut, 64, 256)
    for _ in range(30):
        await ClockCycles(dut.CLK, 1)
        assert not int(dut.fetchBeatOut_notEmpty.value), "partially captured payload exposed"
    await write(dut, 64, 1, 0xA7)
    for index, byte in enumerate((0x35, 0xA7)):
        beat = unpack(BEAT, await recv(dut, "fetchBeatOut"))
        assert beat["valid"] == 1 and beat["fetchId"] == 1
        assert beat["data"].to_bytes(128, "little") == bytes([byte]) * 128
        assert beat["keep"] == (1 << 128) - 1
        assert (beat["sop"], beat["eop"]) == (int(index == 0), int(index == 1))


@cocotb.test()
async def test_stale_handle_and_writer_cannot_alias_reuse(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await allocate(dut, 64, 128)
    await write(dut, 64, 0, 0x11)
    await retire(dut, 64)
    await allocate(dut, 128, 128)
    await write(dut, 128, 0, 0x22)
    await write(dut, 64, 0, 0xEE)
    await fetch(dut, 64, 128)
    invalid = unpack(BEAT, await recv(dut, "fetchBeatOut"))
    assert invalid["valid"] == 0, "stale handle fetched a new owner's payload"
    await fetch(dut, 128, 128, 2)
    beat = unpack(BEAT, await recv(dut, "fetchBeatOut"))
    assert beat["valid"] == 1 and beat["fetchId"] == 2
    assert beat["data"].to_bytes(128, "little") == bytes([0x22]) * 128


@cocotb.test()
async def test_blocked_fetch_keeps_payload_owned(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await allocate(dut, 64, 4096)
    for index in range(32):
        await write(dut, 64, index, index + 1)
    await fetch(dut, 64, 4096)
    if hasattr(dut, "retireIn_notFull"):
        await send(dut, "retireIn", 64)
    await ClockCycles(dut.CLK, 40)
    if hasattr(dut, "retiredOut_notEmpty"):
        assert not int(dut.retiredOut_notEmpty.value), "retired a borrowed payload"
    for index in range(32):
        beat = unpack(BEAT, await recv(dut, "fetchBeatOut"))
        assert beat["valid"] == 1
        assert beat["data"].to_bytes(128, "little") == bytes([index + 1]) * 128
        assert beat["eop"] == int(index == 31)
    if hasattr(dut, "retiredOut_notEmpty"):
        assert await recv(dut, "retiredOut") == 64
    await allocate(dut, 128, 128)
    await write(dut, 128, 0, 0xBB)
    await fetch(dut, 128, 128, 2)
    beat = unpack(BEAT, await recv(dut, "fetchBeatOut"))
    assert beat["data"].to_bytes(128, "little") == bytes([0xBB]) * 128


@cocotb.test()
async def test_cancel_partial_capture_and_reuse_repeatedly(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    previous = None
    for generation in range(1, 129):
        handle = generation << 6
        await allocate(dut, handle, 256)
        await write(dut, handle, 0, generation & 0xFF)
        if previous is not None:
            await write(dut, previous, 1, 0xEE)
        # Reset/cancel is permitted to retire an incomplete writer, provided
        # there is no admitted reader. Late FIFO copies retain the old tag.
        await retire(dut, handle)
        await fetch(dut, handle, 256, generation)
        invalid = unpack(BEAT, await recv(dut, "fetchBeatOut"))
        assert invalid["valid"] == 0
        previous = handle
