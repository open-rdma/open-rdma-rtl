# Out-of-context M1 core benchmark, NOT board I/O sign-off.
create_clock -name m1_clk -period 2.222222 [get_ports CLK]
derive_clock_uncertainty

# Only virtual-pin paths are excluded. Every internal register path, including
# the sampled reset distribution, remains timed at 450 MHz without exceptions.
set virtual_inputs [remove_from_collection [all_inputs] [get_ports CLK]]
set_input_delay -clock m1_clk -max 0.000 $virtual_inputs
set_input_delay -clock m1_clk -min 0.000 $virtual_inputs
set_output_delay -clock m1_clk -max 0.000 [all_outputs]
set_output_delay -clock m1_clk -min 0.000 [all_outputs]
set_false_path -from $virtual_inputs
set_false_path -to [all_outputs]
