import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

row = fr.get("/api/resource/Client%20Script/Gravure%20Job%20Auto%20Refresh")
script = row.get("script") or ""
print("has scan_requested:", "scan_requested" in script)
print("has set_value      :", "frappe.client.set_value" in script)
print("has reload_doc     :", "frm.reload_doc()" in script)
idx = script.find("Refresh Now")
print("---- snippet ----")
print(script[idx:idx + 520])
