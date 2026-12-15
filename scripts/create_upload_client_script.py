"""Create (or update) the Client Script that renders the upload panel.

Idempotent. The script source is read from the .js file so it can be edited
without re-generating Python strings.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

NAME = "Gravure Job Artwork Upload"
DT = "Gravure Job"

JS_PATH = Path(__file__).resolve().parent.parent / "worker" / "gravure_upload_panel.js"
if not JS_PATH.is_file():
    raise SystemExit(f"JS source not found at {JS_PATH}")

script_text = JS_PATH.read_text(encoding="utf-8")

exists = fr.exists("Client Script", NAME)
if exists:
    row = fr.get("/api/resource/Client%20Script/" + NAME.replace(" ", "%20"))
    current = row.get("script") or ""
    if current.strip() == script_text.strip():
        print("Client Script already up to date")
        sys.exit(0)
    print("Client Script exists with different content — will update")
else:
    print("Creating new Client Script")

payload = {
    "doctype": "Client Script",
    "name": NAME,
    "dt": DT,
    "view": "Form",
    "enabled": 1,
    "script": script_text,
}

if APPLY:
    if exists:
        fr.update("Client Script", NAME, {"script": script_text, "enabled": 1})
    else:
        fr.insert(payload)
    print("Applied")
else:
    print("Dry run - re-run with --apply")
