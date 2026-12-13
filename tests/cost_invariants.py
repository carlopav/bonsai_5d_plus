"""Structural checks on the cost data of any IFC file.

Usable from the tests (every scenario is checked after it is built) and on
real projects from the command line, with Blender's Python:

    .\\run_tests.ps1 ...                      (the tests)
    <blender python> tests\\cost_invariants.py "path\\to\\file.ifc" [--schema]

Each finding is an Issue(level, code, entity_id, message):

* error   — the file says something wrong: Bonsai and the add-on will show
            or export wrong figures, or the file breaks an IFC rule.
* warning — harmless for the figures but untidy (leftover entities, cached
            values out of date), worth cleaning up.

Checks:
  quantity-unit-type     IfcQuantityArea/Volume/… whose Unit has another UnitType
                         (an IFC4 WHERE rule: WR21/WR22/…)
  duplicate-unit         two unit entities that mean the same unit
  multiple-controllers   an item priced from more than one rate
  linked-not-shared      a linked item not sharing its rate's IfcCostValue entities
  rate-analysis-*        an item marked RATE_ANALYSIS whose layout the editor
                         and the prints can't read back reliably
  orphan-*               cost values / unit bases / quantities nobody references
  schema                 ifcopenshell.validate findings (--schema only, slow)
"""

import collections
import sys

import ifcopenshell
import ifcopenshell.util.cost as cost_util


Issue = collections.namedtuple("Issue", "level code entity_id message")

_QUANTITY_UNIT_TYPE = {
    "IfcQuantityLength": "LENGTHUNIT",
    "IfcQuantityArea": "AREAUNIT",
    "IfcQuantityVolume": "VOLUMEUNIT",
    "IfcQuantityWeight": "MASSUNIT",
    "IfcQuantityTime": "TIMEUNIT",
}

_MARKUP_ORDER = ["Safety Percentage", "Overhead", "Profit"]
_ROUNDING = "Rounding"


def check(file, schema=False):
    issues = []
    issues += _quantity_unit_types(file)
    issues += _duplicate_units(file)
    issues += _rate_links(file)
    issues += _rate_analyses(file)
    issues += _orphans(file)
    if schema:
        issues += _schema(file)
    return issues


def errors(issues):
    return [i for i in issues if i.level == "error"]


# ---------------------------------------------------------------------------

def _quantity_unit_types(file):
    out = []
    for q in file.by_type("IfcPhysicalSimpleQuantity"):
        expected = _QUANTITY_UNIT_TYPE.get(q.is_a())
        unit = getattr(q, "Unit", None)
        if expected and unit is not None and unit.UnitType != expected:
            out.append(Issue("error", "quantity-unit-type", q.id(),
                             f"{q.is_a()} '{q.Name}' has unit '{unit.Name}' of type "
                             f"{unit.UnitType}, IFC requires {expected}"))
    return out


def _unit_key(unit):
    if unit.is_a("IfcSIUnit"):
        return ("SI", unit.UnitType, unit.Name, unit.Prefix)
    if unit.is_a("IfcConversionBasedUnit"):
        factor = unit.ConversionFactor
        value = factor.ValueComponent.wrappedValue if factor else None
        base = _unit_key(factor.UnitComponent) if factor and factor.UnitComponent else None
        return ("CONV", unit.UnitType, (unit.Name or "").upper(), value, base)
    if unit.is_a("IfcContextDependentUnit"):
        return ("CTX", unit.UnitType, (unit.Name or "").strip().lower())
    return None


def _duplicate_units(file):
    groups = collections.defaultdict(list)
    for unit in file.by_type("IfcNamedUnit"):
        key = _unit_key(unit)
        if key is not None:
            groups[key].append(unit)
    out = []
    for key, units in groups.items():
        if len(units) > 1:
            ids = ", ".join(f"#{u.id()}" for u in units)
            out.append(Issue("warning", "duplicate-unit", units[1].id(),
                             f"{len(units)} entities for the same unit {key[1]} "
                             f"'{units[0].Name}': {ids}"))
    return out


def _controllers(item):
    return [rel.RelatingControl for rel in (item.HasAssignments or [])
            if rel.is_a("IfcRelAssignsToControl") and rel.RelatingControl.is_a("IfcCostItem")]


def _rate_links(file):
    out = []
    for item in file.by_type("IfcCostItem"):
        controllers = _controllers(item)
        if len(controllers) > 1:
            names = ", ".join(f"#{c.id()} {c.Identification}" for c in controllers)
            out.append(Issue("error", "multiple-controllers", item.id(),
                             f"item {item.Identification} is priced from {len(controllers)} "
                             f"rates: {names}"))
        if controllers:
            rate = controllers[0]
            mine = [cv.id() for cv in (item.CostValues or [])]
            theirs = [cv.id() for cv in (rate.CostValues or [])]
            if mine != theirs:
                out.append(Issue("error", "linked-not-shared", item.id(),
                                 f"item {item.Identification} is linked to rate "
                                 f"{rate.Identification} but has its own cost values"))
    return out


def _value(cv):
    return cost_util.get_primitive_applied_value(cv.AppliedValue)


def _rate_analyses(file):
    out = []
    for item in file.by_type("IfcCostItem"):
        if item.ObjectType != "RATE_ANALYSIS":
            continue
        values = list(item.CostValues or [])
        lines = values[0].Components if len(values) == 1 and values[0].Components else values
        if not {"Overhead", "Profit"} <= {cv.Category for cv in lines}:
            # The values were replaced by something unaware of the marker (e.g.
            # Bonsai linking the item to a rate): the add-on ignores the marker.
            out.append(Issue("warning", "rate-analysis-stale-marker", item.id(),
                             f"{item.Identification}: marked RATE_ANALYSIS but holds no analysis"))
            continue
        if len(values) != 1 or not values[0].Components:
            out.append(Issue("error", "rate-analysis-layout", item.id(),
                             f"{item.Identification}: marked RATE_ANALYSIS but not one summary "
                             f"value with components ({len(values)} top-level values)"))
            continue
        summary = values[0]
        if summary.ArithmeticOperator != "ADD":
            out.append(Issue("error", "rate-analysis-layout", item.id(),
                             f"{item.Identification}: summary operator is "
                             f"{summary.ArithmeticOperator}, Bonsai would not sum the components"))
        computed = cost_util.calculate_applied_value(item, summary)
        cached = _value(summary)
        if abs(computed - cached) > 0.005:
            out.append(Issue("warning", "rate-analysis-stale-total", item.id(),
                             f"{item.Identification}: summary caches {cached:.2f}, "
                             f"components add up to {computed:.2f}"))
        categories = [c.Category for c in summary.Components]
        markups = [c for c in categories if c in _MARKUP_ORDER]
        if markups != sorted(markups, key=_MARKUP_ORDER.index):
            out.append(Issue("error", "rate-analysis-markup-order", item.id(),
                             f"{item.Identification}: markups out of order: {markups}"))
        if markups:
            first = categories.index(markups[0])
            last = len(categories) - 1 - categories[::-1].index(markups[-1])
            if any(c not in _MARKUP_ORDER for c in categories[first:last + 1]):
                out.append(Issue("error", "rate-analysis-markup-order", item.id(),
                                 f"{item.Identification}: the markup block is interrupted "
                                 f"by components: {categories}"))
        if _ROUNDING in categories and categories[-1] != _ROUNDING:
            out.append(Issue("error", "rate-analysis-markup-order", item.id(),
                             f"{item.Identification}: Rounding is not the last component"))
    return out


def _orphans(file):
    out = []
    for ifc_class, code in (
        ("IfcCostValue", "orphan-cost-value"),
        ("IfcMeasureWithUnit", "orphan-unit-basis"),
        ("IfcPhysicalSimpleQuantity", "orphan-quantity"),
    ):
        orphans = [e for e in file.by_type(ifc_class) if file.get_total_inverses(e) == 0]
        if orphans:
            sample = ", ".join(f"#{e.id()}" for e in orphans[:8])
            out.append(Issue("warning", code, orphans[0].id(),
                             f"{len(orphans)} unreferenced {ifc_class}: {sample}"
                             f"{' …' if len(orphans) > 8 else ''}"))
    return out


def _schema(file):
    import ifcopenshell.validate

    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(file, logger)
    out = []
    for statement in logger.statements:
        instance = statement.get("instance")
        entity_id = instance.id() if hasattr(instance, "id") else 0
        out.append(Issue("error", "schema", entity_id, str(statement.get("message", statement))))
    return out


# ---------------------------------------------------------------------------

def format_report(issues):
    if not issues:
        return "No issues."
    lines = []
    for issue in sorted(issues, key=lambda i: (i.level != "error", i.code, i.entity_id)):
        lines.append(f"{issue.level.upper():8} {issue.code:30} #{issue.entity_id:<8} {issue.message}")
    counts = collections.Counter(i.level for i in issues)
    lines.append(f"\n{counts['error']} error(s), {counts['warning']} warning(s)")
    return "\n".join(lines)


def main(argv):
    paths = [a for a in argv if not a.startswith("--")]
    schema = "--schema" in argv
    if not paths:
        print(__doc__)
        return 2
    worst = 0
    for path in paths:
        print(f"== {path}")
        issues = check(ifcopenshell.open(path), schema=schema)
        print(format_report(issues))
        if errors(issues):
            worst = 1
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
