import re

with open("/home/pavan/privacy_drift/demo/build_full_visual_demo.py", "r", encoding="utf-8") as f:
    content = f.read()

# Verify content exists
print("Read build_full_visual_demo.py, length:", len(content))
