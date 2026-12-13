"""XPWE (PriMus) export → parse → import, and imports of real price lists.

Synthetic round trip: a project built with the add-on's own writers is
exported with export_cost_schedule_to_xpwe, read back with ParserXpwe, and
re-imported with build_schedule_from_xpwe / build_cme_schedule into a fresh
file. Prices, incidences, quantities, measurement rows and Bonsai's totals
must survive.

Real price lists (DEI XPWE, Regione Veneto XML) are imported the way the
Rate List Importer does and compared with the parsed figures; skipped when
the files are not on this machine.
"""

import os
import sys

import pytest

import ifcopenshell.util.cost as cost_util

import bonsai_oracle
import cost_invariants as inv
import ifc_factory as fx

from bonsai_5d_plus.core.exporters import export_cost_schedule_to_xpwe
from bonsai_5d_plus.core.parsers import ParserXpwe
from bonsai_5d_plus.tool import cost as tc


# ---------------------------------------------------------------------------
# Source project
# ---------------------------------------------------------------------------

def _source_project(tool):
    """EPU with three rates (flat, remainder, rate analysis) and a CME with two
    levels of chapters, linked items with measurement rows and one item priced
    on its own (no rate)."""
    f = tool.Ifc.get()
    epu = fx.add_schedule(tool, "EPU", "SCHEDULEOFRATES")
    cme = fx.add_schedule(tool, "CME", "PRICEDBILLOFQUANTITIES")
    epu_chapter = fx.add_item(tool, epu, "A", "Finishes")
    fx.add_sum_value(tool, epu_chapter)

    screed = fx.add_item(tool, epu_chapter, "A.01", "Screed", "Cement screed, 5 cm")
    fx.write_epu(tool, screed, 100.0, "mq", [("Labor", 30.0), ("Equipment", 0.0),
                                              ("Material", 60.0), ("Safety", 10.0)])
    demolition = fx.add_item(tool, epu_chapter, "A.02", "Demolition", "Slab demolition")
    fx.write_epu(tool, demolition, 80.0, "mc", [("Labor", 50.0), ("Equipment", 0.0),
                                                 ("Material", 0.0), ("Safety", 0.0)])
    components = fx._labor_and_material(tool, epu_chapter)
    tiles = fx.add_item(tool, epu_chapter, "NP.01", "Tiled floor", "New price")
    fx.write_rate_analysis(tool, tiles, components, safety_pct=3.0, rounding=-0.07,
                           unit_entity=fx.unit(f, "mq"))

    chapter = fx.add_item(tool, cme, "1", "Ground floor")
    fx.add_sum_value(tool, chapter)
    sub = fx.add_item(tool, chapter, "1.1", "Kitchen")
    fx.add_sum_value(tool, sub)

    def linked(parent, rate, unit_str, rows):
        item = fx.add_item(tool, parent, rate.Identification, rate.Name, rate.Description)
        fx.link_to_rate(tool, item, rate)
        fx.add_quantities(f, item, fx.unit(f, unit_str), rows)
        return item

    # Formulas as the measurement book writes them: empty fields are 0.
    linked(sub, screed, "mq", [("Floor", 7.0, "2 × 3.5 × 0 × 0"),
                               ("Niche", 1.2, "0 × 1.2 × 0 × 0")])
    linked(sub, tiles, "mq", [("Floor", 8.0, "0 × 4 × 2 × 0")])
    linked(chapter, demolition, "mc", [("Old slab", 3.0, "0 × 5 × 3 × 0.2")])

    own = fx.add_item(tool, chapter, "X.9", "Site setup")
    fx.write_fixed(tool, own, [{"unit_price": 1500.0}], unit_entity=fx.unit(f, "a corpo"))
    fx.add_quantities(f, own, fx.unit(f, "a corpo"), [("Lump sum", 1.0)])
    return epu, cme


def _leaves(schedule):
    """{Identification: leaf IfcCostItem} of a schedule."""
    out = {}

    def walk(item):
        children = tc.get_cost_item_children(item)
        if not children:
            out[item.Identification] = item
        for child in children:
            walk(child)
    for root in cost_util.get_root_cost_items(schedule):
        walk(root)
    return out


@pytest.fixture
def exported(ifc, fake_tool):
    _epu, cme = _source_project(fake_tool)
    xml = export_cost_schedule_to_xpwe(ifc, cme, filename="test.xpwe")
    parser = ParserXpwe()
    parser.parse_items(xml)
    parser.parse_computo(xml)
    return cme, parser


# ---------------------------------------------------------------------------
# Export → parse
# ---------------------------------------------------------------------------

def test_exported_prices_match_bonsai(exported):
    cme, parser = exported
    prices = {r["id"]: r["value"] for r in parser.xml_rate_list if not r["is_parent"]}
    expected = {code: bonsai_oracle.item_view(item)["unit_price"]
                for code, item in _leaves(cme).items()}
    assert prices.keys() >= expected.keys()
    for code, price in expected.items():
        assert prices[code] == pytest.approx(price, abs=0.005), code


def test_exported_incidences_match_the_categories(exported):
    _cme, parser = exported
    rates = {r["id"]: r for r in parser.xml_rate_list if not r["is_parent"]}
    assert (rates["A.01"]["labor"], rates["A.01"]["materials"], rates["A.01"]["safety"]) == \
        pytest.approx((30.0, 60.0, 10.0), abs=0.01)
    assert rates["A.02"]["labor"] == pytest.approx(50.0, abs=0.01)


def test_exported_quantities_and_rows(exported):
    cme, parser = exported
    items = [e for e in parser.xml_computo_list if not e["is_parent"]]
    by_code = {e["id"]: e for e in items}
    for code, item in _leaves(cme).items():
        entry = by_code[code]
        assert entry["quantity"] == pytest.approx(cost_util.get_total_quantity(item)), code
        assert [r["qty"] for r in entry["rg_items"]] == pytest.approx(
            [q[3] for q in item.CostQuantities]), code


def test_exported_chapters(exported):
    _cme, parser = exported
    parents = [e["name"] for e in parser.xml_computo_list if e["is_parent"]]
    assert parents == ["Ground floor", "Kitchen"]


# ---------------------------------------------------------------------------
# Export → parse → import into a fresh file
# ---------------------------------------------------------------------------

@pytest.fixture
def reimported(exported, monkeypatch):
    cme, parser = exported
    target = fx.new_project()
    tool2 = fx.FakeTool(target)
    monkeypatch.setattr(sys.modules["bonsai"], "tool", tool2)
    monkeypatch.setitem(sys.modules, "bonsai.tool", tool2)
    monkeypatch.setattr(sys.modules["bpy"].ops, "bim", fx.bim_ops(tool2), raising=False)

    reports = []
    report = lambda level, message: reports.append(message)  # noqa: E731
    ok, ep_map = tc.build_schedule_from_xpwe(parser, "EPU 2", report, flatten=False)
    assert ok, reports
    assert tc.build_cme_schedule(parser, "CME 2", ep_map, report, import_measurement_rows=True), reports
    cme2 = [s for s in target.by_type("IfcCostSchedule") if s.Name == "CME 2"][0]
    return cme, cme2, target


def test_reimport_keeps_every_total(reimported):
    cme, cme2, _target = reimported
    before = {code: bonsai_oracle.item_view(i)["total"] for code, i in _leaves(cme).items()}
    after = {code: bonsai_oracle.item_view(i)["total"] for code, i in _leaves(cme2).items()}
    assert after == pytest.approx(before, abs=0.01)
    assert bonsai_oracle.schedule_total(cme2) == pytest.approx(bonsai_oracle.schedule_total(cme), abs=0.01)


def test_reimport_keeps_measurement_rows(reimported):
    cme, cme2, _target = reimported
    after = _leaves(cme2)
    for code, item in _leaves(cme).items():
        rows = [(q.Name, round(q[3], 6), q.Formula) for q in item.CostQuantities]
        rows2 = [(q.Name, round(q[3], 6), q.Formula) for q in after[code].CostQuantities]
        assert [r[:2] for r in rows2] == [r[:2] for r in rows], code
        # A row without a formula comes back as "<qty> × 0 × 0 × 0" (XPWE always
        # has the four columns); one with a formula must come back unchanged.
        assert [r2[2] for r, r2 in zip(rows, rows2) if r[2]] == [r[2] for r in rows if r[2]], code


def test_empty_xpwe_columns_are_read_as_zero():
    """Issue #8: an RGItem with only PartiUguali = 1 is 1 × 0 × 0 × 0, so the
    measurement book shows 1 in NR and leaves the other fields empty."""
    import xml.etree.ElementTree as ET

    vc = ET.fromstring(
        "<VCItem><PweVCMisure>"
        "<RGItem><Descrizione>One</Descrizione><PartiUguali>1</PartiUguali></RGItem>"
        "<RGItem><Descrizione>Floor</Descrizione><Lunghezza>4</Lunghezza><Larghezza>2,5</Larghezza></RGItem>"
        "<RGItem><Descrizione>Note</Descrizione></RGItem>"
        "</PweVCMisure></VCItem>")
    rows = ParserXpwe()._parse_rg_items(vc)
    assert [(r["qty"], r["formula"]) for r in rows] == [
        (1.0, "1 × 0 × 0 × 0"), (10.0, "0 × 4 × 2,5 × 0"), (0.0, "")]


def test_reimport_links_items_to_rates(reimported):
    _cme, cme2, _target = reimported
    for code, item in _leaves(cme2).items():
        rate = tc.get_rate_controller(item)
        assert rate is not None and rate.Identification == code, code


def test_reimported_file_is_clean(reimported):
    _cme, _cme2, target = reimported
    issues = inv.check(target)
    assert inv.errors(issues) == [], inv.format_report(issues)


def test_import_does_not_call_bonsai_operators():
    """An operator call inside the import would break Bonsai's undo grouping."""
    import inspect

    assert "bpy.ops.bim" not in inspect.getsource(tc.build_cme_schedule)


# ---------------------------------------------------------------------------
# Real price lists
# ---------------------------------------------------------------------------

_PREZZARI = r"C:\120grammi Dropbox\120grammi_risorse\01-Prezzari"
DEI = os.path.join(_PREZZARI, r"DEI_2022\PrezzarioRecuperoRistMan_I sem2022"
                              r"\DEI 22 I  - Recupero Ristrutturazione Manutenzione.xpwe")
VENETO = os.path.join(_PREZZARI, r"Regione Veneto\REG-VENETO-EP-2025.xml")
SAMPLE = 400   # rates imported per list: enough variety, still fast


def _parse(path):
    if not os.path.exists(path):
        pytest.skip(f"not on this machine: {path}")
    from bonsai_5d_plus.core.parsers import PriceListParser
    from bonsai_5d_plus.core.parsers.veneto import ParserXmlVeneto

    parser = ParserXpwe() if path.lower().endswith(".xpwe") else ParserXmlVeneto()
    parser.parse_items(PriceListParser.get_xml_content(path))
    assert parser.xml_rate_list, "nothing parsed"
    return parser


def _sample(rates):
    """Spread the sample over the whole list, not just its first chapter."""
    leaves = [r for r in rates if not r["is_parent"] and float(r["value"])]
    step = max(1, len(leaves) // SAMPLE)
    return leaves[::step][:SAMPLE]


@pytest.mark.real_files
@pytest.mark.parametrize("path", [DEI, VENETO], ids=["DEI-2022", "Veneto-2025"])
def test_real_price_list_import_matches_the_list(path, ifc, fake_tool):
    """The Rate List Importer path (create_cost_item → write_epu_cost_values):
    Bonsai's price equals the list price, and the categories its incidences."""
    parser = _parse(path)
    schedule = fx.add_schedule(fake_tool, "EPU", "SCHEDULEOFRATES")
    mismatches = []
    for rate in _sample(parser.xml_rate_list):
        item = fx.add_item(fake_tool, schedule, rate["id"] or None, rate["name"] or None)
        fx.write_epu(fake_tool, item, float(rate["value"]), rate.get("unit", ""), [
            ("Labor", float(rate["labor"])), ("Equipment", float(rate["equipment"])),
            ("Material", float(rate["materials"])), ("Safety", float(rate["safety"]))])
        view = bonsai_oracle.item_view(item)
        if abs(view["unit_price"] - float(rate["value"])) > 0.011:
            mismatches.append(f"{rate['id']}: Bonsai {view['unit_price']:.4f} "
                              f"vs list {float(rate['value']):.4f}")
        labor = sum(cost_util.get_primitive_applied_value(cv.AppliedValue)
                    for cv in item.CostValues if cv.Category == "Labor")
        if abs(labor - float(rate["labor"])) > 0.011:
            mismatches.append(f"{rate['id']}: labor {labor:.4f} vs {float(rate['labor']):.4f}")
    assert mismatches == []
    assert inv.errors(inv.check(ifc)) == [], inv.format_report(inv.errors(inv.check(ifc)))


@pytest.mark.real_files
def test_real_xpwe_schedule_import(ifc, fake_tool):
    """The XPWE Import operator's path (build_schedule_from_xpwe, chapters kept)
    on a slice of the DEI list."""
    parser = _parse(DEI)
    parser.xml_rate_list = parser.xml_rate_list[:SAMPLE]   # parents precede children
    ok, ep_map = tc.build_schedule_from_xpwe(parser, "DEI", None, flatten=False)
    assert ok
    for xml_id, item in ep_map.items():
        rate = parser._ep_by_xml_id[xml_id]
        assert bonsai_oracle.item_view(item)["unit_price"] == pytest.approx(
            float(rate["value"]), abs=0.011), rate["id"]
    issues = inv.check(ifc)
    assert inv.errors(issues) == [], inv.format_report(inv.errors(issues))
