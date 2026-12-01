"""M4 核心和低引脚综合顶层共用既有 runner。"""
TARGETS = {
    "core": {
        "hdl_toplevel": "mkTestRxPacketBuffer",
        "verilog_dir": "build/core/verilog",
        "cocotb_dir": "build/core/cocotb",
        "short_modules": ("tests.m4.test_packet_buffer",),
        "long_modules": ("tests.m4.test_packet_buffer",),
    },
    "benchmark_rtl": {
        "hdl_toplevel": "m4_core_benchmark",
        "verilog_dir": "build/benchmark-rtl/rtl",
        "cocotb_dir": "build/benchmark-rtl-test",
        "primitives": (),
        "short_modules": ("tests.m4.test_packet_buffer",),
        "long_modules": ("tests.m4.test_packet_buffer",),
    },
    "benchmark": {
        "hdl_toplevel": "mkRxPacketBufferBenchmark",
        "verilog_dir": "build/benchmark/verilog",
        "cocotb_dir": "build/benchmark/cocotb",
        "primitives": ("FIFO1.v", "FIFO2.v", "SizedFIFO.v", "RevertReg.v", "BRAM2.v"),
        "short_modules": ("tests.m4.test_packet_buffer",),
        "long_modules": ("tests.m4.test_packet_buffer",),
    },
    "quartus": {
        "hdl_toplevel": "mkRxPacketBufferQuartus",
        "verilog_dir": "build/quartus/verilog",
        "cocotb_dir": "build/quartus/cocotb",
        "short_modules": ("tests.m4.test_quartus",),
        "long_modules": ("tests.m4.test_quartus",),
    },
}
