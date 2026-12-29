# integrations/e2e — 完整 TX-RX-Retx 数据链路

本目录把 `M2/M3`、`RxTop (M4–M8)`、`M9/M10/M11`、replay store 和 CPU 侧
`retx_runtime` 策略连接成一条可仿真的完整数据链路。它不同于 `integrations/retx`：
后者只验证 M9/M10/M11 的 seam，本目录才真正把重传插回 M3 主数据流。

```text
context/payload -> M2 -> TX tap -> M3 -> wire model -> RxTop (M4-M8)
                           ^                              |
                           |                       RX feedback tap
                     M11 -> bridge                       |
                           ^                          M9/M10
                           |                            |
                     replay store <-------- packet tap / sentEvent
```

## 组件

| 文件 | 作用 |
|---|---|
| `src/E2eTop.bsv` | 顶层：连接 M2、M3、RxTop、RetxTop 与四个 integration 局部模块 |
| `src/RetxWqeMonitor.bsv` | 旁路 MessageContext，向 M9 注册 WQE，并按 message 顺序返回 recordHandle |
| `src/RetxTxTap.bsv` | 逐 packet `packetReserve`、`sentEvent`，捕获 payload 到 replay store |
| `src/RetxReplayStore.bsv` | 64 slot × 32 × 128 B 的 packet payload snapshot；供 M11 fetch |
| `src/RxFeedbackTap.bsv` | 把 RX ACK/SACK/NAK 同时送入 M9 scoreboard 和 CPU 观测端口 |
| `src/RetxM3Bridge.bsv` | M11 内部 descriptor/beat → TX 公共类型，固定 `TRAFFIC_RETRY` |
| `cocotb/e2e_cpu.py` | CPU：codec + `retx_runtime` 的 report 摄取与 SACK-hole 重传决策 |

## 数据流

1. **正常路径**：`context/payload -> M2 -> M3 -> 四通道 frame -> RxTop -> DMA -> CQE`。
   TX tap 只观察和登记，不修改 first-traffic descriptor/payload。
2. **丢包发现**：wire model 丢弃一个 frame；RX 仍然接收后续 packet，M6 产生 SACK。
3. **CPU 监控**：RxFeedbackTap 把 feedback 送入 M9；CPU 取 snapshot，M10 生成
   ReportHeader + HoleEntry + Notification。
4. **重传决策**：CPU 用 `openrdma_flow.retx.codec` 校验 ABI，用 `retx_runtime` 的
   SACK-hole 阈值策略生成 `RetryEntry`，写回 NIC。
5. **重传执行**：M11 经 M9 admission，按 replayHandle 从 replay store 取回 payload，
   发出 `M3Desc/M3Beat`；bridge 将其送进 M3 的 `retryDescriptorIn/retryPayloadIn`。
6. **链路分配**：M3 在 packet 边界优先服务 retry，但每个 packet 一旦开始就完整发送；
   主 message 的 packet 序列不丢失、不乱序，retry 只占用一个 packet slot。
7. **恢复**：RX 收到重传 packet 后推进 cumulative ACK，ordered retire 放行，CPU 下一条
   report 的 hole 清零。

## 测试

```bash
make -C integrations/e2e test PYTHON=<cocotb2 python>
# 或从根目录
make test-e2e PYTHON=<cocotb2 python>
# 四态仿真交叉检查
make -C integrations/e2e test SIM=icarus PYTHON=<cocotb2 python>
```

`test`/`test-long` 会核对 JUnit XML，要求五个用例完整通过且无 failure/error/skip；
不能仅凭 simulator/runner 的退出码判定成功。`check-results SIM=...` 可独立复核已有 XML。
测试台将全部 BSV `EN_*` 输入初始化为 0（包括未使用的方法），以免四态仿真下的 X
污染方法就绪条件；结束时取消并等待所有后台任务，避免 cocotb 2.1 嵌套 timeout
协程未清理完成而产生失败。共享 runner 同时包含 `BRAM1.v`、`BRAM2.v`，支持当前
联合 RX 树生成的两种 BRAM primitive。

| 用例 | 内容 |
|---|---|
| `test_normal_tx_rx_path` | 无丢包：只走 TX→RX，CQE/DMA 数据正确，CPU report 无 hole、无 retry |
| `test_cpu_driven_retry_keeps_main_dataflow` | 丢 1 个 packet：CPU report→RetryEntry→M11→M3 retry→RX 恢复；断言 retry commit 严格落在主 message 首尾 commit 之间，两条 message 的 DMA/CQE 均正确 |
| `test_timeout_tail_loss` / `test_timeout_single_packet_loss` | 无三个后续 SACK：持续轮询无进展 report，虚拟时间到期后真实 M11/M3 重传，检查 DMA 字节、CQE 和 runtime 终态 |
| `test_sustained_reuse_wrap_and_timeout_replay` | 96 条消息跨 PSN wrap；每 12 条丢 1 包，用真实 CPU timeout 重传，核对所有 DMA 字节、CQE、唯一 release |

`make -C integrations/e2e test-replay PYTHON=... BSC=...` 单独验证 replay store：
完整写入后才可读、旧 handle/旧 writer 隔离、4096B 阻塞 fetch 的所有权，以及重复取消部分写入后复用。

## 资源所有权和序号契约

- M10 `report_generation` 是同一 NIC session 内、跨所有 QP 的有序 32 位发布序号；
  QP epoch 更替不重置该序号。CPU 在全局序号空间检查 gap、重复、陈旧和回绕；真实 gap
  保守地要求各缓存刷新。适配层必须按发布顺序交付通知；乱序交付不作为新报告接受。
- 首个 outstanding report arm timer；累计 ACK 前进和一次成功 replay 的终态 rearm；
  无进展 report/accepted/重复终态不延后 deadline，全部 ACK 后 cancel。SENT 后至少等新的 ACK
  deadline 到期才可重新规划；轮询不能把已拒绝或耗尽 retry limit 的终态请求重建成 attempt 0。陈旧 metadata
  必须先刷新，包含 backoff 重新发射路径；OnDemand 的硬件闭环仍未实现。
- M9 拥有 WQE record 和 packet journal。SACK 的 release 仅是一次性的 packet 通知，
  不代表物理槽位可复用。SACKED journal 保留到累计 ACK，以保存后续 snapshot 的 SACK 事实。
- record/replay handle 含槽位低 6 位和高 26 位 generation。每次分配推进 generation；
  generation 耗尽时 fail closed，不回绕。物理 reset 后必须排空旧事务并使用新的 NIC session；
  不承诺跨物理 reset 重用同一 session 的历史 handle 安全。
- 成功 admission 获取 replay lease，覆盖排队的 grant、fetch 和 M11 的完整 payload 拷贝。
  M11 将末 beat 拷入独立 M3 FIFO 后返回 `retryDoneOut`；这不是 MAC egress 或远端 ACK。
  reset 对尚未 release 的 reserved/sent packet 发一次取消 release；已 SACK 的 packet 不重复发。
- journal 累计 ACK 或 reset 后，必须等 release 元数据捕获、snapshot/admission 多周期读取结束、
  lease 归还，才向 store 发 retire。store 在无活动/排队 read 后确认退休，M9 收到完整 handle
  的退休 ACK 后才清有效位。record 还需等待其所有 journal 引用退休。
- store 在 allocation 后核对完整 handle，按序提交实际 memory writes；所有预期 beat 提交后
  才 ready。部分写入允许在无读者时被 reset/cancel 退休；迟到旧 writer 被完整 handle 检查丢弃。
- M9 的 `resetQp` 为异步资源管理请求；`resetComplete(qpn)` 表示该 QP 的 M9 资源已退休，
  generation 保留。重新 configure 必须无活跃资源且使用新的 epoch，否则断言拒绝。
  外部控制器仍须先停止并排空 TX tap/M3/外部 DMA；此接口不取消已经产生的 wire/DMA 副作用，
  不等同于完整 RNIC 在线 reset。缺失 fetch 响应仍可能无限等待（F06），不会强行复用 lease。

## 边界

- 丢包由测试侧 wire model 注入；ICRC/CRC 未实现，不能检测 payload 位翻转。
- M10 输出 report 的字段值（struct 端口）；host ABI 的字节序列化和 CRC 由 CPU 侧
  `openrdma_flow.retx.codec` 在事务边界完成，E2E 不对 NIC DMA 写 host ring 建模。
- M9 的 record/journal 容量仍为 64，但累计 ACK 后按上述所有权握手回收；不是简单取模覆盖。
- M9 的 16-PSN window 由 CPU/RX feedback 推进；TX tap 在 reserve 被拒时 fail-stop，
  因此 E2E 场景保持 in-flight ≤16 packet。
- CPU runtime 最多管理 4 个 active QP context；每 QP 仍受 16-packet outstanding window 限制。
- E2E 从 M2 接入 TX；M0/M1 前端由 `integrations/tx` 的 M0 chain 单独覆盖。
- 未实现：IPv6/SRv6、WriteImm、TSETH、on-wire SACK/NACK/Probe、MRC experimental profile
  在 RX 侧的解析。
