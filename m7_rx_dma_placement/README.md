# M7：400 MHz 时序整改与 Quartus 独立验证

本目录实现 RX DMA placement。修改和工具均限定在本模块内，公共 BSV 类型、Python model/BFM 和 Make 规则仍使用 `shared/` 的唯一来源。

## 结论与边界

本次已拆分主要的 payload 对齐组合网络，并提供低引脚测试封装、完整 Verilog 依赖导出和 2.5 ns Quartus 约束。

**2026-11-30：Agilex 7 / AGIB027R29A1E2VC 的独立核心 benchmark 已通过 400 MHz post-fit 验收。** Quartus Prime Pro 25.1.0 Build 129、Patch 0.36；CLK 约束为 2.500 ns。全部五个可用角落最低 Fmax/Restricted Fmax 为 **401.28 MHz**，setup 最小 **+0.008 ns**，hold 最小 **+0.001 ns**，最小脉宽 slack 最小 **+0.798 ns**。约束检查全部为 0，六类 setup/hold 未约束计数全部为 0；同步 reset 下 recovery/removal 无适用路径，不记作已分析通过。

验收范围是下文 `TIMING_SCOPE=core`：只排除虚拟 stimulus/observation 端口边界，没有内部寄存器路径例外。**不代表物理诊断口、板级 I/O 或 PLL/实际 400 MHz 时钟源已验证。** 原物理窄口基线在既定 I/O 预算下失败（126.58 MHz、setup -5.400 ns），其报告保留，不能用核心 PASS 替代。当前裕量仅 8 ps setup / 1 ps hold，集成、布局或器件/约束变化必须重新编译。器件状态仍标记 Preliminary，工具还提示 clock uncertainty characteristics preliminary；上板需处理 Reset Release IP、PLL、pin location 和真实 I/O 约束。

通过轮次：`build/timing-iterations/20261130-123107-5411b7/`。`result.json` 为机器判定，`project/timing_reports/summary.tsv` 和 `corner_*` 为五角落原始证据；`project/m7_core_400mhz.qpf` 可在 GUI 打开。该轮结束时已核对源码 SHA256；后续仿真流程修复见末尾，原始源码快照不改写。48/48 功能测试全部通过，覆盖 native、诊断封装、实际导出 RTL 和退休流水满载/故障专项；这些仿真结果不单独作为频率证据。

| Operating condition | Fmax / Restricted Fmax (MHz) | Setup slack (ns) | Hold slack (ns) |
|---|---:|---:|---:|
| Slow vid2 100C | 402.41 | +0.015 | +0.039 |
| Slow vid2b 100C | 401.28 | +0.008 | +0.043 |
| Fast vid2a 0C | 531.35 | +0.618 | +0.011 |
| Fast vid2a 100C | 495.05 | +0.480 | +0.007 |
| Fast vid2 100C | 496.28 | +0.485 | +0.001 |

核心迭代记录：浅 FIFO 逻辑映射、透明原生接口为 354.74 MHz；独立 lane 综合后为 359.32 MHz；退休 select/commit 两级为 395.73 MHz（该轮另因验证文件变更标记 stale，不作为最终证据）；select/capture/commit 三级为 401.28 MHz 并正式通过。尝试外加 FIFO 接口边界时因 DMA 接受/反压语义改变触发功能失败，已撤回，未用于最终工程。

### RTL 修改

`src/RxDmaPlacement.bsv` 保持原生接口不变：

1. 发起 payload read 时预存 alignment、BE、next offset、SOP/EOP。
2. 响应校验后先做 16/8-byte 粗移位，寄存 312-bit 中间窗口。
3. 下一拍做 4/2/1-byte 细移位，输出 256-bit payload。
4. BE 使用独立逐位比较，不再串接动态左移与减一。next offset 使用末 beat 选择或 `offset + 32`，EOP 不再等待变长加法后的比较。
5. `waitingRead` 与 `alignmentPending` 分离；输出提交后才推进 offset/设置 payloadDone。输出反压保留 token，非法额外响应或 early completion 优先终结该 lane 的流水，不能继续提交待发 beat。

6. `mkRxDmaLane` 独立综合以隔离 lane 调度域。全局退休采用 select/capture/commit 三级：先按完整 64-bit globalSeq 锁定 lane，再取数并出队保存 retire token，最后写 retireQ 后才增加 head；输出满载保留 token，任何 sticky fault 冻结已选择的 lane 或 pending token，reset 清除状态。选中与取数之间 lane FIFO 不会变化，因为退休流水是该 FIFO 的唯一消费者。该改动增加两拍退休延迟，提交上限为每三拍一条，不增加外部 descriptor/payload 缓冲，也不改变 DMA 接受握手。

仍保持每 lane 单 packet、单 read 在途，错误 sticky fail-stop、epoch/identity 检查、一次 release、四 lane globalSeq 有序 retire。没有通过缩短 globalSeq、删掉检查或绑常量来改善时序。

**代价**：相对旧实现增加一个 payload 对齐周期，单 read 往返模型下每 beat 间隔也增加一拍；不是吞吐优化。既有最大 payload 用例在相同测试驱动下从 1060 ns 增至 1316 ns（128 beats，各增加 2 ns）。该数值是功能测试耗时，不是硬件线速测量。若还需要提高持续吞吐，应另行设计带 credit 的多笔 read 流水，不能简单提前清除 waitingRead。

其余潜在路径包括 64-bit retire 比较/递增、四路 retire 仲裁、fault/ready 扇出及宽 FIFO 选择网络。按 STA 排序逐轮整改；没有用内部 false path 或 multicycle 掩盖它们。

## 两种导出顶层

| 用途 | 顶层 | 导出目录 | 说明 |
|---|---|---|---|
| 生产核心/集成 | `mkRxDmaPlacement` | `build/core-rtl/` | 保留全部四 lane 原生接口，6730 个 RTL 端口信号位；作为子模块连接，不能全部当板级引脚 |
| 独立综合/诊断 | `mkM7QuartusTop` | `build/quartus/` | 32-bit 分字装载/读回，89 个 RTL 端口信号位（43 输入、46 输出，含 clock/reset/RDY），避免数千 I/O |

RTL 信号位数按生成 Verilog 的端口表统计，不是 Fitter 最终 physical pin 使用量。常量 RDY 等可能被工具处理，实际 I/O 以 Fitter 为准。

每个 bundle 包含：

- `rtl/*.v`：指定 top 及实际 BSC primitive 依赖闭包；不要求目标机器安装 BSC。
- `m7.qip`：Quartus 文件入口，内部使用相对路径，可整体搬移 bundle。
- `m7.f`：Icarus/Verilator 文件清单，使用时工作目录必须在 bundle 根部。

不能只拷贝顶层 `.v` 而漏掉 FIFO 等库模块。不要把 `tb/TestRxDmaPlacement.bsv` 导出的透明宽接口顶层用于物理 I/O 综合。

## 生成 Verilog

以下命令在 **本模块目录** 执行：

```bash
cd /home/ziheng/rdma-ji/open-rdma-rtl/m7_rx_dma_placement
export PATH=/home/ziheng/.local/opt/rdma-sim/bin:/home/ziheng/.local/opt/rdma-bsc-2025.01.1.Ap8SSv/bsc-2025.01.1-ubuntu-22.04/bin:$PATH
PY=/home/ziheng/.venvs/rdma-cocotb2/bin/python

# 低引脚顶层、全部依赖，并做 Icarus 解析与 Verilator lint
make check-quartus-rtl PYTHON="$PY"

# 如需原生核心，用于工程内部集成
make production-rtl PYTHON="$PY"
```

只生成而不 lint：`make quartus-rtl PYTHON="$PY"`。BSC 中间文件分别在 `build/quartus-bsc/` 和 `build/production/bsc/`，不是建议手工添加到工程的目录。

`tools/export_quartus.py` 通过本模块的 Bluetcl collector 收集依赖，不调用 M1 工具、不复制共享 package。重复导出仅替换它自己管理的 bundle；不要往 bundle 根部手工加入文件，否则为避免误删会拒绝覆盖。

## Quartus：生成工程、完整编译、检查时序

工具入口按 Quartus Prime Pro 25.1 校验。用户必须显式设置实际器件 family 与完整型号（包括 speed grade）；不默认选用某个 Agilex 型号。

```bash
FAMILY='Agilex 7'
DEVICE=AGIB027R29A1E2VC

# 仅生成 QPF/QSF，适合随后在 GUI 中检查和编译
make quartus-project PYTHON="$PY" \
  QUARTUS_FAMILY="$FAMILY" QUARTUS_DEVICE="$DEVICE"

# 或执行完整 Analysis & Synthesis + Fitter + TimeQuest，再输出专项报告
make quartus-timing PYTHON="$PY" \
  QUARTUS_FAMILY="$FAMILY" QUARTUS_DEVICE="$DEVICE"
```

默认工程：`build/quartus-work/m7_quartus.qpf`，顶层固定 `mkM7QuartusTop`。可用 `QUARTUS_WORK_DIR=build/另一目录` 隔离不同器件/实验。没有指定器件时命令会明确报错，不会静默采用默认器件。

分阶段入口：

| 目标 | 行为 |
|---|---|
| `quartus-project` | 生成工程，不做综合或时序证明 |
| `quartus-synth` | 只运行 Analysis & Synthesis，不是时序通过 |
| `quartus-compile` | 完整编译到 Fitter/TimeQuest |
| `quartus-report` | 对已有编译数据库重新出专项时序报告，不重新导出/综合 |
| `quartus-timing` | 完整编译后调用专项报告 |

工程脚本拒绝覆盖非空工程目录，并把本轮 SDC 复制到工程中固定下来。重新生成请使用新的 `QUARTUS_WORK_DIR`。若已在 GUI 添加 board pin、PLL、I/O standard 等，在 Quartus GUI 编译现有工程，或执行 `quartus_sh --flow compile build/quartus-work/m7_quartus`。建议把板级工程放在另一目录并导入 bundle，而不是修改生成物。

### 手工放入已有 Quartus 工程

1. 添加 `build/quartus/m7.qip`，设 Top-level entity 为 `mkM7QuartusTop`。
2. 设置真实 Device；添加 `quartus/m7_400mhz.sdc`。
3. 确认工程没有同时引用旧的同名 Verilog 或另一个 bundle。
4. Start Compilation，必须包含 Fitter；随后用 Timing Analyzer 检查 post-fit 结果。
5. 若用于板卡，按真实 CLK 来源/PLL、pin location、bank 电压、I/O standard 与主机时序更新工程和 SDC。

### SDC 与判定标准

`quartus/m7_400mhz.sdc`：CLK 周期 2.500 ns，派生 clock uncertainty；所有非 CLK 输入（包括同步 RST_N）和输出均有 max=0.250 ns、min=0.000 ns 的同 CLK 评估预算。没有 false path/multicycle，也没有不受约束的异步串行输入。

这些是**独立评估假设**，不是板卡真实走线时序。外部测试控制必须同 CLK；异步开关、JTAG/UART 或另一时钟的主机必须先经过正确的 CDC/同步，不可以直接接到这些端口。实际 PLL/板级预算与此不同，应替换约束，不是放宽到假通过。

报告位置：

- `build/quartus-work/output_files/`：Quartus 自带 synthesis、Fitter、TimeQuest 报告。
- `build/quartus-work/timing_reports/summary.tsv`：每角落的全部路径和核心内部路径 slack、起止点。
- 同目录 `corner_*`：各 operating condition 的最差 setup/hold/recovery/removal、Fmax 和最小脉宽。
- `clocks.rpt`、`constraints.rpt`、`unconstrained_paths.rpt`、`check_timing.rpt`：时钟、约束覆盖与一致性。

`report_timing.tcl` 验证唯一时钟 CLK 的周期为 2.500 ns，并遍历 `get_available_operating_conditions -all`。返回 2 表示存在负 slack，执行错误也不能视为通过。此脚本只负责详细报告；完整机器判定由下述 `timing-iteration` 检查 Fmax、最小脉宽、约束、未约束路径和功能回归，不能仅根据 Tcl 返回 0 宣称 PASS。

### 可复现的一轮自动验收（默认 M4 同口径 core benchmark）

`TIMING_SCOPE=core` 使用 `src/M7CoreBenchmark.bsv` 的原生四 lane 接口，不经过串行诊断 staging/reply 逻辑，也不添加改变 descriptor/payload 接受时机的外部 FIFO。外层 `m7_core_benchmark` 仅寄存外部同步 reset；所有 lane、队列和数据位均可激励和观察，没有绑常量裁剪核心。浅 FIFO 仅在导出副本上添加 `ramstyle="logic"`，不修改 BSC 安装或共享库。其功能测试直接使用实际导出的 RTL 和私有 FIFO primitive。

工程用虚拟 stimulus/observation 端口，只有 CLK 是物理引脚。`quartus/m7_core_400mhz.sdc` 仅排除虚拟输入到首级寄存器、末级寄存器到虚拟输出的路径；外部 reset 也先采样进 `reset_n_q`，其内部 reset 分发照常参与时序。**没有内部寄存器到寄存器的 false path 或 multicycle。** 这是核心集成频率评估，不是物理诊断口或板卡通过。

```bash
export PATH=/home/ziheng/.local/opt/rdma-sim/bin:/home/ziheng/.local/opt/rdma-bsc-2025.01.1.Ap8SSv/bsc-2025.01.1-ubuntu-22.04/bin:$PATH
make timing-iteration PYTHON=/home/ziheng/.venvs/rdma-cocotb2/bin/python \
  QUARTUS_FAMILY='Agilex 7' QUARTUS_DEVICE=AGIB027R29A1E2VC
```

每轮创建独立 `build/timing-iterations/<时间-唯一后缀>/`，保存源码快照与 SHA256、工作区 diff、实际导出 RTL、SDC、工具版本、日志、JUnit XML、完整 Quartus 工程和 `result.json`。先跑核心 10 例与封装 2 例（Verilator/Icarus），core 模式再对实际导出 native RTL 各跑 10 例（每轮共 44 例），再运行 retireQ 满载/故障冻结 pending token 的专项检查各 2 例（总计 48 例），然后综合、布局布线并执行多角落 STA。源码在执行期间变化会拒绝接受结果。此入口执行一轮；失败后按详细关键路径修正 RTL，再执行下一轮，不盲目重试同一设计或放宽核心约束。

返回码：0=指定范围完整验收通过，2=证据完整但时序失败，1=流程或证据不完整。所有角落同时要求 Fmax/Restricted Fmax >=400 MHz，setup/hold 非负，存在的 recovery/removal 非负，最小脉宽无违例，`check_timing` 全部检查计数为 0，setup/hold 未约束路径为 0。core 模式只有上述虚拟接口边界例外，diagnostic 模式没有任何路径例外。

要复现保留物理窄口的评估，加 `TIMING_SCOPE=diagnostic`；它仍使用 `m7_400mhz.sdc` 的同步 I/O 预算，并对实际导出诊断 RTL 各跑 2 例（每轮共 28 例）。诊断口或板级时序不能由 core 的 PASS 推断。

解析器自测：`python -I tools/test_timing_iteration.py`；导出器自测：`python -I tools/test_export_quartus.py`。

若只修改了报告/验证代码，可用同一解释器直接运行 `tools/timing_iteration.py --family 'Agilex 7' --device AGIB027R29A1E2VC --scope core --reuse-fit <先前轮次目录>`。它仍重新生成 RTL 并执行全部功能回归，要求所有 bundle 文件 SHA256 和 SDC 字节完全相同、目标器件相同且先前 Fitter 完成，才复制数据库并用当前脚本重做多角落 STA；RTL 或约束不同会拒绝复用。结果记录来源目录和校验值，不会把旧轮次伪装成重新布局布线。

实际验收至少同时满足：

- Fitter 完整成功；资源、bank、I/O、时钟网络没有阻断错误。
- 所有相关 corner 的 setup 和 hold slack 均非负；存在异步时序路径时 recovery/removal 也满足。
- `check_timing` 没有未解释的 no_clock、缺失 input/output delay、组合环或不一致约束。
- 关键路径未约束计数为 0；不单独根据 Fmax 或综合成功得出结论。
- 查看路径是否落在 `dut_lanes_*`/retire 核心还是 staging/reply/命令解码。窄封装也要满足时序，但封装路径的失败不能直接当成生产核心最差路径。

若失败，记录实际器件、Quartus 版本、最差 corner、slack、From/To、logic/route delay 与路径报告，再据此迭代。芯片型号、speed grade 或约束变化后必须重跑，不能沿用其他器件结论。

## 保留的诊断测试端口

新封装在 `src/M7QuartusTop.bsv`。所有通道可注入/读回，不自动丢弃 payload、错误或 retire，因此核心不会因绑常量被裁掉。

- 输入：CLK、RST_N；`shiftIn_word[31:0]` + `EN_shiftIn/RDY_shiftIn`；`execute_operation[3:0]`、`execute_lane[1:0]` + `EN_execute/RDY_execute`；`EN_advanceResponse/RDY_advanceResponse`。
- 输出：`responseWord[31:0]` + `RDY_responseWord`，`responseWords[4:0]`，`busy`，`faulted`，以及 BSC 对 value method 生成的 RDY。
- 在上升沿 `EN && RDY` 才执行动作；EN 不允许在 RDY=0 时强行脉冲。主机一次只发一个动作，不在同一拍同时调用 shiftIn 和 execute。
- 输入事务按 **MSW-first** 连续调用 shiftIn，不足一字的最高位补零；随后 execute。输入低有效位的 packed layout 直接采用共享 `RxTypes`，不是新的 wire ABI。
- 响应按 **LSW-first** 读取 responseWord，advanceResponse 才消费一字；任意长停顿期间数据保持。每条输入命令也返回一个零值 ACK，必须排空后才能下一条命令。
- op 不支持或输入字数不符，返回 `0xbad00001`，不执行 DUT 事务；它不是 DUT 的 RX error。

| op | 操作 | 输入字数 | 响应字数 |
|---:|---|---:|---:|
| 0 | configureEpoch（低 16 bit） | 1 | 1 ACK |
| 1 | selected lane admitted | 10 | 1 ACK |
| 2 | selected lane completion | 3 | 1 ACK |
| 3 | selected lane payload read response | 17 | 1 ACK |
| 4 | 捕获并消费 DMA request | 0 | 7 |
| 5 | 捕获并消费 DMA payload | 0 | 12 |
| 6 | 捕获并消费 payload read request | 0 | 1 |
| 7 | 捕获并消费 buffer release | 0 | 1 |
| 8 | 捕获并消费 error | 0 | 2 |
| 9 | 捕获并消费 global retire | 0 | 6 |
| 10 | 非破坏 status snapshot | 0 | 4 |

status：`[63:0] retireHead`，bit64 faulted，bit65 retire-notEmpty。每 lane 的八个状态从 `66 + lane*8` 开始，顺序是 admitted-notFull、completion-notFull、readResponse-notFull、request-notEmpty、payload-notEmpty、readRequest-notEmpty、release-notEmpty、error-notEmpty。

**先查询 status，再对可用通道执行命令。** execute 一旦接受，在 DUT 对应方法 ready 前会一直 pending；封装没有超时/取消，等待一个永远不会产生的输出会阻塞整个诊断口，需 RST_N 恢复。fault 后不要继续提交 admitted/configure 命令来试图清错；清错需 reset。它是窄口诊断适配器，不是 PCIe/AXI/UART，也不是线速 DMA 环境。

## 功能验证

```bash
make test PYTHON="$PY"                         # 10 个核心用例
make test-long SIM=icarus PYTHON="$PY"        # 同一套 10 例，不是独立随机 long
make test-diagnostic PYTHON="$PY"             # 2 个窄封装用例
make test-diagnostic SIM=icarus PYTHON="$PY"   # 交叉仿真器验证
```

已执行：核心 10 例与封装 2 例在 Verilator/Icarus 都通过；两个 bundle 均可独立 Icarus 解析及 Verilator lint。lint 存在 BSC FIFO primitive 的初始化截断/不完整 case 警告，不能表述为零警告。未修改 BSC 库来消除这些提示。

覆盖包括四 lane × 32 alignment、全部 1..32-byte tail、连续 256 packet、跨 word、最大 payload、descriptor/payload 反压、错误 tag/word/valid、early completion、重复 response、epoch、倒序 completion 与有序 retire。

2026-11-30 首次补充回归：Icarus RX native 5/5、TX→RX loopback 1/1；当时 E2E 的 Verilator/cocotb 2.1.0 XML 为 **0/2 PASS、2/2 FAIL**，两个数据流场景结束后因取消的后台任务未等待清理而报错。原始失败 XML、日志和状态仍保存在通过轮次的 `integration-results/`，未覆盖或改写为通过。

同日继续验证当前联合工作区，保留其他会话的 M4/M6/M8 修改：共享 runner 补齐 `BRAM1.v`；E2E 测试台初始化全部 BSV `EN_*` 为 0，并在结束时取消、等待所有后台任务；E2E Make 入口增加严格的 2 用例 XML 检查，拒绝 failure/error/skip。Icarus E2E 2/2、RX native 5/5、TX→RX loopback 1/1 通过；正式 `make test SIM=icarus` 重跑与 XML 校验也通过。嵌套 timeout 取消及已完成/等待混合任务的两个专项检查通过。Verilator E2E 交叉验证也已通过 2/2，XML 无 failure/error/skip，运行期间记录的源码 SHA256 未变化。新证据单独保存在 `integrations/e2e/build/verification-runs/20261130-145136-cleanup-3ysn82y2/`，不混入旧轮次。

M7/shared BSV、SDC 和时序脚本已复核与 401.28 MHz 的通过轮次一致；此次只修正仿真/验收流程，没有重新做 Quartus fit。当前联合版本的功能通过不代表整机 400 MHz 或板级时序通过。

集成验证补充：早期并行任务争用 `integrations/*/build`，本会话 loopback 编译曾出现 `cc1plus Bus error`，随后停止重叠构建。M8 会话在当前 M4–M8 工作区版本上完成了串行重跑；本会话随后独立读取 JUnit XML，确认 RX native 5/5、TX→RX loopback 1/1、E2E 2/2，无 failure/error/skip。这些是当前联合版本的功能回归结果，不是仅 M7 改动的隔离对比，也不是 Quartus 时序证明。共享集成目录后续仍需串行使用。
