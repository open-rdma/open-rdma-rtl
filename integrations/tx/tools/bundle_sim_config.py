"""Run the native production interface using only the exact Quartus bundle."""
import os
from pathlib import Path

BUNDLE = Path(os.environ["TX_RTL_BUNDLE"]).resolve()
BUILD = Path(os.environ["TX_RTL_TEST_DIR"]).resolve()
TARGETS = {
    "tx_rtl": {
        "hdl_toplevel": "tx_core_benchmark",
        "short_modules": ("tests.test_m0_doorbell_chain", "tests.test_tx_registered_boundary"),
        "long_modules": ("tests.test_m0_doorbell_chain", "tests.test_tx_registered_boundary"),
        "suite_env": "TX_MVP_SUITE",
        "verilog_dir": os.environ.get("TX_RTL_SIM_DIR", str(BUNDLE / "rtl")),
        "cocotb_dir": str(BUILD),
        "primitives": (),
    },
}
