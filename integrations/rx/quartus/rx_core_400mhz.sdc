# Complete RX M4-M8 out-of-context benchmark, NOT a board I/O specification.
create_clock -name rx_clk -period 2.500 [get_ports CLK]
derive_clock_uncertainty

# Every virtual input/output has a physical register boundary in the fixture.
# Reset is sampled; its internal recovery/removal paths remain timed.
# NO internal register-to-register path is exempted.
set virtual_inputs [remove_from_collection [all_inputs] [get_ports CLK]]
set_input_delay -clock rx_clk -max 0.000 $virtual_inputs
set_input_delay -clock rx_clk -min 0.000 $virtual_inputs
set_output_delay -clock rx_clk -max 0.000 [all_outputs]
set_output_delay -clock rx_clk -min 0.000 [all_outputs]
set_false_path -from $virtual_inputs
set_false_path -to [all_outputs]
