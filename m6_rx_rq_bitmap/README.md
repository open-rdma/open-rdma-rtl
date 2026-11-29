# M6：400 MHz 时序优化与 Quartus 独立验证

## 范围与结论边界

本模块仍实现 4 lane、4 QP、16-bit receive window，生产接口 `RxRqBitmapManagerIfc` 不变；新增的 `mkRxRqQuartusTop` 只用于独立综合和窄口功能测试，不替代 M5→M6→M7 的生产连接。

**当前做的是面向 2.5 ns 目标的结构优化，不是已取得目标 FPGA 的 400 MHz 时序签核。** 尚未指定用户实际 DEVICE、速度等级和板级约束，不能给出该器件的 Fmax、post-fit Slack 或物理引脚通过结论。BSV 编译、Verilog 仿真和 Analysis & Synthesis 均不能替代 post-fit TimeQuest。

所有新增源码、测试、约束和导出工具都在本模块目录；公共类型、PSN helpers、Python model 和 runner 继续使用根级 `shared/`，没有另建公共源码副本。

## 为什么改

旧 `processCandidate` 在一个 rule 中汇合 QP lookup、packetCount 除法、messageOffset 乘法、65/66-bit 地址运算和 16 次展开的 ACK 条件推进。它们是 400 MHz 下的组合路径风险；没有原始 TimeQuest 路径时不能断言实际最差路径排名。

| 旧结构 | 现在的结构 |
|---|---|
| FIRST 内的 26-bit 变量组合除法 | 26 拍精确 restoring divider；每拍 14-bit 比较/减法，只有建立多包消息 context 的 FIRST 使用 |
| 宽 messageOffset 乘法 | 对合法 PMTU 精确计算 `i*MTU-12*i-16`，分拍 shift/add/sub；`i=0` 单独处理 |
| 多条串联 65/66-bit 地址加减 | 低 32-bit 和高字先并行计算，再用独立一拍传播 carry/borrow；范围比较与提交分离 |
| 16 次条件移位和 ACK 加一 | 四组 nibble 的连续 1 编码、平衡 popcount；独立一拍 normalize，并且只加一次 ACK |
| 同一个大 rule 依赖多个输出 FIFO | 按 disposition 分开 commit，只依赖实际输出；state/globalSeq/相关输出仍原子提交 |
| pending memory 组合读后继续判定/反馈 | 读出、判定、提交分拍，且占用同一个事务槽 |

PMTU code 0–4 全部保留。MTU 为 256/512/1024/2048/4096，但 FIRST payload 为 MTU−28、CONT 为 MTU−12；**CONT 容量不是 2 的幂，不能把包数除法近似改成移位。** 非法配置及零长度的旧分类优先级也不在本次顺手更改。

### 性能代价

这是用户选择的“时序优先”版本，**全局只允许一项状态事务在途，不是 II=1 pipeline，也不承诺 400G 吞吐**。无 pending/无反压时，从 ingress 取包到 admit commit 为 17 个处理时钟；多包 FIRST 额外 26 拍精确除法。原生接口功能仿真中，输入接受到 commit 测得：4-byte ONLY 为 **18 拍**、500-byte FIRST 为 **44 拍**。入口仲裁、FIFO 路由、pending 扫描和输出反压会额外增加延迟。测试 `test_cycle_budget_and_reset_during_first_division` 记录实际拍数；其功能仿真使用默认 2 ns 时钟，并非带物理延迟的时序验证。

pending age 仍按访问次数增加，不是 wall-clock timeout。扫描现在每项有三个阶段，不能把原来的超时数值当作固定纳秒数。入口合并仅在事务空闲时进行，保留已取出包留下的 ingress 槽供 pending requeue，避免满 ingress 与 pending 扫描互相等待。

`pendingPackets` 仍为 `RegFile` 异步读取加输出寄存器，**不声称已映射为同步 BRAM**；资源和 RAM 推导以 Quartus 报告为准。也保留原有 route FIFO 的 head-of-line blocking 边界。

## 1. 先跑功能验证

在 `OpenRDMA-flow/` 执行：

```bash
PY=/home/mmhh/miniconda3/envs/cocotb2/bin/python
make -C m6_rx_rq_bitmap test PYTHON="$PY"
make -C m6_rx_rq_bitmap test-long PYTHON="$PY"
make -C m6_rx_rq_bitmap test-quartus PYTHON="$PY"
# 可选：另一仿真器交叉检查
make -C m6_rx_rq_bitmap test-long SIM=icarus PYTHON="$PY"
make -C m6_rx_rq_bitmap test-quartus SIM=icarus PYTHON="$PY"
```

新增用例覆盖 PMTU 0–4 容量边界、最大 25-bit 消息的 18-bit packetCount、PSN wrap、16-bit bitmap 全 1、四 QP 交织、真正满 feedback FIFO 后的原子停顿/恢复、宽地址 carry/borrow 与 2^64 exclusive limit、unknown/nonunique QPN，以及除法进行中 reset。窄口还验证四 lane、所有输出类别、稳定快照、半帧命令 reset 和 BUSY 后排空恢复。

模块 Makefile 额外检查 cocotb XML：即使当前 runner 在 case 失败时返回零退出码，`test*` 仍会失败。没有新增 M6 `test-negative` target；错误输入场景在普通测试内。

## 2. 导出 Quartus Verilog 包

```bash
# 仍在 OpenRDMA-flow/
make -C m6_rx_rq_bitmap quartus-verilog \
  PYTHON=/home/mmhh/miniconda3/envs/cocotb2/bin/python
```

输出目录：`m6_rx_rq_bitmap/build/quartus/`

```text
build/quartus/
├── rtl/mkRxRqQuartusTop.v       # Quartus 必须选择的低引脚 top
├── rtl/*.v                     # 实际使用的 BSC primitive 完整闭包
├── m6.qip                      # Quartus 导入入口，使用相对路径
├── m6.f                        # RTL 文件清单
├── m6_400mhz.sdc
├── run_quartus.tcl
└── report_timing.tcl
```

导出器通过 BSC `-elab` 及 Bluetcl 读取真实层次，包含 `SizedFIFO`、`RegFile` 等依赖；**不要只复制顶层一个 .v，也不要选 `mkTestRxRqBitmap` 当物理综合 top**。整个 bundle 可复制到其它机器，无需保留本机 BSC 绝对路径。其它工具如支持 filelist，可在 bundle 根目录使用 `m6.f`。

正常生产接口的宽口 Verilog 仍可通过 `make -C m6_rx_rq_bitmap verilog PYTHON=...` 生成，顶层为 `mkTestRxRqBitmap`；这只用于原生接口仿真或内部连接，不是本次低引脚独立评估入口。

## 3. Quartus 完整 fit + STA

必须填入你实际使用的完整器件型号（包含 package/速度等级）及 FAMILY，脚本没有默认冒认某块板卡：

```bash
# 替换这两个值，FAMILY 示例名称为 Agilex 7，必须与你的器件相符。
DEVICE='你的完整FPGA型号'
FAMILY='你的器件系列'
make -C m6_rx_rq_bitmap quartus-fit \
  PYTHON=/home/mmhh/miniconda3/envs/cocotb2/bin/python \
  QUARTUS_DEVICE="$DEVICE" QUARTUS_FAMILY="$FAMILY"
```

或在导出的 bundle 内执行：

```bash
quartus_sh -t run_quartus.tcl "$DEVICE" "$FAMILY" virtual
```

会创建/更新该 bundle 内的 `m6_400mhz.qpf/.qsf` 并运行完整 `execute_flow -compile`，包括 Fitter 和 Timing Analyzer，而不只是 map。不要在这个自动生成的项目里保存无法重建的人工配置；板级工程建议另外创建。

### virtual 与 physical

- 默认 `virtual`：除 CLK 外，窄测试 I/O 设为 virtual pin，便于未知板级 pinout 时评估核心布局布线及寄存器时序。**这不证明板卡真实 pin assignment、I/O timing 或板级复位安全。** 它也不对核心数据路径加 false path。
- `QUARTUS_IO_MODE=physical` 或命令最后参数 `physical`：72 个 I/O bit 作为物理端口交给 Fitter。没有板级位置/I/O standard 配置时，自动分配只适合资源试验，不能直接下载到板上。
- 真实板卡：另建工程，添加 `m6.qip` 和 SDC，指定 `mkRxRqQuartusTop`、实际 DEVICE、clock pin、所有 pin location 及 I/O standard，并按板级预算修改 I/O delay，再 Start Compilation。Pin Planner 中应只看到窄口，不应再有几千个 QP/packet 字段 pin。

### SDC 的含义

- `create_clock ... -period 2.500` 指定 400 MHz。
- 显式设置输入/输出 delay：max 0.500 ns、min 0.000 ns，仅为独立评估预算，真实板级接口应重算，不能把其结果当作实板接口签核。
- 只对外部异步 `RST_N` 使用 false path；板上必须保证异步断言、同步释放。该例外意味着这里**不证明外部 reset recovery/removal**。
- 核心寄存器路径不设 false path 或 multicycle path；多周期算法通过 RTL 寄存器边界实现，每一级仍需在 2.5 ns 内通过。

### 验收看哪些报告

在 `build/quartus/output_files/`：

1. `m6_400mhz.fit.summary` / Fitter Resource Usage：Fitter 成功、I/O 数量合理、资源没有溢出。
2. `m6_400mhz.sta.rpt`：时钟确实为 2.500 ns；setup/hold 及相关 recovery/removal 均无未解释违例。
3. `m6_corner*_setup.rpt`、`*_hold.rpt`、`*_recovery.rpt`、`*_removal.rpt`：所有可用 operating corner 的最差 20 条路径。脚本发现负 slack 或 setup/hold 无路径会返回失败。
4. `m6_corner*_fmax.rpt`：Fmax 作为辅助信息；**不能只看某个 corner 的 Fmax ≥400 MHz 就宣布全部通过**。
5. `m6_unconstrained.rpt`、`m6_check_timing.rpt`：人工审阅，不应有未解释的核心时钟/数据路径缺失约束。常量端口、显式豁免的 reset 要与真实数据路径区分。
6. Technology Map / Resource Utilization：确认 QP state、pending storage、divider 和核心未被意外裁剪；窄口是外部可编程且所有输出可观察，不使用固定自激励替代真正 M6。

如果仍有负 Slack，保留相应 corner 的 Startpoint、Endpoint、完整 data/clock path、slack、device 和 Quartus 版本；应根据实际 register-to-register 路径继续分段，而非放宽核心约束。

## 4. 保留的窄测试端口

顶层共 **72 个 I/O bit**（含 CLK、RST_N 和握手），没有把完整 cfg/packet 结构体暴露成物理引脚。

| 端口 | 位宽 | 用法 |
|---|---:|---|
| CLK | 1 | 400 MHz 目标时钟 |
| RST_N | 1 | BSC 低有效异步复位；实板同步释放 |
| request_word | 32 | 请求 word |
| EN_request / RDY_request | 各 1 | 两者为 1 的上升沿接受 word |
| response | 32 | 返回状态或读取的数据 |
| EN_response / RDY_response | 各 1 | 两者为 1 的上升沿消费返回值；在该沿之前采样 response |
| faulted / RDY_faulted | 各 1 | 核心 fail-stop 状态；RDY_faulted 常为 1 |

这是同步测试协议，不是直接接异步 MCU/GPIO 的 CDC，也不是 AXI-Lite/Avalon-MM。SignalTap 可用于观察；驱动请求需接片上测试控制器、In-System Sources and Probes 的同步桥接器或同步外部接口，并遵守 BSV 握手。跨时钟域需要另外实现 CDC。

### 请求格式与返回

每个命令固定两个 32-bit word：

1. header：`[31:24]=opcode`、`[23:16]=index`、`[15:0]=0`。
2. data：完整 32-bit 参数（不使用时填 0）。

每对 word 返回一个响应。普通响应：`0=OK`、`1=BUSY`、`2=EMPTY`、`3=BAD_COMMAND/STATE`、`4=FAULT`。`ABI` 和 `READ_WORD` 返回数据本身，不按状态码解读。外部必须持续消费 response，不能无限灌入命令而不读取响应。

| opcode | 命令 | index / data |
|---:|---|---|
| 0x00 | ABI | 返回 `0x4D360001` |
| 0x01 | WRITE_WORD | index=0..9；data 写入输入 staging word |
| 0x02 | READ_WORD | index=0..9；返回当前 snapshot word |
| 0x10 | CONFIGURE | index=QP 0..3；使用 staging 低 277 bit，start 前可用 |
| 0x11 | START | start 后不能再次配置，需 reset |
| 0x20 | TRY_PACKET | index=lane 0..3；使用 staging 低 217 bit；未 start/输入满返回 BUSY，fault 返回 FAULT |
| 0x30 | GET_ADMITTED | index=lane；非空时快照低 291 bit，并原子 deq |
| 0x31 | GET_RELEASE | index=lane；快照低 14 bit，并原子 deq |
| 0x32 | GET_FEEDBACK | 快照低 169 bit，并原子 deq |
| 0x33 | GET_ERROR | 快照低 53 bit，并原子 deq |
| 0x34 | GET_PROGRESS | index=QP；快照低 47 bit |
| 0x35 | GET_STATUS | 快照布局如下 |

GET 非空时返回 OK，之后通过 READ_WORD 逐 word 读取；EMPTY 不改写旧 snapshot。READ_WORD 不会再次 pop 输出。snapshot 在下一次成功 GET 时整体覆盖，因而多 word 读取是一致的一份值。

staging/snapshot 都是 LSW-first：word0 对应 packed struct 的 `[31:0]`。字段顺序与 `shared/bsv/rx/RxTypes.bsv` 和唯一 Python model `openrdma_flow_tb.rx.model.types` 的 `pack()/unpack()` 一致；高于结构体位宽的位填零。不要把 word 顺序与结构体声明顺序混淆。配置/包必须先写完所需 staging word 再 CONFIGURE/TRY_PACKET；包的 lane/payloadTag.lane 应与目标 lane 一致，和原生产接口的约束相同。

GET_STATUS：`[63:0]=nextGlobalSeq`、`[64]=faulted`、`[65]=started`、`[69:66]=四 lane 输入 notFull`、`[73:70]=admitted notEmpty`、`[77:74]=release notEmpty`、`[78]=feedback notEmpty`、`[79]=error notEmpty`，其余为零。

为了测试反压，可以暂停 GET 某种输出；恢复时轮询并排空所有需要的 lane/feedback/error。TRY_PACKET 返回 BUSY 时不要误认为包已接受，也不要由控制器一直等待核心 ready 而拒绝发 GET 命令。
