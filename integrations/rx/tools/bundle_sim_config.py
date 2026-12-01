"""Run the native production interface using only the exact Quartus bundle."""
import os
from pathlib import Path

BUNDLE = Path(os.environ["RX_RTL_BUNDLE"]).resolve()
BUILD = Path(os.environ["RX_RTL_TEST_DIR"]).resolve()
TARGETS = {
    "rx_rtl": {
        "hdl_toplevel": "mkRxTop",
        "short_modules": ("tests.test_rx_top",),
        "long_modules": ("tests.test_rx_top",),
        "suite_env": "RX_MVP_SUITE",
        "verilog_dir": os.environ.get("RX_RTL_SIM_DIR", str(BUNDLE / "rtl")),
        "cocotb_dir": str(BUILD),
        "primitives": (),
    },
}
