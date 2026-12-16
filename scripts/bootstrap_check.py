"""Read-only readiness check for this repo on a new machine or fresh clone.

Verifies the clone, the Python version, the ERP credentials in engine/.env,
live ERP reachability, and the two offline test suites.

Writes nothing: no ERP writes, no NAS writes, no files created. Every ERP call
is a GET.

    python scripts/bootstrap_check.py

Exit code 0 = every required check passed (SKIP lines are allowed).
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
ENV_FILE = ROOT / "engine" / ".env"
MIN_PY = (3, 10)

results = []


def add(status, name, detail=""):
    results.append((status, name, detail))
    line = f"[{status}] {name}"
    if detail:
        line += f" - {detail}"
    print(line)


def run(cmd, cwd=ROOT):
    return subprocess.run(
        cmd, cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )


def last_line(text):
    lines = [ln for ln in (text or "").strip().splitlines() if ln.strip()]
    return lines[-1].strip() if lines else "no output"


def check_clone():
    if not (ROOT / "AGENTS.md").is_file():
        add("FAIL", "repo root", f"AGENTS.md not found in {ROOT} - is this the repo?")
        return
    if not (ROOT / "worker" / "gravure_worker.py").is_file():
        add("FAIL", "repo root", "worker/gravure_worker.py missing - incomplete clone")
        return
    add("OK", "repo root", str(ROOT))

    git = shutil.which("git")
    if not git:
        add("SKIP", "git", "git not installed - cannot report the checked-out commit")
        return
    head = run([git, "log", "--oneline", "-1"])
    if head.returncode == 0:
        add("OK", "git commit", head.stdout.strip())
    else:
        add("FAIL", "git commit", last_line(head.stderr))
    status = run([git, "status", "--porcelain"])
    if status.returncode == 0:
        dirty = [ln for ln in status.stdout.splitlines() if ln.strip()]
        if dirty:
            add("WARN", "git worktree", f"{len(dirty)} modified/untracked file(s) - not a clean clone")
        else:
            add("OK", "git worktree", "clean")


def check_python():
    have = sys.version_info[:2]
    if have >= MIN_PY:
        add("OK", "python", f"{sys.version.split()[0]} ({sys.executable})")
    else:
        add("FAIL", "python", f"{sys.version.split()[0]} - need {MIN_PY[0]}.{MIN_PY[1]} or newer")


def check_env():
    if not ENV_FILE.is_file():
        add("FAIL", "engine/.env", "missing - copy engine/.env.example and fill in the 3 values")
        return False
    cfg = {}
    for line in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        cfg[k.strip()] = v.strip().strip('"').strip("'")

    missing = [k for k in ("FRAPPE_SITE", "FRAPPE_API_KEY", "FRAPPE_API_SECRET") if not cfg.get(k)]
    if missing:
        add("FAIL", "engine/.env", f"empty: {', '.join(missing)}")
        return False
    add("OK", "engine/.env", f"site {cfg['FRAPPE_SITE']}, key/secret set (values not printed)")
    return True


def check_erp(env_ok):
    if not env_ok:
        add("SKIP", "ERP login", "engine/.env not configured")
        return
    sys.path.insert(0, str(SCRIPTS))
    try:
        import frappe_rest as fr
    except Exception as exc:  # noqa: BLE001 - report, never crash
        add("FAIL", "scripts/frappe_rest.py", f"import failed: {exc}")
        return
    try:
        who = fr.get("/api/method/frappe.auth.get_logged_user")
        user = who.get("message") if isinstance(who, dict) else who
        add("OK", "ERP login", f"{fr.SITE} as {user}")
    except Exception as exc:  # noqa: BLE001
        add("FAIL", "ERP login", f"{fr.SITE}: {exc}")
        return
    try:
        s = fr.get("/api/resource/Gravure%20Settings/Gravure%20Settings")
        add(
            "OK",
            "Gravure Settings readable",
            f"worker {s.get('worker_version')!r}, last seen {s.get('worker_last_seen')!r}, "
            f"nas_root {s.get('nas_root')!r}",
        )
    except Exception as exc:  # noqa: BLE001
        add("FAIL", "Gravure Settings readable", str(exc))


def check_tests():
    cases = [
        ("scripts/test_nas_discovery.py", "NAS discovery"),
        ("scripts/test_worker_overwrite.py", "worker 1.4 overwrite"),
    ]
    for rel, label in cases:
        path = ROOT / rel
        if not path.is_file():
            add("FAIL", f"offline tests: {label}", f"{rel} missing")
            continue
        r = run([sys.executable, str(path)])
        out = (r.stdout or "") + (r.stderr or "")
        if r.returncode == 0 and "ALL PASSED" in (r.stdout or ""):
            add("OK", f"offline tests: {label}", "ALL PASSED")
        else:
            add("FAIL", f"offline tests: {label}", last_line(out))


def check_js():
    files = [
        "worker/gravure_files_tables.js",
        "worker/gravure_upload_panel.js",
    ]
    node = shutil.which("node")
    if not node:
        add("SKIP", "JS syntax", "node not installed (only needed to lint/build)")
        return
    for rel in files:
        r = run([node, "--check", str(ROOT / rel)])
        if r.returncode == 0:
            add("OK", f"JS syntax: {rel}", "")
        else:
            add("FAIL", f"JS syntax: {rel}", last_line(r.stderr))


def check_optional():
    try:
        import importlib.util

        if importlib.util.find_spec("fastapi") is None:
            add("SKIP", "scripts/check_worker_parity.py", "needs fastapi (pip install -r agent/requirements.txt)")
        else:
            add("OK", "scripts/check_worker_parity.py", "fastapi present")
    except Exception as exc:  # noqa: BLE001
        add("SKIP", "scripts/check_worker_parity.py", str(exc))

    worker_env = ROOT / "worker" / "worker.env"
    if worker_env.is_file():
        add("WARN", "worker/worker.env", "present - only this machine may run the NAS worker; never run a 2nd worker")
    else:
        add("SKIP", "worker/worker.env", "absent - correct unless this machine runs the NAS worker")


def main():
    print("Gravure Automation - new-machine readiness check (read-only)\n")
    check_clone()
    check_python()
    env_ok = check_env()
    check_erp(env_ok)
    check_tests()
    check_js()
    check_optional()

    fails = [r for r in results if r[0] == "FAIL"]
    skips = [r for r in results if r[0] == "SKIP"]
    warns = [r for r in results if r[0] == "WARN"]
    print("\n" + "-" * 64)
    print(f"{len(results) - len(fails) - len(skips) - len(warns)} OK, "
          f"{len(skips)} SKIP, {len(warns)} WARN, {len(fails)} FAIL")
    if fails:
        print("NOT READY - fix the FAIL lines above before doing anything else.")
        return 1
    print("READY - repo, credentials and offline tests are in order.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
