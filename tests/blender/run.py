"""Run the in-Blender tests in a background Blender with Bonsai loaded.

    blender -b --python tests/blender/run.py -- [pytest arguments]

or `.\\run_tests.ps1 -Headless`. Blender is started *with* the user's
preferences (no --factory-startup), so the Bonsai extension and this add-on
are enabled exactly as when working. Blender exits with pytest's exit code.
"""

import os
import sys

import addon_utils
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(REPO, "src")
ADDON = "bonsai_5d_plus"


def _load_addon_from_src():
    """Swap whatever copy of the add-on Blender enabled at startup (the one in
    the user's scripts/addons, which may be stale) for the working tree's."""
    addon_utils.disable(ADDON, default_set=False)
    for name in [n for n in sys.modules if n == ADDON or n.startswith(ADDON + ".")]:
        del sys.modules[name]
    sys.path.insert(0, SRC)
    addon_utils.enable(ADDON, default_set=False)
    loaded = sys.modules[ADDON].__file__
    assert os.path.normcase(loaded).startswith(os.path.normcase(SRC)), loaded
    print(f"[run.py] {ADDON} loaded from {loaded}")


_load_addon_from_src()

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
code = pytest.main([
    HERE,
    "--rootdir", REPO,
    "-c", os.path.join(REPO, "pytest.ini"),
    # Keep tests/conftest.py (the bpy/bonsai stubs) out: here they are real.
    "--confcutdir", HERE,
    *args,
])
sys.stdout.flush()
sys.exit(int(code))
