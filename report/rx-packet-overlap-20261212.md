# RX 包间流水与带宽利用率迭代报告

> **历史报告，非当前验收结果。** 旧r8候选已superseded。2026-12-13当前候选功能141/141通过，但450 MHz时序失败（setup -0.431 ns，最低Fmax 376.93 MHz），本轮已停止。以下旧带宽数字不能归给当前RTL；最新状态见[本轮结束报告](rx-round-stop-20261213.md)。

验证日期：2026-12-12。面向评估 RDMA RX 架构、带宽和 Quartus 时序的 RTL/FPGA 工程人员。

## 1. 本轮结论

本轮完成 M6 独立 QP admission 流水与 M7 有界包间重叠，并按“450 MHz + 全工作角时序合法”约束筛选。最佳候选：

- 轮次：**`20261212-100126-r8-sixteen-read-credits`**。
- 450 MHz 全工作角、Signoff High、CDC、GUI Design Closure 通过；最低 Fmax **458.09 MHz**，最差 setup **+0.039 ns**、hold **0.000 ns**。
- M6 四 QP 持续 admission 启动间隔由 **10 拍/包降至 2 拍/包**。
- M7 将 payload streaming 与 completion/retire 所有权分离，每 lane 最多 **16 个有界包上下文**，read metadata credit **16**；下一包可在旧包等待 completion 时继续发送。
- 137 次功能 testcase 执行全部通过；另有 36 个吞吐 scenario 的 payload/身份/完成计数检查通过。

**仍未达到所有包长的理论上限。** 线路节拍对齐、无额外 completion 延迟时，4068 B payload 达到 390.70 Gb/s，约为当前报文预算上限的 **99.93%**；256/512/1500 B 分别达到理论上限的约 **54.80% / 70.39% / 89.66%**。

连续第 9、10、11 轮优化在相同 12 个性能场景上均无进一步吞吐提升，满足用户设定的“连续三轮提升空间小于 2%”停止条件。此后停止增加优化方案，只完成本轮验证与报告。

> 所有带宽均为 RTL 模型按 450 MHz 换算，不是板级测量。饱和内部总线结果可超过 400G；线路对齐测试才与名义 400G 比较。未实现或验证真实 MAC、PCIe posted-write drain、GPU 可见性、ICRC/FCS 及标准 RoCE 互操作。

## 2. 实现了什么

### M6：独立 QP 状态流水

- 将 QPN 查找到独立 decode stage，与前一包 classify 重叠。
- 小包 eligibility 仍要求顺序 FIRST+LAST、1..512 B、长度一致、合法 PMTU/rkey/权限、无活动上下文、无 pending 冲突。
- 每 QP reservation 保持到原子 commit；同一 QP 不允许重叠 snapshot。不同 QP 的地址计算和输出准备可以同时在途。
- 全局 general transaction / pending scan 与 small pipeline 的全局序列、状态更新保持互斥，避免 stale snapshot 覆盖或 globalSeq 乱序。
- 大包、多包消息、乱序和异常仍走原通用路径；没有删除状态检查或原子提交。

### M7：有界包间重叠

- payload streaming owner 在最终 payload 握手后，将上下文交给独立 completion owner；下一包可提前开始。
- 每 lane 16 个 completion context，配合 16 个 read metadata credit；公开队列深度未缩小，所有缓冲有界。
- descriptor 发布与包交接重叠；checked read token 直接进入 emission stage；ordered-retire 的 selection/capture 与 commit 重叠。
- 完整保留 globalSeq 四段比较、epoch/lane/success 校验、tag/wordIndex/valid 校验、fail-stop、单次 release 及 reset 隔离。
- completion 输入按 lane descriptor 顺序接受；更早 completion 不能越过被 retire 阻塞的旧 owner。
- 故障时只释放已经安全处理的 owner；仍有未完成 RAM read 的后续 owner 保持 pin 住，等待 reset，避免 slot 提前复用。
- 原实现只有单 packet active，本轮改为多上下文，但仍有界；极大 DMA 延迟、全系统拥塞时仍会反压。

## 3. 测量方法

与上轮一致：四 lane、四 QP、每包一条 WRITE_ONLY 消息、独立参考 payload、逐字节校验、所有发送包最终与 DMA completion/CQE/feedback/retire 对账。启用 lane 都尽量每拍发送一个 256-bit beat，不人为制造输入气泡。

### 3.1 饱和内部总线测试

用于测 RTL 服务能力：无 MAC 节拍限制，不含 preamble/SFD/FCS/IFG，但报文模型本身含 legacy Ethernet/IPv4/UDP/BTH/RETH。因为四路 × 256 bit × 450 MHz = 460.8 Gb/s，结果超过 400G 不代表物理线路超过 400G。

- 首轮 screen：warmup 4000 拍，固定窗口 10000 拍。
- 长窗口复核：warmup 4000 拍，固定窗口 **100000 拍**（约 222.22 μs）。
- completion 额外延迟：0 / 100 拍；另有早期候选的 20 拍数据，但最终统一比较使用 0 / 100 拍。

### 3.2 线路节拍对齐测试

每 lane 名义 100 Gb/s，450 MHz 下每 wire byte 为 9/250 cycle；对 legacy frame 长度加 24 B（FCS4 + preamble/SFD8 + IFG12）计算下一包最早启动时刻。该模型用于区分“内部能力超过线路预算”和“实际持续满线路”，不代表真实 MAC 已实现。

固定测量窗口 20000 拍，无额外 completion 延迟及 100 拍延迟均测。未加入 ICRC；若未来增加 4 B ICRC，相同 pacing 下有效 payload 会略降。

## 4. 最终性能结果

### 4.1 线路节拍对齐：相对理论报文预算

当前 legacy 单包报文预算：payload `P` + 94 B。无 VLAN/重传/控制流量时，理论 payload 上限为 `400×P/(P+94)` Gb/s。

| payload | 理论 payload 上限 | 线路对齐，0拍delay | 上限达成率 | 线路对齐，100拍delay | 上限达成率 |
|---|---:|---:|---:|---:|---:|
| 64 B | 162.03 Gb/s | 54.22 Gb/s | **33.47%** | 61.45 Gb/s | 37.93% |
| 128 B | 230.63 Gb/s | 97.00 Gb/s | **42.06%** | 108.41 Gb/s | 47.00% |
| 256 B | 292.57 Gb/s | 160.32 Gb/s | **54.80%** | 175.59 Gb/s | 60.02% |
| 512 B | 337.95 Gb/s | 237.89 Gb/s | **70.39%** | 225.19 Gb/s | 66.63% |
| 1500 B | 376.41 Gb/s | 337.50 Gb/s | **89.66%** | 327.27 Gb/s | 86.94% |
| 4068 B | 390.97 Gb/s | **390.70 Gb/s** | **99.93%** | 390.72 Gb/s | 99.94% |

100 拍延迟下 4068 B 几乎不受影响，说明本轮包间重叠已有效隐藏大包 completion 等待；小包仍有明显提升空间。256/512 B 的持续包率分别约 **62.63 / 116.40 Mpps**，已不再是旧 M6 的 45 Mpps 上限；但 pacing 下有效吞吐仍受其他包间开销限制，不能只用单一包率上限推断整链成绩。

### 4.2 长窗口饱和内部总线

| payload | 0拍delay Gb/s | 100拍delay Gb/s | 0拍前半段/后半段 |
|---|---:|---:|---:|
| 64 B | 54.213 | 61.443 | 54.211 / 54.215 |
| 128 B | 97.015 | 108.419 | 97.008 / 97.021 |
| 256 B | 160.285 | 175.540 | 160.285 / 160.285 |
| 512 B | 237.826 | 225.102 | 237.821 / 237.830 |
| 1500 B | 337.500 | 327.271 | 337.500 / 337.500 |
| 4068 B | 409.639 | 401.229 | 409.594 / 409.685 |

饱和值大于线路对齐值是因为输入可短时以内部总线峰值灌入；**最终有效带宽以线路对齐测量为准**，不能把 409.64 Gb/s 称为物理 400G 线路吞吐。

### 4.3 相对上一轮已验收版本

上一轮：`20261212-010922-small-physical-s2-m300`。同为四 lane、WRITE_ONLY、saturation；上一轮256/512/1500 B采用已验证20000拍窗口，4068 B采用100000拍窗口。本轮统一列出100000拍长窗口，短窗口差异已另测并确认稳定。

| payload | 上一轮 | 本轮长窗口 | 变化 |
|---|---:|---:|---:|
| 256 B | 92.16 Gb/s | **160.28 Gb/s** | **+73.9%** |
| 512 B | 184.32 Gb/s | **237.83 Gb/s** | **+29.0%** |
| 1500 B | 313.04 Gb/s | **337.50 Gb/s** | **+7.8%** |
| 4068 B | 366.12 Gb/s | **409.64 Gb/s** | **+11.9%** |

上一轮 100 拍 delay 下 4068 B 为 225.27 Gb/s，本轮为 401.23 Gb/s，说明大包慢 completion 场景改善尤为明显。

## 5. 停止条件与迭代记录

第 8 轮获得最佳综合性能；第 9～11 轮分别尝试 lookup buffer、更多 read credit / 较少 packet owner、更大 lookup buffer，12 个标准场景的最大增益均为 **0%**。因此停止继续扩展优化。

| 轮次 | 主要变化 | 标准12场景最大提升 | 450 MHz 结果 |
|---|---|---:|---|
| 1 | M6 QP pipeline + M7 两包重叠 | 基线 | −0.002 ns，未通过 |
| 2 | descriptor/handoff 重叠 | 1.25% | +0.024 ns，通过 |
| 3 | checked-read/emission 合并 | 5.80% | +0.073 ns，通过 |
| 4 | ordered-retire selection/commit 重叠 | 0% | 已编译 |
| 5 | 4 个 completion owner | 100%（100拍小包场景） | −0.013 ns，未通过 |
| 6 | 8 个 owner | 94.60%（100拍64B场景） | −0.022 ns，未通过 |
| 7 | 16 个 owner | 0% | 已导出，未作为最终签核 |
| **8** | **16 owner + 16 read credit** | **大包约10.46%** | **+0.039 ns，通过，最终选定** |
| 9 | M6 lookup 4-entry buffer | 0% | 未继续物理编译 |
| 10 | 32 read credit + 8 owner | 0% | 未继续物理编译 |
| 11 | M6 lookup 8-entry buffer | 0% | 未继续物理编译 |

平台期证据：[plateau-evidence.json](../integrations/rx/build/throughput-iterations/plateau-evidence.json)。

## 6. 450 MHz 时序与资源

| 验收项 | 最终结果 |
|---|---|
| 实际签核周期 | 2.222 ns |
| Fitter 周期 | 1.922 ns（收紧0.3 ns），seed 2 |
| 最低 Fmax / Restricted Fmax | **458.09 / 458.09 MHz** |
| 最差 Setup | **+0.039 ns** |
| 最差 Hold | **0.000 ns** |
| 最差 Minimum Pulse Width | **+0.370 ns** |
| Timing / Design Closure | **Pass / Pass** |
| Signoff High / waived | **0 / 0** |
| CDC-50006 / CDC-50007 | **0 / 0** |
| check_timing / UCP | 全部计数 0 |
| ALMs | **72,525（8%）** |
| Dedicated logic registers | **191,814** |
| M20K | **731（6%）** |
| Block memory bits | **2,249,100** |
| DSP / PLL | 0 / 0 |

相对上一轮，ALM +1,509、寄存器 +20,372、M20K +24。主要来自多 QP 控制流水、16 个包上下文和额外 read credit；这些数值含 OOC 边界、virtual pin、retiming 与物理复制开销。

全工作角：

| 工作角 | Fmax MHz | Setup ns | Hold ns | Min pulse ns |
|---|---:|---:|---:|---:|
| Slow vid2 100°C | 458.09 | +0.039 | +0.016 | +0.370 |
| Slow vid2b 100°C | 458.72 | +0.042 | +0.020 | +0.370 |
| Fast vid2a 0°C | 601.68 | +0.560 | 0.000 | +0.668 |
| Fast vid2a 100°C | 545.85 | +0.390 | +0.001 | +0.635 |
| Fast vid2 100°C | 539.96 | +0.370 | 0.000 | +0.633 |

仍非板级签核。Signoff 保留 FLP-10501 Medium1、CDC-50101 Low30、TMC-20602 Low10、LNT-30010 Low2；更早阶段 Reset Release IP 等发现仍保留。最差 hold 为报告精度下的 0.000 ns。

## 7. 功能与逻辑保留

- 两种模拟器：M4各10、M6各18、M7各19、M8各13、RX Top各5、loopback各1；厂商 RAM bundle Icarus5，共 **136次 testcase 执行**，零 failure/error/skipped。
- 新增覆盖：四 QP 饱和/反压、多包在首 completion 前发送、16-context 上限、旧包 retire 与年轻 payload stall 并发、满 release/completed queue 恢复、globalSeq/epoch/lane/status/顺序错误、坏 read、unexpected/duplicate completion、reset 丢弃多上下文。
- 新增 M6 32 个小包地址/物理溢出边界 case；既有 PMTU、pending、乱序、PSN wrap、feedback 满时原子 commit 等回归保留。
- radix-4 商/余数 2,228,224 组、仲裁 22,528 组、自动化 23 项、preflight、diff check 均通过。
- 36 个吞吐 scenario 均完成字节、地址、BE/SOP/EOP、globalSeq 和完成计数检查。
- post-fit：36 组主要接口、64 组 generation、24 组 M7 queue、四 QP ordered queue 均非零；八个 payload bank 1040×256、M6 pending 64×207 保留。
- sweep 18,643 个节点完整展开与原报告一致；这是正常综合裁剪，不是形式等价证明。
- 最终物理候选的 243 个 RX 范围输入中，唯一后续变化是 exporter 增加对原生 FIFO2 completion queue 的识别；没有改变本轮已导出的 RTL。生产 BSV 哈希保持不变，另存 `source_revalidation.json`。
- 未运行 post-fit 功能仿真或形式等价。

## 8. Quartus 工程与复现

打开 [最终工程 rx_core_450mhz.qpf](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/project/rx_core_450mhz.qpf)，确认标题包含 `20261212-100126-r8-sixteen-read-credits`。

```bash
export PATH="$HOME/.local/opt/rdma-sim/bin:$PATH"
make -C integrations/rx test-throughput \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc" \
  THROUGHPUT_REFERENCE="$PWD/integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits" \
  THROUGHPUT_LANES=4
```

线路对齐测试需额外设置 `RX_BENCH_LINE_GBPS=400`；默认 `test-throughput` 不设置该变量，测的是饱和内部能力。修改生产 RTL 后必须重新导出并验证，不能拿旧 bundle 结果归给新版本。

## 9. 原始证据

- [最终 result.json](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/result.json)
- [137项功能证据](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/functional_evidence.json)
- [饱和 screen](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/screen/measurements.json)
- [100000拍长窗口](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/long/measurements.json)
- [线路节拍对齐](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/paced/measurements.json)
- [保留审计](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/retention_audit/result.json)
- [后续 exporter 变化复核](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/source_revalidation.json)
- [全工作角时序](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/project/timing_reports/summary.tsv)
- [Fitter summary](../integrations/rx/build/throughput-iterations/20261212-100126-r8-sixteen-read-credits/project/output_files/rx_core_450mhz.fit.summary)

本轮已按要求完成并暂停，不启动新的优化轮次。
