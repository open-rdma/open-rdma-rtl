# M1：DmaEngine 与 DmaPayloadCompactor。
include $(abspath ../shared/make/modules.mk)

IVERILOG ?= iverilog
VERILATOR ?= verilator
QUARTUS_SH ?= quartus_sh
QUARTUS_FAMILY ?= Agilex 7
QUARTUS_DEVICE ?= AGIB027R29A1E2VC
TARGET ?= dma

BUILD_DIR := build/$(TARGET)
TOP_dma := mkTestDmaEngine
TOP_FILE_dma := tb/TestDmaEngine.bsv
TOP_compactor := mkTestDmaPayloadCompactor
TOP_FILE_compactor := tb/TestDmaPayloadCompactor.bsv
TOP_benchmark := mkDmaEngineBenchmark
TOP_FILE_benchmark := src/DmaEngineBenchmark.bsv
TOP := $(TOP_$(TARGET))
TOP_FILE := $(TOP_FILE_$(TARGET))
BSC_PATH := $(abspath tb):$(abspath src):$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):+
CLEAN_DIRS := build
SIM_CONFIG := $(CURDIR)/cocotb/sim_config.py
SIM_TARGET := $(TARGET)

ifeq ($(strip $(TOP)),)
$(error 不支持 TARGET '$(TARGET)'；可用值：dma compactor benchmark benchmark_rtl)
endif

include $(SHARED_MAKE_DIR)/bsv-cocotb.mk

PRODUCTION_TOP := mkDmaEngine
PRODUCTION_FILE := src/DmaEngine.bsv
PRODUCTION_BSC_PATH := $(abspath src):$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):+
PRODUCTION_BSC_DIR := build/production/bsc
QUARTUS_BUNDLE_DIR := build/quartus
QUARTUS_CHECK_DIR := build/quartus-check
QUARTUS_SYNTH_DIR := build/quartus-synth

.PHONY: production-verilog quartus-rtl check-quartus-rtl quartus-synth test-negative

production-verilog: preflight
	rm -rf $(PRODUCTION_BSC_DIR)
	mkdir -p $(PRODUCTION_BSC_DIR)
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(PRODUCTION_BSC_PATH) \
		-bdir $(PRODUCTION_BSC_DIR) -vdir $(PRODUCTION_BSC_DIR) \
		-info-dir $(PRODUCTION_BSC_DIR) -g $(PRODUCTION_TOP) $(PRODUCTION_FILE)

quartus-rtl: production-verilog
	$(PYTHON) tools/export_quartus_rtl.py --bsc $(BSC) \
		--collector tools/listVlogFiles.tcl --bdir $(PRODUCTION_BSC_DIR) \
		--vdir $(PRODUCTION_BSC_DIR) --top $(PRODUCTION_TOP) --output $(QUARTUS_BUNDLE_DIR)

check-quartus-rtl: quartus-rtl
	rm -rf $(QUARTUS_CHECK_DIR)
	mkdir -p $(QUARTUS_CHECK_DIR)
	cd $(QUARTUS_BUNDLE_DIR) && $(IVERILOG) -g2012 -s $(PRODUCTION_TOP) \
		-o $(abspath $(QUARTUS_CHECK_DIR))/$(PRODUCTION_TOP).vvp -f dma_engine.f
	cd $(QUARTUS_BUNDLE_DIR) && $(VERILATOR) --lint-only --Wno-fatal \
		--top-module $(PRODUCTION_TOP) -f dma_engine.f

quartus-synth: quartus-rtl
	rm -rf $(QUARTUS_SYNTH_DIR)
	mkdir -p $(QUARTUS_SYNTH_DIR)
	$(QUARTUS_SH) -t tools/quartus_synth.tcl $(abspath $(QUARTUS_BUNDLE_DIR)) \
		$(abspath $(QUARTUS_SYNTH_DIR)) $(PRODUCTION_TOP) "$(QUARTUS_FAMILY)" $(QUARTUS_DEVICE)

test-negative: verilog
	@test "$(TARGET)" = "dma" || { echo "test-negative 要求 TARGET=dma"; exit 2; }
	@test "$(SIM)" = "icarus" || { echo "test-negative 要求 SIM=icarus"; exit 2; }
	TMPDIR=/tmp TMP=/tmp TEMP=/tmp SIM=$(SIM) BSC=$(BSC) \
		PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.expected_fatal \
			--project-root $(CURDIR) --config $(SIM_CONFIG) --target dma

# Core timing benchmark (virtual I/O, no board-level sign-off).
BENCHMARK_BSC_DIR := build/benchmark/verilog
BENCHMARK_BUNDLE_DIR := build/benchmark-rtl
BENCHMARK_RUN_ROOT ?= $(FLOW_ROOT)/../timing-agent/m1-runs
QUARTUS_STA ?= quartus_sta
QUARTUS_SEED ?= 1
TIMING_ARGS ?=

.PHONY: benchmark-rtl check-benchmark-rtl test-benchmark-rtl timing-iteration timing-unit-test
benchmark-rtl: preflight
	rm -rf $(BENCHMARK_BSC_DIR)
	mkdir -p $(BENCHMARK_BSC_DIR)
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(PRODUCTION_BSC_PATH) \
		-bdir $(BENCHMARK_BSC_DIR) -vdir $(BENCHMARK_BSC_DIR) \
		-info-dir $(BENCHMARK_BSC_DIR) -g mkDmaEngineBenchmark src/DmaEngineBenchmark.bsv
	$(PYTHON) tools/export_benchmark.py --bsc $(BSC) --bdir $(BENCHMARK_BSC_DIR) \
		--output $(BENCHMARK_BUNDLE_DIR)

check-benchmark-rtl: benchmark-rtl
	cd $(BENCHMARK_BUNDLE_DIR) && $(IVERILOG) -g2012 -s m1_core_benchmark \
		-o $(abspath $(BENCHMARK_BUNDLE_DIR))/check.vvp -f m1.f
	cd $(BENCHMARK_BUNDLE_DIR) && $(VERILATOR) --lint-only --Wno-fatal \
		--top-module m1_core_benchmark -f m1.f

test-benchmark-rtl:
	TMPDIR=/tmp TMP=/tmp TEMP=/tmp SIM=$(SIM) BSC=$(BSC) WAVES=$(WAVES) \
		PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.runner \
			--project-root $(CURDIR) --config $(SIM_CONFIG) --target benchmark_rtl --suite $(SUITE)

timing-iteration:
	$(PYTHON) tools/timing_iteration.py --family "$(QUARTUS_FAMILY)" --device $(QUARTUS_DEVICE) \
		--bsc $(BSC) --quartus-sh $(QUARTUS_SH) --quartus-sta $(QUARTUS_STA) \
		--seed $(QUARTUS_SEED) --run-root $(BENCHMARK_RUN_ROOT) $(TIMING_ARGS)

timing-unit-test:
	$(PYTHON) -m unittest discover -s tools -p 'test_timing_iteration.py'
