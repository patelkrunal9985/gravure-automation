"""Call the real endpoint the desk SPA uses to load a DocType."""

import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

for dt in ("Graphics Work", "Gravure Job", "Gravure Param", "Gravure Settings"):
    q = urllib.parse.quote(dt, safe="")
    print(f"\n=== {dt} ===")
    for label, path in [
        ("desk.form.load.getdoctype",
         f"/api/method/frappe.desk.form.load.getdoctype?doctype={q}"),
        ("frappe.client.get (DocType)",
         f"/api/resource/DocType/{q}"),
    ]:
        try:
            r = fr.get(path)
            if isinstance(r, dict):
                keys = [k for k in ("docs", "docinfo", "fields", "name", "user_settings") if k in r]
                print(f"  OK   {label:34} keys={keys}")
                if "docinfo" in r and isinstance(r["docinfo"], dict):
                    print(f"       docinfo.name={r['docinfo'].get('name')!r} "
                          f"type={r['docinfo'].get('type')!r} "
                          f"issingle={r['docinfo'].get('issingle')}")
            else:
                print(f"  OK   {label:34} {str(r)[:80]}")
        except Exception as exc:
            print(f"  FAIL {label:34} {str(exc)[:400]}")

print("\n=== who is the user, and what roles ===")
print("  user:", fr.get("/api/method/frappe.auth.get_logged_user"))
try:
    u = fr.get("/api/resource/User/graphics.api%40kreativgravures.com")
    print("  user doc roles:", [r.get("role") for r in u.get("roles", [])][:20])
except Exception as exc:
    print(f"  user doc: {str(exc)[:200]}")
