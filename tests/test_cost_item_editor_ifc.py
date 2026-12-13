"""Cost Item Editor operators against real IFC entities.

Complements test_cost_item_editor.py (mocks, unit-level): here the editor's
real operators write to and read from a genuine ifcopenshell file, through the
fake `bonsai.tool` (conftest.fake_tool). The draft (`bonsai5d_cost_editor`) is
a stand-in built from the add-on's own PropertyGroup (fake_props).

Known bugs are xfail(strict=True) with the reason.
"""

import pytest

import ifcopenshell.util.cost as cost_util

import bonsai_oracle
import fingerprint
import ifc_factory as fx
from fake_props import make_operator

from bonsai_5d_plus.tool import cost as tc
from bonsai_5d_plus.module.cost_item_editor import operator as ed_op
from bonsai_5d_plus.module.prints_manager import operator as prints_op


def _load(item):
    context = fx.editor_context(item.id())
    assert ed_op._load_cost_item(context, item.id())
    return context, context.scene.bonsai5d_cost_editor


def _components(ed):
    """Draft components as comparable tuples, order-insensitive: Apply sorts
    them by category within each markup group, by design."""
    return sorted(
        (c.category, c.description, round(c.qty, 6), round(c.unit_price, 4), c.unit,
         c.apply_markup, c.source_ifc_id, c.long_description)
        for c in ed.rate_analysis_components
    )


def _analysis(ed):
    return {
        "components": _components(ed),
        "safety": round(ed.rate_analysis_safety_pct, 4),
        "overhead": round(ed.rate_analysis_overhead_pct, 4),
        "profit": round(ed.rate_analysis_profit_pct, 4),
        "rounding": round(ed.rate_analysis_rounding, 4),
        "unit": ed.rate_analysis_unit,
    }


# ---------------------------------------------------------------------------
# Rate analysis: apply → load gives the same draft back
# ---------------------------------------------------------------------------

def _rate_analysis_cases(f, tool, epu):
    base = fx._labor_and_material(tool, epu)
    h = fx.unit(f, "h")
    return {
        "standard": dict(components=base, safety_pct=3.0, overhead_pct=15.0,
                         profit_pct=10.0, rounding=-0.07),
        "no_safety": dict(components=base, safety_pct=0.0, overhead_pct=15.0, profit_pct=10.0),
        "no_markups": dict(components=base, safety_pct=0.0, overhead_pct=0.0, profit_pct=0.0),
        "all_inclusive": dict(components=[dict(c, apply_markup=False) for c in base],
                              safety_pct=2.0, overhead_pct=15.0, profit_pct=10.0),
        "unmeasured_component": dict(components=base + [
            {"category": "LABOR", "description": "Helper (to be measured)", "qty": 0.0,
             "unit_price": 30.0, "unit": h}], overhead_pct=15.0, profit_pct=10.0),
    }


_RA_CASES = ["standard", "no_safety", "no_markups", "all_inclusive", "unmeasured_component"]
_RA_KNOWN = {
    "unmeasured_component": (
        "by design (backward compatible format): a component with qty 0 is stored as "
        "line total 0 with UnitBasis 0, so its unit price reloads as 0; the editor "
        "warns about it instead"),
}


def _ra_params():
    for case in _RA_CASES:
        marks = [pytest.mark.xfail(strict=True, reason=_RA_KNOWN[case])] if case in _RA_KNOWN else []
        yield pytest.param(case, marks=marks)


@pytest.mark.parametrize("case", list(_ra_params()))
def test_rate_analysis_round_trip(case, ifc, fake_tool):
    epu = fx.add_schedule(fake_tool, "EPU", "SCHEDULEOFRATES")
    spec = _rate_analysis_cases(ifc, fake_tool, epu)[case]
    item = fx.add_item(fake_tool, epu, "NP.01", "New price")
    applied = fx.write_rate_analysis(fake_tool, item, unit_entity=fx.unit(ifc, "mq"), **spec)

    _context, loaded = _load(item)

    assert loaded.cost_value_mode == "RATE_ANALYSIS"
    assert _analysis(loaded) == _analysis(applied)


@pytest.mark.parametrize("case", _RA_CASES)
def test_rate_analysis_price_matches_bonsai_and_prints(case, ifc, fake_tool):
    """The editor's final price, the cached summary value, Bonsai's computed
    value and the rate-analysis PDF reader all agree."""
    epu = fx.add_schedule(fake_tool, "EPU", "SCHEDULEOFRATES")
    spec = _rate_analysis_cases(ifc, fake_tool, epu)[case]
    item = fx.add_item(fake_tool, epu, "NP.01", "New price")
    applied = fx.write_rate_analysis(fake_tool, item, unit_entity=fx.unit(ifc, "mq"), **spec)
    final = ed_op._get_totals(applied)[-1]

    (summary,) = item.CostValues
    assert summary.AppliedValue.wrappedValue == pytest.approx(round(final, 2))
    assert bonsai_oracle.item_view(item)["unit_price"] == pytest.approx(final, abs=0.005)

    data = prints_op.read_rate_analysis_from_ifc(ifc, item)
    printed = (sum(c["line_total"] for c in data["components"])
               + data["safety"] + data["overhead"] + data["profit"] + data["rounding"])
    assert printed == pytest.approx(data["stored_total"], abs=0.005)


# ---------------------------------------------------------------------------
# Issue #12: a description open in the Text Editor when another item is loaded
# ---------------------------------------------------------------------------

@pytest.fixture
def description_editing(ifc, fake_tool, monkeypatch):
    """Two items; the first loaded with its description open in the Text
    Editor and edited to "edited". Returns (context, ed, first, second, timers)."""
    import bpy

    monkeypatch.setattr(ed_op, "_close_text_editor", lambda context: None)
    monkeypatch.setattr(ed_op, "_open_text_editor", lambda context, text: None)
    timers = []
    monkeypatch.setattr(bpy.app.timers, "register", lambda cb, **kw: timers.append(cb))

    epu = fx.add_schedule(fake_tool, "EPU", "SCHEDULEOFRATES")
    first = fx.add_item(fake_tool, epu, "A.01", "First")
    second = fx.add_item(fake_tool, epu, "A.02", "Second")
    first.Description, second.Description = "first", "second"
    context, ed = _load(first)
    ed_op.RA_OT_EditDescription.execute(make_operator(ed_op.RA_OT_EditDescription), context)
    bpy.data.texts[ed_op._DESCRIPTION_TEXT_NAME]._lines = ["edited"]
    yield context, ed, first, second, timers
    ed_op._remove_description_text()


def test_loading_another_item_hands_the_open_description_over(description_editing):
    context, ed, first, second, timers = description_editing
    ed_op._load_cost_item(context, second.id())

    assert not ed.rate_analysis_editing_description       # the Apply button is gone
    assert ed.rate_analysis_item_description == "second"   # the new item is loaded
    assert first.Description == "first"                   # nothing written yet
    assert len(timers) == 1                                # the dialog is on its way


def test_reloading_the_same_item_keeps_editing(description_editing):
    context, ed, first, _second, timers = description_editing
    ed_op._load_cost_item(context, first.id())
    assert ed.rate_analysis_editing_description
    assert timers == []


@pytest.mark.parametrize("action, expected", [("APPLY", "edited"), ("DISCARD", "first")])
def test_pending_description_dialog(action, expected, description_editing):
    import bpy

    context, _ed, first, second, _timers = description_editing
    ed_op._load_cost_item(context, second.id())
    op = make_operator(ed_op.RA_OT_PendingDescription)
    op.item_id, op.original, op.action = first.id(), "first", action
    op._execute(context)

    assert first.Description == expected
    assert second.Description == "second"
    assert ed_op._DESCRIPTION_TEXT_NAME not in bpy.data.texts


def test_pending_description_without_changes_just_tidies_up(description_editing):
    import bpy

    context, _ed, first, _second, _timers = description_editing
    bpy.data.texts[ed_op._DESCRIPTION_TEXT_NAME]._lines = ["first"]
    op = make_operator(ed_op.RA_OT_PendingDescription)
    op.item_id, op.original = first.id(), "first"
    assert op.invoke(context, None) == {'CANCELLED'}
    assert ed_op._DESCRIPTION_TEXT_NAME not in bpy.data.texts


def _marked_item(tool, categories, nested):
    """An item marked RATE_ANALYSIS whose rows have these categories, nested
    under one summary value or flat (files written before June 2026)."""
    epu = fx.add_schedule(tool, "EPU", "SCHEDULEOFRATES")
    item = fx.add_item(tool, epu, "NP.01", "New price")
    parent = item
    if nested:
        parent = tool.Ifc.run("cost.add_cost_value", parent=item)
    for category in categories:
        cv = tool.Ifc.run("cost.add_cost_value", parent=parent)
        tool.Ifc.run("cost.edit_cost_value", cost_value=cv,
                     attributes={"Category": category, "AppliedValue": 1.0})
    tool.Ifc.run("cost.edit_cost_item", cost_item=item, attributes={"ObjectType": "RATE_ANALYSIS"})
    return item


@pytest.mark.parametrize("categories, nested, expected", [
    pytest.param(["Labor", "Overhead", "Profit"], True, True, id="nested"),
    pytest.param(["Labor", "Overhead", "Profit", "Rounding"], False, True, id="flat_legacy"),
    pytest.param(["Overhead", "Profit"], True, True, id="markups_only"),
    pytest.param(["Labor", "Material"], True, False, id="no_markups"),
    pytest.param([None], False, False, id="plain_price"),
])
def test_is_rate_analysis_needs_the_marker_and_the_analysis(categories, nested, expected, ifc, fake_tool):
    item = _marked_item(fake_tool, categories, nested)
    assert tc.is_rate_analysis(item) is expected
    item.ObjectType = None
    assert tc.is_rate_analysis(item) is False


def test_a_flat_legacy_analysis_still_loads_as_one(ifc, fake_tool):
    item = _marked_item(fake_tool, ["Labor", "Overhead", "Profit"], nested=False)
    _context, ed = _load(item)
    assert ed.cost_value_mode == "RATE_ANALYSIS"
    assert [c.category for c in ed.rate_analysis_components] == ["LABOR"]


def test_rate_analysis_apply_warns_about_unmeasured_components(ifc, fake_tool):
    epu = fx.add_schedule(fake_tool, "EPU", "SCHEDULEOFRATES")
    item = fx.add_item(fake_tool, epu, "NP.01", "New price")
    ed = fx.write_rate_analysis(fake_tool, item, unit_entity=fx.unit(ifc, "mq"),
                                **_rate_analysis_cases(ifc, fake_tool, epu)["unmeasured_component"])
    assert [c.description for c in ed_op._unmeasured_components(ed)] == ["Helper (to be measured)"]

    context, loaded = _load(item)
    assert ed_op._unmeasured_components(loaded) == []   # price already lost on reload
    extra = loaded.rate_analysis_components.add()
    extra.description, extra.qty, extra.unit_price = "Scaffold", 0.0, 7.0
    op = make_operator(ed_op.RA_OT_ApplyToIfc)
    op._execute(context)
    ((level, message),) = op.reports
    assert level == {"WARNING"}
    assert message.startswith(ed_op.UNMEASURED_COMPONENT_WARNING)


def test_unmeasured_warning_skips_linked_and_unpriced_components(ifc, fake_tool):
    context = fx.editor_context(0)
    ed = context.scene.bonsai5d_cost_editor
    for qty, price, source in [(0.0, 0.0, 0), (0.0, 5.0, 42), (1.0, 5.0, 0), (0.0, 5.0, 0)]:
        c = ed.rate_analysis_components.add()
        c.qty, c.unit_price, c.source_ifc_id = qty, price, source
    assert ed_op._unmeasured_components(ed) == [ed.rate_analysis_components[3]]


def test_rate_analysis_apply_reshares_values_with_dependents(ifc, fake_tool):
    item = fx.scenario_rate_analysis_linked(fake_tool)
    rate = tc.get_rate_controller(item)
    context, ed = _load(rate)
    ed.rate_analysis_profit_pct = 12.0
    make_operator(ed_op.RA_OT_ApplyToIfc)._execute(context)

    assert tc.is_item_in_sync(item)
    assert bonsai_oracle.item_view(item)["unit_price"] == pytest.approx(
        bonsai_oracle.item_view(rate)["unit_price"])


# ---------------------------------------------------------------------------
# Load → Apply without edits must not change the file
# ---------------------------------------------------------------------------

_APPLY_OPERATOR = {
    "FIXED": ed_op.CV_OT_ApplyFixed,
    "RATE_ANALYSIS": ed_op.RA_OT_ApplyToIfc,
    "SUM": ed_op.CV_OT_ApplySum,
}

_IDEMPOTENCE_KNOWN = {}


@pytest.mark.parametrize("scenario", [
    pytest.param(s, marks=[pytest.mark.xfail(strict=True, reason=_IDEMPOTENCE_KNOWN[s])]
                 if s in _IDEMPOTENCE_KNOWN else [])
    for s in fx.SCENARIOS
])
def test_load_then_apply_changes_nothing(scenario, ifc, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    owner = tc.get_rate_controller(item) or item   # values live on the rate
    before = fingerprint.item(owner)
    total_before = bonsai_oracle.item_view(item)["total"]

    context, ed = _load(owner)
    op = make_operator(_APPLY_OPERATOR[ed.cost_value_mode])
    op._execute(context)

    assert op.reports == []
    assert fingerprint.diff(before, fingerprint.item(owner)) == []
    assert bonsai_oracle.item_view(item)["total"] == pytest.approx(total_before)


def test_load_then_apply_on_a_chapter_keeps_the_sum(ifc, fake_tool):
    item = fx.scenario_epu_flat_linked(fake_tool)
    chapter = item.Nests[0].RelatingObject
    before = fingerprint.item(chapter)
    context, ed = _load(chapter)
    assert ed.cost_value_mode == "SUM"
    make_operator(ed_op.CV_OT_ApplySum)._execute(context)
    assert fingerprint.diff(before, fingerprint.item(chapter)) == []


def test_fixed_round_trip(ifc, fake_tool):
    schedule = fx.add_schedule(fake_tool, "EPU", "SCHEDULEOFRATES")
    item = fx.add_item(fake_tool, schedule, "F.01", "Fixed")
    mq = fx.unit(ifc, "mq")
    fx.write_fixed(fake_tool, item, [
        {"category": "LABOR", "description": "Labour share", "unit_price": 12.0},
        {"category": "MATERIAL", "description": "Material share", "unit_price": 30.5},
    ], unit_entity=mq)

    _context, ed = _load(item)

    assert ed.cost_value_mode == "FIXED"
    assert [(c.category, c.description, c.unit_price) for c in ed.cost_value_fixed_components] == [
        ("LABOR", "Labour share", 12.0), ("MATERIAL", "Material share", 30.5)]
    assert ed.cost_value_fixed_unit == str(mq.id())
    assert ed.cost_value_fixed_unit_mixed is False


# ---------------------------------------------------------------------------
# Draft operators
# ---------------------------------------------------------------------------

def test_start_draft_starts_without_safety(ifc, fake_tool):
    """The UI offers Start Draft only on items that are not yet a rate
    analysis; loading one of those resets safety, so the draft starts at 0
    even though StartDraft itself doesn't reset it (harmless today)."""
    item = fx.scenario_fixed_single(fake_tool)
    context, ed = _load(item)
    make_operator(ed_op.RA_OT_StartDraft).execute(context)
    assert ed.rate_analysis_safety_pct == 0.0
    assert (ed.rate_analysis_overhead_pct, ed.rate_analysis_profit_pct) == (15.0, 10.0)


def test_clear_all_resets_safety(ifc, fake_tool):
    item = fx.scenario_rate_analysis_linked(fake_tool)
    context, ed = _load(tc.get_rate_controller(item))
    assert ed.rate_analysis_safety_pct == 3.0
    make_operator(ed_op.RA_OT_ClearAll).execute(context)
    assert ed.rate_analysis_safety_pct == 0.0


# ---------------------------------------------------------------------------
# Adding and moving cost items
# ---------------------------------------------------------------------------

def _schedule_with(fake_tool, nested):
    """A schedule with roots [A, B, C]; if nested, they are children of a root P."""
    schedule = fx.add_schedule(fake_tool, "CME", "PRICEDBILLOFQUANTITIES")
    parent = fx.add_item(fake_tool, schedule, "P", "P") if nested else schedule
    items = [fx.add_item(fake_tool, parent, code, code) for code in "ABC"]
    return schedule, items


def _siblings(item):
    return tc.get_cost_item_siblings(item)[1]


def _add_relative(schedule, active, position):
    context = fx.editor_context()
    bim = context.scene.BIMCostProperties
    bim.active_cost_schedule_id = schedule.id()
    bim.active_cost_item.ifc_definition_id = active.id()
    make_operator(ed_op.RA_OT_AddCostItem, position=position, summary=False)._execute(context)
    return context.scene.bonsai5d_cost_editor.rate_analysis_target_ifc_id


@pytest.mark.parametrize("nested", [False, True], ids=["root", "nested"])
@pytest.mark.parametrize("position, expected", [("BEFORE", "A?BC"), ("AFTER", "AB?C")])
def test_add_cost_item_before_after(nested, position, expected, ifc, fake_tool):
    schedule, (a, b, c) = _schedule_with(fake_tool, nested)
    new_id = _add_relative(schedule, b, position)
    order = "".join(i.Identification or "?" for i in _siblings(ifc.by_id(new_id)))
    assert order == expected


def test_add_cost_item_as_child(ifc, fake_tool):
    schedule, (a, b, c) = _schedule_with(fake_tool, nested=False)
    new_id = _add_relative(schedule, b, "CHILD")
    assert cost_util.get_nested_cost_items(b) == [ifc.by_id(new_id)]


@pytest.mark.parametrize("nested", [False, True], ids=["root", "nested"])
def test_move_cost_item(nested, ifc, fake_tool):
    schedule, (a, b, c) = _schedule_with(fake_tool, nested)
    assert tc.move_cost_item(b, -1) is True
    assert [i.Identification for i in _siblings(b)] == ["B", "A", "C"]
    assert tc.move_cost_item(b, -1) is False
    if not nested:
        assert [i.Identification for i in cost_util.get_root_cost_items(schedule)] == ["B", "A", "C"]
