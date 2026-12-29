"""Build one simulator containing both frontends and one shared TX chain."""
from pathlib import Path
from cocotb_tools.runner import get_runner
from openrdma_flow_tb.sim.runner import PRIMITIVES, bsc_verilog_library

import sys

build = Path(sys.argv[1]).resolve()
lib = bsc_verilog_library()
get_runner('verilator').build(
    sources=[*(lib / f for f in PRIMITIVES), *sorted((build / 'rtl').glob('*.v'))],
    hdl_toplevel='mkE1SharedTx', build_dir=build / 'sim', always=True,
    build_args=['--Wno-fatal', '--timing'], timescale=('1ns', '1ps'))
