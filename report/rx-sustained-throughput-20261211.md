# RX M4–M8 持续吞吐率测量报告

测量日期：2026-12-11。面向复核 RDMA RX 带宽、气泡与架构瓶颈的 RTL/FPGA 工程人员。

## 1. 结论

**本次已测量整条 RX，而不是只测 M7 局部流水。** 使用已通过 450 MHz 时序的生产 RTL bundle、Icarus 12.0 和 Altera RAM 功能模型，以真实接口握手计数字节，并检查输出 payload 内容、包数及完成事件。

四 lane、四 QP、每个包为一条 WRITE_ONLY 消息、下游 payload 始终 ready、completion 无额外延迟时：

| 每包 payload | 持续 payload 带宽（按450 MHz换算） | payload / 名义400G |
|---|---:|---:|
| 256 B | **54.2304 Gb/s** | **13.5576%** |
| 512 B | **108.4205 Gb/s** | **27.1051%** |
| 1500 B | **313.0394 Gb/s** | **78.2599%** |
| 4068 B | **366.1200 Gb/s** | **91.5300%** |

**这些是 RTL 仿真测量按450 MHz换算，不是板级/网卡实测，不是 MAC 物理线路利用率。** “payload /400G”以用户关心的名义400 Gb/s为比较分母，不含任何头部开销修正。

当前设计大包已能获得较高带宽，但小包和慢 completion 下利用率明显降低。不能据此宣称“所有包长400G线速”，也不能把 M7 包内 1 cycle/beat 直接等同于整链100%利用率。

## 2. 测试对象与来源

- 生产顶层：`mkRxTop`，包括 M4–M8；未使用仅时序采样用途的 `rx_core_benchmark` 作为测试接口。
- 硬件参考轮次：`20261210-173036-physical-bd7de4`，450 MHz签核通过，Fmax454.34 MHz、setup+0.021 ns。
- 本次复制该轮 `rtl/rtl/`，检查全部 manifest SHA256，再加入已安装的 `altera_mf.v`，没有重新生成或改写生产逻辑。
- Icarus + cocotb2驱动实际Quartus导出bundle，验证的仍是综合输入RTL/厂商RAM功能模型，而不是post-fit功能网表。
- 测量未改变任何生产BSV，也没有重新做Quartus布局布线。本次新增的是测试、工具及Make入口。
- 测试脚本、helper和驱动的SHA256、RTL清单及厂商模型来源均在每轮 `provenance.json` 中。

## 3. 工作负载与测量口径

### 3.1 负载

- payload大小：256、512、1500、4068 B。
- 当前PMTU=4096的legacy WRITE_ONLY扣除transport内部开销后，payload上限为4068 B，不能用4096 B构造同类合法包。
- 启用lane数：1或4。每条启用lane对应一个独立QP，按序连续发送，QP0…3的QPN为10…13。
- 每个包就是一条消息：WRITE_ONLY，自带RETH；不是长消息的FIRST/MIDDLE/LAST多包流量。
- 每lane输入尽量每拍发送一个256-bit beat，遇到反压就保持当前beat，不人为制造BFM空拍。
- 这是最大压力输入，不是严格的每端口100G MAC节拍器：4×256-bit×450 MHz原始接口容量为460.8 Gb/s。
- 不加入IFG、preamble、FCS或ICRC；wire模型仅包含当前legacy RTL支持的Ethernet/IPv4/UDP/BTH/RETH字段。
- payload输出消费者始终ready，反馈、CQE等出口持续排空，无PCIe带宽瓶颈、无GPU可见性延迟模型。
- completion额外延迟：0、20、100 model cycles，约对应0、44.4、222.2 ns（450 MHz下）；在payload EOP接受后计时，另有至少一拍的端点交接/FIFO延迟。因此“0拍”不是物理零延迟DMA。

### 3.2 固定稳态窗口

主矩阵24组，每组：

1. reset、配置、start；
2. **4000拍warmup**；
3. **20000拍固定测量窗口**，约44.44 μs（450 MHz下）；
4. 停止创建新包，但发送完正在构造的包并排空所有在途事务；drain时间不计入测量窗口。

吞吐率按测量窗口内真正接受的 `RxDmaPayloadBeat.be` 有效字节累计：

```text
payload_Gb/s = accepted_payload_bytes × 8 × 450e6 / measurement_cycles / 1e9
payload_vs_400G_percent = payload_Gb/s / 400 × 100
```

同时记录输入frame字节、输出包数、各lane payload字节、源端反压lane-cycle、输出空lane-cycle及两半窗口速率。

**不使用**“总发送字节÷从启动到结束的时间”冒充稳态吞吐，也不使用“输出notEmpty次数”替代实际deq握手。

### 3.3 正确性门禁

每组逐项验证：

- 每个DMA描述符的lane、QPN/PSN、epoch、globalSeq唯一性、目标地址及长度；
- 每个payload beat的内容、BE、SOP/EOP、globalSeq、epoch，逐字节对比独立生成的参考payload；
- 全部发送包最终与payload完成、DMA completion、CQE及feedback对账；
- globalSeq无遗漏或重复、retireHead达到提交包数；
- 无错误事件、无fault、无意外flag/ECN/TX feedback输出；
- 每个simulator suite恰好一个benchmark testcase，零failure/error/skipped；全部scenario数完整；
- 测试结束后再次核对RTL及测试输入哈希。

这不是形式等价或实际PCIe/GPU完成语义的证明。

## 4. 四lane/四QP完整矩阵

每个单元格为 **payload Gb/s（相对400G百分比）**。除最后一节长窗口复核外，均为20000拍测量窗口。

| payload | completion额外0拍 | 额外20拍 | 额外100拍 |
|---|---:|---:|---:|
| 256 B | **54.230（13.558%）** | 54.230（13.558%） | 29.491（7.373%） |
| 512 B | **108.420（27.105%）** | 108.420（27.105%） | 55.031（13.758%） |
| 1500 B | **313.039（78.260%）** | 242.649（60.662%） | 128.228（32.057%） |
| 4068 B | **366.120（91.530%）** | 325.489（81.372%） | 225.362（56.341%） |

256/512 B、0或20拍delay时均约 **26.46 Mpps**。这与M6全局状态事务服务率形成上限的结构性判断相符，但本次没有增加内部规则fire计数来单独证明每种瓶颈的因果占比。

## 5. 单lane/单QP完整矩阵

| payload | completion额外0拍 | 额外20拍 | 额外100拍 |
|---|---:|---:|---:|
| 256 B | 36.864（9.216%） | 20.477（5.119%） | 7.373（1.843%） |
| 512 B | 54.190（13.548%） | 34.168（8.542%） | 13.732（3.433%） |
| 1500 B | 78.248（19.562%） | 60.750（15.188%） | 32.038（8.009%） |
| 4068 B | 91.530（22.883%） | 81.377（20.344%） | 56.382（14.096%） |

括号内仍为相对聚合400G，不是单端口利用率。单lane的接口理论容量为115.2 Gb/s；例如4068 B、0延迟的91.53 Gb/s，相对该lane原始总线容量约为79.45%。

## 6. 长窗口复核：排除短暂缓存突发

另测4068 B、四lane，warmup提高到10000拍，测量窗口提高到 **100000拍**（约222.22 μs）。

| completion额外延迟 | 20000拍窗口Gb/s | 100000拍窗口Gb/s | 长窗口payload/400G | 长窗口前/后半段Gb/s |
|---|---:|---:|---:|---:|
| 0拍 | 366.1200 | **366.1200** | **91.5300%** | 366.187 / 366.053 |
| 100拍 | 225.3622 | **225.2690** | **56.3172%** | 225.011 / 225.527 |

0延迟长窗口两半差异约0.04%，100拍delay约0.23%；24组主矩阵的两半窗口差异最大约1.61%。这些差异含完整包落入半窗口的离散效应，未作统计置信区间声明。

较短窗口中大包的输入frame速率可能仍受库存增长影响：4068 B四lane、0delay主窗口输入约399.18 Gb/s，而长窗口降至373.34 Gb/s；payload输出两者均为366.12 Gb/s。**最终带宽结论使用输出有效字节，不把输入暂存缓存的高数字当作有效完成吞吐。**

## 7. 分析与下一步优先级

1. **逐beat气泡确实改善，但不是全链路100%。** M7能连续输出，并不消除每包描述符、读流水启动、completion和release开销。
2. **小包主要需要提升包处理率。** 四lane从256 B换到512 B，payload带宽翻倍但包率不变，当前全局单事务的M6值得优先优化。
3. **大包延迟敏感性暴露M7单packet outstanding限制。** 4068 B四lane从0delay的366.12降到100delay的225.27 Gb/s，意味着completion等待不能被充分隐藏。
4. 后续优先考虑跨QP状态流水/依赖保护、每lane多packet上下文、在途DMA completion管理，再考虑提高Fmax。不能只扩大FIFO把短暂突发变大。
5. 实际上板成绩仍可能更低：真实MAC节拍、PCIe带宽/完成延迟、GPU可见性、ECN/流控、乱序/丢包、共享QP以及多包消息本次都未覆盖。

**本次数据已经足以否定“当前实现所有包长都能满400G”的说法；也证实在当前理想DMA模型和四QP均衡流量下，大包可达到约91.5%的payload/400G比例。**

## 8. 复现

从仓库根目录运行：

```bash
export PATH="$HOME/.local/opt/rdma-sim/bin:$PATH"
make -C integrations/rx test-throughput \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc"
```

默认24组，可通过 `THROUGHPUT_SIZES`、`THROUGHPUT_LANES`、`THROUGHPUT_DELAYS`、`THROUGHPUT_WARMUP`、`THROUGHPUT_WINDOW`修改。长窗口复核：

```bash
make -C integrations/rx test-throughput \
  PYTHON="$HOME/.venvs/rdma-cocotb2/bin/python" \
  BSC="$HOME/.local/opt/bsc-2025.01.1/bin/bsc" \
  THROUGHPUT_SIZES=4068 THROUGHPUT_LANES=4 \
  THROUGHPUT_DELAYS=0,100 THROUGHPUT_WARMUP=10000 THROUGHPUT_WINDOW=100000
```

默认引用不可变的450 MHz通过bundle，不会重新综合BSV。修改生产RTL后，应先重新导出/验证，再通过 `THROUGHPUT_REFERENCE`指定新轮次；不要拿旧bundle的成绩归给新RTL。

## 9. 原始证据

| 证据 | 链接 |
|---|---|
| 主矩阵24组结果 | [measurements.json](../integrations/rx/build/throughput-runs/20261211-091308-58066b/measurements.json) |
| 主矩阵门禁 | [result.json](../integrations/rx/build/throughput-runs/20261211-091308-58066b/result.json) |
| 主矩阵来源与哈希 | [provenance.json](../integrations/rx/build/throughput-runs/20261211-091308-58066b/provenance.json) |
| 主矩阵日志 | [simulation.log](../integrations/rx/build/throughput-runs/20261211-091308-58066b/simulation.log) |
| 长窗口2组结果 | [measurements.json](../integrations/rx/build/throughput-runs/20261211-092203-b0d8ed/measurements.json) |
| 长窗口门禁 | [result.json](../integrations/rx/build/throughput-runs/20261211-092203-b0d8ed/result.json) |
| 长窗口来源与哈希 | [provenance.json](../integrations/rx/build/throughput-runs/20261211-092203-b0d8ed/provenance.json) |
| benchmark测试 | [test_rx_throughput.py](../integrations/rx/cocotb/tests/test_rx_throughput.py) |
| 自动运行入口 | [measure_throughput.py](../integrations/rx/tools/measure_throughput.py) |
| 时序参考工程结果 | [result.json](../integrations/rx/build/timing-iterations/20261210-173036-physical-bd7de4/result.json) |
| 资源/时序报告 | [rx-resource-timing-latest.md](rx-resource-timing-latest.md) |

构建与测量产物在build下，clean或删除build会丢失，Markdown不是原始日志/JSON的替代物。
