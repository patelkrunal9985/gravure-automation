import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

print("=== Gravure Settings (new fields) ===")
s = fr.get("/api/resource/Gravure%20Settings/Gravure%20Settings")
for k in ("scan_nas_enabled", "scan_interval_seconds", "file_upload_enabled", "nas_root"):
    print(f"  {k:24} = {s.get(k)!r}")

print("\n=== Gravure Job has scan_requested? ===")
jmeta = fr.get("/api/resource/DocType/Gravure%20Job")
jf = next((f for f in jmeta["fields"] if f["fieldname"] == "scan_requested"), None)
print("  ", {k: jf.get(k) for k in ("fieldname", "fieldtype", "hidden", "default")} if jf else "MISSING")

print("\n=== Gravure File has note? ===")
fmeta = fr.get("/api/resource/DocType/Gravure%20File")
nf = next((f for f in fmeta["fields"] if f["fieldname"] == "note"), None)
print("  ", {k: nf.get(k) for k in ("fieldname", "fieldtype", "read_only", "length")} if nf else "MISSING")

if APPLY:
    fr.update("Gravure Settings", "Gravure Settings", {
        "scan_nas_enabled": 1,
        "scan_interval_seconds": 60,
    })
    s2 = fr.get("/api/resource/Gravure%20Settings/Gravure%20Settings")
    print("\nAfter apply:")
    print("  scan_nas_enabled       =", s2.get("scan_nas_enabled"))
    print("  scan_interval_seconds  =", s2.get("scan_interval_seconds"))
else:
    print("\nDry run - re-run with --apply to enable scanning (scan_nas_enabled=1, interval=60)")
