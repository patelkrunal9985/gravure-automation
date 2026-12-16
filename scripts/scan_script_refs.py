"""Scan live Client Scripts + Server Scripts for references to removed fields."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

NEEDLES = ["artwork_approved", "artwork_received_as", "cb_files_upload", "cb_pol_1"]

scripts = []
for dt, fields in (("Client Script", ["name", "script"]),
                   ("Server Script", ["name", "script"])):
    try:
        rows = fr.get_list(dt, fields=fields, limit=0)
    except Exception as e:  # noqa: BLE001
        print(f"{dt}: cannot query ({e})")
        continue
    for r in rows:
        body = r.get("script") or ""
        hits = [n for n in NEEDLES if n in body]
        if hits:
            scripts.append((dt, r["name"], hits))

if not scripts:
    print("No live scripts reference the removed fields. Safe.")
else:
    for dt, name, hits in scripts:
        print(f"!! {dt} '{name}' references: {', '.join(hits)}")
