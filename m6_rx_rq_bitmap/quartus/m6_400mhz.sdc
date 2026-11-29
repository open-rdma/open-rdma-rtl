# 独立模块评估约束；真实板卡须按 clock/外部接口预算替换 I/O delay。
create_clock -name m6_clk -period 2.500 [get_ports CLK]
derive_clock_uncertainty
set data_inputs [remove_from_collection [all_inputs] [get_ports {CLK RST_N}]]
set_input_delay -clock m6_clk -max 0.500 $data_inputs
set_input_delay -clock m6_clk -min 0.000 $data_inputs
set_output_delay -clock m6_clk -max 0.500 [all_outputs]
set_output_delay -clock m6_clk -min 0.000 [all_outputs]
# BSC RST_N 为异步复位；仅豁免外部异步复位输入，不能豁免核心数据路径。
# 真实板上必须保证复位同步释放；本评估不证明板级复位 recovery/removal。
set_false_path -from [get_ports RST_N]
