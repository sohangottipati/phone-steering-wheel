"""Release builds: set VERSION in tilt_controller.py from the release tag (v1.2.3 -> 1.2.3)."""
import os
import re
import sys

tag = os.environ.get("TAG", "")
v = tag.lstrip("vV")
if not re.fullmatch(r"\d+(\.\d+){0,2}", v):
    sys.exit(f"Release tag {tag!r} should look like v1.2.3")
p = "tilt_controller.py"
with open(p, encoding="utf-8") as f:
    s = f.read()
s, n = re.subn(r'^VERSION = "[^"]*"', f'VERSION = "{v}"', s, count=1, flags=re.M)
if n != 1:
    sys.exit("VERSION line not found in tilt_controller.py")
with open(p, "w", encoding="utf-8", newline="") as f:
    f.write(s)
print("VERSION", v)
