"""Real IFC fixtures for the add-on tests — no mocks.

Everything here creates genuine ifcopenshell entities, and wherever the
add-on has its own writer, the fixture is produced *by that writer*
(write_epu_cost_values, the Cost Item Editor's Apply operators, Bonsai's own
assign_cost_value core function…), so the tests see the exact structures the
add-on puts in users' files.

FakeTool stands in for `bonsai.tool`: `tool.Ifc.run("cost.add_cost_value",
parent=x)` dispatches to `ifcopenshell.api.cost.add_cost_value(file,
parent=x)`, which is what Bonsai's own `tool.Ifc.run` does minus the undo
bookkeeping.
"""

import importlib
import types

import ifcopenshell
import ifcopenshell.api.control
import ifcopenshell.api.cost
import ifcopenshell.api.nest
import ifcopenshell.api.project
import ifcopenshell.api.root
import ifcopenshell.api.unit
import ifcopenshell.util.cost
import ifcopenshell.util.unit

from bonsai_5d_plus.tool import cost as tc


# ---------------------------------------------------------------------------
# Fake bonsai.tool
# ---------------------------------------------------------------------------

class _FakeIfc:
    class Operator:  # never used: the add-on's operators fall back to bpy.types.Operator
        pass

    def __init__(self, file):
        self._file = file
        self.calls = []

    def get(self):
        return self._file

    def run(self, command, **kwargs):
        self.calls.append(command)
        module_name, function_name = command.split(".")
        module = importlib.import_module(f"ifcopenshell.api.{module_name}")
        return getattr(module, function_name)(self._file, **kwargs)


class _FakeCost:
    @staticmethod
    def get_assigned_rate_cost_item(cost_item):
        return tc.get_rate_controller(cost_item)

    @staticmethod
    def load_cost_schedule_tree():
        pass

    @staticmethod
    def get_attributes_for_cost_value(cost_type, cost_category=None):
        # Same mapping as Bonsai's tool.Cost.get_attributes_for_cost_value.
        if cost_type == "SUM":
            return {"Category": "*"}
        if cost_type == "CATEGORY":
            return {"Category": cost_category}
        return {"AppliedValue": 0.0}


def bim_ops(tool):
    """`bpy.ops.bim` stand-in for the few Bonsai operators the add-on calls
    directly, routed through Bonsai's real core functions."""
    from bonsai.core import cost as cost_core

    def add_cost_value(parent, cost_type, cost_category=None):
        cost_core.add_cost_value(tool.Ifc, tool.Cost, parent=tool.Ifc.get().by_id(parent),
                                 cost_type=cost_type, cost_category=cost_category)
        return {"FINISHED"}

    return types.SimpleNamespace(add_cost_value=add_cost_value)


class FakeTool:
    def __init__(self, file):
        self.Ifc = _FakeIfc(file)
        self.Cost = _FakeCost()


# ---------------------------------------------------------------------------
# Project
# ---------------------------------------------------------------------------

def new_project():
    """IFC4 file with an IfcProject and SI units (m, m², m³, kg, s) plus EUR."""
    f = ifcopenshell.api.project.create_file(version="IFC4")
    ifcopenshell.api.root.create_entity(f, ifc_class="IfcProject", name="Test project")
    units = [
        ifcopenshell.api.unit.add_si_unit(f, unit_type="LENGTHUNIT"),
        ifcopenshell.api.unit.add_si_unit(f, unit_type="AREAUNIT"),
        ifcopenshell.api.unit.add_si_unit(f, unit_type="VOLUMEUNIT"),
        ifcopenshell.api.unit.add_si_unit(f, unit_type="MASSUNIT", prefix="KILO"),
        ifcopenshell.api.unit.add_si_unit(f, unit_type="TIMEUNIT"),
        ifcopenshell.api.unit.add_monetary_unit(f, currency="EUR"),
    ]
    ifcopenshell.api.unit.assign_unit(f, units=units)
    return f


# ---------------------------------------------------------------------------
# Small building blocks
# ---------------------------------------------------------------------------

def add_schedule(tool, name, predefined_type):
    return tool.Ifc.run("cost.add_cost_schedule", name=name, predefined_type=predefined_type)


def add_item(tool, parent, identification=None, name=None, description=None):
    """Add a cost item under a schedule (root) or another item (nested)."""
    if parent.is_a("IfcCostSchedule"):
        item = tool.Ifc.run("cost.add_cost_item", cost_schedule=parent)
    else:
        item = tool.Ifc.run("cost.add_cost_item", cost_item=parent)
    attributes = {
        "Identification": identification,
        "Name": name,
        "Description": description,
    }
    attributes = {k: v for k, v in attributes.items() if v is not None}
    if attributes:
        tool.Ifc.run("cost.edit_cost_item", cost_item=item, attributes=attributes)
    return item


def add_value(tool, item, value, category=None, name=None, unit_basis=None):
    """A plain IfcCostValue, written through the API like Bonsai's editor does.

    unit_basis: (quantity, unit_entity) or None.
    """
    cv = tool.Ifc.run("cost.add_cost_value", parent=item)
    attributes = {"AppliedValue": value}
    if category is not None:
        attributes["Category"] = category
    if name is not None:
        attributes["Name"] = name
    if unit_basis is not None:
        qty, unit = unit_basis
        attributes["UnitBasis"] = {"ValueComponent": qty, "UnitComponent": unit}
    tool.Ifc.run("cost.edit_cost_value", cost_value=cv, attributes=attributes)
    return cv


def add_sum_value(tool, item):
    cv = tool.Ifc.run("cost.add_cost_value", parent=item)
    tool.Ifc.run("cost.edit_cost_value", cost_value=cv, attributes={"Category": "*"})
    return cv


def unit(file, unit_str):
    """The add-on's own unit resolution (reuses project units)."""
    return tc.get_or_create_unit_entity(file, unit_str)


def add_quantities(file, item, unit_entity, rows):
    """Measurement rows, typed from the unit the way the Cost Item Editor does.

    rows: list of (name, value) or (name, value, formula).
    """
    ifc_class, value_attr = tc.ifc_quantity_type_from_unit(unit_entity)
    quantities = []
    for row in rows:
        name, value = row[0], row[1]
        kw = {"Name": name, value_attr: value}
        if unit_entity is not None:
            kw["Unit"] = unit_entity
        if len(row) > 2 and row[2]:
            kw["Formula"] = row[2]
        quantities.append(file.create_entity(ifc_class, **kw))
    item.CostQuantities = list(item.CostQuantities or []) + quantities
    return quantities


def link_to_rate(tool, item, rate):
    """Bonsai's own core function, as used by the add-on's importers."""
    from bonsai.core import cost as cost_core

    cost_core.assign_cost_value(tool.Ifc, tool.Cost, cost_item=item, cost_rate=rate)


# ---------------------------------------------------------------------------
# Add-on writers
# ---------------------------------------------------------------------------

def write_epu(tool, item, total, unit_str, incidences):
    """write_epu_cost_values, as the price-list importers call it."""
    tc.write_epu_cost_values(tool.Ifc.get(), tool, item, total_value=total, unit=unit_str,
                             incidences=incidences)


def editor_context(target_id=0):
    """A context carrying a fresh Cost Item Editor draft (bonsai5d_cost_editor)
    and an empty BIMCostProperties, for calling editor operators directly."""
    from bonsai_5d_plus.module.cost_item_editor.prop import CostItemEditorProps
    from fake_props import make_props

    ed = make_props(CostItemEditorProps)
    ed.rate_analysis_target_ifc_id = target_id
    bim = types.SimpleNamespace(
        active_cost_schedule_id=0,
        active_cost_item=types.SimpleNamespace(ifc_definition_id=target_id),
        active_cost_item_index=0,
        cost_items=[],
    )
    scene = types.SimpleNamespace(bonsai5d_cost_editor=ed, BIMCostProperties=bim)
    return types.SimpleNamespace(scene=scene)


def write_rate_analysis(tool, item, components, safety_pct=0.0, overhead_pct=15.0,
                        profit_pct=10.0, rounding=0.0, unit_entity=None):
    """Apply a rate analysis with the Cost Item Editor's real operator.

    components: list of dicts with keys category ('LABOR'…), description,
    qty, unit_price and optionally unit (entity), apply_markup, source (an
    IfcCostItem the component was taken from), long_description.
    Returns the draft that was applied (for round-trip comparisons).
    """
    from bonsai_5d_plus.module.cost_item_editor import operator as ed_op
    from fake_props import make_operator

    context = editor_context(item.id())
    ed = context.scene.bonsai5d_cost_editor
    ed.rate_analysis_safety_pct = safety_pct
    ed.rate_analysis_overhead_pct = overhead_pct
    ed.rate_analysis_profit_pct = profit_pct
    ed.rate_analysis_rounding = rounding
    ed.rate_analysis_unit = str(unit_entity.id()) if unit_entity is not None else "NONE"
    ed.rate_analysis_item_identification = item.Identification or ""
    ed.rate_analysis_item_name = item.Name or ""
    ed.rate_analysis_item_description = item.Description or ""
    for spec in components:
        comp = ed.rate_analysis_components.add()
        comp.category = spec.get("category", "NONE")
        comp.description = spec.get("description", "")
        comp.qty = spec.get("qty", 1.0)
        comp.unit_price = spec.get("unit_price", 0.0)
        u = spec.get("unit")
        comp.unit = str(u.id()) if u is not None else "NONE"
        comp.apply_markup = spec.get("apply_markup", True)
        comp.long_description = spec.get("long_description", "")
        source = spec.get("source")
        if source is not None:
            comp.source_ifc_id = source.id()
            comp.source_identification = source.Identification or ""
    op = make_operator(ed_op.RA_OT_ApplyToIfc)
    op._execute(context)
    # The only report Apply may give is the warning about qty-0 lines, and only
    # when the draft has some.
    expected = [({"WARNING"},)] if ed_op._unmeasured_components(ed) else []
    assert [(level,) for level, _ in op.reports] == expected, op.reports
    return ed


def write_fixed(tool, item, components, unit_entity=None):
    """Apply fixed cost values with the Cost Item Editor's real operator.

    components: list of dicts with keys category, description, unit_price.
    """
    from bonsai_5d_plus.module.cost_item_editor import operator as ed_op
    from fake_props import make_operator

    context = editor_context(item.id())
    ed = context.scene.bonsai5d_cost_editor
    ed.cost_value_fixed_unit = str(unit_entity.id()) if unit_entity is not None else "NONE"
    ed.rate_analysis_item_identification = item.Identification or ""
    ed.rate_analysis_item_name = item.Name or ""
    for spec in components:
        comp = ed.cost_value_fixed_components.add()
        comp.category = spec.get("category", "NONE")
        comp.description = spec.get("description", "")
        comp.unit_price = spec["unit_price"]
    op = make_operator(ed_op.CV_OT_ApplyFixed)
    op._execute(context)
    assert not op.reports, op.reports
    return ed


# ---------------------------------------------------------------------------
# Scenarios — one CME leaf item per cost-item layout the add-on meets
# ---------------------------------------------------------------------------
#
# Each builder returns the CME (priced BoQ) leaf item the readers are tested
# on. Rates live in a separate SCHEDULEOFRATES schedule when linked.

def _epu_and_cme(tool):
    epu = add_schedule(tool, "EPU", "SCHEDULEOFRATES")
    cme = add_schedule(tool, "CME", "PRICEDBILLOFQUANTITIES")
    chapter = add_item(tool, cme, "1", "Chapter")
    add_sum_value(tool, chapter)
    return epu, chapter


def scenario_fixed_single(tool):
    """One uncategorised value with a unit basis — the simplest priced item."""
    f = tool.Ifc.get()
    _, chapter = _epu_and_cme(tool)
    mq = unit(f, "mq")
    item = add_item(tool, chapter, "1.1", "Plaster")
    write_fixed(tool, item, [{"unit_price": 42.5}], unit_entity=mq)
    add_quantities(f, item, mq, [("Wall A", 10.0)])
    return item


def scenario_epu_flat_linked(tool):
    """Price-list item with a full incidence breakdown, linked from the CME."""
    f = tool.Ifc.get()
    epu, chapter = _epu_and_cme(tool)
    rate = add_item(tool, epu, "A.01", "Screed")
    write_epu(tool, rate, 100.0, "mq", [("Labor", 30.0), ("Equipment", 0.0),
                                         ("Material", 60.0), ("Safety", 10.0)])
    item = add_item(tool, chapter, "A.01", "Screed")
    link_to_rate(tool, item, rate)
    add_quantities(f, item, unit(f, "mq"), [("Ground floor", 12.5)])
    return item


def scenario_epu_remainder_linked(tool):
    """Price-list item whose incidences don't cover the price: uncategorised
    remainder first, then the category (write_epu_cost_values' layout)."""
    f = tool.Ifc.get()
    epu, chapter = _epu_and_cme(tool)
    rate = add_item(tool, epu, "B.07", "Demolition")
    write_epu(tool, rate, 80.0, "mc", [("Labor", 50.0), ("Equipment", 0.0),
                                        ("Material", 0.0), ("Safety", 0.0)])
    item = add_item(tool, chapter, "B.07", "Demolition")
    link_to_rate(tool, item, rate)
    add_quantities(f, item, unit(f, "mc"), [("Slab", 3.0)])
    return item


def _labor_and_material(tool, epu):
    f = tool.Ifc.get()
    labor = add_item(tool, epu, "MO.01", "Skilled worker")
    write_epu(tool, labor, 35.0, "h", [("Labor", 35.0), ("Equipment", 0.0),
                                        ("Material", 0.0), ("Safety", 0.0)])
    material = add_item(tool, epu, "MAT.03", "Tiles")
    write_epu(tool, material, 22.0, "mq", [("Labor", 0.0), ("Equipment", 0.0),
                                            ("Material", 22.0), ("Safety", 0.0)])
    return [
        {"category": "LABOR", "description": "Skilled worker", "qty": 0.8,
         "unit_price": 35.0, "unit": unit(f, "h"), "source": labor},
        {"category": "MATERIAL", "description": "Tiles", "qty": 1.05,
         "unit_price": 22.0, "unit": unit(f, "mq"), "source": material},
        {"category": "SUB_CONTRACT", "description": "Grouting (already inclusive)",
         "qty": 1.0, "unit_price": 4.0, "apply_markup": False,
         "long_description": "Subcontractor quote"},
    ]


def scenario_rate_analysis_linked(tool):
    """New price (NP) built with the editor's rate analysis on a price-list
    item, then linked from the CME."""
    f = tool.Ifc.get()
    epu, chapter = _epu_and_cme(tool)
    components = _labor_and_material(tool, epu)
    rate = add_item(tool, epu, "NP.01", "Tiled floor")
    write_rate_analysis(tool, rate, components, safety_pct=3.0, overhead_pct=15.0,
                        profit_pct=10.0, rounding=-0.07, unit_entity=unit(f, "mq"))
    item = add_item(tool, chapter, "NP.01", "Tiled floor")
    link_to_rate(tool, item, rate)
    add_quantities(f, item, unit(f, "mq"), [("Kitchen", 8.0)])
    return item


def scenario_rate_analysis_own(tool):
    """Rate analysis written directly on the CME item (no price list)."""
    f = tool.Ifc.get()
    epu, chapter = _epu_and_cme(tool)
    components = _labor_and_material(tool, epu)
    item = add_item(tool, chapter, "NP.02", "Tiled floor, bathroom")
    write_rate_analysis(tool, item, components, overhead_pct=13.0, profit_pct=10.0,
                        unit_entity=unit(f, "mq"))
    add_quantities(f, item, unit(f, "mq"), [("Bathroom", 4.2)])
    return item


def scenario_multi_row_quantities(tool):
    """A measured item with several measurement rows (libretto delle misure)."""
    f = tool.Ifc.get()
    _, chapter = _epu_and_cme(tool)
    m = unit(f, "m")
    item = add_item(tool, chapter, "1.2", "Skirting")
    write_fixed(tool, item, [{"unit_price": 10.0}], unit_entity=m)
    add_quantities(f, item, m, [
        ("Room 1", 2.0, "2 × 1 × 1 × 1"),
        ("Room 2", 3.5, "1 × 3.5 × 1 × 1"),
        ("Room 3", 4.5, "1 × 4.5 × 1 × 1"),
    ])
    return item


def scenario_unit_basis_10(tool):
    """A price per 10 m (UnitBasis 10) on a schedule-of-rates item, linked from
    the CME. Bonsai's own cost value editor offers the UnitBasis value field
    on schedule-of-rates items; the add-on itself always writes 1."""
    f = tool.Ifc.get()
    epu, chapter = _epu_and_cme(tool)
    m = unit(f, "m")
    rate = add_item(tool, epu, "R.10", "Fence")
    add_value(tool, rate, 50.0, unit_basis=(10.0, m))
    item = add_item(tool, chapter, "R.10", "Fence")
    link_to_rate(tool, item, rate)
    add_quantities(f, item, m, [("Boundary", 25.0)])
    return item


def scenario_zero_quantity(tool):
    """Measured, but the measurement is zero (item kept for the record)."""
    f = tool.Ifc.get()
    _, chapter = _epu_and_cme(tool)
    mq = unit(f, "mq")
    item = add_item(tool, chapter, "1.4", "Optional finish")
    write_fixed(tool, item, [{"unit_price": 18.0}], unit_entity=mq)
    add_quantities(f, item, mq, [("Not needed", 0.0)])
    return item


def scenario_no_quantity(tool):
    """No CostQuantities at all: Bonsai counts it once (a corpo)."""
    _, chapter = _epu_and_cme(tool)
    item = add_item(tool, chapter, "1.5", "Site setup")
    write_fixed(tool, item, [{"unit_price": 1500.0}])
    return item


SCENARIOS = {
    "fixed_single": scenario_fixed_single,
    "epu_flat_linked": scenario_epu_flat_linked,
    "epu_remainder_linked": scenario_epu_remainder_linked,
    "rate_analysis_linked": scenario_rate_analysis_linked,
    "rate_analysis_own": scenario_rate_analysis_own,
    "multi_row_quantities": scenario_multi_row_quantities,
    "unit_basis_10": scenario_unit_basis_10,
    "zero_quantity": scenario_zero_quantity,
    "no_quantity": scenario_no_quantity,
}


def schedule_of(item):
    return tc.get_cost_item_schedule(item)


def unit_symbol(unit_entity):
    return ifcopenshell.util.unit.get_unit_symbol(unit_entity) if unit_entity is not None else ""
