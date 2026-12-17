"""Read-only ERPNext access for the Forge station bridge.

This is only used as a fallback: when the Forge worker stages a file but the
worker container still runs an older build that does not write the job spec,
the bridge builds the spec itself instead of leaving the file stuck.

Rules:

* only GET requests are ever made,
* the API credentials are read at run time from a file on the NAS (the worker's
  own environment file) and are never written anywhere, logged or committed,
* when the worker writes the spec itself, this module is not used at all.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "GravureAutomationForgeBridge/1.0 (+https://kreativgravures.com)"


class ErpReadError(RuntimeError):
    pass


def read_env_file(path: str) -> dict:
    """Reads KEY=VALUE lines. The values never leave this process."""
    values = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    except OSError as exc:
        raise ErpReadError(f"cannot read the credential file {path}: {exc}") from exc
    return values


class ErpRead:
    """A very small read-only ERPNext client."""

    def __init__(self, site: str, key: str, secret: str):
        self.site = site.rstrip("/")
        self.auth = f"token {key}:{secret}"
        if not self.site or not key or not secret:
            raise ErpReadError("the ERPNext site or the API credentials are missing")

    @classmethod
    def from_file(cls, site: str, credentials_file: str) -> "ErpRead":
        values = read_env_file(credentials_file)
        base = values.get("ERPNEXT_URL") or site
        key = values.get("ERPNEXT_API_KEY") or ""
        secret = values.get("ERPNEXT_API_SECRET") or ""
        return cls(base, key, secret)

    def get(self, path: str, params: dict | None = None) -> object:
        url = self.site + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        request = urllib.request.Request(
            url,
            headers={
                "Authorization": self.auth,
                "Accept": "application/json",
                "Expect": "",
                "User-Agent": USER_AGENT,
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:500]
            raise ErpReadError(f"ERPNext refused the read ({exc.code}): {body}") from exc
        except urllib.error.URLError as exc:
            raise ErpReadError(f"cannot reach ERPNext: {exc.reason}") from exc
        if not raw.strip():
            return None
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and "data" in parsed:
            return parsed["data"]
        return parsed

    # -- the three documents the bridge needs ---------------------------------

    def pass_doc(self, name: str) -> dict:
        doc = self.get("/api/resource/Forge%20Pass/" + urllib.parse.quote(name))
        return doc if isinstance(doc, dict) else {}

    def job_doc(self, name: str) -> dict:
        doc = self.get("/api/resource/Gravure%20Job/" + urllib.parse.quote(name))
        return doc if isinstance(doc, dict) else {}

    def settings(self) -> dict:
        doc = self.get("/api/resource/Gravure%20Settings/forge")
        if isinstance(doc, list):
            return doc[0] if doc else {}
        return doc if isinstance(doc, dict) else {}

    def action(self, code: str) -> dict:
        settings = self.settings()
        actions = settings.get("forge_actions") or []
        for action in actions:
            if str(action.get("code") or "").lower() == code.lower():
                return action
        return {}
