"""Pure-function tests for the PCF hierarchy mapping. No database required."""

from pxrs.core.models import NodeType
from pxrs.loaders.pcf import clean, depth, node_type_for, parent_of


def test_category_maps_to_value_chain_stage():
    assert node_type_for("8.0") == NodeType.VALUE_CHAIN_STAGE


def test_process_group_and_process_map_to_process():
    assert node_type_for("8.1") == NodeType.PROCESS
    assert node_type_for("8.1.1") == NodeType.PROCESS


def test_activity_and_task_map_to_activity():
    assert node_type_for("8.1.1.1") == NodeType.ACTIVITY
    assert node_type_for("8.1.1.1.2") == NodeType.ACTIVITY


def test_category_has_no_parent():
    assert parent_of("8.0") is None


def test_process_group_parent_is_the_category_not_the_bare_number():
    assert parent_of("8.1") == "8.0"


def test_deeper_parents_trim_one_segment():
    assert parent_of("8.1.1") == "8.1"
    assert parent_of("8.1.1.2") == "8.1.1"


def test_clean_strips_non_breaking_spaces():
    assert clean("\xa0\xa0\xa0 Understand IT landscape") == "Understand IT landscape"
    assert clean("  a   b  ") == "a b"
    assert clean(None) is None


def test_depth():
    assert depth("8.0") == 2
    assert depth("8.1.1.2") == 4
