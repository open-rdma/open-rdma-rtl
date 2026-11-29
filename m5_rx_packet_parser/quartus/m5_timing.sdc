# 通用同步测试接口假设，不是具体板卡的电气/走线约束。
create_clock -name m5_clk -period 2.500 [get_ports CLK]
derive_clock_uncertainty

# 数据、握手和同步复位均参与时序分析，没有数据 false path。
# 假设外部源/接收端同频同步，分别预留 0.25 ns 接口预算。
set m5_inputs [get_ports {RST_N command_* EN_command EN_response_deq}]
set_input_delay -clock m5_clk -max 0.250 $m5_inputs
set_input_delay -clock m5_clk -min 0.000 $m5_inputs
set_output_delay -clock m5_clk -max 0.250 [all_outputs]
set_output_delay -clock m5_clk -min 0.000 [all_outputs]
