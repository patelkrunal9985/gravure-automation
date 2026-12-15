"""Reorganize Gravure Settings into a 2-column layout to reduce page length.

Uses Column Breaks (fieldtype: 'Column Break') to split each section into 2 columns.
Idempotent.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Settings"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = list(meta["fields"])

# Check current layout
print("Current fields with types:")
for i, f in enumerate(fields):
    if f["fieldtype"] in ("Section Break", "Column Break", "Data", "Check", "Int", "Password", "Datetime", "Small Text"):
        print(f"  [{i}] {f['fieldname']:30} | {f['fieldtype']:12} | idx={f.get('idx')} | label={str(f.get('label') or '')[:40]!r}")

# Target: 2 columns per section
# For each section, we want fields distributed across 2 columns
# Column Break with columns=0 means "split evenly among all column breaks in this section"

# Strategy: Add column breaks to split each section's fields into 2 columns

# First, let's understand the sections
sections = []
current_section = None
for i, f in enumerate(fields):
    if f["fieldtype"] == "Section Break":
        current_section = f["fieldname"]
        sections.append({"name": current_section, "fields": []})
    elif current_section:
        sections[-1]["fields"].append(f)

print("\nSections and their fields:")
for s in sections:
    print(f"  {s['name']:25} ({len(s['fields'])} fields):")
    for f in s["fields"]:
        print(f"    {f['fieldname']:30} | {f['fieldtype']:12}")

if not APPLY:
    print("\nDry run - re-run with --apply")
    sys.exit(0)

# Build new fields array with column breaks
new_fields = []
for s in sections:
    # Add the section break
    new_fields.append(next(f for f in fields if f["fieldname"] == s["name"]))
    
    # Distribute fields into 2 columns
    field_list = s["fields"]
    if len(field_list) > 1:
        # First half in column 1, second half in column 2
        mid = (len(field_list) + 1) // 2
        
        # Column 1 fields
        for f in field_list[:mid]:
            new_fields.append(f)
        
        # Column break
        col_break = {
            "fieldname": f"col_break_{s['name']}",
            "fieldtype": "Column Break",
            "label": "",
            "columns": 0,  # 0 = auto-split across all column breaks in section
        }
        new_fields.append(col_break)
        
        # Column 2 fields
        for f in field_list[mid:]:
            new_fields.append(f)
    else:
        # Only one field, just add it
        for f in field_list:
            new_fields.append(f)

# Re-assign idx sequentially
for i, f in enumerate(new_fields):
    f["idx"] = i + 1

fr.update("DocType", DT, {"fields": new_fields})
print("\nApplied 2-column layout")

# Verify
meta2 = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
print("\nNew layout:")
for i, f in enumerate(meta2["fields"]):
    if f["fieldtype"] in ("Section Break", "Column Break", "Data", "Check", "Int", "Password", "Datetime", "Small Text"):
        print(f"  [{i}] {f['fieldname']:30} | {f['fieldtype']:12} | idx={f.get('idx')}")
