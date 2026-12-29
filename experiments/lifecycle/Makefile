include $(abspath ../../shared/make/modules.mk)
TOP := mkLifecycle
TOP_FILE := Lifecycle.bsv
BSC_PATH := $(CURDIR):$(RETX_INTEGRATION_DIR)/src:$(E2E_INTEGRATION_DIR)/src:$(M9_DIR)/src:$(M10_DIR)/src:$(M11_DIR)/src:$(SHARED_COMMON_BSV):$(SHARED_TX_BSV):$(RETX_GENERATED_BSV):+
DEFINE_STANDARD_TESTS := 0
include $(SHARED_MAKE_DIR)/bsv-cocotb.mk
