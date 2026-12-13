# Bonsai - OpenBIM 5D Blender Add-on based on Bonsai
# Copyright (C) 2026 Carlo Pavan <carlopav@gmail.com>
#
# This file is part of Bonsai5D+.
#
# Bonsai5D+ is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Bonsai5D+ is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Bonsai5D+.  If not, see <http://www.gnu.org/licenses/>.

"""Shared IFC cost helpers — used by module/rate_list_importer and module/import_export."""

import json
import re


# IfcCostSchedule.PredefinedType values handled as a priced Bill of Quantities:
# the proper priced BoQ plus cost estimates (ESTIMATE), cost plans (COSTPLAN) and
# budgets (BUDGET), which carry priced cost items with quantities and so use the
# same handling and PDF template. Single source of truth shared across modules.
PRICED_BOQ_TYPES = ("PRICEDBILLOFQUANTITIES", "ESTIMATE", "COSTPLAN", "BUDGET")


# ---------------------------------------------------------------------------
# Unit resolution helpers (shared with rate_analysis)
# ---------------------------------------------------------------------------

# unit string → (UnitType, IFC_Name, Prefix|None)
_UNIT_TO_SI_DESCRIPTOR = {
    "mq": ("AREAUNIT",   "SQUARE_METRE", None),
    "m2": ("AREAUNIT",   "SQUARE_METRE", None),
    "m²": ("AREAUNIT",   "SQUARE_METRE", None),
    "mc": ("VOLUMEUNIT", "CUBIC_METRE",  None),
    "m3": ("VOLUMEUNIT", "CUBIC_METRE",  None),
    "m³": ("VOLUMEUNIT", "CUBIC_METRE",  None),
    "m":  ("LENGTHUNIT", "METRE",        None),
    "ml": ("LENGTHUNIT", "METRE",        None),
    "lm": ("LENGTHUNIT", "METRE",        None),
    "km": ("LENGTHUNIT", "METRE",        "KILO"),
    "dm": ("LENGTHUNIT", "METRE",        "DECI"),
    "cm": ("LENGTHUNIT", "METRE",        "CENTI"),
    # Area and volume sub-multiples are prefixed SQUARE_/CUBIC_METRE, as IFC
    # defines them: the prefix applies to the metre, so CENTI SQUARE_METRE is
    # (cm)² = 0.0001 m². See _check_prefixed_power_units.
    "dm2": ("AREAUNIT",   "SQUARE_METRE", "DECI"),
    "dmq": ("AREAUNIT",   "SQUARE_METRE", "DECI"),
    "dm²": ("AREAUNIT",   "SQUARE_METRE", "DECI"),
    "cm2": ("AREAUNIT",   "SQUARE_METRE", "CENTI"),
    "cmq": ("AREAUNIT",   "SQUARE_METRE", "CENTI"),
    "cm²": ("AREAUNIT",   "SQUARE_METRE", "CENTI"),
    "dmc": ("VOLUMEUNIT", "CUBIC_METRE",  "DECI"),
    "dm3": ("VOLUMEUNIT", "CUBIC_METRE",  "DECI"),
    "dm³": ("VOLUMEUNIT", "CUBIC_METRE",  "DECI"),
    "cmc": ("VOLUMEUNIT", "CUBIC_METRE",  "CENTI"),
    "cm3": ("VOLUMEUNIT", "CUBIC_METRE",  "CENTI"),
    "cm³": ("VOLUMEUNIT", "CUBIC_METRE",  "CENTI"),
    "kg": ("MASSUNIT",   "GRAM",         "KILO"),
    "t":  ("MASSUNIT",   "GRAM",         "MEGA"),
    "ton": ("MASSUNIT",  "GRAM",         "MEGA"),
}

# unit string → (UnitType, canonical_name, factor, SI_base_UnitType, SI_base_Name, SI_base_Prefix)
# factor = how many SI-base units one of these equals (e.g. 1 h = 3600 s).
#
# Names follow the IFC convention ifcopenshell uses for conversion based units
# (lowercase words: "hour", "litre", ...), so that ifcopenshell.util.unit finds
# them, e.g. get_unit_symbol, which ifc5d uses for quantity units. Files written
# before 2026-12 have uppercase names ("HOUR"): units are matched by name
# ignoring case, so they are still reused.
_UNIT_TO_CONVERSION_DESCRIPTOR = {
    "h":   ("TIMEUNIT", "hour",   3600.0, "TIMEUNIT", "SECOND", None),
    "ore": ("TIMEUNIT", "hour",   3600.0, "TIMEUNIT", "SECOND", None),
    "ora": ("TIMEUNIT", "hour",   3600.0, "TIMEUNIT", "SECOND", None),
    "min": ("TIMEUNIT", "minute",   60.0, "TIMEUNIT", "SECOND", None),
    "l":   ("VOLUMEUNIT", "litre",   0.001, "VOLUMEUNIT", "CUBIC_METRE", None),
    # Mass: 1 quintal = 100 kg. ifcopenshell has no symbol for it ("?").
    "q":        ("MASSUNIT", "quintal", 100.0, "MASSUNIT", "GRAM", "KILO"),
    "quintale": ("MASSUNIT", "quintal", 100.0, "MASSUNIT", "GRAM", "KILO"),
    "quintali": ("MASSUNIT", "quintal", 100.0, "MASSUNIT", "GRAM", "KILO"),
    "100 kg":   ("MASSUNIT", "quintal", 100.0, "MASSUNIT", "GRAM", "KILO"),
}

# UnitType → IfcDimensionalExponents tuple
# (Length, Mass, Time, ElectricCurrent, Temperature, Substance, Luminous).
_UNIT_TYPE_EXPONENTS = {
    "LENGTHUNIT": (1, 0, 0, 0, 0, 0, 0),
    "AREAUNIT":   (2, 0, 0, 0, 0, 0, 0),
    "VOLUMEUNIT": (3, 0, 0, 0, 0, 0, 0),
    "MASSUNIT":   (0, 1, 0, 0, 0, 0, 0),
    "TIMEUNIT":   (0, 0, 1, 0, 0, 0, 0),
}


# Reverse lookups: IFC unit entity → preferred display abbreviation
_SI_DESCRIPTOR_TO_ABBR = {}
for _abbr, _desc in _UNIT_TO_SI_DESCRIPTOR.items():
    if _desc not in _SI_DESCRIPTOR_TO_ABBR:
        _SI_DESCRIPTOR_TO_ABBR[_desc] = _abbr

_CONVERSION_NAME_TO_ABBR = {}
for _abbr, (_, _name, *_) in _UNIT_TO_CONVERSION_DESCRIPTOR.items():
    if _name not in _CONVERSION_NAME_TO_ABBR:   # keyed lowercase, see above
        _CONVERSION_NAME_TO_ABBR[_name] = _abbr


def ifc_unit_to_str(unit_entity):
    """Return the preferred display abbreviation for an IFC unit entity."""
    if unit_entity is None:
        return ""
    if unit_entity.is_a("IfcSIUnit"):
        key = (unit_entity.UnitType, unit_entity.Name, unit_entity.Prefix or None)
        return _SI_DESCRIPTOR_TO_ABBR.get(key, str(unit_entity.Name or ""))
    if unit_entity.is_a("IfcConversionBasedUnit"):
        name = (getattr(unit_entity, "Name", None) or "").lower()
        return _CONVERSION_NAME_TO_ABBR.get(name, str(getattr(unit_entity, "Name", None) or ""))
    return str(getattr(unit_entity, "Name", None) or "")


def _find_si_unit(file, unit_type, si_name, prefix):
    for u in file.by_type("IfcSIUnit"):
        if u.UnitType == unit_type and u.Name == si_name and (u.Prefix or None) == prefix:
            return u
    return None


def _check_prefixed_power_units():
    """Raise if this ifcopenshell scales a prefixed SQUARE_/CUBIC_METRE
    linearly (CENTI SQUARE_METRE = 0.01 m² instead of 0.0001 m²). Fixed in
    IfcOpenShell in August 2026 (issue #9278); with an older Bonsai every
    quantity in dm², cm², dm³ or cm³ would be converted wrongly."""
    import ifcopenshell
    import ifcopenshell.util.unit

    probe = ifcopenshell.file(schema="IFC4")
    unit = probe.createIfcSIUnit(UnitType="AREAUNIT", Prefix="CENTI", Name="SQUARE_METRE")
    if abs(ifcopenshell.util.unit.get_named_unit_scale(unit) - 1e-4) > 1e-12:
        raise RuntimeError(
            "This Bonsai is too old for dm², cm², dm³ and cm³: its IfcOpenShell "
            "converts them wrongly (fixed in August 2026, IfcOpenShell issue #9278). "
            "Please update Bonsai."
        )


def _get_or_create_si_unit(file, unit_type, si_name, prefix):
    found = _find_si_unit(file, unit_type, si_name, prefix)
    if found:
        return found
    if prefix and si_name in ("SQUARE_METRE", "CUBIC_METRE"):
        _check_prefixed_power_units()
    import ifcopenshell.api.unit
    import ifcopenshell.util.unit
    # The unit type alone names an SI unit (AREAUNIT -> SQUARE_METRE, ...).
    assert ifcopenshell.util.unit.si_type_names.get(unit_type) == si_name, (unit_type, si_name)
    return ifcopenshell.api.unit.add_si_unit(file, unit_type=unit_type, prefix=prefix)


def _make_dimensional_exponents(file, unit_type):
    e = _UNIT_TYPE_EXPONENTS.get(unit_type, (0, 0, 0, 0, 0, 0, 0))
    return file.create_entity(
        "IfcDimensionalExponents",
        LengthExponent=e[0], MassExponent=e[1], TimeExponent=e[2],
        ElectricCurrentExponent=e[3], ThermodynamicTemperatureExponent=e[4],
        AmountOfSubstanceExponent=e[5], LuminousIntensityExponent=e[6],
    )


def get_or_create_unit_entity(file, unit_str):
    """Return an IFC unit entity for unit_str, reusing project units where possible."""
    key = unit_str.lower().strip()

    si_desc = _UNIT_TO_SI_DESCRIPTOR.get(key)
    if si_desc:
        return _get_or_create_si_unit(file, *si_desc)

    conv_desc = _UNIT_TO_CONVERSION_DESCRIPTOR.get(key)
    if conv_desc:
        unit_type, name, factor, base_type, base_name, base_prefix = conv_desc
        for u in file.by_type("IfcConversionBasedUnit"):
            if u.UnitType == unit_type and (u.Name or "").lower() == name:
                return u
        # TODO: replace the hand-built unit below with
        # ifcopenshell.api.unit.add_conversion_based_unit(file, name=name) once
        # IfcOpenShell reuses the project's base IfcSIUnit instead of adding a
        # new one each time: IfcOpenShell issue #10542, PR #10543. (The quintal would also
        # need adding to util.unit's tables: accepted as is.)
        base_si = _get_or_create_si_unit(file, base_type, base_name, base_prefix)
        dims = _make_dimensional_exponents(file, unit_type)
        conversion_factor = file.create_entity(
            "IfcMeasureWithUnit",
            ValueComponent=file.create_entity("IfcNumericMeasure", factor),
            UnitComponent=base_si,
        )
        return file.create_entity(
            "IfcConversionBasedUnit",
            Dimensions=dims,
            UnitType=unit_type,
            Name=name,
            ConversionFactor=conversion_factor,
        )

    for ifc_class in ("IfcConversionBasedUnit", "IfcContextDependentUnit"):
        for u in file.by_type(ifc_class):
            if (u.Name or "").lower().strip() == key:
                return u

    import ifcopenshell.api.unit
    return ifcopenshell.api.unit.add_context_dependent_unit(file, unit_type="USERDEFINED", name=unit_str)


def set_unit_basis(file, cv, qty, unit_str):
    """Set cv.UnitBasis = IfcMeasureWithUnit(qty, unit_entity). Returns True on success."""
    if not qty:
        return False
    effective_unit = unit_str if unit_str else "1"
    try:
        unit_entity = get_or_create_unit_entity(file, effective_unit)
        wrapped_qty = file.create_entity("IfcNumericMeasure", qty)
        unit_basis = file.create_entity(
            "IfcMeasureWithUnit",
            ValueComponent=wrapped_qty,
            UnitComponent=unit_entity,
        )
        cv.UnitBasis = unit_basis
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Unit picker helpers — IFC-native unit choice, used by cost_item_editor's
# Fixed and Rate Analysis unit dropdowns (as opposed to the abbreviation-
# string helpers above, which stay in use for the XPWE/rate-list importers).
# ---------------------------------------------------------------------------

# UnitType values relevant to a cost item's unit of measure — mirrors Bonsai's
# own tool.Cost.get_units() allowlist (excludes monetary/plane-angle/etc).
_UNIT_PICKER_TYPES = {"AREAUNIT", "LENGTHUNIT", "TIMEUNIT", "VOLUMEUNIT", "MASSUNIT", "USERDEFINED"}


def project_unit_entities(file):
    """Unit entities declared in IfcProject.UnitsInContext.Units, restricted
    to the types relevant to a cost item's unit of measure."""
    projects = file.by_type("IfcProject")
    if not projects:
        return []
    assignment = projects[0].UnitsInContext
    if assignment is None:
        return []
    return [u for u in (assignment.Units or []) if u.is_a("IfcNamedUnit") and u.UnitType in _UNIT_PICKER_TYPES]


def resolve_unit_choice(file, enum_value, custom_str=""):
    """Resolve a unit picker's enum value ('NONE' / 'USERDEFINED' / a unit
    entity's step-id as a string) to an IFC unit entity, or None.

    The 'USERDEFINED' case reuses get_or_create_unit_entity so a custom
    string still resolves to (and reuses) a real project unit entity rather
    than creating duplicates.
    """
    if not enum_value or enum_value == "NONE":
        return None
    if enum_value == "USERDEFINED":
        text = (custom_str or "").strip()
        return get_or_create_unit_entity(file, text) if text else None
    try:
        return file.by_id(int(enum_value))
    except Exception:
        return None


def set_unit_basis_entity(file, cv, qty, unit_entity):
    """Set cv.UnitBasis = IfcMeasureWithUnit(qty, unit_entity) from an
    already-resolved unit entity — no abbreviation-string round trip.

    Writes UnitBasis even when qty is 0 (e.g. a Rate Analysis component not
    yet measured) as long as a unit was actually chosen — the unit of
    measure is meaningful on its own and downstream readers (the BoQ
    PDF/ODS "Unit" column) key off UnitBasis regardless of the quantity
    value. When unit_entity is None, falls back to the same dimensionless
    "1" placeholder unit that set_unit_basis() uses, so a quantity
    multiplier is still recorded — but only when qty is non-zero, since
    there is nothing meaningful to record with neither a unit nor a qty.
    Returns True on success.
    """
    if unit_entity is None and not qty:
        return False
    try:
        if unit_entity is None:
            unit_entity = get_or_create_unit_entity(file, "1")
        wrapped_qty = file.create_entity("IfcNumericMeasure", qty or 0.0)
        cv.UnitBasis = file.create_entity(
            "IfcMeasureWithUnit",
            ValueComponent=wrapped_qty,
            UnitComponent=unit_entity,
        )
        return True
    except Exception:
        return False


_UNIT_TYPE_TO_QUANTITY = {
    "AREAUNIT":   ("IfcQuantityArea",   "AreaValue"),
    "VOLUMEUNIT": ("IfcQuantityVolume", "VolumeValue"),
    "LENGTHUNIT": ("IfcQuantityLength", "LengthValue"),
    "MASSUNIT":   ("IfcQuantityWeight", "WeightValue"),
    "TIMEUNIT":   ("IfcQuantityTime",   "TimeValue"),
}


def ifc_quantity_type_from_unit(unit_entity):
    """Map a resolved IFC unit entity to (IfcClass, value_attribute) for
    IfcCostItem.CostQuantities, using its UnitType directly — no abbreviation
    lookup needed since we already hold the real entity."""
    unit_type = getattr(unit_entity, "UnitType", None) if unit_entity is not None else None
    return _UNIT_TYPE_TO_QUANTITY.get(unit_type, ("IfcQuantityCount", "CountValue"))


def _ifc_str(s):
    """Strip whitespace; return None if empty (IfcLabel must be non-empty)."""
    s = (s or "").strip()
    return s or None


_UNIT_TO_IFC_QUANTITY = {
    # Area
    "m2":    ("IfcQuantityArea",   "AreaValue"),
    "mq":    ("IfcQuantityArea",   "AreaValue"),
    "m²":    ("IfcQuantityArea",   "AreaValue"),
    "mq/cm": ("IfcQuantityArea",   "AreaValue"),   # surface × thickness layer; area is the input
    "dm2":   ("IfcQuantityArea",   "AreaValue"),
    "dmq":   ("IfcQuantityArea",   "AreaValue"),
    "dm²":   ("IfcQuantityArea",   "AreaValue"),
    "cm2":   ("IfcQuantityArea",   "AreaValue"),
    "cmq":   ("IfcQuantityArea",   "AreaValue"),
    "cm²":   ("IfcQuantityArea",   "AreaValue"),
    # Volume
    "m3":    ("IfcQuantityVolume", "VolumeValue"),
    "mc":    ("IfcQuantityVolume", "VolumeValue"),
    "m³":    ("IfcQuantityVolume", "VolumeValue"),
    "l":     ("IfcQuantityVolume", "VolumeValue"),   # litri
    "dmc":   ("IfcQuantityVolume", "VolumeValue"),   # dm³
    "cmc":   ("IfcQuantityVolume", "VolumeValue"),   # cm³
    # Length
    "m":     ("IfcQuantityLength", "LengthValue"),
    "ml":    ("IfcQuantityLength", "LengthValue"),
    "lm":    ("IfcQuantityLength", "LengthValue"),
    "cm":    ("IfcQuantityLength", "LengthValue"),
    "dm":    ("IfcQuantityLength", "LengthValue"),
    "km":    ("IfcQuantityLength", "LengthValue"),
    # Weight
    "kg":    ("IfcQuantityWeight", "WeightValue"),
    "t":     ("IfcQuantityWeight", "WeightValue"),
    "ton":   ("IfcQuantityWeight", "WeightValue"),
    "q":     ("IfcQuantityWeight", "WeightValue"),
    "quintale": ("IfcQuantityWeight", "WeightValue"),
    "quintali": ("IfcQuantityWeight", "WeightValue"),
    "100 kg":("IfcQuantityWeight", "WeightValue"),
    # Time
    "h":     ("IfcQuantityTime",   "TimeValue"),
    "ore":   ("IfcQuantityTime",   "TimeValue"),
    "ora":   ("IfcQuantityTime",   "TimeValue"),
    "min":   ("IfcQuantityTime",   "TimeValue"),
    # Count — dimensionless or non-mappable units
    "n":       ("IfcQuantityCount", "CountValue"),
    "n.":      ("IfcQuantityCount", "CountValue"),
    "nr":      ("IfcQuantityCount", "CountValue"),
    "nr.":     ("IfcQuantityCount", "CountValue"),
    "cad":     ("IfcQuantityCount", "CountValue"),
    "pz":      ("IfcQuantityCount", "CountValue"),
    "corpo":   ("IfcQuantityCount", "CountValue"),
    "a corpo": ("IfcQuantityCount", "CountValue"),
    "paio":    ("IfcQuantityCount", "CountValue"),
    "coppia":  ("IfcQuantityCount", "CountValue"),
    "kw":      ("IfcQuantityCount", "CountValue"),   # power — no IfcPhysicalSimpleQuantity subtype in IFC4
    "kn":      ("IfcQuantityCount", "CountValue"),   # force — no IfcPhysicalSimpleQuantity subtype in IFC4
}


def ifc_quantity_type(unit_str):
    """Map a unit string to (IfcClass, value_attribute) for IfcCostItem.CostQuantities."""
    return _UNIT_TO_IFC_QUANTITY.get((unit_str or "").lower().strip(), ("IfcQuantityCount", "CountValue"))


# Compound price units whose quantity is measured in a simpler unit: in
# "mq/cm" (per m² per cm of thickness) the "/cm" belongs to the price only.
_QUANTITY_UNIT_OF = {"mq/cm": "mq"}


def get_or_create_quantity_unit(file, unit_str):
    """The unit entity for the quantities of an item priced in unit_str; agrees
    with ifc_quantity_type(unit_str)."""
    key = (unit_str or "").lower().strip()
    return get_or_create_unit_entity(file, _QUANTITY_UNIT_OF.get(key, unit_str))


# Canonical quantity type info — single source of truth shared across modules.
# Keys are the Blender enum identifiers used in prop.py.
QTY_TYPE_INFO = {
    'AREA':   {'label': "Area",   'ifc_class': "IfcQuantityArea",   'value_attr': "AreaValue",    'abbr': "m²"},
    'VOLUME': {'label': "Volume", 'ifc_class': "IfcQuantityVolume",  'value_attr': "VolumeValue",  'abbr': "m³"},
    'LENGTH': {'label': "Length", 'ifc_class': "IfcQuantityLength",  'value_attr': "LengthValue",  'abbr': "m"},
    'COUNT':  {'label': "Count",  'ifc_class': "IfcQuantityCount",   'value_attr': "CountValue",   'abbr': ""},
    'WEIGHT': {'label': "Weight", 'ifc_class': "IfcQuantityWeight",  'value_attr': "WeightValue",  'abbr': "kg"},
    'TIME':   {'label': "Time",   'ifc_class': "IfcQuantityTime",    'value_attr': "TimeValue",    'abbr': "h"},
    # IFC4X3 only — generic numeric value (not a discrete count)
    'NUMBER': {'label': "Number", 'ifc_class': "IfcQuantityNumber",  'value_attr': "NumberValue",  'abbr': ""},
}
# Reverse: IfcClassName → type_id
QTY_FROM_IFC_CLASS = {info['ifc_class']: k for k, info in QTY_TYPE_INFO.items()}


def refresh_cost_ui(tool):
    """Refresh the Bonsai cost schedule tree. Call after any IFC cost modification."""
    import bpy
    import bonsai.bim.module.cost.data
    bonsai.bim.module.cost.data.refresh()
    if bpy.context.scene.BIMCostProperties.active_cost_schedule_id != 0:
        tool.Cost.load_cost_schedule_tree()


# Internal alias kept for backward compat with calls inside this file.
_refresh_ui = refresh_cost_ui


def get_cost_item_children(item):
    """Return direct IfcCostItem children of item via IsNestedBy."""
    import ifcopenshell.util.cost
    return [obj for obj in ifcopenshell.util.cost.get_nested_cost_items(item) if obj.is_a("IfcCostItem")]


def get_schedule_leaf_items(schedule):
    """Every leaf IfcCostItem of a schedule (no nested items), in tree order."""
    import ifcopenshell.util.cost
    return [
        item for item in ifcopenshell.util.cost.get_schedule_cost_items(schedule)
        if not get_cost_item_children(item)
    ]


def get_cost_item_siblings(item):
    """Return (relation, ordered siblings) for the list `item` belongs to.

    A nested cost item lives in its parent's IfcRelNests.RelatedObjects; a root
    one in the schedule's IfcRelAssignsToControl.RelatedObjects. Those are the
    lists Bonsai's cost tree walks (via ifcopenshell.util.cost), so rewriting
    them is what reorders the schedule. Returns (None, []) if neither is found.
    """
    for rel in (item.Nests or []):
        if rel.RelatingObject.is_a("IfcCostItem") and item in (rel.RelatedObjects or []):
            return rel, list(rel.RelatedObjects)
    for rel in (item.HasAssignments or []):
        if not rel.is_a("IfcRelAssignsToControl"):
            continue
        control = rel.RelatingControl
        if control is not None and control.is_a("IfcCostSchedule"):
            return rel, list(rel.RelatedObjects)
    return None, []


def move_cost_item(item, offset):
    """Move item `offset` positions among its siblings, children in tow.

    Summary items carry their whole subtree because it hangs off them by
    nesting — only the sibling list changes. Returns False (nothing written)
    when the item is already at the end it is being moved towards.
    """
    rel, siblings = get_cost_item_siblings(item)
    if rel is None:
        return False
    index = siblings.index(item)
    target = index + offset
    if target < 0 or target >= len(siblings):
        return False
    siblings.pop(index)
    siblings.insert(target, item)
    rel.RelatedObjects = siblings
    return True


def get_cost_item_parent(item):
    """The cost item `item` is nested in, or None for a root item."""
    for rel in (item.Nests or []):
        if rel.RelatingObject.is_a("IfcCostItem"):
            return rel.RelatingObject
    return None


def place_cost_item_next_to(item, anchor, after=False):
    """Move item, a sibling of anchor, to just before (or after) it. Works for
    root items (the schedule's list) and nested ones (the parent's list).
    Returns False when the two are not in the same list."""
    rel, siblings = get_cost_item_siblings(anchor)
    if rel is None or item not in siblings:
        return False
    siblings.remove(item)
    siblings.insert(siblings.index(anchor) + (1 if after else 0), item)
    rel.RelatedObjects = siblings
    return True


def is_summary_cost_item(item):
    """True if item has a SUM cost value (Category='*')."""
    return any(getattr(cv, "Category", None) == "*" for cv in (item.CostValues or []))


def iter_hierarchy_codes(schedule, start_level=0):
    """Yield (cost_item, level, hierarchy_code) for every cost item in schedule.

    Shared by the "Prints Manager" PDF export (cosmetic, read-only) and the
    "Reorder Cost Schedule" toolbox tools (which write the code back to
    Identification): a single place for the renumbering rule so both stay
    in sync.

    Levels above `start_level` (root = level 0) are left alone: each item's
    existing Identification is used verbatim as its own code and as the
    prefix for its descendants. From `start_level` down, each sibling group
    is renumbered: an item whose Identification already ends in a number
    keeps that number (bumped up only if needed to stay after a preceding
    sibling); everything else is assigned the next number in sequence — so
    existing numbering is preserved and continued rather than reset.
    """
    import ifcopenshell.util.cost as _cost_util

    def walk(items, level, parent_prefix):
        if level < start_level:
            for item in items:
                own = (item.Identification or "").strip()
                yield item, level, own
                children = get_cost_item_children(item)
                if children:
                    yield from walk(children, level + 1, own)
        else:
            running = 1
            for item in items:
                ident = (item.Identification or "").strip()
                tail = ident.rsplit(".", 1)[-1] if ident else ""
                n = int(tail) if tail.isdigit() else running
                if n < running:
                    n = running
                own = str(n) if not parent_prefix else f"{parent_prefix}.{n}"
                yield item, level, own
                running = n + 1
                children = get_cost_item_children(item)
                if children:
                    yield from walk(children, level + 1, own)

    yield from walk(_cost_util.get_root_cost_items(schedule), 0, "")


def hierarchy_code_map(schedule, start_level=0):
    """dict of {cost_item.id(): hierarchy_code}, see iter_hierarchy_codes."""
    return {item.id(): code for item, _level, code in iter_hierarchy_codes(schedule, start_level)}


def max_hierarchy_level(schedule):
    """Deepest level (root = 0) of cost items nested under schedule."""
    import ifcopenshell.util.cost as _cost_util

    def depth(items, level):
        best = level
        for item in items:
            children = get_cost_item_children(item)
            if children:
                best = max(best, depth(children, level + 1))
        return best

    return depth(_cost_util.get_root_cost_items(schedule), 0)


def remove_cost_value_deep(tool, parent, cost_value):
    """cost.remove_cost_value plus the purge it leaves as a TODO.

    A value used only by `parent` is removed with its whole Components tree
    and its UnitBasis (the unit itself is shared and stays). A value shared
    with other items, such as a rate's values on its CME items, is only taken
    off `parent`."""
    file = tool.Ifc.get()
    unit_basis_id = 0
    if file.get_total_inverses(cost_value) == 1:
        for component in list(cost_value.Components or []):
            remove_cost_value_deep(tool, cost_value, component)
        if cost_value.UnitBasis is not None:
            unit_basis_id = cost_value.UnitBasis.id()
    tool.Ifc.run("cost.remove_cost_value", parent=parent, cost_value=cost_value)
    if unit_basis_id:
        try:
            unit_basis = file.by_id(unit_basis_id)
        except RuntimeError:
            return  # already purged by a remove_cost_value that does it itself
        if file.get_total_inverses(unit_basis) == 0:
            file.remove(unit_basis)


RATE_ANALYSIS_MARKER = "RATE_ANALYSIS"   # IfcCostItem.ObjectType
RA_OVERHEAD_CATEGORY = "Overhead"
RA_PROFIT_CATEGORY = "Profit"


def get_rate_analysis_lines(item):
    """The rows of item's rate analysis: the Components of its one summary
    value, or its CostValues in the flat layout of files written before the
    summary value existed (June 2026)."""
    values = list(item.CostValues or [])
    if len(values) == 1 and values[0].Components:
        return list(values[0].Components)
    return values


def is_rate_analysis(item):
    """Whether item holds a rate analysis written by the Cost Item Editor.

    The RATE_ANALYSIS marker alone is not enough: Bonsai and other tools
    replace the values without knowing about it (e.g. linking the item to a
    rate). The analysis must also still be there, recognised by its overhead
    and profit rows, which the editor always writes, even at 0%."""
    if getattr(item, "ObjectType", None) != RATE_ANALYSIS_MARKER:
        return False
    categories = {cv.Category for cv in get_rate_analysis_lines(item)}
    return {RA_OVERHEAD_CATEGORY, RA_PROFIT_CATEGORY} <= categories


def remove_all_cost_values(tool, item):
    """Remove all of item's CostValues (see remove_cost_value_deep).

    With its values gone the item is no longer a rate analysis, so the
    RATE_ANALYSIS marker goes too: callers that write a new analysis set it
    after writing."""
    for cv in list(item.CostValues or []):
        remove_cost_value_deep(tool, item, cv)
    if item.ObjectType == RATE_ANALYSIS_MARKER:
        tool.Ifc.run("cost.edit_cost_item", cost_item=item, attributes={"ObjectType": None})


# ---------------------------------------------------------------------------
# EPU -> CME rate synchronisation
#
# A CME/BoQ cost item borrows its price from a rate item (EPU/Schedule of
# Rates) via IfcRelAssignsToControl + shared IfcCostValue entities (Bonsai's
# assign_cost_value). The rate is the single source of truth (one-way EPU->CME).
# Rewriting a rate's cost values replaces the entities and breaks the share, so
# after any rate edit we re-share the values and (on demand) propagate Name /
# Description / Identification to the dependents.
# ---------------------------------------------------------------------------

def get_cost_item_schedule(item):
    """The IfcCostSchedule an IfcCostItem belongs to (walks up the nesting), or None."""
    import ifcopenshell.util.cost
    return ifcopenshell.util.cost.get_cost_schedule(item)


def get_rate_controller(item):
    """The rate IfcCostItem controlling this one (IfcRelAssignsToControl), or None.

    Not ifcopenshell.util.cost.get_assigned_rate_cost_item: that one reads
    RelatingControl on every assignment and crashes on any other kind
    (e.g. IfcRelAssignsToGroup)."""
    for rel in (item.HasAssignments or []):
        if rel.is_a("IfcRelAssignsToControl"):
            ctrl = rel.RelatingControl
            if ctrl.is_a("IfcCostItem"):
                return ctrl
    return None


# ---------------------------------------------------------------------------
# Price, quantity and total of a cost item, as Bonsai's cost tree shows them
#
# The single reader for every module (tender, BoQ->SoR, bulk update, XPWE,
# classification, editor). It follows Bonsai's CostData._load_cost_values on
# top of ifcopenshell.util.cost, so the add-on never shows a figure that
# disagrees with Bonsai's own tree:
#   applied    sum of the item's top-level CostValues, each through
#              calculate_applied_value, evaluated on the assigned rate if any
#   unit basis the last CostValue's UnitBasis quantity (1 if it has none)
#   unit price applied / unit basis: the price of one unit of quantity
#   quantity   sum of the CostQuantities, None when there are none
#   total      unit price x quantity, no quantity counting as 1
# tests/bonsai_oracle.py holds the reference copy these are tested against.
# ---------------------------------------------------------------------------

def cost_value_amount(item, cost_value):
    """One top-level CostValue of an item, evaluated the way Bonsai does."""
    import ifcopenshell.util.cost
    root = get_rate_controller(item) or item
    try:
        return float(ifcopenshell.util.cost.calculate_applied_value(root, cost_value))
    except Exception:
        # calculate_applied_value asserts on AppliedValue kinds it doesn't know.
        v = cost_value.AppliedValue
        try:
            return float(getattr(v, "wrappedValue", v) or 0.0)
        except (TypeError, ValueError):
            return 0.0


def get_item_unit_basis(item):
    """The quantity the item's price refers to (Bonsai: the last CostValue's UnitBasis)."""
    cvs = item.CostValues or []
    if not cvs or not cvs[-1].UnitBasis:
        return 1.0
    vc = cvs[-1].UnitBasis.ValueComponent
    try:
        ub = float(getattr(vc, "wrappedValue", vc))
    except (TypeError, ValueError):
        return 1.0
    return ub or 1.0


def get_item_unit_price(item, default=0.0):
    """Price of one unit of quantity, or `default` when the item has no CostValues."""
    cvs = item.CostValues or []
    if not cvs:
        return default
    return sum(cost_value_amount(item, cv) for cv in cvs) / get_item_unit_basis(item)


def get_item_quantity(item):
    """Sum of the item's measured quantities, or None when it has none.

    None and 0 differ: no quantity means the price counts once, a measured
    quantity of 0 means the item costs nothing."""
    import ifcopenshell.util.cost
    try:
        return ifcopenshell.util.cost.get_total_quantity(item)
    except Exception:
        total = 0.0
        for q in (item.CostQuantities or []):
            try:
                total += float(q[3] or 0.0)
            except (TypeError, ValueError, IndexError):
                pass
        return total if item.CostQuantities else None


def get_item_total(item):
    """Unit price x quantity, an item with no quantity counting once."""
    qty = get_item_quantity(item)
    return get_item_unit_price(item) * (1.0 if qty is None else qty)


# IfcCostValue.Category of a price-list incidence → its field in a parsed rate
# (XmlRateItem) and in the XPWE exporter's model.
INCIDENCE_FIELDS = {
    "Labor": "labor",
    "Equipment": "equipment",
    "Material": "materials",
    "Safety": "safety",
}


def read_epu_cost_values(item):
    """The inverse of write_epu_cost_values: (unit price, incidences, unit entity).

    incidences maps each INCIDENCE_FIELDS field to the amount of its category's
    top-level CostValues. Amounts are per one unit of measure, and chapter SUM
    aggregators (Category '*') are skipped. The unit is the first UnitBasis
    found, or None."""
    unit_basis = get_item_unit_basis(item)
    price = 0.0
    incidences = {f: 0.0 for f in INCIDENCE_FIELDS.values()}
    unit = None
    for cv in (item.CostValues or []):
        if cv.Category == "*":
            continue
        amount = cost_value_amount(item, cv) / unit_basis
        price += amount
        field = INCIDENCE_FIELDS.get(cv.Category)
        if field:
            incidences[field] += amount
        if unit is None and cv.UnitBasis is not None:
            unit = cv.UnitBasis.UnitComponent
    return price, incidences, unit


def get_item_quantity_unit(item):
    """The unit of the item's quantities (the project unit for their type when the
    quantity names none, like Bonsai), or None."""
    quantities = item.CostQuantities or []
    if not quantities:
        return None
    import ifcopenshell.util.unit
    try:
        return ifcopenshell.util.unit.get_property_unit(quantities[0], item.file)
    except Exception:
        return None


# A rate-analysis component CostValue points back at the price-list IfcCostItem it
# was taken from. IfcCostValue is not a rooted entity, so it cannot take part in an
# IfcRelAssignsToControl the way two IfcCostItems do: the link is a text reference
# carrying both the human-readable Identification and the STEP id.
_COST_VALUE_REF_RE = re.compile(r"ref:\[([^\]]*)\]\(#ifc:(\d+)\)")
_COST_VALUE_ID_RE = re.compile(r"#ifc:(\d+)")


def build_cost_value_ref(source_ifc_id, source_identification):
    """The Description text linking a CostValue to the price-list item it came from."""
    ident = source_identification or f"#{source_ifc_id}"
    return f"ref:[{ident}](#ifc:{source_ifc_id})"


def parse_cost_value_ref(cv):
    """(identification, step_id) of the price-list item a CostValue refers to.

    Reads the reference from Description (current format) or Condition (legacy,
    before it moved to Description). Returns ("", None) when there is no
    reference, and ("", id) for bare `#ifc:<id>` references without an
    identification.
    """
    for field in ("Description", "Condition"):
        value = getattr(cv, field, None) or ""
        match = _COST_VALUE_REF_RE.search(value)
        if match:
            return match.group(1), int(match.group(2))
        match = _COST_VALUE_ID_RE.search(value)
        if match:
            return "", int(match.group(1))
    return "", None


def get_rate_dependents(rate_item):
    """Cost items controlled by this rate item (via IfcRelAssignsToControl)."""
    import ifcopenshell.util.cost
    return ifcopenshell.util.cost.get_cost_assignments_by_type(rate_item, "IfcCostItem")


def _same_cost_values(a, b):
    """True if two cost items reference the exact same IfcCostValue entities."""
    return [cv.id() for cv in (a.CostValues or [])] == [cv.id() for cv in (b.CostValues or [])]


def rate_dependent_diffs(rate_item):
    """Attributes out of sync between the rate and at least one dependent.

    Returns a subset of {"name", "description", "value"}.
    """
    diffs = set()
    for dep in get_rate_dependents(rate_item):
        if (dep.Name or "") != (rate_item.Name or ""):
            diffs.add("name")
        if (dep.Description or "") != (rate_item.Description or ""):
            diffs.add("description")
        if not _same_cost_values(dep, rate_item):
            diffs.add("value")
    return diffs


def is_item_in_sync(item):
    """For a CME item linked to a rate: True if name/description/value all match.

    Returns None when the item has no rate controller (not applicable).
    """
    rate = get_rate_controller(item)
    if rate is None:
        return None
    return (
        (item.Name or "") == (rate.Name or "")
        and (item.Description or "") == (rate.Description or "")
        and _same_cost_values(item, rate)
    )


def group_dependents_by_schedule(rate_item):
    """Return [(schedule, [dependents])], grouping a rate's dependents by schedule.

    ``schedule`` is the IfcCostSchedule entity (None when unresolvable); order is
    stable by first appearance.
    """
    groups = {}
    order = []
    for dep in get_rate_dependents(rate_item):
        sch = get_cost_item_schedule(dep)
        key = sch.id() if sch is not None else 0
        if key not in groups:
            groups[key] = (sch, [])
            order.append(key)
        groups[key][1].append(dep)
    return [groups[k] for k in order]


def resync_rate_values(tool, rate_item):
    """Re-share the rate's current CostValues onto every dependent (silent).

    Uses Bonsai's native cost.assign_cost_value so dependents point at the same
    IfcCostValue entities again. Returns the number of dependents.
    """
    deps = get_rate_dependents(rate_item)
    for dep in deps:
        _share_rate_values(tool, dep, rate_item)
    return len(deps)


def _share_rate_values(tool, item, rate):
    """Point item at the rate's CostValues (cost.assign_cost_value), if not already.

    The item's old values are removed deep first: assign_cost_value drops them
    with the shallow cost.remove_cost_value, so the last item to let go of a
    replaced rate analysis would leave its components orphaned in the file."""
    if _same_cost_values(item, rate):
        return
    for cv in list(item.CostValues or []):
        remove_cost_value_deep(tool, item, cv)
    tool.Ifc.run("cost.assign_cost_value", cost_item=item, cost_rate=rate)


def propagate_rate_to_dependents(tool, rate_item, with_identification=False):
    """Propagate the rate to its dependents: re-share values + copy Name and
    Description (and Identification when requested). Returns the dependent count.
    """
    deps = get_rate_dependents(rate_item)
    for dep in deps:
        _share_rate_values(tool, dep, rate_item)
        attrs = {"Name": rate_item.Name, "Description": rate_item.Description}
        if with_identification:
            attrs["Identification"] = rate_item.Identification
        tool.Ifc.run("cost.edit_cost_item", cost_item=dep, attributes=attrs)
    return len(deps)


def align_item_to_rate(tool, item, with_identification=False):
    """Pull a single CME item back in line with its controlling rate: re-share
    values + copy Name/Description (and Identification when requested). Returns
    False when the item has no rate controller.
    """
    rate = get_rate_controller(item)
    if rate is None:
        return False
    _share_rate_values(tool, item, rate)
    attrs = {"Name": rate.Name, "Description": rate.Description}
    if with_identification:
        attrs["Identification"] = rate.Identification
    tool.Ifc.run("cost.edit_cost_item", cost_item=item, attributes=attrs)
    return True


# Units are shared, project-level entities: a deep copy must reference the
# same unit entity, never duplicate it. Duplicates bloat the file with
# near-identical units ("a corpo" twice, HOUR twice…) and, worse, produce
# unit entities the unit picker doesn't offer until it rescans.
_SHARED_UNIT_CLASSES = ("IfcNamedUnit", "IfcDerivedUnit", "IfcMonetaryUnit")


def copy_cost_values(tool, source, target):
    """Append to target independent deep copies of source's CostValues.

    Lossless: every attribute (Name, Description, Category, Condition, dates,
    ArithmeticOperator, the AppliedValue's own measure type, UnitBasis) and the
    whole Components tree are kept, and units stay shared. Not via
    cost.edit_cost_value, which rewrites every AppliedValue as an
    IfcMonetaryMeasure (a percentage markup would become an amount)."""
    copies = _deep_copy_cost_values(tool.Ifc.get(), source.CostValues)
    if copies:
        target.CostValues = list(target.CostValues or []) + copies


def detach_shared_cost_values(tool, item):
    """Replace item's CostValues with independent deep copies, so it no
    longer shares IfcCostValue entities with any rate controller."""
    copies = _deep_copy_cost_values(tool.Ifc.get(), item.CostValues)
    item.CostValues = copies or None


def _deep_copy_cost_values(file, cost_values):
    import ifcopenshell.util.element as element_util
    return [
        element_util.copy_deep(file, cv, exclude=_SHARED_UNIT_CLASSES)
        for cv in (cost_values or [])
    ]


def unlink_from_rate(tool, item, copy_info=False):
    """Detach item from its rate controller. If copy_info, first copies the
    controller's Name/Description onto item (like align_item_to_rate).
    Returns False if item has no controller.
    """
    ctrl = get_rate_controller(item)
    if ctrl is None:
        return False
    attrs = {}
    if copy_info:
        attrs.update({"Name": ctrl.Name, "Description": ctrl.Description})
    # ObjectType is what marks a rate analysis; without it the detached copy
    # keeps the analysis' nested cost values but is read back as a flat price.
    if is_rate_analysis(ctrl) and item.ObjectType != RATE_ANALYSIS_MARKER:
        attrs["ObjectType"] = RATE_ANALYSIS_MARKER
    if attrs:
        tool.Ifc.run("cost.edit_cost_item", cost_item=item, attributes=attrs)
    detach_shared_cost_values(tool, item)
    tool.Ifc.run("control.unassign_control", relating_control=ctrl, related_objects=[item])
    return True


def duplicate_and_relink_rate(tool, item):
    """Deep-copy item's rate controller (as a sibling in its SOR schedule)
    and relink item to the copy. Returns the new rate item, or None if item
    has no controller.
    """
    import ifcopenshell.util.element
    from bonsai.core import cost as cost_core
    ctrl = get_rate_controller(item)
    if ctrl is None:
        return None
    file = tool.Ifc.get()
    new_ctrl = tool.Ifc.run("cost.copy_cost_item", cost_item=ctrl)
    if isinstance(new_ctrl, list):  # returned when the copied item had children
        new_ctrl = new_ctrl[0]

    # copy_cost_item copies every relation pointing at the rate, including the
    # rate's control over its CME items: those stay with the original only.
    for rel in list(new_ctrl.Controls or []):
        tool.Ifc.run("control.unassign_control", relating_control=new_ctrl,
                     related_objects=list(rel.RelatedObjects))

    # It also deep-copies the values *with* their units (copy_deep without
    # exclude): drop that copy, duplicated units included, and copy them again
    # sharing the units.
    duplicated = list(new_ctrl.CostValues or [])
    new_ctrl.CostValues = None
    for cv in duplicated:
        ifcopenshell.util.element.remove_deep2(file, cv)
    copy_cost_values(tool, ctrl, new_ctrl)

    ident = new_ctrl.Identification
    tool.Ifc.run("cost.edit_cost_item", cost_item=new_ctrl,
                  attributes={"Identification": f"{ident}-copy" if ident else ident})
    cost_core.assign_cost_value(tool.Ifc, tool.Cost, cost_item=item, cost_rate=new_ctrl)
    return new_ctrl


# ---------------------------------------------------------------------------
# Cost value writers
# ---------------------------------------------------------------------------

def write_parsed_rate(file, tool, cost_item, rate):
    """Write a parsed price-list rate (an XmlRateItem dict: value, unit and the
    INCIDENCE_FIELDS amounts) as the item's cost values. The single writer for
    the rate list importer, "Update from rate list" and Bulk Update."""
    write_epu_cost_values(
        file, tool, cost_item,
        total_value=float(rate["value"]),
        unit=rate.get("unit", ""),
        incidences=[(category, float(rate.get(field, 0.0) or 0.0))
                    for category, field in INCIDENCE_FIELDS.items()],
    )


def write_epu_cost_values(file, tool, cost_item, total_value, unit, incidences):
    """Write a prezzario/EPU item's cost as flat, categorised top-level CostValues.

    One IfcCostValue per non-zero incidence category (plus an uncategorised
    remainder when the breakdown doesn't cover the whole value), each created
    via the Bonsai API for undo safety, with AppliedValue = the category total
    and UnitBasis = (1.0, unit).

    The categories are kept at the top level — not nested under a summary —
    because the ifc5d exporter only reads top-level CostValue categories.
    Nesting would hide the per-category totals (e.g. Labor) that the cost
    documents need; here we only need the category total, not a cost tree.

    incidences: list of (category_str, amount_float), e.g.
        [("Labor", 30.0), ("Equipment", 0.0), ("Material", 60.0), ("Safety", 10.0)]
    """
    if total_value == 0.0:
        # Keep any dependents aligned with the (now empty) rate too.
        resync_rate_values(tool, cost_item)
        return

    active = [(cat, amt) for cat, amt in incidences if amt != 0.0]
    remaining = round(total_value - sum(amt for _, amt in active), 2)

    rows = []
    # Uncategorised remainder, or the whole value when no breakdown is known.
    if remaining != 0.0 or not active:
        rows.append((None, remaining if active else total_value))
    rows.extend(active)

    for category, amount in rows:
        cv = tool.Ifc.run("cost.add_cost_value", parent=cost_item)
        attributes = {"AppliedValue": round(amount, 2)}
        if category:
            attributes["Category"] = category
        tool.Ifc.run("cost.edit_cost_value", cost_value=cv, attributes=attributes)
        set_unit_basis(file, cv, 1.0, unit)

    # Re-share the freshly written values onto any control-linked dependents
    # (the rewrite above replaced the entities, breaking the previous share).
    resync_rate_values(tool, cost_item)


# ---------------------------------------------------------------------------
# Rate list → cost item creation
# ---------------------------------------------------------------------------

def get_parent_desc(selected_rate):
    import bpy
    rate_attrib = json.loads(selected_rate.attributes)
    parent_indices = [p for p in rate_attrib.get("parents", "").split(",") if p.strip()]
    if not parent_indices:
        return ""
    parent_idx = int(parent_indices[-1])
    items = bpy.context.scene.xml_rate_list
    if parent_idx < len(items):
        return json.loads(items[parent_idx].attributes).get("desc", "")
    return ""


def create_cost_item(file, selected_rate, create_new_item=True, combine_desc=False):
    import bpy
    from bonsai import tool
    import ifcopenshell.util.cost

    active_ui_cost_item = bpy.context.scene.BIMCostProperties.active_cost_item
    active_ifc_cost_item = file.by_id(active_ui_cost_item.ifc_definition_id)

    if create_new_item:
        if active_ifc_cost_item in ifcopenshell.util.cost.get_root_cost_items(
            file.by_id(bpy.context.scene.BIMCostProperties.active_cost_schedule_id)
        ):
            cost_item = tool.Ifc.run("cost.add_cost_item", cost_item=active_ifc_cost_item)
        elif active_ui_cost_item.has_children:
            cost_item = tool.Ifc.run("cost.add_cost_item", cost_item=active_ifc_cost_item)
        else:
            cost_item = tool.Ifc.run("cost.add_cost_item", cost_item=active_ifc_cost_item.Nests[0].RelatingObject)
    else:
        cost_item = active_ifc_cost_item
        remove_all_cost_values(tool, cost_item)

    rate_attrib = json.loads(selected_rate.attributes)
    if combine_desc:
        parent_desc = get_parent_desc(selected_rate)
        desc = (parent_desc + "\n" + rate_attrib["desc"]).strip() if parent_desc else rate_attrib["desc"]
    else:
        desc = rate_attrib["desc"]

    tool.Ifc.run("cost.edit_cost_item", cost_item=cost_item, attributes={
        "Identification": rate_attrib["id"],
        "Name": rate_attrib["name"],
        "Description": desc,
    })

    write_parsed_rate(file, tool, cost_item, rate_attrib)

    _refresh_ui(tool)


# ---------------------------------------------------------------------------
# XPWE → IFC schedule builders
# ---------------------------------------------------------------------------

def build_schedule_from_xpwe(parser, schedule_name, report=None, flatten=True):
    """Create a new IfcCostSchedule (EPU/SoR) from parser.xml_rate_list.

    Returns (True, ep_ifc_map) on success, (False, {}) on failure.
    ep_ifc_map maps {xml_ep_id: IfcCostItem} for the CME linker.
    """
    try:
        from bonsai import tool
    except ImportError as e:
        if report:
            report({'ERROR'}, f"Bonsai not available: {e}")
        return False, {}

    file = tool.Ifc.get()
    if file is None:
        if report:
            report({'ERROR'}, "No IFC file loaded")
        return False, {}

    try:
        schedule = tool.Ifc.run(
            "cost.add_cost_schedule",
            name=schedule_name,
            predefined_type="SCHEDULEOFRATES",
        )

        index_to_ifc = {}

        if flatten:
            epu_root = tool.Ifc.run("cost.add_cost_item", cost_schedule=schedule)
            tool.Ifc.run("cost.edit_cost_item", cost_item=epu_root, attributes={
                "Identification": None,
                "Name": "EPU",
                "Description": None,
            })

        for rate in parser.xml_rate_list:
            parent_indices = [int(p) for p in rate["parents"].split(",") if p.strip()]

            if flatten:
                if rate["is_parent"]:
                    index_to_ifc[rate["index"]] = epu_root
                    continue
                cost_item = tool.Ifc.run("cost.add_cost_item", cost_item=epu_root)
            elif not parent_indices:
                cost_item = tool.Ifc.run("cost.add_cost_item", cost_schedule=schedule)
            else:
                cost_item = tool.Ifc.run("cost.add_cost_item",
                                         cost_item=index_to_ifc[parent_indices[-1]])

            tool.Ifc.run("cost.edit_cost_item", cost_item=cost_item, attributes={
                "Identification": _ifc_str(rate["id"]),
                "Name": _ifc_str(rate["name"]),
                "Description": _ifc_str(rate["desc"]),
            })

            if not rate["is_parent"]:
                write_parsed_rate(file, tool, cost_item, rate)

            index_to_ifc[rate["index"]] = cost_item

        ep_ifc_map = {
            xml_id: index_to_ifc[ep["index"]]
            for xml_id, ep in parser._ep_by_xml_id.items()
            if ep["index"] in index_to_ifc
        }

        _refresh_ui(tool)

    except Exception as e:
        if report:
            import traceback
            report({'ERROR'}, f"EPU import failed: {e}\n{traceback.format_exc()}")
        return False, {}

    return True, ep_ifc_map


def build_cme_schedule(parser, schedule_name, ep_ifc_map, report=None, import_measurement_rows=False):
    """Create an IfcCostSchedule (CME/BoQ) from parser.xml_computo_list.

    ep_ifc_map: {xml_ep_id: IfcCostItem} from build_schedule_from_xpwe.
    Each leaf item's rate is linked via assign_cost_value so SoR price
    changes propagate automatically to the BoQ.
    """
    try:
        from bonsai import tool
        from bonsai.core import cost as cost_core
    except ImportError as e:
        if report:
            report({'ERROR'}, f"Bonsai not available: {e}")
        return False

    file = tool.Ifc.get()
    if file is None:
        if report:
            report({'ERROR'}, "No IFC file loaded")
        return False

    try:
        schedule = tool.Ifc.run(
            "cost.add_cost_schedule",
            name=schedule_name,
            predefined_type="PRICEDBILLOFQUANTITIES",
        )

        index_to_ifc = {}

        for rate in parser.xml_computo_list:
            parent_indices = [int(p) for p in rate["parents"].split(",") if p.strip()]

            if not parent_indices:
                cost_item = tool.Ifc.run("cost.add_cost_item", cost_schedule=schedule)
            else:
                cost_item = tool.Ifc.run("cost.add_cost_item",
                                         cost_item=index_to_ifc[parent_indices[-1]])

            tool.Ifc.run("cost.edit_cost_item", cost_item=cost_item, attributes={
                "Identification": _ifc_str(rate["id"]),
                "Name": _ifc_str(rate["name"]),
                "Description": _ifc_str(rate["desc"]),
            })

            if rate["is_parent"]:
                # SUM: Bonsai's add_cost_value with cost_type="SUM" sets up
                # the aggregation so chapter subtotals are visible in the UI.
                # The core function, not Bonsai's operator: an operator call
                # here would be a separate undo step inside the import.
                cost_core.add_cost_value(tool.Ifc, tool.Cost, parent=cost_item, cost_type="SUM")
            else:
                ep_xml_id = rate.get("ep_xml_id", "")
                cost_rate = ep_ifc_map.get(ep_xml_id)
                quantity = float(rate.get("quantity", 0.0))

                if cost_rate is not None:
                    cost_core.assign_cost_value(
                        tool.Ifc, tool.Cost,
                        cost_item=cost_item,
                        cost_rate=cost_rate,
                    )
                elif float(rate["value"]) != 0.0:
                    cv = tool.Ifc.run("cost.add_cost_value", parent=cost_item)
                    # Store the source value verbatim, as Bonsai does — no
                    # rounding on write. The parser has already trimmed float
                    # noise to 6 places; rounding is a presentation concern,
                    # applied in the exporters (see typst/common.typ).
                    tool.Ifc.run("cost.edit_cost_value", cost_value=cv,
                                 attributes={"AppliedValue": float(rate["value"])})

                unit = rate.get("unit", "")
                ifc_class, value_attr = ifc_quantity_type(unit)
                # Stamp the resolved unit entity on each quantity so it stays
                # self-describing regardless of the project's own units (mirrors
                # CostValue.UnitBasis, see set_unit_basis_entity above).
                unit_entity = get_or_create_quantity_unit(file, unit) if unit.strip() else None
                rg_items = rate.get("rg_items") or []
                if import_measurement_rows and rg_items:
                    new_qtys = []
                    for rg in rg_items:
                        # Keep note/heading rows (qty 0 with text); skip only the
                        # truly empty placeholder rows (no text, no value).
                        if rg["qty"] == 0.0 and not rg["desc"]:
                            continue
                        kw = {
                            "Name": rg["desc"] or "Qty",
                            value_attr: rg["qty"],
                        }
                        if unit_entity is not None:
                            kw["Unit"] = unit_entity
                        if rg.get("formula"):
                            kw["Formula"] = rg["formula"]
                        new_qtys.append(file.create_entity(ifc_class, **kw))
                    if new_qtys:
                        cost_item.CostQuantities = list(cost_item.CostQuantities or []) + new_qtys
                    elif quantity != 0.0:
                        # All rows were empty placeholders → keep the VCItem total.
                        kw = {
                            "Name": rate.get("qty_name") or "Qty",
                            value_attr: quantity,
                        }
                        if unit_entity is not None:
                            kw["Unit"] = unit_entity
                        qty = file.create_entity(ifc_class, **kw)
                        cost_item.CostQuantities = list(cost_item.CostQuantities or []) + [qty]
                elif quantity != 0.0:
                    kw = {
                        "Name": rate.get("qty_name") or "Qty",
                        value_attr: quantity,
                    }
                    if unit_entity is not None:
                        kw["Unit"] = unit_entity
                    qty = file.create_entity(ifc_class, **kw)
                    cost_item.CostQuantities = list(cost_item.CostQuantities or []) + [qty]

            index_to_ifc[rate["index"]] = cost_item

        _refresh_ui(tool)

    except Exception as e:
        if report:
            import traceback
            report({'ERROR'}, f"CME import failed: {e}\n{traceback.format_exc()}")
        return False

    return True
