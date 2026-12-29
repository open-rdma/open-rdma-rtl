"""Canonical JSONL event sink used by the E2 experiment-local cocotb harness.

Events are written when the corresponding real RTL/host handshake is observed.
The payload in ``data_sha256`` is the payload transferred by the endpoint, not
an expectation copied from the workload.  ``time_unit="cycle"`` is cocotb's
2 ns model clock; it is not a claimed FPGA clock.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def _json_value(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if hasattr(value, "pack") and callable(value.pack):
        width = value.width() if callable(getattr(value, "width", None)) else None
        integer = int(value.pack())
        return format(integer, f"0{width // 4}x") if width else integer
    if hasattr(value, "value"):
        # cocotb BinaryValue and similar wrappers.
        return _json_value(value.value)
    return str(value)


def payload_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class EventSink:
    def __init__(self, path: Path, clock_period_ns: float = 2.0):
        self.path = Path(path)
        self.clock_period_ns = clock_period_ns
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._stream = self.path.open("w")
        self._seq = 0
        self.events = []

    def emit(self, event: str, endpoint: str, *, attrs: dict | None = None,
             cycle: float | None = None, time_unit: str = "cycle") -> None:
        record = {
            "seq": self._seq,
            "event": event,
            "time_unit": time_unit,
            "time": cocotb_clock_cycles() if cycle is None else cycle,
            "endpoint": endpoint,
            "attrs": _json_value(dict(attrs or {})),
        }
        self.events.append(record)
        self._stream.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
        self._stream.flush()
        self._seq += 1

    def close(self) -> None:
        self._stream.close()


def cocotb_clock_cycles() -> float:
    # get_sim_time() defaults to steps; make the 1 ns precision and the model's
    # 2 ns clock explicit instead of relying on an implicit unit.
    from cocotb.simtime import get_sim_time
    return get_sim_time("ps") / 2000.0
