#!/usr/bin/env python3
"""Generic launcher for the EthanQuay Studio source export."""
# Copyright (c) 2026 Ethan Quay / 阙华庭（Quehuating）.
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
runpy.run_path(str(SRC / "core" / "studio_exe.py"), run_name="__main__")
