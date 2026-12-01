# M4 RX PacketBuffer。
include $(abspath ../shared/make/modules.mk)

TARGET ?= core
TOP_core := mkTestRxPacketBuffer
TOP_FILE_core := tb/TestRxPacketBuffer.bsv
TOP_quartus := mkRxPacketBufferQuartus
TOP_FILE_quartus := src/RxPacketBufferQuartus.bsv
TOP_benchmark := mkRxPacketBufferBenchmark
TOP_FILE_benchmark := src/RxPacketBufferBenchmark.bsv
TOP := $(TOP_$(TARGET))
TOP_FILE := $(TOP_FILE_$(TARGET))
BUILD_DIR := build/$(TARGET)
BSC_PATH := $(abspath tb):$(abspath src):$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):$(SHARED_RX_BSV):+
SIM_CONFIG := $(CURDIR)/cocotb/sim_config.py
SIM_TARGET := $(TARGET)
CLEAN_DIRS := build
DEFINE_STANDARD_TESTS := 0
ifeq ($(strip $(TOP)),)
$(error 不支持 TARGET '$(TARGET)'；可用值：core quartus benchmark)
endif

include $(SHARED_MAKE_DIR)/bsv-cocotb.mk

.PHONY: test test-long check-results
test:
	$(MAKE) run TARGET=$(TARGET) SUITE=$(SUITE) SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC) WAVES=$(WAVES)
	$(MAKE) check-results TARGET=$(TARGET) SUITE=$(SUITE) SIM=$(SIM) PYTHON=$(PYTHON)

test-long:
	$(MAKE) test TARGET=$(TARGET) SUITE=long SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC) WAVES=$(WAVES)

# 当前 cocotb runner 可能在 testcase 失败时仍返回 0，必须核对 XML。
check-results:
	$(PYTHON) -c 'import xml.etree.ElementTree as E; r=E.parse("build/$(TARGET)/cocotb/$(SIM)/results-$(TARGET)-$(SUITE).xml").getroot(); t=r.findall(".//testcase"); assert t and not r.findall(".//failure") and not r.findall(".//error"), "cocotb 存在失败，请查看 XML/日志"; print("cocotb XML 校验通过: %d tests" % len(t))'

IVERILOG ?= iverilog
VERILATOR ?= verilator
QUARTUS_SH ?= quartus_sh
QUARTUS_STA ?= quartus_sta
# 不默认套用其他模块的器件型号，速度等级属于时序结论的一部分。
QUARTUS_FAMILY ?=
QUARTUS_DEVICE ?=
QUARTUS_PROJECT_DIR ?= build/quartus-project
QUARTUS_BUNDLE_DIR := build/quartus-rtl
QUARTUS_TOP := mkRxPacketBufferQuartus
PRODUCTION_DIR := build/production
EXPORT_DIR := build/quartus-export

.PHONY: production-verilog quartus-verilog quartus-rtl check-quartus-rtl \
        quartus-project quartus-synth quartus-compile check-device test-quartus

production-verilog: preflight
	mkdir -p $(PRODUCTION_DIR)
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(BSC_PATH) \
		-bdir $(PRODUCTION_DIR) -vdir $(PRODUCTION_DIR) -info-dir $(PRODUCTION_DIR) \
		-g mkRxPacketBuffer src/RxPacketBuffer.bsv

quartus-verilog: preflight
	mkdir -p $(EXPORT_DIR)
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(BSC_PATH) \
		-bdir $(EXPORT_DIR) -vdir $(EXPORT_DIR) -info-dir $(EXPORT_DIR) \
		-g $(QUARTUS_TOP) src/RxPacketBufferQuartus.bsv

quartus-rtl: quartus-verilog
	$(PYTHON) tools/export_rtl.py --bsc $(BSC) --reference-tools $(M1_DIR)/tools \
		--bdir $(EXPORT_DIR) --output $(QUARTUS_BUNDLE_DIR)

check-quartus-rtl: quartus-rtl
	mkdir -p build/quartus-check
	cd $(QUARTUS_BUNDLE_DIR) && $(IVERILOG) -g2012 -s $(QUARTUS_TOP) \
		-o $(abspath build/quartus-check/m4.vvp) -f m4.f
	cd $(QUARTUS_BUNDLE_DIR) && $(VERILATOR) --lint-only --Wno-fatal \
		--top-module $(QUARTUS_TOP) -f m4.f

check-device:
	@test -n "$(QUARTUS_FAMILY)" -a -n "$(QUARTUS_DEVICE)" || \
		{ echo '请显式设置 QUARTUS_FAMILY 和 QUARTUS_DEVICE（完整器件型号，含速度等级）'; exit 2; }

quartus-project: check-device quartus-rtl
	$(QUARTUS_SH) -t tools/quartus_project.tcl $(abspath $(QUARTUS_BUNDLE_DIR)) \
		$(abspath $(QUARTUS_PROJECT_DIR)) "$(QUARTUS_FAMILY)" "$(QUARTUS_DEVICE)" project

quartus-synth: check-device quartus-rtl
	$(QUARTUS_SH) -t tools/quartus_project.tcl $(abspath $(QUARTUS_BUNDLE_DIR)) \
		$(abspath $(QUARTUS_PROJECT_DIR)) "$(QUARTUS_FAMILY)" "$(QUARTUS_DEVICE)" synth

quartus-compile: check-device quartus-rtl
	$(QUARTUS_SH) -t tools/quartus_project.tcl $(abspath $(QUARTUS_BUNDLE_DIR)) \
		$(abspath $(QUARTUS_PROJECT_DIR)) "$(QUARTUS_FAMILY)" "$(QUARTUS_DEVICE)" compile
	$(QUARTUS_STA) -t tools/report_timing.tcl $(abspath $(QUARTUS_PROJECT_DIR))/m4_400mhz

test-quartus:
	$(MAKE) test TARGET=quartus SIM=$(SIM) PYTHON=$(PYTHON) BSC=$(BSC)

BENCHMARK_EXPORT_DIR ?= build/benchmark-export
BENCHMARK_BUNDLE_DIR ?= build/benchmark-rtl
BENCHMARK_RUN_ROOT ?= build/timing-iterations

.PHONY: benchmark-rtl check-benchmark-rtl test-benchmark-rtl timing-iteration
benchmark-rtl: preflight
	mkdir -p $(BENCHMARK_EXPORT_DIR)
	$(BSC) $(BSC_FLAGS) -elab -verilog -remove-dollar -p $(BSC_PATH) \
		-bdir $(BENCHMARK_EXPORT_DIR) -vdir $(BENCHMARK_EXPORT_DIR) -info-dir $(BENCHMARK_EXPORT_DIR) \
		-g mkRxPacketBufferBenchmark src/RxPacketBufferBenchmark.bsv
	$(PYTHON) tools/export_rtl.py --bsc $(BSC) --reference-tools $(M1_DIR)/tools \
		--bdir $(BENCHMARK_EXPORT_DIR) --output $(BENCHMARK_BUNDLE_DIR) \
		--top mkRxPacketBufferBenchmark --fifo-logic

check-benchmark-rtl: benchmark-rtl
	mkdir -p build/benchmark-check
	cd $(BENCHMARK_BUNDLE_DIR) && $(IVERILOG) -g2012 -s m4_core_benchmark \
		-o $(abspath build/benchmark-check/m4.vvp) -f m4.f
	cd $(BENCHMARK_BUNDLE_DIR) && $(VERILATOR) --lint-only --Wno-fatal \
		--top-module m4_core_benchmark -f m4.f

test-benchmark-rtl: benchmark-rtl
	SIM=$(SIM) BSC=$(BSC) PYTHONPATH="$(FLOW_PYTHONPATH)$${PYTHONPATH:+:$${PYTHONPATH}}" \
		$(PYTHON) -m openrdma_flow_tb.sim.runner --project-root $(CURDIR) \
		--config $(SIM_CONFIG) --target benchmark_rtl --suite short
	$(PYTHON) -c 'import xml.etree.ElementTree as E; r=E.parse("build/benchmark-rtl-test/$(SIM)/results-benchmark_rtl-short.xml").getroot(); assert len(r.findall(".//testcase")) == 10 and not r.findall(".//failure") and not r.findall(".//error") and not r.findall(".//skipped")'

.PHONY: test-slot-allocator
test-slot-allocator: preflight
	mkdir -p build/slot-allocator
	$(BSC) $(BSC_FLAGS) -sim -p $(BSC_PATH) -bdir build/slot-allocator \
		-simdir build/slot-allocator -info-dir build/slot-allocator \
		-g mkTestRxSlotAllocator tb/TestRxSlotAllocator.bsv
	$(BSC) -sim -p $(BSC_PATH) -bdir build/slot-allocator -simdir build/slot-allocator \
		-e mkTestRxSlotAllocator -o build/slot-allocator/test-slot-allocator
	build/slot-allocator/test-slot-allocator

timing-iteration: check-device
	$(PYTHON) tools/timing_iteration.py --family "$(QUARTUS_FAMILY)" \
		--device "$(QUARTUS_DEVICE)" --run-root "$(BENCHMARK_RUN_ROOT)"
