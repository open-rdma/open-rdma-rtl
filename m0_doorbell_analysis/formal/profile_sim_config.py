from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location

_HERE = Path(__file__).resolve().parent
_spec = spec_from_file_location("m0_base_sim_config", _HERE.parent / "cocotb" / "sim_config.py")
_base = module_from_spec(_spec)
_spec.loader.exec_module(_base)
TARGETS = dict(_base.TARGETS)
TARGETS["packet_count"] = dict(
    TARGETS["packet_count"],
    short_modules=("tests.tx.test_profile_regressions",),
    test_filter="packet_count_both_profiles_boundaries_random_and_backpressure",
    cocotb_dir="build/profile_packet_count/cocotb",
)
TARGETS["qp_state"] = dict(
    TARGETS["qp_state"],
    short_modules=("tests.tx.test_profile_regressions",),
    test_filter="qp_legacy_reconfiguration_waits_for_stalled_reservations",
    cocotb_dir="build/profile_qp_state/cocotb",
)
