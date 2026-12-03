import re
from pathlib import Path

DEMO_SCRIPT = Path(__file__).resolve().parent / "build_full_visual_demo.py"
with open(DEMO_SCRIPT, "r", encoding="utf-8") as f:
    content = f.read()

# Verify content exists
print("Read build_full_visual_demo.py, length:", len(content))
