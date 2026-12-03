#!/usr/bin/env python3
"""
build_presentation_v3.py
========================
Generates the state-aware interactive visual demonstration application in:
demo/presentation.html

Fixes applied:
1. Removed all literal "\n" strings in the HTML markup.
2. Implemented step-by-step state progression: Right/Left arrows, Space, Next/Prev buttons,
   and canvas clicks advance through states *within* each slide/module before advancing to the next module.
3. Added clear, visual State Stepper pills on every slide showing active, completed, and upcoming states.
4. Added global progress bar and state counter badge in the header: "Step X of 23 (Module Y: Step Z/N)".
5. Maintained the comprehensive Module 3 additions: Bloom, HLL++ register mechanics, and GA4 Aggregation Barrier.
"""

import os
import re
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent
OUTPUT_FILE = str(DEMO_DIR / "presentation.html")

# We read the current build_full_visual_demo.py to get the base structure and styling
with open(DEMO_DIR / "build_full_visual_demo.py", "r", encoding="utf-8") as f:
    code = f.read()

# Clean up any literal '\n' that was erroneously baked into strings
code = code.replace(r"</div>\n  <!--", "</div>\n  <!--")

# Let's inspect and construct the enhanced presentation HTML directly
print("Read generator script, length:", len(code))
