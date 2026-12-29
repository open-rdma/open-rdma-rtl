# M6：RX RQ Bitmap、时序优化与 Quartus 独立验证

## 范围与结论边界

本模块仍实现 4 lane、4 QP、16-bit receive window，生产接口 `RxRqBitmapManagerIfc` 不变；新增的 `mkRxRqQuartusTop` 只用于独立综合和窄口功能测试，不替代 M5→M6→M7 的生产连接。

### 2026-12-22 本地实验 MRC 接收语义

M6 现在直接按每个 `RxParsedPacket.opcode` 识别本地实验 `WIRE_MRC_IPV4_ECMP_NO_ICRC` 的 normal-Write 子集：FIRST/MIDDLE/LAST/ONLY 为 C6/C7/C8/CA。识别只作用于当前包，不记录 QP 级或全局 wire profile；另一个 QP 或另一包仍使用原 legacy FIRST=PMTU−28、CONT=PMTU−12 及 `ceil((len+15)/CONT)` 规则。legacy 的包数除法、offset、fast path 和小消息边界均保留。

MRC FIRST 与 CONT 的 payload 上限均为完整 `txPmtuBytes(pmtu)`，offset 为 `packetIndex * PMTU`，非零长度的包数严格为 `1 + floor((len-1)/PMTU)`。零长度在计算 `len-1` 前由既有 guard 拦下；非法 PMTU 不会进入零除数或位移回绕路径。M5 已给出 74-byte FIRST header、54-byte CONT header 及 first/last/messageBytes 等解析字段，M6 不重复解析 raw header。

段校验增加 opcode 与 first/last 位置的一致性检查，并禁止 legacy continuation 借用 MRC 的完整 PMTU 容量。CRC/ICRC 仍未实现，M6 也不验证 payload 内容。该改动未重跑 Quartus post-fit STA；下文 2026-11-30 的 400 MHz 结果仅对当时的 RTL/约束有效，不能作为当前 MRC 改动的时序签核。

实际验证器件为 **Agilex 7 / AGIB027R29A1E2VC**，工具为 Quartus Prime Pro 25.1。BSV 编译、Verilog 仿真和 Analysis & Synthesis 均不能替代完整布局布线后的 TimeQuest。virtual pin 工程不是板级引脚、I/O 或复位签核。

### 2026-11-30 实测结果：400 MHz 核心时序通过

最终可复现轮次：`build/timing-iterations/20261130-140350-c07665/`，`result.json` 为 `state=passed`、`passed=true`，自动化退出码 0；该轮包含全部 41 项功能测试及 RAM 映射机器门禁。前一达标轮次 `20261130-133922-dfc2d6` 的物理结果也一致。Quartus 版本为 25.1.0 Build 129、Patches 0.36 SC Pro Edition；seed=1，单时钟 `m6_clk=2.500 ns`。

| Operating corner | Setup slack (ns) | Hold slack (ns) | Fmax / Restricted Fmax (MHz) |
|---|---:|---:|---:|
| Slow vid2 100C | +0.059 | +0.053 | 409.67 / 409.67 |
| Slow vid2b 100C | +0.064 | +0.057 | 410.51 / 410.51 |
| Fast vid2a 0C | +0.673 | +0.010 | 547.35 / 547.35 |
| Fast vid2a 100C | +0.534 | +0.015 | 508.65 / 508.65 |
| Fast vid2 100C | +0.524 | +0.014 | 506.07 / 506.07 |

- 全部内部路径及 M6 核心内部路径通过；setup/hold TNS=0，最小脉宽最差 slack=+0.648 ns，所有 `check_timing` 计数及 unconstrained setup/hold 计数均为 0。外部异步复位被豁免，因此 recovery/removal 无路径，不将 N/A 说成板级复位已通过。
- 功能门禁已扩展为 **41/41**：Verilator 5.048 和 Icarus 12.0 各自 16 项原生 long + 3 项窄口；实际导出的 Quartus RAM RTL 另外使用 Altera `altera_mf.v` 模型执行 3 项窄口测试。新增用例真正写入、扫描回灌 pending packet，并验证同 PSN FIRST 替换、payload tag 和复位后旧 RAM 内容屏蔽。均无失败或跳过。
- Fitter：8,713 ALM、18,130 dedicated registers、39,048 block memory bits、88 个 RAM blocks（含 MLAB）、0 DSP。pendingPackets 的逻辑大小为 64×217 bit，Fitter 实际使用 **6 个 M20K**；未使用的 10-bit 字段被优化后实际数据宽度为 207 bit。
- **通过范围为 `TIMING_SCOPE=core`，不是原有 virtual I/O 预算或实板签核。** 全部内部寄存器路径（包括窄口适配器）均按 2.5 ns 检查；人工 virtual 输入/输出边界排除在该范围外。原始 standalone 基线失败结果保留在 `build/baseline-result.json`：含 virtual I/O 时最差 224.57 MHz / -1.953 ns，核心内部 -0.822 ns。不能把两种范围混为同一指标。
- 裕量最小仅 **59 ps**，更换 seed、工具版本、集成连接或增加约束后必须重新编译。这里的 400 MHz 是 post-fit 静态时序满足，不是已在板上测得 400 MHz。
- 尚未提供板级 pinout、电压/I/O 标准及 VID PMBus 配置；保留 clock pin、Reset Release IP 和 VID 电源管理告警，不声称下载文件或板级启动已验证。Quartus 还提示 Agilex 7 clock uncertainty 特征为 preliminary，报告中的 Device Status 亦为 Preliminary。
- 厂商功能模型来自安装目录 `ip/altera/subsystems/hssi_ss/example_project/common_f/altera_mf.v`，路径及 SHA-256 记录在 `result.json`。该模型对旧默认 family 的写周期 `OLD_DATA` 给出告警；本模块不消费写周期输出，只消费显式读请求后一拍的数据，实际导出 RTL 的用例已验证该读写时序。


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
| pending memory 宽异步选择网络 | pendingPackets 改为单端口同步 BRAM；已有 LOAD→CLASSIFY / SELECT→CHECK 周期承接一拍读延迟，扫描包独立寄存 |

PMTU code 0–4 全部保留。MTU 为 256/512/1024/2048/4096，但 FIRST payload 为 MTU−28、CONT 为 MTU−12；**CONT 容量不是 2 的幂，不能把包数除法近似改成移位。** 非法配置及零长度的旧分类优先级也不在本次顺手更改。

### 性能代价

这是用户选择的“时序优先”版本，**全局只允许一项状态事务在途，不是 II=1 pipeline，也不承诺 400G 吞吐**。无 pending/无反压时，从 ingress 取包到 admit commit 为 17 个处理时钟；多包 FIRST 额外 26 拍精确除法。原生接口功能仿真中，输入接受到 commit 测得：4-byte ONLY 为 **18 拍**、500-byte FIRST 为 **44 拍**。入口仲裁、FIFO 路由、pending 扫描和输出反压会额外增加延迟。测试 `test_cycle_budget_and_reset_during_first_division` 记录实际拍数；其功能仿真使用默认 2 ns 时钟，并非带物理延迟的时序验证。

pending age 仍按访问次数增加，不是 wall-clock timeout。扫描现在每项有三个阶段，不能把原来的超时数值当作固定纳秒数。入口合并仅在事务空闲时进行，保留已取出包留下的 ingress 槽供 pending requeue，避免满 ingress 与 pending 扫描互相等待。

`pendingPackets` 使用 `BRAMCore.mkBRAMCore1(64, False)`，一拍同步读取：候选 LOAD 发请求、CLASSIFY 捕获；扫描 SELECT 发请求、CHECK 判定并保存扫描包。全局仅一个事务拥有此单端口，pending valid bitmap 负责屏蔽未初始化存储及复位前的旧内容。写周期不消费 RAM 输出。Quartus 导出使用 BSC 的 `Verilog.Quartus/BRAM1.v`（固定高 clock-enable 的 BYPASS 等效替换为 NORMAL），而非未正确推导为块 RAM 的通用实现；最终 Fitter 确认 6 个 M20K。`pendingAge` 仍为小型 RegFile。保留原有 route FIFO 的 head-of-line blocking 边界。

## 1. 可复现的自动化时序迭代

仿照 M4 的 `timing-iteration`，一轮执行 **双仿真器 long 功能测试、窄口测试、RTL 导出、使用厂商模型验证实际导出 RTL、完整 Quartus 编译、所有 operating corner 的 post-fit STA 和机器判定**：

```bash
# 在仓库根目录执行；其它机器用自己的 BSC / cocotb 2 / Verilator 5 路径。
export PATH=/home/ziheng/.local/opt/rdma-sim/bin:/home/ziheng/.local/opt/rdma-bsc-2025.01.1.Ap8SSv/bsc-2025.01.1-ubuntu-22.04/bin:$PATH
make -C m6_rx_rq_bitmap timing-iteration \
  PYTHON=/home/ziheng/.local/opt/rdma-sim/bin/python \
  QUARTUS_FAMILY='Agilex 7' QUARTUS_DEVICE=AGIB027R29A1E2VC
```

- 默认 `TIMING_SCOPE=core`：同 M4 核心评估方法，只对人工 virtual 输入/输出端点设置例外；**包括窄口适配器在内的全部内部寄存器路径均无豁免**，时钟仍为 2.500 ns。没有板级接口定义时，不让 virtual 端口的人为时钟插入延迟成为核心 Fmax 的签核条件。
- `TIMING_SCOPE=standalone`：保留原有 0.500 ns max / 0 ns min 的 virtual I/O 预算，并且仅豁免外部异步复位；该范围与 core 分开判定，不能混用结论。两者均不是板级签核。
- 每轮保存到 `build/timing-iterations/<timestamp>-<id>/`：`source/`、`source_hashes.json`、`changes.patch`、功能 XML/日志、`rtl/`、完整 Quartus `project/`、最终 `result.json`。m6/shared 源码在一轮中发生变化则拒绝旧结果；模块锁阻止同时启动两个自动化迭代。其它模块可以独立运行。
- 验收同时要求：指定器件 Fitter 成功、pending packet 实际映射为完整 64×217 的 M20K 存储、确切 2.5 ns 单时钟、全部可用 corner 的 setup/hold/recovery/removal 无负 slack、普通及 Restricted Fmax 均不低于 400 MHz、最小脉宽通过、约束检查及未约束路径计数为零。setup/hold 无路径、报告不完整、测试缺失/跳过均不能判通过。
- 程序退出码：`0=passed`、`2=timing_failed`、`1=flow_failed`；上层 Make 对失败返回非零。单轮脚本不自动盲改 RTL，需按其 startpoint/endpoint/full-path 修复后再次运行，而非随机改约束。
- 可用 `QUARTUS_SEED`、`TIMING_RUN_ROOT` 调整布局 seed 和结果根目录。Quartus 并行度固定为 4，避免多模块同时运行时独占全部 CPU。
- `make -C m6_rx_rq_bitmap test-timing-tools PYTHON=...` 运行判定器的 17 项单元测试；合成报告 fixture 仅用于验证解析器的拒绝逻辑，不是物理达标证据。
- 若本机 Altera 仿真模型不在自动探测位置，可在模块目录直接运行 `python tools/timing_iteration.py --family 'Agilex 7' --device AGIB027R29A1E2VC --altera-mf /path/to/altera_mf.v`。该模型不提交进源码；每轮保存使用的副本和 SHA-256。

## 2. 单独跑功能验证

在 `OpenRDMA-flow/` 执行：

```bash
PY=/home/ziheng/.local/opt/rdma-sim/bin/python
make -C m6_rx_rq_bitmap test PYTHON="$PY"
make -C m6_rx_rq_bitmap test-long PYTHON="$PY"
make -C m6_rx_rq_bitmap test-quartus PYTHON="$PY"
# 可选：另一仿真器交叉检查
make -C m6_rx_rq_bitmap test-long SIM=icarus PYTHON="$PY"
make -C m6_rx_rq_bitmap test-quartus SIM=icarus PYTHON="$PY"
```

新增用例覆盖 PMTU 0–4 容量边界、最大 25-bit 消息的 18-bit packetCount、PSN wrap、16-bit bitmap 全 1、四 QP 交织、真正满 feedback FIFO 后的原子停顿/恢复、宽地址 carry/borrow 与 2^64 exclusive limit、unknown/nonunique QPN，以及除法进行中 reset。MRC 回归还覆盖 QP7/PSN FFFFFE,FFFFFF,0 的 513-byte `[256,256,1]` 乱序跨 lane admit、全部 PMTU 的精确包数边界、零长度 guard、错误 payload/address/rkey/messageBytes/opcode 拒绝，以及 MRC 不放松另一 QP 的 legacy 校验。窄口还验证四 lane、所有输出类别、稳定快照、半帧命令 reset 和 BUSY 后排空恢复。

模块 Makefile 额外检查 cocotb XML：即使当前 runner 在 case 失败时返回零退出码，`test*` 仍会失败。没有新增 M6 `test-negative` target；错误输入场景在普通测试内。

## 3. 导出 Quartus Verilog 包

```bash
# 仍在 OpenRDMA-flow/
make -C m6_rx_rq_bitmap quartus-verilog \
  PYTHON=/home/ziheng/.local/opt/rdma-sim/bin/python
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

## 4. Quartus 完整 fit + STA

必须填入你实际使用的完整器件型号（包含 package/速度等级）及 FAMILY，脚本没有默认冒认某块板卡：

```bash
# 本次验证使用的完整器件型号。
DEVICE='AGIB027R29A1E2VC'
FAMILY='Agilex 7'
make -C m6_rx_rq_bitmap quartus-fit \
  PYTHON=/home/ziheng/.local/opt/rdma-sim/bin/python \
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
3. `m6_corner*_{all,internal,core_internal}_{setup,hold,recovery,removal}.rpt`：每个可用 corner、全部路径/全部内部路径/M6 核心内部路径各自的最差 30 条路径。脚本发现负 slack 或 setup/hold 无路径会返回失败。
4. `m6_corner*_fmax.rpt`、`m6_corner*_min_pulse_width.rpt`：Fmax、Restricted Fmax 和最小脉宽均检查，不能只看某个 corner。
5. `m6_unconstrained.rpt`、`m6_check_timing.rpt`：不应有未解释的核心时钟/数据路径缺失约束。常量端口、显式豁免的 reset 要与真实数据路径区分；自动化检查所有计数均为零。
6. `m6_summary.tsv`、`m6_complete.tsv`：机器可读最差路径表和全部 corner 报告完成标记；缺少标记或任何 corner/check 都不能判通过。
7. Technology Map / Resource Utilization：确认 QP state、pending storage、divider 和核心未被意外裁剪；窄口是外部可编程且所有输出可观察，不使用固定自激励替代真正 M6。

如果仍有负 Slack，保留相应 corner 的 Startpoint、Endpoint、完整 data/clock path、slack、device 和 Quartus 版本；应根据实际 register-to-register 路径继续分段，而非放宽核心约束。

## 5. 保留的窄测试端口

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
