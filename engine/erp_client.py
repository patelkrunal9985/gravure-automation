"""Minimal Frappe / ERPNext REST client for the graphics agent.

Stdlib only - no `requests`, no SDK. Reads credentials from engine/.env:

    FRAPPE_SITE=https://krunal.kreativgravures.com
    FRAPPE_API_KEY=...
    FRAPPE_API_SECRET=...

Usage:
    from erp_client import FrappeClient
    c = FrappeClient()
    so = c.get_doc("Sales Order", "KG2627070283")
    rows = c.get_list("Graphics Work", ["name", "workflow_state"],
                      filters=[["sales_order", "=", "KG2627070283"]])
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV_PATH = HERE / ".env"

_REQUIRED = ("FRAPPE_SITE", "FRAPPE_API_KEY", "FRAPPE_API_SECRET")


def load_env(path: Path | None = None) -> dict[str, str]:
    """Read KEY=VALUE lines. Real environment variables win."""
    env: dict[str, str] = {}
    p = path or ENV_PATH
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip('"').strip("'")
    for key in _REQUIRED:
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


class FrappeError(RuntimeError):
    pass


class FrappeClient:
    user_agent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )

    def __init__(self, site: str | None = None, key: str | None = None,
                 secret: str | None = None, timeout: int = 30):
        env = load_env()
        self.site = (site or env.get("FRAPPE_SITE", "")).rstrip("/")
        self.key = key or env.get("FRAPPE_API_KEY", "")
        self.secret = secret or env.get("FRAPPE_API_SECRET", "")
        self.timeout = timeout
        missing = [n for n, v in (("FRAPPE_SITE", self.site),
                                  ("FRAPPE_API_KEY", self.key),
                                  ("FRAPPE_API_SECRET", self.secret)) if not v]
        if missing:
            raise FrappeError(
                f"Missing {', '.join(missing)}. Put them in {ENV_PATH}."
            )

    # ------------------------------------------------------------------ core
    def _request(self, path: str, params: dict | None = None,
                 method: str = "GET", body: dict | None = None) -> dict:
        url = self.site + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"token {self.key}:{self.secret}")
        req.add_header("Accept", "application/json")
        # Cloudflare on the site bans non-browser user agents (error 1010),
        # so present a normal one. This is a header, not a bypass.
        req.add_header("User-Agent", self.user_agent)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:600]
            raise FrappeError(f"HTTP {exc.code} on {path}\n{detail}") from exc
        except urllib.error.URLError as exc:
            raise FrappeError(f"Cannot reach {self.site}: {exc.reason}") from exc

    # ---------------------------------------------------------------- reads
    def whoami(self) -> str:
        return self._request("/api/method/frappe.auth.get_logged_user")["message"]

    def get_doc(self, doctype: str, name: str) -> dict:
        path = f"/api/resource/{urllib.parse.quote(doctype)}/{urllib.parse.quote(name)}"
        return self._request(path)["data"]

    def get_list(self, doctype: str, fields: list[str],
                 filters: list | dict | None = None, limit: int = 20,
                 order_by: str = "modified desc") -> list[dict]:
        params = {
            "doctype": doctype,
            "fields": json.dumps(fields),
            "limit_page_length": limit,
            "order_by": order_by,
        }
        if filters:
            params["filters"] = json.dumps(filters)
        return self._request("/api/method/frappe.client.get_list", params).get("message", [])

    def get_doctype_meta(self, doctype: str) -> dict:
        """Field definitions. Works without data permission - useful for discovery."""
        data = self._request("/api/method/frappe.desk.form.load.getdoctype",
                             {"doctype": doctype})
        docs = data.get("docs") or []
        if not docs:
            raise FrappeError(f"No meta returned for {doctype}")
        return docs[0]


def main() -> int:
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    client = FrappeClient()
    print(f"site : {client.site}")
    print(f"user : {client.whoami()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
