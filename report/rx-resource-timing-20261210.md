# RX M4–M8 气泡优化后的最新资源与时序报告

- 验证日期：2026-12-10。
- 对象：完整生产 RX 链路 M4–M8，生产 DUT 为 `mkRxTop`，不是五个子模块结果拼接。
- 最终选定轮次：**`20261210-173036-physical-bd7de4`**。
- 最终配置：**seed 2，Fitter 收紧 0.15 ns，实际签核目标 450 MHz**。
- 功能回归参考：[完整回归轮次 `20261210-121924-2687b4`](../integrations/rx/build/timing-iterations/20261210-121924-2687b4/result.json)。最终物理对照使用完全相同的源码与导出 RTL，复用测试证据，没有冒充重新执行。

## 1. 结论

**完整 RX 在 Agilex 7 / AGIB027R29A1E2VC 上通过 450 MHz OOC 内部时序及 Timing Analyzer Design Closure。最终最差 setup 余量为 +0.021 ns，未达到期望 +0.3 ns，还差 0.279 ns。**

| 验收项 | 最终结果 |
|---|---|
| Fitter | Successful |
| 实际签核周期 | **2.222 ns**，TimeQuest 显示约 450.05 MHz；比理想 450 MHz 周期略严格 |
| 最低 Fmax / Restricted Fmax | **454.34 / 454.34 MHz** |
| 全工作角最差 Setup Slack | **+0.021 ns** |
| 全工作角最差 Hold Slack | **0.000 ns** |
| 最差 Minimum Pulse Width Slack | **+0.370 ns** |
| Timing Closure / Design Closure Summary | **Pass / Pass** |
| CDC-50006 / CDC-50007 | **均为 0 违规、0 waiver** |
| Signoff 全部 High 规则 | **违规及 waived 计数均为 0** |
| check_timing / 未约束路径 | 所有检查计数均为 0 |
| 自动结果 | `state=passed`，`passed=true`，`problems=[]` |
| +0.3 ns setup 目标 | **未达到**：`setup_margin_goal_met=false`，shortfall=0.279 ns |
| 关键逻辑/RAM 保留复核 | 通过；未发现关键结构被误裁剪的证据 |

**验证边界：registered-boundary out-of-context 内部时序，不是板级 I/O 签核、FPGA 下载或硬件测频，也不是完整 TX+RX+Retx NIC 集成时序。** Hold 余量仍很小；后续 RTL、seed、工具或系统集成变化后必须重新签核。

## 2. 气泡优化效果与测量边界

基线与优化版使用当前相同 BFM：基线为 2026-12-02 通过版本中归档的 M6/M7 模块，优化版为 2026-12-10 模块。

| 指标 | 优化前基线 | 优化后 | 说明 |
|---|---:|---:|---|
| M7 首个读响应返回前的已发请求数 | 1 | **8** | 有界多读，不再等待前一响应才发下一请求 |
| M7 请求平均启动间隔 | 7.1905 cycles | **1.1429 cycles** | 64-beat 独立请求/响应/输出线程测试 |
| M7 payload 输出平均启动间隔 | 7.0000 cycles | **1.0000 cycle** | 相同 BFM 开销下测得 |
| M6 500 B 新消息输入接受到 commit | 44 cycles | **31 cycles** | 无反压；packet count 除法由 26 拍降为 13 拍 |
| M6 4 B 小消息输入接受到 commit | 18 cycles | **18 cycles** | 本来不需要进入除法段 |

原始记录：[基线测量](../integrations/rx/build/bubble-reference/20261210-122703/result.json)、[M7 优化测量](../integrations/rx/build/timing-iterations/20261210-121924-2687b4/test-m7-core-verilator.log)、[M6 优化测量](../integrations/rx/build/timing-iterations/20261210-121924-2687b4/test-m6-core-verilator.log)。

这些是**模块级模型周期测量**，不是整网卡实测吞吐率。M7 仍为每 lane 单 packet active，需等待 completion 才能处理下一包；M6 仍为全局单事务状态机。本轮没有消除这两个限制，也没有测端到端线速。

## 3. 工程与约束

| 项目 | 配置 |
|---|---|
| Family / Device | Agilex 7 / AGIB027R29A1E2VC |
| Quartus | Prime Pro 25.1.0 Build 129，Patch 0.36 |
| 生产核心 / 测量顶层 | `mkRxTop` / `rx_core_benchmark` |
| 时钟 | 单时钟 `rx_clk` |
| 目标 / 理想周期 | 450 MHz / 2.222222… ns |
| 实际 SDC 周期 | **2.222 ns**：适配 Quartus 1 ps 精度，向下取整，不放宽目标 |
| Fitter 周期 | **2.072 ns**，比实际签核周期收紧 0.15 ns |
| Signoff 周期 | **2.222 ns** |
| Seed | **2** |
| 优化 / 并行度 | HIGH PERFORMANCE EFFORT / 8 |
| Timing Models / Device Status | Final / Preliminary |

Fitter 使用更紧的独立约束优化布局；fit 完成后，工程自动切回真实 450 MHz SDC，再生成标准 STA、全工作角报告及 GUI Design Closure。最终 QSF 只引用实际签核 SDC，不把收紧量当作实测余量。

仅 virtual input→首级寄存器、末级寄存器→virtual output 路径被排除；所有内部及模块间寄存器路径均参与检查，未添加内部 false-path 或 multicycle 放宽。配置、四路数据、DMA 回应与反压信号保持动态。

## 4. 最终资源：Fitter 数值

| 资源 | 使用量 | 器件容量 | 报告占比 |
|---|---:|---:|---:|
| Logic utilization，ALMs needed | **70,036** | 912,800 | **8%** |
| Dedicated logic registers | **176,495** | — | — |
| Total block memory bits | **2,234,604 bit** | 271,810,560 bit | **<1%** |
| M20K blocks | **707** | 13,272 | **5%** |
| DSP blocks | **0** | 8,528 | 0% |
| PLLs | **0** | 36 | 0% |
| 物理引脚 | **1** | 1,040 | <1% |
| ALMs containing virtual pins | **2,794** | — | <1% |

资源含外层测量寄存器、虚拟引脚及物理复制/retiming 开销，不是纯核心成本；不能简单减去 2,794 得到精确 core-only 利用率。`get_registers` 节点集合不等同于 Fitter Dedicated logic registers，不能混用或直接相加。

### 气泡优化的资源代价

| 指标 | 优化前 450 MHz 版本 | 气泡优化后最终版本 | 变化 |
|---|---:|---:|---:|
| ALMs | 67,741 | **70,036** | +2,295 |
| 逻辑寄存器 | 166,267 | **176,495** | +10,228 |
| M20K | 699 | **707** | +8 |
| Block memory bits | 2,233,100 | **2,234,604** | +1,504 |
| 最低 Fmax | 471.92 MHz | **454.34 MHz** | −17.58 MHz |
| 最差 setup | +0.103 ns | **+0.021 ns** | −0.082 ns |

差值包含多读 metadata/token 缓冲、流水、物理复制、retiming 和布局变化，不能全部归因于单项修改。最终 seed 2 比同 RTL 的 seed 1 基线找回约 15 ps setup，但仍低于优化前版本的余量。

### 关键存储

- M4：4 lane × even/odd，**8 个 bank 的实际实现均为 1040×256，合计 208 个 M20K**，没有缩窄 payload 数据。
- M6 pending packet：逻辑 **64×217**，有效字段优化后 **64×207**，**6 个 M20K**；opcode/ECN 在 M6 后续无消费者，不是 payload 位宽减少。
- 16 个小 FIFO 使用参数、行为相同的 logic 变体：M4 的 4×`wireQ/inQ/releaseQ`，以及 M7 的 4×`completionQ`。公开队列深度没有因此缩小；其他 FIFO 和 payload RAM 不作全局 logic 映射。

## 5. 全工作角时序

下表为包含外层采样寄存器的 `all_internal` 结果，`core_internal` 另行检查也通过。Slack 单位为 ns。

| 工作角 | Fmax，MHz | Restricted Fmax，MHz | Setup | Hold | Min pulse width |
|---|---:|---:|---:|---:|---:|
| Slow vid2 100°C | **454.34** | **454.34** | **+0.021** | +0.021 | **+0.370** |
| Slow vid2b 100°C | 455.17 | 455.17 | +0.025 | +0.025 | +0.370 |
| Fast vid2a 0°C | 598.44 | 598.44 | +0.551 | **0.000** | +0.679 |
| Fast vid2a 100°C | 542.01 | 542.01 | +0.377 | +0.002 | +0.645 |
| Fast vid2 100°C | 540.83 | 540.83 | +0.373 | 0.000 | +0.642 |

所有工作角 setup/hold 均无负 slack，普通和 Restricted Fmax 均高于 450 MHz。Recovery/removal 无适用路径，记为 N/A / Not Found，不表述为数值 slack 通过。

最差 setup 路径：

```text
Corner: Slow vid2 100C Model
From: boundary_EN_configureEpoch
To:   dut|dma_lanes_1|failed
Slack: +0.021 ns
```

最差 hold 路径：

```text
Corner: Fast vid2a 0C Model
From: dut|ordered_offsetQ|data0_reg[328]
To:   dut|ordered_offsetQ|data0_reg[328]~BLOCK_INPUT_MUX_PASSTHROUGH_X219_Y119_N0_I43_dff
Slack: 0.000 ns
```

## 6. 本轮记录与物理对照

| 运行 | 目录 | 结果 |
|---|---|---|
| 气泡优化 RTL 基线 | `20261210-121924-2687b4` | 450 MHz 通过，Fmax 451.26 MHz，setup +0.006 ns；完整功能回归 |
| **最终选定** | **`20261210-173036-physical-bd7de4`** | **seed 2 / 收紧 0.15 ns；Fmax 454.34 MHz，setup +0.021 ns** |
| 另一物理对照 | `20261210-173232-physical-8d7a9c` | seed 1 / 收紧 0.3 ns；Fmax 450.65 MHz，setup +0.003 ns，未选 |

两次物理对照的源码与 RTL 哈希完全一致，仅布局参数不同。更早的若干对照启动在元数据/路径映射阶段退出，未进入 Quartus，不计作有效时序轮次。

最终选定轮次的 Quartus 日志：Synthesis **2分06秒**，Fitter 约 **25分钟**，标准 STA 与全工作角提取通过；精确阶段时间以 `quartus-compile.log` 和 `timing-report.log` 为准。物理对照复用功能 XML，未重新执行功能测试。

## 7. 已采用的实现修改及取舍

- M4：最低空槽选择/generation 读取和释放校验分级；payload 写入先寄存，帧描述符随最后一个 RAM 写请求提交；入口错误增加局部缓冲；header 由 SOF 明确定义，不再进行冗余 reset/EOF 清零。
- M6：packet count 改为 radix-4 restoring division，寄存器保存 denominator multiples，13 拍完成；商/余数经过 **2,228,224 组**参考对照。
- M7：增加 8 项 read metadata credit，使多个读请求独立在途；每项保存 wordIndex、alignment、BE、SOP/EOP。完整保留 tag/wordIndex/valid 校验、512-bit 拼接窗口和异常处理。
- M7：completion 的完整 64-bit globalSeq、epoch/lane/success 校验分级；异常相对新包启动优先处理。
- M8：最终 admission 单事务持有 barrier 快照，分级比较；队列容量仍在实际提交时检查。
- RX 顶层：错误仲裁选择寄存，反压时保持 source head 和 one-hot grant，实际合并时才推进公平优先级。
- 局部实现：16 个小 FIFO 选用相同行为/参数的 logic 变体，不改 BSC 安装库，不作全局 FIFO 映射。

**取舍必须明确：** 多读和流水改变延迟、在途缓冲及反压时刻，增加资源并降低部分时序余量；不能把启动间隔改善直接宣称为整链吞吐率同比提升。M6 单事务与 M7 单 packet active 仍然存在。

## 8. 功能和来源验证

完整功能参考轮次实际执行：

| 检查 | Verilator | Icarus |
|---|---:|---:|
| M4 核心 | 10/10 | 10/10 |
| M6 核心 long | 16/16 | 16/16 |
| M7 核心 | 11/11 | 11/11 |
| M8 核心 | 13/13 | 13/13 |
| RX Top | 5/5 | 5/5 |
| TX→RX loopback | 1/1 | 1/1 |
| 实际 Quartus RTL + 厂商 RAM 模型 | 未通过该工具兼容性验证 | 5/5 |

- 共 **117 次 cocotb testcase 执行**，包括跨模拟器重复，不是 117 个独立场景；无 failure/error/skipped。
- 仲裁穷举：**22,528/22,528**；radix-4 商/余数：**2,228,224/2,228,224**。
- 自动化单元测试：**23/23**；preflight 与 `git diff --check` 通过。
- M7 新增独立请求/响应/输出线程的启动间隔测试，以及有界反压测试；旧测试中“最多第五个响应”的串行假设已改为验证最终停住并保持头部稳定。
- RX Top 包含 **48 个错误事件超过公共 32-entry FIFO 容量的反压/恢复**场景。
- Verilator loopback 最初使用 GCC16/-Os 编译异常缓慢，后改用 **GCC11/-O0** 完成同一 RTL、同一测试，结果 1/1；这是仿真构建方式变化，不影响 Quartus 结果。
- 最终物理对照复用参考轮次 XML 前核对源码、全部 RTL、厂商模型和 XML 哈希，`functional_evidence.mode=reused_exact_tested_RTL_NOT_rerun`。
- Verilator 的模块/集成测试使用 BSC 通用 RAM 模型。当前厂商模型有 Verilator C++ 编译兼容性问题，不声称实际 Quartus RAM bundle 已通过 Verilator。

## 9. 综合裁剪和逻辑保留复核

**确实发生了正常 sweep；未发现关键模块、整条 lane、主要接口或 payload 存储被误裁空的证据。不是零 sweep，也不是形式等价证明。**

| 检查 | 最终结果 |
|---|---|
| 顶层连接 | 166 个端口，输入 2,239 位（含 CLK）、输出 3,347 位，无 DUT 输入绑常量 |
| 测量边界 | 5,585 位，与综合报告匹配 |
| post-fit 接口活性 | 16/16 组主要输入、20/20 组输出/状态均有有效路径 |
| lane / 状态 | M4–M8 均保留；M4/M5/M7 四 lane、64 组 generation 状态均在 |
| 队列 | M7 六类队列 × 四 lane 共 24 组、M8 四个 QP ordered queue 均保留 |
| RAM | 8 个 payload bank 完整 1040×256；M6 pending 64×217→64×207 有死字段依据 |
| FIFO 特化 | 顶层及 M7 的类型替换可逆；logic 变体去掉模块改名/ramstyle 后与原 FIFO 逐字一致 |
| 来源 | 当前 240 个 RX 范围文件、全部导出 RTL 哈希与本轮一致 |

完整删除表的压缩范围展开后，与自报 **14,229 个删除节点**完全对齐：常量1寄存器68、常量0寄存器522、等价合并寄存器4,207、无扇出寄存器9,183、生成 RAM 常量位125、无扇出 RAM 位124。RAM 位节点不是完整 M20K bank 数。

本轮没有运行综合前后形式等价或 post-fit 功能仿真。功能回归验证的是综合输入 RTL/厂商模型，新增 post-fit 审计验证结构与连通性；不能报告所有行为已获100%等价证明。

## 10. 剩余设计规则及板级边界

Signoff High/waived 全为0，Design Closure 为 Pass；Design Assistant Summary 仍为 **Medium Severity Violations**：

| 规则 | 等级 | 数量 |
|---|---|---:|
| FLP-10501，CLK 未按板卡指定物理引脚 | Medium | 1 |
| CDC-50101，外层同域 false-path 测量信号的识别提示 | Low | 30 |
| TMC-20602，端点布局压力提示 | Low | 8 |
| LNT-30010，net 同时驱动 reset 与 clock enable | Low | 1 |

更早阶段仍有 **RES-10204（High / 1，缺少 Reset Release IP）**和 **RES-30134（Medium / 5,000+，reset reachability）**，均保存在 `earlier_stage_findings`，没有 waiver 或隐藏。器件时钟不确定性仍有 preliminary 提示。

**Timing Analyzer 的 Design Closure Pass 不等于所有阶段零违规，更不是板级签核。** 上板前需要实际引脚、PLL/时钟、Reset Release IP、接口 CDC 和 I/O delay 约束。未执行 Assembler、下载 FPGA 或硬件测频。外层采样壳不是协议保持的 ready/enable 适配器，不能直接作为板级接口。

## 11. 在 Quartus 中打开与复核

打开 [最终选定工程 rx_core_450mhz.qpf](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/project/rx_core_450mhz.qpf)：

```text
/home/ziheng/rdma-ji/open-rdma-rtl/integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/project/rx_core_450mhz.qpf
```

确认窗口标题包含 `20261210-173036-physical-bd7de4`，不要刷新旧工程来判断新结果。

- Compilation Report → Fitter Summary / Resource Usage / RAM Summary：核对第4节资源。
- Tools → Timing Analyzer → Design Closure Summary：Pass；Design Assistant Summary 为 Medium。
- Fmax Summary：最低 454.34 MHz；Setup Summary：+0.021 ns；Hold Summary：0.000 ns。
- Operating Conditions：核对全部5个工作角，使用 post-fit/final snapshot。
- 查看既有结果无需重编译；保留整轮目录，不要只搬 QPF/QSF。

## 12. 复现命令

从仓库根目录执行，默认目标仍为400 MHz，用显式参数复现选定的450 MHz配置：

```bash
export PATH="$HOME/.local/opt/rdma-sim/bin:$PATH"
make -C integrations/rx timing-iteration \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc" \
  QUARTUS_FAMILY="Agilex 7" QUARTUS_DEVICE=AGIB027R29A1E2VC \
  QUARTUS_TARGET_MHZ=450 QUARTUS_SEED=2 \
  SETUP_MARGIN_NS=0.3 FIT_MARGIN_NS=0.15 LOGIC_FIFO_PROFILE=rx-control
```

此入口会重新跑功能测试并创建新轮次，不能保证另一工具版本/环境下精确重现 picosecond 级结果。`SETUP_MARGIN_NS` 是独立记录的期望余量，不会伪造达标；`FIT_MARGIN_NS` 只用于物理优化。判断时同时查看 `passed` 和 `setup_margin_goal_met`。

## 13. 原始证据

| 原件 | 内容 |
|---|---|
| [最终 result.json](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/result.json) | 频率、余量目标、功能复用来源、全部时序与DA结论 |
| [timing_config.json](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/project/timing_config.json) | 实际 seed、fit/signoff周期 |
| [Fitter summary](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/project/output_files/rx_core_450mhz.fit.summary) | 最终资源 |
| [Fitter 完整报告](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/project/output_files/rx_core_450mhz.fit.rpt) | RAM及资源细项 |
| [STA 完整报告](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/project/output_files/rx_core_450mhz.sta.rpt) | GUI Design Closure、最差路径 |
| [Signoff DA](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/project/output_files/rx_core_450mhz.tq.drc.signoff.rpt) | High/Medium/Low及waived计数 |
| [全工作角汇总](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/project/timing_reports/summary.tsv) | 逐工作角/检查/路径 |
| [保留审计 result.json](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/retention_audit/result.json) | 结构及来源复核，含证据SHA256 |
| [裁剪明细](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/retention_audit/sweep_removals.csv) | 完整删除表展开 |
| [RAM清单](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/retention_audit/ram_inventory.tsv) | 物理存储维度 |
| [post-fit接口活性](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/retention_audit/postfit/interface_liveness.tsv) | 16组输入/20组输出 |
| [post-fit状态/队列](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/retention_audit/postfit/register_groups.tsv) | lane、generation、队列保留 |
| [源码指纹](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/source_hashes.json) / [RTL manifest](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/rtl/manifest.json) | 原始/映射后哈希、源码快照 |
| [气泡优化前报告](rx-resource-timing-20261202.md) | 优化前450 MHz结果，不是当前最新结果 |

原始编译数据库和报告位于 build 下；clean/删除 build 会丢失。不要仅保存 Markdown 后删除原始证据。所有旧轮次及其原始失败状态均保留。
