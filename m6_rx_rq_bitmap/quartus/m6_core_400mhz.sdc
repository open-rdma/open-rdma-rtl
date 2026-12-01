# Core-only benchmark: no physical data I/O or board timing is asserted.
# All internal register paths (including the narrow adapter) remain timed at 2.5 ns.
create_clock -name m6_clk -period 2.500 [get_ports CLK]
derive_clock_uncertainty
set virtual_inputs [remove_from_collection [all_inputs] [get_ports CLK]]
set_false_path -from $virtual_inputs
set_false_path -to [all_outputs]
