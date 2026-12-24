"""Create (or update) the Client Script that renders the upload panel.

Idempotent. The script source is read from the .js file so it can be edited
without re-generating Python strings.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

NAME = "Gravure Job Artwork Upload"
DT = "Gravure Job"
URL_PLACEHOLDER = "__GRAVURE_UPLOAD_URL__"

JS_PATH = Path(__file__).resolve().parent.parent / "worker" / "gravure_upload_panel.js"
if not JS_PATH.is_file():
    raise SystemExit(f"JS source not found at {JS_PATH}")

script_text = JS_PATH.read_text(encoding="utf-8")

# The panel posts straight to the Tailscale HTTPS endpoint on the NAS. The URL
# is per-deployment (MagicDNS name), so it is injected here and never guessed.
upload_url = (os.getenv("GRAVURE_UPLOAD_URL") or "").strip().rstrip("/")
if URL_PLACEHOLDER in script_text:
    if not upload_url:
        raise SystemExit(
            "GRAVURE_UPLOAD_URL is not set. Example:\n"
            "  $env:GRAVURE_UPLOAD_URL='https://gravure-upload.<tailnet>.ts.net'")
    if not upload_url.startswith("https://"):
        raise SystemExit(f"GRAVURE_UPLOAD_URL must start with https:// (got {upload_url!r})")
    # Only the single declaration may hold the placeholder. A second one (for
    # example inside a runtime validity check) would be replaced too and
    # silently turn that check into a comparison against the live URL.
    if script_text.count(URL_PLACEHOLDER) != 1:
        raise SystemExit(
            f"internal error: {URL_PLACEHOLDER} must appear exactly once in "
            f"{JS_PATH.name} (found {script_text.count(URL_PLACEHOLDER)})")
    script_text = script_text.replace(URL_PLACEHOLDER, upload_url, 1)
if URL_PLACEHOLDER in script_text:
    raise SystemExit("internal error: placeholder still present in script")
print(f"Upload endpoint: {upload_url or '(no placeholder in JS)'}")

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
