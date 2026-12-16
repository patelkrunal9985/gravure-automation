"""Dump the LIVE Gravure Job layout, grouped by tab."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20Job")
fields = sorted(meta["fields"], key=lambda f: f.get("idx") or 0)

print(f"{'idx':>4} | {'fieldname':28} | {'type':16} | label")
print("-" * 90)

tab = "__details (top)"
for f in fields:
    if f["fieldtype"] == "Tab Break":
        tab = f["fieldname"]
        print(f"{f.get('idx'):>4} | {'>>> TAB: ' + tab:28} | {'Tab Break':16} | {f.get('label')}")
        continue
    marker = ""
    if f["fieldtype"] == "Section Break":
        marker = f"  [SECTION: {f.get('label')}]"
    print(f"{f.get('idx'):>4} | {f['fieldname']:28} | {f['fieldtype']:16} | {f.get('label')}{marker}")
