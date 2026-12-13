# Requires pytest: pip install pytest
#
# Stubs the parts of `bpy` (and `bpy_extras`/`mathutils`) that
# bonsai_5d_plus touches at *import* time, so `import bonsai_5d_plus...`
# works under plain CPython without a real Blender install. Runtime
# behaviour (draw/execute methods) is never exercised by these tests.

import os
import sys
import types

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC_DIR = os.path.join(_REPO_ROOT, "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)


_BLENDER_VERSIONS = ("5.3", "5.2", "5.1")


def _bonsai_site_packages():
    """The Bonsai extension's site-packages (newest Blender first), or None."""
    appdata = os.environ.get("APPDATA", "")
    for version in _BLENDER_VERSIONS:
        site = os.path.join(
            appdata,
            rf"Blender Foundation\Blender\{version}\extensions\.local\lib\python3.13\site-packages",
        )
        if os.path.isdir(site):
            return site
    return None


def _ensure_odf_importable():
    try:
        import odf  # noqa: F401

        return
    except ImportError:
        pass
    # Same Bonsai wheels path fallback as _ensure_odf() in prints_manager/operator.py.
    site = _bonsai_site_packages()
    if site and site not in sys.path:
        sys.path.insert(0, site)


def _install_bpy_stub():
    if "bpy" in sys.modules:
        return

    bpy = types.ModuleType("bpy")

    # ---- bpy.types ----
    bpy_types = types.ModuleType("bpy.types")

    class Panel:
        pass

    class Operator:
        pass

    class UIList:
        pass

    class PropertyGroup:
        pass

    class Menu:
        pass

    class AddonPreferences:
        pass

    class Scene:
        pass

    class WindowManager:
        pass

    class Object:
        pass

    bpy_types.Panel = Panel
    bpy_types.Operator = Operator
    bpy_types.UIList = UIList
    bpy_types.UI_UL_list = UIList
    bpy_types.PropertyGroup = PropertyGroup
    bpy_types.Menu = Menu
    bpy_types.AddonPreferences = AddonPreferences
    bpy_types.Scene = Scene
    bpy_types.WindowManager = WindowManager
    bpy_types.Object = Object

    # ---- bpy.props ----
    bpy_props = types.ModuleType("bpy.props")

    # Each property records its kind, so tests can build a stand-in
    # PropertyGroup with the right defaults (see fake_props.py).
    def _make_placeholder(kind):
        def _placeholder_property(*args, **kwargs):
            return ("_bpy_prop_placeholder", args, dict(kwargs, _kind=kind))

        return _placeholder_property

    for _name in (
        "BoolProperty",
        "IntProperty",
        "FloatProperty",
        "StringProperty",
        "EnumProperty",
        "PointerProperty",
        "CollectionProperty",
        "FloatVectorProperty",
        "IntVectorProperty",
        "BoolVectorProperty",
    ):
        setattr(bpy_props, _name, _make_placeholder(_name))

    # ---- bpy.utils ----
    bpy_utils = types.ModuleType("bpy.utils")
    _registered_idnames = set()

    def register_class(cls):
        bl_idname = getattr(cls, "bl_idname", None)
        if bl_idname is not None:
            if bl_idname in _registered_idnames:
                raise ValueError(f"Duplicate bl_idname on register: {bl_idname}")
            _registered_idnames.add(bl_idname)
        return cls

    def unregister_class(cls):
        bl_idname = getattr(cls, "bl_idname", None)
        if bl_idname is not None:
            _registered_idnames.discard(bl_idname)

    def register_classes_factory(classes):
        def register():
            for cls in classes:
                register_class(cls)

        def unregister():
            for cls in reversed(classes):
                unregister_class(cls)

        return register, unregister

    bpy_utils.register_class = register_class
    bpy_utils.unregister_class = unregister_class
    bpy_utils.register_classes_factory = register_classes_factory
    bpy_utils.user_resource = lambda *a, **k: _REPO_ROOT

    # ---- bpy.app ----
    bpy_app = types.ModuleType("bpy.app")
    bpy_app_handlers = types.ModuleType("bpy.app.handlers")
    bpy_app_handlers.depsgraph_update_post = []

    def persistent(fn):
        return fn

    bpy_app_handlers.persistent = persistent

    bpy_app_timers = types.ModuleType("bpy.app.timers")
    bpy_app_timers.register = lambda *a, **k: None

    bpy_app.handlers = bpy_app_handlers
    bpy_app.timers = bpy_app_timers

    # ---- bpy.data ----
    class _TextsCollection(dict):
        def new(self, name):
            text = types.SimpleNamespace(name=name, _lines=[""])
            text.as_string = lambda: "\n".join(text._lines)
            text.write = lambda s: setattr(text, "_lines", (text.as_string() + s).split("\n"))
            text.cursor_set = lambda *a, **k: None
            self[name] = text
            return text

        def remove(self, text):
            self.pop(getattr(text, "name", text), None)

    bpy_data = types.SimpleNamespace(texts=_TextsCollection())

    # ---- bpy.context ----
    # refresh_cost_ui() reads BIMCostProperties.active_cost_schedule_id; 0 makes
    # it skip reloading Bonsai's tree, which does not exist outside Blender.
    _scene = Scene()
    _scene.BIMCostProperties = types.SimpleNamespace(active_cost_schedule_id=0)
    bpy_context = types.SimpleNamespace(scene=_scene, window_manager=WindowManager())

    # ---- bpy.ops ----
    class _OpsNamespace(types.SimpleNamespace):
        def __getattr__(self, item):
            raise AttributeError(item)

    bpy_ops = _OpsNamespace()

    bpy.types = bpy_types
    bpy.props = bpy_props
    bpy.utils = bpy_utils
    bpy.app = bpy_app
    bpy.data = bpy_data
    bpy.context = bpy_context
    bpy.ops = bpy_ops

    sys.modules["bpy"] = bpy
    sys.modules["bpy.types"] = bpy_types
    sys.modules["bpy.props"] = bpy_props
    sys.modules["bpy.utils"] = bpy_utils
    sys.modules["bpy.app"] = bpy_app
    sys.modules["bpy.app.handlers"] = bpy_app_handlers
    sys.modules["bpy.app.timers"] = bpy_app_timers

    # ---- bpy_extras.io_utils ----
    bpy_extras = types.ModuleType("bpy_extras")
    io_utils = types.ModuleType("bpy_extras.io_utils")

    class ExportHelper:
        pass

    class ImportHelper:
        pass

    io_utils.ExportHelper = ExportHelper
    io_utils.ImportHelper = ImportHelper
    bpy_extras.io_utils = io_utils
    sys.modules["bpy_extras"] = bpy_extras
    sys.modules["bpy_extras.io_utils"] = io_utils

    # ---- mathutils ----
    mathutils = types.ModuleType("mathutils")

    class Vector(list):
        pass

    mathutils.Vector = Vector
    sys.modules["mathutils"] = mathutils


def _install_bonsai_stub():
    """A `bonsai` package that never runs Bonsai's own __init__ (which registers
    the whole Blender add-on), but still resolves the pure-Python parts.

    * `bonsai.core.*` loads Bonsai's real core modules from the extension's
      site-packages when available — they only call the `ifc`/`cost` tools
      they are given, so they run fine against the fake tool below.
    * `bonsai.tool` is a placeholder with no `Ifc`: at import time the add-on's
      `_IfcOperatorBase` falls back to a plain Operator, so an operator's
      `_execute` can be called directly. The `fake_tool` fixture swaps in a
      working tool for the duration of a test.
    * `bonsai.bim.module.cost.data.refresh` is a no-op, for refresh_cost_ui().
    """
    if "bonsai" in sys.modules:
        return
    site = _bonsai_site_packages()
    bonsai = types.ModuleType("bonsai")
    real_dir = os.path.join(site, "bonsai") if site else None
    bonsai.__path__ = [real_dir] if real_dir and os.path.isdir(real_dir) else []
    bonsai.tool = types.ModuleType("bonsai.tool")
    sys.modules["bonsai"] = bonsai
    sys.modules["bonsai.tool"] = bonsai.tool

    for name in ("bonsai.bim", "bonsai.bim.module", "bonsai.bim.module.cost"):
        sys.modules[name] = types.ModuleType(name)
    cost_data = types.ModuleType("bonsai.bim.module.cost.data")
    cost_data.refresh = lambda: None
    sys.modules["bonsai.bim.module.cost.data"] = cost_data
    bonsai.bim = sys.modules["bonsai.bim"]
    bonsai.bim.module = sys.modules["bonsai.bim.module"]
    bonsai.bim.module.cost = sys.modules["bonsai.bim.module.cost"]
    bonsai.bim.module.cost.data = cost_data


_ensure_odf_importable()
_install_bpy_stub()
_install_bonsai_stub()


# ---------------------------------------------------------------------------
# Report header: which ifcopenshell the IFC tests actually ran against
# ---------------------------------------------------------------------------

def pytest_report_header(config):
    try:
        import ifcopenshell

        ios = ifcopenshell.version
    except ImportError:
        ios = "not installed"
    lines = [f"python {sys.version.split()[0]} | ifcopenshell {ios}"]
    if not sys.version.startswith("3.13"):
        lines.append(
            "WARNING: not Blender's interpreter — IFC tests may not match production. "
            "Run them with run_tests.ps1."
        )
    return lines


# ---------------------------------------------------------------------------
# Fixtures for the real-IFC tests
# ---------------------------------------------------------------------------

import pytest  # noqa: E402


@pytest.fixture
def ifc():
    """A fresh IFC4 project with metric + EUR units (see ifc_factory)."""
    import ifc_factory

    return ifc_factory.new_project()


@pytest.fixture
def fake_tool(ifc):
    """A stand-in for `bonsai.tool` bound to the `ifc` fixture's file.

    It is also what `from bonsai import tool` returns while the test runs, so
    add-on code that imports Bonsai's tool at call time gets this one.
    """
    import ifc_factory

    tool = ifc_factory.FakeTool(ifc)
    stub = sys.modules["bonsai"]
    previous = stub.tool
    stub.tool = tool
    sys.modules["bonsai.tool"] = tool
    try:
        yield tool
    finally:
        stub.tool = previous
        sys.modules["bonsai.tool"] = previous
