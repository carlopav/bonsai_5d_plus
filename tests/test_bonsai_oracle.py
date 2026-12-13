"""Pins the vanilla Bonsai / ifcopenshell behaviour the other tests rely on.

Two purposes:

1. The oracle (bonsai_oracle.item_view) is only a valid reference if
   ifcopenshell computes what we think it does. Each scenario's figures are
   checked here against numbers worked out by hand.
2. The planned clean-up replaces add-on helpers with their vanilla
   equivalents. These tests pin the vanilla functions' behaviour, so a Bonsai
   / ifcopenshell upgrade that changes them fails here, loudly, instead of
   silently changing the add-on.
"""

import pytest

import ifcopenshell.api.cost
import ifcopenshell.guid
import ifcopenshell.util.cost as cost_util
import ifcopenshell.util.element

import bonsai_oracle
import ifc_factory as fx


# ---------------------------------------------------------------------------
# Scenario figures, worked out by hand
# ---------------------------------------------------------------------------
#
# rate analysis (_labor_and_material components):
#   labor 0.8 h × 35.00 = 28.00, material 1.05 mq × 22.00 = 23.10
#   → technical cost subject to markups 51.10; grouting 4.00 already inclusive
# rate_analysis_linked: safety 3% 1.53, overhead 15% of 52.63 = 7.89,
#   profit 10% of 60.52 = 6.05 → 66.57 + 4.00 − 0.07 rounding = 70.50
# rate_analysis_own: overhead 13% of 51.10 = 6.64, profit 10% of 57.74 = 5.77
#   → 63.51 + 4.00 = 67.51

EXPECTED = {
    #  scenario:               (unit_price, quantity, total)
    "fixed_single":            (42.50, 10.0, 425.00),
    "epu_flat_linked":         (100.00, 12.5, 1250.00),
    "epu_remainder_linked":    (80.00, 3.0, 240.00),
    "rate_analysis_linked":    (70.50, 8.0, 564.00),
    "rate_analysis_own":       (67.51, 4.2, 283.542),
    "multi_row_quantities":    (10.00, 10.0, 100.00),
    "unit_basis_10":           (5.00, 25.0, 125.00),
    "zero_quantity":           (18.00, 0.0, 0.00),
    "no_quantity":             (1500.00, None, 1500.00),
}


@pytest.mark.parametrize("scenario", list(fx.SCENARIOS))
def test_oracle_matches_hand_computed_figures(scenario, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    view = bonsai_oracle.item_view(item)
    unit_price, quantity, total = EXPECTED[scenario]
    assert view["unit_price"] == pytest.approx(unit_price, abs=0.005)
    if quantity is None:
        assert view["quantity"] is None
    else:
        assert view["quantity"] == pytest.approx(quantity)
    assert view["total"] == pytest.approx(total, abs=0.005)


# ---------------------------------------------------------------------------
# ifcopenshell.util.cost behaviour the oracle relies on
# ---------------------------------------------------------------------------

def test_add_components_are_summed_and_summary_applied_value_is_ignored(ifc, fake_tool):
    schedule = fx.add_schedule(fake_tool, "S", "SCHEDULEOFRATES")
    item = fx.add_item(fake_tool, schedule, "X", "X")
    summary = fx.add_value(fake_tool, item, 999.0)   # stale cached value
    fake_tool.Ifc.run("cost.edit_cost_value", cost_value=summary,
                      attributes={"ArithmeticOperator": "ADD"})
    for value in (10.0, 2.5):
        cv = fake_tool.Ifc.run("cost.add_cost_value", parent=summary)
        fake_tool.Ifc.run("cost.edit_cost_value", cost_value=cv, attributes={"AppliedValue": value})
    assert cost_util.calculate_applied_value(item, summary) == pytest.approx(12.5)


def test_categorised_value_on_a_leaf_is_its_own_applied_value(ifc, fake_tool):
    schedule = fx.add_schedule(fake_tool, "S", "SCHEDULEOFRATES")
    item = fx.add_item(fake_tool, schedule, "X", "X")
    cv = fx.add_value(fake_tool, item, 7.0, category="Labor")
    assert cost_util.calculate_applied_value(item, cv) == 7.0


def test_total_quantity_sums_every_row(ifc, fake_tool):
    item = fx.scenario_multi_row_quantities(fake_tool)
    assert cost_util.get_total_quantity(item) == pytest.approx(10.0)


def test_assign_cost_value_shares_the_rate_entities(ifc, fake_tool):
    item = fx.scenario_epu_flat_linked(fake_tool)
    rate = cost_util.get_assigned_rate_cost_item(item)
    assert rate is not None and rate.Identification == "A.01"
    assert [cv.id() for cv in item.CostValues] == [cv.id() for cv in rate.CostValues]


def test_sum_value_on_a_chapter_sums_children_totals(ifc, fake_tool):
    item = fx.scenario_epu_flat_linked(fake_tool)
    chapter = item.Nests[0].RelatingObject
    assert bonsai_oracle.item_view(chapter)["total"] == pytest.approx(1250.0)


# ---------------------------------------------------------------------------
# Vanilla helpers the clean-up plans to adopt — pinned
# ---------------------------------------------------------------------------

def test_get_cost_schedule_walks_up_nesting(ifc, fake_tool):
    item = fx.scenario_fixed_single(fake_tool)
    schedule = cost_util.get_cost_schedule(item)
    assert schedule is not None and schedule.Name == "CME"


def test_nested_item_helpers(ifc, fake_tool):
    item = fx.scenario_fixed_single(fake_tool)
    chapter = item.Nests[0].RelatingObject
    schedule = cost_util.get_cost_schedule(item)
    assert cost_util.get_nested_cost_items(chapter) == [item]
    assert set(cost_util.get_all_nested_cost_items(chapter)) == {item}
    assert set(cost_util.get_schedule_cost_items(schedule)) == {chapter, item}


def test_vanilla_assigned_rate_lookup_crashes_on_a_non_control_assignment(ifc, fake_tool):
    """The add-on's get_rate_controller filters on IfcRelAssignsToControl;
    vanilla get_assigned_rate_cost_item reads .RelatingControl on any
    assignment. Keep the add-on's version (or fix upstream) — this pins why."""
    item = fx.scenario_fixed_single(fake_tool)
    task = ifc.create_entity("IfcTask", GlobalId=ifcopenshell.guid.new(), Name="T")
    ifc.create_entity("IfcRelAssignsToProcess", GlobalId=ifcopenshell.guid.new(),
                      RelatedObjects=[item], RelatingProcess=task)
    from bonsai_5d_plus.tool.cost import get_rate_controller

    assert get_rate_controller(item) is None
    with pytest.raises(AttributeError):
        cost_util.get_assigned_rate_cost_item(item)


def test_upstream_copy_cost_item_values_removes_from_the_wrong_item(ifc, fake_tool):
    """ifcopenshell.api.cost.copy_cost_item_values passes `source` where it
    means `destination` when clearing old values, and copy_deep duplicates the
    units. Don't adopt it until fixed upstream — this flips when it is."""
    schedule = fx.add_schedule(fake_tool, "S", "SCHEDULEOFRATES")
    source = fx.add_item(fake_tool, schedule, "S1", "Source")
    destination = fx.add_item(fake_tool, schedule, "D1", "Destination")
    fx.add_value(fake_tool, source, 10.0, unit_basis=(1.0, fx.unit(ifc, "mq")))
    old = fx.add_value(fake_tool, destination, 3.0)
    ifc.create_entity("IfcCostItem", GlobalId=ifcopenshell.guid.new(), CostValues=[old])  # share it
    units_before = len(ifc.by_type("IfcNamedUnit"))

    with pytest.raises(ValueError):
        ifcopenshell.api.cost.copy_cost_item_values(ifc, source=source, destination=destination)
    # On a plain file (value not shared) it "works" but duplicates the unit:
    other = fx.add_item(fake_tool, schedule, "D2", "Other")
    ifcopenshell.api.cost.copy_cost_item_values(ifc, source=source, destination=other)
    assert len(ifc.by_type("IfcNamedUnit")) > units_before


def test_copy_deep_with_exclude_keeps_units_shared(ifc, fake_tool):
    """What detach_shared_cost_values relies on instead."""
    item = fx.scenario_epu_flat_linked(fake_tool)
    units_before = len(ifc.by_type("IfcNamedUnit"))
    for cv in item.CostValues:
        ifcopenshell.util.element.copy_deep(
            ifc, cv, exclude=("IfcNamedUnit", "IfcDerivedUnit", "IfcMonetaryUnit"))
    assert len(ifc.by_type("IfcNamedUnit")) == units_before
