# RX M4–M8 最新资源与时序报告

- 验证日期：2026-12-01。
- 对象：完整生产 RX 链路 M4–M8，而非各子模块独立结果的汇总。
- 通过轮次：`20261201-104431-5eb3bc`。
- 数据来源：本轮布局布线后的 Fitter、全部工作角 STA、Signoff Design Assistant 及自动验收结果。
- 生成报告时已复核：当前构建输入的源码指纹、导出 RTL SHA256 与本轮归档一致。本报告没有重新执行编译。

## 1. 结论摘要

**整条 RX 链路在 Agilex 7 / AGIB027R29A1E2VC 上，通过 400 MHz OOC 内部时序验证；Timing Analyzer 的 Design Closure Summary 为 Pass。**

| 指标 | 最新结果 |
|---|---|
| Fitter | Successful |
| 时钟约束 | 2.500 ns / 400 MHz |
| 最低 Fmax / Restricted Fmax | **400.32 / 400.32 MHz** |
| 最差 Setup Slack | **+0.002 ns** |
| 最差 Hold Slack | **+0.002 ns** |
| 最差 Minimum Pulse Width Slack | **+0.595 ns** |
| Timing Closure / Design Closure Summary | **Pass / Pass** |
| Signoff 全部 High 规则 | **违规 0，waived 0** |
| CDC-50006 / CDC-50007 | **均为 0 违规、0 waiver** |
| check_timing / 未约束路径 | 所有检查计数均为 0 |
| 自动验收 | `state=passed`，`problems=[]` |

**边界：这是芯片内部 registered-boundary out-of-context 验证，不是板级 I/O 签核、下载验证或硬件测频。最差 setup/hold 余量仅约 2 ps，后续 RTL、seed 或系统集成变化后必须重新编译验证。**

## 2. 工程与编译配置

| 项目 | 配置 |
|---|---|
| FPGA Family | Agilex 7 |
| FPGA Device | AGIB027R29A1E2VC |
| Quartus | Prime Pro 25.1.0 Build 129，Patch 0.36 |
| 生产核心 | `mkRxTop`，完整连接 M4–M8 |
| 测量顶层 | `rx_core_benchmark` |
| 时钟 | `rx_clk`，周期 2.500 ns |
| Snapshot | 布局布线后的 final |
| 优化模式 | HIGH PERFORMANCE EFFORT |
| 并行处理器 | 8 |
| Timing Models / Device Status | Final / Preliminary |
| 编译阶段 | Synthesis → Fitter → STA；未执行 Assembler/下载 |

所有数据、配置、DMA 回应和反压接口保持动态。仅最外层虚拟引脚路径排除；M4–M8 内部及模块间寄存器路径没有 false-path 或 multicycle 放宽。外层测量壳不是协议保持的 BSV ready/enable 适配器，不能直接作为板级接口。

## 3. 最终资源消耗

以下采用 **Fitter 最终实现数值**，不是综合估计值。

| 资源 | 使用量 | 器件容量 | 报告占比 |
|---|---:|---:|---:|
| Logic utilization，ALMs needed | **63,997** | 912,800 | **7%** |
| Dedicated logic registers | **139,944** | — | — |
| Total block memory bits | **2,243,756 bit** | 271,810,560 bit | **<1%** |
| M20K blocks | **775** | 13,272 | **6%** |
| DSP blocks | **0** | 8,528 | 0% |
| PLLs | **0** | 36 | 0% |
| 物理引脚 | **1** | 1,040 | <1% |
| ALMs containing virtual pins | **2,794** | — | <1% |

说明：

- 数值包含测量边界和虚拟引脚相关开销，不是扣除封装后的纯核心成本；不能简单减去 2,794 后宣称得到精确 core-only 资源。
- 物理引脚只有 CLK，其余测量接口为 virtual pin。
- `get_registers` 集合数量与 Fitter 的 Dedicated logic registers 不是同一口径，本表只使用后者。

### 3.1 关键存储映射

| 存储 | 实现情况 |
|---|---|
| M4 payload | 四 lane，每 lane even/odd 两个逻辑 bank，共 **8 个 1040×256 bank**，均为 M20K |
| M6 pending packet | 逻辑维度 **64×217**，实际有效字段优化后为 **64×207**，使用 **6 个 M20K** |
| 存储保留检查 | 通过，未因常量化或未连接而裁剪关键 bank |

### 3.2 与此前实现的资源对比

| 轮次 | ALMs | 逻辑寄存器 | M20K | 最低 Fmax | 验证结论 |
|---|---:|---:|---:|---:|---|
| 初始 `000408-baseline` | 68,544 | 123,326 | 769 | 292.23 MHz | 时序失败 |
| 旧轮次 `004455-5f06ec` | 61,526 | 135,865 | 775 | 400.16 MHz | 时序通过，但 CDC High 未清、Design Closure Fail |
| **最新 `104431-5eb3bc`** | **63,997** | **139,944** | **775** | **400.32 MHz** | **时序、Signoff High 门禁和 GUI Design Closure 均通过** |

相对旧 400.16 MHz 轮次，最终 ALM 增加 2,471、寄存器增加 4,079，M20K 不变。差值包含流水线、复制、retiming 和布局变化，不能全部归因于某一个 RTL 修改。

## 4. 全工作角时序结果

下表为包含外层采样寄存器的 `all_internal` 路径组；生产 `core_internal` 路径组另行检查也全部通过。数值单位除频率外均为 ns。

| 工作角 | Fmax，MHz | Restricted Fmax，MHz | Setup Slack | Hold Slack | Min Pulse Width Slack |
|---|---:|---:|---:|---:|---:|
| Slow vid2 100°C | **400.32** | **400.32** | **+0.002** | +0.020 | +0.635 |
| Slow vid2b 100°C | 402.09 | 402.09 | +0.013 | +0.032 | **+0.595** |
| Fast vid2a 0°C | 522.19 | 522.19 | +0.585 | +0.003 | +0.809 |
| Fast vid2a 100°C | 481.46 | 481.46 | +0.423 | +0.005 | +0.785 |
| Fast vid2 100°C | 477.10 | 477.10 | +0.404 | **+0.002** | +0.784 |

- 全部工作角 setup、hold 均无负 slack。
- 普通和 Restricted Fmax 均不低于 400 MHz。
- Recovery/removal 无适用路径，报告为 N/A / Not Found，不能表述为某个数值 slack 通过。
- check_timing 所有计数为零，包括 no_clock、multiple_clock、no_input_delay、no_output_delay、loops、unsupported_latches 等。
- 未约束时钟、输入/输出及相关路径的 setup/hold 计数均为零。此结论不意味着外层虚拟 I/O 已完成板级签核。

### 4.1 最差 Setup 路径

```text
工作角：Slow vid2 100C Model
From：dut|buffer_lanes_2_inQ|arr_rtl_0|auto_generated|altera_syncram_impl1|ram_block2a8~reg0
To：  dut|buffer_lanes_2_active~RTMDUPLICATE_Duplicate_102
Slack：+0.002 ns
```

### 4.2 最差 Hold 路径

```text
工作角：Fast vid2 100C Model
From：dut|buffer_lanes_3_currentGeneration[3]
To：  dut|buffer_lanes_3_currentGeneration[3]~BLOCK_INPUT_MUX_PASSTHROUGH_X201_Y197_N0_I53_dff
Slack：+0.002 ns
```

## 5. Design Assistant 与剩余限制

### 5.1 Signoff 结果

- CDC-50006：**0 violations / 0 waived**。
- CDC-50007：**0 violations / 0 waived**。
- Signoff 所有 High 规则的违规数及 waived 数均为零。
- GUI Design Closure Summary：**Pass**。
- GUI Design Assistant Summary：**Medium Severity Violations**，不是零警告。

保留的 Signoff 提示：

| 规则 | 等级 | 数量 | 含义 |
|---|---|---:|---|
| FLP-10501 | Medium | 1 | CLK 尚未根据实际板卡指定物理引脚 |
| CDC-50101 | Low | 30 | 外层其余同域 false-path 测量信号的同步器识别提示 |
| TMC-20602 | Low | 6 | 寄存器到时序端点的布局压力提示 |

没有关闭 CDC 检查规则，也没有使用 waiver。仅对确认属于 OOC 测量壳的 16 组输入总线修正同步器识别；不涉及生产核心和复位采样器。

### 5.2 不能宣称板级设计已签核

其他阶段仍有：

- Elaborated：**RES-10204，High / 1**，缺少 Reset Release IP。
- Synthesized：**RES-30134，Medium / 5,000+**，寄存器不可从 Reset Release IP 到达；数量为报告截断下限。
- 时钟不确定性器件特性仍有 preliminary 提示；Fitter 的 Timing Models 为 Final，但 Device Status 为 Preliminary。

这些问题在最终 result.json 的 `design_assistant.earlier_stage_findings` 中保留，未隐藏。上板前必须结合实际引脚、时钟、接口 CDC 和复位架构完成集成，并重新验证。**Timing Analyzer 的 Design Closure Pass 不等于所有阶段 Design Assistant 零违规。**

## 6. 功能及流程验证

| 验证项 | 结果 |
|---|---:|
| M4 核心，Verilator | 10/10 |
| M4 核心，Icarus | 10/10 |
| RX Top，Verilator / Icarus | 各 5/5 |
| TX→RX loopback，Verilator / Icarus | 各 1/1 |
| 实际 Quartus RAM bundle，Icarus + 厂商模型 | 5/5 |
| error 仲裁穷举 | 22,528/22,528 |
| 自动化单元测试 | 14/14 |
| preflight、源码指纹、导出 RTL 哈希 | 通过 |

各 cocotb suite 无失败、错误或跳过。Verilator 的集成回归使用 BSC 通用 RAM 模型；当前厂商 RAM 模型存在 Verilator C++ 编译兼容性问题，因此不声称实际 Quartus RAM bundle 通过 Verilator。

## 7. 综合 sweep / 逻辑保留复核

针对“是否因为逻辑被裁空才达到 400 MHz”，对最新通过轮次补做了源码/封装、综合裁剪表、Fitter RAM 表以及 post-fit 时序网表的只读检查，没有重新编译或修改生产 RTL。

**结论：确实发生了正常综合优化；检查未发现整模块、整条 lane 或主要有效接口被误裁剪的证据。此结论不是“零 sweep”，也不是形式等价证明。**

### 7.1 优化删除节点的完整计数

综合 `Registers Removed During Synthesis` 表中的压缩范围展开后，与报告自报的 12,252 个节点完全对齐：

| 原因 | 节点类型 | 数量 |
|---|---|---:|
| 常量 1 | Register | 54 |
| 常量 0 | Register | 484 |
| 等价寄存器合并 | Register | 4,014 |
| 无扇出、无消费者 | Register | 7,455 |
| 常量 0 | 生成 RAM 节点 | 121 |
| 无扇出 | 生成 RAM 节点 | 124 |
| **合计** | | **12,252** |

245 条 RAM synthesized-away 消息对应生成 RAM 的位节点，不是删除了 245 个 M20K 或 245 个完整 RAM bank。Top Causes of Logic Optimized Away During Sweep 表只展示前 10 个根因，不能把它当成完整裁剪清单；本次另外扫描了完整删除表。

### 7.2 保留与连通性证据

| 检查 | 结果 |
|---|---|
| 生产顶层接口封装 | 166 个端口信号逐项连接；2,239 位输入（含 CLK）、3,347 位输出；无 DUT 输入绑常量 |
| 外层采样寄存器 | 应有 5,585 位，综合报告中的测量壳独占寄存器为 5,585，匹配 |
| post-fit 主要输入总线 | 16/16 组存在边界寄存器及有效内部时序路径 |
| post-fit 主要输出/状态接口 | 20/20 组存在来自核心的有效时序路径 |
| 核心模块 | M4–M8 均有最终网表寄存器节点；M4/M5/M7 的四 lane 均保留 |
| generation 状态 | 四 lane × 16 slot，共 64 组源名状态均在 post-fit 网表中找到 |
| M4 payload | 八个 bank 的实现深度/宽度仍为 1040×256，共 208 个 M20K，无 payload 位宽裁剪 |
| M7 队列 | 四路 admitted/payload/completion/completed 队列均保留；payloadQ 仍为 4×370 |
| M8 队列 | 四个 QP 的 ordered queue 均保留 |
| 构建来源 | 当前源码指纹、RTL manifest 哈希与原编译轮次一致 |

这里的寄存器节点包含 Hyper-Register、retiming/复制后的节点，不应作为 Fitter Dedicated logic registers 的替代数值，也不能将各模式计数相加作为资源利用率。

### 7.3 重点裁剪的源码解释

- **M4 BRAM Port A 读响应适配器**：Port A 仅执行 `write=True, responseOnWrite=False`，没有读取该端口响应；其 DOA 寄存器和响应 FIFO 没有消费者，可被删除。存储本体和实际使用的 Port B 读取通路保留。
- **M6 pending packet 217→207 bit**：去掉 packed bits143…152，恰为 opcode[152:145] 和 ECN[144:143]。这些字段已在 parser 阶段处理，M6 后续消费者不使用它们。这是死字段消除，不是声称 opcode/ECN 为常量；地址、长度、tag 等仍保留。
- **M4/M7 readResponseQ 535→527 bit**：去掉 packed bits249…256，即 high[255:248]。512-bit 拼接窗口最多右移31字节并取256位，最高可选源位为503，即 high[247]；最后一个高字节不可能到达 payload。tag、wordIndex、valid 和所有可选数据位保留。
- **M4 errorQ 53→27 bit**：生产者的 qpn/psn 为0，错误码只为0或6，常量传播可消除部分位。生成 RTL 中未指定/default 分支使剩余位宽大于真实变化信息量；不能把27位理解为27个语义可变位。
- **M6 expectedBytes 高位**：它是 remaining 与一个13-bit packet limit 的最小值，所以 bits37…13 恒为0。packetLimitReg[7] 也可按所有 PMTU 编码证明为1；非法 PMTU 另有校验拒绝，不能错误地以“非法 PMTU 的 payload limit 必为0”作解释。
- **Parser 广播配置寄存器**：相同输入、相同更新行为的副本被合并，不等于删掉其他三个 parser；四 lane 的数据路径、队列和有效路径均保留。

### 7.4 证明范围

既有功能回归运行的是综合输入 RTL/厂商 RAM 模型，而不是综合后或布局布线后的功能网表。本次新增的是 post-fit 结构和时序连通性检查，**尚未运行综合前后形式等价，也未运行 post-fit 功能仿真**。因此可报告“未发现错误裁剪证据、主要结构及通路保留”，不能报告“所有行为已获100%等价证明”。

复核原件：

- [结构保留审计 result.json](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/retention_audit/result.json)
- [完整裁剪明细 CSV](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/retention_audit/sweep_removals.csv)
- [RAM 清单](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/retention_audit/ram_inventory.tsv)
- [post-fit 接口活性检查](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/retention_audit/postfit/interface_liveness.tsv)
- [post-fit 模块/lane/generation 状态清单](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/retention_audit/postfit/register_groups.tsv)
- [可重复执行的只读审计 Tcl](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/retention_audit/audit_postfit.tcl)

## 8. 工程与原始报告

最新 Quartus 工程：

[rx_core_400mhz.qpf](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/rx_core_400mhz.qpf)

```text
/home/ziheng/rdma-ji/open-rdma-rtl/integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/rx_core_400mhz.qpf
```

| 原件 | 内容 |
|---|---|
| [result.json](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/result.json) | 全部门禁、时序、测试、资源摘要 |
| [Fitter summary](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.fit.summary) | 最终资源和器件状态 |
| [Fitter 完整报告](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.fit.rpt) | RAM 映射和资源细项 |
| [STA 完整报告](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.sta.rpt) | GUI Design Closure、multicorner 和最差路径 |
| [Signoff Design Assistant](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.tq.drc.signoff.rpt) | CDC、其余规则及 waived 数量 |
| [全工作角 summary.tsv](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/timing_reports/summary.tsv) | 两组内部路径的逐工作角结果 |
| [check_timing.rpt](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/timing_reports/check_timing.rpt) | 约束完整性 |
| [unconstrained_paths.rpt](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/timing_reports/unconstrained_paths.rpt) | 未约束路径计数 |
| [完整轮次及复现报告](rx-m4-m8-quartus-validation.md) | 全部尝试、修复经过、GUI 操作及重新编译方式 |

打开工程时确认标题栏包含 `20261201-104431-5eb3bc`。旧轮次 `20261201-004455-5f06ec` 有 CDC High，其历史 `passed=true` 是旧版门禁漏检所致，不能用它判断最新 Design Closure。原件位于 build 目录，clean 或删除 build 会丢失，不能只保留本 Markdown 后删除原始证据。
