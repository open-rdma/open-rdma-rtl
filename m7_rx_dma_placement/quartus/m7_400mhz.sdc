# M7 独立 400 MHz 评估预算，不是任何开发板的实际接口/走线约束。
# 假设外部测试主机与 DUT 使用同一个 CLK，RST_N 也是该时钟域的同步输入。
# 未提供 location、I/O standard 或板级时序；不能据此声称可上板或完成 sign-off。
create_clock -name CLK -period 2.500 [get_ports {CLK}]
derive_clock_uncertainty

set m7_data_inputs [remove_from_collection [all_inputs] [get_ports {CLK}]]
set_input_delay -clock [get_clocks {CLK}] -max 0.250 $m7_data_inputs
set_input_delay -clock [get_clocks {CLK}] -min 0.000 $m7_data_inputs
set_output_delay -clock [get_clocks {CLK}] -max 0.250 [all_outputs]
set_output_delay -clock [get_clocks {CLK}] -min 0.000 [all_outputs]
# 不设置 false path 或 multicycle，包含 RST_N 的全部输入均参与真实时序分析。
