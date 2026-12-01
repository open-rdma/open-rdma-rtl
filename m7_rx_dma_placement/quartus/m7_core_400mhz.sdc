# Out-of-context M7 core benchmark, matching the M4 scope; NOT board sign-off.
create_clock -name CLK -period 2.500 [get_ports CLK]
derive_clock_uncertainty

# All native FIFO interfaces remain live. Only virtual stimulus/observation
# paths are excluded; NO internal register-to-register path is exempted.
# External reset is sampled by reset_n_q; reset_n_q -> core stays timed.
set virtual_inputs [remove_from_collection [all_inputs] [get_ports CLK]]
set_input_delay -clock CLK -max 0.000 $virtual_inputs
set_input_delay -clock CLK -min 0.000 $virtual_inputs
set_output_delay -clock CLK -max 0.000 [all_outputs]
set_output_delay -clock CLK -min 0.000 [all_outputs]
set_false_path -from $virtual_inputs
set_false_path -to [all_outputs]
