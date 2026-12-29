# M8 RX Ordered Queue。
include $(abspath ../shared/make/modules.mk)

TOP := mkTestRxOrderedQueue
TOP_FILE := tb/TestRxOrderedQueue.bsv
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

PRODUCTION_TOP := mkRxOrderedQueueSynth
PRODUCTION_BSC_DIR := build/production
QUARTUS_BUNDLE_DIR := build/quartus-rtl
QUARTUS_WORK_DIR ?= build/quartus-$(QUARTUS_MODE)
QUARTUS_SH ?= quartus_sh
QUARTUS_STA ?= quartus_sta
QUARTUS_FAMILY ?=
QUARTUS_DEVICE ?=
QUARTUS_MODE ?= virtual
QUARTUS_SEED ?= 1
BOARD_QSF ?=
BOARD_SDC ?=
IVERILOG ?= iverilog
VERILATOR ?= verilator

.PHONY: production-verilog quartus-rtl check-quartus-rtl test-synth quartus-project quartus-fit quartus-sta
production-verilog: preflight
	mkdir -p $(PRODUCTION_BSC_DIR)
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(BSC_PATH) \
		-bdir $(PRODUCTION_BSC_DIR) -vdir $(PRODUCTION_BSC_DIR) \
		-info-dir $(PRODUCTION_BSC_DIR) -g $(PRODUCTION_TOP) src/RxOrderedQueueSynth.bsv

quartus-rtl: production-verilog
	$(PYTHON) tools/export_quartus_rtl.py --bsc $(BSC) \
		--bdir $(PRODUCTION_BSC_DIR) --output $(QUARTUS_BUNDLE_DIR)

check-quartus-rtl: quartus-rtl
	cd $(QUARTUS_BUNDLE_DIR) && $(IVERILOG) -g2012 -s $(PRODUCTION_TOP) \
		-o ../m8-lint.vvp -f rx_ordered_queue.f
	cd $(QUARTUS_BUNDLE_DIR) && $(VERILATOR) --lint-only --Wno-fatal \
		--top-module $(PRODUCTION_TOP) -f rx_ordered_queue.f

test-synth: production-verilog
	TMPDIR=/tmp TMP=/tmp TEMP=/tmp SIM=$(SIM) BSC=$(BSC) \
		PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.runner --project-root $(CURDIR) \
		--config $(CURDIR)/cocotb/synth_config.py --target synth --suite short
	$(PYTHON) tools/check_results.py build/cocotb-synth/$(SIM)/results-synth-short.xml

quartus-project quartus-fit: quartus-rtl
	@test -n "$(QUARTUS_FAMILY)" -a -n "$(QUARTUS_DEVICE)" || \
		{ echo '请指定 QUARTUS_FAMILY 和包含 speed grade 的 QUARTUS_DEVICE'; exit 2; }
	$(QUARTUS_SH) -t tools/quartus_project.tcl $(abspath $(QUARTUS_BUNDLE_DIR)) \
		$(abspath $(QUARTUS_WORK_DIR)) "$(QUARTUS_FAMILY)" "$(QUARTUS_DEVICE)" \
		$(QUARTUS_MODE) $(if $(filter quartus-fit,$@),compile,create) \
		"$(BOARD_QSF)" "$(BOARD_SDC)" $(QUARTUS_SEED)

quartus-sta:
	$(QUARTUS_STA) -t tools/report_sta.tcl $(abspath $(QUARTUS_WORK_DIR)) $(QUARTUS_MODE)

TIMING_RUN_ROOT ?= build/timing-iterations
.PHONY: test-exported timing-iteration
# Simulate exactly the exported files consumed by Quartus, not library substitutes.
test-exported: quartus-rtl
	TMPDIR=/tmp TMP=/tmp TEMP=/tmp SIM=$(SIM) BSC=$(BSC) \
		PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.runner --project-root $(CURDIR) \
		--config $(CURDIR)/cocotb/synth_config.py --target exported --suite short
	$(PYTHON) tools/check_results.py build/cocotb-exported/$(SIM)/results-exported-short.xml

.PHONY: test-psn-compare
test-psn-compare: preflight
	mkdir -p build/psn-compare
	$(BSC) $(BSC_FLAGS) -sim -p $(BSC_PATH) -bdir build/psn-compare \
		-simdir build/psn-compare -info-dir build/psn-compare \
		-g mkTestRxOrderedPsnCompare tb/TestRxOrderedPsnCompare.bsv
	$(BSC) -sim -p $(BSC_PATH) -bdir build/psn-compare -simdir build/psn-compare \
		-e mkTestRxOrderedPsnCompare -o build/psn-compare/test-psn-compare
	build/psn-compare/test-psn-compare

.PHONY: test-psn-lifetime
test-psn-lifetime: preflight
	mkdir -p build/psn-lifetime
	$(BSC) $(BSC_FLAGS) -sim -p $(BSC_PATH) -bdir build/psn-lifetime \
		-simdir build/psn-lifetime -info-dir build/psn-lifetime \
		-g mkTestRxOrderedPsnLifetime tb/TestRxOrderedPsnLifetime.bsv
	$(BSC) -sim -p $(BSC_PATH) -bdir build/psn-lifetime -simdir build/psn-lifetime \
		-e mkTestRxOrderedPsnLifetime -o build/psn-lifetime/test-psn-lifetime
	build/psn-lifetime/test-psn-lifetime > build/psn-lifetime/simulation.log
	$(PYTHON) -c 'from pathlib import Path; text=Path("build/psn-lifetime/simulation.log").read_text(); print(text); assert "PASS: 8388610 consecutive retires preserve queued and late ordered flags" in text'

timing-iteration:
	$(PYTHON) tools/timing_iteration.py --family "$(QUARTUS_FAMILY)" \
		--device "$(QUARTUS_DEVICE)" --seed "$(QUARTUS_SEED)" --run-root "$(TIMING_RUN_ROOT)"
