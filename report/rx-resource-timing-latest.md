# RX M4–M8 最新资源、功能、带宽与延迟

## 当前结论：2026-12-17

**选定 `20261217-192338-84867e`：修改后的完整 M4–M8 在真实 400 MHz / 2.500 ns 下，全工作角 registered-boundary OOC 签核通过；最差 setup 仅 +0.001 ns、hold 0.000 ns。合法不等于裕量充足。**

本轮修复实测反例，而不是以有利数字代替功能审查：

1. **M7 同拍 completion**：旧版拒绝 EOP 与 completion 在同一个上升沿被接受。现在仅旁路本拍已接受的 EOP；更早接受的 premature completion 不会在排队中被追认为合法。exact globalSeq/epoch/lane、16 个 owner、16 个 read credit、fail-stop 保留。
2. **M8 长寿命 PSN**：旧版在连续 8,388,610 次真实退休事件后，已满足的排队 flag 重新变成“未来”，同时影响后续 flag admission。现在用每 QP 40 位 wrap epoch + 24 位 PSN 保存扩展位置，新增一拍 admission 定位阶段。半区间反例、完整回绕、逐消息 CQE 诊断均通过；没有通过内部状态 poke 或大幅 ACK 跳跃制造反例。
3. **M4 利用率**：将全局 release/read 排空约束改为 slot-local 读引用计数。无关 B slot 的响应反压不再阻止 A 释放复用；自己的读数据尚未捕获时仍禁止复用。新增两种满 buffer 场景测试，保留 generation 校验。
4. **测试真实性**：修复 cocotb runner 遇到失败 XML 仍可能成功退出的问题；Bluesim 长测显式要求 PASS marker。允许 short 套件有意跳过 long-only 用例，但拒绝 failure/error、空结果和全部跳过；long/物理签核保持无 skip。

### 1. 时序、资源和限制

器件 AGIB027R29A1E2VC，Quartus Pro25.1 Build129 Patch0.36；seed2、`m4-ingress` profile。Fitter 约束 2.200 ns，最终 STA 按真实 2.500 ns。最低 Fmax / Restricted Fmax **400.16 / 400.16 MHz**。Timing Closure、Design Closure 为 Pass，Signoff High 违规和 waiver 为 0；check_timing/UCP 计数为 0。

| 工作角 | Fmax MHz | Setup ns | Hold ns | Min pulse ns |
|---|---:|---:|---:|---:|
| Slow vid2 100C Model | 400.16 | 0.001 | 0.034 | 0.648 |
| Slow vid2b 100C Model | 401.45 | 0.009 | 0.038 | 0.648 |
| Fast vid2a 0C Model | 529.10 | 0.610 | 0.002 | 0.820 |
| Fast vid2a 100C Model | 480.54 | 0.419 | 0.001 | 0.781 |
| Fast vid2 100C Model | 478.93 | 0.412 | 0.000 | 0.778 |

资源：**91,101 ALMs、214,594 dedicated registers、627 M20K、2,247,020 block-memory bits；DSP/PLL 为 0**。含 OOC 边界、virtual pins 和物理优化开销；器件状态 Preliminary、timing model Final。

最差 setup 为 M7 `waitingHeads` 到 `laneFault` 的控制路径，不是新增 M8 PSN 比较。当前 1 ps setup / 0 ps hold 余量不适合被描述为稳健的板级 400 MHz 实现。历史 440 MHz 工程的最低 Fmax 443.46 MHz 高于本次结果；两次 fitter 目标不同，不能据此隔离 RTL 与布局的频率影响，更不能把历史 440 MHz 直接赋给新 RTL。

仅 virtual input→首级边界寄存器、末级边界寄存器→virtual output 路径被排除；没有新增内部 false-path/multicycle。仍有 FLP-10501 Medium1、CDC-50101 Low30、TMC-20602 Low11、LNT-30010 Low1，早期 reset-release 等发现未隐藏。未执行 post-fit 功能仿真、Assembler、下载或板级 MAC/PCIe/GPU 测试。

### 2. 同频利用率：均为 400 MHz

四 lane / 四 QP、WRITE_ONLY，payload 始终 ready；每 lane 100G 起帧预算，legacy frame 另计 24 B FCS/preamble/SFD/IFG，不含 ICRC。warmup4000 拍、固定窗口20000 拍。两边各 10 个场景，全部字节、地址、BE/SOP/EOP、identity 和最终完成计数对账。下表均为 **payload Gb/s**；0 拍额外 completion 延迟仍包含 adapter 一拍交接。

| Payload | 旧版 0 拍 | 当前 0 拍 | 同频增益 | 当前 100 拍 | 同频增益 |
|---|---:|---:|---:|---:|---:|
| 64 B | 37.238 | 51.200 | +37.49% | 48.184 | +1.67% |
| 256 B | 117.079 | 148.946 | +27.22% | 142.459 | +0.00% |
| 512 B | 181.929 | 218.404 | +20.05% | 211.451 | +9.66% |
| 1500 B | 286.575 | 300.000 | +4.68% | 300.000 | +6.26% |
| 4068 B | 351.809 | 366.660 | +4.22% | 366.660 | +4.23% |

4068 B 当前 **366.66048 Gb/s**，相当于 400G 的 **91.67%**，当前 payload 预算 `400×4068/(4068+94)=390.96588 Gb/s` 的 **93.78%**。输入 frame 为 395.2 Gb/s，但不能把流水中尚未完成的数据算作完成 payload。两个半窗口分别为 366.371/366.950 Gb/s。小包仍明显不满线速；256 B/100 拍持平，不能说所有场景均改善。

**需要同时报告的代价：**旧版 440 MHz 模型的 4068 B/0 拍为 389.61 Gb/s，当前 400 MHz 为 366.66 Gb/s，降低约 5.89%。因此，本轮可以证明功能修复与同频利用率提升，不能证明最高可用频率或最高实际吞吐全面超过旧版。旧基线的既有测试没有覆盖本轮新发现的 M7/M8 缺陷。

[当前逐场景数据](../integrations/rx/build/throughput-runs/20261217-200824-a4c4d6/measurements.json) ·
[同频旧基线](../integrations/rx/build/throughput-runs/20261217-184933-8bc0a3/measurements.json) ·
[匹配条件与变化](../integrations/rx/build/timing-iterations/20261217-192338-84867e/throughput_comparison.json)。

### 3. 明确定义的 RX 内部延迟

当前已签核 bundle；每包长 64 个样本，共 384 个包逐字节验证。单包空载，每包之间 32 拍 idle，输入最多每拍一个 256-bit beat；payload EOP 后一拍返回 DMA completion。ns 按 400 MHz 换算。表中起点为 **SOF 被接受**，终点为对应输出握手。

| Payload | Descriptor 拍/ns | 首个 payload 拍/ns | CQE 拍/ns |
|---|---:|---:|---:|
| 1 B | 29 / 72.5 | 43 / 107.5 | 53 / 132.5 |
| 64 B | 31 / 77.5 | 45 / 112.5 | 56 / 140.0 |
| 256 B | 37 / 92.5 | 51 / 127.5 | 68 / 170.0 |
| 512 B | 45 / 112.5 | 59 / 147.5 | 84 / 210.0 |
| 1500 B | 84 / 210.0 | 98 / 245.0 | 154 / 385.0 |
| 4068 B | 164 / 410.0 | 178 / 445.0 | 315 / 787.5 |

该确定性空载模型中，每包长 min=p50=p99=max；旧 RTL 同为 400 MHz 的结果完全相同。**不含 TX、物理线路串行化、MAC/PHY、PCIe、GPU 或主机软件，不是 NIC 自回环，也不是实际网络 p99。**

[当前完整边界数据](../integrations/rx/build/latency-runs/20261217-200847-3eaffa/measurements.json) ·
[旧 RTL 同频数据](../integrations/rx/build/latency-runs/20261217-193629-890c30/measurements.json)。完整数据包含 EOF 起点、payload EOP、completion 输入及 min/p50/p99/max。

### 4. Mellanox / NVIDIA：可以说和不能说的结论

- [ConnectX-5 Ethernet 官方 product brief](https://network.nvidia.com/files/doc-2020/pb-connectx-5-en-card.pdf)标注最高每端口 100GbE、750 ns latency、up to 200 million messages/s。没有给出足以认定为最小自回环延迟的测量边界；不能把 750 ns 与本工程 RX-only 132.5/140 ns 相除得出加速比。
- [ConnectX-7 官方手册](https://docs.nvidia.com/networking/display/connectx7vpi)明确列有单端口 400GbE 型号。我们的 4×100G 聚合预算并非相对该型号的带宽优势。
- 所核对资料未披露可比核心时钟周期，也未提供本工程相同操作、消息大小和拓扑下的自回环最小延迟。PCIe GT/s、SERDES 速率不能当作核心 MHz。
- 本机只有 Broadcom BCM57414 25G RDMA 设备，端口 DOWN；未实测 Mellanox，也未调整端口配置。
- 当前能证明的是相对自身旧 RTL 的同频提升，以及 FPGA 内直接注入/消费时明确的 RX 延迟。**尚不能证明相对同速率 Mellanox 整卡的性能优势。**本工程仍缺 ICRC、标准 RoCE/MRC 互操作、真实 PCIe ordered-placement/GPU 可见性等能力，不能按完整商用 RNIC 宣传。

### 5. 验证及原始证据

- 主矩阵 171 次功能 testcase 执行全部通过；最终 runner 另外实际通过 M6 short 17 PASS / 1 预期 SKIP、完整 TX-RX-Retx 2 项、30 个 expected-fatal 和 29 项 automation unit test。
- 独立检查包括 22,528 个错误仲裁组合、2,228,224 个除法参考、8,388,610 次连续退休的半区间反例。额外诊断覆盖 16,777,220 次退休的完整回绕、逐消息 CQE 和扩展位置算术；不是板级报文流量或形式证明。
- 当前 48 份 BSV 指纹与签核快照一致。签核后只改 runner 的 short skip 兼容性、对应 unit fixture 和 Makefile 默认 benchmark reference；已用最终 runner 重新验证全部 171 个保存的 testcase 结果，详见 source_revalidation。
- post-fit 213 组命名状态和 36 组主要接口均保留，包含新增读计数及 wrap epoch；八个 1040×256 payload bank 和 M6 64×217 pending RAM 保留。这不是形式等价证明。
- 新 flag 的 24 位 barrier 仍要求 admission 时位于当前 watermark 的无歧义半区间；恰好 `2^23` 被拒绝，40 位 wrap epoch 本身也不是无界整数。轮询只承诺已 admission 且 eligible 的队首间公平性。DMA completion 的真实内存可见性由 adapter 契约负责。

[400 MHz 工程](../integrations/rx/build/timing-iterations/20261217-192338-84867e/project/rx_core_400mhz.qpf) ·
[最终验收](../integrations/rx/build/timing-iterations/20261217-192338-84867e/result.json) ·
[全工作角](../integrations/rx/build/timing-iterations/20261217-192338-84867e/project/timing_reports/summary.tsv) ·
[源码及结构复核](../integrations/rx/build/timing-iterations/20261217-192338-84867e/source_revalidation.json)。复现命令见 [RX 说明](../RX_README.md)。未 commit 或 push。

---

## 以下为历史记录，不是当前 RTL 验收结果

## 历史结果：2026-12-14

**选定 `20261214-023454-resign-9b215d`：真实440 MHz / 2.272 ns全工作角OOC签核通过。450 MHz仍失败，不能声称达到450 MHz。**

- 最低Fmax / Restricted Fmax：**443.46 / 443.46 MHz**；最差setup **+0.017 ns**、hold **0.000 ns**、最小脉宽 **+0.420 ns**。
- Timing Closure / Design Closure：Pass / Pass；Signoff High违规及waiver为0；check_timing和UCP计数为0。
- 器件AGIB027R29A1E2VC，Quartus Pro25.1 Patch0.36；seed2，Fitter最初按450 MHz收紧0.3 ns至1.922 ns。
- 路由数据库的revision名仍是 `rx_core_450mhz`；复制工程更新真实SDC至440 MHz，再重新执行STA和全工作角检查，不改写原450 MHz失败证据。当前余量未达到+0.3 ns目标，hold没有报告精度以上的余量。

### 实现及候选筛选

M7在EOP入payload FIFO后交接streaming owner，但completion仍要求真实EOP输出握手；删除`payloadAccepted`反馈。
4槽readResponse FIFO变为两个原生2槽队列，含入口总容量仍为6槽，隔离宽RAM的DEQ/WE仲裁锥，代价是增加一拍延迟。
M4的12个wireQ/inQ/releaseQ用参数、行为相同的logic映射，不修改安装库。16个owner、16个read credit、exact身份校验、fail-stop、单次release和reset隔离保留。

| 本轮实际构建 | 450 MHz setup | 最低Fmax | 处理 |
|---|---:|---:|---|
| 会话开始时当前源码重建基线 | -0.104 ns | 429.92 MHz | 425 MHz重新签核通过，作为本轮基线 |
| 只提前EOP交接 | -0.125 ns | 426.08 MHz | 425 MHz通过，小包吞吐改善 |
| 提前交接+原生响应队列+M4 logic | -0.033 ns | **443.46 MHz** | **440 MHz重新签核通过，最终选定** |
| 不增加级数、把深队列搬至入口 | -0.258 ns | 403.23 MHz | 淘汰，不合入 |

2026-12-13的376.93 MHz报告对应更早的导出RTL，不是本次开始时源码的实测基线；不能把二者直接混成优化增益。

### 全工作角与资源

all_internal和core_internal均检查；slack单位ns。

| 工作角 | Fmax MHz | Setup | Hold | Min pulse |
|---|---:|---:|---:|---:|
| Slow vid2 100C | 443.46 | 0.017 | 0.010 | 0.420 |
| Slow vid2b 100C | 443.66 | 0.018 | 0.020 | 0.420 |
| Fast vid2a 0C | 576.70 | 0.538 | 0.001 | 0.705 |
| Fast vid2a 100C | 524.11 | 0.364 | 0.001 | 0.671 |
| Fast vid2 100C | 523.29 | 0.361 | 0.000 | 0.668 |

资源：**89,696 ALMs、214,833 dedicated registers、623 M20K、2,245,996 block-memory bits、DSP/PLL为0**。
相对本轮源码基线增加6,498 ALMs及17,290寄存器，减少120个M20K；包含OOC边界、virtual pin和物理优化开销。

### 实际440 MHz吞吐（不是板级实测）

四lane/四QP、WRITE_ONLY、100G/lane起帧预算、payload始终ready；legacy frame再计24 B FCS/preamble/SFD/IFG，不含ICRC。
六种包长×1/4 lane×0/100拍额外completion延迟共**24场景**，warmup4000拍、窗口20000拍，全部字节、地址、BE/SOP/EOP及完成计数对账通过。
下表为四lane结果，单位Gb/s；基线为通过签核的425 MHz，变化**包含提频收益**。

| payload | 基线425 MHz、0拍 | 当前440 MHz、0拍 | 变化 | 当前440 MHz、100拍 |
|---|---:|---:|---:|---:|
| 64 B | 39.565 | 40.962 | +3.53% | 52.130 |
| 128 B | 72.532 | 75.086 | +3.52% | 94.877 |
| 256 B | 124.407 | 128.787 | +3.52% | **156.705** |
| 512 B | 193.289 | 200.122 | +3.54% | 212.101 |
| 1500 B | 304.487 | 315.233 | +3.53% | 310.570 |
| 4068 B | 373.797 | **389.610** | **+4.23%** | 387.034 |

256 B/100拍由137.055升至156.705 Gb/s（+14.34%）。4068 B/0拍达到当前报文预算上限约99.65%，小包仍明显未满。
同为425 MHz的额外12场景A/B：256 B/100拍提升10.44%，64 B/100拍回退0.86%，512 B/100拍回退1.43%，其余近乎持平。
[同频原始结果](../integrations/rx/build/throughput-runs/20261214-024207-1cf7e9/measurements.json)明确记录了这一拍流水的代价；并非所有RTL同频场景都提升。
吞吐脚本现在默认用通过的真实签核频率，并按该频率计算100G/lane节拍；`payload_gbps`为实际结果，`payload_gbps_at_450mhz`仅作归一化参考。

### 验证及证据

- 物理候选功能149/149；M5 long两仿真器各8项另行通过。合入主工作树后M7两仿真器各25、RX Top各5、loopback各1及完整TX-RX-Retx 2项通过。
- 当前47份BSV指纹与物理快照一致；重导出RTL的综合逻辑一致，差异仅为BSC时间戳注释和translate_off诊断路径。
- post-fit主要接口36组、命名状态/队列141组全部非零，八个1040×256 payload bank及64×217 M6 pending RAM保留。这不是形式等价证明。
- Signoff仍有FLP-10501 Medium1、CDC-50101 Low30、TMC-20602 Low11、LNT-30010 Low4；更早reset-release等发现仍保留。没有新增内部false-path/multicycle。
- 未运行post-fit功能仿真、Assembler、下载、真实MAC/PCIe/GPU测试或板级签核。频率及带宽结论限于本器件和当前OOC/周期模型。

[440 MHz工程](../integrations/rx/build/timing-iterations/20261214-023454-resign-9b215d/project/rx_core_450mhz.qpf) ·
[最终验收](../integrations/rx/build/timing-iterations/20261214-023454-resign-9b215d/result.json) ·
[工作角报告](../integrations/rx/build/timing-iterations/20261214-023454-resign-9b215d/project/timing_reports/summary.tsv) ·
[源码/RTL/结构复核](../integrations/rx/build/timing-iterations/20261214-023454-resign-9b215d/source_revalidation.json) ·
[440 MHz吞吐](../integrations/rx/build/throughput-runs/20261214-022926-2b8b11/measurements.json) ·
[425 MHz基线吞吐](../integrations/rx/build/throughput-runs/20261214-015826-7009a3/measurements.json)。
复现命令见[RX说明](../RX_README.md)。未commit或push。

---

## 以下为旧r8历史记录，非当前RTL验收结果

> 2026-12-13的失败轮次保留在[当轮结束报告](rx-round-stop-20261213.md)。以下2026-12-12旧r8的450 MHz/带宽数字不得用于当前RTL。

验证日期：2026-12-12。面向复核 RX 功能、带宽和 Quartus 时序的 RTL/FPGA 工程人员。

## 1. 结论

**M6独立QP admission流水与M7有界包间重叠已完成，450 MHz全工作角时序合法；连续三轮性能优化提升均小于2%，本轮结束并暂停。**

- 最终轮次：**20261212-100126-r8-sixteen-read-credits**，seed2，Fitter收紧0.3 ns。
- Fmax / Restricted Fmax最低均为 **458.09 MHz**。
- 全工作角最差setup **+0.039 ns**、hold **0.000 ns**，最小脉宽 **+0.370 ns**。
- Timing Closure、Design Closure、Signoff High及约束完整性通过。
- M6四QP持续admission启动间隔由 **10降至2拍/包**；M7每lane最多 **16个包上下文**，read metadata credit **16**。
- 线路节拍对齐、无额外completion延迟时，4068 B payload **390.70 Gb/s**，达当前legacy报文预算上限的 **99.93%**；256/512/1500 B上限达成率约 **54.80% / 70.39% / 89.66%**。
- 137次功能testcase执行和36个吞吐scenario检查通过；第9～11轮标准12场景最大吞吐增益均为0%。

这是按450 MHz换算的RTL仿真与registered-boundary OOC时序，**不是板级测频、MAC物理线速或完整TX+RX+Retx签核**。尚未达到所有包长理论上限，也未验证真实MAC/PCIe/GPU、ICRC/FCS、标准RoCE互操作。

## 2. 性能与实现摘要

| payload | 上轮已验证窗口 | 本轮100000拍饱和 | 变化 | 本轮线路对齐 | 当前报文预算上限达成率 |
|---|---:|---:|---:|---:|---:|
| 64 B | 未测 | 54.21 Gb/s | — | 54.22 Gb/s | 33.47% |
| 128 B | 未测 | 97.01 Gb/s | — | 97.00 Gb/s | 42.06% |
| 256 B | 92.16 Gb/s | **160.28 Gb/s** | **+73.9%** | 160.32 Gb/s | 54.80% |
| 512 B | 184.32 Gb/s | **237.83 Gb/s** | **+29.0%** | 237.89 Gb/s | 70.39% |
| 1500 B | 313.04 Gb/s | **337.50 Gb/s** | **+7.8%** | 337.50 Gb/s | 89.66% |
| 4068 B | 366.12 Gb/s | **409.64 Gb/s** | **+11.9%** | **390.70 Gb/s** | **99.93%** |

饱和内部总线容量为460.8 Gb/s，超过400G不表示物理线路超过400G；线路对齐测试按每lane100 Gb/s、legacy frame+24 B（FCS/preamble/SFD/IFG） pacing。100拍completion延迟下，线路对齐4068 B仍约390.72 Gb/s，大包包间等待已显著隐藏；小包仍有明显余量。

M6仅对满足严格eligibility的顺序完整小包使用独立QP流水；同QP reservation保持到原子commit，不同QP计算/输出可重叠，general transaction与pending scan保留互斥。M7将payload streaming与completion/retire分离，完整身份校验、fail-stop、单次release和reset隔离保留；有界16上下文，极长延迟或拥塞时仍反压。详见 [完整迭代报告](rx-packet-overlap-20261212.md)。

## 3. 工程与约束

| 项目 | 值 |
|---|---|
| Family / Device | Agilex7 / AGIB027R29A1E2VC |
| Quartus | Pro25.1 Build129 Patch0.36 |
| 生产DUT / OOC测量壳 | mkRxTop / rx_core_benchmark |
| 实际签核频率 / SDC周期 | 450 MHz / **2.222 ns** |
| Fitter周期 | **1.922 ns**，收紧0.3 ns |
| Seed | **2** |
| Timing Models / Device Status | Final / Preliminary |

Fitter后切回2.222 ns生成真实STA/GUI报告。仅virtual input至首级寄存器、末级寄存器至virtual output被排除；内部及模块间路径没有新增false-path或multicycle放宽。

## 4. Fitter资源

| 资源 | 上轮小包优化版 | 当前包间流水版 | 变化 |
|---|---:|---:|---:|
| ALMs | 71,016 | **72,525（8%）** | +1,509 |
| Dedicated logic registers | 171,442 | **191,814** | +20,372 |
| M20K | 707 | **731（6%）** | +24 |
| Block memory bits | 2,234,604 | **2,249,100** | +14,496 |
| DSP / PLL | 0 / 0 | **0 / 0** | 0 |

增加主要来自多QP流水、16包上下文及额外read credit。数值包含OOC边界、virtual pin、retiming与物理复制开销，不是纯核心资源。

## 5. 全工作角时序

all_internal及core_internal均通过，Slack单位ns：

| 工作角 | Fmax MHz | Restricted MHz | Setup | Hold | Min pulse width |
|---|---:|---:|---:|---:|---:|
| Slow vid2 100C Model | 458.09 | 458.09 | 0.039 | 0.016 | 0.370 |
| Slow vid2b 100C Model | 458.72 | 458.72 | 0.042 | 0.020 | 0.370 |
| Fast vid2a 0C Model | 601.68 | 601.68 | 0.560 | 0.000 | 0.668 |
| Fast vid2a 100C Model | 545.85 | 545.85 | 0.390 | 0.001 | 0.635 |
| Fast vid2 100C Model | 539.96 | 539.96 | 0.370 | 0.000 | 0.633 |

Recovery/removal无适用路径，记N/A；check_timing及UCP计数全0。最差setup为M6 pending RAM至地址计算路径，+0.039 ns；最差hold为OOC configureQp输入边界路径，0.000 ns。

## 6. 验证、保留与限制

- 137次功能testcase执行全部通过；36个吞吐scenario通过字节、地址、BE/SOP/EOP、globalSeq及完成计数检查。
- post-fit：36组主要接口、64组generation、24组M7 queue、四QP ordered queue均保留；八个1040×256 payload bank和M6 pending 64×207完整。
- sweep 18,643节点完整展开与原报告一致；不是形式等价证明，未运行post-fit功能仿真。
- 生产BSV哈希与本轮导出RTL一致。导出后仅exporter增加原生FIFO2识别，未改变本轮RTL，见source_revalidation.json。
- Signoff High/waiver全0，但保留FLP-10501 Medium1、CDC-50101 Low30、TMC-20602 Low10、LNT-30010 Low2；更早Reset Release IP等发现未隐藏。
- 未执行Assembler、下载或板级测试；hold 0.000 ns仍无余量。

## 7. Quartus工程与复现

打开 [最终工程rx_core_450mhz.qpf](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/project/rx_core_450mhz.qpf)，确认标题包含 **20261212-100126-r8-sixteen-read-credits**。查看既有结果无需重编译，保留整轮目录。

```bash
export PATH="$HOME/.local/opt/rdma-sim/bin:$PATH"
make -C integrations/rx test-throughput \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc" \
  THROUGHPUT_REFERENCE="$PWD/integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits" \
  THROUGHPUT_LANES=4
```

默认测饱和内部能力；线路对齐测试设置 `RX_BENCH_LINE_GBPS=400`。修改生产RTL后必须重新导出/验证。

## 8. 原始证据

- [最终result.json](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/result.json)
- [功能证据](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/functional_evidence.json) / [保留审计](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/retention_audit/result.json)
- [screen](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/screen/measurements.json) / [100000拍长窗口](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/long/measurements.json) / [线路对齐](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/paced/measurements.json)
- [全工作角summary](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/project/timing_reports/summary.tsv) / [Fitter summary](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/project/output_files/rx_core_450mhz.fit.summary)
- [完整迭代报告](rx-packet-overlap-20261212.md) / [上轮报告](rx-resource-timing-20261212-small-m6.md) / [2026-12-11吞吐基线](rx-sustained-throughput-20261211.md)

本轮已完成并暂停；未启动新的优化轮次，未commit或push。
