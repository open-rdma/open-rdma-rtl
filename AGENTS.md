<!-- bmad:context -->
<!-- Verified 2026-10-23. Managed by bmad-project-context; edits inside this block are replaced on refresh. Keep anything you want preserved outside the markers. -->

## OpenRDMA-flow

RDMA 数据通路的模块化 BSV/cocotb 树：TX 为 M0–M3，RX 为 M4–M8，软件协同重传 MVP 为 M9–M11。模块在仓库内可独立构建，但公共类型、Python model/BFM、runner 和 Make 规则由根级 `shared/` 唯一提供，不能再把单个模块目录脱离仓库复制运行。

## Where things are

- M0–M11 的目录物理映射只维护在 `shared/make/modules.mk`；目录统一为 `m编号_职责名`，其中 M0 是 `m0_doorbell_analysis`。
- 公共 BSV：`shared/bsv/{common,tx,rx}`；Retx 生成 BSV：`shared/generated/retx/bsv`。
- 公共 cocotb：`shared/python/openrdma_flow_tb`；production Retx codec：`shared/generated/retx/python/openrdma_flow`。
- 跨模块连接：`integrations/tx`、`integrations/rx`、`integrations/retx`（M9/M10/M11 seam）、`integrations/e2e`（TX-RX-Retx 完整数据链路）。
- Retx schema/generator/test：`shared/contracts/retx`；host reference policy：`retx_runtime`。
- `integrations/e2e` 的 TX tap / replay store / RX feedback bridge / M11→M3 bridge 是该 integration 的局部模块，不属于 M0–M11。
- `reference/rx-mvp-legacy/` 是只读归档，不得进入 BSC path、Python import 或 active 门禁。

## Running and verifying

- cocotb 必须显式传 `PYTHON=<cocotb 2 解释器>`；默认 `SIM=verilator`，negative 套件使用 Icarus。
- 改动前先跑 `make preflight`；它检查共享 package 唯一性、Python import origin、Retx manifest 和归档 checksum。
- 全量 short：`make test-all PYTHON=…`；long：`make test-long PYTHON=…`；negative：`make test-negative PYTHON=…`。
- 单模块示例：`make -C m2_packet_assembly test PYTHON=…`；集成示例：`make -C integrations/tx test PYTHON=…`。
- 完整 TX-RX-Retx 链路：`make test-e2e PYTHON=…`（等价于 `make -C integrations/e2e test`）。
- `make generate-retx` 是唯一允许更新 Retx 生成物的入口；普通 build 只校验，`make clean` 不删除生成物。

## Conventions that differ from defaults

- active tree 中 `CommonTypes`、`TxTypes`、`RxTypes`、`RetxTypes` 各只能有一个 package 定义；禁止恢复模块内镜像或依赖 `bsc -p` 顺序。
- Python 公共代码使用 `openrdma_flow_tb.*`，production Retx codec 使用 `openrdma_flow.retx.codec`；禁止测试自行注入 sibling 路径。
- 分片与 wire header 分离：M2 只产出语义 `PacketDescriptor` 与 payload，Ethernet/IPv4/UDP/BTH/RETH 只在 M3 `MrcHeaders.bsv` 生成。
- 默认 wire profile 是 `WIRE_LEGACY_PRIVATE`；`WIRE_MRC_IPV4_ECMP_NO_ICRC` 是实验路径，现有 TX 与本地 RX 数据平面回环，但不是标准 MRC 互操作。
- MRC 的 EV entry 通过 `pathId` 指向 IPv4 Path Table；Path Table（`MrcPathTableEntry`）只选择
  TX 侧 IPv4 outer destination、local port 和 channel，不是 IPv6/SRv6/uSID，也不改变 MRC 头布局。
- 物理目录变化必须先更新 `shared/make/modules.mk`，构建脚本和 Archify 不得重新散写 sibling 路径。

## Known pitfalls

- `TxCommit` 是 packet 进入 M3 per-channel buffer，不是上线或 ACK；`TxEgressEvent` 也不是 MAC 上线时刻或 RTT 起点。
- `integrations/retx` 只连接 M9/M10/M11 seam；完整闭环在 `integrations/e2e`，不要把 seam 测试当成完整重传数据链路。
- E2E 的丢包来自测试侧 wire model（frame 不注入 RX）。ICRC/CRC 未实现，因此不能检测 payload 位翻转。
- M9 的 SACK/release 不等于物理回收；复用需要 replay allocation/retire/retired 和 M11 lease-done 握手，不能悬空这些 sideband。journal 的 SACK 事实保留到累计 ACK。QP reset 的资源完成不等于 TX/M3/外部 DMA 已排空；具体所有权及有限 generation 契约见 `integrations/e2e/README.md`。
- 未实现、不得声称合规：ICRC、IPv6/SRv6/uSID、128-bit outer destination、Path Table
  generation/MTU/ECMP hash 策略、WriteImm、TSETH、on-wire SACK/NACK/Probe，以及标准 MRC 互操作。
  RX 已支持本地实验 `WIRE_MRC_IPV4_ECMP_NO_ICRC` 的 M5/M6 数据平面解析与 admission；该 profile 对所有 MRC opcode 使用 74 字节头，不是标准 54 字节 continuation。新的 MRC RX RTL 尚未重新做 Quartus/post-fit 时序签核，不能沿用旧 legacy RX 的 400 MHz 结果。

<!-- /bmad:context -->
