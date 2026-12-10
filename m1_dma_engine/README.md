# M1 DMA Engine

本目录是 OpenRDMA-flow 的 M1 单元，包含：

- `src/DmaEngine.bsv`、`src/DmaPayloadCompactor.bsv`：production 源码；
- `src/DmaTypes.bsv`：M1 私有类型；`CommonTypes` 与 `TxTypes` 由根级 `shared/bsv/` 提供；
- `tb/TestDmaEngine.bsv`：仅用于 Cocotb 的透明接口 wrapper；
- `cocotb/sim_config.py` 与 `cocotb/tests/`：目标声明和 M1 专属测试；公共 model/BFM/runner 在 `shared/python/openrdma_flow_tb`；
- `tools/`：production RTL 依赖收集与 Quartus bundle 导出工具。

M1 在仓库内可独立 `make -C m1_dma_engine ...`，但依赖同一仓库的 `shared/`，不再支持脱离仓库复制。

## 环境

需要以下工具：

- BSC 2025.01.1 或兼容版本；
- Python 3 和 Cocotb 2；
- Verilator（默认 simulator）；
- Icarus Verilog（双 simulator 回归和 expected-fatal 测试）；
- Quartus（仅宿主工程集成时需要）。

可显式指定工具路径：

```bash
make test \
  BSC=/path/to/bsc \
  PYTHON=/path/to/python3 \
  SIM=verilator
```

## 编译与 Cocotb 仿真

```bash
# BSV 编译检查
make compile TARGET=dma

# 生成 Cocotb wrapper 层次并运行 13 个 short tests
make test TARGET=dma SIM=verilator
make test TARGET=dma SIM=icarus

# 512-message 随机长测试
make test-long TARGET=dma SIM=verilator

# 16 个协议断言 expected-fatal case
make test-negative TARGET=dma SIM=icarus

# M1 payload compactor smoke regression
make test TARGET=compactor SIM=verilator
```

Cocotb 的 HDL top 是 `mkTestDmaEngine`。该 wrapper 只重命名 Pipe 接口，不改变
`mkDmaEngine` 的数据通路。

## 导出 Quartus RTL bundle

```bash
# 直接以 mkDmaEngine 为 production top 生成可移动 bundle
make quartus-rtl

# 额外用 Icarus 和 Verilator 检查 bundle 的语法与层次闭包
make check-quartus-rtl

# 可选：真正执行 Quartus Analysis & Synthesis
make quartus-synth
make quartus-synth \
  QUARTUS_FAMILY="<目标器件 family>" \
  QUARTUS_DEVICE=<目标器件订货号>
```

输出位于：

```text
build/quartus/
├── rtl/                 # mkDmaEngine 层次及实际使用的 BSC primitives
├── dma_engine.f         # 从 bundle 根目录解释的相对路径 filelist
└── dma_engine.qip       # 可直接加入 Quartus 工程的相对路径 QIP
```

导出过程每次从空的 `build/production/bsc` 目录重新 elaboration，并通过 Bluetcl
递归收集真实层次依赖。bundle 会拒绝 `mkTest*.v`、缺失模块和同名源文件覆盖，避免
把 testbench 或陈旧 RTL 交给 Quartus。

在 Quartus GUI 中可以把 `dma_engine.qip` 加入工程；也可以在宿主 QSF 中加入：

```tcl
set_global_assignment -name QIP_FILE /absolute/path/to/build/quartus/dma_engine.qip
```

QIP 内部只使用相对于自身的路径，所以整个 `build/quartus` 目录可以移动。不要同时
手工添加 `rtl/*.v`，否则会重复定义模块。

`quartus-synth` 默认器件为 `AGIB027R29A1E2VC`，只运行 Analysis & Synthesis，
不能作为频率或时序通过的依据；其他板卡通过 `QUARTUS_FAMILY` 和
`QUARTUS_DEVICE` 覆盖。

## 450 MHz 核心布局布线与自动验收

```bash
source /home/ziheng/.local/share/rdma/env.sh
export PATH=/home/ziheng/.venvs/rdma-cocotb2/bin:$PATH
make timing-unit-test PYTHON=/home/ziheng/.venvs/rdma-cocotb2/bin/python
make timing-iteration PYTHON=/home/ziheng/.venvs/rdma-cocotb2/bin/python \
  QUARTUS_FAMILY="Agilex 7" QUARTUS_DEVICE=AGIB027R29A1E2VC TIMING_ARGS=--long
```

仿照 M4 的模块级 benchmark：`mkDmaEngineBenchmark` 为 chunk/completion 输入与
DMA request 输出添加有限寄存队列。completion 使用 pipeline FIFO，允许持续传输。
payload/done 保留 production 接口，避免提前消费最后 payload 并过早释放 message ID。
导出顶层 `m1_core_benchmark` 额外采样外部 reset；内部 reset 分布仍参与时序分析。

每次 `timing-iteration` 完成一次可审计迭代，而不是自动盲改 RTL：

1. 保存 M1/shared 源码快照、SHA-256、工作区 patch，并使用模块锁防止重复运行。
2. Verilator/Icarus 分别运行 production、benchmark、实际导出 RTL 的全部 14 项 short
   回归；`--long` 额外运行各目标的 512-message 随机测试。解析 XML，拒绝失败或跳过。
3. 验证 production 的全部 16 个 expected-fatal 协议断言。
4. 完整依赖闭包导出、Icarus elaboration、Verilator lint 后执行 Quartus synthesis、
   Fitter、STA；固定 2.222222 ns 周期、derived uncertainty、8 线程和 high performance effort。
5. 分析所有可用 PVT corner 的全体/核心寄存器 setup、hold、适用的 recovery/removal、
   最小脉宽及 Fmax；检查约束缺失、未约束路径和 Fitter 成功状态。
6. 所有适用 slack 非负且所有 corner Fmax/restricted Fmax 不低于 450 MHz 才通过。
   +0.3 ns setup 余量为优选项，不作为硬门禁；源码在运行中变化则拒绝结果。

产物默认位于仓库外的 `../timing-agent/m1-runs/<timestamp-id>/`，可用
`BENCHMARK_RUN_ROOT` 覆盖。包括日志、测试 XML、RTL bundle、工程、逐角前 30 条
最差路径报告和 `result.json`。Python 返回值 0/2/1 分别表示通过/有效时序失败/流程失败。
Quartus seed 可用 `QUARTUS_SEED` 设置。修改 RTL 后重新执行同一命令，旧结果不会被覆盖。

这是 **virtual I/O 的模块核心时序验证，不是板级 I/O 签核或可烧录工程**：只排除虚拟
端口到寄存器及寄存器到虚拟端口路径，没有内部 false path、multicycle 或放宽周期。
外部握手到核心的组合路径、板级 I/O 延迟、物理 pin、PLL、复位释放和 CDC 必须在
实际宿主工程中重新约束验证。Fmax 是 STA 结果，不代表已测量硬件实钟。


### 已验证结果（2026-12-05）

器件 `AGIB027R29A1E2VC`，Quartus Pro 25.1 Patch 0.36，seed=1；
最终运行目录 `../timing-agent/m1-runs/20261204-235128-0cacf3/`（相对于仓库根目录）。

| 迭代 | 最差 Fmax | 最差 setup slack | 结论 |
|---|---:|---:|---|
| 原始核心基线 | 239.92 MHz | -1.946 ns | 不通过 |
| 分段 popcount 流水线、传递有效字节数 | 422.30 MHz | -0.146 ns | 不通过 |
| 再寄存目标 slot 解码、简化 drain 控制 | 450.05 MHz | 0.000 ns | 五角全部通过 |

最终 hold 最小余量 0.000 ns，最小脉宽余量 +0.370 ns；约束检查和未约束路径计数均为零。
setup/hold 的 0.000 ns 是工具 1 ps 报告精度下的临界通过，**未达到 +0.3 ns 优选余量**。
Quartus 将输入的 2.222222 ns 周期向下量化成 2.222 ns（报告频率 450.05 MHz），
比目标 450 MHz 略严格；报告脚本仅接受这一量化区间，不允许更慢周期。

最终运行包含双仿真器的 90 项 short/long 回归、16 个协议断言 expected-fatal case；
最终源码 SHA-256 与快照一致。`result.json` 为机器判定入口，逐角报告位于
`project/timing_reports/`，完整 Fitter/STA 报告位于 `project/output_files/`。
基线因初版 clock-period 检查未容许量化而保留 `flow_failed` 原记录，修正后的同数据库
诊断另存 `20261204-225730-50a017/diagnostic-result-after-clock-check-fix.json`，没有覆盖历史结果。

## Production 顶层接口

Production top 是 `mkDmaEngine`，使用 `CLK` 和低有效 `RST_N`。其公开接口为 BSC
method handshake，而不是 AXI 或 Avalon：

| BSV 接口 | 方向 | packed 宽度 |
|---|---|---:|
| `chunkIn` / `DmaChunkReq` | 输入 | 130 bit |
| `dmaReadReqOut` / `DmaReadRequest` | 输出 | 157 bit |
| `dmaCompletionIn` / `DmaCompletionBeat` | 输入 | 1233 bit |
| `payloadOut` / `DmaPayloadBeat` | 输出 | 1202 bit |
| `messageDoneOut` / `DmaMessageDone` | 输出 | 65 bit |

调用 Action method 时必须同时满足对应 `EN_*` 与 `RDY_*`；读取 `*_first` 前必须检查
它的 `RDY_*`，不能把 `EN_*` 当成可永久拉高的 AXI `valid`。

## Quartus 交付边界

这里生成的是 **Quartus 可导入的 RTL 组件 bundle**，可以作为宿主 FPGA 工程的子模块，
也可以用 `mkDmaEngine` 做独立 Analysis & Synthesis。它不是特定板卡的 `.sof`。

生成可烧录 `.sof` 还需要宿主板卡顶层、FPGA family/device、pin assignment、SDC、时钟与
复位网络，以及 PCIe/DMA/内存硬 IP 到上述 Pipe 接口的适配；这些信息不属于独立
`DmaEngine` 模块本身。
