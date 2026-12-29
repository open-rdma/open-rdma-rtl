# OpenRDMA-flow RX

> **2026-12-17 历史状态（仅适用于当时的 legacy RX 快照）：M4/M7/M8 修改后的 400 MHz 全工作角 OOC 签核通过。** 最低 Fmax 400.16 MHz，setup +0.001 ns，hold 0.000 ns，余量很小；171 次功能测试执行通过。旧版 440 MHz / 389.61 Gb/s 不适用于本次 RTL。详见[最新资源与时序](report/rx-resource-timing-latest.md)。

RX 使用 M4–M8 五个 unit，由 `integrations/rx/` 连接。各 unit 保留私有 RTL、TB 和测试，但从根级 `shared/` 引用唯一 Common/Tx/Rx 类型与公共 cocotb 基础设施。unit 可在仓库内独立构建，不再支持脱离仓库复制。

> 这是功能 MVP，不等于 400G production 实现。当前 RX 已加入本地实验 `WIRE_MRC_IPV4_ECMP_NO_ICRC` 的 M5/M6 数据平面解析与 admission，但它对所有 MRC opcode 使用 74 字节头，不是标准 MRC continuation framing。ICRC/FCS、真实 PCIe posted-write drain、GPU cache 可见性、散页 GPU MR 或板级 FTile 联调仍未验证。加入 MRC RX 后的 RTL **尚未重新做 Quartus/post-fit 时序签核**；下文 2026-12-17 的 400 MHz 结果只适用于当时的 legacy RX 快照，不能套用到当前 RTL。

## 目录结构

```text
OpenRDMA-flow/
├── shared/bsv/{common,tx,rx}/
├── shared/python/openrdma_flow_tb/rx/
├── m4_rx_packet_buffer/
├── m5_rx_packet_parser/
├── m6_rx_rq_bitmap/
├── m7_rx_dma_placement/
├── m8_rx_ordered_queue/
└── integrations/rx/       RxTop + current TX M2/M3 → RX loopback
```

每个 unit 的 `src/` 只保存模块私有 RTL，`tb/` 与 `cocotb/tests/` 保留本地；Makefile 通过 `shared/make/modules.mk` 和 `bsv-cocotb.mk` 获得路径与通用规则。

## 数据通路

```text
RxWireBeat[4]
  -> Packet Buffer（16 slot/lane，beat-addressed storage）
  -> Packet Parser（4 decoder，Ethernet/IPv4/UDP/BTH/RETH）
  -> RQ Bitmap Manager（4 QP × 16 PSN，atomic receive commit）
  -> DMA Placement（4 packet DMA lane）
  -> per-lane completion FIFO
  -> single Ordered Retire（globalSeq）
  -> DMA watermark / CQE / Ordered Flag Queue
```

| unit | production module | 已实现语义 |
|---|---|---|
| `m4_rx_packet_buffer` | `mkRxPortBuffer` ×4 / `mkRxPacketBuffer` | 四 lane 独立 frame buffer；slot generation；SOF/EOF、prefix BE；物理帧上限 4173B（含实验 MRC 最大头/payload/pad，legacy 逻辑上限仍由 M5 限制为 4138B）；payload read 与显式 release |
| `m5_rx_packet_parser` | `mkRxFrameDecoder` ×4 / `mkRxPacketParser` | legacy Ethernet/IPv4/UDP/BTH/RETH；实验 MRC C6–C9/CA、EV entropy source port、74 字节头与 RETH `ADDR/RKEY/MSGLEN`；WRITE FIRST/MIDDLE/LAST/ONLY；AETH feedback；IPv4 checksum/长度/地址校验；ECN CE |
| `m6_rx_rq_bitmap` | `mkRxRqBitmapManager` | 4 QP × 16-entry bitmap；duplicate/window/PSN wrap；FIRST 前 pending continuation；legacy 与实验 MRC 各自的 PMTU/包数/segment admission；ACK/SACK/NAK；`globalSeq` |
| `m7_rx_dma_placement` | `mkRxDmaLane` ×4 / `mkRxDmaPlacement` | descriptor handshake 后读取 payload；alignment；completion identity；跨 lane 按 `globalSeq` ordered retire |
| `m8_rx_ordered_queue` | `mkRxOrderedQueueManager` | 推进 `dmaAckPsn`；完整消息 CQE；per-QP Ordered Flag FIFO；MR/rkey/alignment/barrier 检查；absolute credit |

`integrations/rx/src/RxTop.bsv` 实例化五个 unit，并连接 Buffer → Parser → RQ → DMA → Ordered Queue，同时合并 release/error 流和 sticky fault。`integrations/rx/` 不持有 `CommonTypes.bsv`、`TxTypes.bsv` 或 `RxTypes.bsv` 副本。

## receive 与 DMA 双水位

- `RxFeedback.ackPsn`：最高连续、已完成 admission 和 receive bitmap commit 的 PSN；packet 接收后即可推进，不等待 DMA。
- `dmaAckPsn(qp)`：最高连续、对应记录已通过 `globalSeq` Ordered Retire 的 PSN；用于 Ordered Flag barrier。

`RxFeedback.sackBase = ackPsn + 1`，`sackBitmap[i]` 只表示 receive commit，不表示 DMA completion。duplicate 和 reject 不分配 `globalSeq`，也不产生 DMA。

Ordered Flag 仍通过 post-parser 语义入口 `RxOrderedFlagIngress` 注入。只有 `dmaAckPsn` 在 24-bit serial number 空间达到 `barrierPsn` 后，队首才能输出 `RxFlagDmaRequest`；外部 adapter 实际接受请求时才返回 absolute `RxOrderedCredit`。

## current TX 兼容边界

`integrations/rx/tb/TestTxRxLoopback.bsv` 直接引用同级 current TX：

```text
../../m2_packet_assembly/src/PacketAssembly.bsv
  -> ../../m3_mrc_tx_scheduler/src/MrcTxScheduler.bsv
  -> wire reinjection
  -> RxTop
```

loopback 覆盖两条数据通路：legacy 用例显式设置 `WIRE_LEGACY_PRIVATE` / `mrcMask=0`；实验 MRC 用例设置 `WIRE_MRC_IPV4_ECMP_NO_ICRC` / `mrcMask=0xF`，用实际 M2/M3 帧按 LAST/MIDDLE/FIRST 乱序注入 M4–M8，逐字节核对 DMA、地址、lane/globalSeq 和 CQE。两者都持续排空 `TxEgressEvent`。旧 `mvp/rx/upstream` 不再参与 active build；原快照和 2026-09-13 验证记录只保存在 `reference/rx-mvp-legacy/` 供追溯。

当前 legacy wire 使用 opcode `0x06/0x07/0x08/0x09`，FIRST/ONLY 带私有顺序 RETH。实验 MRC wire 使用 `0xC6/0xC7/0xC8/0xCA`，解析 EV entropy source port、METH、本地 RETH `ADDR/RKEY/MSGLEN` 和 BTH pad；它不是标准 MRC 54 字节 continuation，也不做 64 路径目的 IP allowlist。

## 共享唯一来源与 preflight

RX 相关唯一来源为：

- `shared/bsv/common/CommonTypes.bsv`；
- `shared/bsv/tx/TxTypes.bsv`；
- `shared/bsv/rx/RxTypes.bsv`；
- `shared/python/openrdma_flow_tb/rx/` 与 `openrdma_flow_tb.cocotb_bsv`。

根级 `make preflight` 检查 package 唯一性、禁止模块镜像、Python import origin、Retx manifest 和 legacy archive checksum。`integrations/rx` 不再维护 `cmp` 副本清单。

## 构建与测试

cocotb 2 需要显式解释器：

```bash
PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python"

# 单个 unit
make -C m4_rx_packet_buffer test SIM=verilator PYTHON=$PYTHON
make -C m6_rx_rq_bitmap test-long SIM=icarus PYTHON=$PYTHON

# RX 全矩阵（在 OpenRDMA-flow 根目录执行）
make preflight
make compile-rx
make verilog-rx
make test-rx SIM=icarus PYTHON=$PYTHON
make test-rx SIM=verilator PYTHON=$PYTHON
make test-rx-long SIM=icarus PYTHON=$PYTHON
make production-rx-verilog
```

当前完整签核的固定用例数见下文，共 171 次 testcase 执行；M6 long 包含固定 seed `0x52444D41` 的 reorder/lane-mix 场景。M6 short 有意跳过该 long-only 用例，runner 允许预期 skip，但不允许真实 failure/error、空结果或全部跳过。`RX_VALIDATION.md` 中早期数量是历史记录。

## 2026-12-17 功能复核及接口契约

- **M4 slot 生命周期**：只由该 slot 尚依赖 payload RAM 的读事务阻止其释放。另一个 slot 的响应被反压，不应阻止无关 slot 的释放和复用；自己的读数据尚未捕获时，即使 buffer 已满也不得复用。新增测试覆盖这两种场景及 stale generation。
- **M7 completion 线性化时刻**：payload EOP 和该包 completion 在同一个上升沿被接受是合法的；更早到达的 premature completion 不能在排队后被追认为合法。使用同拍旁路，不放松 exact globalSeq/epoch/lane 检查或输入 ready。
- **M8 PSN 寿命**：24 位半区间比较不能用于无限期保存的历史 barrier。现在每 QP 跟踪 40 位 PSN wrap epoch，并为已 admission 的 flag 保存 64 位扩展位置；新增一拍 admission 定位阶段。连续 8,388,610 次退休的半区间反例已通过，另有跨完整 PSN 回绕的诊断检查。
- 新 flag 的 24 位 barrier 仍须在 admission 时相对 DMA watermark 的无歧义半区间内；恰好相隔 `2^23` 被拒绝。内部扩展位置也不是无界整数，不声称无条件、无限寿命正确性。
- Ordered Flag 的 round-robin 作用于**已 admission 且 eligible 的队首**，不承诺对尚未 admission 的 ingress token 做固定排序。
- completion 的成功含义仍由 DMA adapter 保证；RTL 的合法握手不等于实际 PCIe/GPU 数据可见性。reset 后须建立新的 lifecycle epoch；没有新增在线 reconfigure。
- 当前仍是功能 MVP，不是标准 RoCE/MRC 全功能 RNIC；ICRC、真实 PCIe/MAC/PHY 和 GPU 可见性尚未验证。没有形式等价证明，MRC RX 改动后也没有新的 post-fit 时序结果。

延迟探针 [measure_latency.py](integrations/rx/tools/measure_latency.py) 只接受已通过的不可变 RTL bundle，逐字节检查 payload，记录 SOF/EOF 接受到 DMA descriptor、首尾 payload、completion 输入和 CQE 的周期数与 min/p50/p99/max。它是单包空载 RX 内部周期模型，**不是 TX-RX 自回环或主机到主机延迟**；输入以最多一拍一个 256-bit beat 提供，没有模拟实际物理线路串行化。

## 当前 400 MHz 时序与验证

选定不可变快照 **20261217-192338-84867e**，完整 production `mkRxTop` / M4–M8，器件 Agilex 7 AGIB027R29A1E2VC，Quartus Pro25.1 Patch0.36。

| 项目 | 当前结果 |
|---|---:|
| 真实签核频率 / SDC 周期 | **400 MHz / 2.500 ns** |
| 最低 Fmax / Restricted Fmax | **400.16 / 400.16 MHz** |
| 最差 setup / hold | **+0.001 / 0.000 ns** |
| 最差 minimum pulse width | +0.648 ns |
| Timing / Design Closure | Pass / Pass |
| Signoff High 违规 / waived | 0 / 0 |
| ALMs / dedicated registers / M20K | 91,101 / 214,594 / 627 |
| Block memory bits / DSP / PLL | 2,247,020 / 0 / 0 |

seed2、`m4-ingress` logic FIFO profile，Fitter 收紧 0.3 ns 至 2.200 ns，最终 STA 恢复真实 2.500 ns；收紧 fitter 不等于获得了 0.3 ns setup 余量。**当前只是在报告精度下合法，不能称为裕量充足，也不能声称达到旧版 440 MHz。** 最差 setup 路径为 M7 waiting-head 到 lane fault 判定；hold 也没有报告精度以上的余量。

- 双仿真器各 M4 12、M5 long8、M6 long18、M7 26、M8 13、RX Top5、loopback1，另有厂商 RAM bundle Icarus5，共 171 次 testcase 执行，全部无 skip 通过。
- 另行通过完整 TX-RX-Retx 的 2 项测试、30 个 expected-fatal 用例、29 项 automation unit test。M6 short 的 17 PASS / 1 个预期 long-only SKIP 不计作 18 项通过。
- 半区间长寿命检查连续退休 8,388,610 次；额外诊断覆盖完整 PSN 回绕、逐消息 CQE 及扩展位置算术。诊断证据留在签核目录，不是板级包流量。
- post-fit 213 组命名状态、36 组主要接口均非零，含新增 slot 读计数和 PSN wrap epoch；八个 1040×256 payload bank 和 M6 pending RAM 保留。这不是形式等价或 post-fit 功能仿真。
- 48 份 BSV 指纹与签核快照一致。签核后仅调整 runner 的 short skip 兼容性、对应 unit fixture 和性能测量默认 reference；已用最终 runner 重新校验全部 171 份 testcase 结果，详见 source_revalidation。
- 全部内部及模块间路径参与签核，没有新增内部 false-path/multicycle。仍有 FLP-10501 Medium1、CDC-50101 Low30、TMC-20602 Low11、LNT-30010 Low1；没有隐藏早期 reset-release 等发现。

[Quartus 工程](integrations/rx/build/timing-iterations/20261217-192338-84867e/project/rx_core_400mhz.qpf) ·
[最终验收](integrations/rx/build/timing-iterations/20261217-192338-84867e/result.json) ·
[全工作角](integrations/rx/build/timing-iterations/20261217-192338-84867e/project/timing_reports/summary.tsv) ·
[源码及保留复核](integrations/rx/build/timing-iterations/20261217-192338-84867e/source_revalidation.json)

从头复现（仿真 C++ 的 `-O0` 不影响 RTL 或 Quartus）：

```bash
export PATH="$HOME/.local/opt/bsc-2025.01.1/bin:$HOME/.local/opt/rdma-sim/bin:$PATH"
MAKEFLAGS='OPT_FAST=-O0 OPT_GLOBAL=-O0' make -C integrations/rx timing-iteration \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc" \
  QUARTUS_FAMILY="Agilex 7" QUARTUS_DEVICE=AGIB027R29A1E2VC \
  QUARTUS_TARGET_MHZ=400 QUARTUS_SEED=2 FIT_MARGIN_NS=0.3 LOGIC_FIFO_PROFILE=m4-ingress
```

这是 registered-boundary OOC 内部时序，不是 MAC/PCIe/板级签核。`resign-timing` 只适用于同一份已验证的不可变 RTL，生产 RTL 修改后必须重新运行完整流程。

## RX 持续吞吐：同为 400 MHz 的 A/B

四 lane/四 QP、WRITE_ONLY、payload 始终 ready、每 lane 100G 起帧预算。legacy 报文再计 24 B FCS/preamble/SFD/IFG，不含 ICRC；理论 payload 预算为 `400×P/(P+94)` Gb/s。以下均为 **payload Gb/s**，不是含帧头的速率，也不是板级吞吐。

| Payload | 旧版 0 拍 | 当前 0 拍 | 同频变化 | 旧版 100 拍 | 当前 100 拍 | 同频变化 |
|---|---:|---:|---:|---:|---:|---:|
| 64 B | 37.238 | 51.200 | +37.49% | 47.391 | 48.184 | +1.67% |
| 256 B | 117.079 | 148.946 | +27.22% | 142.459 | 142.459 | +0.00% |
| 512 B | 181.929 | 218.404 | +20.05% | 192.819 | 211.451 | +9.66% |
| 1500 B | 286.575 | 300.000 | +4.68% | 282.337 | 300.000 | +6.26% |
| 4068 B | 351.809 | 366.660 | +4.22% | 351.778 | 366.660 | +4.23% |

两边均 warmup4000 拍、固定窗口20000 拍，5 种包长×2 种额外 completion 延迟，各 10 个场景；所有提交包最终逐字节、地址、BE/SOP/EOP、identity 和完成计数对账。0 拍额外延迟仍包含一拍 adapter 交接，不是物理零延迟 DMA。当前 256 B/100 拍持平；没有声称所有场景均改善。

4068 B 当前 payload **366.66048 Gb/s**，为 400G 的 **91.67%**、当前 legacy payload 预算上限 390.96588 Gb/s 的 **93.78%**。同一测量窗口的 input frame 速率为 395.2 Gb/s，但 ingress/egress 存在流水滞留，不能把输入帧速率当作已完成 payload 吞吐。两个半窗口 payload 为 366.371/366.950 Gb/s；这里只报告有限窗口结果，未宣称所有包长线速。

M4 解除无关 slot 释放对读和组帧的全局停顿，带来的同频收益可以与时钟收益分离。**不能把本轮说成最高可用性能全面超过旧版**：旧实现 440 MHz 下为 389.61 Gb/s；本轮 400 MHz 为 366.66 Gb/s，降低约 5.89%。本次布局的最低 Fmax 也从历史 443.46 降至 400.16 MHz，但两次 fitter 目标不同，不能仅凭两个实现推导 RTL 的内在最高频率。当前交付强调已复现问题的修复和约 400 MHz 下的利用率。

[旧 RTL 同频数据](integrations/rx/build/throughput-runs/20261217-184933-8bc0a3/measurements.json) ·
[当前数据](integrations/rx/build/throughput-runs/20261217-200824-a4c4d6/measurements.json) ·
[当前 RTL/测试/频率来源](integrations/rx/build/throughput-runs/20261217-200824-a4c4d6/provenance.json) ·
[逐场景匹配校验](integrations/rx/build/timing-iterations/20261217-192338-84867e/throughput_comparison.json)

旧基线只用于正常流量 A/B，其既有测试没有覆盖此次发现的 M7 同拍 completion 和 M8 长寿命缺陷，不能把旧基线称为通过了新增功能覆盖。

```bash
RX_BENCH_LINE_GBPS=400 make -C integrations/rx test-throughput \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc" \
  THROUGHPUT_SIZES=64,256,512,1500,4068 THROUGHPUT_LANES=4 THROUGHPUT_DELAYS=0,100
```

默认 reference 已指向当前 400 MHz 快照；不设置 `RX_BENCH_LINE_GBPS` 时测饱和内部能力。测量频率默认采用通过的签核 target，也可用 `measure_throughput.py --frequency-mhz` 降频，不能超过签核频率。兼容字段 `payload_gbps_at_450mhz` 只是归一化参考，不是 450 MHz 通过证明。

## RX 内部延迟（400 MHz 周期模型）

使用当前已签核 RTL，每种 payload 64 个样本，单包空载、每包之间 32 拍 idle，输入最多一拍一个 256-bit beat；DMA adapter 在 payload EOP 后一拍回 completion，没有额外等待。以下从 **SOF 被接受**到对应输出握手，单位“周期 / ns”，ns 按合法 400 MHz 换算。

| Payload | DMA descriptor | 首个 payload | CQE |
|---|---:|---:|---:|
| 1 B | 29 / 72.5 | 43 / 107.5 | 53 / 132.5 |
| 64 B | 31 / 77.5 | 45 / 112.5 | 56 / 140.0 |
| 256 B | 37 / 92.5 | 51 / 127.5 | 68 / 170.0 |
| 512 B | 45 / 112.5 | 59 / 147.5 | 84 / 210.0 |
| 1500 B | 84 / 210.0 | 98 / 245.0 | 154 / 385.0 |
| 4068 B | 164 / 410.0 | 178 / 445.0 | 315 / 787.5 |

这组确定性、无外部竞争的模型中，同一包长 min=p50=p99=max；不是实际网络 tail-latency 分布或最小物理延迟证明。全部 384 个包逐字节验证，旧 RTL 同为 400 MHz 的匹配测量结果完全一致，未发现空载延迟回退。

[当前原始结果](integrations/rx/build/latency-runs/20261217-200847-3eaffa/measurements.json)还记录 EOF 起点、payload EOP 和 completion 输入时刻；[旧 RTL 同频结果](integrations/rx/build/latency-runs/20261217-193629-890c30/measurements.json)用于 A/B。
**不包括 TX、物理线路串行化、MAC/PHY、PCIe、GPU 或主机软件，不能称为 NIC 自回环延迟。**

```bash
"$HOME/.venvs/rdma-cocotb2/bin/python" integrations/rx/tools/measure_latency.py \
  --reference integrations/rx/build/timing-iterations/20261217-192338-84867e \
  --frequency-mhz 400 --samples 64
```

## DMA adapter 契约

每个唯一 packet 输出一个 `RxDmaWriteRequest` 和若干连续 `RxDmaPayloadBeat`，输入一个回显 `globalSeq/lane/epoch` 的 `RxDmaCompletion`。adapter 可拆分内部 PCIe transaction，但 `success` 必须表示 payload 已达到 Ordered Flag 所需的 ordered placement completion point；不能把 descriptor 入队或普通 posted write 发出当作完成。

## Mellanox / NVIDIA 对比的证据边界

2026-12-17 直接核对的官方资料：

| 项目 | ConnectX-5 Ethernet 官方 product brief | ConnectX-7 官方手册 | 本工程可支持的比较 |
|---|---|---|---|
| 端口速率 | 最高每端口 100GbE，含双端口型号 | 列有单端口 400GbE 型号，例如 MCX75310AAS-NEAT | 本工程是 4×100G 预算的 RX 核周期模型，不是已测得的整卡 400G |
| latency | 标注 750 ns，没有给出可认定为最小自回环延迟的测量边界 | 所核对页面未给出可比的最小自回环延迟 | RX 内部 SOF/EOF→DMA/CQE 与整卡、主机或 GPU 延迟不可直接相减或倍数比较 |
| 核心时钟周期 | 所核对资料未披露 | 所核对资料未披露 | 不能把 PCIe GT/s、SERDES 速率或端口 Gb/s 当作核心 MHz |
| 小消息速率 | 标注 up to 200 million messages/s，非本工程相同条件下实测 | 此处未取得可比实测 | 本工程小包仍有明显气泡，没有证明小包速率优势 |

来源：[ConnectX-5 Ethernet product brief](https://network.nvidia.com/files/doc-2020/pb-connectx-5-en-card.pdf)、[ConnectX-7 adapter manual](https://docs.nvidia.com/networking/display/connectx7vpi)。ConnectX-5 PDF SHA-256：`02c3d3adedb70de67f6f4431f7473618e632f757851d28e124c2a64ec80c3f85`。

本机只读设备清单为 Broadcom BCM57414 25G RDMA 设备，端口均 DOWN；没有实测 Mellanox，也没有调整网络配置。当前能验证的是本工程的内部功能、周期模型，以及相对本工程旧 RTL 的同频改进。FPGA 内直接注入并直接消费数据、绕过主机软件和 PCIe 的场景可独立量化，但**尚不能据此宣称比同速率 Mellanox 整卡更快**。

## 已知限制

- Packet Buffer payload 已使用八个 banked M20K（四 lane 的 even/odd bank），尚无真实板级 FTile 联调。
- RQ state owner 每次只提交一个 candidate，pending resolver 与 ingress 调度尚未优化到四 lane line-rate。
- 每个 DMA lane 最多16个有界包上下文；已完成payload的年轻owner可先到completion，exact owner表记录结果，retire仍按globalSeq有序；极长延迟或拥塞时仍反压。
- ACK/SACK/NAK 目前是 NIC 内部事件，尚未编码成网络控制包。
- Ordered Queue 使用固定 cursor 的 per-QP round-robin。
- sticky fault 需要 reset 建立新 epoch；尚无在线 stop/drain/reconfigure。
- 已验证整条 RX 的 Quartus OOC P&R（见上节），尚未验证板级时序、真实 FTile/PCIe/GPU、ICRC/FCS、标准 RoCE/MRC 互操作、IOMMU/ATS 或形式验证。
