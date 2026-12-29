"""Run latency probes against the exact passed production RTL bundle."""
import os

TARGETS = {'latency': {
    'hdl_toplevel': 'mkRxTop',
    'primitives': (),
    'verilog_dir': os.environ['RX_LATENCY_RTL'],
    'cocotb_dir': os.environ['RX_LATENCY_BUILD'],
    'short_modules': ('tests.test_rx_latency',),
}}
