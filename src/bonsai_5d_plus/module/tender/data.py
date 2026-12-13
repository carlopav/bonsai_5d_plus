# Bonsai - OpenBIM 5D Blender Add-on based on Bonsai
# Copyright (C) 2026 Carlo Pavan <carlopav@gmail.com>
#
# This file is part of Bonsai5D+.  GNU GPL v3 or later.

import time as _time

from ...tool.cost import (
    PRICED_BOQ_TYPES,
    copy_cost_values,
    get_cost_item_children,
    get_schedule_leaf_items,
    get_item_quantity,
    get_item_quantity_unit,
    get_item_unit_price,
    ifc_unit_to_str,
)

SOURCE_TYPES = {*PRICED_BOQ_TYPES, "UNPRICEDBILLOFQUANTITIES"}

_ENUM_TTL = 1.0  # seconds before enum caches rebuild

_safety_enum_cache = {}          # {sid: items_list}
_boq_cache: tuple = (0.0, None)  # (timestamp, result)
_tender_cache: tuple = (0.0, None)


def _invalidate_tender_enum_caches():
    global _safety_enum_cache, _boq_cache, _tender_cache
    _safety_enum_cache = {}
    _boq_cache = (0.0, None)
    _tender_cache = (0.0, None)

_cmp = {
    "source_name": "",
    "rows": [],
    "source_grand": 0.0,
    "tender_names": [],
    "tender_grands": [],
}


def _get_ifc():
    try:
        from bonsai import tool
        return tool.Ifc.get()
    except Exception:
        return None


def _get_schedules(predefined_type):
    file = _get_ifc()
    if file is None:
        return []
    types = {predefined_type} if isinstance(predefined_type, str) else set(predefined_type)
    return [s for s in file.by_type("IfcCostSchedule") if s.PredefinedType in types]


def _get_quantity(cost_item):
    """(unit label, quantity) for the tender tables: the sum of the measurement
    rows, an item with no quantity counting once."""
    qty = get_item_quantity(cost_item)
    unit = ifc_unit_to_str(get_item_quantity_unit(cost_item))
    return unit, 1.0 if qty is None else float(qty)


_iter_leaves = get_schedule_leaf_items


def _copy_items(tool_module, source_schedule, target_schedule,
                discount_pct=0.0, safety_item_id="NONE"):
    import ifcopenshell.util.cost
    import ifcopenshell.util.element
    ifc = tool_module.Ifc.get()
    factor = 1.0 - discount_pct / 100.0
    exclude_id = safety_item_id if safety_item_id != "NONE" else ""

    def _copy_one(src, parent_schedule=None, parent_item=None, inside_safety=False):
        kwargs = {"cost_item": parent_item} if parent_item else {"cost_schedule": parent_schedule}
        dst = tool_module.Ifc.run("cost.add_cost_item", **kwargs)

        attrs = {}
        if src.Name:
            attrs["Name"] = src.Name
        if src.Identification:
            attrs["Identification"] = src.Identification
        if src.Description:
            attrs["Description"] = src.Description
        if attrs:
            tool_module.Ifc.run("cost.edit_cost_item", cost_item=dst, attributes=attrs)

        quantities = [ifcopenshell.util.element.copy(ifc, q) for q in (src.CostQuantities or [])]
        if quantities:
            dst.CostQuantities = quantities

        children = get_cost_item_children(src)
        is_leaf = not children

        if exclude_id.startswith("#"):
            _matches = src.id() == int(exclude_id[1:])
        else:
            _matches = bool(exclude_id) and (src.Identification or "") == exclude_id
        now_safety = inside_safety or _matches

        if not is_leaf:
            copy_cost_values(tool_module, src, dst)
        elif discount_pct > 0.0:
            base = get_item_unit_price(src)
            if base != 0.0:
                price = base if now_safety else base * factor
                cv = tool_module.Ifc.run("cost.add_cost_value", parent=dst)
                tool_module.Ifc.run("cost.edit_cost_value", cost_value=cv,
                                    attributes={"AppliedValue": price})

        for child in children:
            _copy_one(child, parent_item=dst, inside_safety=now_safety)

    for root in ifcopenshell.util.cost.get_root_cost_items(source_schedule):
        _copy_one(root, parent_schedule=target_schedule)


def _build_comparison(source_schedule, tender_schedules):
    src_index = {}
    src_order = []
    for item in _iter_leaves(source_schedule):
        ident = item.Identification or item.Name or ""
        if ident not in src_index:
            src_order.append(ident)
        unit, qty = _get_quantity(item)
        pu = get_item_unit_price(item)
        src_index[ident] = {"name": item.Name or "", "unit": unit, "qty": qty,
                             "base_pu": pu, "base_total": qty * pu}

    tender_indices = []
    for ts in tender_schedules:
        idx = {}
        for item in _iter_leaves(ts):
            ident = item.Identification or item.Name or ""
            _, qty = _get_quantity(item)
            pu = get_item_unit_price(item)
            idx[ident] = {"pu": pu, "total": qty * pu}
        tender_indices.append({"name": ts.Name or f"#{ts.id()}", "index": idx})

    rows = []
    source_grand = 0.0
    tender_grands = [0.0] * len(tender_schedules)

    for ident in src_order:
        src = src_index[ident]
        row = {"identification": ident, **src, "tenders": []}
        source_grand += src["base_total"]
        for i, td in enumerate(tender_indices):
            t = td["index"].get(ident, {"pu": 0.0, "total": 0.0})
            tender_grands[i] += t["total"]
            row["tenders"].append({"name": td["name"], **t})
        rows.append(row)

    return rows, source_grand, tender_grands, [td["name"] for td in tender_indices]


# Dynamic enum callbacks ─────────────────────────────────────────────────────

def _safety_item_enum(self, context):
    _default = [("NONE", "(none)", "Do not exclude any subtree from the discount")]
    try:
        sid = getattr(context.scene, "tender_source_boq", "0")
        if sid == "0":
            return _default
        if sid in _safety_enum_cache:
            return _safety_enum_cache[sid]
        file = _get_ifc()
        if file is None:
            return _default
        import ifcopenshell.util.cost
        items = [_default[0]]
        schedule = file.by_id(int(sid))

        for item in ifcopenshell.util.cost.get_schedule_cost_items(schedule):
            if not get_cost_item_children(item):
                continue
            ident = item.Identification or ""
            enum_id = ident if ident else f"#{item.id()}"
            label = f"[{ident}]  {item.Name or ''}" if ident else (item.Name or f"#{item.id()}")
            items.append((enum_id, label, ""))
        _safety_enum_cache[sid] = items
        return items
    except Exception:
        return _default


def _boq_items(self, context):
    global _boq_cache
    ts, result = _boq_cache
    if result is not None and _time.monotonic() - ts < _ENUM_TTL:
        return result
    try:
        schedules = _get_schedules(SOURCE_TYPES)
        result = [(str(s.id()), s.Name or f"#{s.id()}", "") for s in schedules] if schedules else [("0", "No BoQ found", "")]
    except Exception:
        result = [("0", "Error reading IFC", "")]
    _boq_cache = (_time.monotonic(), result)
    return result


def _tender_items(self, context):
    global _tender_cache
    ts, result = _tender_cache
    if result is not None and _time.monotonic() - ts < _ENUM_TTL:
        return result
    try:
        schedules = _get_schedules("TENDER")
        result = [(str(s.id()), s.Name or f"#{s.id()}", "") for s in schedules] if schedules else [("0", "No Tender schedules found", "")]
    except Exception:
        result = [("0", "Error reading IFC", "")]
    _tender_cache = (_time.monotonic(), result)
    return result
