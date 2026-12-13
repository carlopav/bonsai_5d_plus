"""Copies and rewrites must not lose or distort cost data.

Every function that copies cost values from one item to another, or rewrites
an item's values, is run on the ifc_factory scenarios and compared through a
fingerprint (fingerprint.py) and through what Bonsai would show (oracle).

Known losses are xfail(strict=True) with the reason; see test_readers_vs_bonsai
for the convention.
"""

import pytest

import ifcopenshell.util.cost as cost_util

import bonsai_oracle
import fingerprint
import ifc_factory as fx
from fake_props import make_operator

from bonsai_5d_plus.tool import cost as tc
from bonsai_5d_plus.module.tender import data as tender_data
from bonsai_5d_plus.module.toolbox.boq_to_sor import data as boq_to_sor_data
from bonsai_5d_plus.module.toolbox.boq_to_sor import operator as boq_to_sor_op
from bonsai_5d_plus.module.toolbox.bulk_update import data as bulk_update_data
from bonsai_5d_plus.module.toolbox.bulk_update import operator as bulk_update_op


LINKED = ["epu_flat_linked", "epu_remainder_linked", "rate_analysis_linked"]


def _unit_count(file):
    return len(file.by_type("IfcNamedUnit"))


def _xfail_if(condition, reason):
    return [pytest.mark.xfail(strict=True, reason=reason)] if condition else []


# ---------------------------------------------------------------------------
# tool/cost.py: detach / unlink / duplicate
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("scenario", LINKED)
def test_detach_shared_cost_values_keeps_the_data_and_the_units(scenario, ifc, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    rate = tc.get_rate_controller(item)
    before = fingerprint.values(item)
    price_before = bonsai_oracle.item_view(item)["total"]
    units_before = _unit_count(ifc)

    tc.detach_shared_cost_values(fake_tool, item)

    assert fingerprint.diff(before, fingerprint.values(item)) == []
    assert not {cv.id() for cv in item.CostValues} & {cv.id() for cv in rate.CostValues}
    assert _unit_count(ifc) == units_before
    assert bonsai_oracle.item_view(item)["total"] == pytest.approx(price_before)


@pytest.mark.parametrize("scenario", LINKED)
def test_unlink_from_rate_keeps_price_and_analysis_marker(scenario, ifc, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    rate = tc.get_rate_controller(item)
    before = fingerprint.values(item)
    total_before = bonsai_oracle.item_view(item)["total"]

    assert tc.unlink_from_rate(fake_tool, item) is True

    assert tc.get_rate_controller(item) is None
    assert item not in tc.get_rate_dependents(rate)
    assert fingerprint.diff(before, fingerprint.values(item)) == []
    assert item.ObjectType == rate.ObjectType
    # Once unlinked, Bonsai evaluates the values against the item itself.
    assert bonsai_oracle.item_view(item)["total"] == pytest.approx(total_before)


@pytest.mark.parametrize("scenario", [
    pytest.param(s, marks=_xfail_if(
        True, "cost.copy_cost_item deep-copies the cost values *with* their units "
              "(copy_deep without exclude): every duplicated rate adds unit entities"))
    for s in LINKED
])
def test_duplicate_and_relink_rate_does_not_duplicate_units(scenario, ifc, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    units_before = _unit_count(ifc)
    tc.duplicate_and_relink_rate(fake_tool, item)
    assert _unit_count(ifc) == units_before


@pytest.mark.parametrize("scenario", LINKED)
def test_duplicate_and_relink_rate_keeps_the_price(scenario, ifc, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    old_rate = tc.get_rate_controller(item)
    total_before = bonsai_oracle.item_view(item)["total"]

    new_rate = tc.duplicate_and_relink_rate(fake_tool, item)

    assert tc.get_rate_controller(item) == new_rate != old_rate
    assert new_rate.Identification == f"{old_rate.Identification}-copy"
    assert tc.get_cost_item_schedule(new_rate) == tc.get_cost_item_schedule(old_rate)
    assert [cv.id() for cv in item.CostValues] == [cv.id() for cv in new_rate.CostValues]
    assert bonsai_oracle.item_view(item)["total"] == pytest.approx(total_before)


@pytest.mark.xfail(strict=True, reason=(
    "cost.copy_cost_item copies every inverse relation of the rate, including the "
    "IfcRelAssignsToControl to its CME items: the other items priced from the rate "
    "end up controlled by both the original and the copy"))
def test_duplicate_and_relink_rate_leaves_other_dependents_alone(ifc, fake_tool):
    """Only the item being made unique moves to the copy; other CME items
    priced from the same rate stay on the original, with a single link each."""
    item = fx.scenario_epu_flat_linked(fake_tool)
    old_rate = tc.get_rate_controller(item)
    other = fx.add_item(fake_tool, item.Nests[0].RelatingObject, "A.01", "Screed, first floor")
    fx.link_to_rate(fake_tool, other, old_rate)

    new_rate = tc.duplicate_and_relink_rate(fake_tool, item)

    def controllers(entity):
        return [rel.RelatingControl for rel in entity.HasAssignments
                if rel.is_a("IfcRelAssignsToControl") and rel.RelatingControl.is_a("IfcCostItem")]

    assert controllers(item) == [new_rate]
    assert controllers(other) == [old_rate]
    assert tc.get_rate_dependents(new_rate) == [item]


# ---------------------------------------------------------------------------
# BoQ → SoR
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("scenario", list(fx.SCENARIOS))
def test_copy_cost_values_is_lossless(scenario, ifc, fake_tool):
    """tool.copy_cost_values: BoQ→SoR (new items, and replace) and the tender
    copy of chapter values."""
    source = fx.SCENARIOS[scenario](fake_tool)
    sor = fx.add_schedule(fake_tool, "SoR", "SCHEDULEOFRATES")
    target = fx.add_item(fake_tool, sor, source.Identification, source.Name)
    units_before = _unit_count(ifc)

    tc.copy_cost_values(fake_tool, source, target)

    assert fingerprint.diff(fingerprint.values(source), fingerprint.values(target)) == []
    assert not {cv.id() for cv in source.CostValues} & {cv.id() for cv in target.CostValues}
    assert _unit_count(ifc) == units_before


def test_copy_cost_values_keeps_the_measure_type(ifc, fake_tool):
    """A percentage stays a ratio: cost.edit_cost_value would make it money."""
    item = fx.add_item(fake_tool, fx.add_schedule(fake_tool, "S", "SCHEDULEOFRATES"), "X", "X")
    cv = fake_tool.Ifc.run("cost.add_cost_value", parent=item)
    cv.AppliedValue = ifc.create_entity("IfcRatioMeasure", 0.15)
    target = fx.add_item(fake_tool, fx.schedule_of(item), "Y", "Y")

    tc.copy_cost_values(fake_tool, item, target)

    assert target.CostValues[0].AppliedValue.is_a("IfcRatioMeasure")


def test_boq_to_sor_replace_keeps_rate_analysis_marker(ifc, fake_tool):
    source = fx.scenario_rate_analysis_own(fake_tool)
    target = fx.scenario_fixed_single(fake_tool)
    assert target.ObjectType != "RATE_ANALYSIS"

    boq_to_sor_data._replace_cost_values(fake_tool, source, target)

    assert target.ObjectType == "RATE_ANALYSIS"
    assert fingerprint.diff(fingerprint.values(source), fingerprint.values(target)) == []


def test_boq_to_sor_operator_keeps_rate_analysis_marker(ifc, fake_tool, monkeypatch):
    source = fx.scenario_rate_analysis_own(fake_tool)
    monkeypatch.setitem(boq_to_sor_data._state, "conflicts", [])
    monkeypatch.setitem(boq_to_sor_data._state, "to_add", [source])
    monkeypatch.setitem(boq_to_sor_data._state, "mode", "NEW")
    monkeypatch.setitem(boq_to_sor_data._state, "schedule_name", "CME")

    make_operator(boq_to_sor_op.BoQToSoROperator)._execute(fx.editor_context())

    sor = [s for s in ifc.by_type("IfcCostSchedule") if s.Name == "SoR - CME"][0]
    (new_item,) = cost_util.get_root_cost_items(sor)
    assert new_item.ObjectType == "RATE_ANALYSIS"


# ---------------------------------------------------------------------------
# Tender
# ---------------------------------------------------------------------------

def _tender_copy(fake_tool, source_item, discount_pct):
    source_schedule = fx.schedule_of(source_item)
    tender = fx.add_schedule(fake_tool, "Bidder", "TENDER")
    tender_data._copy_items(fake_tool, source_schedule, tender, discount_pct=discount_pct)
    leaves = {i.Identification: i for i in tender_data._iter_leaves(tender)}
    return tender, leaves[source_item.Identification]


@pytest.mark.parametrize("scenario", list(fx.SCENARIOS))
def test_tender_discount_applies_to_the_whole_price(scenario, ifc, fake_tool):
    source = fx.SCENARIOS[scenario](fake_tool)
    _tender, copy = _tender_copy(fake_tool, source, discount_pct=10.0)
    expected = bonsai_oracle.item_view(source)["total"] * 0.9
    assert bonsai_oracle.item_view(copy)["total"] == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize("scenario", list(fx.SCENARIOS))
def test_tender_copy_keeps_quantities_and_shares_units(scenario, ifc, fake_tool):
    source = fx.SCENARIOS[scenario](fake_tool)
    units_before = _unit_count(ifc)
    _tender, copy = _tender_copy(fake_tool, source, discount_pct=0.0)
    assert fingerprint.quantities(copy) == fingerprint.quantities(source)
    assert _unit_count(ifc) == units_before


def test_tender_copy_without_discount_leaves_leaf_prices_empty(ifc, fake_tool):
    """By design: the bidder enters their own prices (EditTenderPrices)."""
    source = fx.scenario_epu_flat_linked(fake_tool)
    _tender, copy = _tender_copy(fake_tool, source, discount_pct=0.0)
    assert not copy.CostValues


# ---------------------------------------------------------------------------
# Bulk update vs. a fresh import
# ---------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason=(
    "Bulk Update writes its own layout (an ADD summary with an uncategorised "
    "remainder + Labor only, no UnitBasis), not write_epu_cost_values': the "
    "Material/Equipment/Safety incidences and the unit are lost"))
def test_bulk_update_writes_the_same_structure_as_the_importer(ifc, fake_tool, monkeypatch):
    rate = {"value": 110.0, "labor": 33.0, "equipment": 0.0, "materials": 66.0, "safety": 11.0,
            "unit": "mq"}
    epu = fx.add_schedule(fake_tool, "EPU", "SCHEDULEOFRATES")

    imported = fx.add_item(fake_tool, epu, "A.01", "Screed")
    fx.write_epu(fake_tool, imported, rate["value"], rate["unit"], [
        ("Labor", rate["labor"]), ("Equipment", rate["equipment"]),
        ("Material", rate["materials"]), ("Safety", rate["safety"])])

    updated = fx.add_item(fake_tool, epu, "A.01", "Screed")
    fx.write_epu(fake_tool, updated, 100.0, "mq", [("Labor", 30.0), ("Equipment", 0.0),
                                                    ("Material", 60.0), ("Safety", 10.0)])
    monkeypatch.setattr(bulk_update_data, "_preview",
                        {"ordered": [], "to_update": [{"ifc_item": updated, "rate": rate}]})
    make_operator(bulk_update_op.BulkUpdateCostSchedule)._execute(fx.editor_context())

    assert fingerprint.diff(fingerprint.values(imported), fingerprint.values(updated)) == []


def test_bulk_update_keeps_linked_items_in_sync(ifc, fake_tool, monkeypatch):
    item = fx.scenario_epu_flat_linked(fake_tool)
    rate_item = tc.get_rate_controller(item)
    rate = {"value": 110.0, "labor": 33.0, "equipment": 0.0, "materials": 66.0, "safety": 11.0}
    monkeypatch.setattr(bulk_update_data, "_preview",
                        {"ordered": [], "to_update": [{"ifc_item": rate_item, "rate": rate}]})
    make_operator(bulk_update_op.BulkUpdateCostSchedule)._execute(fx.editor_context())

    assert tc.is_item_in_sync(item)
    assert bonsai_oracle.item_view(item)["unit_price"] == pytest.approx(110.0)
