"""Print the log, and show its end on the page of the run, which can be read without signing in."""

import re
import sys
from pathlib import Path

path, status = Path(sys.argv[1]), sys.argv[2]
text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else "No log"
text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text).replace("\r", "\n")
print(text)

level, size = ("notice", 1500) if status == "success" else ("error", 30000)
end = text[-size:]
# The end first: GitHub only keeps the first ten
for part in [end[i : i + 6000] for i in range(0, len(end), 6000)]:
	message = part.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
	print(f"::{level} title=End of the log::{message}")
