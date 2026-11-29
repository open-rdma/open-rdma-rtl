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

test-diagnostic:
	$(MAKE) test TARGET=quartus PYTHON=$(PYTHON) SIM=$(SIM)
