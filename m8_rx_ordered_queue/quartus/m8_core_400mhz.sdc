# Out-of-context core benchmark; NOT a board I/O timing specification.
source [file join [file dirname [info script]] m8_400mhz.sdc]

# Only external tester and reset-release paths are outside this benchmark.
# No register-to-register path (including the command wrapper) is excluded.
set tester_inputs [remove_from_collection [all_inputs] [get_ports CLK]]
set_input_delay -clock m8_clk -max 0.000 $tester_inputs
set_input_delay -clock m8_clk -min 0.000 $tester_inputs
set_output_delay -clock m8_clk -max 0.000 [all_outputs]
set_output_delay -clock m8_clk -min 0.000 [all_outputs]
set_false_path -from $tester_inputs
set_false_path -to [all_outputs]
