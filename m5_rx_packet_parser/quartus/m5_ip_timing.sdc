# IP 环境模型：相邻模块与 DUT 共用片内时钟树，不把边界当作板外 GPIO。
source [file join [file dirname [info script]] m5_timing.sdc]

# 采用真实寄存器的 clock pin 作为参考；自动纳入各 corner 的时钟插入延迟。
# 不手填补偿延迟，不改变 2.500 ns 周期或 0.250/0.000 ns 接口预算。
set m5_ip_ref [get_pins {submitted[0]|clk}]
set m5_ref_count 0
foreach_in_collection pin $m5_ip_ref { incr m5_ref_count }
if {$m5_ref_count != 1} { error "缺少唯一的 IP clock reference：submitted\[0\]|clk" }
set_input_delay -clock m5_clk -reference_pin $m5_ip_ref -max 0.250 $m5_inputs
set_input_delay -clock m5_clk -reference_pin $m5_ip_ref -min 0.000 $m5_inputs
set_output_delay -clock m5_clk -reference_pin $m5_ip_ref -max 0.250 [all_outputs]
set_output_delay -clock m5_clk -reference_pin $m5_ip_ref -min 0.000 [all_outputs]
