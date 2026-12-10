"""Simulation of precisely the RTL files used by Quartus."""
import os
from pathlib import Path

RUN = Path(os.environ["M2_TIMING_RUN"])
TARGETS = {"m2_rtl": {
    "hdl_toplevel": "m2_core_benchmark",
    "short_modules": ("tests.m2.test_quartus_boundary",),
    "primitives": (),
    "verilog_dir": str(RUN / "rtl/rtl"),
    "cocotb_dir": str(RUN / "functional"),
}}
