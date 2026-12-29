"""完整 TX-RX-Retx 数据通路仿真目标。"""
TARGETS = {
    "replay-baseline": {
        "hdl_toplevel": "mkTestReplay",
        "short_modules": ("tests.test_replay",),
        "long_modules": ("tests.test_replay",),
        "verilog_dir": "build/replay-baseline-verilog",
        "cocotb_dir": "build/replay-baseline-cocotb",
    },
    "replay": {
        "hdl_toplevel": "mkTestReplay",
        "short_modules": ("tests.test_replay",),
        "long_modules": ("tests.test_replay",),
        "verilog_dir": "build/replay-verilog",
        "cocotb_dir": "build/replay-cocotb",
    },
    "e2e": {
        "hdl_toplevel": "mkTestE2e",
        "short_modules": ("tests.test_e2e",),
        "long_modules": ("tests.test_e2e",),
        "suite_env": "E2E_SUITE",
        "verilog_dir": "build/verilog",
        "cocotb_dir": "build/cocotb",
    },
}
