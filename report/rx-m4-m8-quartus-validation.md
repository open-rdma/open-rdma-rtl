# RX M4–M8 Quartus 验证、轮次、资源与时序报告

> **历史范围说明：本文保留 2026-12-01 的 400 MHz 阶段记录。当前最新的 450 MHz / setup +0.103 ns 结果、工程入口及复现参数见 [最新资源与时序报告](rx-resource-timing-latest.md)。本文中的“最新”仅指当时的 400 MHz 阶段，不代表当前工作源码或最新450 MHz实现。**

验证日期：2026-12-01。面向需要在 Quartus 中复核结果、复现编译的 RTL/FPGA 工程人员。

## 1. 最新结论及此前结论的更正

**最新通过轮次：`20261201-104431-5eb3bc`。** 完整生产 RX M4–M8 在 Agilex 7 / AGIB027R29A1E2VC 上完成 synthesis、Fitter 布局布线、标准 STA 和全部工作角分析，400 MHz OOC 内部时序及 Timing Analyzer 的 Design Closure 均通过。

| 验收项 | 最新结果 |
|---|---|
| 自动结果 | `state=passed`、`passed=true`、`problems=[]`，退出码 0 |
| GUI Design Closure Summary | **Pass** |
| GUI Timing Closure / Setup / Hold / Minimum Pulse Width | **Pass** |
| Signoff CDC-50006 | **0 violations / 0 waived** |
| Signoff CDC-50007 | **0 violations / 0 waived** |
| Signoff 全部 High 规则 | 违规计数及 waived 计数均为 0 |
| 最低 Fmax / Restricted Fmax | **400.32 / 400.32 MHz** |
| 全工作角最差 setup / hold | **+0.002 / +0.002 ns** |
| 全工作角最差最小脉宽 slack | **+0.595 ns** |
| check_timing / 未约束路径 | 所有检查计数为 0 |
| M4 / M6 存储 | 八个 1040×256 payload M20K bank、64×217 pending packet M20K 保留 |

**更正旧轮次：** `20261201-004455-5f06ec` 虽然满足 400 MHz setup/hold，但 Signoff 有 15 组 CDC-50006 和 1 组 CDC-50007 High，GUI Design Closure 实际为 Fail。该轮历史 `passed=true` 是旧检查器漏检 Design Assistant 所致，不能作为完整 Design Closure 通过的证据。历史产物不改写。本报告以最新轮次替代旧轮次作为当前验证结论。

### 范围与限制

- 工具：Quartus Prime Pro 25.1.0 Build 129，Patch 0.36；8 个并行处理器，HIGH PERFORMANCE EFFORT。
- 生产 DUT：`mkRxTop`，直接连接 M4–M8；测量顶层：`rx_core_benchmark`。
- `rx_clk` 周期为 2.500 ns。仅外层 virtual input/output 路径排除；所有内部及模块间寄存器路径仍按 400 MHz 分析，没有内部 false-path 或 multicycle 放宽。
- 这是 **registered-boundary OOC 内部时序验证，不是板级签核或硬件测频**。没有执行 Assembler、下载 FPGA 或验证 MAC/PCIe 板级 I/O。
- 外层采样壳只用于时序测量，不是协议保持的 ready/enable 适配器。生产 DUT 的功能另行回归。
- **Timing Analyzer 的 Design Closure Pass 不等于所有阶段的 Design Assistant 零违规。** Signoff 仍有 Medium/Low 提示；Elaborated/Synthesized 阶段还有 Reset Release IP 集成问题，见第 6 节。
- 最差 setup/hold 余量仅约 2 ps。后续改动、其他 seed 或板级集成后必须重新验证。

## 2. 在 Quartus 中复核

### 2.1 必须打开新轮次，而不是刷新旧窗口

在 Quartus Pro 25.1 主窗口选择 **File → Open Project**，打开：

[最新 rx_core_400mhz.qpf](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/rx_core_400mhz.qpf)

```text
/home/ziheng/rdma-ji/open-rdma-rtl/integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/rx_core_400mhz.qpf
```

也可从终端启动：

```bash
quartus /home/ziheng/rdma-ji/open-rdma-rtl/integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/rx_core_400mhz.qpf
```

旧 Timing Analyzer 窗口若标题栏仍包含 `20261201-004455-5f06ec`，会继续显示旧 Fail。关闭旧分析器，从新工程启动 **Tools → Timing Analyzer**，确认标题栏路径包含 `20261201-104431-5eb3bc`。

核对工程设置：

- **Assignments → Device**：Agilex 7，AGIB027R29A1E2VC。
- Top-level entity：`rx_core_benchmark`。
- QIP：同轮次 `rtl/rx.qip`；SDC：`rx_core_400mhz.sdc`。
- 保留整轮目录，不能只搬 QPF/QSF；QSF 的 QIP 指向该轮 RTL。

### 2.2 看资源和 RAM

打开 **Processing → Compilation Report**，查找以下英文标题（不同界面布局可能略有差别）：

1. **Fitter Summary**：Successful，正确器件、顶层。
2. **Fitter Resource Usage Summary**：最终 ALM、寄存器、M20K。
3. **Fitter RAM Summary**：
   - `dut|buffer_lanes_0_evenPayload_memory` / `oddPayload_memory`，以及 lane 1–3，共 8 个逻辑 bank；Type=M20K，Port A Depth=1040，Width=256。
   - `dut|window_pendingPackets|RAM|...|ALTERA_SYNCRAM`：逻辑 64×217，Type=M20K；实际未使用字段优化后为 64×207，使用 6 个 M20K。

### 2.3 看截图中的问题是否消除

在 Timing Analyzer 中查看 **Design Closure Summary**。最新轮次应为：

```text
Design Closure Summary        Pass
  Timing Closure              Pass
    Setup Summary             Pass
    Hold Summary              Pass
    Minimum Pulse Width       Pass
  Design Assistant Summary    Medium Severity Violations
  Unconstrained Paths         Pass
```

`Design Assistant Summary` 仍可能显示 Medium，不是所有行都变成绿色；两项 CDC High 已清零。打开 **Design Assistant (Signoff)** 的规则结果检查 CDC-50006、CDC-50007，均为 0，且 Waived=0。

| 报告面板 | 应核对的值 |
|---|---|
| Clocks | `rx_clk` / 2.500 ns / 400.0 MHz；这是约束，不是测得的 Fmax |
| Fmax Summary | 最低普通与 Restricted Fmax 都是 400.32 MHz |
| Setup Summary | 最差 +0.002 ns，无违例端点 |
| Hold Summary | 最差 +0.002 ns，无违例端点 |
| Minimum Pulse Width Summary | 最差 +0.595 ns |
| Recovery / Removal | Not Found / N/A，无适用路径 |
| Unconstrained Paths | setup/hold 各项计数均为 0 |

若尚未初始化 netlist，在 Tasks 面板依次执行 **Create Timing Netlist → Read SDC File → Update Timing Netlist**，使用已有 post-fit/final snapshot，不是 synthesis/early snapshot。若已初始化，不要重复创建。

Tcl Console 可以执行：

```tcl
report_clocks
report_clock_fmax_summary
set regs [all_registers]
report_timing -setup -from $regs -to $regs -npaths 20 -detail full_path
report_timing -hold -from $regs -to $regs -npaths 20 -detail full_path
report_min_pulse_width -nworst 20 -detail full_path
check_timing
report_ucp
```

逐工作角复核：

```tcl
set index 0
foreach_in_collection op [get_available_operating_conditions -all] {
    incr index
    set_operating_conditions $op
    update_timing_netlist
    puts "Corner $index: [get_operating_conditions_info $op -display_name]"
    report_clock_fmax_summary -panel_name "Fmax corner $index"
    report_timing -setup -from $regs -to $regs -npaths 20 -detail full_path -panel_name "Setup corner $index"
    report_timing -hold -from $regs -to $regs -npaths 20 -detail full_path -panel_name "Hold corner $index"
    report_min_pulse_width -nworst 20 -detail full_path -panel_name "Pulse width corner $index"
}
```

查看现有结果无需重新编译。若重跑，请生成新轮次；GUI 的完整 Start Compilation 可能还运行本 OOC 工程未验证的 Assembler，不能与本报告的 synthesis + fit + STA 范围混淆。

## 3. 轮次记录

共保存 **8 个尝试目录，5 次完成完整 Quartus synthesis + fit + STA**。

| 尝试 | 目录 | 完成 P&R | 最低 Fmax | 结论与处理 |
|---|---|---|---:|---|
| A0 | `20261130-211644-baseline` | 否 | — | 导出器误禁止 M6 的 RegFile.v，未进入 Quartus |
| A1 / P&R 1 | `20261201-000408-baseline` | 是 | 292.23 MHz | setup −0.922 ns，定位 error 仲裁与 M6 RAM 映射 |
| A2 | `20261201-003710-7b4586` | 否 | — | 仲裁穷举通过；发现 RAM 映射遗漏，在 Quartus 前主动中止 |
| A3 | `20261201-004325-ed71cb` | 否 | — | 厂商 RAM 模型在 Verilator C++ 编译阶段失败，改由 Icarus 验证实际 bundle |
| A4 / P&R 2 | `20261201-004455-5f06ec` | 是 | 400.16 MHz | 时序通过，但 CDC High 15+1、Design Closure Fail；旧门禁误报总体 passed，已更正解释 |
| A5 / P&R 3 | `20261201-090313-7382ef` | 是 | 386.40 MHz | CDC High 清零；setup −0.088 ns，需继续收敛 |
| A6 / P&R 4 | `20261201-094616-aa3cff` | 是 | 381.24 MHz | 全局 FIFO 逻辑映射实验，setup −0.123 ns且资源增加，未采纳为默认方案 |
| **A7 / P&R 5** | **`20261201-104431-5eb3bc`** | **是** | **400.32 MHz** | **局部 M4 流水线与计数器优化后，时序、Signoff High 及 GUI Design Closure 均通过** |

A0 没有 result.json 或 Quartus 报告，不能当作完成轮次。A1 的源码快照在启动后、生产 RTL 修改前补存，provenance.json 有说明；后续轮次在启动前快照并结束时校验指纹。旧 result.json 和失败轮次均保留，不改写为新的结论。

最新轮次 Quartus 阶段耗时：Synthesis **2 分 01 秒**，Fitter **23 分 33 秒**，标准 STA **35 秒**，Quartus shell 总计 **26 分 16 秒**。不包含 BSC、功能仿真、穷举和额外 all-corner 报告提取。

## 4. 资源报告

以下均采用 **Fitter 最终数值**，不是 synthesis estimate。

| P&R 轮次 | ALMs needed | Dedicated logic registers | Block memory bits | M20K blocks |
|---|---:|---:|---:|---:|
| A1 初始 | 68,544 | 123,326 | 2,230,508 | 769 |
| A4 时序通过但 CDC 未清 | 61,526 | 135,865 | 2,243,756 | 775 |
| A5 CDC 修正 | 61,295 | 132,532 | 2,243,756 | 775 |
| A6 全局 FIFO 逻辑映射实验 | 77,186 | 254,250 | 2,143,680 | 215 |
| **A7 最新通过** | **63,997** | **139,944** | **2,243,756** | **775** |

最新实现占器件 ALM 约 **7%**（总 912,800），M20K 约 **6%**（总 13,272），DSP=0、PLL=0、物理引脚 1 / 1,040（CLK）。

相对 A4，最终 ALM 增加 2,471、寄存器增加 4,079；这是两次最终实现的差值，不应简单归为新增流水线的纯 RTL 成本，因为 retiming、复制和布局也发生变化。全局 FIFO 逻辑映射方案没有被保留为默认，最终 manifest 的 `fifo_logic=false`。

资源含测量边界及虚拟引脚开销，其中 2,794 个 ALM 含虚拟引脚。不能简单相减后宣称获得精确 core-only 成本。`get_registers` 的集合数量与 Fitter Dedicated logic registers 不是同一口径，不应混用。

## 5. 时序分析与修复内容

### 5.1 最终全工作角结果

下表为 `all_internal`（含外层采样寄存器）；`core_internal` 另行检查也通过。

| 工作角 | Fmax（MHz） | Restricted Fmax（MHz） | Setup（ns） | Hold（ns） | Min pulse width（ns） |
|---|---:|---:|---:|---:|---:|
| Slow vid2 100°C | 400.32 | 400.32 | +0.002 | +0.020 | +0.635 |
| Slow vid2b 100°C | 402.09 | 402.09 | +0.013 | +0.032 | +0.595 |
| Fast vid2a 0°C | 522.19 | 522.19 | +0.585 | +0.003 | +0.809 |
| Fast vid2a 100°C | 481.46 | 481.46 | +0.423 | +0.005 | +0.785 |
| Fast vid2 100°C | 477.10 | 477.10 | +0.404 | +0.002 | +0.784 |

Recovery/removal 均无适用路径，记为 N/A，不表述为数值 slack 通过。SDC 有两条外层虚拟引脚 false-path，但没有排除内部寄存器路径；“未约束路径为零”不等于“没有任何 exception”。

### 5.2 已采用的修改

1. **RX 顶层 error 仲裁**：首轮 `errorCursor` 反馈约 10 层逻辑、Data Delay 3.323 ns。改为 thermometer priority mask + one-hot grant，保持轮询及背压行为，穷举 22,528 种 ready/cursor 组合。
2. **M6 RAM 导出**：复用同一 BSC 安装的 `Verilog.Quartus/BRAM1.v`，避免 pending packet 存储展开为寄存器；沿用 M6 已验证的固定高 clock-enable 的 BYPASS→NORMAL 等效设置，并用厂商模型验证。
3. **OOC 同步器识别**：CDC High 全部位于 16 组虚拟输入总线→`boundary_*` 测量寄存器，From/To Clock 均为 rx_clk。仅对这些测量总线设置 Synchronizer Identification=Off，不涉及 DUT、真实 CDC 或复位采样器；没有关闭 Design Assistant 规则，没有加入 waiver，没有修改内部时序例外。
4. **M4 读请求分级**：先捕获槽元数据，再进行范围检查和地址计算，缩短 slotBeats 选择到 readPlanQ 的组合链。release 同时等待新增 snapshot 阶段排空，防止槽复用竞态。
5. **M4 generation 局部反馈**：各槽的 generation 计数器本地递增，避免被选计数值经全局多路选择反馈到所有槽。
6. **验收补强**：加入 Signoff 全部 High 违规/waived 计数和 GUI Design Closure 门禁。缺失报告、High 违规、High waiver 或 GUI Fail 都不能通过。Elaborated/Synthesized 的 reset-release 问题单独记录，不能冒充板级已签核。

相关文件：

- [生产 RX 顶层](../integrations/rx/src/RxTop.bsv)
- [M4 生产实现](../m4_rx_packet_buffer/src/RxPacketBuffer.bsv)
- [工程生成与测量边界设置](../integrations/rx/tools/quartus_project.tcl)
- [RTL 导出器](../integrations/rx/tools/export_quartus.py)
- [自动迭代/验收](../integrations/rx/tools/timing_iteration.py)
- [验收器单元测试](../integrations/rx/tools/test_timing_iteration.py)

### 5.3 最终功能门禁

| 检查 | 结果 | 模型/范围 |
|---|---:|---|
| error 仲裁穷举 | 22,528 / 22,528 | 执行 BSV 函数 |
| 自动化单元测试 | 14 / 14 | 含 High CDC、GUI Fail、缺报告及 waiver 防误判 |
| M4 核心 Verilator | 10 / 10 | 含反压、release/复用、非法读、读写重叠 |
| M4 核心 Icarus | 10 / 10 | 同上 |
| Icarus 实际 Quartus bundle | 5 / 5 | 加载厂商 RAM 功能模型 |
| Verilator RX Top / loopback | 5 / 5、1 / 1 | BSC 通用 RAM 模型 |
| Icarus RX Top / loopback | 5 / 5、1 / 1 | BSC 通用 RAM 模型 |

各 cocotb suite 无 failure/error/skipped。厂商 RAM 模型在当前 Verilator 的 C++ 编译阶段存在兼容性问题，因此不声称实际 Quartus RAM bundle 通过 Verilator。通过轮次结束时源码指纹未变，RTL manifest 哈希与文件一致。

## 6. 仍然存在的警告及其含义

**Signoff 的 High 为零，不是整个工程所有阶段零违规。** 最新 Signoff 仍有：

| 规则 | 等级/数量 | 处理边界 |
|---|---|---|
| FLP-10501 | Medium / 1 | CLK 尚未按实际板卡分配物理引脚；不能随便选引脚 |
| CDC-50101 | Low / 30 | 外层其余同域 false-path 测量信号的同步器识别提示，未全局关闭检查 |
| TMC-20602 | Low / 6 | 端点布局压力提示；当前时序通过，但余量小 |

Quartus 将 Signoff 最高等级为 Medium、时序与 UCP 通过的情况汇总为 Design Closure Pass，这与本轮原始 GUI 报告一致。

其他阶段仍有：

- Elaborated：RES-10204，High / 1：缺少器件所需的 Reset Release IP。
- Synthesized：RES-30134，Medium / 5,000+：寄存器不可从 Reset Release IP 到达；计数为报告截断下限。
- 编译警告 20759、15714、12677：对应 reset-release 和板级引脚集成限制。
- Timing Models=Final，但 Device Status=Preliminary，时钟不确定性特性仍有 preliminary 提示。

这些没有被 waiver 或隐藏，最新 result.json 的 `design_assistant.earlier_stage_findings` 保留记录。上板前必须根据实际时钟、引脚和复位架构集成 Reset Release IP、域内复位释放及接口 CDC，然后重新验证；不能用本 OOC Pass 代替。

## 7. 原始证据索引

最新目录：`integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/`。

| 文件 | 内容 |
|---|---|
| [result.json](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/result.json) | 严格验收结论、时序、Design Assistant、测试、资源 |
| [QPF](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/rx_core_400mhz.qpf) | 最新 Quartus 工程 |
| [Fitter summary](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.fit.summary) | 最终资源、器件及状态 |
| [Fitter 完整报告](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.fit.rpt) | RAM 及资源细项 |
| [标准 STA](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.sta.rpt) | GUI Design Closure、multicorner、最差路径 |
| [Signoff Design Assistant](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.tq.drc.signoff.rpt) | CDC 及其余规则计数、waived 数量 |
| [Elaborated Design Assistant](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.drc.partitioned.rpt) | Reset Release IP 缺失 |
| [Synthesized Design Assistant](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/output_files/rx_core_400mhz.drc.synthesized.rpt) | reset-reachability |
| [summary.tsv](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/timing_reports/summary.tsv) | 全部工作角、两组内部路径、四类检查 |
| [check_timing.rpt](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/timing_reports/check_timing.rpt) | 约束完整性 |
| [unconstrained_paths.rpt](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/project/timing_reports/unconstrained_paths.rpt) | 未约束路径计数 |
| [quartus-compile.log](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/quartus-compile.log) | 编译耗时与警告 |
| [source_hashes.json](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/source_hashes.json) / `source/` | 编译前源码快照及 SHA256 |
| [rtl/manifest.json](../integrations/rx/build/timing-iterations/20261201-104431-5eb3bc/rtl/manifest.json) | RTL 清单及哈希，fifo_logic=false |
| `test-*.log` / `test-*.xml` | 回归、穷举、单元测试 |
| `project/timing_reports/corner_N_*.rpt` | N=1…5，与第 5.1 节工作角顺序一致 |

旧轮次文件保留作对照。上述原件位于 build 下，clean/删除 build 会丢失；Markdown 不能替代原始编译数据库和报告。

## 8. 重新编译

从仓库根目录执行：

```bash
export PATH="$HOME/.local/opt/rdma-sim/bin:$PATH"
make -C integrations/rx timing-iteration \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc" \
  QUARTUS_FAMILY="Agilex 7" \
  QUARTUS_DEVICE=AGIB027R29A1E2VC
```

每次创建新轮次，不覆盖通过轮次。脚本退出码：0=功能、OOC 时序及 Signoff/GUI 门禁通过；2=有效报告但时序或设计规则不通过；1=流程错误（make 外层可能统一返回 2）。`state=timing_failed` 与 `state=design_rule_failed` 分开记录。

不要只凭 Fitter/Shell Successful 或旧版 `passed=true` 判断结果。请同时检查 `timing_passed`、`design_assistant_passed`、`design_closure_passed` 及 `earlier_stage_findings`，并遵守 OOC 和板级签核的范围区别。
