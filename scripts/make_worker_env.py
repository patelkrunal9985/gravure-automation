"""Build worker/worker.env — the three login values the NAS worker needs.

Run by double-clicking make_worker_env.bat. Nothing is written until the key is
proven to work against the live site, so a typo can never reach the NAS.

Writes:
    worker/worker.env          -> upload this to the NAS next to the .py files
    engine/.env                -> only if you say yes, so this repo keeps working
                                  after a key rotation

The secret is never printed back to the screen.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKER_ENV = ROOT / "worker" / "worker.env"
ENGINE_ENV = ROOT / "engine" / ".env"
DEFAULT_SITE = "https://krunal.kreativgravures.com"
UA = "GravureWorkerSetup/1.0 (+https://kreativgravures.com)"


def read_engine_env() -> dict:
    out = {}
    if not ENGINE_ENV.is_file():
        return out
    for line in ENGINE_ENV.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def ask(prompt: str, default: str = "", secret: bool = False) -> str:
    shown = prompt
    if default:
        if secret:
            shown += " [set — press Enter to keep]"
        else:
            shown += f" [{masked(default)}]"
    shown += ": "
    val = input(shown).strip().strip('"').strip("'")
    if not val:
        return default
    return val


def masked(v: str) -> str:
    v = v or ""
    if len(v) <= 6:
        return "*" * len(v)
    return f"{v[:3]}{'*' * (len(v) - 6)}{v[-3:]}"


def verify(site: str, key: str, secret: str) -> tuple[bool, str]:
    url = site.rstrip("/") + "/api/method/frappe.auth.get_logged_user"
    req = urllib.request.Request(url, headers={
        "Authorization": f"token {key}:{secret}",
        "Accept": "application/json",
        "User-Agent": UA,
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
        return True, str(body.get("message", "?"))
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code} — key or secret is wrong, or the user is disabled"
    except urllib.error.URLError as exc:
        return False, f"cannot reach {site}: {exc.reason}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{exc!r}"


def write_key_value_file(path: Path, values: dict, header: list[str]) -> None:
    lines = list(header)
    for k, v in values.items():
        lines.append(f"{k}={v}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    print("=" * 68)
    print(" Build worker.env  —  the NAS worker's login details")
    print("=" * 68)
    print()
    print("Get these from ERPNext:  User -> graphics.api@kreativgravures.com")
    print("                         -> API Access -> Generate Keys")
    print("Press Enter to accept the value shown in [brackets].")
    print()

    current = read_engine_env()
    site = ask("ERP URL", current.get("FRAPPE_SITE", DEFAULT_SITE))
    key = ask("API key", current.get("FRAPPE_API_KEY", ""))
    secret = ask("API secret", current.get("FRAPPE_API_SECRET", ""), secret=True)

    if not key or not secret:
        print("\nFAILED: key and secret are both required. Nothing written.")
        return 1

    print("\nChecking with the live site ... ", end="", flush=True)
    ok, who = verify(site, key, secret)
    if not ok:
        print("FAILED")
        print(f"  {who}")
        print("\nNothing written. Fix the value and run this again.")
        return 1
    print("OK")
    print(f"  logged in as: {who}")

    print()
    write_key_value_file(WORKER_ENV, {
        "ERPNEXT_URL": site.rstrip("/"),
        "ERPNEXT_API_KEY": key,
        "ERPNEXT_API_SECRET": secret,
    }, [
        "# Login details for the NAS worker. Upload this next to gravure_worker.py.",
        "# Contains a real API secret — do not email it, paste it, or commit it.",
        "# Everything else (NAS root, poll interval, AE, Navigator) lives in",
        "# ERPNext -> Gravure Settings, not here.",
        "",
    ])
    print(f"WROTE  {WORKER_ENV}")
    print(f"       key {masked(key)} · secret {masked(secret)}")

    same = (current.get("FRAPPE_API_KEY") == key
            and current.get("FRAPPE_API_SECRET") == secret
            and current.get("FRAPPE_SITE", "").rstrip("/") == site.rstrip("/"))
    if not same and ENGINE_ENV.is_file():
        answer = input("\nUpdate engine/.env too, so this laptop keeps working? [y/N]: ")
        if answer.strip().lower().startswith("y"):
            merged = {
                "FRAPPE_SITE": site.rstrip("/"),
                "FRAPPE_API_KEY": key,
                "FRAPPE_API_SECRET": secret,
            }
            write_key_value_file(ENGINE_ENV, merged, [
                "# Frappe REST credentials for build scripts.",
                "# Gitignored. Update with scripts/make_worker_env.py.",
                "",
            ])
            print(f"WROTE  {ENGINE_ENV}")

    print()
    print("-" * 68)
    print("NEXT")
    print("  Upload these three files to the NAS, into the gravure-agent folder:")
    print("    worker/gravure_worker.py")
    print("    worker/folder_rule.py")
    print("    worker/worker.env       <-- just created")
    print("-" * 68)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\ncancelled — nothing written")
        sys.exit(1)
