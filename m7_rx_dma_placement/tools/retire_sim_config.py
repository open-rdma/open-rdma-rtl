"""Run retirement-specific checks on the exact exported native core bundle."""
TARGETS = {
    "retire_pipeline": {
        "hdl_toplevel": "m7_core_benchmark",
        "verilog_dir": "build/benchmark-rtl/rtl",
        "cocotb_dir": "build/retire-pipeline-test",
        "primitives": (),
        "short_modules": ("tests.m7.test_retire_pipeline",),
    },
}
