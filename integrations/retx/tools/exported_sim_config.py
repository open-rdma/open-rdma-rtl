"""Run the existing seam regression against the exact exported production RTL."""
import os
from pathlib import Path

BUNDLE = Path(os.environ["RETX_RTL_BUNDLE"]).resolve()
BUILD = Path(os.environ["RETX_RTL_SIM_BUILD"]).resolve()
TARGETS = {
    "exported": {
        "hdl_toplevel": os.environ.get("RETX_TEST_TOP", "mkRetxTop"),
        "verilog_dir": str(BUNDLE / "rtl"),
        "cocotb_dir": str(BUILD),
        "primitives": (),
        "short_modules": (os.environ.get("RETX_TEST_MODULE", "tests.test_top"),),
    },
}
