"""Inspect specific live fields: descriptions, options, etc."""
import sys
from pathlib import Path
import json

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20Job")
watch = {"sb_files", "artwork_approved", "files", "artwork_received_as",
         "sb_marks", "cb_files_upload", "files_upload_panel",
         "ink_type", "sb_stages", "stages", "cb_pol_1", "web_direction"}
for f in meta["fields"]:
    if f["fieldname"] in watch:
        slim = {k: v for k, v in f.items() if k in
                ("fieldname", "fieldtype", "label", "description", "options", "idx",
                 "collapsible", "depends_on", "hidden", "read_only")}
        print(json.dumps(slim, ensure_ascii=False))
