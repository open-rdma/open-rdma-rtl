"""Experiment-local runner configuration; production build files are untouched."""
TARGETS = {
    "e2": {
        "hdl_toplevel": "mkTestE2e",
        "short_modules": ("tests.test_continuous",),
        "long_modules": ("tests.test_continuous",),
        "verilog_dir": "build/verilog",
        "cocotb_dir": "build/cocotb",
    },
}
