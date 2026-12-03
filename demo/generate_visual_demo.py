import os
from pathlib import Path

OUTPUT_FILE = str(Path(__file__).resolve().parent / "presentation.html")

# We will write the full standalone HTML presentation application
# using HTML5, Canvas, SVG, MathJax 3, and rich interactivity.
print("Writing generator...")
