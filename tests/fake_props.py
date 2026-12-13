"""Stand-ins for Blender PropertyGroups, built from the add-on's own classes.

Under the bpy stub (conftest.py) every `bpy.props.XxxProperty(...)` annotation
evaluates to a placeholder that records its kind and keyword arguments. This
module reads those annotations back and produces a plain object with the same
fields and the same defaults, so operator code that does
`context.scene.bonsai5d_cost_editor.rate_analysis_safety_pct = 0.0` or
`ed.rate_analysis_components.add()` runs unchanged.

Not modelled: enum validation (any string is accepted) and update callbacks.
"""

import types


_SCALAR_DEFAULTS = {
    "BoolProperty": False,
    "IntProperty": 0,
    "FloatProperty": 0.0,
    "StringProperty": "",
}


class FakeCollection(list):
    """bpy_prop_collection subset: add / remove / move / clear / len / iter."""

    def __init__(self, item_cls):
        super().__init__()
        self._item_cls = item_cls

    def add(self):
        item = make_props(self._item_cls)
        self.append(item)
        return item

    def remove(self, index):
        del self[index]

    def move(self, src, dst):
        self.insert(dst, self.pop(src))


def _annotations(cls):
    merged = {}
    for klass in reversed(cls.__mro__):
        merged.update(getattr(klass, "__annotations__", {}) or {})
    return merged


def _default_for(placeholder):
    _tag, _args, kwargs = placeholder
    kind = kwargs.get("_kind")
    if kind == "CollectionProperty":
        return FakeCollection(kwargs["type"])
    if kind == "PointerProperty":
        return make_props(kwargs["type"])
    if "default" in kwargs:
        return kwargs["default"]
    if kind == "EnumProperty":
        items = kwargs.get("items")
        # Dynamic enums (a callback) start on 'NONE', as the unit pickers do.
        if callable(items) or not items:
            return "NONE"
        return items[0][0]
    return _SCALAR_DEFAULTS.get(kind)


def make_props(cls):
    """A SimpleNamespace with one attribute per bpy property of `cls`."""
    ns = types.SimpleNamespace()
    for name, value in _annotations(cls).items():
        if isinstance(value, tuple) and value and value[0] == "_bpy_prop_placeholder":
            setattr(ns, name, _default_for(value))
    return ns


def make_operator(op_cls, **props):
    """Instantiate an operator class (a plain class under the stub) with its
    bpy properties at their defaults, overridden by `props`, and a report()
    that records messages in `op.reports`."""
    op = op_cls()
    for name, value in vars(make_props(op_cls)).items():
        setattr(op, name, value)
    for name, value in props.items():
        setattr(op, name, value)
    op.reports = []
    op.report = lambda level, message: op.reports.append((set(level), message))
    return op
