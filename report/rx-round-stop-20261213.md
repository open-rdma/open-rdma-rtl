# RX 当前轮次结束报告（已停止）

日期：2026-12-13。轮次：`20261213-004609-472859`。

## 结论

**当前轮次已结束并按用户要求停止。功能回归通过，但 450 MHz 时序验收失败；本候选未被接受。没有继续修改 RTL 或启动下一轮。**

| 验收项 | 本轮结果 |
|---|---|
| 完整生产 RX | M4–M8，mkRxTop，registered-boundary OOC |
| 器件 | Agilex 7 AGIB027R29A1E2VC |
| Quartus | Pro 25.1 Build 129 Patch 0.36 |
| 目标 / 签核周期 | 450 MHz / 2.222 ns |
| Fitter周期 / seed | 1.922 ns / 2 |
| 综合与布局布线 | Fitter Successful，不等于时序通过 |
| 功能 testcase 执行 | 141/141 通过，零 failure/error/skipped |
| 最低 Fmax / Restricted Fmax | 376.93 / 376.93 MHz |
| 最差 setup | **-0.431 ns（失败）** |
| 最差 hold | +0.003 ns |
| 最差最小脉宽 | +0.370 ns |
| Timing Closure / Design Closure | Fail / Fail |
| +0.3 ns setup 余量目标 | 未达到 |
| 本轮吞吐测量 | 未运行，时序门禁失败后自动停止 |
| 本轮 post-fit 保留审计 | 未运行，时序门禁失败后自动停止 |

不能把本轮称为 450 MHz 合法实现，也不能使用旧轮次的带宽数字替代本轮测量。Fmax 是当前约束下的 STA 报告值，不是实际板级运行频率。

## 全工作角时序

Fmax 单位 MHz，setup/hold 单位 ns。all_internal 和 core_internal 均被检查。

| 工作角 | Fmax / Restricted Fmax | Setup | Hold |
|---|---:|---:|---:|
| Slow vid2 100C Model | 376.93 | -0.431 | 0.034 |
| Slow vid2b 100C Model | 377.36 | -0.428 | 0.039 |
| Fast vid2a 0C Model | 484.26 | 0.157 | 0.003 |
| Fast vid2a 100C Model | 442.87 | -0.036 | 0.004 |
| Fast vid2 100C Model | 441.70 | -0.042 | 0.003 |

最差路径端点：

- 起点：`dut|dma_lanes_0|payloadDone~DUPLICATE`。
- 终点：`dut|dma_lanes_0|checkedReads|data0_reg[0]`。
- Slow vid2 100C：setup -0.431 ns；Slow vid2b 100C：-0.428 ns。
- Fast 100C 工作角另有 M7 `failed` 到 M6 `window_ingressQ` 的负 slack。

这里记录实际报告端点，不把尚未验证的修复设想当成结论。内部路径没有为通过时序而新增 false-path/multicycle 放宽。

## 已完成验证

两种仿真器分别执行 M4 10、M6 18、M7 21、M8 13、RX Top 5、TX→RX loopback 1 个 testcase；另有厂商 RAM 导出 bundle 的 Icarus 5 个 testcase，总计 141 次执行。

preflight、22,528 组仲裁穷举、2,228,224 组 radix-4 商/余数参考验证均通过。会话中断后核对了源码与导出 RTL 哈希，补跑被中断的 Icarus 集成测试，再完成本轮 Quartus。

功能通过不代表穷尽所有并发情况或形式等价。新增测试覆盖同 lane younger-first completion、foreign-lane 序号落在本 lane 数值范围内、deferred completion 重复等情况。

Signoff 报告的 High violation/waiver 为零，但 Design Closure 仍因时序失败而失败。仍有 Medium/Low findings；更早 elaborated 阶段的 RES-10204 High 1 项保留在原始证据中，并非整个工程所有阶段都已零告警。未运行板级测试或 post-fit 功能仿真。

## 本轮资源

| 资源 | Fitter结果 |
|---|---:|
| ALMs | 80,551（约9%） |
| Dedicated logic registers | 177,211 |
| RAM blocks / M20K | 771（约6%） |
| Block memory bits | 2,245,436 |
| DSP / PLL | 0 / 0 |

这些数值包含 OOC 边界、virtual pins 及物理优化开销，不能直接等同于纯核心资源。

## 历史结果与暂停范围

旧 r8 `20261212-100126-r8-sixteen-read-credits` 已标记 superseded；其时序及带宽数字仅作为历史记录，不是当前正确性修复版的验收结果。此前连续第9、10、11轮的性能平台期证据不等于当前候选已达到全包长理论上限。

本轮 60 个计划吞吐场景及 post-fit 结构保留审计未执行，原因是时序门禁失败，而不是测量通过。保留当前 RTL、失败工程和原始报告，不回退、不新增优化轮次；未 commit 或 push。

## 原始证据

- [result.json](../integrations/rx/build/throughput-iterations/20261213-004609-472859/result.json)
- [acceptance.json（timing_failed / paused）](../integrations/rx/build/throughput-iterations/20261213-004609-472859/acceptance.json)
- [141次功能执行证据](../integrations/rx/build/throughput-iterations/20261213-004609-472859/functional_evidence.json)
- [全工作角时序汇总](../integrations/rx/build/throughput-iterations/20261213-004609-472859/project/timing_reports/summary.tsv)
- [最差内部setup路径](../integrations/rx/build/throughput-iterations/20261213-004609-472859/project/timing_reports/corner_1_core_internal_setup.rpt)
- [Fitter summary](../integrations/rx/build/throughput-iterations/20261213-004609-472859/project/output_files/rx_core_450mhz.fit.summary)
- [本轮Quartus工程](../integrations/rx/build/throughput-iterations/20261213-004609-472859/project/rx_core_450mhz.qpf)
