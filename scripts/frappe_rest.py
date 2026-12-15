"""Minimal Frappe REST client for build scripts.

Credentials come from engine/.env (FRAPPE_SITE, FRAPPE_API_KEY, FRAPPE_API_SECRET)
or from ERP_SITE / ERP_KEY / ERP_SECRET environment variables.

Uses only the standard library.
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / "engine" / ".env"


def load_env():
    cfg = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            cfg[k.strip()] = v.strip().strip('"').strip("'")
    for k, env in (("site", "ERP_SITE"), ("key", "ERP_KEY"), ("secret", "ERP_SECRET")):
        if os.environ.get(env):
            cfg[k] = os.environ[env]
    if not cfg.get("site"):
        cfg["site"] = cfg.get("FRAPPE_SITE", "")
    if not cfg.get("key"):
        cfg["key"] = cfg.get("FRAPPE_API_KEY", "")
    if not cfg.get("secret"):
        cfg["secret"] = cfg.get("FRAPPE_API_SECRET", "")
    return cfg


CFG = load_env()
SITE = (CFG.get("site") or "").rstrip("/")
AUTH = f"token {CFG.get('key','')}:{CFG.get('secret','')}"
USER_AGENT = "GravureAutomationBuild/1.0 (+https://kreativgravures.com)"


class FrappeError(Exception):
    def __init__(self, status, message, body=None):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.message = message
        self.body = body


def _req(method, path, params=None, payload=None, timeout=60):
    url = SITE + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    data = None
    headers = {
        "Authorization": AUTH,
        "Accept": "application/json",
        "Expect": "",
        # Cloudflare blocks the default python-urllib signature (error 1010).
        "User-Agent": USER_AGENT,
    }
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        msg = raw
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                msg = parsed.get("exception") or parsed.get("_server_messages") or raw
                if isinstance(msg, str) and msg.startswith("["):
                    try:
                        msgs = json.loads(msg)
                        msg = " | ".join(
                            json.loads(m).get("message", m) if m.strip().startswith("{") else m
                            for m in msgs
                        )
                    except Exception:
                        pass
        except Exception:
            pass
        raise FrappeError(exc.code, str(msg)[:2000], raw)

    if not raw.strip():
        return None
    parsed = json.loads(raw)
    if isinstance(parsed, dict) and "data" in parsed:
        return parsed["data"]
    if isinstance(parsed, dict) and "message" in parsed:
        return parsed["message"]
    return parsed


def get(path, **params):
    return _req("GET", path, params=params or None)


def post(path, payload=None, **params):
    return _req("POST", path, params=params or None, payload=payload)


def put(path, payload=None, **params):
    return _req("PUT", path, params=params or None, payload=payload)


def delete(path, **params):
    return _req("DELETE", path, params=params or None)


# ---- convenience ------------------------------------------------------------


def ping():
    return get("/api/method/frappe.auth.get_logged_user")


def get_list(doctype, fields=None, filters=None, order_by=None, limit=0):
    params = {
        "doctype": doctype,
        "fields": json.dumps(fields or ["name"]),
        "limit_page_length": limit,
    }
    if filters:
        params["filters"] = json.dumps(filters)
    if order_by:
        params["order_by"] = order_by
    return get("/api/method/frappe.client.get_list", **params)


def get_count(doctype, filters=None):
    params = {"doctype": doctype}
    if filters:
        params["filters"] = json.dumps(filters)
    return get("/api/method/frappe.client.get_count", **params)


def get_doc(doctype, name):
    return get(f"/api/resource/{urllib.parse.quote(doctype, safe='')}/{urllib.parse.quote(name, safe='')}")


def insert(payload):
    doctype = payload["doctype"]
    return post(f"/api/resource/{urllib.parse.quote(doctype, safe='')}", payload)


def update(doctype, name, payload):
    return put(
        f"/api/resource/{urllib.parse.quote(doctype, safe='')}/{urllib.parse.quote(name, safe='')}",
        payload,
    )


def delete_doc(doctype, name):
    return delete(
        f"/api/resource/{urllib.parse.quote(doctype, safe='')}/{urllib.parse.quote(name, safe='')}"
    )


def exists(doctype, name=None, filters=None):
    try:
        if name:
            get_doc(doctype, name)
            return True
        return bool(get_list(doctype, ["name"], filters or [], limit=1))
    except FrappeError as exc:
        if exc.status == 404:
            return False
        raise


if __name__ == "__main__":
    if not SITE or not CFG.get("key"):
        print("Missing FRAPPE_SITE / FRAPPE_API_KEY / FRAPPE_API_SECRET")
        sys.exit(1)
    print(f"site: {SITE}")
    print(f"user: {ping()}")
