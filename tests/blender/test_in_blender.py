"""Tests that need the real Blender + Bonsai: registration, Bonsai's cost tree
UI state, and undo. Run with tests/blender/run.py (see there).

Undo is checked at the IFC level, which is what Ctrl-Z ultimately replays:
every tool.Ifc.Operator call pushes one step on IfcStore.history, and
IfcStore.undo(until_key=…) rolls the file back to a given step.
"""

import inspect
import os
import sys
import tempfile

import addon_utils
import bpy
import pytest

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore


ADDON = "bonsai_5d_plus"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def ifc():
    bpy.ops.wm.read_homefile(use_empty=True)
    bpy.ops.bim.create_project()
    file = tool.Ifc.get()
    assert file is not None
    return file


def _props():
    return bpy.context.scene.BIMCostProperties


def _editor():
    return bpy.context.scene.bonsai5d_cost_editor


def _schedule(name="CME", predefined_type="PRICEDBILLOFQUANTITIES"):
    return tool.Ifc.run("cost.add_cost_schedule", name=name, predefined_type=predefined_type)


def _item(parent, code):
    kw = {"cost_schedule": parent} if parent.is_a("IfcCostSchedule") else {"cost_item": parent}
    item = tool.Ifc.run("cost.add_cost_item", **kw)
    tool.Ifc.run("cost.edit_cost_item", cost_item=item, attributes={"Identification": code, "Name": code})
    return item


def _show(schedule):
    bpy.ops.bim.enable_editing_cost_items(cost_schedule=schedule.id())
    bpy.ops.bim.expand_cost_items()


def _select(item):
    rows = [r.ifc_definition_id for r in _props().cost_items]
    _props().active_cost_item_index = rows.index(item.id())
    assert _props().active_cost_item.ifc_definition_id == item.id()


def _last_key():
    return IfcStore.history[-1]["key"] if IfcStore.history else None


def _siblings(item):
    from bonsai_5d_plus.tool.cost import get_cost_item_siblings

    return [i.Identification or "?" for i in get_cost_item_siblings(item)[1]]


def _addon_classes():
    for name, module in list(sys.modules.items()):
        if not (name == ADDON or name.startswith(ADDON + ".")) or module is None:
            continue
        for _n, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ == name:
                yield cls


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def test_bonsai_and_addon_are_enabled():
    assert addon_utils.check(ADDON)[1]
    assert hasattr(bpy.context.scene, "bonsai5d_cost_editor")


def test_ifc_operators_get_bonsai_undo():
    """Every operator with `_execute` must really derive from tool.Ifc.Operator:
    the `_IfcOperatorBase` fallback (plain Operator) has no execute()."""
    wrong = [cls.__qualname__ for cls in _addon_classes()
             if "_execute" in vars(cls) and not issubclass(cls, tool.Ifc.Operator)]
    assert wrong == []


def test_every_operator_is_registered():
    missing = []
    for cls in _addon_classes():
        idname = getattr(cls, "bl_idname", None)
        if not idname or not issubclass(cls, bpy.types.Operator) or "." not in idname:
            continue
        ns, op = idname.split(".", 1)
        try:
            getattr(getattr(bpy.ops, ns), op).get_rna_type()
        except (AttributeError, KeyError):
            missing.append(idname)
    assert missing == []


# ---------------------------------------------------------------------------
# Cost tree editing
# ---------------------------------------------------------------------------

_ROOT_ADD = "Before/After on a top-level item appends the new item at the end of the schedule"


@pytest.mark.parametrize("nested", [
    pytest.param(False, id="root", marks=pytest.mark.xfail(strict=True, reason=_ROOT_ADD)),
    pytest.param(True, id="nested"),
])
def test_add_after(nested, ifc):
    schedule = _schedule()
    parent = _item(schedule, "P") if nested else schedule
    a, b, c = (_item(parent, code) for code in "ABC")
    _show(schedule)
    _select(b)
    bpy.ops.rate_analysis.add_cost_item(position="AFTER")
    new = ifc.by_id(_editor().rate_analysis_target_ifc_id)
    assert _siblings(new) == ["A", "B", "?", "C"]


@pytest.mark.xfail(strict=True, reason=(
    "_select_and_load only searches the visible tree rows: under a collapsed parent the "
    "new item has no row, so the tree stays on the parent while the editor edits the new item"))
def test_new_child_of_a_collapsed_item_is_selected(ifc):
    """After "Add as child" the tree selection should follow the new item, as
    it does for the editor; under a collapsed parent the row doesn't exist."""
    schedule = _schedule()
    parent = _item(schedule, "P")
    _item(parent, "P.1")
    _show(schedule)
    bpy.ops.bim.contract_cost_item(cost_item=parent.id())
    _select(parent)
    bpy.ops.rate_analysis.add_cost_item(position="CHILD")
    assert _props().active_cost_item.ifc_definition_id == _editor().rate_analysis_target_ifc_id


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------

def test_apply_fixed_is_undone_in_one_step(ifc):
    schedule = _schedule("EPU", "SCHEDULEOFRATES")
    item = _item(schedule, "F.01")
    cv = tool.Ifc.run("cost.add_cost_value", parent=item)
    tool.Ifc.run("cost.edit_cost_value", cost_value=cv, attributes={"AppliedValue": 10.0})
    _show(schedule)
    _select(item)
    bpy.ops.rate_analysis.load_from_ifc()
    _editor().cost_value_fixed_components[0].unit_price = 99.0
    key = _last_key()

    bpy.ops.cost_value.apply_fixed()
    assert item.CostValues[0].AppliedValue.wrappedValue == 99.0

    IfcStore.undo(until_key=key)
    assert [v.AppliedValue.wrappedValue for v in item.CostValues] == [10.0]


def test_add_cost_item_is_undone_in_one_step(ifc):
    schedule = _schedule()
    a = _item(schedule, "A")
    _show(schedule)
    _select(a)
    before = len(ifc.by_type("IfcCostItem"))
    key = _last_key()
    bpy.ops.rate_analysis.add_cost_item(position="CHILD", summary=True)
    assert len(ifc.by_type("IfcCostItem")) == before + 1
    IfcStore.undo(until_key=key)
    assert len(ifc.by_type("IfcCostItem")) == before


@pytest.mark.xfail(strict=True, reason=(
    "ImportXpweCostSchedule is a plain bpy Operator: its tool.Ifc.run calls run "
    "outside any Bonsai transaction, so Ctrl-Z cannot take the import back "
    "(only the nested bim.add_cost_value calls get undo steps)"))
def test_xpwe_import_is_undone(ifc):
    from bonsai_5d_plus.core.exporters import export_cost_schedule_to_xpwe

    epu = _schedule("EPU", "SCHEDULEOFRATES")
    cme = _schedule()
    rate = _item(epu, "A.01")
    cv = tool.Ifc.run("cost.add_cost_value", parent=rate)
    tool.Ifc.run("cost.edit_cost_value", cost_value=cv, attributes={"AppliedValue": 10.0})
    chapter = _item(cme, "1")
    item = _item(chapter, "A.01")
    tool.Ifc.run("cost.assign_cost_value", cost_item=item, cost_rate=rate)
    path = os.path.join(tempfile.mkdtemp(), "roundtrip.xpwe")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(export_cost_schedule_to_xpwe(ifc, cme))

    schedules_before = len(ifc.by_type("IfcCostSchedule"))
    key = _last_key()
    bpy.ops.bonsai5d.import_xpwe_cost_schedule(filepath=path)
    assert len(ifc.by_type("IfcCostSchedule")) == schedules_before + 2

    IfcStore.undo(until_key=key)
    assert len(ifc.by_type("IfcCostSchedule")) == schedules_before
