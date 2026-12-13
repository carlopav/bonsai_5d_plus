"""A comparable snapshot of a cost item's cost data, for copy / round-trip tests.

Two items with equal fingerprints carry the same cost information: the same
values (name, description/reference, category, amount, operator), the same
unit basis — pointing at the *same* unit entity, so a copy that duplicates
units shows up — and the same component tree, in order.
"""

import ifcopenshell.util.cost as cost_util


def cost_value(cv):
    ub = cv.UnitBasis
    return {
        "Name": cv.Name,
        "Description": cv.Description,
        "Category": cv.Category,
        "AppliedValue": round(cost_util.get_primitive_applied_value(cv.AppliedValue), 6),
        "ArithmeticOperator": cv.ArithmeticOperator,
        "UnitBasis": (round(ub.ValueComponent.wrappedValue, 6), ub.UnitComponent.id()) if ub else None,
        "Components": [cost_value(c) for c in (cv.Components or [])],
    }


def values(item):
    return [cost_value(cv) for cv in (item.CostValues or [])]


def quantities(item):
    return [
        (q.is_a(), q.Name, round(float(q[3] or 0.0), 6),
         q.Unit.id() if getattr(q, "Unit", None) else None,
         getattr(q, "Formula", None))
        for q in (item.CostQuantities or [])
    ]


def item(entity):
    return {
        "ObjectType": entity.ObjectType,
        "values": values(entity),
        "quantities": quantities(entity),
    }


def diff(a, b, path=""):
    """Human-readable list of differences between two fingerprints."""
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            out += diff(a.get(key), b.get(key), f"{path}.{key}" if path else key)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: {len(a)} entries vs {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            out += diff(x, y, f"{path}[{i}]")
    elif a != b:
        out.append(f"{path}: {a!r} != {b!r}")
    return out
