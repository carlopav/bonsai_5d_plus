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

"""IfcCostSchedule importer (re-import an existing schedule as a rate list)."""

from .base import PriceListParser
from ...tool.cost import ifc_unit_to_str, read_epu_cost_values


class ParserIfcCostSchedule(PriceListParser):
    """Parser per IfcCostSchedule — progetto corrente o file IFC esterno."""

    def parse_schedule(self, file, schedule_id):
        import ifcopenshell.util.cost as cost_util
        schedule = file.by_id(int(schedule_id))
        self.title = schedule.Name or f"Schedule {schedule_id}"
        root_items = cost_util.get_root_cost_items(schedule)
        index = 0

        def _component_labor(cost_item):
            # Rate-analysis layout: one summary value whose Components carry the
            # categories (the flat EPU layout keeps them at the top level).
            for cv in (cost_item.CostValues or []):
                for sub in (getattr(cv, 'Components', None) or []):
                    if getattr(sub, 'Category', None) == 'Labor':
                        try:
                            v = sub.AppliedValue
                            return float(v.wrappedValue if hasattr(v, 'wrappedValue') else v)
                        except Exception:
                            pass
            return 0.0

        def traverse(cost_item, level, parent_indices):
            nonlocal index
            has_children = bool(cost_item.IsNestedBy)
            value, incidences, unit_entity = read_epu_cost_values(cost_item)
            unit = ifc_unit_to_str(unit_entity)
            if not incidences["labor"]:
                incidences["labor"] = _component_labor(cost_item)
            self.xml_rate_list.append({
                "index": index,
                "ifc_id": cost_item.id(),
                "level": level,
                "is_parent": has_children,
                "parents": ",".join(str(p) for p in parent_indices),
                "id": cost_item.Identification or "",
                "name": cost_item.Name or "",
                "desc": cost_item.Description or "",
                "unit": "" if unit == "1" else unit,
                "value": round(value, 6),
                **incidences,
            })
            current_index = index
            index += 1
            for rel in (cost_item.IsNestedBy or []):
                for child in rel.RelatedObjects:
                    traverse(child, level + 1, parent_indices + [current_index])

        for root_item in root_items:
            traverse(root_item, 0, [])


