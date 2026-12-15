import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

s = fr.get("/api/resource/DocType/Gravure%20Settings")
fields = s["fields"]

# Find file_upload_enabled index
idx = next((i for i, f in enumerate(fields) if f["fieldname"] == "file_upload_enabled"), None)
print(f"file_upload_enabled at index: {idx}")
print("\nContext around file_upload_enabled:")
for i in range(max(0, idx - 5), min(len(fields), idx + 6)):
    f = fields[i]
    marker = "  <-- THIS ONE" if i == idx else ""
    print(f"  [{i}] {f['fieldname']:25} | {f['fieldtype']:12} | label={str(f.get('label'))[:30]!r} | hidden={f.get('hidden',0)} | permlevel={f.get('permlevel',0)}{marker}")

# Check section breaks nearby
print("\nSection breaks in the whole DocType:")
for i, f in enumerate(fields):
    if f["fieldtype"] == "Section Break":
        print(f"  [{i}] {f['fieldname']:25} | label={str(f.get('label'))[:50]!r}")

# Check if there's a permlevel on any field near it that might hide it
print("\nAny field with permlevel > 0 near file_upload_enabled:")
for i in range(max(0, idx - 3), min(len(fields), idx + 4)):
    f = fields[i]
    if f.get('permlevel', 0) > 0:
        print(f"  [{i}] {f['fieldname']:25} | permlevel={f.get('permlevel')}")
