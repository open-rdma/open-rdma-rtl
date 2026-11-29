# M8：Ordered Queue 的 400 MHz 验证入口

## 范围与结论边界

本模块负责 DMA watermark、每 QP 的 ordered flag FIFO、flag DMA request/response、ordered credit、CQE 和错误上报。公开 `RxOrderedQueueManagerIfc` 不变；RX/E2E 继续使用原接口。`mkTestRxOrderedQueue` 是宽接口仿真 TB，**不要把它作为 Quartus 顶层**。

低引脚生产测试顶层为 **`mkRxOrderedQueueSynth`**。它把所有宽接口转换为 32-bit 多拍命令/响应，总计 **71 个端口位**，不是只保留几个常量输入的空壳。

400 MHz 对应 2.500 ns。以下优化消除了已识别的长组合结构，但 **BSV 编译、RTL lint 和 cocotb 都不能证明 400 MHz 时序通过**。必须在实际 FPGA 型号、speed grade、Quartus 版本、约束和布局布线条件下检查 post-fit TimeQuest；本模块没有预选器件，也没有提供已通过某器件 400 MHz 的结论。

## 时序结构调整

原入口同拍完成 4 QP 匹配、PSN 顺序检查、65/66-bit 地址减加比较和错误归约；原 request deq 还串接动态 QP grant mux、64-bit 递增和写回。

现入口按以下六步提交，前五步间各有深度 2 的普通 FIFO：

| 步骤 | 运算 |
|---|---|
| decode | 唯一 QPN 匹配，寄存静态 QP 配置 |
| offset low | VA offset 的低 32-bit 减法与借位 |
| offset high | 高 32-bit 减法、权限/key/对齐检查 |
| address low | PA 与 exclusive end 的低 32-bit 加法 |
| address high | 高 32-bit 加法，保留 65-bit 进位 |
| commit | 分段范围比较、最新 lastBarrier、QP 容量检查、分配 orderedSeq |

这些 FIFO 不 bypass，不形成跨级组合 ready 链。无停顿时，从入口 FIFO 队首到 QP admission 需要六次规则触发；流水增加 **10 条入口暂存容量**，不是给每 QP 增加 10 个 credit。稳态各级可以重叠运行，实际并发以 BSC schedule 为准。

其他调整：

- grant 在静态 QP bank 的选择阶段预计算并寄存，request deq 只提交结果；通过 RWire 向静态 bank 写回，不在握手路径中动态选择并加一。
- 64-bit 单调计数器用 16-bit 分段递增与并行 carry 条件，不缩短编号位宽。
- 配置/部分 datapath 使用无复位寄存器，由已复位的有效位保护，减小 reset 扇出；未配置的 QP 不会参与匹配。
- 正常 retire 的含 CQE/不含 CQE 路径、错误 retire、成功/失败 flag response 分开，避免正常响应依赖共享错误上报路径。不带 CQE 的 retire 在 CQE 队列满时仍能前进。

保持的语义：4 QP × 每 QP 4 entry；selected 在公开 request deq 前仍占该 QP 容量；全局单笔 flag outstanding；只有 request 被消费才增加 grant/产生 credit；lastBarrier 在最终 admission 检查并更新；CQE 在 messageComplete retire 时产生，不等待 flag response。错误后 fail-stop，恢复需复位并重新配置。

## 生成 Verilog

从 `OpenRDMA-flow/` 执行：

```bash
PY=/home/mmhh/miniconda3/envs/cocotb2/bin/python
make -C m8_rx_ordered_queue quartus-rtl PYTHON="$PY"
make -C m8_rx_ordered_queue check-quartus-rtl PYTHON="$PY"
```

输出：

```text
m8_rx_ordered_queue/build/production/
    mkRxOrderedQueueSynth.v       # BSC 原始生成结果及调度报告
m8_rx_ordered_queue/build/quartus-rtl/
    rx_ordered_queue.qip          # Quartus 导入此文件
    rx_ordered_queue.f            # Icarus/Verilator filelist
    rtl/                         # 顶层及全部实际引用的 BSC primitives
```

不要只复制顶层一个 `.v`；FIFO 等 primitive 也必须导入。整个 `quartus-rtl/` 可复制到另一台电脑，QIP 的 RTL 路径相对此 QIP，无需另一台电脑安装 BSC。`quartus-rtl` 会替换本工具先前生成的导出包；不要把手写文件存进去。

## Quartus：先评估核心，再验证真实引脚

### 1. 核心评估：virtual pin 模式

填入自己的 family 和 **包含 speed grade 的完整 DEVICE**，不要把下面的占位符直接当型号：

```bash
make -C m8_rx_ordered_queue quartus-project PYTHON="$PY" \
  QUARTUS_FAMILY="你的 FPGA family" QUARTUS_DEVICE="完整器件型号" \
  QUARTUS_MODE=virtual
```

生成工程在 `build/quartus-virtual/m8.qpf`。数据测试口设置为 virtual pin，只剩 CLK/RST_N 是物理端口；这用于消除大接口分配引脚对核心评估的干扰，**不切断核心时序路径**。即使不使用 virtual pin，窄封装也只有 71 个端口位。

完整编译和附加报告：

```bash
make -C m8_rx_ordered_queue quartus-fit PYTHON="$PY" \
  QUARTUS_FAMILY="你的 FPGA family" QUARTUS_DEVICE="完整器件型号" \
  QUARTUS_MODE=virtual
make -C m8_rx_ordered_queue quartus-sta QUARTUS_MODE=virtual
```

`quartus-fit` 使用 Quartus 的 full compile（包括综合、Fitter、STA），适配本机 Pro 25.1，不调用已移除的 `quartus_map`。不是仅 Analysis & Synthesis。

virtual 模式的 SDC 只创建 2.5 ns 核心时钟并推导 uncertainty，没有虚构外部 I/O 延迟。测试 I/O/RST_N 的未约束或 recovery/removal 提示必须明确保留；**virtual 模式的结果只能支持核心寄存器间时序评估，不是板级时序闭合或可直接烧板的证明**。

### 2. 真正引脚验证：physical 模式

提供板卡实际的 pin、bank voltage、I/O standard 和时序契约：

```bash
make -C m8_rx_ordered_queue quartus-fit PYTHON="$PY" \
  QUARTUS_FAMILY="你的 FPGA family" QUARTUS_DEVICE="完整器件型号" \
  QUARTUS_MODE=physical \
  BOARD_QSF=/绝对路径/board-pins.qsf \
  BOARD_SDC=/绝对路径/board-io.sdc
make -C m8_rx_ordered_queue quartus-sta QUARTUS_MODE=physical
```

- BOARD_QSF 只应加入实际 pin/I/O 配置，不要覆盖顶层、器件或删除核心约束。
- BOARD_SDC 按外部器件/控制器的真实 launch/capture、走线、setup/hold 写 `set_input_delay -max/-min` 与 `set_output_delay -max/-min`，不要为了让报告变绿随意填 0。
- 不要对核心路径加 false_path/multicycle 来伪造 400 MHz 通过。
- RST_N 低有效。释放必须满足复位恢复/移除时序；板级通常需要在父工程同步释放。本封装没有跨时钟同步器、PLL 或异步串口。
- 命令口与核心同一 CLK；仿真把它当同步 tester 使用。实际板卡若来自 JTAG/UART/慢速总线，应在父工程用正确 CDC/桥接，不得直接异步驱动。
- 71 个端口位不等于任意器件/板卡都能分配成功；仍取决于封装可用 pin、bank、电压和保留资源。

### 3. GUI 导入已有工程

1. 创建工程并选择准确器件；把 `build/quartus-rtl/rx_ordered_queue.qip` 加入工程。
2. Top-level entity 设为 `mkRxOrderedQueueSynth`，不是 `mkTestRxOrderedQueue`。
3. 加入 `quartus/m8_400mhz.sdc`。自行加入与上述 virtual/physical 模式一致的 pin/板级约束。
4. 执行 **Start Compilation**，随后打开 Timing Analyzer。不要只运行 Analysis & Synthesis。
5. 重新导出 RTL 后必须重新编译 Quartus 工程，不要查看旧 revision 的报告。

### 4. 判断能否跑到 400 MHz

主要报告：

- `build/quartus-<模式>/output_files/m8.fit.rpt`：引脚、资源、placement/Fitter 错误。
- `.../output_files/m8.sta.rpt`：标准 multi-corner STA 结果，是最终时序验收主要依据。
- `.../reports/clocks.rpt`：确认 `m8_clk` 周期确实为 **2.500 ns**。
- `.../reports/{setup,hold,recovery,removal}.rpt`：查看最差路径的源/终点、逻辑与布线延迟。
- `.../reports/unconstrained.rpt` 与 `check_timing`：发现漏掉的时钟/I/O/其他约束。
- `.../reports/core_slack.txt`：附加脚本当前 timing corner 的核心 setup/hold 摘要；**不替代所有 corner 的完整验收**。

核心评估至少要求所有适用 corner 的核心 register-to-register setup/hold 无负 slack，时钟正确且核心路径无漏约束。板级通过还要求合法 pin/bank、所有实际 I/O 已按真实契约约束、所有适用 corner 的 setup/hold/recovery/removal 等均满足。不能仅根据 Fmax Summary、某个 corner 或生成了 `.sof` 就宣布通过。

如果仍失败，保留具体器件、Quartus 版本、seed、SDC/QSF，以及最差 setup/hold 的 full path。根据实际失败的是地址级、队列 mux、控制扇出还是布线，再针对性调整；不要盲目改时钟频率或放宽约束。

## 低引脚端口与命令协议

| 端口 | 位宽 | 含义 |
|---|---:|---|
| CLK / RST_N | 1 / 1 | 核心时钟 / 低有效复位 |
| cmd_data / cmd_valid / cmd_ready | 32 / 1 / 1 | 输入字的 ready/valid 握手 |
| rsp_data / rsp_valid / rsp_ready | 32 / 1 / 1 | 输出字的 ready/valid 握手 |
| faulted | 1 | 核心 fail-stop 状态 |

只在上升沿且 valid && ready 时传输。命令 header：`{0x4D, opcode[7:0], payload_words[7:0], 0x00}`；之后发送 payload，**高字先发**。payload 为原 BSV `pack` 的完整位串，放在传输字的低有效位，首字高位零填充。非零 padding 被拒绝。

| opcode | 命令 | 输入字数 | 成功返回字数 |
|---|---|---:|---:|
| 00 | STATUS | 0 | 1 |
| 01 | 配置 epoch（16-bit） | 1 | 0 |
| 02 | START（必须先配置 epoch） | 0 | 0 |
| 10..13 | 配置 QP bank 0..3（277-bit） | 9 | 0 |
| 20 | 注入 RxDmaRetire（190-bit） | 6 | 0 |
| 21 | 注入 RxOrderedFlagIngress（176-bit） | 6 | 0 |
| 22 | 注入 RxFlagDmaResponse（81-bit） | 3 | 0 |
| 30 | GET flag request（224-bit） | 0 | 7 |
| 31 | GET credit（88-bit） | 0 | 3 |
| 32 | GET completion（74-bit） | 0 | 3 |
| 33 | GET error（53-bit） | 0 | 2 |
| 40..43 | GET DMA ACK PSN，bank 0..3（24-bit） | 0 | 1 |

响应 header：`{0x52, 原opcode, 返回payload字数, status}`；响应 payload 同样高字先发。status：0 成功，1 输出为空，2 坏 header/长度/padding，3 当前状态不允许/输入背压（稍后可重试）。非法 header 立即回复，不再接收它声称的 payload；主机必须读完错误响应再重发。

一次只处理一条命令；响应未排空期间 cmd_ready=0。rsp_ready=0 时 rsp_data/rsp_valid 保持稳定。GET 非阻塞，只有数据存在才消费；**GET request 在执行拍消费核心 request 并产生 credit**，不等待主机收完七字响应。之后可人为注入正确/错误 response；封装不会自动生成成功 response 或自行 drain 其他输出。

STATUS bit：0 fault，1 started，2 epochSet，6:3 configured mask，7 retire notFull，8 flag notFull，9 response notFull，10 request notEmpty，11 credit notEmpty，12 completion notEmpty，13 error notEmpty，其余 0。bit9 在尚未 START 时也可能为 1，因为它反映核心 response FIFO 空间；不代表封装此时接受 response。START 后 CFG/EPOCH/START 均拒绝，需 reset 才能重新初始化。

字段顺序以 `shared/bsv/rx/RxTypes.bsv` 为权威；Python 测试复用 `openrdma_flow_tb.rx.model.types` 的 pack/unpack，不另建类型镜像。命令成功响应只表示输入已接纳，不能当作远端操作或 DMA 已完成。

## 功能验证

```bash
make -C m8_rx_ordered_queue test PYTHON="$PY"
make -C m8_rx_ordered_queue test-long PYTHON="$PY"
make -C m8_rx_ordered_queue test-synth PYTHON="$PY"
# 四态仿真对未复位 datapath 的 valid 屏蔽尤其有用：
make -C m8_rx_ordered_queue test SIM=icarus PYTHON="$PY"
make -C m8_rx_ordered_queue test-synth SIM=icarus PYTHON="$PY"
```

long 仍是同组功能用例，并非独立长压测。M8 的 test/test-synth 会额外检查 JUnit XML，失败/跳过/空结果均返回非零，防止 runner 的退出码掩盖失败。

RX/E2E 集成使用共享 build 目录，应和其他会话协调后串行运行，不要在同一 target 上并发 clean/build。集成结果包含工作区其他模块当时的版本，不能代替 M8 单模块验证。
