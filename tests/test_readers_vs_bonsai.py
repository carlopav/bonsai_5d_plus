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
from bonsai_5d_plus.core.parsers.ifc import ParserIfcCostSchedule
from bonsai_5d_plus.module.classification import data as classification_data
from bonsai_5d_plus.module.cost_item_editor import operator as editor
from bonsai_5d_plus.module.tender import data as tender_data
from bonsai_5d_plus.module.toolbox.boq_to_sor import data as boq_to_sor_data
from bonsai_5d_plus.tool import cost as tc


# ---------------------------------------------------------------------------
# Readers: name → function(item) → value comparable with the oracle
# ---------------------------------------------------------------------------

PRICE_READERS = {
    # The shared reader: Tender ("Enter Offered Prices" prefill, discount copy,
    # bid comparison) and Bulk Update (the "old value") call it directly.
    "tool.get_item_unit_price": lambda item: tc.get_item_unit_price(item),
    # BoQ→SoR: conflict detection and the value diff between BoQ and SoR.
    "boq_to_sor._get_applied_value": lambda item: boq_to_sor_data._get_applied_value(item),
    # XPWE export: Prezzo1 of the price-list entry.
    "xpwe._read_price": lambda item: xpwe_exporter._read_price(item)[0],
    # Cost Item Editor: a component's unit price when added from a rate, and
    # the "rate has changed" check.
    "editor._get_rate_value_and_unit": lambda item: editor._get_rate_value_and_unit(
        item.file, item.id())[0],
    # Rate List Importer: an IFC cost schedule re-read as a price list.
    "ParserIfcCostSchedule": lambda item: _parsed_rate(item)["value"],
}


def _parsed_rate(item):
    parser = ParserIfcCostSchedule()
    parser.parse_schedule(item.file, fx.schedule_of(item).id())
    return {r["ifc_id"]: r for r in parser.xml_rate_list}[item.id()]

QUANTITY_READERS = {
    "tool.get_item_quantity": lambda item: tc.get_item_quantity(item),
    "tender._get_quantity": lambda item: tender_data._get_quantity(item)[1],
    "xpwe._quantities": lambda item: sum(r["value"] for r in xpwe_exporter._quantities(item)),
}

TOTAL_READERS = {
    "tool.get_item_total": lambda item: tc.get_item_total(item),
    # Classification summary panel (totals per classification code).
    "classification._collect_totals": lambda item: _classification_total(item),
    # Tender bid comparison: base total per item.
    "tender._build_comparison": lambda item: _comparison_base_total(item),
}


def _classification_total(item):
    acc = {}
    classification_data._collect_totals(item, "", "NoSuchClassification", acc)
    return sum(acc.values())


def _comparison_base_total(item):
    rows, _grand, _tg, _names = tender_data._build_comparison(fx.schedule_of(item), [])
    by_ident = {r["identification"]: r for r in rows}
    return by_ident[item.Identification]["base_total"]


# ---------------------------------------------------------------------------
# Known bugs — (reader, scenario) → reason
# ---------------------------------------------------------------------------

# Fixed by routing every reader through tool.cost.get_item_unit_price /
# get_item_quantity / get_item_total: first-value-only readers, UnitBasis
# ignored, first quantity only, zero quantity counted once, and the tender UoM
# column showing a measurement row's Name.
KNOWN_BUGS = {}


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
        assert got in (None, 0.0, 1.0)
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
    """The tender dialog's "UoM" column shows tender._get_quantity()[0]: the unit
    Bonsai resolves for the quantities, in the add-on's own notation (mq, mc)."""
    item = fx.SCENARIOS[scenario](fake_tool)
    view = bonsai_oracle.item_view(item)
    label = tender_data._get_quantity(item)[0]
    if view["unit_symbol"] in ("-", "U"):
        return  # nothing meaningful to compare
    assert label == tc.ifc_unit_to_str(view["unit"])
    assert label
