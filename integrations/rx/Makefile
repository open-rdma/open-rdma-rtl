# RX 跨模块集成：RxTop 与 TX-RX loopback。
include $(abspath ../../shared/make/modules.mk)

TARGET ?= rx_top
BUILD_DIR := build/$(TARGET)
TOP_rx_top := mkTestRxTop
TOP_FILE_rx_top := tb/TestRxTop.bsv
TOP_tx_rx_loopback := mkTestTxRxLoopback
TOP_FILE_tx_rx_loopback := tb/TestTxRxLoopback.bsv
TOP := $(TOP_$(TARGET))
TOP_FILE := $(TOP_FILE_$(TARGET))
RX_MODULE_PATH := $(M4_DIR)/src:$(M5_DIR)/src:$(M6_DIR)/src:$(M7_DIR)/src:$(M8_DIR)/src
BSC_PATH_rx_top := $(abspath tb):$(abspath src):$(RX_MODULE_PATH):$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):$(SHARED_RX_BSV):+
BSC_PATH_tx_rx_loopback := $(abspath tb):$(abspath src):$(M2_DIR)/src:$(M3_DIR)/src:$(RX_MODULE_PATH):$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):$(SHARED_RX_BSV):+
BSC_PATH := $(BSC_PATH_$(TARGET))
CLEAN_DIRS := build
SIM_CONFIG := $(CURDIR)/cocotb/sim_config.py
SIM_TARGET := $(TARGET)
DEFINE_STANDARD_TESTS := 0

ifeq ($(strip $(TOP)),)
$(error 不支持 TARGET '$(TARGET)'；可用值：rx_top tx_rx_loopback)
endif

include $(SHARED_MAKE_DIR)/bsv-cocotb.mk

PRODUCTION_TOP := mkRxTop
PRODUCTION_FILE := src/RxTop.bsv
PRODUCTION_DIR := build/production/verilog

.PHONY: test test-rx-top test-tx-rx-loopback test-long test-rx-top-long test-tx-rx-loopback-long production-verilog
test: test-rx-top test-tx-rx-loopback
test-rx-top:
	$(MAKE) run TARGET=rx_top SIM_TARGET=rx_top SUITE=short SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)
test-tx-rx-loopback:
	$(MAKE) run TARGET=tx_rx_loopback SIM_TARGET=tx_rx_loopback SUITE=short SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)
test-long: test-rx-top-long test-tx-rx-loopback-long
test-rx-top-long:
	$(MAKE) run TARGET=rx_top SIM_TARGET=rx_top SUITE=long SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)
test-tx-rx-loopback-long:
	$(MAKE) run TARGET=tx_rx_loopback SIM_TARGET=tx_rx_loopback SUITE=long SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)
production-verilog: preflight
	rm -rf $(PRODUCTION_DIR)
	mkdir -p $(PRODUCTION_DIR)
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(BSC_PATH_rx_top) \
		-bdir $(PRODUCTION_DIR) -vdir $(PRODUCTION_DIR) -info-dir $(PRODUCTION_DIR) \
		-g $(PRODUCTION_TOP) $(PRODUCTION_FILE)

# Each timing iteration uses a fresh project and the exact exported production RTL.
.PHONY: test-error-arbiter
test-error-arbiter: preflight
	mkdir -p build/error-arbiter
	$(BSC) $(BSC_FLAGS) -sim -p $(BSC_PATH_rx_top) -bdir build/error-arbiter \
		-simdir build/error-arbiter -info-dir build/error-arbiter \
		-g mkTestRxErrorArbiter tb/TestRxErrorArbiter.bsv
	$(BSC) -sim -p $(BSC_PATH_rx_top) -bdir build/error-arbiter \
		-simdir build/error-arbiter -e mkTestRxErrorArbiter -o build/error-arbiter/test-error-arbiter
	build/error-arbiter/test-error-arbiter

QUARTUS_FAMILY ?=
QUARTUS_DEVICE ?=
QUARTUS_TARGET_MHZ ?= 400
QUARTUS_SEED ?= 1
SETUP_MARGIN_NS ?= 0
FIT_MARGIN_NS ?= 0
LOGIC_FIFO_PROFILE ?= none
TIMING_RUN_ROOT ?= $(CURDIR)/build/timing-iterations
.PHONY: timing-iteration
timing-iteration:
	@test -n "$(QUARTUS_FAMILY)" -a -n "$(QUARTUS_DEVICE)" || \
		{ printf '%s\n' 'Set QUARTUS_FAMILY and the complete QUARTUS_DEVICE explicitly'; exit 2; }
	$(PYTHON) tools/timing_iteration.py --family "$(QUARTUS_FAMILY)" \
		--device "$(QUARTUS_DEVICE)" --bsc "$(BSC)" --run-root "$(TIMING_RUN_ROOT)" \
		--target-mhz "$(QUARTUS_TARGET_MHZ)" --seed "$(QUARTUS_SEED)" \
		--setup-margin-ns "$(SETUP_MARGIN_NS)" --fit-margin-ns "$(FIT_MARGIN_NS)" \
		--logic-fifo-profile "$(LOGIC_FIFO_PROFILE)"

# Re-sign a copied routed snapshot; original evidence and RTL stay immutable.
RESIGN_REFERENCE ?=
RESIGN_TARGET_MHZ ?= 440
.PHONY: resign-timing
resign-timing:
	@test -n "$(RESIGN_REFERENCE)" || \
		{ printf '%s\n' 'Set RESIGN_REFERENCE to a completed timing iteration'; exit 2; }
	$(PYTHON) tools/resign_timing.py --reference "$(RESIGN_REFERENCE)" \
		--target-mhz "$(RESIGN_TARGET_MHZ)" --run-root "$(TIMING_RUN_ROOT)"

# Saturating cycle-model benchmark; does not modify/recompile the signoff RTL.
THROUGHPUT_REFERENCE ?= $(CURDIR)/build/timing-iterations/20261217-192338-84867e
THROUGHPUT_SIZES ?= 256,512,1500,4068
THROUGHPUT_LANES ?= 1,4
THROUGHPUT_DELAYS ?= 0,20,100
THROUGHPUT_WARMUP ?= 4000
THROUGHPUT_WINDOW ?= 20000
.PHONY: test-throughput
test-throughput: preflight
	BSC="$(BSC)" $(PYTHON) tools/measure_throughput.py --reference "$(THROUGHPUT_REFERENCE)" \
		--sizes "$(THROUGHPUT_SIZES)" --lanes "$(THROUGHPUT_LANES)" \
		--delays "$(THROUGHPUT_DELAYS)" --warmup "$(THROUGHPUT_WARMUP)" --window "$(THROUGHPUT_WINDOW)"
