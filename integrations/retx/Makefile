# Retx seam integration：当前只连接 M9、M10、M11。
include $(abspath ../../shared/make/modules.mk)

TOP := mkTestRetxTop
TOP_FILE := tb/TestRetxTop.bsv
BSC_PATH := $(abspath tb):$(abspath src):$(M9_DIR)/src:$(M10_DIR)/src:$(M11_DIR)/src:$(SHARED_COMMON_BSV):$(RETX_GENERATED_BSV):+
SIM_CONFIG := $(CURDIR)/cocotb/sim_config.py
SIM_TARGET := default

include $(SHARED_MAKE_DIR)/bsv-cocotb.mk

QUARTUS_FAMILY ?= Agilex 7
QUARTUS_DEVICE ?= AGIB027R29A1E2VC
QUARTUS_TARGET_MHZ ?= 450
QUARTUS_SEED ?= 1
FIT_MARGIN_NS ?= 0
TIMING_RUN_ROOT ?= $(CURDIR)/build/timing-iterations
TIMING_BSC_DIR ?= $(CURDIR)/build/timing-bsc
TIMING_RTL_DIR ?= $(CURDIR)/build/timing-rtl

.PHONY: timing-export timing-iteration timing-paths test-timing-tools
timing-paths:
	@printf '%s\n' '$(M9_DIR)' '$(M10_DIR)' '$(M11_DIR)' '$(SHARED_COMMON_BSV)' '$(RETX_GENERATED_BSV)'

timing-export: preflight
	@test ! -e "$(TIMING_BSC_DIR)" || (printf 'Refusing existing BSC directory\n'; exit 1)
	mkdir -p "$(TIMING_BSC_DIR)"
	$(BSC) -u -elab -verilog -check-assert -show-schedule -p $(BSC_PATH) \
		-bdir "$(TIMING_BSC_DIR)" -vdir "$(TIMING_BSC_DIR)" -info-dir "$(TIMING_BSC_DIR)" \
		-g mkRetxTop src/RetxTop.bsv
	$(PYTHON) tools/export_rtl.py --bsc "$(BSC)" --bdir "$(TIMING_BSC_DIR)" --output "$(TIMING_RTL_DIR)"

timing-iteration:
	$(PYTHON) tools/timing_iteration.py --bsc "$(BSC)" --family "$(QUARTUS_FAMILY)" \
		--device "$(QUARTUS_DEVICE)" --target-mhz "$(QUARTUS_TARGET_MHZ)" \
		--seed "$(QUARTUS_SEED)" --fit-margin-ns "$(FIT_MARGIN_NS)" --run-root "$(TIMING_RUN_ROOT)"

test-timing-tools:
	$(PYTHON) -m unittest discover -s tools -p 'test_*.py'
