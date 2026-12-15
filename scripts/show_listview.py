"""Which Gravure Job fields show in the list view / are searchable."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20Job")
print(f"Gravure Job: {len(meta['fields'])} fields")
print("\nin_list_view / in_standard_filter / search_index:")
for f in meta["fields"]:
    flags = []
    if f.get("in_list_view"):
        flags.append("list")
    if f.get("in_standard_filter"):
        flags.append("filter")
    if f.get("search_index"):
        flags.append("search")
    if f.get("read_only"):
        flags.append("ro")
    if flags:
        print(f"  {f['fieldname']:26} {f['fieldtype']:12} {','.join(flags)}")

print("\ntitle_field:", meta.get("title_field"), "| show_title_field_in_link:",
      meta.get("show_title_field_in_link"))
print("search_fields:", meta.get("search_fields"))
