"""Run the in-Blender tests in a background Blender with Bonsai loaded.

    blender -b --python tests/blender/run.py -- [pytest arguments]

or `.\\run_tests.ps1 -Headless`. Blender is started *with* the user's
preferences (no --factory-startup), so the Bonsai extension and this add-on
are enabled exactly as when working. Blender exits with pytest's exit code.
"""

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))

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
