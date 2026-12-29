# RX M4–M8 最新资源与时序：小包优化与大包保留

验证日期：2026-12-12。面向复核 RX 功能、吞吐与 Quartus 时序的 RTL/FPGA 工程人员。

## 1. 结论

**已提高256/512 B小包吞吐，保持已测大包吞吐，并重新通过450 MHz全工作角OOC时序。**

- 最终轮次：**20261212-010922-small-physical-s2-m300**，seed2，Fitter收紧0.3 ns。
- Fmax / Restricted Fmax最低均为 **462.96 MHz**。
- 全工作角最差setup **+0.062 ns**、hold **+0.001 ns**，最小脉宽 **+0.370 ns**。
- Timing Closure、Design Closure、Signoff High及约束完整性门禁全部通过。
- +0.3 ns setup目标仍未达到，短差 **0.238 ns**。
- 同一RTL的整链持续仿真：256 B从54.23升至 **92.16 Gb/s**，512 B从108.42升至 **184.32 Gb/s**，约提升 **70%**；1500 B及4068 B已测场景保持不变。

这是**按450 MHz换算的RTL仿真吞吐及OOC内部时序**，不是板级测频、MAC物理线速、PCIe/GPU实测或完整TX+RX+Retx签核。

## 2. 小包优化与大包回归

M6只为满足以下条件的消息使用缩短路径：FIRST+LAST、payload/message长度一致且1..512 B、合法PMTU/rkey/权限、PSN恰为ACK+1、无活动消息上下文、receive bitmap与全局pending均为空。其余情况保持原通用路径。

地址翻译、完整MR边界检查、64-bit exclusive-end溢出检查保留，状态及admitted/feedback仍在原commit规则中原子发布。没有增加包级并行，没有减少公开FIFO深度，也没有修改M7数据流水。

四lane/四QP、每包一条WRITE_ONLY消息、payload下游始终ready，单元格为payload Gb/s：

| payload | 原版本0拍delay | 新版本0拍delay | 新版本20拍delay | 新版本100拍delay |
|---|---:|---:|---:|---:|
| 256 B | 54.2304 | **92.1600** | 81.9014 | 29.4912 |
| 512 B | 108.4205 | **184.3200** | 136.5408 | 54.9274 |
| 1500 B | 313.0394 | **313.0394** | 242.6494 | 128.2277 |
| 4068 B | 366.1200 | **366.1200** | 325.4890 | 225.3622 |

主矩阵：warmup4000拍、固定测量20000拍，12组；另有warmup10000拍、测量100000拍的6组复核。长窗口结果：

| payload | completion额外0拍 | 额外100拍 |
|---|---:|---:|
| 256 B | **92.1600 Gb/s** | 29.4912 Gb/s |
| 512 B | **184.3200 Gb/s** | 55.0322 Gb/s |
| 4068 B | **366.1200 Gb/s** | 225.2690 Gb/s |

小包0delay包率从约26.46增至 **45 Mpps**。慢completion时仍受M7单packet active限制，不保证这类场景也提升。512 B/100delay主窗口的微小差异在长窗口未表现为实质回退。

本轮未测混合包长、共享QP、乱序丢包、真实MAC节拍和真实PCIe/GPU；“大包保留”仅指已测相同工作负载。详细基线口径见 [2026-12-11吞吐报告](rx-sustained-throughput-20261211.md)。输入暂存缓存不算完成带宽，速率只按输出实际握手的有效字节计算。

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

周期按1 ps精度向下量化，不放宽450 MHz。Fitter后切回2.222 ns生成真实STA/GUI报告。只有virtual input至首级寄存器、末级寄存器至virtual output被排除；内部及模块间路径没有新增false-path或multicycle放宽。

## 4. Fitter资源

| 资源 | 原气泡优化版 | 当前小包优化版 | 变化 |
|---|---:|---:|---:|
| ALMs | 70,036 | **71,016（8%）** | +980 |
| Dedicated logic registers | 176,495 | **171,442** | −5,053 |
| M20K | 707 | **707（5%）** | 0 |
| Block memory bits | 2,234,604 | **2,234,604** | 0 |
| DSP / PLL | 0 / 0 | **0 / 0** | 0 |

数值包含外层5585位测量寄存器、虚拟引脚及retiming/物理复制开销。寄存器下降包含物理实现变化，不等于减少功能；不得简单用ALM虚拟引脚占用相减来报告精确core-only成本。

## 5. 全工作角时序

all_internal及core_internal均通过，Slack单位ns：

| 工作角 | Fmax MHz | Restricted MHz | Setup | Hold | Min pulse width |
|---|---:|---:|---:|---:|---:|
| Slow vid2 100C Model | 462.96 | 462.96 | 0.062 | 0.031 | 0.370 |
| Slow vid2b 100C Model | 463.61 | 463.61 | 0.065 | 0.033 | 0.370 |
| Fast vid2a 0C Model | 598.09 | 598.09 | 0.550 | 0.001 | 0.676 |
| Fast vid2a 100C Model | 541.71 | 541.71 | 0.376 | 0.004 | 0.643 |
| Fast vid2 100C Model | 536.77 | 536.77 | 0.359 | 0.003 | 0.641 |

Recovery/removal无适用路径，记N/A；不宣称其有正数余量。check_timing及UCP检查计数全0。

最差setup位于M7 lane2的readTokens控制至payload完成控制路径，+0.062 ns；最差hold位于M4 lane0 inQ输出寄存器路径，+0.001 ns。精确起止点在机器结果paths及逐角报告中。

## 6. 真实编译轮次

| 轮次 | 最低Fmax | 最差setup | 结论 |
|---|---:|---:|---|
| 20261212-002107-e776bd，seed2/收紧0.15 | 442.67 MHz | −0.037 ns | 功能/性能通过，时序失败，未采用 |
| 20261212-010922-small-physical-s1-m150 | 445.04 MHz | −0.025 ns | 时序失败，未采用 |
| **20261212-010922-small-physical-s2-m300** | **462.96 MHz** | **+0.062 ns** | **最终选定，全部门禁通过** |

物理对照使用相同源码/RTL哈希，复用当前优化RTL的功能与性能证据，不是复用旧版本测试。原驱动因GCC16 loopback编译极慢而停止，改用同一generated C++的GCC11/-O0完成loopback；Quartus另外启动seed2对照，所有过程和失败结果保留。另一个较早启动在修正边界测试前被中止，不计作完成的物理轮次。

## 7. 功能及保留检查

- 两种模拟器：M4各10、M6 long各17、M7各11、M8各13、RX Top各5、loopback各1；厂商RAM bundle Icarus5，共 **119次testcase执行**，零failure/error/skipped。
- 新M6测试包含32个小包地址/物理溢出边界case；既有回归包括乱序、pending、PMTU、最大长度、反馈满时原子commit及reset。
- 仲裁穷举22,528组，radix-4商/余数2,228,224组；自动化23项、preflight、diff检查通过。
- 12组主矩阵和6组长窗口均校验逐字节payload、地址、BE/SOP/EOP、globalSeq以及完成/feedback/retire计数；它们是两个benchmark testcase中的18个scenario，不混称18个独立cocotb testcase。
- 最终实现post-fit复核：36组主要接口有有效路径、64组generation、M7的24组队列、四QP ordered queue均保留。
- 八个payload bank均为1040×256，合计208 M20K；M6 pending逻辑64×217、死字段优化后物理64×207，6 M20K。
- 正常sweep14,229节点，完整展开统计与原报告一致；这不是零裁剪，也不是形式等价证明。
- 当前243个RX范围文件与导出RTL指纹一致；16个局部FIFO的logic类型映射可逆。

## 8. 尚未解决的边界

M6仍为全局单事务，M7仍为每lane单packet active；新路径不覆盖所有小包消息/状态，不能保证任意负载70%提升。没有post-fit功能仿真或形式等价，没有Assembler/下载/板级测量。

Signoff High违规/waiver全0，Design Closure为Pass，但仍有FLP-10501 Medium1，CDC-50101 Low30、TMC-20602 Low8、LNT-30010 Low1。更早阶段的RES-10204 High1（Reset Release IP）与RES-30134 Medium5000+仍在earlier_stage_findings，没有隐藏或waiver。上板必须补实际时钟/引脚、复位释放、CDC、I/O delay及PCIe/GPU验证。

## 9. Quartus工程与复现

打开 [最终工程rx_core_450mhz.qpf](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/project/rx_core_450mhz.qpf)，确认窗口标题包含 **20261212-010922-small-physical-s2-m300**；查看Fitter Summary、Timing Analyzer五个工作角及Design Closure，不要刷新旧工程误判。

```bash
export PATH="$HOME/.local/opt/rdma-sim/bin:$PATH"
make -C integrations/rx timing-iteration \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc" \
  QUARTUS_FAMILY="Agilex 7" QUARTUS_DEVICE=AGIB027R29A1E2VC \
  QUARTUS_TARGET_MHZ=450 QUARTUS_SEED=2 \
  SETUP_MARGIN_NS=0.3 FIT_MARGIN_NS=0.3 LOGIC_FIFO_PROFILE=rx-control
```

吞吐复现必须显式指定新bundle；Make默认仍固定在旧基线，避免悄悄改变历史测试：

```bash
make -C integrations/rx test-throughput \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc" \
  THROUGHPUT_REFERENCE="$PWD/integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300" \
  THROUGHPUT_LANES=4
```

这会重新执行吞吐矩阵；本轮最终物理对照未冒充重跑。完整timing-iteration入口仍可能遇到当前GCC16大C++文件编译缓慢，应区分工具链耗时和RTL失败。

## 10. 原始证据

- [最终result.json](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/result.json)：全门禁、功能/性能复用来源、哈希及验收边界。
- [timing_config.json](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/project/timing_config.json)：seed2、fit1.922/signoff2.222 ns。
- [Fitter summary](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/project/output_files/rx_core_450mhz.fit.summary) / [完整报告](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/project/output_files/rx_core_450mhz.fit.rpt)。
- [STA报告](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/project/output_files/rx_core_450mhz.sta.rpt) / [全工作角summary](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/project/timing_reports/summary.tsv)。
- [Signoff Design Assistant](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/project/output_files/rx_core_450mhz.tq.drc.signoff.rpt)。
- [主矩阵](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/throughput-evidence/throughput-validation/measurements.json) / [长窗口](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/throughput-evidence/throughput-long/measurements.json)。
- [功能来源及XML哈希](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/functional_evidence.json)。
- [保留审计](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/retention_audit/result.json)、[sweep展开](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/retention_audit/sweep_removals.csv)、[RAM清单](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/retention_audit/ram_inventory.tsv)。
- [source_hashes](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/source_hashes.json) / [RTL manifest](../integrations/rx/build/timing-iterations/20261212-010922-small-physical-s2-m300/rtl/manifest.json)。
- [旧气泡版资源时序报告](rx-resource-timing-20261210.md) / [小包优化前持续吞吐基线](rx-sustained-throughput-20261211.md)。

原始数据库/日志在build下，删除build会丢失；Markdown不能替代JSON、XML和Quartus证据。
