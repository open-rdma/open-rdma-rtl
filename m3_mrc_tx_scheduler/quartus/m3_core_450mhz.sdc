# Standalone M3 registered-boundary CORE benchmark, NOT board I/O signoff.
# Rounded down, so the constrained frequency is at least 450 MHz.
create_clock -name m3_clk -period 2.222222 [get_ports CLK]
derive_clock_uncertainty

# Exclude virtual pin paths only. All internal register, RAM and reset paths
# remain timed, including reset_n_q -> asynchronous reset recovery/removal.
set virtual_inputs [remove_from_collection [all_inputs] [get_ports CLK]]
set_input_delay -clock m3_clk -max 0.000 $virtual_inputs
set_input_delay -clock m3_clk -min 0.000 $virtual_inputs
set_output_delay -clock m3_clk -max 0.000 [all_outputs]
set_output_delay -clock m3_clk -min 0.000 [all_outputs]
set_false_path -from $virtual_inputs
set_false_path -to [all_outputs]
