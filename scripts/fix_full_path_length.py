"""Increase full_path field length to handle long job names."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

meta = fr.get("/api/resource/DocType/Gravure%20File")
for field in meta["fields"]:
    if field["fieldname"] == "full_path":
        print(f"Current length: {field.get('length')}")
        if APPLY:
            field["length"] = 300
            fr.update("DocType", "Gravure File", {"fields": meta["fields"]})
            print("Updated to 300")
        else:
            print("Dry run - re-run with --apply")
        break
