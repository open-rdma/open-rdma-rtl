"""M5 RX packet parser 仿真目标。"""
TARGETS = {
    "default": {
        "hdl_toplevel": "mkTestRxPacketParser",
        "short_modules": ("tests.m5.test_packet_parser", "tests.m5.test_mrc_packet_parser"),
        "long_modules": ("tests.m5.test_packet_parser", "tests.m5.test_mrc_packet_parser"),
        "suite_env": "RX_MVP_SUITE",
    },
    "timing": {
        "hdl_toplevel": "mkRxPacketParserTimingTop",
        "short_modules": ("tests.m5.test_timing_top",),
        "long_modules": ("tests.m5.test_timing_top",),
        "verilog_dir": "build/timing/verilog",
        "cocotb_dir": "build/timing/cocotb",
    },
}
