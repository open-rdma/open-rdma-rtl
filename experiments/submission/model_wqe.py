"""Frozen first-party full-WQE submission/control/dataflow model (B0/B1).

This is an explicitly NON-STANDARD, model-only 128-byte WQE format.  It is not
an InfiniBand/RoCE WQE and makes no interoperability claim.  B0 (CPU producer)
and B1 (GPU producer) construct this same record and both make the NIC perform
the complete dependent WQE fetch/decode.  The format and all service rates are
frozen in code before running any performance comparison.

Wire format (little endian, eight 64-bit words plus eight zero words)::

  offset bits  width field             provenance / semantics
  0x00   0    32   magic                ORWQ model constant 0x5751524f
          32    8   version             model schema version, currently 1
          40    8   flags               reserved, must be zero
          48   16   reserved            must be zero
  0x08   0    24   qpn                  TxMvp qpn, model accepts 0..3
          24   18   slot_id             TxDmaReadRequest.slotId, model 0..15
          42   16   request_id          TxDmaReadRequest.requestId
          58    4   debug_seq           TxDmaReadRequest.debugSeq
  0x10   0    32   payload_length       TxDmaReadRequest.messageLength
          32    3   pmtu                TxMvp PMTU_BYTES code, 0..4
          35   18   psn_count           header-aware packet count, derived
          53   11   reserved            must be zero
  0x18   0    24   start_psn            TxDmaReadRequest.startPsn
          24   32   remote_key          TxDmaReadRequest.remoteKey
          56    8   reserved            must be zero
  0x20   0    64   remote_addr         first remote byte address
  0x28   0    64   local_addr           first physical byte address in this model
  0x30   0    64   control_sha256       first 8 bytes of control digest
  0x38   0    64   payload_sha256       first 8 bytes of logical payload digest
  0x40..0x7f     reserved            all 64 bytes must be zero

The control digest is SHA-256 of the UTF-8 canonical JSON of semantic_request()
with the two digest fields omitted (compact separators, sorted keys).  The
payload digest is SHA-256 of bytes(data_byte(addr) for addr in local range).
Digests are workload-derived metadata supplied by the workload builder; this
model does NOT invent a cost for the digest algorithm.  They are integrity
checks, not cryptographic or production security claims.

Instruction/operation accounting (declared model granularity, NOT measurements):
  * producer construction: 20 abstract source instructions/request: 4 operand
    loads, 8 field/control-digest operations, 8 payload-digest operations.  The
    digest operands are precomputed by make_workload(); no payload scan is hidden.
  * WQE publication: 16 8-byte producer stores/request, 128 control bytes.
    B0 constructs in host memory; B1 constructs in GPU memory.
  * Producer-to-NIC transfer: the complete 128-byte WQE is copied into a bounded
    NIC-resident WQE ring (B0 host->NIC, B1 GPU->NIC).  The default one-cycle
    128-byte transfer is a declared assumption, not a PCIe measurement.  Both
    paths count dbrec and doorbell as 8-byte producer-to-NIC writes.
  * NIC dependent fetch: reads that NIC-resident WQE back completely.  Defaults
    are eight 16-byte reads and eight decode cycles per request; both are frozen
    SimConfig sensitivity parameters and identical for B0/B1.
  * DMA: abstract requests are split at 1024-byte and 4-KiB boundaries, matching
    dma_phasea.MAX_DMA_BURST/PHYSICAL_BOUNDARY.  One request issues per cycle;
    one outstanding chunk receives up to 128 data bytes/cycle after latency.
    Completions feed a per-message reorder buffer.  Payload is handed downstream
    at at most 128 bytes/cycle, one beat/cycle globally.  Bounded stall refuses
    payload service on every stall_period-th cycle (default every fourth cycle).

Producers issue one abstract operation/cycle.  Each producer record completes
construction, 16 WQE stores, WQE transfer, dbrec and doorbell before the next
record starts; there is no overlap hidden in the producer.  NIC jobs are serviced
FIFO, followed by configured fetch and decode cycles.  Payload DMA cannot issue
until that job's request_ready is true after full fetch/decode.  Events use the
canonical shared openrdma_flow_tb.evidence aggregate_events envelope.
control_operation events add kind/bytes/granularity/index attributes; their
association is attrs.request_id, while attrs.msg is omitted because the evidence
aggregator treats custom event indexes as per-message identity.  Payload bytes
are reported on payload_last (cumulative per message); intermediate payload
events carry zero counted bytes to avoid double-counting in aggregate_events.
All times are integer model cycles, never ns or hardware performance.  tx_commit
is M3 channel-buffer admission, not wire transmission or ACK.  One tx_commit is
emitted per wire packet with packet index, PSN, packet_count and packet bytes;
these model admissions are scheduled together one cycle after the logical
payload completes and are not claimed as actual RTL commit timing.  Canonical
endpoints are m0.decoder_input for doorbell acceptance and m0.request_output
for decoded request acceptance.  Default model clock conversion belongs to
evidence.
"""
from __future__ import annotations

import hashlib
import heapq
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

SCHEMA_VERSION = 1
MODEL_ID = "openrdma-first-party-full-wqe-model-v1"
WQE_SIZE = 128
WQE_ALIGNMENT = 8
MAGIC = 0x5751524F
PMTU_BYTES = {0: 256, 1: 512, 2: 1024, 3: 2048, 4: 4096}
MAX_DMA_BURST = 1024
PHYSICAL_BOUNDARY = 4096
MAX_U64 = (1 << 64) - 1
MAX_MESSAGE = 1 << 25
PRODUCER_CONSTRUCTION_INSTRUCTIONS = 20
NIC_DECODE_INSTRUCTIONS = 8


class WQEError(ValueError):
    """A WQE or semantic request violates the frozen schema."""


def data_byte(address: int) -> int:
    """Exact byte function from shared tx/model/dma_phasea.py."""
    return (address * 0x9E + 0x47) & 0xFF


def logical_payload(local_addr: int, length: int) -> bytes:
    if local_addr < 0 or length < 0 or local_addr + length - 1 > MAX_U64:
        raise WQEError("payload address range overflows u64")
    return bytes(data_byte(address) for address in range(local_addr, local_addr + length))


def packet_count(length: int, pmtu: int) -> int:
    """Header-aware count: first packet budget PMTU-28, continuations PMTU-12."""
    if pmtu not in PMTU_BYTES or not 1 <= length <= MAX_MESSAGE:
        raise WQEError("invalid payload length or PMTU")
    first_limit = PMTU_BYTES[pmtu] - 28
    continuation_limit = PMTU_BYTES[pmtu] - 12
    if length <= first_limit:
        return 1
    return 1 + (length - first_limit + continuation_limit - 1) // continuation_limit


def _range(name: str, value: int, bits: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < (1 << bits):
        raise WQEError(f"{name} must be an unsigned {bits}-bit integer")
    return value


@dataclass(frozen=True)
class RequestSpec:
    """Path-independent semantic request, also the compact/B2 comparison API."""

    request_id: int
    qpn: int
    slot_id: int
    debug_seq: int
    payload_length: int
    pmtu: int
    start_psn: int
    remote_addr: int
    remote_key: int
    local_addr: int

    def validate(self) -> None:
        for name, bits in (("request_id", 16), ("qpn", 24), ("slot_id", 18),
                           ("debug_seq", 4), ("pmtu", 3), ("start_psn", 24),
                           ("remote_addr", 64), ("remote_key", 32),
                           ("local_addr", 64)):
            _range(name, getattr(self, name), bits)
        if self.qpn >= 4 or self.slot_id >= 16:
            raise WQEError("this model supports qpn 0..3 and slot_id 0..15")
        if self.pmtu not in PMTU_BYTES:
            raise WQEError("invalid PMTU code")
        if isinstance(self.payload_length, bool) or not isinstance(self.payload_length, int):
            raise WQEError("payload_length must be an integer")
        if not 1 <= self.payload_length <= MAX_MESSAGE:
            raise WQEError("payload_length outside model range")
        if self.local_addr + self.payload_length - 1 > MAX_U64:
            raise WQEError("local payload range overflows u64")
        if self.remote_addr + self.payload_length - 1 > MAX_U64:
            raise WQEError("remote payload range overflows u64")

    @property
    def psn_count(self) -> int:
        return packet_count(self.payload_length, self.pmtu)

    def payload(self) -> bytes:
        self.validate()
        return logical_payload(self.local_addr, self.payload_length)

    def payload_sha256(self) -> str:
        return hashlib.sha256(self.payload()).hexdigest()

    def control_sha256(self) -> str:
        self.validate()
        record = {
            "request_id": self.request_id, "qpn": self.qpn, "slot_id": self.slot_id,
            "debug_seq": self.debug_seq, "payload_length": self.payload_length,
            "pmtu": self.pmtu, "pmtu_bytes": PMTU_BYTES[self.pmtu],
            "start_psn": self.start_psn, "psn_count": self.psn_count,
            "remote_addr": self.remote_addr, "remote_key": self.remote_key,
            "local_addr": self.local_addr,
        }
        raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


def semantic_request(spec: RequestSpec) -> dict[str, Any]:
    """Canonical B0/B1/B2 semantic record; exactly identical for all paths."""
    spec.validate()
    return {
        "request_id": spec.request_id,
        "qpn": spec.qpn,
        "slot_id": spec.slot_id,
        "debug_seq": spec.debug_seq,
        "payload_length": spec.payload_length,
        "pmtu": spec.pmtu,
        "pmtu_bytes": PMTU_BYTES[spec.pmtu],
        "start_psn": spec.start_psn,
        "psn_count": spec.psn_count,
        "remote_addr": spec.remote_addr,
        "remote_key": spec.remote_key,
        "local_addr": spec.local_addr,
        "control_sha256": spec.control_sha256(),
        "payload_sha256": spec.payload_sha256(),
    }


def dma_chunks(spec: RequestSpec) -> list[dict[str, Any]]:
    """Canonical logical DMA extents; completion data derives from memory."""
    spec.validate()
    chunks = []
    offset = 0
    while offset < spec.payload_length:
        address = spec.local_addr + offset
        length = min(spec.payload_length - offset, MAX_DMA_BURST,
                     PHYSICAL_BOUNDARY - (address % PHYSICAL_BOUNDARY))
        part = logical_payload(address, length)
        chunks.append({
            "request_id": spec.request_id,
            "dma_seq": len(chunks),
            "physical_addr": address,
            "length": length,
            "message_offset": offset,
            "is_first": int(offset == 0),
            "is_last": int(offset + length == spec.payload_length),
            "remote_addr": spec.remote_addr + offset,
            "data_sha256": hashlib.sha256(part).hexdigest(),
        })
        offset += length
    return chunks


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def packet_payload_lengths(length: int, pmtu: int) -> list[int]:
    """Legacy-private wire-profile payload lengths (PMTU-28 then PMTU-12)."""
    if pmtu not in PMTU_BYTES or not 1 <= length <= MAX_MESSAGE:
        raise WQEError("invalid payload length or PMTU")
    result = [min(length, PMTU_BYTES[pmtu] - 28)]
    remaining = length - result[0]
    while remaining:
        size = min(remaining, PMTU_BYTES[pmtu] - 12)
        result.append(size)
        remaining -= size
    return result


def schema() -> dict[str, Any]:
    """Return the frozen human/machine-readable schema and provenance."""
    fields = [
        (0, 32, "magic", "ORWQ model constant"),
        (32, 8, "version", "first-party schema version"),
        (40, 8, "flags", "reserved zero"),
        (48, 16, "reserved", "reserved zero"),
        (64, 24, "qpn", "TxDmaReadRequest.qpn"),
        (88, 18, "slot_id", "TxDmaReadRequest.slotId"),
        (106, 16, "request_id", "TxDmaReadRequest.requestId"),
        (122, 4, "debug_seq", "TxDmaReadRequest.debugSeq"),
        (128, 32, "payload_length", "TxDmaReadRequest.messageLength"),
        (160, 3, "pmtu", "TxMvp QpEntry.pmtu"),
        (163, 18, "psn_count", "derived header-aware packet count"),
        (181, 11, "reserved", "reserved zero"),
        (192, 24, "start_psn", "TxDmaReadRequest.startPsn"),
        (216, 32, "remote_key", "TxDmaReadRequest.remoteKey"),
        (248, 8, "reserved", "reserved zero"),
        (256, 64, "remote_addr", "first remote address"),
        (320, 64, "local_addr", "first physical address; identity VA mapping"),
        (384, 64, "control_sha256", "first eight digest bytes, integrity metadata"),
        (448, 64, "payload_sha256", "first eight digest bytes, integrity metadata"),
        (512, 512, "reserved", "reserved zero"),
    ]
    return {
        "model_id": MODEL_ID,
        "version": SCHEMA_VERSION,
        "standard_ib_wqe": False,
        "size_bytes": WQE_SIZE,
        "alignment_bytes": WQE_ALIGNMENT,
        "byte_order": "little",
        "fields": [{"offset": o, "offset_hex": hex(o), "width_bits": w,
                    "name": n, "provenance": p} for o, w, n, p in fields],
        "schema_sha256": hashlib.sha256(json.dumps(fields, sort_keys=True,
                                                   separators=(",", ":")).encode()).hexdigest(),
        "service_rates_per_cycle": {
            "producer_operations": 1,
            "nic_wqe_fetch_bytes": "config.nic_wqe_fetch_bytes_per_cycle",
            "nic_decode_instructions": "config.nic_decode_cycles",
            "producer_to_nic_wqe_transfer_bytes": "config.producer_wqe_transfer_bytes_per_cycle",
            "dma_request_issues": 1,
            "dma_completion_data_bytes": 128,
            "payload_beats": 1,
            "payload_bytes": 128,
        },
    }


def pack_wqe(spec: RequestSpec) -> bytes:
    """Encode a validated RequestSpec into the fixed 128-byte model WQE."""
    record = semantic_request(spec)
    words = [0] * 16
    words[0] = MAGIC | (SCHEMA_VERSION << 32)
    words[1] = (spec.qpn | (spec.slot_id << 24) | (spec.request_id << 42)
                | (spec.debug_seq << 58))
    words[2] = (spec.payload_length | (spec.pmtu << 32) | (spec.psn_count << 35))
    words[3] = spec.start_psn | (spec.remote_key << 24)
    words[4] = spec.remote_addr
    words[5] = spec.local_addr
    words[6] = int.from_bytes(bytes.fromhex(record["control_sha256"])[:8], "little")
    words[7] = int.from_bytes(bytes.fromhex(record["payload_sha256"])[:8], "little")
    return b"".join(word.to_bytes(8, "little") for word in words)


def unpack_wqe(raw: bytes | bytearray | memoryview, *, expected: RequestSpec | None = None) -> RequestSpec:
    """Strict decode: exact size, constants/reserved bits, ranges, and digests.

    If expected is supplied, every decoded semantic field must also match it.
    Wrong fingerprints and expected-field mismatches raise WQEError, never a
    best-effort request.  WQE address alignment is checked by MemoryModel.
    """
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise WQEError("WQE must be bytes-like")
    raw = bytes(raw)
    if len(raw) != WQE_SIZE:
        raise WQEError(f"WQE length must be {WQE_SIZE}, got {len(raw)}")
    words = [int.from_bytes(raw[i:i + 8], "little") for i in range(0, WQE_SIZE, 8)]
    if words[0] & 0xFFFFFFFF != MAGIC:
        raise WQEError("bad WQE magic")
    if (words[0] >> 32) & 0xFF != SCHEMA_VERSION:
        raise WQEError("unsupported WQE version")
    if words[0] >> 40:
        raise WQEError("nonzero WQE flags/reserved bits")
    if (words[2] >> 53) or (words[3] >> 56) or any(words[8:]):
        raise WQEError("nonzero reserved WQE bits/bytes")
    spec = RequestSpec(
        request_id=(words[1] >> 42) & 0xFFFF,
        qpn=words[1] & 0xFFFFFF,
        slot_id=(words[1] >> 24) & 0x3FFFF,
        debug_seq=(words[1] >> 58) & 0xF,
        payload_length=words[2] & 0xFFFFFFFF,
        pmtu=(words[2] >> 32) & 7,
        start_psn=words[3] & 0xFFFFFF,
        remote_addr=words[4],
        remote_key=(words[3] >> 24) & 0xFFFFFFFF,
        local_addr=words[5],
    )
    try:
        record = semantic_request(spec)
    except WQEError:
        raise
    if words[6] != int.from_bytes(bytes.fromhex(record["control_sha256"])[:8], "little"):
        raise WQEError("wrong WQE control fingerprint")
    if words[7] != int.from_bytes(bytes.fromhex(record["payload_sha256"])[:8], "little"):
        raise WQEError("wrong WQE payload fingerprint")
    if expected is not None and asdict(expected) != asdict(spec):
        raise WQEError(f"decoded WQE does not match expected request: {asdict(spec)} != {asdict(expected)}")
    return spec


def validate_wqe_address(address: int) -> None:
    _range("wqe_address", address, 64)
    if address % WQE_ALIGNMENT:
        raise WQEError("WQE address is not 8-byte aligned")
    if address + WQE_SIZE - 1 > MAX_U64:
        raise WQEError("WQE address range overflows u64")


class MemoryModel:
    """Deterministic byte memory; uninitialized and out-of-range reads fail."""

    def __init__(self) -> None:
        self._bytes: dict[int, int] = {}

    def write(self, address: int, data: Iterable[int], *, alignment: int = 1) -> None:
        if alignment <= 0 or alignment & (alignment - 1):
            raise WQEError("alignment must be a power of two")
        _range("write_address", address, 64)
        data = bytes(data)
        if not data:
            return
        if address % alignment:
            raise WQEError("misaligned memory write")
        if address + len(data) - 1 > MAX_U64:
            raise WQEError("write range overflows u64")
        for offset, value in enumerate(data):
            self._bytes[address + offset] = value

    def read(self, address: int, length: int, *, alignment: int = 1) -> bytes:
        if not 1 <= length <= MAX_U64:
            raise WQEError("negative or excessively large read length")
        _range("read_address", address, 64)
        if alignment <= 0 or alignment & (alignment - 1):
            raise WQEError("alignment must be a power of two")
        if address % alignment:
            raise WQEError("misaligned memory read")
        if address + length - 1 > MAX_U64:
            raise WQEError("read range overflows u64")
        try:
            return bytes(self._bytes[address + offset] for offset in range(length))
        except KeyError as exc:
            raise WQEError(f"read of uninitialized memory at {exc.args[0]:#x}") from exc


@dataclass(frozen=True)
class SimConfig:
    """Declared model parameters; every field is recorded in the result."""

    messages: int = 32
    payload_size: int = 1024
    qps: int = 1
    dma_outstanding: int = 4
    dma_latency: int = 20
    # Opt-in experiment-local latency scan; original required matrix unchanged.
    dma_latency_scan: bool = False
    completion_order: str = "in_order"
    stall: str = "none"
    stall_period: int = 4
    pmtu: int = 2
    wqe_base: int = 0x000400000000
    payload_base: int = 0x100000000000
    remote_base: int = 0x200000000000
    payload_lane_offset: int = 64
    nic_wqe_fetch_bytes_per_cycle: int = 16
    nic_decode_cycles: int = NIC_DECODE_INSTRUCTIONS
    producer_wqe_transfer_bytes_per_cycle: int = 128
    max_cycles: int = 2_000_000

    def validate(self) -> None:
        for name in ("messages", "payload_size", "qps", "dma_outstanding",
                     "dma_latency", "stall_period", "pmtu", "max_cycles",
                     "nic_wqe_fetch_bytes_per_cycle", "nic_decode_cycles",
                     "producer_wqe_transfer_bytes_per_cycle"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise WQEError(f"{name} must be an integer")
        if not 1 <= self.messages <= 65536:
            raise WQEError("messages must be in 1..65536")
        if not 1 <= self.payload_size <= MAX_MESSAGE:
            raise WQEError("invalid payload_size")
        if self.qps not in (1, 2, 4):
            raise WQEError("qps must be 1, 2, or 4")
        if self.dma_outstanding not in (1, 2, 4, 8):
            raise WQEError("dma_outstanding must be 1, 2, 4, or 8")
        if not isinstance(self.dma_latency_scan, bool):
            raise WQEError("dma_latency_scan must be boolean")
        if self.dma_latency_scan:
            if not 0 <= self.dma_latency <= 1024:
                raise WQEError("bounded DMA latency scan must be in 0..1024 model cycles")
        elif self.dma_latency not in (0, 20, 100):
            raise WQEError("dma_latency must be 0, 20, or 100 model cycles")
        if self.completion_order not in ("in_order", "reverse_batch"):
            raise WQEError("completion_order must be in_order or reverse_batch")
        if self.stall not in ("none", "bounded"):
            raise WQEError("stall must be none or bounded")
        if self.stall_period < 1:
            raise WQEError("stall_period must be positive")
        if self.pmtu not in PMTU_BYTES:
            raise WQEError("invalid PMTU")
        if self.payload_lane_offset < 0:
            raise WQEError("payload_lane_offset must be nonnegative")
        if self.nic_wqe_fetch_bytes_per_cycle not in (8, 16, 32, 64, 128):
            raise WQEError("NIC WQE fetch service must be 8, 16, 32, 64, or 128 bytes/cycle")
        if self.nic_decode_cycles < 1:
            raise WQEError("nic_decode_cycles must be positive")
        if self.producer_wqe_transfer_bytes_per_cycle not in (8, 16, 32, 64, 128):
            raise WQEError("producer WQE transfer must be 8, 16, 32, 64, or 128 bytes/cycle")
        for name in ("wqe_base", "payload_base", "remote_base"):
            _range(name, getattr(self, name), 64)
        validate_wqe_address(self.wqe_base)
        if (self.wqe_base >> 32) == (self.payload_base >> 32):
            raise WQEError("WQE and payload regions overlap at 4-GiB granularity")


@dataclass(frozen=True)
class Workload:
    specs: tuple[RequestSpec, ...]
    config: SimConfig

    def semantics(self) -> list[dict[str, Any]]:
        return [semantic_request(spec) for spec in self.specs]

    def chunks(self) -> list[dict[str, Any]]:
        return [chunk for spec in self.specs for chunk in dma_chunks(spec)]


def make_workload(config: SimConfig) -> Workload:
    """Build the path-independent request workload once for B0/B1/B2."""
    config.validate()
    next_psn = [0] * config.qps
    specs = []
    stride = (config.payload_size + config.payload_lane_offset
              + PHYSICAL_BOUNDARY - 1) // PHYSICAL_BOUNDARY * PHYSICAL_BOUNDARY
    for index in range(config.messages):
        qpn = index % config.qps
        spec = RequestSpec(
            request_id=index & 0xFFFF,
            qpn=qpn,
            slot_id=index % 16,
            debug_seq=index & 0xF,
            payload_length=config.payload_size,
            pmtu=config.pmtu,
            start_psn=next_psn[qpn],
            remote_addr=config.remote_base + index * stride,
            remote_key=0x40000000 + qpn,
            local_addr=config.payload_base + index * stride + config.payload_lane_offset,
        )
        spec.validate()
        specs.append(spec)
        next_psn[qpn] = (next_psn[qpn] + spec.psn_count) & 0xFFFFFF
    return Workload(tuple(specs), config)


def compare_semantics(left: Workload, right: Workload) -> bool:
    """Exact comparison of request semantics and all logical DMA extents."""
    return left.semantics() == right.semantics() and left.chunks() == right.chunks()


@dataclass
class SimResult:
    model_id: str
    path: str
    config: dict[str, Any]
    schema: dict[str, Any]
    events: list[dict[str, Any]]
    semantic_requests: list[dict[str, Any]]
    dma_chunks: list[dict[str, Any]]
    summary: dict[str, Any]
    memory: MemoryModel

    def evidence_aggregate(self, clock_period_ns: float = 2.0) -> dict[str, Any]:
        """Lazy import keeps this first-party model stdlib-only."""
        from openrdma_flow_tb.evidence import aggregate_events
        return aggregate_events(self.events, clock_period_ns=clock_period_ns)


@dataclass
class _Job:
    msg: int
    state: str = "fetch"
    cycles_left: int = 0
    raw: bytearray = field(default_factory=bytearray)
    request: RequestSpec | None = None
    request_ready: bool = False
    issued: int = 0
    completed: int = 0
    reorder: dict[int, bytes] = field(default_factory=dict)
    payload_offset: int = 0
    payload_started: bool = False
    issued_chunks: list[dict[str, Any]] = field(default_factory=list)
    completed_chunks: set[int] = field(default_factory=set)


def _summary(events: list[dict[str, Any]], config: dict[str, Any],
             message_count: int, high_water: dict[str, int],
             steady_skip_messages: int | None = None) -> dict[str, Any]:
    operations: dict[str, dict[str, Any]] = {}
    for event in events:
        if event["event"] != "control_operation":
            continue
        attrs = event["attrs"]
        key = f'{event["endpoint"]}:{attrs["kind"]}'
        slot = operations.setdefault(key, {"count": 0, "bytes": 0, "granularity": attrs["granularity"]})
        slot["count"] += 1
        slot["bytes"] += attrs["bytes"]
    operation_indices: dict[str, int] = {}
    for event in events:
        if event["event"] != "control_operation":
            continue
        key = (event["endpoint"], event["attrs"]["event_key"])
        operation_indices[key] = operation_indices.get(key, -1) + 1
        event["attrs"]["index"] = operation_indices[key]

    operation_indices: dict[str, int] = {}
    for event in events:
        if event["event"] != "control_operation":
            continue
        key = (event["endpoint"], event["attrs"]["event_key"])
        operation_indices[key] = operation_indices.get(key, -1) + 1
        event["attrs"]["index"] = operation_indices[key]
    # Custom control_operation events have no evidence identity requirement;
    # omit msg so aggregate_events never treats operation indexes as msg IDs.
    # Retain request_id as the explicit operation-to-request association.
    for event in events:
        if event["event"] == "control_operation":
            event["attrs"].pop("msg", None)

    steady = sorted(event["time"] for event in events if event["event"] == "doorbell_accepted")
    skip = (steady_skip_messages if steady_skip_messages is not None
            else min(max(1, message_count // 4), max(0, len(steady) - 1)))
    intervals = [b - a for a, b in zip(steady[skip:], steady[skip + 1:])]
    return {
        "model_only": True,
        "not_standard_ib_layout": True,
        "path": config["_path"],
        "requests": message_count,
        "payload_bytes_per_request": config["payload_size"],
        "control_operations": operations,
        "control_instruction_counts": {
            "producer_construction_per_request": PRODUCER_CONSTRUCTION_INSTRUCTIONS,
            "producer_construction_total": PRODUCER_CONSTRUCTION_INSTRUCTIONS * message_count,
            "nic_decode_per_request": config["nic_decode_cycles"],
            "nic_decode_total": config["nic_decode_cycles"] * message_count,
        },
        "control_bytes_per_request": {
            "wqe": WQE_SIZE, "dbrec": 8, "doorbell": 8,
            "host_transfer": 0 if config["_path"] == "B1" else WQE_SIZE,
            "gpu_transfer": WQE_SIZE if config["_path"] == "B1" else 0,
            "nic_wqe_dependent_read": WQE_SIZE,
        },
        "wqe_write_operations_per_request": 16,
        "dbrec_write_operations_per_request": 1,
        "doorbell_write_operations_per_request": 1,
        "host_transfer_operations_per_request": (
            0 if config["_path"] == "B1" else
            (WQE_SIZE + config["producer_wqe_transfer_bytes_per_cycle"] - 1)
            // config["producer_wqe_transfer_bytes_per_cycle"]),
        "gpu_transfer_operations_per_request": (
            (WQE_SIZE + config["producer_wqe_transfer_bytes_per_cycle"] - 1)
            // config["producer_wqe_transfer_bytes_per_cycle"]
            if config["_path"] == "B1" else 0),
        "nic_dependent_wqe_read_operations_per_request": (
            WQE_SIZE + config["nic_wqe_fetch_bytes_per_cycle"] - 1
        ) // config["nic_wqe_fetch_bytes_per_cycle"],
        "nic_dependent_wqe_read_bytes_per_request": WQE_SIZE,
        "high_water": high_water,
        "steady_doorbell_ii_cycles": {
            "definition": "adjacent accepted doorbells after first max(1,N/4) messages",
            "skipped": skip, "mean": sum(intervals) / len(intervals) if intervals else None,
            "min": min(intervals) if intervals else None,
            "max": max(intervals) if intervals else None,
        },
        "limitations": [
            "Deterministic software model, not RTL, CUDA, PCIe, MAC or board measurement.",
            "Construction instructions and service rates are declared assumptions, not measured costs.",
            "No producer overlap, no network/RX/ACK/CQE, no memory-cache or coherence model.",
            "Full-WQE producer digests are supplied workload metadata; digest computation is not modeled.",
        ],
    }


def simulate(path: str, workload: Workload, *, producer: str | None = None,
             steady_skip_messages: int | None = None) -> SimResult:
    """Run a deterministic cycle-level B0/B1 full-WQE simulation.

    path is 'B0' or 'B1'; producer optionally names 'cpu'/'gpu' for readability.
    The producer choice changes provenance only, not the operation schedule.
    steady_skip_messages overrides the summary II warmup (default max(1,N/4));
    it does not move the canonical measurement interval or drop events.
    """
    if path not in ("B0", "B1"):
        raise WQEError("full-WQE simulate supports path B0 or B1")
    if producer is not None and producer != {"B0": "cpu", "B1": "gpu"}[path]:
        raise WQEError("producer does not match path")
    config = workload.config
    config.validate()
    if steady_skip_messages is not None and steady_skip_messages < 0:
        raise WQEError("steady_skip_messages must be nonnegative")
    memory = MemoryModel()
    events: list[dict[str, Any]] = []
    config_record = dict(vars(config))
    config_record["_path"] = path
    if steady_skip_messages is not None:
        config_record["steady_skip_messages_override"] = steady_skip_messages
    packed_wqes = [pack_wqe(spec) for spec in workload.specs]
    chunks_by_msg = {spec.request_id: dma_chunks(spec) for spec in workload.specs}
    semantic_hashes = {spec.request_id: _canonical_sha256(semantic_request(spec))
                       for spec in workload.specs}
    chunk_hashes = {spec.request_id: _canonical_sha256(chunks_by_msg[spec.request_id])
                    for spec in workload.specs}
    packet_lengths_by_msg = {spec.request_id: packet_payload_lengths(spec.payload_length,
                                                                      spec.pmtu)
                             for spec in workload.specs}
    fetch_bytes = config.nic_wqe_fetch_bytes_per_cycle
    fetch_reads = (WQE_SIZE + fetch_bytes - 1) // fetch_bytes
    transfer_bytes = config.producer_wqe_transfer_bytes_per_cycle
    transfer_reads = (WQE_SIZE + transfer_bytes - 1) // transfer_bytes
    issue_orders: dict[int, list[int]] = {}
    for spec in workload.specs:
        count = len(chunks_by_msg[spec.request_id])
        if config.completion_order == "in_order":
            issue_orders[spec.request_id] = list(range(count))
        else:
            order = []
            for batch_start in range(0, count, config.dma_outstanding):
                order.extend(range(min(batch_start + config.dma_outstanding, count) - 1,
                                   batch_start - 1, -1))
            issue_orders[spec.request_id] = order

    def emit(cycle: int, event: str, endpoint: str, attrs: dict[str, Any]) -> None:
        events.append({"seq": len(events), "event": event, "time": cycle,
                       "time_unit": "cycle", "endpoint": endpoint, "attrs": attrs})

    def operation(cycle: int, endpoint: str, msg: int, kind: str, index: int,
                  count: int = 1, byte_count: int = 0, granularity: str = "instruction",
                  **extra: Any) -> None:
        attrs = {"msg": msg, "qp": workload.specs[msg].qpn,
                 "index": index, "kind": kind, "count": count,
                 "request_id": msg,
                 "bytes": byte_count, "event_key": f"{kind}:{index}",
                 "granularity": granularity}
        attrs.update(extra)
        emit(cycle, "control_operation", endpoint, attrs)

    # Each record's producer operations are ordered and non-overlapping.
    producer_ops: list[tuple[str, int, int, int]] = []
    for msg, spec in enumerate(workload.specs):
        payload = spec.payload()
        memory.write(spec.local_addr, payload)
        for index in range(PRODUCER_CONSTRUCTION_INSTRUCTIONS):
            producer_ops.append(("construct", msg, index, 0))
        wqe = packed_wqes[msg]
        wqe_address = config.wqe_base + msg * WQE_SIZE
        validate_wqe_address(wqe_address)
        for index in range(16):
            producer_ops.append(("wqe_store", msg, index, wqe_address + index * 8))
        for index in range(transfer_reads):
            producer_ops.append(("wqe_transfer", msg, index,
                                 config.wqe_base + msg * WQE_SIZE + index * transfer_bytes))
        producer_ops.append(("dbrec_store", msg, 0, 0x300000000000 + msg * 8))
        producer_ops.append(("doorbell_store", msg, 0, 0x300001000000))
    memory.write(0x300000000000, bytes(config.messages * 8))
    memory.write(0x300001000000, bytes(8))

    emit(0, "measurement_begin", "harness", {"scope": "whole_batch", "warmup_events_retained": True})
    op_cursor = 0
    doorbell_times: dict[int, int] = {}
    expected_chunk_counts = {spec.request_id: len(chunks_by_msg[spec.request_id])
                             for spec in workload.specs}
    chunk_lookup = {(c["request_id"], c["dma_seq"]): c
                    for c in (chunk for s in workload.specs for chunk in dma_chunks(s))}
    inflight: dict[tuple[int, int], dict[str, Any]] = {}
    completion_heap: list[tuple[int, int, int]] = []
    committing: list[tuple[int, int]] = []
    high_water = {"producer_queue": len(producer_ops), "nic_jobs": 0,
                  "dma_outstanding": 0, "payload_reorder_bytes": 0}
    active_by_msg: dict[int, _Job] = {}
    cycle = 0
    committed = 0
    last_commit = None

    while committed < config.messages:
        if cycle > config.max_cycles:
            raise WQEError(f"simulation exceeded max_cycles={config.max_cycles}")
        # DMA completions become visible at the beginning of a cycle.
        while completion_heap and completion_heap[0][0] <= cycle:
            _, msg, dma_seq = heapq.heappop(completion_heap)
            key = (msg, dma_seq)
            state = inflight.pop(key)
            chunk = chunk_lookup[key]
            data = memory.read(chunk["physical_addr"], chunk["length"])
            job = next(candidate for candidate in active_by_msg.values()
                       if candidate.msg == msg)
            if hashlib.sha256(data).hexdigest() != chunk["data_sha256"]:
                raise WQEError(f"DMA data mismatch for msg {msg} chunk {dma_seq}")
            job.reorder[chunk["message_offset"]] = data
            job.completed_chunks.add(dma_seq)
            attrs = {"msg": msg, "qp": workload.specs[msg].qpn, "index": dma_seq,
                     "bytes": len(data), "request_id": msg,
                     "physical_addr": chunk["physical_addr"]}
            emit(cycle, "dma_cpl_first" if len(job.completed_chunks) == 1 else "dma_cpl_beat",
                 "nic.dma", attrs)
            if (len(job.completed_chunks) == len(job.issued_chunks)
                    == expected_chunk_counts[msg]):
                emit(cycle, "dma_cpl_last", "nic.dma", attrs)
            high_water["dma_outstanding"] = max(high_water["dma_outstanding"], len(inflight) + 1)

        # One producer operation each cycle.
        if op_cursor < len(producer_ops):
            kind, msg, index, address = producer_ops[op_cursor]
            spec = workload.specs[msg]
            endpoint = "host.cpu" if path == "B0" else "device.gpu"
            if kind == "construct":
                operation(cycle, endpoint, msg, "source_instruction", index)
            elif kind == "wqe_store":
                memory.write(address, packed_wqes[msg][index * 8:index * 8 + 8], alignment=8)
                operation(cycle, endpoint, msg, "wqe_store", index, byte_count=8,
                          granularity="8_byte_store", address=address)
            elif kind == "wqe_transfer":
                this_read = min(transfer_bytes, WQE_SIZE - index * transfer_bytes)
                memory.write(address, packed_wqes[msg][index * transfer_bytes:
                                                        index * transfer_bytes + this_read],
                             alignment=8)
                operation(cycle, endpoint, msg, "host_transfer" if path == "B0" else "gpu_transfer",
                          index, byte_count=this_read,
                          granularity=f"{this_read}_byte_producer_to_nic_transfer",
                          source=spec.local_addr, destination=address)
            elif kind == "dbrec_store":
                memory.write(address, msg.to_bytes(8, "little"), alignment=8)
                operation(cycle, endpoint, msg, "dbrec_store", index, byte_count=8,
                          granularity="8_byte_store", address=address)
            else:
                doorbell = spec.qpn << 32 | msg
                memory.write(address, doorbell.to_bytes(8, "little"), alignment=8)
                operation(cycle, endpoint, msg, "doorbell_store", index, byte_count=8,
                          granularity="8_byte_store", address=address)
                emit(cycle, "doorbell_accepted", "m0.decoder_input", {
                    "msg": msg, "qp": spec.qpn, "request_id": spec.request_id,
                    "index": msg, "payload_bytes": spec.payload_length,
                    "wqe_address": config.wqe_base + msg * WQE_SIZE,
                    "producer": producer or ("cpu" if path == "B0" else "gpu"),
                })
                doorbell_times[msg] = cycle
                active_by_msg[msg] = _Job(msg=msg, cycles_left=fetch_reads)
                high_water["nic_jobs"] = max(high_water["nic_jobs"], len(active_by_msg))
            op_cursor += 1

        # NIC performs the full dependent fetch and decode, serially.
        undecoded = [job for job in active_by_msg.values() if job.state != "done"]
        if undecoded:
            job = min(undecoded, key=lambda item: item.msg)
            spec = workload.specs[job.msg]
            address = config.wqe_base + job.msg * WQE_SIZE + len(job.raw)
            if job.state == "fetch":
                this_read = min(fetch_bytes, WQE_SIZE - len(job.raw))
                job.raw.extend(memory.read(address, this_read, alignment=8))
                operation(cycle, "nic.wqe_fetch", job.msg, "dependent_read", len(job.raw) // this_read - 1,
                          byte_count=this_read, granularity=f"{this_read}_byte_dependent_read", address=address)
                job.cycles_left -= 1
                if job.cycles_left == 0:
                    job.request = unpack_wqe(job.raw, expected=workload.specs[job.msg])
                    job.request_ready = True
                    job.state = "decode"
                    job.cycles_left = config.nic_decode_cycles
            else:
                operation(cycle, "nic.decode", job.msg, "decode_instruction", job.cycles_left - 1)
                job.cycles_left -= 1
                if job.cycles_left == 0:
                    if job.request != workload.specs[job.msg]:
                        raise WQEError("NIC-decoded request differs from workload")
                    job.state = "done"
                    emit(cycle, "request_accepted", "m0.request_output", {
                        "msg": job.msg, "qp": workload.specs[job.msg].qpn, "index": job.msg,
                        "request_id": workload.specs[job.msg].request_id,
                        "payload_bytes": workload.specs[job.msg].payload_length,
                        "wqe_bytes_fetched": len(job.raw),
                        "semantic_request_sha256": semantic_hashes[job.msg],
                    })

        # One DMA request issue per cycle; reverse_batch reverses each batch of
        # at most dma_outstanding chunks.  Latency is measured from acceptance.
        # No payload DMA can issue until the NIC has fetched/decoded that WQE.
        eligible = []
        for candidate in sorted(active_by_msg.values(), key=lambda item: item.msg):
            chunks = chunks_by_msg[candidate.msg]
            if not candidate.request_ready or candidate.state != "done" or candidate.issued >= len(chunks):
                continue
            seq = issue_orders[candidate.msg][candidate.issued]
            if len(inflight) < config.dma_outstanding:
                eligible.append((candidate.msg, candidate, chunks, seq))
        if eligible:
            msg, job, chunks, seq = eligible[0]
            chunk = chunks[seq]
            key = (msg, seq)
            if key in inflight:
                raise WQEError("duplicate DMA issue")
            inflight[key] = {"remaining": chunk["length"], "ready_at": cycle + 1 + config.dma_latency}
            job.issued += 1
            job.issued_chunks.append(chunk)
            kind = "dma_req_first" if len(job.issued_chunks) == 1 else "dma_req_beat"
            emit(cycle, kind, "nic.dma", {
                "msg": msg, "qp": workload.specs[msg].qpn, "index": seq,
                "bytes": chunk["length"], "request_id": msg,
                "physical_addr": chunk["physical_addr"], "message_offset": chunk["message_offset"],
                "semantic_request_sha256": semantic_hashes[msg],
                "dma_chunks_sha256": chunk_hashes[msg],
            })
            if job.issued == len(chunks):
                emit(cycle, "dma_req_last", "nic.dma", {
                    "msg": msg, "qp": workload.specs[msg].qpn, "index": seq,
                    "bytes": chunk["length"], "request_id": msg,
                })

        # One shared DMA data service slot.  A chunk cannot complete before its
        # latency and the final byte service cycle.  Scheduler order is dma_seq.
        service_key = None
        for candidate in sorted(active_by_msg.values(), key=lambda item: item.msg):
            for key, state in inflight.items():
                if key[0] == candidate.msg and state["ready_at"] <= cycle:
                    service_key = key
                    break
            if service_key is not None:
                break
        if service_key is not None:
            state = inflight[service_key]
            chunk = chunk_lookup[service_key]
            served = min(128, state["remaining"])
            memory.read(chunk["physical_addr"] + chunk["length"] - state["remaining"],
                        served)
            state["remaining"] -= served
            if state["remaining"] == 0:
                heapq.heappush(completion_heap, (cycle + 1, service_key[0], service_key[1]))

        # Downstream payload service is independent of chunk completion order.
        # Only contiguous bytes may leave the reorder buffer.
        stalled = config.stall == "bounded" and (cycle + 1) % config.stall_period == 0
        if not stalled:
            for candidate in sorted(active_by_msg.values(), key=lambda item: item.msg):
                job = candidate
                offset = job.payload_offset
                if offset not in job.reorder:
                    continue
                if not job.request_ready or job.state != "done":
                    continue
                data = job.reorder.pop(offset)
                first = not job.payload_started
                job.payload_started = True
                job.payload_offset += len(data)
                high_water["payload_reorder_bytes"] = max(
                    high_water["payload_reorder_bytes"], sum(len(v) for v in job.reorder.values()))
                if first:
                    emit(cycle, "payload_first", "m1.payload", {
                        "msg": job.msg, "qp": workload.specs[job.msg].qpn,
                        "index": 0, "bytes": 0,
                        "message_offset": offset, "request_id": job.msg,
                    })
                # Canonical intermediate payload handshake; aggregate_events
                # counts cumulative bytes only on payload_last.
                emit(cycle, "payload_beat", "m1.payload", {
                    "msg": job.msg, "qp": workload.specs[job.msg].qpn,
                    "index": 0 if first else job.payload_offset // 128,
                    "bytes": len(data), "message_offset": offset,
                    "request_id": job.msg,
                })
                if job.payload_offset == workload.specs[job.msg].payload_length:
                    emit(cycle, "payload_last", "m1.payload", {
                        "msg": job.msg, "qp": workload.specs[job.msg].qpn,
                        "index": job.payload_offset // 128,
                        "bytes": workload.specs[job.msg].payload_length,
                        "message_offset": offset, "request_id": job.msg,
                        "payload_sha256": workload.specs[job.msg].payload_sha256(),
                    })
                    committing.append((cycle + 1, job.msg))
                break

        # tx_commit models one M3 channel-buffer admission per wire packet, one
        # cycle after the logical payload completes.  Packet index/PSN follow the
        # legacy-private header budgets; this is model scheduling, not RTL timing.
        ready_commits = [item for item in committing if item[0] <= cycle]
        committing = [item for item in committing if item[0] > cycle]
        for _, msg in ready_commits:
            spec = workload.specs[msg]
            lengths = packet_lengths_by_msg[msg]
            for packet_index, packet_bytes in enumerate(lengths):
                emit(cycle, "tx_commit", "m3.channel", {
                    "msg": msg, "qp": spec.qpn, "index": packet_index,
                    "request_id": spec.request_id, "bytes": packet_bytes,
                    "packet_count": len(lengths),
                    "psn": (spec.start_psn + packet_index) & 0xFFFFFF,
                })
            committed += 1
            active_by_msg.pop(msg, None)
            last_commit = cycle
        cycle += 1

    emit(cycle, "measurement_end", "harness", {"scope": "whole_batch", "cycles": cycle,
                                                "last_commit_cycle": last_commit})
    if set(doorbell_times) != set(range(config.messages)):
        raise WQEError("missing accepted doorbells")
    high_water["dma_outstanding"] = max(high_water["dma_outstanding"], 0)
    summary = _summary(events, config_record, config.messages, high_water,
                       steady_skip_messages=steady_skip_messages)
    summary["measurement_cycles"] = cycle
    summary["last_commit_cycle"] = last_commit
    return SimResult(
        model_id=MODEL_ID, path=path, config=config_record, schema=schema(),
        events=events,
        semantic_requests=[semantic_request(spec) for spec in workload.specs],
        dma_chunks=[chunk for spec in workload.specs for chunk in dma_chunks(spec)],
        summary=summary, memory=memory,
    )
