"""M6 RX RQ bitmap 仿真目标。"""
import os
PRIMITIVES = ("FIFO1.v", "FIFO2.v", "SizedFIFO.v", "RevertReg.v", "RegFile.v", "BRAM1.v", "BRAM2.v")

TARGETS = {
    "default": {
        "primitives": PRIMITIVES,
        "hdl_toplevel": "mkTestRxRqBitmap",
        "short_modules": ("tests.m6.test_rq_bitmap",),
        "long_modules": ("tests.m6.test_rq_bitmap",),
        "suite_env": "RX_MVP_SUITE",
    },
    "quartus": {
        "primitives": PRIMITIVES,
        "hdl_toplevel": "mkRxRqQuartusTop",
        "verilog_dir": "build/quartus-verilog",
        "cocotb_dir": "build/cocotb-quartus",
        "short_modules": ("tests.m6.test_quartus_top",),
        "long_modules": ("tests.m6.test_quartus_top",),
    },
    "quartus_rtl": {
        "hdl_toplevel": "mkRxRqQuartusTop",
        "primitives": (),
        "verilog_dir": os.getenv("M6_RTL_SIM_DIR", "build/exported-sim"),
        "cocotb_dir": "build/cocotb-exported",
        "short_modules": ("tests.m6.test_quartus_top",),
        "long_modules": ("tests.m6.test_quartus_top",),
    },
}
