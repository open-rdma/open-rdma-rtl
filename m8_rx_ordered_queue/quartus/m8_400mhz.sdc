# 核心目标时钟：400 MHz。不要对 M8 数据通路添加 false_path/multicycle。
create_clock -name m8_clk -period 2.500 [get_ports {CLK}]
derive_clock_uncertainty

# 此文件只约束核心时钟，不虚构板级 I/O 延迟。
# physical 模式还必须加载板卡的 pin QSF 和 I/O SDC；RST_N 必须安全释放。
# virtual 模式仅评估核心寄存器间路径，不能据此声明板级 I/O 时序通过。
