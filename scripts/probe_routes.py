"""Compare desk routes for a known-good DocType vs Gravure Job."""

import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

PATHS = [
    "/app",
    "/app/sales-order",
    "/app/graphics-work",
    "/app/gravure-job",
    "/app/gravure-job/view/list",
    "/app/gravure-settings",
    "/desk/gravure-job",
]

for p in PATHS:
    url = fr.SITE + p
    req = urllib.request.Request(url, headers={
        "Authorization": fr.AUTH,
        "User-Agent": fr.USER_AGENT,
        "Accept": "text/html,application/xhtml+xml",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            ct = resp.headers.get("Content-Type", "")
            marker = ""
            for probe in ("Page not found", "not available", "Gravure Job", "frappe.csrf_token"):
                if probe in body:
                    marker += f" [{probe}]"
            print(f"  {resp.status}  {p:32} {ct[:40]:40} len={len(body):6}{marker}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        marker = " [Page not found]" if "not found" in body.lower() else ""
        print(f"  {exc.code}  {p:32} ERROR{marker} :: {body[:150].replace(chr(10), ' ')}")
    except Exception as exc:
        print(f"  ---  {p:32} {exc}")
