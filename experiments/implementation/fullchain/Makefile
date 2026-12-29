include ../../../shared/make/modules.mk
NS3_SIM ?= $(abspath $(FLOW_ROOT)/../ns-3-sim)
SEED ?= 1
PYTHON ?= python3
BSC ?= bsc
export FLOW_ROOT NS3_SIM BSC
export PYTHONPATH := $(NS3_SIM)/ns3/cocotb:$(FLOW_PYTHONPATH):$(TX_INTEGRATION_DIR)/cocotb:$(E2E_INTEGRATION_DIR)/cocotb:$(RETX_RUNTIME_DIR)

.PHONY: test timing-iteration
test timing-iteration:
	$(MAKE) -C $(FLOW_ROOT) preflight PYTHON=$(PYTHON) BSC=$(BSC)
	$(PYTHON) iteration.py --seed $(SEED) $(if $(filter timing-iteration,$@),--compile)
