# M5：RX parser 的 400 MHz 验证

## 范围与结论边界

生产入口为 `src/RxPacketParser.bsv` 的 `mkRxPacketParser`，保持四 lane 的原接口与 legacy wire 行为。新增的 `synth/RxPacketParserTimingTop.bsv` 只负责独立综合和测试，**不要用窄测试接口替换生产 RX 数据通路**。

实验性 `WIRE_MRC_IPV4_ECMP_NO_ICRC` 的 M5 数据平面解析已加入同一生产入口：支持 `0xC6..0xCA` 数据 opcode、EV entropy source port、动态非零 outer destination、74 字节本地 MRC header、RETH `ADDR/RKEY/MSGLEN`、BTH pad 剥离与零值校验、METH reserved 校验和 ECN observation。M5 的 MRC 物理帧上限为 **4173 byte（74 + 4096 + 最多 3 BTH pad）**；实际 TX 的 4096-byte PMTU payload 已四字节对齐，oracle 帧为 **4170 byte / pad=0**。M5 保留严格 pad 数量公式，因此合成的 4173-byte/pad=3 + 4096-byte payload 必须作为 BAD_HEADER 拒绝，不能因 M4 物理容量足够而放行。M5 单独保留 legacy **4138-byte 逻辑帧上限**，并继续限制 legacy 首个 Write payload 为 4068 byte。该本地 profile 对所有 MRC opcode 都保留 BTH+METH+RETH，不是标准 54 字节 continuation framing；RX 接受任意非零目的 IP，不做 64 个别名的 allowlist。M5 解析通过不等于 M4-M8 集成、CQE、标准 MRC 互操作或板级验证已经通过。

原始宽接口仅数据就有 4481 位，直接设置为 FPGA 顶层会把模块间连接当作外部引脚。本测试顶层生成 **81 位顶层端口**（44 输入、37 输出，含 CLK/RST_N；常量端口可能在后续优化中减少），而不是把完整 header/descriptor 展平到封装引脚。

400 MHz 对应 **2.500 ns**。仿真、BSC 编译、Analysis & Synthesis 成功、引脚数下降，都不等于时序合格。必须检查指定器件/速度等级上 post-fit 的全部相关 corner、setup/hold、适用的 recovery/removal、minimum pulse width 和未约束路径。

本机历史 legacy parser 快照的 **IP 级 400 MHz post-fit 已通过**：示例器件 `AGIB027R31B1E2VR0`，5 个 corner 最差 setup +0.293 ns、hold 0.000 ns。仅适用于同片共用时钟树的虚拟引脚环境，详见[本机验证记录](#本机验证记录)，不是板级 GPIO 签核。新增 MRC 解析与最大帧改动后尚未重新签核，不得把该历史结果用于当前 RTL。

## 时序改动

原 parser 在 `inQ → resultQ` 的一个阶段完成 header 提取、checksum、长度检查及分类。共享 `ipv4Checksum` 已经是平衡加法树，但全部求和和两次 end-around fold 仍处于同一拍。

M5 现在有以下真实 FIFO/寄存器边界，未修改共享 TX checksum 函数：

1. `extractHeader`：固定偏移提取、网络配置/固定字段校验、五个 17-bit checksum pair sum。
2. `checkLengths`：长度/补零/Write/ACK 校验与两个 18-bit 分组和。
3. `sumChecksum`：20-bit 总和。
4. `foldChecksum`：第一次 end-around fold。
5. `classify`：第二次 fold、checksum 判定、输出种类选择；之后沿用原有分类输出队列。

深度 4/8 的结果和事件浅队列使用两项寄存器 FIFO 级联，保持总容量、顺序与 backpressure，增加内部搬运延迟，避免自动推断小 RAM 后形成跨仲裁/队列控制长路径。

配置只在第一级读取，后续携带判定结果，避免同包混用新旧配置。配置不是在 `frameIn.enq` 时快照：仍在解码首级处理时生效，同拍 `configure` 读取旧 Reg 值。真实 RX 应继续遵循停流后配置的约定。

窄测试封装另增加命令预解码寄存级：把 32-bit 输出 channel 合法性/编号检查与命令执行、响应多路选择隔离；不改变命令顺序和返回协议。

增加了解析延迟和中间寄存器，但四个 lane 独立推进；在输出可消费时，目标为每 lane 每周期一帧（II=1）。DATA 不生成 release；ACK/error 产生 release；CE 与对应数据/反馈保持原子路由。保留 backpressure，不丢弃拥塞输出。

不新增 IPv4 options/VLAN/IPv6/ICRC 能力。实验 MRC wire 的 M5 解析能力仅限上文列出的本地 profile，不表示标准 MRC 互操作。M5 只消费 M4 提供的前 96 字节 header 快照，不读取或保存 payload RAM。BTH pad 字节只有落在该快照内时才由 M5 校验零值；超出快照的长帧 pad 内容必须由下游 payload 路径校验，M5 只校验 pad 数量与帧长度一致性，不能把 header 快照之外的存储当作可见 pad。本模块测试本身不是 M4/M5/M7 集成或板级网络收发测试。

## 构建与功能回归

从 `OpenRDMA-flow/` 执行，所有 M5 独立产物位于本模块 `build/`：

```bash
PY=/home/mmhh/miniconda3/envs/cocotb2/bin/python
make -C m5_rx_packet_parser test PYTHON="$PY"
make -C m5_rx_packet_parser test-timing PYTHON="$PY"
# 可选：第二种 simulator
make -C m5_rx_packet_parser test SIM=icarus PYTHON="$PY"
make -C m5_rx_packet_parser test-timing SIM=icarus PYTHON="$PY"
```

`test` 使用原宽接口，覆盖 checksum 差分、长度/补零边界、配置切换、四 lane 连续吞吐、各类输出停顿及释放语义。新增 MRC 最大 PMTU 用例使用真实 Python TX oracle，覆盖 4170-byte 实际帧接受、4173-byte 合成 pad=3 拒绝、4174-byte 拒绝及 73-byte malformed short MRC；legacy 4138/4139 边界另有独立回归。`test-timing` 检查窄命令、完整结果分片、错误命令、BUSY/EMPTY 和输入/输出反压恢复。两个目标都校验 cocotb XML，避免 simulator 退出码为 0 而实际 testcase 已失败。

本模块 long 目标复用同一测试集，不宣称额外 long 压力覆盖。RX/E2E 使用共享集成 build，多个会话执行时必须串行协调。

## 生成可移动 Verilog bundle

```bash
make -C m5_rx_packet_parser check-quartus-rtl PYTHON="$PY"
```

这会先做 preflight，再执行 BSC `-verilog -elab -remove-dollar`，通过现有 Bluetcl collector 收集实际层次依赖，并用 Icarus elaboration / Verilator lint 检查 bundle。

生成位置：

```text
m5_rx_packet_parser/build/timing/
├── verilog/                     # BSC 生成的 .v/.ba/.sched 等
└── bundle/
    ├── rtl/                     # 顶层及实际需要的 BSC FIFO primitive
    ├── m5_timing.qip            # 路径相对于 QIP，可整体移动 bundle
    ├── m5_timing.f              # Icarus/Verilator 文件清单
    ├── m5_timing.sdc            # 板外同步 GPIO 接口假设
    ├── m5_ip_timing.sdc         # 同片、共用时钟树的 IP 接口假设
    ├── project.tcl
    └── report.tcl
```

**Quartus 顶层：`mkRxPacketParserTimingTop`。** 不要选宽接口 `mkTestRxPacketParser`，也不要只加入顶层 `.v` 而漏掉 FIFO primitive。BSC 的标准 FIFO primitive 可能产生初始化位宽、case incomplete 等 lint 警告，不要通过编辑第三方 primitive 消除它们。

## Quartus CLI

本模块默认器件为 Agilex 7 `AGIB027R29A1E2VC`；其他器件必须指定实际完整料号，包括速度等级。下文历史记录中的 `AGIB027R31B1E2VR0` 结果不能代替目标器件验证：

```bash
make -C m5_rx_packet_parser quartus-project PYTHON="$PY" \
  QUARTUS_FAMILY="Agilex 7" QUARTUS_DEVICE=AGIB027R29A1E2VC \
  TIMING_BUILD=build/agib027r29a1e2vc-400mhz QUARTUS_IO_MODE=virtual

# 完整编译：Synthesis + Fitter + Timing Analyzer，并逐 corner 输出详细路径
make -C m5_rx_packet_parser quartus-fit PYTHON="$PY" \
  QUARTUS_FAMILY="Agilex 7" QUARTUS_DEVICE=AGIB027R29A1E2VC \
  TIMING_BUILD=build/agib027r29a1e2vc-400mhz QUARTUS_IO_MODE=virtual
```

上述目标器件工程位于 `build/agib027r29a1e2vc-400mhz/quartus-virtual/m5_timing.qpf`；不指定 `TIMING_BUILD` 时仍位于 `build/timing/`。两种模式必须分别解释结果：

| 模式 | 用途 | 引脚与签核边界 |
|---|---|---|
| `QUARTUS_IO_MODE=virtual`（默认） | 独立 IP 的布局布线/时序实验 | 非时钟端口为 `VIRTUAL_PIN`；用 `m5_ip_timing.sdc` 建模共用时钟树的相邻模块，不承诺真实 GPIO 在 400 MHz 工作 |
| `QUARTUS_IO_MODE=physical` | 含真实 GPIO pad 的实验 | 顶层共 81 位；自动 pin placement、1.2 V I/O，需结合真实板卡 pinout/时钟/接口约束重新签核 |

物理模式命令只需将上述参数改为 `QUARTUS_IO_MODE=physical`，对应工程在 `build/timing/quartus-physical/`。模式不改变 RTL；分别采用对应的 pin assignment 和边界时钟模型，不添加 false path/multicycle，也不丢弃任何输出。

`quartus-project` 会重建生成工程设置，不要在此保存唯一的板卡 pinout。真实板卡必须配置正确的 I/O bank 电压、pinout、clock pin、时钟源及器件要求的 Reset Release/电源管理 IP，**不要直接下载这些通用工程到板卡**。虚拟引脚模式也不是板卡 bitstream。

两份 SDC 都采用单同步时钟和相同接口 delay 预算：输入 max/min 0.250/0.000 ns，输出 max/min 0.250/0.000 ns，并推导 clock uncertainty。

- `m5_timing.sdc`：相对外部 CLK 引脚建模 GPIO；时钟进入 FPGA 的插入延迟参与真实接口分析，不能据此承诺 400 MHz GPIO。
- `m5_ip_timing.sdc`：用于同片、共用时钟树的 IP 边界；通过 TimeQuest 原生 `-reference_pin` 将输入/输出 delay 参考到被保留的 `submitted[0]|clk`，自动按各 corner 计算插入延迟，不手填补偿值，不修改 2.500 ns 周期。依据为 Quartus Pro 25.1 `set_input_delay -long_help` / `set_output_delay -long_help` 的 reference pin 语义。这个环境假设必须在真实上层 integration 中重新验证；它不是板外 GPIO 时序。数据、握手和默认同步复位都参与分析，没有全模块 false path 或 multicycle。它不是板卡走线/外设时序规范。若修改为异步 reset 或更改 BSC reset 宏，必须重新处理复位同步释放与 recovery/removal，不能沿用未核实的例外约束。

### Quartus GUI 导入

1. 使用与目标器件匹配的 Quartus 版本/device package，新建工程并选择完整器件型号；或者打开生成的 `quartus-virtual/m5_timing.qpf`（IP 实验）。
2. 添加 `bundle/m5_timing.qip`，将 top-level entity 设置为 `mkRxPacketParserTimingTop`。无需手动重复添加 QIP 已列出的 `.v`。
3. IP 实验添加 `bundle/m5_ip_timing.sdc`（它会加载同目录的基础 SDC），物理模式添加 `bundle/m5_timing.sdc`；不要同时手动添加两份；在 TimeQuest `Report Clocks` 确认周期为 **2.500 ns**，没有覆盖成其他周期。
4. IP 实验需沿用 `project.tcl` 中的非时钟 `VIRTUAL_PIN` 设置；仅添加 QIP 不会自动设置虚拟引脚。物理模式可自动分配实验引脚，但实际板卡必须导入真实 pinout、I/O standard 和板级 I/O delay。
5. 运行完整编译，不止 Analysis & Synthesis。打开 Timing Analyzer 检查最差路径是否位于 parser、wrapper、reset、ready 或物理 I/O。
6. 检查所有相关 PVT corner：setup/hold slack 非负；适用时 recovery/removal、minimum pulse width 无违例；`Check Timing` 和 `Report Unconstrained Paths` 没有遗漏的寄存器或数据 I/O。
7. 如果失败，保存 from/to 寄存器、组合/布线 delay、slack、corner 和完整器件型号。只看 Fmax 汇总不能代替 I/O 与 hold 检查。

若从空白 GUI 工程开始，可在 Quartus Tcl Console 中设置 IP 实验的虚拟引脚；CLK 不设为虚拟引脚：

```tcl
set_instance_assignment -name PRESERVE_REGISTER ON -to {submitted[0]}
foreach port {RST_N command_* EN_command RDY_command response_* RDY_response_* EN_response_deq} {
    set_instance_assignment -name VIRTUAL_PIN ON -to $port
}
export_assignments
```

同一个 M5 工作区的导出/窄口仿真/不同模式 fit 不要并行启动：它们默认共享 `build/timing/verilog` 和 `bundle`。需隔离综合实验时可指定不同 `TIMING_BUILD`；`test-timing` 固定使用默认仿真目录。

### 报告位置

- 默认 Quartus 汇总：`build/timing/quartus-<mode>/output_files/m5_timing.{fit,sta}.rpt` 与相应 summary。
- 逐 corner 报告：`build/timing/quartus-<mode>/reports/`。
- `slack_summary.tsv`：setup/hold/适用 recovery/removal 与 pulse width 的最差 slack。
- `corner*_setup.rpt`、`corner*_hold.rpt`：未过滤的完整路径集合，作为签核依据。
- `corner*_internal_setup.rpt`、`corner*_parser_setup.rpt`：寄存器间和 parser 内部诊断，仅用于定位，不替代完整路径签核。
- `corner*_fmax.rpt`、`corner*_pulse_width.rpt`：时钟 Fmax 汇总（可能包含同钟 I/O）、minimum pulse width。
- `clocks.rpt`、`applied_constraints.rpt`：实际时钟与生效 SDC，便于复查 reference pin 和接口假设。
- `corner*_unconstrained.rpt`、`corner*_check_timing.rpt`：约束完整性。

`quartus-fit` 会因工具错误、负 setup/hold/recovery/removal/pulse-width slack 或约束遗漏返回失败；报告格式不识别也会失败，不会静默放行。物理 I/O 路径不满足 400 MHz 时，不能把它们全部设为 false path 后宣布板级通过。即使 parser 内部 Fmax 达标，也不能据此承诺 32-bit GPIO 可在真实板卡以该速率可靠通信。M5 的 4173-byte MRC 常量选择改动后未重新跑 Quartus/STA；历史 400 MHz 记录不自动覆盖此改动。

## 窄口测试协议

端口为 `CLK`、低有效 `RST_N`、`command_op[7:0]`、`command_data[31:0]`、`EN_command/RDY_command` 和标准 BSV `response` PipeOut。命令只在 `EN_command && RDY_command` 的有效时钟沿被接收。每个命令按顺序返回一个 32-bit response；仅在 `response_notEmpty`/相应 RDY 有效时读取 `response_first`，用 `EN_response_deq` 消费。保持输出不消费会反压命令，不会丢弃响应。

| op 高 4 位 | 功能 | data / 返回值 |
|---|---|---|
| `0x0` | STATUS | 返回 `0x4d35` 标识（31:16）、11-bit 输出 ready mask（15:5）、剩余结果 word 数（4:2）、配置装满（1）、frame 装满（0） |
| `0x1` | BEGIN_CONFIG | 清空配置 staging 和计数，返回 0 |
| `0x2` | CONFIG_WORD | 装载一个配置 word，最多 5 个，返回 0 |
| `0x3` | COMMIT_CONFIG | 仅完整 5 word 时更新真实 parser 配置，返回 0 |
| `0x4` | BEGIN_FRAME | 清空 frame staging 和计数，返回 0 |
| `0x5` | FRAME_WORD | 装载一个 frame word，最多 26 个，返回 0 |
| `0x6` | SUBMIT_FRAME | `op[1:0]` 选择 lane；检查 frame tag.lane 一致，成功入队返回 0 |
| `0x7` | SELECT_OUTPUT | data=0..10，快照一个输出；返回 `0x80000000 \| (payload_bit_width << 8) \| word_count` |
| `0x8` | READ_RESULT | 每次读回最低 32 位并右移；SELECT 后必须读完才能再 SELECT |
| `0x9` | COUNTER | data=0 返回成功提交数，其他值返回已取出输出记录数（32-bit 回绕） |

word 装载与结果读回均为 **LSB word first**。配置使用 `RxNetworkConfig.pack()` 的 160-bit 布局；frame 使用 `RxBufferedFrame.pack()` 的 803-bit 布局，补高位零至 832-bit 后发送 26 word，最高 29-bit 必须为零。前 96 字节 header 的字节序与共享 model 一致，不是把 raw frame 直接切 26 word。建议复用共享 Python 类型和 `buffered_frame`；示例实现在 `cocotb/tests/m5/test_timing_top.py`。

输出 channel：0..3 为各 lane packet（217-bit/7 word），4..7 为各 lane release（14-bit/1 word），8 为 GLOBAL feedback（80-bit/3 word），9 为 ECN（52-bit/2 word，自带 lane），10 为 GLOBAL error（53-bit/2 word）。feedback/error 原接口不含源 lane，封装不伪造这一字段。结果 padding 高位为零。

错误码：`0xe0000001` 非法命令/channel，`0xe0000002` 装载不完整/溢出/无结果，`0xe0000003` BUSY，`0xe0000004` 输出 EMPTY，`0xe0000005` tag/lane 不一致。SUBMIT 在对应输入满时返回 BUSY 并保留 staging；主机应先排空输出再重试，避免阻塞在提交命令而无法发出读输出命令。SELECT 在前一记录未读完时返回 BUSY，不覆盖快照。BEGIN 是显式丢弃当前装载草稿，不会撤销已提交帧。frame/result 宽数据寄存器不承诺复位值；完整装载计数和结果有效计数会屏蔽无效内容，避免为不可见数据引入高扇出复位/清零路径。

窄口装载限制了测试注入速率，不用于证明线速吞吐；持续吞吐由原宽口测试验证。必要时可用 SignalTap 观察内部流水 FIFO，但 SignalTap 本身会改变布局布线，应再次检查时序。

## 本机验证记录

### 最终 IP 级结果：400 MHz 通过

2026-11-29，Quartus Pro 25.1.0 Build 129 Patch 0.36，Agilex 7 `AGIB027R31B1E2VR0`，`m5_ip_timing.sdc`，周期 **2.500 ns**：

| PVT corner | setup 最差 slack / ns | hold 最差 slack / ns | pulse width 最差 slack / ns |
|---|---:|---:|---:|
| Slow vid2 100C | +0.293 | 0.000 | +0.838 |
| Slow vid2b 100C | +0.306 | +0.002 | +0.798 |
| Fast vid2a 0C | +0.748 | +0.013 | +0.944 |
| Fast vid2a 100C | +0.624 | +0.004 | +0.903 |
| Fast vid2 100C | +0.613 | +0.001 | +0.903 |

- Fitter、未过滤完整路径的逐 corner 门禁均通过；setup/hold TNS 为 0，未约束路径和 Check Timing 项均为 0。
- Fmax 汇总 **453.1 MHz**；这是工具汇总，不是额外运行 453.1 MHz 的签核。
- 默认同步复位参与 setup/hold 分析；无 recovery/removal 路径，不是把这些路径设置为 false path。
- 资源：**16,653 ALM、31,553 register、0 RAM block、0 DSP、0 PLL**。浅队列改用寄存器后增加寄存器代价，消除了本轮小 RAM 推断。
- 81 位逻辑端口不变；virtual 模式只占 **1 个物理引脚（CLK）**，其余为虚拟引脚。physical 模式的窄顶层仍为 81 位总端口，不能与 1 个物理引脚混称。
- 实测工程/报告保存在 `build/timing-regfifo/quartus-virtual/`，Verilog bundle 为 `build/timing-regfifo/bundle/`；默认 `build/timing/bundle/` 已从最终源码重新生成；与实测 RTL 仅 BSC 生成时间注释不同，SDC/工程/报告脚本一致。
- 器件 timing model 为 **Preliminary**。以上只证明该版本/器件/约束下的 IP 环境，不替代最终器件、上层集成、板卡 pinout 和电气时序签核；通用工程仍有 Reset Release/电源管理与自动引脚类警告，不是可直接下载的板卡工程。

复现实测工程：

```bash
PY=/home/mmhh/miniconda3/envs/cocotb2/bin/python
make -C m5_rx_packet_parser quartus-fit PYTHON="$PY" \
  TIMING_BUILD=build/timing-regfifo QUARTUS_IO_MODE=virtual \
  QUARTUS_FAMILY="Agilex 7" QUARTUS_DEVICE=AGIB027R31B1E2VR0
```

### 功能回归与失败迭代边界

2026-11-29，本机 BSC 2025.01.1、Verilator 5.048、Icarus 12.0：

- preflight 通过。
- 生产宽接口 8 项回归在 Verilator/Icarus 均通过，包含 128 个 checksum 对照向量、四 lane 64 帧/路连续输入与 II=1 检查。
- 窄顶层 4 项回归在 Verilator/Icarus 均通过，包含所有输出完整读回、BUSY/EMPTY、响应反压与输入满后的排空/重试。
- BSC schedule 中五级解码规则没有 blocking rule；流水级可并行推进。
- 首轮物理 GPIO 实验（预解码改动前）：Quartus Pro 25.1、`AGIB027R31B1E2VR0`、2.500 ns，Fitter 成功，81/1096 引脚，14,689 ALM、27,731 register。setup 最差 **−7.169 ns**，Fmax 汇总 103.42 MHz，**未通过 400 MHz**。
- 首轮最差路径 `responses|data0_reg[7] → response_first[7]` 为寄存器到外部 GPIO、0 层逻辑，包含 −3.040 ns clock skew 和 6.349 ns data delay。内部寄存器最差另为 −1.604 ns（命令编号比较/响应选择），已据此增加预解码级；parser 内部诊断最差 −0.005 ns（ECN/feedback 仲裁及队列控制），同样不能算通过。
- 首轮失败报告保留在 `build/timing/quartus/`；它不是最新预解码 RTL 的签核结果。首轮 virtual 仍沿用板外 CLK 参考，Fitter 成功、1 个物理引脚、setup −2.094 ns，内部寄存器最差 −1.366 ns，也未通过。最终寄存器队列和同片 IP 约束版本已在独立的 `build/timing-regfifo/` 下通过，见上表；不同环境的失败/通过数据不能用于宣称纯 RTL Fmax 提升比例。
- 其他会话同时修改 M4/M6/M7/M8；按用户确认暂缓本会话的共享 RX/E2E 回归，未把独立 parser 测试冒充完整 RX 验证。其他会话曾报告集成通过，但在本轮队列改动之前，不覆盖最终版本。
- 旧 parser 的对比基线完成了 RTL 导出，但完整 Fitter 因并发内存压力已主动停止；没有可用于宣称优化前后 Fmax 提升比例的完整基线。
