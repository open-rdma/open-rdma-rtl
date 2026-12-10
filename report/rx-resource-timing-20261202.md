# RX 450 MHz 气泡优化前结果（历史摘要）

验证日期：2026-12-02。此文件是优化前结果的历史摘要，不是当前最新报告；当前结果见 [最新报告](rx-resource-timing-latest.md)。

- 选定轮次：`20261202-022148-physical-e283d0`，seed 1，Fitter 收紧 0.15 ns，实际签核 2.222 ns。
- 最低 Fmax / Restricted Fmax：471.92 / 471.92 MHz。
- 最差 setup / hold：+0.103 / +0.001 ns；最小脉宽 +0.370 ns。
- Design Closure、Timing Closure、Signoff High 门禁通过；CDC-50006/50007 为 0。
- Fitter：67,741 ALMs、166,267 寄存器、2,233,100 block memory bits、699 M20K、0 DSP、0 PLL。
- 功能证据：11 组、83 次 testcase 执行，全部通过；物理对照复用同一哈希 RTL 的测试 XML。
- 限制：OOC 内部时序，不是板级签核；+0.3 ns setup 目标未达到，短差 0.197 ns。

原始机器结果：[result.json](../integrations/rx/build/timing-iterations/20261202-022148-physical-e283d0/result.json)。
