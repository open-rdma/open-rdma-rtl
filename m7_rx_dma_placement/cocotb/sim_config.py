"""M7 原生接口与低引脚诊断封装。"""
TARGETS = {
    "default": {
        "hdl_toplevel": "mkTestRxDmaPlacement",
        "short_modules": ("tests.m7.test_dma_placement",),
        "long_modules": ("tests.m7.test_dma_placement",),
        "suite_env": "RX_MVP_SUITE",
    },
    "exported_quartus": {
        "hdl_toplevel": "mkM7QuartusTop",
        "verilog_dir": "build/quartus/rtl",
        "cocotb_dir": "build/exported-quartus/cocotb",
        "primitives": (),
        "short_modules": ("tests.m7.test_quartus_top",),
        "suite_env": "RX_MVP_SUITE",
    },
    "quartus": {
        "hdl_toplevel": "mkM7QuartusTop",
        "verilog_dir": "build/diagnostic/verilog",
        "cocotb_dir": "build/diagnostic/cocotb",
        "short_modules": ("tests.m7.test_quartus_top",),
        "long_modules": ("tests.m7.test_quartus_top",),
        "suite_env": "RX_MVP_SUITE",
    },
}
