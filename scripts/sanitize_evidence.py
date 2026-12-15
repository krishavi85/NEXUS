"""Replace the local Windows profile name in recorded evidence before publication.
Only the account name inside Users-path prefixes is replaced; nothing else is altered.
Handles plain, JSON-escaped (doubled) and quadruple-escaped backslashes and slashes."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
user = sys.argv[1]
SEP = r"(?:\\{1,8}|/)"
pat = re.compile(r"(?i)(C:" + SEP + r"Users" + SEP + r"|/c/Users/)" + re.escape(user) + r"(?![A-Za-z0-9_.-])")
changed = 0
for p in sorted((ROOT / "docs").rglob("*")):
    if p.is_file() and p.suffix.lower() in (".json", ".txt", ".md"):
        s = p.read_text(encoding="utf-8", errors="replace")
        t = pat.sub(lambda m: m.group(1) + "<user>", s)
        if t != s:
            p.write_text(t, encoding="utf-8", newline="\n")
            changed += 1
print("sanitized files:", changed)
