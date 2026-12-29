"""Benchmark exact production RTL with the installed vendor RAM model."""
import os
TARGETS = {'throughput': {
    'hdl_toplevel': 'mkRxTop',
    'primitives': (),
    'verilog_dir': os.environ['RX_BENCH_RTL'],
    'cocotb_dir': os.environ['RX_BENCH_BUILD'],
    'short_modules': ('tests.test_rx_throughput',),
}}
