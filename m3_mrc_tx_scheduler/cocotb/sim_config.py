"""M3 MRC TX scheduler 仿真目标。"""
import os

TARGETS = {"default": {
    "hdl_toplevel": "mkTestM3",
    "short_modules": ("tests.m3.test_scheduler", "tests.m3.test_mrc", "tests.m3.test_resolution_cache", "tests.m3.test_path64"),
    "long_modules": ("tests.m3.test_mrc_long",),
}}
TARGETS["routing"] = {
    **TARGETS["default"],
    "short_modules": ("tests.m3.test_path_export",),
    "cocotb_dir": "build/routing-cocotb",
}
TARGETS["path64"] = {
    **TARGETS["default"],
    "short_modules": ("tests.m3.test_path64",),
    "cocotb_dir": "build/path64-cocotb",
}
TARGETS["benchmark"] = {
    **TARGETS["default"],
    "hdl_toplevel": "mkMrcTxBenchmark",
    "verilog_dir": "build/benchmark",
    "cocotb_dir": "build/benchmark-cocotb",
}
TARGETS["exported"] = {
    **TARGETS["default"],
    "hdl_toplevel": "m3_core_benchmark",
    "verilog_dir": os.environ.get("M3_EXPORTED_RTL", "build/benchmark-rtl/rtl"),
    "cocotb_dir": "build/exported-cocotb",
    "primitives": (),
}
