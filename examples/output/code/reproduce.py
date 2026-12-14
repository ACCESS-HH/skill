#!/usr/bin/env python3
"""Re-run this figure from the bundled code + source/data snapshots."""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
cmd = [
    sys.executable, str(HERE / "figure_forge.py"), "run",
    "--case", str(OUT / "case_snapshot.json"),
    "--plan", str(HERE / "figure_plan_portable.json"),
    "--out", str(OUT / "reproduced"),
    "--work", str(OUT / "reproduced_work"),
]
raise SystemExit(subprocess.call(cmd))
