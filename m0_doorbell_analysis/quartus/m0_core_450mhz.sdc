# Out-of-context CORE benchmark, not a board timing specification.
create_clock -name m0_clk -period 2.222222 [get_ports CLK]
derive_clock_uncertainty

# FIFO2 register boundaries separate every virtual test port from the core.
# External reset is sampled by reset_n_q; its internal distribution is timed.
# Only virtual-pin -> first register and last register -> virtual-pin paths
# are outside this benchmark. NO internal register path is exempted.
set virtual_inputs [remove_from_collection [all_inputs] [get_ports CLK]]
set_input_delay -clock m0_clk -max 0.000 $virtual_inputs
set_input_delay -clock m0_clk -min 0.000 $virtual_inputs
set_output_delay -clock m0_clk -max 0.000 [all_outputs]
set_output_delay -clock m0_clk -min 0.000 [all_outputs]
set_false_path -from $virtual_inputs
set_false_path -to [all_outputs]
