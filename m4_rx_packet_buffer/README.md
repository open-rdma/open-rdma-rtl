# M4：400 MHz 目标优化与 Quartus 低引脚验证

## 范围与当前结论

本模块是四 lane RX packet buffer。实现、综合封装、测试和工程脚本均位于本目录；公共类型和 BFM 仍只引用根级 `shared/`。

**已完成结构性时序优化和功能回归，尚未证明具体 FPGA 上通过 400 MHz。** 用户尚未指定器件及速度等级，因此工程不默认套用其他模块的 device。必须在实际目标器件上完成 Fitter 和多角落 TimeQuest，才能得出 400 MHz 结论。

| 项目 | 当前实现 |
|---|---|
| lane / slot / 最大帧 | 4 lane，16 slot/lane，130 个 256-bit word/slot，最多 4138 byte |
| payload 逻辑容量 | 260 KiB，不含 FIFO/header/metadata；物理 RAM 块消耗以 Fitter 为准 |
| RAM | 每 lane 偶/奇两个同步双端口 bank，各 1040×256 bit；BSC BRAM read latency=2 |
| 写入能力 | 每 lane 每周期一个 256-bit beat；四 lane 独立 |
| 读取 | 校验/地址寄存 → RAM 请求 → 数据捕获；有背压，顺序返回 low/high |
| 综合顶层 | `mkRxPacketBufferQuartus`，32-bit command/response，生成 RTL 共 75 bit 外部端口 |
| 约束 | 400 MHz = 2.500 ns；默认输入/输出 max budget 各 0.500 ns，min 各 0 ns |

### 原有风险与修改

1. 原 payload 使用异步读 `RegFile`，把 tag 校验、地址计算、两次 256-bit 读取和输出选择串入一条组合路径。现在改为 `BRAM2Port` 同步 RAM，地址和输出均寄存，并将事务处理分级。
2. 相邻两个 word 分布在偶/奇 bank，同周期读取，无需复制整个 payload 存储。bank 内地址为 `slot*65 + (wordIndex>>1)`；奇数起始索引时交换 low/high。最后一个 word 的 high 为零，非法请求不访问 RAM，返回 invalid 和全零数据。
3. BE 的 popcount/prefix 检查前移到独立流水级；空闲 slot 查找采用两级四选一，避免显式 16 级优先链。
4. release 排队后暂停新的读校验，等待已经校验的读捕获完成，再回收槽位，避免旧请求读到新 generation 的数据。响应已捕获后，槽位可以回收，不依赖外部立即取走响应。
5. 原透明测试顶层仅四 lane 的数据字段就约 6868 bit，尚不含握手。新增独立窄顶层，不把宽总线映射为板级引脚，也不通过常量绑定裁掉三个 lane 或 payload。

这些改变缩短了主要候选组合路径，但不等同于 post-fit 时序结论；metadata mux、FIFO 控制、宽 header 寄存及物理布线仍可能成为实际关键路径。读延迟增加、有额外 FIFO/寄存器开销，RAM 的物理分块也可能有容量取整。

## 1. 功能回归

从 `OpenRDMA-flow/` 目录执行，cocotb 2 必须显式指定解释器：

```bash
PY=/home/mmhh/miniconda3/envs/cocotb2/bin/python
make -C m4_rx_packet_buffer test PYTHON="$PY"
make -C m4_rx_packet_buffer test-quartus PYTHON="$PY"
make -C m4_rx_packet_buffer test SIM=icarus PYTHON="$PY"
make -C m4_rx_packet_buffer test-quartus SIM=icarus PYTHON="$PY"
```

- 核心 9 例：原有 6 例，加相邻 low/high 边界、在途 release/复用、读写并行/连续 ingress、随机响应背压及错误队列背压。随机并行用例还检查 128 beat 连续输入不退化为每两周期一个 beat。
- 窄顶层 2 例：四 lane 任意数据、header/长度/tag 和 payload 完整回读，释放/旧 tag 错误、状态、非法命令和 command/response 背压。
- Make 会核验 cocotb XML，避免 testcase 失败但 runner 退出码仍为 0 时误报成功。
- 当前 short/long 是同一组用例，不把 long alias 称为额外覆盖。
- BFM 的 2 ns 仿真周期只用于功能仿真，不能证明 FPGA 达到 500 MHz 或 400 MHz。

本次 Verilator / Icarus 的核心与封装回归均通过。本会话因共享目录争用停止了自己的集成构建；随后 M8 会话以包含当前 M4–M8 修改的工作区串行完成 Verilator 集成验证，本会话只读复核对应 JUnit XML：RX native 5/5、TX→RX loopback 1/1、E2E 2/2，均无 failure/error/skip。这些是功能仿真结果，不是 FPGA post-fit 时序结论。

## 2. 导出可以交给 Quartus 的 Verilog

```bash
PY=/home/mmhh/miniconda3/envs/cocotb2/bin/python
make -C m4_rx_packet_buffer check-quartus-rtl PYTHON="$PY"
```

该命令先编译 BSV，再根据实际层次收集所有支持库，最后运行 Icarus 展开检查及 Verilator lint。导出阶段只读复用现有 M1 的通用 Bluetcl 收集器，不复制公共源码或修改 M1。

产物位于：

```text
m4_rx_packet_buffer/build/quartus-rtl/
├── rtl/
│   ├── mkRxPacketBufferQuartus.v   # Quartus 顶层
│   ├── BRAM2.v                    # 同步 RAM 推断模板
│   └── ...                        # SizedFIFO、RWire、RegN 等真实依赖
├── m4.qip                         # 导入 Quartus 的推荐入口
├── m4.f                           # 相对路径 RTL filelist
└── manifest.json                  # 顶层、文件清单和外部端口数
```

**不要只复制顶层那一个 `.v`。** 可以复制整个 `quartus-rtl/` 到其他机器，再导入其中的 `m4.qip`；QIP 路径相对于其自身，不依赖 BSC 的绝对安装路径。bundle 采用通用同步 `BRAM2.v` 推断 RAM，不需要另行生成厂商 IP；是否映射硬 RAM 必须查综合/Fitter 报告。

现有 BSC 支持库的仿真初始化存在宽度截断及不完整 case 的 lint 警告，当前 lint 使用 `--Wno-fatal`，没有修改这些共享/第三方库。不要将“lint 退出成功”理解为“没有任何 warning”。

仅需原始生产核心的宽接口 Verilog 时：

```bash
make -C m4_rx_packet_buffer production-verilog PYTHON="$PY"
# build/production/mkRxPacketBuffer.v，用于集成，不要直接用作低引脚 Quartus 顶层。
```

## 3. 生成 Quartus 工程并完整验证

下面两个变量需要换成你自己的真实 family 和完整 part number，**包括速度等级**。不要把占位文本原样传入：

```bash
PY=/home/mmhh/miniconda3/envs/cocotb2/bin/python
FAMILY='你的 Quartus 器件系列名称'
DEVICE='你的完整器件型号'

# 只创建工程，便于先在 GUI 查看 device/SDC。
make -C m4_rx_packet_buffer quartus-project PYTHON="$PY" \
  QUARTUS_FAMILY="$FAMILY" QUARTUS_DEVICE="$DEVICE"

# 完整 synthesis + Fitter + Timing Analyzer，再输出多角落详细报告。
make -C m4_rx_packet_buffer quartus-compile PYTHON="$PY" \
  QUARTUS_FAMILY="$FAMILY" QUARTUS_DEVICE="$DEVICE"
```

默认工程和报告：

```text
m4_rx_packet_buffer/build/quartus-project/
├── m4_400mhz.qpf
├── m4_400mhz.qsf
├── m4_400mhz.sdc
├── output_files/                  # Quartus 原生 synthesis/Fitter/STA 报告
└── timing_reports/
    ├── summary.txt                # 各 corner 的最差 slack
    ├── clocks.rpt
    ├── check_timing.rpt
    ├── unconstrained_paths.rpt
    └── corner_*_{setup,hold,recovery,removal,fmax}.rpt
```

- `quartus-synth` 只做 Analysis & Synthesis，**不能**用它证明 400 MHz。
- 工程 SDC 首次从 `quartus/m4_400mhz.sdc` 复制。后续保留工程中的 SDC，避免覆盖你调整的 I/O budget；若改了源模板，需要自行同步，或者使用新的 `QUARTUS_PROJECT_DIR`。
- 切换器件/速度等级建议换一个新的 `QUARTUS_PROJECT_DIR=build/quartus-<device>`，避免混淆旧报告。
- 工程生成器只重建带有本工具 marker 的目录，不覆盖其他 Quartus 工程。
- `quartus-compile` 会在多角落 setup/hold 等检查出现负 slack 时返回失败；即使脚本成功，也要核对未约束路径、资源及 RAM 映射，不能只看退出码。

### GUI 操作

1. 打开生成的 `m4_400mhz.qpf`，确认 Device 的型号和速度等级正确。
2. Top-Level Entity 必须是 `mkRxPacketBufferQuartus`，不是 `mkTestRxPacketBuffer` 或原始宽接口核心。
3. 检查 Files 中已包含 `m4.qip` 和工程 `m4_400mhz.sdc`；不能只添加顶层 `.v` 而漏掉支持库。
4. 在 Timing Analyzer 中确认 `m4_clk` 的 period 为 **2.500 ns**；默认不加数据 false path 或 multicycle。
5. 运行 **Start Compilation**，确认 Fitter 真正完成。只完成 Analysis & Synthesis 不足以验证。
6. 查看 Fitter RAM Summary / Resource Usage，确认 payload 使用 M20K 或目标器件对应的硬 RAM，容量与完整四 lane 相符，没有回落为大规模 FF/LUT。
7. 查看所有适用 operating condition 的 Setup、Hold、Recovery、Removal、minimum pulse width 和 Clock Fmax Summary；重点看 Worst-case Timing Paths。Recovery/Removal 对纯同步复位结构可能无适用路径，这不应被误判为漏测。
8. 检查 Unconstrained Paths 与 Check Timing，没有意外的无 clock、缺输入/输出 delay 或其他约束问题。报告 Fmax 不能替代上述检查。

若通过 GUI 重新编译，可单独生成本模块的详细报告：

```bash
quartus_sta -t m4_rx_packet_buffer/tools/report_timing.tcl \
  "$PWD/m4_rx_packet_buffer/build/quartus-project/m4_400mhz"
```

### 什么情况下才可以说“通过 400 MHz”

必须同时满足：

- 实际目标 device/速度等级正确，Fitter 成功，没有引脚/资源超限；75 bit 是 RTL 端口总位数，不包含封装电源/JTAG 等固定引脚，也不是所有器件均可放置的保证。
- payload 映射到硬 RAM，完整四 lane 数据路径和存储没有被意外优化掉。
- post-fit 时钟确实为 2.500 ns，所有适用 corner 的 setup/hold 及其他相关检查通过，没有意外 unconstrained path。
- 接受并记录所使用的 I/O budget、clock uncertainty 和运行条件。若只通过了内部寄存器路径，而外部 I/O 不满足，不能称该顶层整体通过。

若失败，保留 `output_files/` 和 `timing_reports/`，根据最差 startpoint/endpoint、逻辑级数和 routing delay 再优化，不要通过把时钟改慢、隐藏路径或随意加 multicycle 来制造“通过”。

## 4. 板级与测试端口边界

这是独立时序基准，不是板卡 shell。未虚构 pin location、I/O standard、电压或 PLL。Fitter 可进行自动引脚放置；要实际下载到板卡，必须按板卡约束补全合法管脚、电压、时钟和 reset 连接。

**SDC 的 400 MHz 声明不会把板上的 50/100 MHz oscillator 自动变成 400 MHz。** 板级通常需要合适的 PLL/时钟网络。这里 `CLK` 直接代表核心时钟，所有 command/response 信号及 `RST_N` 均假定与其同步；异步按钮/外部低速控制器不能不经同步或 CDC 直接连接。默认导出不定义 `BSV_ASYNC_RESET`。

测试接口是可反压的 32-bit 同步命令流，不是 AXI-Lite、Avalon-MM、UART 或 JTAG。可以在真实板级 shell 中接调试桥或逻辑分析仪。窄接口有意不提供线速外部注入；核心吞吐由宽接口回归与时序报告验证，不以此串行诊断协议衡量。

### 端口握手

- 输入：`command_enq_value[31:0]`、`EN_command_enq`；仅在 `RDY_command_enq=1` 时于 CLK 上升沿提交。`command_notFull` 提供队列空间状态。
- 输出：`response_first[31:0]`；仅在 `response_notEmpty` / `RDY_response_first` 有效时读取，`EN_response_deq && RDY_response_deq` 于上升沿取走该 word。
- 不需要测试接口时，在生产系统中直接实例化 `mkRxPacketBuffer` 的宽 FIFO 接口，不把窄封装串到正式线速路径上。

### 命令编码

每条命令先发送一个 32-bit header：`[7:0]=opcode`，`[9:8]=lane`，其余位发送 0。后续参数长度由 opcode 固定。宽数值按 **最低 32 bit word 在先** 传输。

每条命令都返回响应 header：`[7:0]=opcode`、`[9:8]=lane`、`[15:10]=响应数据 word 数`、`[31:16]=status`，随后是指定数目的数据 word。`status=0` 正常；未知 opcode 返回 `status=1`、零数据 word，不产生 M4 内部错误。

| opcode | 操作 | 请求参数 word 数 | 响应数据 word 数 |
|---|---|---:|---:|
| 0 | STATUS | 0 | 1 |
| 1 | PUT_BEAT | 10：data 的 8 word、BE、flags | 0 |
| 2 | GET_FRAME | 0 | 26，包含完整 803-bit `RxBufferedFrame` |
| 3 | PUT_READ | 1，低 22 bit 为 packed `RxPayloadReadRequest` | 0 |
| 4 | GET_READ | 0 | 17，包含完整 535-bit `RxPayloadReadResponse` |
| 5 | RELEASE | 1，低 14 bit 为 packed tag | 0 |
| 6 | GET_ERROR | 0 | 2，包含完整 53-bit `RxError` |

- PUT_BEAT 的 flags：bit0=SOF，bit1=EOF，其他位为 0。data 的字节顺序与现有 RX wire BFM 一致，BE 可任意设置以测试坏帧。
- packed tag：`{lane[1:0], slot[3:0], generation[7:0]}`；PUT_READ 为 `{tag[13:0], wordIndex[7:0]}`。
- GET_FRAME 的 packed 数据为 `{tag, header0, header1, header2, bytes[12:0], beats[7:0]}`。
- GET_READ 的 packed 数据为 `{tag, wordIndex, low[255:0], high[255:0], valid}`。valid 是 tag/索引校验结果，不是流握手信号。
- GET_ERROR 的 packed 数据为 `{qpn[23:0], psn[23:0], code[4:0]}`。上述宽结构顶部填零到整数个 32-bit word。
- STATUS：bit0=wire notFull，bit1=frame notEmpty，bit2=readRequest notFull，bit3=readResponse notEmpty，bit4=release notFull，bit5=error notEmpty。
- ACK 表示命令已进入对应 M4 输入队列，不保证 frame 已组完、payload read 已校验或 release 已执行。若 read 和 release 并发，read 只入队但尚未校验时，可能按释放后的状态返回 invalid。
- GET_* 在对应输出为空时等待；一个等待命令会阻塞窄接口后续命令，故主机宜先用 STATUS 查询，并持续排空响应和错误。参数不足也会等待，不支持命令中断；需要时用同步 reset 恢复。
- release 遇到尚未捕获的读和响应队列反压时会等待；调用方应先完成并排空读取，再正常 release。这样既保持数据安全，也避免因消费者不排空输出而死锁。

示例事务与解包参考 `cocotb/tests/m4/test_quartus.py`，功能宽接口参考 `tb/TestRxPacketBuffer.bsv`。
