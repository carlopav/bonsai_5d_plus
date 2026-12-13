"""Every add-on function that reads a price, quantity or total, against Bonsai.

Each reader is run on every scenario (ifc_factory.SCENARIOS: one per cost-item
layout the add-on writes or meets) and compared with what Bonsai's own cost
tree shows for the same item (bonsai_oracle.item_view).

A known mismatch is listed in KNOWN_BUGS and marked xfail(strict=True): the
suite stays green while the bug exists, and the test turns red the moment the
bug is fixed, so the entry must then be removed. Anything else that fails is a
new finding.
"""

import pytest

import bonsai_oracle
import ifc_factory as fx

from bonsai_5d_plus.core.exporters import xpwe as xpwe_exporter
from bonsai_5d_plus.module.classification import data as classification_data
from bonsai_5d_plus.module.cost_item_editor import operator as editor
from bonsai_5d_plus.module.tender import data as tender_data
from bonsai_5d_plus.module.toolbox.boq_to_sor import data as boq_to_sor_data
from bonsai_5d_plus.module.toolbox.bulk_update import data as bulk_update_data


# ---------------------------------------------------------------------------
# Readers: name → function(item) → value comparable with the oracle
# ---------------------------------------------------------------------------

PRICE_READERS = {
    # Tender: "Enter Offered Prices" prefill and the bid comparison base price.
    "tender._get_applied_value": lambda item: tender_data._get_applied_value(item),
    # BoQ→SoR: conflict detection and the value diff between BoQ and SoR.
    "boq_to_sor._get_applied_value": lambda item: boq_to_sor_data._get_applied_value(item),
    # Bulk Update: the "old value" that decides whether an item needs updating.
    "bulk_update._get_cost_item_value": lambda item: bulk_update_data._get_cost_item_value(item),
    # XPWE export: Prezzo1 of the price-list entry.
    "xpwe._read_price": lambda item: xpwe_exporter._read_price(item)[0],
    # Cost Item Editor: a component's unit price when added from a rate, and
    # the "rate has changed" check.
    "editor._get_rate_value_and_unit": lambda item: editor._get_rate_value_and_unit(
        item.file, item.id())[0],
}

QUANTITY_READERS = {
    "tender._get_quantity": lambda item: tender_data._get_quantity(item)[1],
    "xpwe._quantities": lambda item: sum(r["value"] for r in xpwe_exporter._quantities(item)),
}

TOTAL_READERS = {
    # Classification summary panel (totals per classification code).
    "classification._get_item_total": lambda item: classification_data._get_item_total(item),
    # Tender bid comparison: base total per item.
    "tender._build_comparison": lambda item: _comparison_base_total(item),
}


def _comparison_base_total(item):
    rows, _grand, _tg, _names = tender_data._build_comparison(fx.schedule_of(item), [])
    by_ident = {r["identification"]: r for r in rows}
    return by_ident[item.Identification]["base_total"]


# ---------------------------------------------------------------------------
# Known bugs — (reader, scenario) → reason
# ---------------------------------------------------------------------------

_FIRST_VALUE = ("reads only the first IfcCostValue: a price-list item with an incidence "
                "breakdown has one value per category (write_epu_cost_values)")
_UNIT_BASIS = ("ignores UnitBasis.ValueComponent: a price per 10 m is read as a price per m")
_FIRST_QUANTITY = "reads only the first CostQuantity, not the sum of the measurement rows"
_ZERO_QUANTITY = "a measured quantity of 0 is taken as 'no quantity' and counted once"
_ROW_NAME = "the UoM column shows the first measurement row's Name, not the unit"

_FIRST_VALUE_READERS = (
    "tender._get_applied_value", "boq_to_sor._get_applied_value",
    "bulk_update._get_cost_item_value", "tender._build_comparison",
)

KNOWN_BUGS = {
    **{(r, s): _FIRST_VALUE for r in _FIRST_VALUE_READERS
       for s in ("epu_flat_linked", "epu_remainder_linked")},
    **{(r, "unit_basis_10"): _UNIT_BASIS for r in (
        *PRICE_READERS, "classification._get_item_total", "tender._build_comparison")},
    ("tender._get_quantity", "multi_row_quantities"): _FIRST_QUANTITY,
    ("tender._build_comparison", "multi_row_quantities"): _FIRST_QUANTITY,
    ("classification._get_item_total", "zero_quantity"): _ZERO_QUANTITY,
    **{("tender.unit_label", s): _ROW_NAME for s in (
        "fixed_single", "epu_flat_linked", "epu_remainder_linked", "rate_analysis_linked",
        "rate_analysis_own", "multi_row_quantities", "unit_basis_10", "zero_quantity")},
}


def _cases(readers):
    for reader in readers:
        for scenario in fx.SCENARIOS:
            reason = KNOWN_BUGS.get((reader, scenario))
            marks = [pytest.mark.xfail(strict=True, reason=reason)] if reason else []
            yield pytest.param(reader, scenario, marks=marks, id=f"{reader}-{scenario}")


@pytest.mark.parametrize("reader, scenario", list(_cases(PRICE_READERS)))
def test_unit_price_matches_bonsai(reader, scenario, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    expected = bonsai_oracle.item_view(item)["unit_price"]
    assert PRICE_READERS[reader](item) == pytest.approx(expected, abs=0.005)


@pytest.mark.parametrize("reader, scenario", list(_cases(QUANTITY_READERS)))
def test_quantity_matches_bonsai(reader, scenario, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    expected = bonsai_oracle.item_view(item)["quantity"]
    got = QUANTITY_READERS[reader](item)
    if expected is None:
        # No quantities: Bonsai counts the item once.
        assert got in (0.0, 1.0)
    else:
        assert got == pytest.approx(expected)


@pytest.mark.parametrize("reader, scenario", list(_cases(TOTAL_READERS)))
def test_total_matches_bonsai(reader, scenario, fake_tool):
    item = fx.SCENARIOS[scenario](fake_tool)
    expected = bonsai_oracle.item_view(item)["total"]
    assert TOTAL_READERS[reader](item) == pytest.approx(expected, abs=0.005)


@pytest.mark.parametrize("scenario", [
    pytest.param(s, marks=[pytest.mark.xfail(strict=True, reason=KNOWN_BUGS[("tender.unit_label", s)])]
                 if ("tender.unit_label", s) in KNOWN_BUGS else [])
    for s in fx.SCENARIOS
])
def test_tender_unit_label_is_the_unit(scenario, fake_tool):
    """The tender dialog's "UoM" column shows tender._get_quantity()[0]."""
    item = fx.SCENARIOS[scenario](fake_tool)
    expected = bonsai_oracle.item_view(item)["unit_symbol"]
    label = tender_data._get_quantity(item)[0]
    if expected in ("-", "U"):
        return  # nothing meaningful to compare
    assert label == expected
