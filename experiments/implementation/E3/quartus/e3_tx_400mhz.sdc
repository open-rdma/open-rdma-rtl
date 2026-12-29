# E3 controlled OOC timing. No internal false paths or multicycles.
# Virtual I/O input-to-first-register and last-register-to-virtual-output are excluded by OOC IO analysis.
create_clock -name e3_clk -period 2.500 [get_ports CLK]
# Asynchronous external reset sampled at the boundary; recovery/removal remains timed.
set_false_path -from [get_ports RST_N] -to [get_registers boundary_RST_N]
