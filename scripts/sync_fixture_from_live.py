"""Regenerate the gravure_job.json fixture from the LIVE DocType.

The fixture must reflect the live layout exactly so that importing the app
(if it ever is) does not revert the Stages/Files/Parameters fix.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

FIXTURE = (
    Path(__file__).resolve().parent.parent
    / "frappe_app/gravure_automation/gravure_automation/gravure_automation"
    / "doctype/gravure_job/gravure_job.json"
)

DTOP = {"DocType", "name", "owner", "creation", "modified", "modified_by",
        "docstatus", "idx", "parent", "parentfield", "parenttype", "doctype"}

meta = fr.get("/api/resource/DocType/Gravure%20Job")
fields = sorted(meta["fields"], key=lambda f: f.get("idx") or 0)

clean_fields = []
field_order = []
for i, f in enumerate(fields):
    slim = {k: v for k, v in f.items() if k not in DTOP}
    slim["fieldname"] = f["fieldname"]
    slim["fieldtype"] = f["fieldtype"]
    slim["idx"] = i + 1
    clean_fields.append(slim)
    field_order.append(f["fieldname"])

fixture = {
    "actions": meta.get("actions", []) or [],
    "allow_rename": meta.get("allow_rename", 0) or 0,
    "autoname": meta.get("autoname") or "",
    "creation": meta.get("creation", "2026-12-13 00:00:00.000000"),
    "doctype": "DocType",
    "editable_grid": meta.get("editable_grid", 1),
    "engine": "InnoDB",
    "field_order": field_order,
    "fields": clean_fields,
    "index_web_pages_for_search": meta.get("index_web_pages_for_search", 1),
    "links": [],
    "modified": meta.get("modified", "2026-12-15 00:00:00.000000"),
    "modified_by": meta.get("modified_by", "Administrator"),
    "module": "Gravure Automation",
    "name": "Gravure Job",
    "naming_rule": meta.get("naming_rule") or "",
    "owner": meta.get("owner", "Administrator"),
    "permissions": meta.get("permissions", []),
    "search_fields": meta.get("search_fields", ""),
    "show_title_field_in_link": meta.get("show_title_field_in_link", 1),
    "sort_field": meta.get("sort_field", "modified"),
    "sort_order": meta.get("sort_order", "DESC"),
    "states": [],
    "title_field": meta.get("title_field", ""),
    "track_changes": meta.get("track_changes", 1),
}

FIXTURE.write_text(json.dumps(fixture, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

print(f"Wrote {FIXTURE}")
print(f"  {len(clean_fields)} fields")
for f in clean_fields:
    if f["fieldtype"] in ("Tab Break", "Table") or f["fieldname"] in (
        "sb_files", "files_upload_panel", "web_direction"):
        print(f"  idx={f['idx']:>3} {f['fieldname']:22} {f['fieldtype']}")
