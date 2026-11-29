"""M6 RX RQ bitmap 仿真目标。"""
TARGETS = {
    "default": {
        "hdl_toplevel": "mkTestRxRqBitmap",
        "short_modules": ("tests.m6.test_rq_bitmap",),
        "long_modules": ("tests.m6.test_rq_bitmap",),
        "suite_env": "RX_MVP_SUITE",
    },
    "quartus": {
        "hdl_toplevel": "mkRxRqQuartusTop",
        "verilog_dir": "build/quartus-verilog",
        "cocotb_dir": "build/cocotb-quartus",
        "short_modules": ("tests.m6.test_quartus_top",),
        "long_modules": ("tests.m6.test_quartus_top",),
    },
}
