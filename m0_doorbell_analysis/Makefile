# M0 doorbell analysis：GDRP submission 到 physical DMA chunk。
include $(abspath ../shared/make/modules.mk)

TARGET ?= default
BUILD_DIR := $(if $(filter default,$(TARGET)),build,build/$(TARGET))
TOP_default := mkTestTxMvp
TOP_FILE_default := tb/TestTxMvp.bsv
TOP_decoder := mkTestDoorbellDecoder
TOP_FILE_decoder := tb/TestDoorbellDecoder.bsv
TOP_doorbell := mkTestDoorbellTxMvp
TOP_FILE_doorbell := tb/TestDoorbellTxMvp.bsv
TOP_benchmark := mkDoorbellBenchmark
TOP_FILE_benchmark := src/DoorbellBenchmark.bsv
TOP_profile_snapshot := mkTestProfileSnapshot
TOP_FILE_profile_snapshot := tb/TestProfileSnapshot.bsv
TOP_packet_count := mkTestQpPacketCount
TOP_FILE_packet_count := tb/TestQpPacketCount.bsv
TOP_qp_state := mkTestQpState
TOP_FILE_qp_state := tb/TestQpState.bsv
TOP := $(TOP_$(TARGET))
TOP_FILE := $(TOP_FILE_$(TARGET))
BSC_PATH := $(abspath tb):$(abspath src):$(SHARED_COMMON_BSV):+
CLEAN_DIRS := build
SIM_CONFIG := $(CURDIR)/cocotb/sim_config.py
SIM_TARGET := $(TARGET)
DEFINE_STANDARD_TESTS := 0

ifeq ($(strip $(TOP)),)
$(error 不支持 TARGET '$(TARGET)'；可用值：default decoder doorbell benchmark packet_count profile_snapshot qp_state)
endif

include $(SHARED_MAKE_DIR)/bsv-cocotb.mk

.PHONY: test test-decoded test-decoder test-doorbell test-packet-count test-token-negative test-profile-snapshot test-profile-regressions test-long test-negative

ifeq ($(SUITE),long)
test: test-long
else
test: test-decoded test-decoder test-doorbell test-packet-count test-profile-snapshot test-profile-regressions
endif

test-decoded:
	$(MAKE) run TARGET=default SIM_TARGET=default SUITE=short SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)

test-decoder:
	$(MAKE) run TARGET=decoder SIM_TARGET=decoder SUITE=short SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)

test-doorbell:
	$(MAKE) run TARGET=doorbell SIM_TARGET=doorbell SUITE=short SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)

test-packet-count:
	$(MAKE) run TARGET=packet_count SIM_TARGET=packet_count SUITE=short SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)

test-profile-snapshot:
	$(MAKE) run TARGET=profile_snapshot SIM_TARGET=profile_snapshot SUITE=short SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)

test-profile-regressions:
	$(MAKE) run TARGET=packet_count SIM_TARGET=packet_count SUITE=short \
		SIM_CONFIG=$(CURDIR)/formal/profile_sim_config.py SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)
	$(MAKE) run TARGET=qp_state SIM_TARGET=qp_state SUITE=short \
		SIM_CONFIG=$(CURDIR)/formal/profile_sim_config.py SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)

test-long:
	$(MAKE) run TARGET=default SIM_TARGET=default SUITE=long SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)

test-token-negative: verilog
	@test "$(TARGET)" = "doorbell" || { echo "test-token-negative 要求 TARGET=doorbell"; exit 2; }
	@test "$(SIM)" = "icarus" || { echo "test-token-negative 要求 SIM=icarus"; exit 2; }
	TMPDIR=/tmp TMP=/tmp TEMP=/tmp SIM=$(SIM) BSC=$(BSC) \
		PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.expected_fatal \
			--project-root $(CURDIR) --config $(SIM_CONFIG) --target doorbell_token

test-negative: verilog
	@test "$(TARGET)" = "decoder" || { echo "test-negative 要求 TARGET=decoder"; exit 2; }
	@test "$(SIM)" = "icarus" || { echo "test-negative 要求 SIM=icarus"; exit 2; }
	TMPDIR=/tmp TMP=/tmp TEMP=/tmp SIM=$(SIM) BSC=$(BSC) \
		PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.expected_fatal \
			--project-root $(CURDIR) --config $(SIM_CONFIG) --target decoder

QUARTUS_FAMILY ?= Agilex 7
QUARTUS_DEVICE ?= AGIB027R29A1E2VC

.PHONY: benchmark-rtl test-benchmark test-benchmark-rtl timing-iteration
benchmark-rtl:
	$(MAKE) verilog TARGET=benchmark PYTHON=$(PYTHON) BSC=$(BSC) BSC_FLAGS="$(BSC_FLAGS) -elab -remove-dollar"
	$(PYTHON) tools/export_rtl.py --bsc $(BSC) --reference-tools $(M1_DIR)/tools \
		--bdir build/benchmark/verilog --output build/benchmark-rtl

test-benchmark:
	$(MAKE) run TARGET=benchmark SIM_TARGET=benchmark PYTHON=$(PYTHON) BSC=$(BSC) SIM=$(SIM)

test-benchmark-rtl:
	TMPDIR=/tmp TMP=/tmp TEMP=/tmp SIM=$(SIM) BSC=$(BSC) \
		PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.runner --project-root $(CURDIR) \
			--config $(SIM_CONFIG) --target benchmark_rtl --suite short

timing-iteration:
	$(PYTHON) tools/timing_iteration.py --family "$(QUARTUS_FAMILY)" --device "$(QUARTUS_DEVICE)"
