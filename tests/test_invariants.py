"""Structural invariants (cost_invariants.py) on fixtures, on the add-on's
write paths, and — when present — on the user's real projects.

Also checks that the checker itself detects what it claims to, so a clean
report means something.
"""

import os

import pytest

import ifcopenshell
import ifcopenshell.util.cost as cost_util

import cost_invariants as inv
import ifc_factory as fx
from fake_props import make_operator

from bonsai_5d_plus.tool import cost as tc
from bonsai_5d_plus.module.cost_item_editor import operator as ed_op
from bonsai_5d_plus.module.tender import operator as tender_op
from bonsai_5d_plus.module.toolbox.boq_to_sor import data as boq_to_sor_data


def _codes(issues, level=None):
    return sorted({i.code for i in issues if level is None or i.level == level})


# ---------------------------------------------------------------------------
# Fixtures are clean
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("scenario", list(fx.SCENARIOS))
def test_scenarios_are_clean(scenario, ifc, fake_tool):
    fx.SCENARIOS[scenario](fake_tool)
    assert inv.format_report(inv.check(ifc)) == "No issues."


@pytest.mark.parametrize("scenario", list(fx.SCENARIOS))
def test_reapplying_in_the_editor_leaves_no_errors_or_orphan_values(scenario, ifc, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    owner = tc.get_rate_controller(item) or item
    context = fx.editor_context(owner.id())
    ed_op._load_cost_item(context, owner.id())
    mode = context.scene.bonsai5d_cost_editor.cost_value_mode
    operator = {"FIXED": ed_op.CV_OT_ApplyFixed, "RATE_ANALYSIS": ed_op.RA_OT_ApplyToIfc,
                "SUM": ed_op.CV_OT_ApplySum}[mode]
    make_operator(operator)._execute(context)

    issues = inv.check(ifc)
    assert inv.errors(issues) == []
    assert "orphan-cost-value" not in _codes(issues)
    assert "orphan-unit-basis" not in _codes(issues)


def test_reapplying_a_fixed_price_leaves_no_orphan_unit_basis(ifc, fake_tool):
    """Upstream cost.remove_cost_value leaves the UnitBasis behind;
    tool.cost.remove_cost_value_deep purges it."""
    item = fx.scenario_fixed_single(fake_tool)
    context = fx.editor_context(item.id())
    ed_op._load_cost_item(context, item.id())
    make_operator(ed_op.CV_OT_ApplyFixed)._execute(context)
    assert "orphan-unit-basis" not in _codes(inv.check(ifc))


# ---------------------------------------------------------------------------
# Removing values from an item that carries a rate analysis
# ---------------------------------------------------------------------------
#
# A rate analysis is one summary IfcCostValue whose Components are the
# lines. Removing only the summary leaves the lines in the file, unreferenced
# — the pattern found in a real project (PP_v6 - computo.ifc).

def _remove_all(tool, item):
    tc.remove_all_cost_values(tool, item)


def _boq_to_sor_replace(tool, item):
    schedule = fx.add_schedule(tool, "S", "SCHEDULEOFRATES")
    source = fx.add_item(tool, schedule, "X", "X")
    fx.add_value(tool, source, 10.0)
    boq_to_sor_data._replace_cost_values(tool, source, item)


def _tender_offered_prices(tool, item):
    import types

    entry = types.SimpleNamespace(ifc_id=item.id(), unit_price=12.0)
    context = types.SimpleNamespace(window_manager=types.SimpleNamespace(tender_price_items=[entry]))
    op = make_operator(tender_op.EditTenderPricesOperator)
    op._schedule_name = "T"
    op._execute(context)


def _link_to_a_rate(tool, item):
    schedule = fx.add_schedule(tool, "S", "SCHEDULEOFRATES")
    rate = fx.add_item(tool, schedule, "X", "X")
    fx.add_value(tool, rate, 10.0)
    fx.link_to_rate(tool, item, rate)


def _editor_apply_fixed(tool, item):
    fx.write_fixed(tool, item, [{"unit_price": 10.0}])


_UPSTREAM = ("upstream assign_cost_value removes the item's own values with cost.remove_cost_value, "
             "which does not remove their Components (IfcOpenShell #10540, fix in PR #10541)")

# name → (remover, orphan-components bug or None, whether it clears the marker).
# Bonsai doesn't know the add-on's RATE_ANALYSIS marker, so it leaves it: by
# design, is_rate_analysis then sees no analysis and ignores it.
REMOVERS = {
    "tool.cost.remove_all_cost_values": (_remove_all, None, True),
    "boq_to_sor._replace_cost_values": (_boq_to_sor_replace, None, True),
    "tender: Enter Offered Prices": (_tender_offered_prices, None, True),
    "Bonsai assign_cost_value (link to a rate)": (_link_to_a_rate, _UPSTREAM, False),
    "editor: Apply Fixed": (_editor_apply_fixed, None, True),
}


def _remover_cases():
    for name, (_remover, bug, _clears) in REMOVERS.items():
        marks = [pytest.mark.xfail(strict=True, reason=bug)] if bug else []
        yield pytest.param(name, marks=marks)


@pytest.mark.parametrize("remover", list(_remover_cases()))
def test_replacing_a_rate_analysis_leaves_no_orphan_components(remover, ifc, fake_tool):
    item = fx.scenario_rate_analysis_own(fake_tool)
    REMOVERS[remover][0](fake_tool, item)
    assert "orphan-cost-value" not in _codes(inv.check(ifc))


@pytest.mark.parametrize("remover", list(REMOVERS))
def test_replacing_a_rate_analysis_is_no_longer_read_as_one(remover, ifc, fake_tool):
    from bonsai_5d_plus.module.prints_manager import operator as prints_op

    item = fx.scenario_rate_analysis_own(fake_tool)
    REMOVERS[remover][0](fake_tool, item)

    assert not tc.is_rate_analysis(item)
    assert not prints_op.has_rate_analysis(item)
    context = fx.editor_context(item.id())
    ed_op._load_cost_item(context, item.id())
    assert context.scene.bonsai5d_cost_editor.cost_value_mode != "RATE_ANALYSIS"
    assert inv.errors(inv.check(ifc)) == []
    expected = [] if REMOVERS[remover][2] else ["rate-analysis-stale-marker"]
    assert [c for c in _codes(inv.check(ifc)) if c.startswith("rate-analysis")] == expected


# ---------------------------------------------------------------------------
# Unit tables: quantity class and unit type must agree
# ---------------------------------------------------------------------------

def _unit_table_cases():
    import bonsai_5d_plus.tool.cost as cost_module

    for unit_str, (ifc_class, _attr) in cost_module._UNIT_TO_IFC_QUANTITY.items():
        expected = inv._QUANTITY_UNIT_TYPE.get(ifc_class)
        if expected is None:
            continue  # counts accept any unit
        yield unit_str, ifc_class, expected


@pytest.mark.parametrize("unit_str, ifc_class, expected", [
    pytest.param(u, c, e, id=u) for u, c, e in _unit_table_cases()
])
def test_importer_quantity_class_matches_its_unit(unit_str, ifc_class, expected, ifc):
    """build_cme_schedule types each quantity with ifc_quantity_type(unit) and
    stamps get_or_create_quantity_unit(unit) on it: the two must agree."""
    assert tc.ifc_quantity_type(unit_str)[0] == ifc_class
    assert tc.get_or_create_quantity_unit(ifc, unit_str).UnitType == expected


@pytest.mark.parametrize("unit_str, factor", [("l", 0.001), ("dmc", 0.001), ("cmc", 1e-6),
                                              ("100 kg", 100.0), ("q", 100.0)])
def test_conversion_units_convert_correctly(unit_str, factor, ifc):
    import ifcopenshell.util.unit as unit_util

    unit = tc.get_or_create_unit_entity(ifc, unit_str)
    assert unit_util.get_full_unit_name(unit) and unit.ConversionFactor.ValueComponent.wrappedValue == factor
    assert tc.get_or_create_unit_entity(ifc, unit_str) == unit  # reused, not duplicated


# ---------------------------------------------------------------------------
# The checker detects what it claims to
# ---------------------------------------------------------------------------

def test_checker_detects_quantity_unit_type(ifc, fake_tool):
    item = fx.scenario_fixed_single(fake_tool)
    fx.add_quantities(ifc, item, fx.unit(ifc, "h"), [("x", 1.0)])
    item.CostQuantities[-1].Unit = fx.unit(ifc, "mq")  # time quantity in m²
    assert "quantity-unit-type" in _codes(inv.check(ifc), "error")


def test_checker_detects_duplicate_units(ifc, fake_tool):
    ifc.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")
    assert "duplicate-unit" in _codes(inv.check(ifc))


def test_checker_detects_multiple_controllers_and_unshared_values(ifc, fake_tool):
    item = fx.scenario_epu_flat_linked(fake_tool)
    rate = tc.get_rate_controller(item)
    second_rate = fx.add_item(fake_tool, tc.get_cost_item_schedule(rate), "R2", "Another rate")
    fake_tool.Ifc.run("control.assign_control", relating_control=second_rate, related_objects=[item])
    tc.detach_shared_cost_values(fake_tool, item)
    codes = _codes(inv.check(ifc), "error")
    assert "multiple-controllers" in codes and "linked-not-shared" in codes


def test_checker_detects_broken_rate_analysis(ifc, fake_tool):
    item = fx.scenario_rate_analysis_own(fake_tool)
    (summary,) = item.CostValues
    components = list(summary.Components)
    summary.Components = components[::-1]          # Rounding first, markups reversed
    summary.AppliedValue = ifc.create_entity("IfcMonetaryMeasure", 1.0)
    issues = inv.check(ifc)
    assert "rate-analysis-markup-order" in _codes(issues, "error")
    assert "rate-analysis-stale-total" in _codes(issues, "warning")


def test_checker_detects_orphans(ifc, fake_tool):
    ifc.create_entity("IfcCostValue", AppliedValue=ifc.create_entity("IfcMonetaryMeasure", 1.0))
    assert "orphan-cost-value" in _codes(inv.check(ifc))


# ---------------------------------------------------------------------------
# Real projects (skipped when not on disk)
# ---------------------------------------------------------------------------

_DEFAULT_REAL_IFC = [
    r"C:\120grammi Dropbox\120grammi_lavori\25-TV-Boato-2025-Casa\TV-BOATO-02a-PP"
    r"\Soluzione 6_2026\PP_v6 - computo.ifc",
]


def _real_ifc_paths():
    env = os.environ.get("BONSAI5D_REAL_IFC")
    paths = env.split(os.pathsep) if env else _DEFAULT_REAL_IFC
    return [p for p in paths if p]


@pytest.mark.real_files
@pytest.mark.parametrize("path", _real_ifc_paths(), ids=os.path.basename)
def test_real_project_has_no_cost_errors(path):
    """Set BONSAI5D_REAL_IFC (paths separated by ';') to check other files.
    Warnings are printed (pytest -s), only errors fail."""
    if not os.path.exists(path):
        pytest.skip(f"not on this machine: {path}")
    issues = inv.check(ifcopenshell.open(path))
    print(inv.format_report(issues))
    assert inv.errors(issues) == [], inv.format_report(inv.errors(issues))
