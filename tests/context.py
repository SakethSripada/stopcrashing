"""Puts the library on the import path."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "stopcrashing" / "scripts"
sys.path.insert(0, str(SCRIPTS))
