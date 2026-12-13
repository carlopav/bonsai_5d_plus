"""What Bonsai itself shows for a cost item — the reference for the add-on.

A faithful copy, minus bpy, of Bonsai's CostData._load_cost_values and
_load_cost_item_quantities (bonsai/bim/module/cost/data.py, Bonsai for
ifcopenshell 0.9), which build the figures of Bonsai's cost schedule tree on
top of ifcopenshell.util.cost. Where Bonsai has a quirk (the UnitBasis is the
*last* cost value's), the quirk is kept: this module answers "what does the
user see in Bonsai", not "what is ideal".

If a Bonsai upgrade changes that code, test_bonsai_oracle.py pins the
behaviour this module relies on and will fail first.
"""

import ifcopenshell.util.cost as cost_util
import ifcopenshell.util.unit as unit_util


def item_view(item):
    """Bonsai's figures for one IfcCostItem.

    Returns a dict:
      applied     — TotalAppliedValue: sum of the item's top-level values,
                    each through calculate_applied_value
      unit_basis  — the UnitBasis quantity Bonsai divides by (1 if none)
      unit_price  — price per unit of quantity: applied / unit_basis
      quantity    — get_total_quantity (None when there are no quantities)
      total       — TotalCost: applied × quantity / unit_basis, quantity
                    None counting as 1
      unit_symbol — symbol of the first quantity's unit, "U" for counts
    """
    # _load_cost_value evaluates every value against the rate item when the
    # item is linked to one (assigned rate), not against the item itself.
    root = cost_util.get_assigned_rate_cost_item(item) or item

    applied = 0.0
    unit_basis = None
    has_unit_basis = False
    for cv in item.CostValues or []:
        applied += cost_util.calculate_applied_value(root, cv)
        if cv.UnitBasis:
            unit_basis = cv.UnitBasis.ValueComponent.wrappedValue
            has_unit_basis = True
        else:
            unit_basis = 1

    quantity = cost_util.get_total_quantity(item)
    q = 1 if quantity is None else quantity
    if has_unit_basis:
        total = applied * q / unit_basis
    else:
        total = applied * q
    ub = unit_basis if has_unit_basis else 1

    return {
        "applied": applied,
        "unit_basis": ub,
        "unit_price": applied / ub if ub else applied,
        "quantity": quantity,
        "total": total,
        "unit": _quantity_unit(item),
        "unit_symbol": _quantity_unit_symbol(item),
    }


def _quantity_unit(item):
    quantities = item.CostQuantities or []
    if not quantities:
        return None
    # Falls back to the project unit for the quantity's type, like Bonsai.
    return unit_util.get_property_unit(quantities[0], item.file)


def _quantity_unit_symbol(item):
    quantities = item.CostQuantities or []
    if not quantities:
        return "-"
    symbol = "-"
    unit = _quantity_unit(item)
    if unit:
        symbol = unit_util.get_unit_symbol(unit)
    if quantities[0].is_a("IfcQuantityCount"):
        symbol = "U"
    return symbol


def schedule_total(schedule):
    """Sum of the root items' totals, as Bonsai's tree shows the schedule."""
    return sum(item_view(root)["total"] for root in cost_util.get_root_cost_items(schedule))
