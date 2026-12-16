import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20File")
print("=== Gravure File fields ===")
for f in sorted(meta["fields"], key=lambda x: x.get("idx") or 0):
    print(f"{f.get('idx'):>3} {f['fieldname']:16} {f['fieldtype']:10} opts={f.get('options')!r}")
print("\n=== states ===")
for f in meta["fields"]:
    if f["fieldname"] == "state":
        print("state.options =", repr(f.get("options")))
    if f["fieldname"] == "role":
        print("role.options  =", repr(f.get("options")))
