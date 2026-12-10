# Registered-boundary out-of-context benchmark, NOT board I/O constraints.
# The project generator prepends create_clock with the requested period.
derive_clock_uncertainty
set virtual_inputs [remove_from_collection [all_inputs] [get_ports CLK]]
set_input_delay -clock retx_clk -max 0.000 $virtual_inputs
set_input_delay -clock retx_clk -min 0.000 $virtual_inputs
set_output_delay -clock retx_clk -max 0.000 [all_outputs]
set_output_delay -clock retx_clk -min 0.000 [all_outputs]
# Only external stimulus/observation is excluded; all internal paths are timed.
set_false_path -from $virtual_inputs
set_false_path -to [all_outputs]
