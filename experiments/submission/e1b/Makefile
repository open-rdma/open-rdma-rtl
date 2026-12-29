include ../../../shared/make/modules.mk
PYTHON ?= python3
TOP := mkE1SharedTx
V0 := $(FLOW_ROOT)/experiments/implementation/E3/src
PROFILE ?= original
ifeq ($(PROFILE),stream)
OUTDIR := build/stream
FRONT := $(CURDIR)/$(OUTDIR)/derived
else ifeq ($(PROFILE),original)
OUTDIR := build
FRONT := $(V0)
else
$(error PROFILE must be original or stream)
endif
export PROFILE
BSC_PATH := $(FRONT):$(TX_INTEGRATION_DIR)/src:$(M0_DIR)/src:$(M1_DIR)/src:$(M2_DIR)/src:$(M3_DIR)/src:$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):+
export PYTHONPATH := $(FLOW_PYTHONPATH):$(TX_INTEGRATION_DIR)/cocotb:$(CURDIR)/..:$(CURDIR)
export PATH := $(SHARED_DIR)/tools/verilator_helpers:$(PATH)
export CXX := /usr/bin/g++
export COCOTB_RANDOM_SEED := 1234

.DEFAULT_GOAL := build
.PHONY: build run check verify compare
verify:
	$(PYTHON) check.py "$(OUT)" $(ARGS)
compare:
	$(PYTHON) compare.py $(ARGS) --out "$(OUT)"
build:
	mkdir -p $(OUTDIR)/rtl
ifeq ($(PROFILE),stream)
	mkdir -p $(FRONT)
	$(PYTHON) derive_stream.py $(V0)/E3V0.bsv $(FRONT)/E3V0.bsv
endif
	bsc -u -check-assert -verilog -p $(BSC_PATH) -bdir $(OUTDIR)/rtl -vdir $(OUTDIR)/rtl -info-dir $(OUTDIR)/rtl -g $(TOP) E1SharedTx.bsv >$(OUTDIR)/bsc.log 2>&1 || { tail -40 $(OUTDIR)/bsc.log; exit 1; }
	MAKEFLAGS='OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0 CXX=/usr/bin/g++' $(PYTHON) build.py $(OUTDIR) >$(OUTDIR)/verilator.log 2>&1 || { tail -40 $(OUTDIR)/verilator.log; exit 1; }
run:
	$(PYTHON) run.py --out "$(OUT)" $(ARGS)
check:
	$(PYTHON) -m unittest -v test_check
