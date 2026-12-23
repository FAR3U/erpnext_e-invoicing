"""Print the log, and show its useful part on the page of the run, which can be read without signing in."""

import re
import sys
from pathlib import Path

path, status = Path(sys.argv[1]), sys.argv[2]
text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else "No log"
text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text).replace("\r", "\n")
print(text)

# Without the progress dots and the lines that only underline the code
text = re.sub(r"\.{20,}", "...", text)
text = re.sub(r"^[ \t]*[~^][ ~^]*\n", "", text, flags=re.M)

if status == "success":
	level, text = "notice", text[-1500:]
else:
	level = "error"
	failures = text.find("\n" + "=" * 70)
	text = text[failures:] if failures >= 0 else text[-20000:]
	text = re.sub(r'^  File "[^"]*/apps/(?:frappe|erpnext)/.*\n(?:    .*\n|\t.*\n)*', "", text, flags=re.M)

# GitHub keeps ten messages of 4 KB
for part in [text[i : i + 3500] for i in range(0, len(text), 3500)][:9]:
	message = part.replace("%", "%25").replace("\n", "%0A")
	print(f"::{level} title=Result::{message}")
