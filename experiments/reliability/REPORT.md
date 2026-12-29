# E2 持续可靠性实验报告（执行中）

本报告只纳入独立 checker 判定为 `PASS` 或 `EXPECTED_INCOMPLETE` 的运行作为正面结果；故障矩阵同时列出 FAIL/INTERRUPTED/BLOCKED 证据，避免把失败轮次隐藏。
开发过程中的失败、取消和阻塞均保留，不以仿真进程退出码替代判定。

## 当前证据边界

- 本地主平台：真实 `mkTestE2e` 中的 **M2 → M3 → M4–M8 → M9/M10/M11** legacy-private RTL 回环。
- 另有小型 legacy ns-3 live：真实 M0/M1 raw-doorbell 前端 + M2–M11，6 消息/4 QP；
  MRC/8×8 live 闭环未执行。
- `doorbell_accepted` / `request_accepted` 是 M2 实验输入边界的等价事件，不是 M0/M1 实测。
- M11 `SENT` 表示 payload 已拷入独立 M3 retry FIFO；不是 MAC 上线或远端 ACK。
- M9 release 本身只是 journal release；2026-12-26 新增实验本地 direct-root rising-edge 观察，独立对账了有界运行中的 replay 物理 retire/ACK/reuse。它不等于 reset/stale-generation 隔离验收。
- 所有时间均为 2 ns 模型时钟；不得解释为硬件时钟、网络 RTT 或线速 goodput。

## 已独立验证的结果

### 新增：legacy ns-3 live co-simulation（非持续、非 MRC/8×8）

`results/experiments/E2/live-gpu-20261223` 使用真实 GPU doorbell decoder → M0/M1 →
M2–M11 → Unix-socket ns-3 → RX，3/3 cocotb 用例 PASS，独立 `gpu_validation` PASS。
`loss_recovered`：15 个原始帧 + 1 个真实 M11/M3 retry，16 submitted / 15 delivered /
1 dropped，6/6 CQE，8,161 B，hole 2→0，0 RX error。`loss_without_retry` 保持
EXPECTED_INCOMPLETE。该证据仅为 legacy-private、6 消息、4 QP 的小型 live 实验，
不能替代 1000+ 持续运行或 MRC/8×8 live。source/harness/network-binary 指纹见
`source-manifest.json`；harness 字节归档见 `harness-snapshot/`。完整 active-source
字节树未归档，此限制明确保留。standalone checker 输出为 `checker.log` / `validation.json`。
不重跑 ns-3 的 saved-evidence 检查命令：

```bash
/home/ziheng/.venvs/rdma-cocotb2/bin/python3 \
  experiments/reliability/check_live_saved.py \
  results/experiments/E2/live-gpu-20261223
```

结果 PASS，保存于 `standalone-checker.log` / `standalone-validation.json`。checker SHA-256
`dd55b8bbfaa7f743018adec8e0e3d594c48997549f70b0907df949db6e9800dc`；
standalone validation SHA-256
`2f525e038215a903914e21c575351a4d6cf81d6a16a7f71a2b23196fa591e1ab`。
4/4 负控制（缺 artifact、改 count、改 hash、good package）见
`live-gpu-20261223/checker-unit-tests.log`。`current-source-snapshot/` 是**运行后**采集的
当前字节，624 个文件均匹配 run manifest 指纹；`byte_level_source_archive=false` 保留，
因为不能证明它就是运行前字节。历史外部 checker 曾受 auto-mode 拒绝；本次新证据使用
仓库内独立 validator 完成。

### M2–M11 本地 RTL 回环

| Run | 场景 | 结果 | 实测 |
|---|---|---|---|
| `20261223-pilot-no-loss-1qp-2-validated` | 2 消息 no-loss | PASS | 2/2 CQE，256 DMA B，2 release |
| `20261223-no-loss-320-1qp-r3` | 320 消息持续 reuse，128 B | PASS | 320/320 CQE，40,960 DMA B，320 commit/release，0 drop/retry |
| `20261223-single-loss-4-r8` | 首包丢失，真实 M11/M3 恢复 | PASS | 4/4 CQE，1 drop，1 M11 SENT，1 M3 RETRY commit，4 release，512 DMA B |
| `20261223-negative-no-retry-4-successor` | 丢包且禁止 retry | EXPECTED_INCOMPLETE | 4 accepted/4 commit，1 CQE，0 retry，0 release；首洞后的 journal 按设计保留 |
| `20261223-no-loss-1024-mixed-r10` | 1024 消息混合 64/128/1024/5120 B | PASS | 1024/1024 CQE，7,424 packet commit/release，0 drop/retry |
| `20261223-single-loss-320-1qp-r5` | 320 消息首包丢失，真实 M11/M3 恢复 | PASS | 320/320 CQE，1 drop，1 真实 retry，320 packet release，40,960 DMA B |
| `20261223-tail-loss-4` | 尾包丢失 | PASS | 4/4 CQE，真实 timeout retry |
| `20261223-duplicate-4-r2` | 重复帧 | PASS | 4/4 CQE，0 drop/retry，第二次 occurrence 明确记录 |
| `20261223-out-of-window-real-4-r2` | 超窗 PSN | PASS | 4/4 CQE，1 个 held msg1 的意外 retry，精确 1 个 RX_OUT_OF_WINDOW(code 3)；no-retry 拒绝尚未单独证明 |
| `20261223-report-delay-loss-4-r2` / `20261223-response-delay-loss-4-r2` | report/retry 响应延迟 + 真实丢包 | PASS | 各 4/4 CQE，1 drop，1 真实 retry；response retry_fetch=1256 cycles（+200），report retry_fetch=1340、首 report=460（baseline 1056/260） |
| `20261223-dma-delay-4` | DMA completion 延迟控制 | PASS（无丢包） | 4/4 CQE，0 drop/0 retry；不是 recovery 证据 |
| `20261223-dma-reverse-8-r4` | DMA completion 逆序 | PASS | 8/8 CQE，1,024 DMA B，0 drop/0 retry；实际 globalSeq 完成顺序 0..5,7,6；早期 r3 final-request deadlock 保留 |
| `20261223-concurrent-retry-128` | 正常流量与重传并发 | PASS | 128/128 CQE，2 个真实 drop（PSN256/320）、2 个真实 M11 SENT/M3 retry commit、128 releases、16,384 DMA B；有界 loopback，不是持续网络 goodput |
| `20261223-out-of-window-no-retry-4-r2`–`-r4` | stale-PSN code3 隔离期望 | FAIL / 失败期望保留 | r2–r4 各 4/4 CQE、0 retry、0 `rx_error`；stale PSN256 被 production 归为 `RQ_DUPLICATE` 并产生 feedback，不产生 code3；不得改名为 out-of-window PASS |

历史 `20261223-negative-no-retry-4-r4` 的旧 FAIL `validation.json` 保留；后续独立重算为
EXPECTED_INCOMPLETE，但未覆盖历史判定。新的 successor 使用独立 run ID。

## 持续负载与复用

- 320 消息运行使用同一输入 slot，覆盖 320 次 allocate；M9 record handle 实测跨越多次回绕。
- PSN 按**实际 packet 数**递增；多包消息不能按消息数递增 PSN。
- 生产 16-packet journal/window 是硬边界；harness 在提交后续消息前等待真实 release。
  对超过 16 packet 的消息，harness 分块提交并在块间等待真实 M9 release；这明确限制
  in-flight，不声称无约束 22-packet 并发支持。
- 早期 mixed r3/r4 在 msg24 的 11/22 packet 处停止，r5/r6 为开发中断，r7 取消；
  均保留原始事件和明确状态。r8 使用严格分块反压达到 1024/1024 CQE、7,424 packet
  commit/release，但独立 checker 因 41,728 个 canonical identity 错误判 FAIL：原始事件
  并未重复，而是 packet 端点只写 `packet_index`、未写 E5 所需的 `index`。r8 原样保留且
  不进入 aggregate。Emitter 已补真实 packet/PSN `index`；回归证据为
  `results/experiments/E2/checker-unit-tests.log`（14/14，无 skip）。r9 进一步发现 DMA 端点
  缺少 canonical index，已补真实 `global_seq` 并保留为 CANCELLED；r10 重新执行。
- 原 E2E 测试的 64 KiB MR 不足以容纳 320 个不相交消息地址；实验配置 256 MiB
  virtual region，未修改 RTL。

## 故障矩阵状态

| 维度 | 状态 |
|---|---|
| no-loss 320 | PASS |
| loss without retry | EXPECTED_INCOMPLETE（精确残留对账） |
| single loss + 真实 M11/M3 | PASS（4 消息与 320 消息）；早期取消运行保留但不作为结果 |
| burst / tail loss | tail PASS；新增 20261226 burst2 与 burst3 mixed4 PASS，实际连续 drop 后由真实 M11/M3 恢复，见末节。早期 3-drop code17/中断仍保留；它们不能推导 production RTL 缺陷 |
| 正常 + retry 并发 | 本地 `concurrent-retry-128` PASS：128/128 CQE，2 真实 drops + 2 真实 M11/M3 retry commits + 128 releases；legacy live 另有正常/重传路径，但两者都不是 sustained network goodput |
| duplicate / out-of-window | duplicate PASS（第二次 occurrence 明确）；超窗 code3 精确一次，但 held msg1 触发 1 retry；no-retry 拒绝专项待执行。额外 4 组 stale-PSN 隔离尝试均保留：r2–r4 原始事件为 4 CQE、0 `rx_error`，stale PSN256 被按 duplicate/feedback 处理而非 code3；不得改名为 out-of-window PASS |
| report / response delay | 真实丢包 successor PASS：各 1 drop / 1 retry / 4 CQE；早期无丢包运行仅控制路径 |
| stale report | 20261226 `stale-active-exact-disk-transaction-r2` PASS：真实 gen1 先摄取，再摄取 gen2；hole pending 时从磁盘读回完整 header/hole/notification 重注入 gen1，production runtime 拒绝且不产生额外 retry；随后真实恢复。仅同 session/epoch 的旧已见 generation，不覆盖 stale epoch/session |
| DMA reverse / latency | latency 控制 PASS；reverse successor r4 PASS：8/8 CQE，实际 globalSeq7 先于 6 完成；早期 reverse harness FAIL/deadlock 保留 |
| runtime latency scan | **有界单 QP7 PASS**：预声明 0/32,000/48,000 ns dispatch delay 三点，各 4/4 CQE、1 真实 drop、1 真实 M11 SENT/M3 retry、4 releases，软件虚拟时间 recovery latency 为 64,000/96,000/112,000 ns。不是 RTL FCT、硬件时间或尾延迟分布。96,000 ns 点触发 `STALE_NS` 刷新边界，真实恢复存在但不满足预声明 timeout 契约，保留 FAILED；r1–r3 FAILED、r4 QPN11 code17 INTERRUPTED 均保留。汇总见 `runtime-scan-summary.csv/json` |
| 4-QP/QPN11 | 早期 harness 使用跨 QP 的全局 PSN，而每个 QP 初始 PSN 均为256，导致 QP11 首包257真的缺256；不是已证明的 RTL 缺陷。改为每 QP 独立 PSN 后，20261226 四 QP mixed32 与 singleloss320 PASS。早期无效 VPI/name trace 和 code17 失败全部保留；新的 direct-instance edge observer 经外部 packet/ACK/CQE 对账，见末节 |
| PSN wrap | 默认使用受控非 wrap 边界 `0x100`；wrap 诊断需单独定位 |
| reset in-flight / snapshot reset | BLOCKED：`mkTestE2e` 未导出 `resetQp/resetComplete` |
| MRC/8×8 live | BLOCKED：E2E 无 M3 EV/path 配置，bridge 强制 `mrcMsnValid=0` |
| 1000+ mixed | PASS：r10（r8 因 identity emitter 缺失判 FAIL，原样保留） |

## Checker 与负控制

`experiments/reliability/checker.py` 只读取 `manifest.json`、`events.jsonl` 和归档
source/harness 指纹，不信任 `observed.json` 或 summary。它检查：

- 非空 JUnit、进程成功、唯一 terminal marker；
- accepted/CQE/DMA 字节、commit/release 一一对账；
- 真实 RETRY commit、M11 SENT、wire arrival 的因果顺序；
- release 不早于原 commit，且不晚于 terminal CQE；
- negative-control 的 release PSN 集合必须精确等于已完成 CQE 集合；
- 缺失事件、改字节、假闭环、错误 source 指纹必须拒绝。

当前 checker 单元测试 **14/14 PASS**，另有 run-status **3/3 PASS**；两项独立保存于
`results/experiments/E2/checker-status-tests-17-current.log`。此前在历史 burst
fixture 上暴露的 `burst_target_msg` 缺失问题已修复：checker 从实际 drop 集合推导唯一目标，
要求连续 PSN 与逐包真实 retry；缺失或多目标返回结构化 FAIL，不再抛出 `KeyError`。
原始 8 ERROR 失败日志保留为 `checker-unit-tests-burst-keyerror-failure.log`。
两个历史 burst-labeled 运行各只有一次丢包，新 checker 判 FAIL；旧 manifest/validation
的 PASS 是 superseded 历史判定，不能覆盖新的原始事件重算结果。逐 run 的
`revalidation-burst-scope.json` 保存原始状态、新判定、checker SHA 与
`SINGLE_DROP_NOT_BURST` 分类；原始 manifest/validation/events 未改写。
`checker-unit-tests-current.log` 保留早期 standalone `ModuleNotFoundError` 调用失败；
`checker-unit-tests-with-cocotb-path.log` 保留此前 10/10 结果。当前测试自行将实验
`cocotb/` 加入 `sys.path`，不依赖调用者额外设置。复现命令：

```bash
PYTHONPATH=/home/ziheng/rdma-ji/open-rdma-rtl/shared/python \
  /home/ziheng/.venvs/rdma-cocotb2/bin/python3 -m unittest discover \
  -s /home/ziheng/rdma-ji/open-rdma-rtl/experiments/reliability \
  -p test_checker.py -v
```

## 已知失败与取消（保留）

- 初始 conda GCC16 `-Os` 编译停滞；改用实验本地 `/usr/bin/g++ -O0` 构建模型，
  cocotb 仍为 Python 3.10 / Verilator 5.048。Verilator make helper 使用仓库
  `shared/tools/verilator_helpers/python3` 隔离 Python 3.13，避免 SRE 路径污染。
- `RETX_TX_TAP_RESERVE_DENIED`：开发 harness 曾无界提交，超过生产 16-packet window；
  另一次 mixed-size 失败是 PSN 按消息而非 packet 分配。均已在 harness 修正，RTL 未改。
- QPN11 原始 BTH 字节正确，实际出现的是 code17 `RX_PENDING_TIMEOUT`（见
  `shared/bsv/rx/RxTypes.bsv` 110–127）；早期开发记录曾误标为 `RX_BAD_HEADER`，
  现按枚举更正，不能把后续 timeout retry 称为恢复。
- 取消的运行 manifest 明确标记 `CANCELLED`，不进入 aggregate。

## 复现命令

```bash
export PATH=/home/ziheng/rdma-ji/open-rdma-rtl/shared/tools/verilator_helpers:/home/ziheng/.local/opt/rdma-sim/bin:$PATH
PY=/home/ziheng/.venvs/rdma-cocotb2/bin/python3
$PY experiments/reliability/run_case.py --scenario no_loss --count 320 --qp4 0 \
  --reuse-build --run-id <new-run-id>
$PY experiments/reliability/run_case.py --scenario single_loss --count 4 --qp4 0 \
  --reuse-build --run-id <new-run-id>
$PY experiments/reliability/aggregate.py
$PY -m unittest discover -s experiments/reliability -p test_checker.py -v
```

## 聚合与图

- `results/experiments/E2/reliability-summary.csv/json`：20 个当前独立 PASS/EXPECTED_INCOMPLETE
  运行；生成时对每个候选重新运行 domain oracle，并验证 manifest artifact 与归档
  source/harness 指纹。FAIL/CANCELLED/INTERRUPTED 不进入聚合。历史 manifest 的 PASS 计数
  可能包含已被 `revalidation-burst-scope.json` supersede 的 burst-labeled 运行；以当前
  aggregate 与逐 run revalidation 为准。
- `results/experiments/E2/lifecycle-ledger.csv`：10,112 行真实
  `allocate_input_slot` / `release` 事件；没有合成 allocate/retire/reuse 动作。
  1024 mixed 实测 input generation 0–1023、slot 3 复用 1,024 次、1,024 个唯一 release
  handle（最大 16,322）、起始 PSN 256、最后消息起始 PSN 7,658。物理 replay retirement
  仍无观察端口，不能声称已验证。
- `results/experiments/E2/validated-case-counts.svg` 由 aggregate CSV 直接生成，
  SHA-256 `1fb22699fdb72e0c9a5b251ac0d031b717a4c813a1868867c9bb4cffcb27ac30`；
  源 CSV SHA-256 `65ff274abdea79efb078d636fc21f533ed9162f9f2c935ff480dee26ac7baa19`。
  仅绘制已验证场景的消息数，不绘制失败运行或尾延迟分布。

上述 SVG 仅是场景计数图；loss/reorder sweep 与 latency distribution 的论文图尚未生成，
不得声称已完成 Fig. 3/Fig. 4。完整 E2 **尚未完成**。

## 2026-12-26 本地 RTL 后继实验与独立复核

### 对既有声明的验证

重新读取 raw events、manifest、归档 harness/source hashes，而非仅信任 summary：

| 原 run | 当前原始产物重算 | 边界 |
|---|---|---|
| `20261223-single-loss-320-1qp-r5` | PASS，320/320 CQE，1 drop / 1 real retry，40,960 DMA B | 本地 M2–M11 |
| `20261223-no-loss-1024-mixed-r10` | PASS，1,024/1,024 CQE，7,424 commit/release | 本地 M2–M11 |
| `20261223-concurrent-retry-128` | PASS，128/128 CQE，2 drop / 2 real retries | 本地 M2–M11 |
| `live-gpu-20261223` | 保存原始产物复核 PASS，6 消息/4 QP，三控制 | **不是**重新执行 live，也不是持续实验 |

复核及 checker 字节归档见 `results/experiments/E2/20261226-local-revalidation/`。
旧 1024 run 只按其原始证据重算，不把它解释成新的四 QP 1024 或本次 binary rebuild。

### 已确认并修正的两个 harness 缺陷

1. **重复 DMA 消费者**：此前本次 agent 的 cleanup 改动令 `cleanup_tasks = tb._tasks`，
   又对同一 list 追加第二组 `dma_lane(i)`，每个真实 DMA FIFO 同时由两个协程读取。
   它使 descriptor 与 payload 被不同消费者交叉取走，不能据此声称 RTL 数据损坏。
   删除重复消费者后，同地址的 uniform4 与 mixed4 控制均 PASS；新增 AST ownership
   regression 要求每 lane 仅启动一套 DMA consumer。
2. **跨 QP 使用全局 PSN**：每 QP 配置 initialPsn=256，但旧 harness 将 QP11 的首包赋成257，
   人为制造该 QP 的首洞。现按每 QP 实际 packet 数独立递增，retry-result 也按 QPN+PSN
   归属。旧 `--qp4 1` 实际只有两个 QP，未改写旧 manifest；新增 `--qp-count 4`
   真实配置 QPN7/11/19/23。

**撤回此前“+78 等于 74-byte MRC header +4-byte pad”的解释。** 本实验是 legacy-private，
字节常数差本身不能推导 header 偏移。源码差分已定位 duplicate-consumer race；+78 仅是
那组错误配对的原始观测，不是 production RTL 缺陷或 wire-profile 证据。

`20261224-stale-report-real-save-reinject-r12` 和 `20261224-stale-report-active-pending-r4`
的历史 manifest/validation PASS 保留，但它们的归档 harness 含重复 DMA consumer，新的
checker 对它们返回 FAIL（superseded），不纳入当前 aggregate。后者也未先 ingest gen1，
所以不能称“旧已见 report”试验。旧失败、无界 trace 和错误解释均未删除。

### 新的独立 PASS 矩阵

| 新 run | 输入 | 独立结果 |
|---|---|---|
| `20261226-uniform4-single-consumer-rawbytes` | 4 ×128 B，1 QP，无丢包 | PASS，4 CQE /512 DMA B |
| `20261226-mixed4-single-consumer-rawbytes` | 64/128/1024/5120 B，1 QP，无丢包 | PASS，4 CQE /6,336 DMA B /29 packet release |
| `20261226-burst2-mixed4-occurrence-r2` | 上述 mixed4，连续丢 PSN258/259 | PASS，2 actual drops，5 M11 SENT /5 real M3 retry commits，全部 DMA/CQE/release 对账 |
| `20261226-burst3-mixed4-edge-observed` | mixed4，连续丢 PSN258/259/260，direct-root observer | PASS，3 actual drops，5 M11 SENT /5 real M3 retries，4 CQE /6,336 DMA B /29 releases，0 code17 |
| `20261226-burst3-mixed4-no-observer-control` | 完全相同 workload/loss，无内部 observer | PASS，同样3 drops /5 real retries /4 CQE；排除 observer 作为恢复原因 |
| `20261226-qp4-per-qp-psn8-control` | 8 ×128 B，四 QP，无丢包 | PASS |
| `20261226-qp4-mixed32-per-qp-psn` | 32 mixed messages，四 QP | PASS，32 CQE /50,688 DMA B /232 packet release |
| `20261226-qp4-singleloss320-per-qp-psn` | 320 ×128 B，四 QP，首包丢失 | PASS，320 CQE /40,960 DMA B /320 release /1 real retry；57 s wall pilot，300 s watchdog |
| `20261226-stale-active-exact-disk-transaction-r2` | 4 ×128 B，1 QP，真实丢包与 active stale report | PASS，完整交易从磁盘重读并拒绝，最后4 CQE /512 DMA B /1 real retry |

2/3-drop 的 **5 个 retry 不等于5次丢包**：丢失 first packet 时，后续原始 continuation
PSN261/262 已真实到达 RX，但未建立 message context，仍在 pending；M9 report 将它们也列为
unACKed holes，production timeout policy 因而重传 PSN258–262。checker 要求每个实际丢失
PSN 均有独立 M11/M3/arrival 因果链，并保留额外重传开销，不人为过滤它们。

burst3 timeline（2 ns model cycle）：drop258/259/260 在2283/2299/2315；retry input
submission258–262 在3154–3158；M11 SENT 在3180/3201/3222/3243/3262；M3 retry commit
在3184/3205/3226/3247/3267；msg3 CQE 在3553，msg4 CQE 在4640。
`retry_fetch` 仍是 CPU retry-input submission 的历史事件名，**不是内部 fetch memory 的实测端点**。

### 真正的 active stale-report 交易

新 v2 不再把初始化的 list 或普通 ingest 当成 stale rejection：

- cycle460：真实 NIC header/hole/notification handshake；保存 header ABI bytes、HoleEntry
  ABI bytes 与完整 notification；真实 ingest gen1，返回 accepted；
- cycle659：真实 gen2 仍有 PSN256 hole，并已 ingest；随后从磁盘重新读取 saved file 的
  **header、holes、notification 三者**，调用 production `Runtime.ingest_report` 重注入 gen1；
- 返回 false，duplicate counter 恰好+1；cache report/global generation/deadline/retry_requests
  的 before/after 完全相同，`new_retry_requests=0`；此时尚无 CQE，也尚未提交真实 retry；
- cycle1675：真实 timeout retry input；1695 M11 SENT；1700 M3 RETRY commit；1774 msg1 CQE；
  1990 最终 gen8 无 hole，4/4 CQE，另一次 post-completion 旧 gen1 重注入仍被拒绝。

此证据仅覆盖 **同 session/epoch 内旧已见 report generation**。不宣称 stale epoch/session、
stale ACK/SACK 或跨 physical reset 安全。

最终 r2：saved-file SHA-256
`3e69f3514d53cc66a2356739137b398f23aa20da15aadf40414fa9ed708ba8ca`；
events SHA-256 `3de9dae6fa6e138f7447f35ef1938533f41fde665c8ee2251507c18a792b9707`；
reinjection artifact SHA-256
`28cbc8e5a24aff091170274ebeb00671fa09215286e952243afd9b116204a8dc`。

独立 checker 验证 NIC transaction → saved bytes → 磁盘 read hash → runtime injection/rejection，
并比对原始 report、hole bytes、notification、gen1/gen2 ingest 顺序及完整 runtime state。
负控制故意在重新计算 CRC/文件 hash 后改 header/hole bytes，也必须失败。

### 可信 M6 binding 和有界物理 retire/reuse

`vpi/main.cpp` 把实际被 eval 的 `Vtop*` 交给只读 observer。内部 handshake 在 **pre-eval
rising edge** 采样一次，记录 ENQ+FULL_N 或 DEQ+EMPTY_N，不从重复 level 值推断次数；
sequential commit 后的 allocation bitmap 另行采样。所有时间均为 ps/2000。

`check_diagnostic.py` 从原始内部和外部事件独立验证：

- 每 QP 初始 ACK=initialPsn−1 的 configure witness；packetReg 的原始 QPN/PSN 对上实际 wire
  arrival；CQE 前有相应内部 cumulative ACK；不把 reset-random registers 当有效事务；
- raw `RetxSentEventHw` 解码出的 replay handle 与 QPN/PSN/record handle 对上外部 release；
- allocate → sent → retire-accept → store-retire → M9 retired-ACK-consume 恰好一次，完整 handle
  不重复，store retire 同拍清除物理 allocation bit；
- 同槽新 generation 必须在旧 handle retired ACK 之后分配，末尾 allocation bitmap 必须为0。

burst3 的诊断 PASS：29 个完整 replay handles，5类 handshake 各29次，23次真实物理槽复用；
`physical-ledger.csv` 保存原始事件对账。4-message pilot 同样 PASS，4 handles、0 reuse。
原始 PSN261/262 在2384/2651进入有效 pending scan（age0、context invalid），分别最高只到
age4/3；3485/3505在 retry 已建立 context258..262 后 requeue，未接近 age15 timeout。
`m6-pending-burst3-causal.json` 保留逐条 scan 状态。无 observer 控制的109个外部关键事件
周期/身份/hash完全一致，见 `observer-control-comparison.json`。
不声称覆盖 generation 数值耗尽/回绕，也不声称 snapshot/reset-inflight。

### 原始产物、测试、成本与边界

- 每个新 run 独立保存 source/harness byte snapshot、source hashes、binary SHA、JUnit、日志、
  events、oracle/validation。复用原有编译模型；旧 manifest 的 `cpp_optimization` 默认标签
  不能当作 reused binary 的编译 flags，采用 `compiled_model.sha256` 识别执行文件。
- 新事件保存 accepted payload hex 与实际 DMA data hex，checker 按地址重组字节后逐字节比较，
  不能靠 payload 长度或 testcase 内 assert 代替独立内容校验。
- 每个实际 arrival occurrence 有独立 index；原始 continuation 和后来的真实 retry 均保留，
  不是删除重复事件来通过 E5。初次 two-drop run 因 identity collision 判 FAIL 原样保留。
- 单元测试 **48/48 PASS**：21个新 exact-transaction/byte/ownership/edge 负控制，加原有
  checker/status/saved-live 测试。`20261226-local-revalidation/unit-tests-48.log`。
- `make preflight` PASS。本次未重复 coordinator 的全量 short/negative 回归。
- 所有新复用仿真有 wall-clock watchdog；observer 有20,000 sample上限。未启动无界 live、
  没有改变生产 timeout/assertion/window 或 RTL 以迎合指标。

复现（当前目录为 repo root）：

```bash
PY=/home/ziheng/.venvs/rdma-cocotb2/bin/python3
$PY experiments/reliability/run_case.py --scenario burst_loss --count 4 --qp-count 1 \
  --all-sizes --burst-size 3 --reuse-build --watchdog-seconds 120 --run-id <new-id>
$PY experiments/reliability/run_case.py --scenario stale_report_active --count 4 \
  --qp-count 1 --reuse-build --watchdog-seconds 120 --run-id <new-id>
$PY experiments/reliability/checker.py results/experiments/E2/<run-id> --read-only
PYTHONPATH=shared/python $PY -m unittest discover -s experiments/reliability -p 'test_*.py' -v
```

### 尚未闭合的 E2 范围

- 本地完整链路仍从 M2 输入，不是 M0/M1 raw-doorbell；持续 legacy ns-3 live 与 MRC/8×8 live
  由 coordinator 另行推进，本节不声称已实现，也不把 routed64 trace replay 当作 live。
- `E2eTopIfc` 没有 resetQp/resetComplete。正常 ACK 后的物理 retire/reuse 观察已经实现，
  但本地 reset-inflight、snapshot reset、stale-generation isolation 尚未由该完整链路证明。
  coordinator 的独立 M9+production-store seam 不自动等于完整 M2–M11 reset 验收。
- 独立 fetch 阻塞/恢复、ring满/credit扫描、PSN wrap、stale epoch/session、随机 loss/reorder
  分布和占用/公平性矩阵仍需专门实验。不能把本节确定性有界点替代整个实验设计。

**总体 acceptance 仍未完成。** 新结果支持确定性本地可靠性和有界资源生命周期，不支持
硬件频率、网络线速、持续 live goodput 或标准 MRC 互操作结论。
