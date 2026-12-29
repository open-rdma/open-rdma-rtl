# 实验证据层（E5）

本目录提供所有 E1–E4 共用的证据契约。**代码实现不等于实验完成；只有实际运行、保存原始事件并通过独立 checker 的 run 才能进入结果汇总。**

## 固定工具

```bash
export PYTHON=/home/ziheng/.venvs/rdma-cocotb2/bin/python3
export BSC=/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc
export VERILATOR=/home/ziheng/.local/opt/rdma-sim/bin/verilator
export PATH=/home/ziheng/rdma-ji/open-rdma-rtl/shared/tools/verilator_helpers:/home/ziheng/.local/opt/rdma-sim/bin:/home/ziheng/.local/opt/bsc-2025.01.1/bin:$PATH
```

`shared/tools/verilator_helpers/python3` is a build-only shim that runs the
Verilator installation's Python 3.13 with `-E`. It prevents cocotb's Python 3.10
`PYTHONPATH` from leaking into the helper; cocotb itself still runs with the
explicit Python 3.10 interpreter above. This is an environment isolation fix,
not an RTL change.

默认 `/usr/local/bin/verilator` 是 4.218；项目 runner 需要 5.048 的 `--timing`。任何 run 都记录实际可执行文件路径、版本与二进制 SHA-256。

## 文件契约

- `experiment-design/schema/run_manifest.schema.json`：run 元数据。
- `experiment-design/schema/events.schema.json`：规范事件。
- `shared/python/openrdma_flow_tb/evidence.py`：hash、JSONL、独立重算 oracle、fail-closed validator。
- `shared/tools/experiment.py`：创建 run、验证 run、汇总索引。
- `shared/tools/tests/test_evidence.py`：checker 自身的负控制测试（合成事件，不是 RTL 性能证据）。
- `shared/tools/plot_aggregate.py`：直接从 aggregate CSV/JSON 生成静态 SVG；图footer嵌入源文件 SHA-256，最多四个系列，拒绝用新颜色凑图。

每个 run：

```text
results/experiments/<E?>/<run-id>/
  manifest.json
  config.json
  source-manifest.json
  tools.json
  events.jsonl
  oracle.json
  validation.json
  summary.json
  logs/
  ... experiment-specific raw artifacts ...
```

## 命令

```bash
PYTHONPATH="$PWD/shared/python" "$PYTHON" shared/tools/experiment.py init \
  --experiment E1 --case <case> --evidence-level RTL-only \
  --config <config.json> --harness experiments/submission

PYTHONPATH="$PWD/shared/python" "$PYTHON" shared/tools/experiment.py validate \
  --run-dir results/experiments/E1/<run-id>

PYTHONPATH="$PWD/shared/python" "$PYTHON" shared/tools/experiment.py index
```

`--require-current-source` 会将 manifest 中记录的 active-source SHA-256 与当前工作树比较；源码或 harness 改变后旧证据不会自动失效于磁盘，但复跑/验收时必须使用该选项或由实验专用 checker 拒绝旧指纹。

## 事件规则

JSONL 每行一个事件：

```json
{"seq":1,"event":"doorbell_accepted","time":10,"time_unit":"cycle","endpoint":"decoder-input","attrs":{"msg":0,"qp":0,"payload_bytes":64}}
```

- `seq` 全局唯一且递增；时间戳不是事件身份。
- cycle 与 ns 不得混用；ns 换算 manifest 的 `model_clock_period_ns`。
- 普通 run 必须有一个 `measurement_begin` 和一个 `measurement_end`。
- 每消息事件使用 `attrs.msg`；`doorbell_accepted` 的 `attrs.payload_bytes` 是 checker 的期望值。
- `payload_last.attrs.bytes` 必须与期望 payload 对账。
- no-retry 等负控制使用 `EXPECTED_INCOMPLETE`，不能写成 PASS。
- 完成的失败 run 在 manifest 中使用 `FAILED`；实验专用 oracle/validation 可保留语义 `FAIL`。更早 E2 记录中的 legacy manifest `FAIL` 不改写，按旧 schema 不合法披露。
- 中断或取消的运行使用 `CANCELLED` 并在 run 目录保存独立的 interruption marker；不得写成 PASS，也不得为了通过公共 oracle 而补造测量终点。公共 oracle 对非通过终态及不完整测量保持 fail-closed。
- 进程退出码 0、测试名含 PASS、summary 自述都不能替代 checker 重算。

## 边界

公共 oracle 只验证通用结构、hash、payload 完成和基本端点。E1 的 WQE/DMA 语义、E2 的网络/重传/生命周期、E3 的 Quartus 报告、E4 的 SAT assumptions/mutation 必须由各实验独立 checker 补充。公共 oracle 的 PASS 不是完整系统正确性证明。
