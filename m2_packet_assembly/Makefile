# M2 PacketAssembly：message 按 PMTU 分片。
include $(abspath ../shared/make/modules.mk)

TOP := mkTestM2
TOP_FILE := tb/TestM2.bsv
BSC_PATH := $(abspath tb):$(abspath src):$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):+
SIM_CONFIG := $(CURDIR)/cocotb/sim_config.py
SIM_TARGET := default

include $(SHARED_MAKE_DIR)/bsv-cocotb.mk

QUARTUS_FAMILY ?= Agilex 7
QUARTUS_DEVICE ?= AGIB027R29A1E2VC
TIMING_SEED ?= 1
FIT_MARGIN_NS ?= 0

.PHONY: timing-iteration
timing-iteration:
	$(PYTHON) tools/run_iteration.py --family "$(QUARTUS_FAMILY)" \
		--device "$(QUARTUS_DEVICE)" --seed $(TIMING_SEED) --fit-margin-ns $(FIT_MARGIN_NS)
