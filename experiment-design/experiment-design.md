# OpenRDMA 无硬件实验设计与平台规范

> 实施对象：负责实现实验 harness、跑实验、整理证据的 coding agent。
>
> 日期：2026-12-22。
>
> 本文把“实验建议”转换为可执行工作包。目标不是模仿 DIC 的真实 H20/CX-7 测试，而是建立一套 **同语义 RTL 对照 + 持续可靠性实验 + 有界形式化 + Quartus 多配置实现评估** 的证据链。
>
> **本文是计划，不是结果。** 没有实际运行并保存证据的项目不得写成 PASS，不得填造数字。已有历史数据必须标明 run ID、源码指纹和适用范围。

---

## 1. 目标、范围与成功标准

### 1.1 论文主张

本实验计划支持以下有限主张：

1. GPU/host 只发布 payload 与 compact doorbell/token，由 NIC 侧 M0/M1 完成请求元数据构造、地址转换、PSN reservation 和 DMA chunk 构造。
2. 在相同请求语义、消息大小、DMA 行为和下游数据通路下，可以量化 NIC-side construction 相对 full-WQE 路径的控制交易、启动延迟和持续吞吐变化。
3. 轻量提交路径在多 QP、slot reuse、乱序、丢包和重传并发下可以保持正确的资源生命周期和有序完成。
4. 架构及流水线选择存在可测量的 ALM/FF/M20K/Fmax/latency 权衡。

### 1.2 不主张

本实验计划**不支持**以下结论：

- 比 H20/CX-7、IBGDA、NVSHMEM、DeepEP 或商业 RNIC 更快、更省电；
- 真实 GPU、PCIe、MAC/PHY、交换机或板级性能；
- 用公开论文的 GPU 延迟与本项目 RTL cycle 直接相减；
- 把 ns-3 链路速率、接口位宽乘时钟或 RTL 模型速率当作物理 goodput；
- 把 OOC Fmax 当作板级实测频率；
- 把有界 SAT 称为完整系统正确性；
- 把本地 feedback bridge 称为 on-wire ACK/SACK；
- 把本地实验 MRC profile 称为标准 MRC 互操作。

### 1.3 总体成功标准

完成以下六项后，实验包才可交给论文写作 agent：

- E1：至少三种同语义提交路径的可复现对照；
- E2：持续多消息、多 QP、故障注入与资源复用实验；
- E3：至少四个受控架构变体的 Quartus 综合、Fitter 和全工作角 STA；
- E4：至少四项关键生命周期性质的 bounded formal；
- E5：统一 manifest、原始事件、独立 checker 和自动汇总；
- E6：所有负面结果、失败轮次、测量边界和未完成项均保留。

---

## 2. 平台分工

四个平台共享同一份 active RTL、workload schema 和事件端点，但测量边界不得混用。

| 平台 | 工具 | 用途 | 结果单位 | 不代表 |
|---|---|---|---|---|
| RTL 功能与周期性能 | BSC、Verilator 5.048、cocotb 2 | 功能、latency、II、throughput、occupancy、故障注入 | RTL cycle；按明确 model clock 换算 ns | 真实 GPU/PCIe 时间、板级频率 |
| 网络模型 | ns-3.48、Unix socket/CSV trace | 多路径、skew、reorder、loss、RED/ECN 观察 | ns、packet、Gb/s 模型 goodput | 物理交换机、持续 RTL goodput（重放模式） |
| FPGA 实现 | Quartus Pro 25.1、Agilex 7 AGIB027R29A1E2VC | 综合、Fitter、RAM 推断、全工作角 STA | ALM、FF、M20K、bit、MHz、ns slack | 板级时序、I/O 集成、功耗实测 |
| 有界形式化 | Yosys internal SAT + BSC Verilog | doorbell/PSN/ownership/generation 守恒 | depth、SUCCESS/counterexample | 无界活性、完整网络协议 |

### 2.1 固定工具路径

优先复用当前环境，不安装替代工具：

```text
BSC=/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc
PYTHON=/home/ziheng/.venvs/rdma-cocotb2/bin/python3
ns-3=/home/ziheng/rdma-ji/ns-3-sim/vendor/ns-3
```

实施前运行 `open-rdma-rtl` 的 `make preflight`。所有 Python 必须显式指定 cocotb 2 解释器；不得依赖 sibling import 或复制公共 package。

### 2.2 时钟口径

- 功能/吞吐仿真默认使用现有 2 ns model cycle，便于与历史结果衔接。
- 若新增模型时钟参数，必须在 manifest 中记录，并用 `cycle × clock_period_ns` 换算。
- Quartus 使用受控 SDC 周期，报告约束频率与实测 Fmax 的区别。
- 不同平台的数字只有换算到相同时间单位、且端点一致时才能比较；仍须保留模型边界。

---

## 3. 仓库与产物组织

建议新增目录：

```text
open-rdma-rtl/experiment-design/
  README.md                         # 本文
  schema/
    run_manifest.schema.json
    events.schema.json
  README-implementation.md          # 可选：实施日志，不覆盖本设计
```

实验代码放在对应职责目录，不把生产 RTL 和一次性脚本混在一起：

```text
open-rdma-rtl/experiments/
  submission/                       # E1 提交路径与周期性能
  reliability/                      # E2 持续可靠性
  implementation/                   # E3 Quartus 对照
  formal/                           # E4 bounded formal（或复用各模块 formal）

open-rdma-rtl/results/experiments/
  <experiment-id>/
    <run-id>/
      manifest.json
      config.json
      source-manifest.json
      events.jsonl 或 events.csv
      oracle.json
      validation.json
      summary.json
      logs/
      plots/
```

ns-3 相关代码和结果继续由 `ns-3-sim` 管理；本目录只保存设计与跨平台契约，不复制第二套 ns-3 harness。

### 3.1 Run manifest 必填字段

每个 run 至少记录：

- `run_id`、UTC 时间、实验 ID、case ID、状态；
- git commit、dirty status、active-source SHA-256、harness SHA-256；
- BSC、Verilator/Icarus、cocotb、Python、ns-3、Quartus、Yosys 版本；
- top、wire profile、参数、model clock、SDC；
- workload：消息数/大小、PMTU、QP、slot、window、DMA latency/outstanding/order；
- 网络：路径数、速率、delay、queue、loss/reorder 规则、seed；
- 测量区间：warmup、measurement、drain；
- 原始产物路径和 hash；
- checker 版本、判定结果、限制。

进程退出码为 0 不等于 PASS；必须读取 JUnit/validation 并确认非空、无 failure/error。

---

## 4. 统一事件与指标定义

### 4.1 TX 事件端点

| 事件 | 定义 | 禁止解释为 |
|---|---|---|
| `doorbell_accepted` | raw doorbell 在 decoder 输入完成 handshake | GPU MMIO 已完成 |
| `submission_accepted` | M0 接受 submission | WQE fetch 完成 |
| `request_accepted` | 内部 request 进入后续数据通路 | 已发 packet |
| `dma_req_first/last` | 第一/最后 abstract DMA request handshake | PCIe TLP 上线 |
| `dma_cpl_first/last` | 第一/最后 DMA completion 被接收 | 真实内存延迟 |
| `payload_first/last` | M1 payload 首/末 beat handshake | 网络已收 |
| `tx_commit` | packet 进入 M3 channel buffer | MAC 上线、ACK |
| `tx_eof` | channel 内 EOF word 被消费 | wire EOF、RTT 起点 |
| `network_inject` | ns-3 接受帧 | 远端已收 |
| `network_arrival` | ns-3 中到达接收端 | RTL RX 已接受 |

### 4.2 RX/Retx 事件端点

| 事件 | 定义 |
|---|---|
| `rx_sof` | M4 接受首 beat |
| `rx_parse` | M5 parsed-packet handshake |
| `rx_admit` | M6 admission |
| `rx_dma_req` | M7 abstract DMA descriptor |
| `rx_dma_cpl` | abstract DMA completion |
| `rx_retire` | ordered retire |
| `cqe` | CQE 输出 handshake |
| `flag_req/resp/credit` | Ordered Flag 请求/响应/credit |
| `retry_decision` | CPU/runtime 决策 |
| `retry_admit` | M9 admission |
| `retry_fetch` | M11 fetch |
| `retry_sent` | M11 SENT/M3 实际发出 |

### 4.3 指标

- **启动延迟**：明确起点和终点，不混用 doorbell、request、SOF、EOF。
- **II/initiation interval**：仅用 steady 区间内相邻事件间隔。
- **payload goodput**：已完成 payload bits / 明确测量区间；与 wire rate 分开。
- **FCT**：每个 message 的首个网络注入到最后一个 arrival；另报包含 RX 处理的版本。
- **尾延迟**：随机实验报样本数、p50/p95/p99/max 和 seed；确定性空载测试不得伪装成尾延迟分布。
- **occupancy/stall**：FIFO、credit、slot、journal、window 的 max/high-watermark 和 stall reason。
- **资源生命周期**：allocation、retire、release、reuse 一一对账；stale handle 不得影响 active generation。

---

## 5. E1：同语义提交路径与数据通路实验

**优先级：P0。对应主要创新。**

### 5.1 目标

回答：把请求构造从 GPU/host 移到 NIC 后，控制交易和启动周期如何变化？NIC 侧查表/地址转换是否成为新的瓶颈？

### 5.2 对照定义

| ID | 路径 | 要求 |
|---|---|---|
| B0 | host/CPU full-WQE proxy | host 模型构造完整 WQE；NIC 侧执行 WQE fetch/decode |
| B1 | GPU-side full-WQE | GPU 模型写 WQE、dbrec、doorbell；NIC fetch/decode |
| B2 | compact doorbell + NIC-side construction | 当前 M0/M1 路径；GPU 只发布 payload 与 compact doorbell |
| B3（可选） | queue-less/ring direct delivery | 仅实现后加入；与 B2 共享请求构造，只改变交付队列 |

B0/B1 的 WQE 大小、字段和 fetch 次数必须来自明确模型或第一方源码，不能随意编造。若无法实现完整 WQE RTL，可先实现**同语义控制流模型**，但标题和结论必须标为 model-level，不能冒充 RTL 对照。

### 5.3 平台

- 主实验：Verilator + cocotb；
- GPU 侧操作：确定性软件模型，不使用真实 CUDA；
- DMA：abstract memory-backed model，可配置顺序/逆序/分批；
- 可选网络对照：ns-3，单独报告，不与 RTL cycle 端点混合。

### 5.4 测量矩阵

| 维度 | 必测值 |
|---|---|
| payload | 64 B、1 KiB、4 KiB、16 KiB |
| active QP | 1、2、4 |
| DMA outstanding | 1、2、4、8（只测 RTL 实际支持值） |
| DMA latency | 0、20、100 model cycles |
| completion order | in-order、reverse batch |
| downstream backpressure | none、bounded stall |
| submission batch | 至少 32/128 消息，或固定时间 steady-state |

先做确定性单因素实验，再做组合矩阵；不允许用单个最佳点代表全部配置。

### 5.5 必测指标

- GPU/host control instructions/request；
- control bytes/request；
- doorbell/dbrec/WQE 写次数；
- NIC dependent read 次数和读取字节；
- doorbell → request、request → first DMA、first DMA → first packet；
- first packet 与 latest EOF latency；
- steady II、full-window 与 steady-state rate；
- DMA occupancy、FIFO high-watermark、stall cycles；
- 100-cycle 等大延迟下的 BDP 容量边界。

### 5.6 产物与图表

- `submission-comparison.{csv,json}`：每个配置一行，含所有控制交易和端点；
- `submission-latency.png/pdf`：按消息大小分组的启动延迟；
- `dma-latency-sweep.png/pdf`：x=DMA latency，y=goodput，曲线=outstanding；
- `control-transactions.png/pdf`：B0/B1/B2 的控制操作/字节；
- `events.jsonl` 与独立 oracle。

### 5.7 验收

- B2 保持 packet bytes、PSN、DMA 地址/长度/数据和 CQE 正确；
- B0/B1/B2 使用相同消息语义和 DMA 完成内容；
- 所有 case 有 manifest、原始事件、checker 和 summary；
- 若 B2 在某配置更慢，必须保留并分析，不得删除；
- 不能只比较公开 IBGDA 数字；同平台对照优先。

### 5.8 复用入口

- `open-rdma-rtl/report/tx-throughput-diagnosis.md`
- `open-rdma-rtl/integrations/tx`
- `open-rdma-rtl/m0_doorbell_analysis`
- `open-rdma-rtl/m1_dma_engine`
- `ns-3-sim/rtl/TestGpuNs3Retx.bsv`

---

## 6. E2：持续可靠性与资源生命周期实验

**优先级：P0。**

### 6.1 目标

证明系统不是只在六消息一次性 workload 上正确，而是在持续提交、复用、乱序、丢包和重传并发下保持正确性与有界资源。

### 6.2 平台

- 主平台：真实 M0–M11 RTL + Verilator/cocotb；
- 网络：ns-3 live co-simulation；
- GPU producer：模拟 GPU memory/store/fence/raw doorbell；
- 故障：测试侧确定性注入，记录实际 drop，不把 report hole 误算为网络丢包。

### 6.3 负载矩阵

| 维度 | 建议 |
|---|---|
| 消息数 | 320 起；至少一组 1,000+ 消息持续运行 |
| QP | 1、4；多 QP 交错 |
| 大小 | 64 B、128 B、1 KiB、5 KiB，覆盖短消息/tail |
| slot/journal | 连续 reuse；至少覆盖多次 generation/handle 回绕 |
| PSN | 覆盖 24-bit wrap 或使用受控诊断边界 |
| DMA | 逆序、分批、可配置延迟 |
| 并发 | 正常 TX/RX 与 retry/replay/reset 交错 |

消息数、run time 和日志大小需先做 pilot；不得为跑满矩阵无限扩大仿真成本。

### 6.4 故障注入

- 单包丢失、burst loss、尾包丢失；
- duplicate、out-of-window；
- DMA completion 乱序；
- retry response/report 延迟；
- stale ACK/SACK/report；
- fetch 阻塞与恢复；
- snapshot 写入期间 reset；
- ring/journal 满与 credit backpressure；
- QP reset 与 in-flight 事务并发。

每个故障必须同时记录：

- 注入点与注入条件；
- 实际网络/接口事件；
- 预期终态；
- 实际终态；
- 是否允许恢复；
- resource leak/double-free/stale-generation 检查结果。

### 6.5 指标

- goodput、FCT、p50/p95/p99/max（随机实验）；
- recovery latency breakdown；
- retransmitted packets/bytes；
- duplicate/rejected/out-of-window 数量；
- maximum occupancy；
- starvation/fairness；
- leak、double-free、deadlock、sticky fault 数量；
- negative control 是否按预期保持不完整。

### 6.6 必做对照

1. no-loss；
2. loss without retry（预期不完整）；
3. loss recovered（真实 M11/M3 重传，不由 Python 合成）；
4. 正常流量 + retry 并发；
5. 持续 reuse vs 一次性 workload；
6. 可配置软件 recovery latency 扫描（若 runtime 支持）。

### 6.7 产物与图表

- `reliability-summary.csv/json`；
- `loss-reorder-sweep.png/pdf`：goodput/recovery latency/retransmission overhead；
- `latency-distribution.png/pdf`：仅随机、多样本实验；
- `lifecycle-ledger.csv`：allocate/retire/release/reuse 对账；
- 每个 case 的 `network-online.json`、pcap、oracle、result、validation。

### 6.8 验收

- no-loss 与 recovered 的全部 payload/DMA/CQE 对账；
- no-retry negative control 保持预期不完整；
- 重传帧来自真实 M11/M3；
- 无资源泄漏、重复释放、悬空 lease；
- checker 能拒绝丢事件、改字节、假闭环和错误 source fingerprint；
- 所有随机实验固定 seed 列表并报告样本数。

### 6.9 复用入口

- `ns-3-sim/results/gpu`
- `ns-3-sim/results/retx`
- `open-rdma-rtl/integrations/e2e`
- `open-rdma-rtl/m9_retx_state_manager`
- `open-rdma-rtl/retx_runtime`
- `ns-3-sim/results/first-principles-20261221/REPORT.md`

---

## 7. E3：Quartus 受控实现与架构变体实验

**优先级：P0；无硬件条件下最有说服力的实现证据。**

### 7.1 目标

量化提交路径、队列结构和流水线选择对面积、频率、RAM 和延迟的影响。

### 7.2 固定条件

- 器件：Agilex 7 `AGIB027R29A1E2VC`；
- Quartus Pro 25.1，版本和 patch 写入 manifest；
- 同一受控 wrapper、pin reduction、clock/reset/SDC；
- 同一 QP/slot/window/channel 配置；
- 同一 seed 集合，至少两个 fitter seed；
- 同一优化努力和 RAM/FIFO 映射策略；
- 全工作角 STA；
- 每个变体保存 synthesis/Fitter/STA 原始报告。

没有受控顶层时，只能报告模块级结果，不能声称 full-NIC 资源或 Fmax。

### 7.3 变体

| ID | 变体 | 目的 |
|---|---|---|
| V0 | full-WQE fetch 路径 | 传统提交参考 |
| V1 | compact doorbell + NIC-side construction | 主架构基线 |
| V2 | V1 + 浅流水/单级查询 | 面积与延迟权衡 |
| V3 | V1 + 深流水/寄存器表 | Fmax 与面积权衡 |
| V4（可选） | queue-based delivery | 队列结构参考 |
| V5（可选） | queue-less/ring delivery | 省队列的收益与代价 |

V0 若无法在 Quartus 前完成，不得用 B1 软件模型替代 V0 综合结果。

### 7.4 参数扫描

只扫描真实参数化配置：

- QP：1、2、4；
- DMA outstanding：1、2、4、8；
- window/journal depth：当前值与一个更小/更大合法值；
- pipeline stages：至少两个；
- table mapping：logic/register 与 BRAM（若两者均合法）；
- queue-less 与 queue-based（若实现）。

### 7.5 指标

- ALM、dedicated registers、M20K、block-memory bits、DSP、PLL；
- synthesis estimate 与 Fitter 最终值分开；
- RAM 推断成功/失败；
- 最低 Fmax/Restricted Fmax；
- 全工作角 WNS/TNS、hold、min pulse；
- critical path 起止点和逻辑层级；
- pipeline latency、II；
- virtual pin/OOC 开销；
- 失败 seed、失败轮次和原因。

### 7.6 产物与图表

- `implementation-summary.csv/json`；
- `area-fmax-pareto.png/pdf`；
- `qp-window-scaling.png/pdf`；
- `pipeline-tradeoff.png/pdf`；
- `critical-paths.csv`；
- 每变体 QPF、SDC、source snapshot、RTL manifest、fit summary、STA reports。

### 7.7 验收

- 所有变体功能等价，或明确列出无法等价的边界；
- 至少一个成功 Fitter + 全工作角 STA 的受控实现；
- 不把 OOC Pass 称为板级签核；
- 不套用历史 legacy RX 400 MHz 结果到新 MRC RX；
- 不隐藏 setup/hold 小余量、CDC/reset-release 警告；
- 不只报告最佳 seed。

### 7.8 复用入口

- `open-rdma-rtl/integrations/rx/tools`
- `open-rdma-rtl/report/rx-resource-timing-latest.md`
- `open-rdma-rtl/m0_doorbell_analysis/tools`
- `open-rdma-rtl/m1_dma_engine/tools`
- 各模块 `timing_iteration.py`/`export_quartus.py`

---

## 8. E4：有界形式化与测试有效性

**优先级：P1；在功能稳定后实施。**

### 8.1 目标

证明最关键的所有权、身份和顺序性质，并证明测试能抓住真实错误。

### 8.2 必证性质

1. 合法 doorbell 恰好产生一个 request，不重复、不丢失；
2. PSN reservation 在并发下不重复、不跳号；
3. slot/handle generation 不会 use-after-free 或 stale-release；
4. ring/queue 不会双重 publish、双重 retire 或满时覆盖；
5. retry/journal 的 ACK/release/reuse 交错不会提前释放；
6. ordered Flag 在 DMA watermark 未满足时不得发布。

### 8.3 深度与方法

- 从当前 BSC 生成的 Verilog 开始；
- Yosys internal SAT；
- 每个性质独立 harness、独立 depth；
- 保存 DUT/harness SHA-256；
- 成功后做至少一个 mutation，证明 checker 能发现注入错误；
- counterexample 必须可复现并定位到 RTL/测试问题。

### 8.4 产物

- `formal/<property>/<depth>/proof.log`
- `input-sha256.txt`
- `properties.md`
- `mutation-results.csv`
- `formal-summary.json`

### 8.5 验收

- 明确 assumptions、depth、legal input domain；
- 不声称无界活性、完整 M0–M11 或网络公平性；
- 不能只保存 SUCCESS 日志而丢失 harness 和输入指纹；
- 仿真随机向量不能冒充形式化。

---

## 9. E5：跨模型一致性与证据可信度

**优先级：P0，贯穿所有实验。**

### 9.1 一致性检查

对同一输入 trace 检查：

- request/QPN/PSN/packet index/count；
- frame bytes/hash；
- DMA 地址/长度/data；
- arrival path/time/order；
- RX accept/duplicate/reject；
- CQE/Flag/retry 事件；
- terminal state；
- sent = delivered + dropped；
- source/harness fingerprint。

### 9.2 独立 checker

checker 必须：

- 从原始事件重算，不能只复制 summary；
- 拒绝缺文件、空结果、traceback、错误 hash；
- 区分 expected-fatal、expected-incomplete 与真实失败；
- 不接受“仿真进程退出 0”作为 PASS；
- 对网络-only、RTL-only、model-only 标签做校验；
- 检查图表数据与 aggregate 文件一致。

### 9.3 负控制

至少保留：

- loss without retry；
- bad connection；
- malformed doorbell；
- stale generation；
- premature Flag/completion；
- frame byte corruption；
- source fingerprint mismatch。

---

## 10. 实施顺序与工作包

### 阶段 0：冻结与基线（先做）

1. 记录当前 commit、dirty status、active-source hash；
2. 运行 `make preflight`、现有 `test-all`、negative；
3. 归档当前 GPU/Retx/offline 结果；
4. 定义 manifest/events schema；
5. 明确 B0/B1 的模型来源和 WQE 语义。

**交付**：baseline manifest、现有结果索引、schema。

### 阶段 1：E1 提交路径（P0）

1. 实现 B0/B1 控制模型；
2. 复用 B2 当前 RTL；
3. 增加事件 timestamp 和 occupancy 计数；
4. 跑单因素与 DMA 敏感性矩阵；
5. 独立 checker；
6. 输出图表。

**交付**：E1 代码、raw events、summary、validation、图表。

### 阶段 2：E2 持续可靠性（P0，可与阶段 1 部分并行）

1. 扩展现有六消息 GPU/Retx workload；
2. 增加持续 reuse、PSN wrap、多 QP；
3. 增加故障注入和 lifecycle ledger；
4. 跑 no-loss/no-retry/recovered；
5. 扫描 loss/reorder/recovery latency；
6. 独立网络和资源检查。

**交付**：E2 代码、故障矩阵、生命周期对账、图表。

### 阶段 3：E3 Quartus 对照（P0）

1. 选择受控 wrapper；
2. 固定 SDC/参数/seed；
3. 实现 V1/V2/V3；
4. 条件允许时实现 V0/V4/V5；
5. 综合、Fitter、全工作角 STA；
6. 汇总资源、Fmax、关键路径、延迟。

**交付**：E3 变体、Quartus 工程、原始报告、Pareto/scaling 图。

### 阶段 4：E4 formal（P1）

1. 选最关键性质；
2. 写 harness；
3. 跑 bounded proof；
4. mutation test；
5. 汇总 assumptions 和边界。

**交付**：formal 代码、proof、mutation、summary。

### 阶段 5：论文证据包（最后）

1. 从 aggregate 自动生成图；
2. 生成 result table；
3. 列出负面结果；
4. 更新 measurement checklist；
5. 输出论文可用结论与不可用结论。

---

## 11. 建议图表清单

| 图/表 | 内容 | 数据来源 |
|---|---|---|
| Fig. 1 | B0/B1/B2 控制交易与启动延迟 | E1 |
| Fig. 2 | DMA latency/outstanding → goodput | E1 |
| Fig. 3 | loss/reorder → goodput/recovery/retransmission | E2 |
| Fig. 4 | latency 分布与 occupancy | E2 |
| Fig. 5 | Area–Fmax Pareto | E3 |
| Fig. 6 | QP/window/pipeline → resource/Fmax | E3 |
| Table 1 | 实验平台、参数、边界 | 全部 |
| Table 2 | 功能、negative、formal 摘要 | 全部 |
| Table 3 | Quartus 资源、Fmax、WNS、延迟 | E3 |

图表必须从机器可读 aggregate 生成，禁止手工抄数。每个 caption 自包含写明 payload、PMTU、QP、path、seed、测量端点和模型/综合边界。

---

## 12. 论文结论分级

| 等级 | 可以写 | 前提 |
|---|---|---|
| L1 | 机制已实现且功能正确 | RTL + oracle + negative |
| L2 | 周期模型下延迟/吞吐变化 | 同语义 baseline + 原始事件 |
| L3 | 网络模型下乱序/丢包行为 | ns-3 + 独立事件检查 |
| L4 | FPGA 可实现性与资源/频率权衡 | 成功 Fitter + 全工作角 STA |
| L5 | 有界性质成立 | formal harness + proof + assumptions |

**禁止从 L2/L3/L4 跳到真实硬件性能结论。**

---

## 13. 实施 agent 必须遵守的检查清单

- [ ] 先读 `open-rdma-rtl/CLAUDE.md`、`AGENTS.md` 和相关模块 README；
- [ ] 不复制公共 BSV/Python package，不绕过 `make preflight`；
- [ ] 不修改生产 RTL 来迎合实验阈值；
- [ ] 测量点来自 handshake/source event，不用 testcase 总时间代替 datapath latency；
- [ ] 保存失败轮次，不改写为 PASS；
- [ ] 所有随机实验固定 seed；
- [ ] 所有图表来自 aggregate；
- [ ] 所有数字带单位、端点、run ID；
- [ ] 不把 model cycle 当 achieved clock；
- [ ] 不把 ns-3 trace replay 当 sustained RTL goodput；
- [ ] 不把 OOC 时序当板级签核；
- [ ] 不把本地 feedback 当 on-wire ACK/SACK；
- [ ] 不把 synthetic ECT 当 DUT ECN；
- [ ] 不把有界 SAT 当完整系统证明；
- [ ] 未实现项明确写 BLOCKED/PLANNED，不填假数据；
- [ ] 最终报告同时列出支持与不支持的结论。

---

## 14. 既有 8×8 多路径实验：基线与扩展

### 14.1 已检索到的本地证据

本地已有完整的 **8×8 两级、64 条逻辑路径** 网络模型实验，不是仅有一个设计想法：

- 报告：`ns-3-sim/results/two-level-64/final-validation-report.md`
- 说明：`ns-3-sim/results/two-level-64/README.md`
- 网络验证：`ns-3-sim/results/two-level-64/routed64/validation.json`
- RTL 导出证据：`ns-3-sim/results/two-level-64/m0-mrc64/evidence.json`
- 帧与路由：`m0-mrc64/frames.tsv`、`m0-mrc64/routes.tsv`
- CE 观察：`routed64/congested_synthetic_ect-run1-ce-observations.json`
- 代码：`ns-3-sim/ns3/routed64.cc`、`ns-3-sim/experiments/ecn-ev/`

既有拓扑：

```text
source -> leaf -> A[0..7] -> B[0..7] -> receiver
```

- 19 nodes、81 links、每个送达包 3 个 forwarding hop；
- `pathId = 8 * level0 + level1`，覆盖 0–63；
- 64 条逻辑路径共享 4 个物理 TX channel；
- source→leaf 共享，B[j]→receiver 被 8 个第一级选择共享，**不是 64 条物理不相交路径**；
- 真实 raw-doorbell M0/M1/M2/M3 RTL 导出 64 帧，collector 独立校验；
- ns-3 执行 3 seeds × 3 controls，共 9/9 cases；
- 控制组：uncongested、DUT ECN=0、synthetic ECT。

既有代表性结果：uncongested 64/64 delivered；DUT ECN=0 拥塞组无 CE；synthetic ECT 组产生 RED marks 和 CE。该实验证明 **RTL 帧生成、64 路径 ID/路由、字节保持、队列/丢包/标记观察和独立事件对账**，不证明持续 RTL goodput、网络到发送端闭环或负载均衡性能优势。

### 14.2 在新实验计划中的定位

这份 8×8 实验不是替代 E1/E2，而是作为 **E2 的网络层基线** 和后续多路径扩展的起点：

1. **保留既有 9 个 case 作为回归基线**，源码或 harness 改变后必须重跑或由 checker 明确拒绝旧指纹。
2. **E2 的持续可靠性实验优先扩展它**，而不是另建一个轻量网络模型：
   - 用持续 RTL trace 或 live RTL 替换单份 64 帧重放；
   - 扫描 loss/burst loss/reorder，记录实际网络 drop 与 RX/retry 终态；
   - 将多路径 arrival 乱序与 M4–M8 window、DMA reorder、ordered retirement 关联；
   - 统计 per-path packet/byte 分布、Jain fairness、queue occupancy、retransmitted bytes；
   - 比较 fixed-per-QP、round-robin、byte-aware/message-aware（仅实现后）策略。
3. **E1 可使用 4 路径子矩阵**做提交路径对照，避免一开始把提交机制与 64 路径复杂度耦合。
4. **E3 可把 64-entry Path Table 与 4-channel 映射纳入资源扫描**，报告 QP/path 数对 ALM/BRAM/Fmax 的影响。

### 14.3 必须保留的边界

- 64 logical paths ≠ 64 physically disjoint paths；
- trace repetition 的网络速率 ≠ sustained RTL goodput；
- synthetic ECT 是 network-only positive control，不是 DUT ECN；
- 当前 CE→EV 是仿真适配器/离线注入，不是 on-wire CNP 或 sender rate-control 闭环；
- routed64 是 network-only；MRC RTL RX 由独立 loopback 证明，不能把两者拼成已有端到端证据。

### 14.4 建议新增工作包

**E2-MP：8×8 多路径持续与故障扩展，优先级 P0。**

最小交付：

1. 既有 9-case 基线重跑与指纹校验；
2. 至少一组持续多消息 RTL trace 的 8×8 网络实验；
3. 单包/burst loss + 真实 M11/M3 retry 恢复；
4. per-path packet/byte fairness 与 queue/drop/mark 统计；
5. path skew/reorder 对 RX window、FCT 和 recovery latency 的影响；
6. 明确区分 network-only、RTL loopback、live co-simulation 三种证据。

这样实施 agent 不会忽略本地已有投入，也不会把已有 8×8 功能验证误写成尚未实现。

---

## 15. 当前可复用证据索引

| 证据 | 路径 | 用途 |
|---|---|---|
| 第一性原理功能报告 | `ns-3-sim/results/first-principles-20261221/REPORT.md` | 当前功能边界、回归、形式化 |
| GPU 三对照 | `ns-3-sim/results/gpu/validation.json` | raw doorbell + loss/retry |
| Retx 三对照 | `ns-3-sim/results/retx/validation.json` | 非 GPU 入口对照 |
| Offline 管线 | `ns-3-sim/results/validation.json` | TX→ns-3→RX |
| 64 路径 | `ns-3-sim/results/two-level-64/final-validation-report.md` | 多路径网络模型 |
| TX 吞吐诊断 | `open-rdma-rtl/report/tx-throughput-diagnosis.md` | DMA/BDP/steady-state 方法 |
| RX 吞吐/延迟/时序 | `open-rdma-rtl/report/rx-resource-timing-latest.md` | Quartus 与性能测量参考 |
| Evaluation 归档 | `open-rdma-rtl/report/evaluation.tex` | 历史实验，不冒充当前可复现 |
| 补测清单 | `open-rdma-rtl/report/measurement-checklist.md` | provenance 与晋级门槛 |

---

## 16. 最终交付模板

每个实验完成后交付一份 `REPORT.md`，至少包含：

1. 实验问题与假设；
2. 平台、工具版本、源码指纹；
3. baseline 与变体定义；
4. workload 和测量矩阵；
5. 事件端点与单位；
6. 原始产物索引；
7. 结果表和图；
8. 负面结果与异常；
9. 独立 checker 结论；
10. 支持的主张；
11. 不支持的主张；
12. 复现命令；
13. 未完成项与下一步。

**实验设计的核心不是“跑最多的数字”，而是让每个数字都有同语义对照、明确端点、原始证据和可复现 checker。**
