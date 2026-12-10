# M6 RX RQ Bitmap Manager。
include $(abspath ../shared/make/modules.mk)

TOP := mkTestRxRqBitmap
TOP_FILE := tb/TestRxRqBitmap.bsv
BSC_PATH := $(abspath tb):$(abspath src):$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):$(SHARED_RX_BSV):+
SIM_CONFIG := $(CURDIR)/cocotb/sim_config.py
SIM_TARGET := default
DEFINE_STANDARD_TESTS := 0

include $(SHARED_MAKE_DIR)/bsv-cocotb.mk

.PHONY: test test-long
test:
	$(MAKE) run SUITE=$(SUITE) SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC) WAVES=$(WAVES)
	$(PYTHON) tools/check_results.py build/cocotb/$(SIM)/results-default-$(SUITE).xml

test-long:
	$(MAKE) test SUITE=long SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC) WAVES=$(WAVES)

QUARTUS_BUNDLE ?= $(CURDIR)/build/quartus
QUARTUS_DEVICE ?=
QUARTUS_FAMILY ?=
QUARTUS_IO_MODE ?= virtual
QUARTUS_SEED ?= 1
TIMING_RUN_ROOT ?= build/timing-iterations
TIMING_SCOPE ?= core

.PHONY: test-divide
test-divide: preflight
	mkdir -p build/divide
	$(BSC) $(BSC_FLAGS) -sim -p $(BSC_PATH) -bdir build/divide \
		-simdir build/divide -info-dir build/divide -g mkTestRxRqDivide tb/TestRxRqDivide.bsv
	$(BSC) -sim -p $(BSC_PATH) -bdir build/divide -simdir build/divide \
		-e mkTestRxRqDivide -o build/divide/test-divide
	build/divide/test-divide

.PHONY: quartus-verilog quartus-fit test-quartus
quartus-verilog: preflight
	$(MAKE) verilog TOP=mkRxRqQuartusTop TOP_FILE=src/RxRqQuartusTop.bsv \
		VERILOG_DIR=build/quartus-verilog PYTHON=$(PYTHON) BSC_FLAGS="$(BSC_FLAGS) -elab -remove-dollar"
	$(PYTHON) tools/export_quartus.py --bsc $(BSC) \
		--vdir build/quartus-verilog --output $(QUARTUS_BUNDLE)

quartus-fit: quartus-verilog
	@test -n "$(QUARTUS_DEVICE)" -a -n "$(QUARTUS_FAMILY)" || \
		(echo '必须设置 QUARTUS_DEVICE 和 QUARTUS_FAMILY'; exit 2)
	quartus_sh -t $(QUARTUS_BUNDLE)/run_quartus.tcl \
		"$(QUARTUS_DEVICE)" "$(QUARTUS_FAMILY)" "$(QUARTUS_IO_MODE)" "$(QUARTUS_SEED)"

test-quartus: quartus-verilog
	$(MAKE) run TOP=mkRxRqQuartusTop TOP_FILE=src/RxRqQuartusTop.bsv \
		VERILOG_DIR=build/quartus-verilog SIM_TARGET=quartus PYTHON=$(PYTHON)
	$(PYTHON) tools/check_results.py build/cocotb-quartus/$(SIM)/results-quartus-$(SUITE).xml

.PHONY: timing-iteration test-timing-tools
test-timing-tools:
	$(PYTHON) -m unittest discover -s tools -p 'test_timing_iteration.py'

timing-iteration: test-timing-tools
	@test -n "$(QUARTUS_DEVICE)" -a -n "$(QUARTUS_FAMILY)" || \
		(echo 'Set QUARTUS_DEVICE and QUARTUS_FAMILY'; exit 2)
	$(PYTHON) tools/timing_iteration.py --family "$(QUARTUS_FAMILY)" \
		--device "$(QUARTUS_DEVICE)" --seed "$(QUARTUS_SEED)" --scope "$(TIMING_SCOPE)" --run-root "$(TIMING_RUN_ROOT)"
