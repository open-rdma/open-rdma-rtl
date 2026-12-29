# OpenRDMA 论文实验速览

**核心结论：NIC 侧构造请求提高了小消息持续吞吐，但没有降低单请求延迟。** 以下为模型、RTL 仿真和 FPGA 布局布线结果，不是真实 GPU 或板卡实测。

| 实验 | 做了什么、能说明什么 | 关键数据 |
|---|---|---|
| [提交开销](../experiments/submission/model_wqe.py) | 对比自定义 128 B WQE 与紧凑门铃，说明 GPU 每条请求需要写入的控制数据更少。 | 模型写入 144 → 8 B，减少 **94.44%** |
| [同语义 RTL 吞吐](../results/experiments/E1-B/paired-20261229.csv) | 在同一发送通路对比 Host/GPU 完整 WQE（B0/B1）与紧凑门铃（B2），B2 的小消息持续吞吐高于加强版基线。 | 4 QP、1,024 条；128 B 吞吐 **2.75×**，1 KiB **1.70×** |
| [DMA 敏感性](../results/experiments/E1-B/paired-20261229.csv) | 扫描 DMA 延迟和并发度，说明在途请求太少时，小消息吞吐优势会消失。 | 1 KiB、延迟 100 周期；在途 1/2/4 时均为 1.00×，8 时为 1.24× |
| [持续运行](../../ns-3-sim/results/stream/tx200-count-0e3afb-1024/lifecycle.json) | 在无丢包联合仿真中循环使用 16 个槽，验证多 QP 资源复用与 PSN 回绕后仍能完成传输。 | 1,024/1,024 完成，复用 1,008 次；门铃到 CQE 的 P99 为 2,378 ns |
| [协同重传](../results/experiments/E3/fullchain-200mhz-20261228/20261228T023625Z-keytfc_k/validation.json) | 对同一丢帧故障开关重传，验证软硬件协同能恢复缺失数据。 | 完成数 **4/6 → 6/6**，重传 1 帧，恢复至 8,161 B |
| [多路径](../../ns-3-sim/results/live64/REPORT.md) | 用 RTL 与 ns-3 分批验证路由和接收，证明路径可达，但不代表 64 路同时并发。 | 跨复位覆盖 64 条路径，104/104 帧送达，48/48 消息完成 |
| [架构与频率](../results/experiments/E3/matrices/matrix-20261226/v1-seed1-matrix-20261226/implementation-summary.csv) | 对旧版 V0–V3 各跑两个布局种子，发现加深流水线并未稳定提高频率。 | 8 次 Fmax 为 144.65–161.32 MHz，均未达 400 MHz |
| [资源消融](../results/experiments/E3/scaling/scale-20261226-r1/axis-summary.csv) | 扫描 Slot、DMA、Journal 和 QP 配置，量化增加 DMA 并发容量的硬件代价。 | 22 个实现点；容量 1 → 8 时 ALM 约 8.4k → 21.6k，M20K 30 → 240 |
| [完整链路 FPGA 实现](AUDIT-200MHZ-20261228.md) | 对新版 M0–M11 联合顶层布局布线，验证单个种子下满足 200 MHz 独立时序约束。 | **5/5 工作角通过**，ALM 32%，M20K 12%，最差 Hold 裕量 0 ns |
| [有界形式验证](../results/experiments/E4/verified-20261226/properties.md) | 对门铃、PSN、队列与重传状态做有界检查和变异测试，验证所测范围内的关键行为。 | 7 项性质通过，深度 1–38 步，14 次见证回放通过 |

## 上板前验证：M0–M11 联合顶层

Intel Agilex 7（AGIB027R29A1E2VC），Quartus Pro 25.1，布局种子 1。**200 MHz 约束下 5/5 工作角通过**。以下为独立布局布线（OOC）结果，不含外部网络、CPU 和 DMA 模型。

| 类别 | 关键数据 |
|---|---|
| RTL 仿真时钟 | 2 ns/周期（等效 500 MHz），仅用于仿真计时，不代表 FPGA 可运行在 500 MHz |
| FPGA 时钟 | `tx_clk` 目标 **200 MHz（5.000 ns）**；优化前后五角最低 Fmax 为 125.90 → **224.01 MHz** |
| 静态时序 | 最差 Setup / Hold / 最小脉宽裕量分别为 **+0.536 / 0.000 / +1.850 ns**，三项总负裕量（TNS）均为 0 ns |

### FPGA 逻辑与存储资源（Post-Fit）

| 资源 | 用量 | 器件总量 | 占用率 |
|---|---:|---:|---:|
| ALM（逻辑模块） | 289,296 | 912,800 | **31.69%** |
| Logic registers（专用逻辑寄存器） | 452,650 | — | — |
| M20K（物理存储块） | 1,590 | 13,272 | **11.98%** |
| Block RAM（已分配块的标称容量） | 3.882 MiB | 32.402 MiB | 11.98% |
| Block RAM（实际使用的存储位） | 0.600 MiB | 32.402 MiB | **1.85%** |
| DSP | 5 | 8,528 | 0.06% |
| PLL | 0 | 36 | 0% |

每个 M20K 标称 20,480 bit，1,590 块合计 3.882 MiB；Quartus 报告实际使用 5,030,100 bit（0.600 MiB）。两行是同一存储资源的不同口径，不能相加。ALM 含 6,670 个带虚拟引脚的模块；报告未列专用寄存器总量。

[两轮时序对比](../results/experiments/E3/fullchain-200mhz-20261228/implementation-summary.csv) · [Quartus 时序报告](../results/experiments/E3/fullchain-200mhz-20261228/20261228T023625Z-keytfc_k/project/output_files/full_chain_200mhz.sta.summary) · [资源报告](../results/experiments/E3/fullchain-200mhz-20261228/20261228T023625Z-keytfc_k/project/output_files/full_chain_200mhz.fit.summary)

**优先补做：** 紧凑且支持预取的 WQE 基线、持续多 QP 随机丢包、同版本面积与延迟对照；Queue-less 尚未做，可选。

把时钟、带宽等数据补充到这里。