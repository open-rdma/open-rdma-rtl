# M7 RX DMA Placement。
include $(abspath ../shared/make/modules.mk)

TARGET ?= default
TOP_default := mkTestRxDmaPlacement
TOP_FILE_default := tb/TestRxDmaPlacement.bsv
TOP_quartus := mkM7QuartusTop
TOP_FILE_quartus := src/M7QuartusTop.bsv
TOP := $(TOP_$(TARGET))
TOP_FILE := $(TOP_FILE_$(TARGET))
ifeq ($(strip $(TOP)),)
$(error 不支持 TARGET '$(TARGET)'；可用值：default quartus)
endif
ifeq ($(TARGET),quartus)
BUILD_DIR := build/diagnostic
endif
BSC_PATH := $(abspath tb):$(abspath src):$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):$(SHARED_RX_BSV):+
SIM_CONFIG := $(CURDIR)/cocotb/sim_config.py
SIM_TARGET := $(TARGET)
CLEAN_DIRS := build

include $(SHARED_MAKE_DIR)/bsv-cocotb.mk

QUARTUS_SH ?= quartus_sh
QUARTUS_STA ?= quartus_sta
QUARTUS_FAMILY ?=
QUARTUS_DEVICE ?=
QUARTUS_WORK_DIR ?= build/quartus-work
TIMING_RUN_ROOT ?= build/timing-iterations
TIMING_SCOPE ?= core

.PHONY: timing-iteration
timing-iteration:
	@test -n "$(QUARTUS_FAMILY)" -a -n "$(QUARTUS_DEVICE)" || \
		{ echo 'Set QUARTUS_FAMILY and QUARTUS_DEVICE explicitly'; exit 2; }
	$(PYTHON) tools/timing_iteration.py --family "$(QUARTUS_FAMILY)" \
		--device "$(QUARTUS_DEVICE)" --bsc "$(BSC)" --scope "$(TIMING_SCOPE)" --run-root "$(TIMING_RUN_ROOT)"

.PHONY: production-verilog quartus-verilog production-rtl quartus-rtl \
 check-quartus-rtl quartus-project quartus-synth quartus-compile quartus-report quartus-timing test-diagnostic

production-verilog: preflight
	rm -rf build/production/bsc
	mkdir -p build/production/bsc
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(BSC_PATH) \
		-bdir build/production/bsc -vdir build/production/bsc -info-dir build/production/bsc \
		-g mkRxDmaPlacement src/RxDmaPlacement.bsv

quartus-verilog: preflight
	rm -rf build/quartus-bsc
	mkdir -p build/quartus-bsc
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(BSC_PATH) \
		-bdir build/quartus-bsc -vdir build/quartus-bsc -info-dir build/quartus-bsc \
		-g mkM7QuartusTop src/M7QuartusTop.bsv

production-rtl: production-verilog
	$(PYTHON) tools/export_quartus.py --bsc $(BSC) --bdir build/production/bsc \
		--vdir build/production/bsc --top mkRxDmaPlacement --output build/core-rtl

quartus-rtl: quartus-verilog
	$(PYTHON) tools/export_quartus.py --bsc $(BSC) --bdir build/quartus-bsc \
		--vdir build/quartus-bsc --top mkM7QuartusTop --output build/quartus

check-quartus-rtl: quartus-rtl
	mkdir -p build/quartus-check
	cd build/quartus && iverilog -g2012 -s mkM7QuartusTop -o ../quartus-check/m7.vvp -f m7.f
	cd build/quartus && verilator --lint-only --Wno-fatal --top-module mkM7QuartusTop -f m7.f

quartus-project quartus-synth quartus-compile: quartus-rtl
	@test -n "$(QUARTUS_FAMILY)" -a -n "$(QUARTUS_DEVICE)" || \
		{ echo '请显式设置 QUARTUS_FAMILY 和 QUARTUS_DEVICE，不默认选择目标 FPGA'; exit 2; }
	$(QUARTUS_SH) -t tools/quartus_project.tcl $(abspath build/quartus) \
		$(abspath $(QUARTUS_WORK_DIR)) "$(QUARTUS_FAMILY)" "$(QUARTUS_DEVICE)" \
		$(if $(filter quartus-project,$@),create,$(if $(filter quartus-synth,$@),synth,compile))

quartus-report:
	$(QUARTUS_STA) -t tools/report_timing.tcl $(abspath $(QUARTUS_WORK_DIR))/m7_quartus

quartus-timing: quartus-compile
	$(MAKE) quartus-report QUARTUS_WORK_DIR=$(QUARTUS_WORK_DIR) QUARTUS_STA=$(QUARTUS_STA)

.PHONY: benchmark-rtl test-benchmark-rtl
benchmark-rtl: preflight
	mkdir -p build/benchmark-bsc
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(BSC_PATH) \
		-bdir build/benchmark-bsc -vdir build/benchmark-bsc -info-dir build/benchmark-bsc \
		-g mkM7CoreBenchmark src/M7CoreBenchmark.bsv
	$(PYTHON) tools/export_quartus.py --bsc $(BSC) --bdir build/benchmark-bsc \
		--vdir build/benchmark-bsc --top mkM7CoreBenchmark --output build/benchmark-rtl \
		--benchmark --fifo-logic
	mkdir -p build/benchmark-check
	cd build/benchmark-rtl && iverilog -g2012 -s m7_core_benchmark -o ../benchmark-check/m7.vvp -f m7.f
	cd build/benchmark-rtl && verilator --lint-only --Wno-fatal --top-module m7_core_benchmark -f m7.f

test-benchmark-rtl:
	SIM=$(SIM) BSC=$(BSC) PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.runner --project-root $(CURDIR) \
		--config tools/benchmark_sim_config.py --target benchmark_rtl --suite short
	$(PYTHON) -c 'import xml.etree.ElementTree as E; r=E.parse("build/benchmark-rtl-test/$(SIM)/results-benchmark_rtl-short.xml").getroot(); assert len(r.findall(".//testcase")) == 10 and not any(r.findall(".//"+t) for t in ("failure", "error", "skipped"))'

.PHONY: test-retire-pipeline
test-retire-pipeline:
	SIM=$(SIM) BSC=$(BSC) PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.runner --project-root $(CURDIR) \
		--config tools/retire_sim_config.py --target retire_pipeline --suite short
	$(PYTHON) -c 'import xml.etree.ElementTree as E; r=E.parse("build/retire-pipeline-test/$(SIM)/results-retire_pipeline-short.xml").getroot(); assert len(r.findall(".//testcase")) == 2 and not any(r.findall(".//"+t) for t in ("failure", "error", "skipped"))'

.PHONY: test-exported-rtl
test-exported-rtl:
	SIM=$(SIM) BSC=$(BSC) PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.runner --project-root $(CURDIR) \
		--config $(SIM_CONFIG) --target exported_quartus --suite short
	$(PYTHON) -c 'import xml.etree.ElementTree as E; r=E.parse("build/exported-quartus/cocotb/$(SIM)/results-exported_quartus-short.xml").getroot(); assert len(r.findall(".//testcase")) == 2 and not any(r.findall(".//"+t) for t in ("failure", "error", "skipped"))'

test-diagnostic:
	$(MAKE) test TARGET=quartus PYTHON=$(PYTHON) SIM=$(SIM)
