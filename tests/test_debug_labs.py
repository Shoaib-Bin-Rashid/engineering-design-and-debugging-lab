"""Parametrized verification proving all 15 buggy labs fail and all 15 fixed labs pass."""

from __future__ import annotations

import pytest

from debuglabs.labs import LABS, LAB_BY_NAME, LabSpec

EXPECTED_LAB_NAMES = [
    "dbg_01_mutable_default_arg_leak",
    "dbg_02_late_binding_closure_callbacks",
    "dbg_03_float_accumulator_drift",
    "dbg_04_utc_naive_vs_aware_comparison",
    "dbg_05_dict_mutation_during_iteration",
    "dbg_06_shallow_copy_nested_config",
    "dbg_07_regex_catastrophic_backtracking",
    "dbg_08_unbounded_cache_memory_leak",
    "dbg_09_partial_write_non_atomic_file",
    "dbg_10_silent_exception_swallow_retry",
    "dbg_11_thread_race_counter_lost_updates",
    "dbg_12_generator_exhaustion_reuse",
    "dbg_13_json_nan_infinity_serialization",
    "dbg_14_case_folding_unicode_bypass",
    "dbg_15_symlink_toctou_temp_path",
]


def test_registry_contains_all_15_expected_labs() -> None:
    assert len(LABS) == 15
    assert [lab.name for lab in LABS] == EXPECTED_LAB_NAMES
    assert set(LAB_BY_NAME.keys()) == set(EXPECTED_LAB_NAMES)


@pytest.mark.parametrize("lab", LABS, ids=lambda lab: lab.name)
def test_buggy_reproduces_failure(lab: LabSpec) -> None:
    """Every buggy implementation must fail its exact production invariant check."""
    with pytest.raises((AssertionError, TypeError, RuntimeError, ValueError, OSError)):
        lab.verify(lab.buggy)


@pytest.mark.parametrize("lab", LABS, ids=lambda lab: lab.name)
def test_fixed_passes_invariant(lab: LabSpec) -> None:
    """Every fixed implementation must satisfy 100% of its production invariants."""
    lab.verify(lab.fixed)
