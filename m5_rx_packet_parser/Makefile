# M5 RX PacketParser。
include $(abspath ../shared/make/modules.mk)

TOP := mkTestRxPacketParser
TOP_FILE := tb/TestRxPacketParser.bsv
BSC_PATH := $(abspath tb):$(abspath synth):$(abspath src):$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):$(SHARED_RX_BSV):+
SIM_CONFIG := $(CURDIR)/cocotb/sim_config.py
SIM_TARGET := default
DEFINE_STANDARD_TESTS := 0

include $(SHARED_MAKE_DIR)/bsv-cocotb.mk

.PHONY: test test-long
test:
	rm -f build/cocotb/$(SIM)/results-default-$(SUITE).xml
	$(MAKE) run SUITE=$(SUITE)
	$(PYTHON) tools/check_results.py build/cocotb/$(SIM)/results-default-$(SUITE).xml

test-long:
	$(MAKE) test SUITE=long

TIMING_TOP := mkRxPacketParserTimingTop
TIMING_FILE := synth/RxPacketParserTimingTop.bsv
QUARTUS_SH ?= quartus_sh
QUARTUS_STA ?= quartus_sta
QUARTUS_FAMILY ?= Agilex 7
QUARTUS_DEVICE ?= AGIB027R31B1E2VR0
# virtual 检查 IP；physical 包含真实 GPIO，不能混用签核结论。
QUARTUS_IO_MODE ?= virtual
TIMING_BUILD ?= build/timing
QUARTUS_WORK = $(TIMING_BUILD)/quartus-$(QUARTUS_IO_MODE)

.PHONY: timing-verilog test-timing quartus-rtl check-quartus-rtl quartus-project quartus-fit
timing-verilog:
	$(MAKE) verilog TOP=$(TIMING_TOP) TOP_FILE=$(TIMING_FILE) VERILOG_DIR=$(TIMING_BUILD)/verilog \
		BSC_FLAGS="$(BSC_FLAGS) -elab -remove-dollar"

test-timing:
	rm -f build/timing/cocotb/$(SIM)/results-timing-$(SUITE).xml
	$(MAKE) run TOP=$(TIMING_TOP) TOP_FILE=$(TIMING_FILE) \
		VERILOG_DIR=build/timing/verilog SIM_TARGET=timing
	$(PYTHON) tools/check_results.py build/timing/cocotb/$(SIM)/results-timing-$(SUITE).xml

quartus-rtl: timing-verilog
	$(PYTHON) tools/export_quartus.py --bsc $(BSC) \
		--helper $(M1_DIR)/tools/export_quartus_rtl.py \
		--collector $(M1_DIR)/tools/listVlogFiles.tcl \
		--vdir $(TIMING_BUILD)/verilog --output $(TIMING_BUILD)/bundle

check-quartus-rtl: quartus-rtl
	cd $(TIMING_BUILD)/bundle && iverilog -g2012 -s $(TIMING_TOP) -o check.vvp -f m5_timing.f
	cd $(TIMING_BUILD)/bundle && verilator --lint-only --Wno-fatal --top-module $(TIMING_TOP) -f m5_timing.f

quartus-project: quartus-rtl
	$(QUARTUS_SH) -t quartus/project.tcl $(abspath $(TIMING_BUILD)/bundle) \
		$(abspath $(QUARTUS_WORK)) "$(QUARTUS_FAMILY)" $(QUARTUS_DEVICE) $(QUARTUS_IO_MODE)

quartus-fit: quartus-project
	cd $(QUARTUS_WORK) && $(QUARTUS_SH) --flow compile m5_timing
	cd $(QUARTUS_WORK) && $(QUARTUS_STA) -t $(abspath quartus/report.tcl) m5_timing
