#!/bin/bash
# SessionStart: today's date, days to each dated milestone, and the handoff status. Under 15 lines; it never fails a session.
root="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
python3 - "$root" <<'PY' || echo "Session brief unavailable (python3 failed)."
import re, sys
from datetime import date
from pathlib import Path

root, today = Path(sys.argv[1]), date.today()
CLOSED = {"DONE", "SIGNED_OFF", "DROPPED"}
MOST = 10

def read(name):
    try:
        return (root / "docs" / name).read_text(encoding="utf-8")
    except OSError:
        return None

def cells(line):
    return [c.strip().strip("`*") for c in line.strip().strip("|").split("|")]

print(f"IronPath brief: today is {today:%A} {today}")
found, bad, open_dates = [], [], 0
text = read("MILESTONES.md")
if text is None:
    print("docs/MILESTONES.md is missing.")
else:
    head, section = [], ""
    for line in text.splitlines():
        if line.startswith("## "):
            head, section = [], line[3:]
        if section.startswith("Parking Lot") or not section:
            continue
        row = cells(line) if line.lstrip().startswith("|") else None
        if row and not head:
            head = row
            continue
        if row and CLOSED & {c.upper() for c in row}:
            continue
        for i, part in enumerate(row or [line]):
            open_dates += part.count("YYYY-MM-DD")
            for d in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", part):
                if row:
                    col = head[i] if i < len(head) else ""
                    name = row[0] + ("" if col in ("", "Date") else f" ({col.lower()})")
                else:
                    name = f"{section}: {re.split(r':', line.strip('-* '))[0].strip('* ')}"
                try:
                    found.append((date.fromisoformat(d), name[:60]))
                except ValueError:
                    bad.append(f"{name[:40]}: {d}")
    found.sort()
    for day, name in found[:MOST]:
        n = (day - today).days
        print(f"  {'OVERDUE by ' + str(-n) + 'd' if n < 0 else 'TODAY' if n == 0 else 'in ' + str(n) + 'd'}: {name}, {day}")
    late = len([1 for d, _ in found[MOST:] if d < today])
    if len(found) > MOST:
        print(f"  and {len(found) - MOST} more" + (f", {late} of them OVERDUE" if late else ""))
    if bad:
        print("  Not real dates: " + "; ".join(bad)[:150])
    if open_dates:
        print(f"  {open_dates} date(s) still to fill in, in docs/MILESTONES.md")
handoff = read("HANDOFF.md")
status = re.search(r"^Status:.*$", handoff or "", re.M)
print("Handoff " + (status[0] if status else "status not found in docs/HANDOFF.md"))
PY
exit 0
