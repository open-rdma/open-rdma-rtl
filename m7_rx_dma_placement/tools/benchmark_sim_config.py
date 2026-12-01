"""Exercise the exact exported M7 core benchmark and private FIFO primitives."""
TARGETS = {
    "benchmark_rtl": {
        "hdl_toplevel": "m7_core_benchmark",
        "verilog_dir": "build/benchmark-rtl/rtl",
        "cocotb_dir": "build/benchmark-rtl-test",
        "primitives": (),
        "short_modules": ("tests.m7.test_dma_placement",),
        "suite_env": "RX_MVP_SUITE",
    },
}
