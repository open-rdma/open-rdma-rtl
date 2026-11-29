"""M8 低引脚生产顶层的独立功能仿真。"""
TARGETS = {
    "synth": {
        "hdl_toplevel": "mkRxOrderedQueueSynth",
        "verilog_dir": "build/production",
        "cocotb_dir": "build/cocotb-synth",
        "short_modules": ("tests.m8.test_synth_wrapper",),
        "long_modules": ("tests.m8.test_synth_wrapper",),
    }
}
