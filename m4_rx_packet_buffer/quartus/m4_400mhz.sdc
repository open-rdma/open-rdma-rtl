# M4 独立时序基准。板级使用前必须按真实外部器件修改 I/O budget。
create_clock -name m4_clk -period 2.500 [get_ports {CLK}]
derive_clock_uncertainty

# 本顶层所有输入（含低有效同步 RST_N）均与 CLK 同步，不隐藏复位路径。
set m4_inputs [remove_from_collection [all_inputs] [get_ports {CLK}]]
set_input_delay -clock m4_clk -max 0.500 $m4_inputs
set_input_delay -clock m4_clk -min 0.000 $m4_inputs
set_output_delay -clock m4_clk -max 0.500 [all_outputs]
set_output_delay -clock m4_clk -min 0.000 [all_outputs]
# 故意不设置 false_path/multicycle_path；所有内部寄存器路径必须满足 2.5 ns。
