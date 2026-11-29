# M7：400 MHz 时序整改与 Quartus 独立验证

本目录实现 RX DMA placement。修改和工具均限定在本模块内，公共 BSV 类型、Python model/BFM 和 Make 规则仍使用 `shared/` 的唯一来源。

## 结论与边界

本次已拆分主要的 payload 对齐组合网络，并提供低引脚测试封装、完整 Verilog 依赖导出和 2.5 ns Quartus 约束。

**目前未指定实际 FPGA，未执行目标器件的 Quartus 综合/Fitter/post-fit STA，因此不能声称已经达到 400 MHz。** 功能仿真使用的 2 ns 时钟不含器件延迟，不是 500 MHz 或 400 MHz 的时序证据。最终以目标器件、实际 speed grade、全部相关 corner 的 TimeQuest 报告为准。

### RTL 修改

`src/RxDmaPlacement.bsv` 保持原生接口不变：

1. 发起 payload read 时预存 alignment、BE、next offset、SOP/EOP。
2. 响应校验后先做 16/8-byte 粗移位，寄存 312-bit 中间窗口。
3. 下一拍做 4/2/1-byte 细移位，输出 256-bit payload。
4. BE 使用独立逐位比较，不再串接动态左移与减一。next offset 使用末 beat 选择或 `offset + 32`，EOP 不再等待变长加法后的比较。
5. `waitingRead` 与 `alignmentPending` 分离；输出提交后才推进 offset/设置 payloadDone。输出反压保留 token，非法额外响应或 early completion 优先终结该 lane 的流水，不能继续提交待发 beat。

仍保持每 lane 单 packet、单 read 在途，错误 sticky fail-stop、epoch/identity 检查、一次 release、四 lane globalSeq 有序 retire。没有通过缩短 globalSeq、删掉检查或绑常量来改善时序。

**代价**：相对旧实现增加一个 payload 对齐周期，单 read 往返模型下每 beat 间隔也增加一拍；不是吞吐优化。既有最大 payload 用例在相同测试驱动下从 1060 ns 增至 1316 ns（128 beats，各增加 2 ns）。该数值是功能测试耗时，不是硬件线速测量。若还需要提高持续吞吐，应另行设计带 credit 的多笔 read 流水，不能简单提前清除 waitingRead。

其余潜在路径包括 64-bit retire 比较/递增、四路 retire 仲裁、fault/ready 扇出及宽 FIFO 选择网络。它们需要 STA 排序后再决定是否继续拆分；本次没有用 false path 或 multicycle 掩盖它们。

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
cd /home/mmhh/rdma-ji/open-rdma-design/OpenRDMA-flow/m7_rx_dma_placement
PY=/home/mmhh/miniconda3/envs/cocotb2/bin/python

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
# 将下列值替换为目标器件，而不是照抄占位值
FAMILY='你的器件 family'
DEVICE='你的完整器件型号'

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

工程脚本重新生成 QSF，因此会覆盖这个生成工程的手工设置。**若已在 GUI 添加 board pin、PLL、I/O standard 等，不要再次调用生成 target 覆盖设置；在 Quartus GUI 编译现有工程，或执行 `quartus_sh --flow compile build/quartus-work/m7_quartus`。** 建议把板级工程放在另一目录并导入 bundle，而不是修改生成物。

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
- `build/quartus-work/timing_reports/summary.txt`：专项 summary。
- 同目录 `default_*`、`corner_*`：各 operating condition 的最差 setup/hold/recovery/removal 路径。
- `unconstrained.rpt`、`check_timing.rpt`：约束覆盖与一致性。

`report_timing.tcl` 返回码：1=已识别负 slack 或关键未约束路径；2=执行失败；**3=需人工确认**。当前为避免把 `check_timing` 命令成功误认为零问题，它会要求人工检查该报告，因此即使列出的 slack 非负，也通常返回 3；这不等于已经 PASS，也不必然表示数据路径违例。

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

集成验证补充：早期并行任务争用 `integrations/*/build`，本会话 loopback 编译曾出现 `cc1plus Bus error`，随后停止重叠构建。M8 会话在当前 M4–M8 工作区版本上完成了串行重跑；本会话随后独立读取 JUnit XML，确认 RX native 5/5、TX→RX loopback 1/1、E2E 2/2，无 failure/error/skip。这些是当前联合版本的功能回归结果，不是仅 M7 改动的隔离对比，也不是 Quartus 时序证明。共享集成目录后续仍需串行使用。
