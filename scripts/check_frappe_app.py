"""Static checks for the gravure_automation Frappe app.

Runs without Frappe or a bench install: validates DocType JSON structure,
field_order integrity, child-table links, permission roles and Python syntax.
"""

import json
import py_compile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "frappe_app" / "gravure_automation"
PKG = ROOT / "gravure_automation" / "gravure_automation"
DOCTYPES = PKG / "doctype"

REQUIRED_KEYS = ["doctype", "name", "module", "field_order", "fields", "permissions"]

failures = []
checks = 0


def fail(msg):
    failures.append(msg)


def check(cond, msg):
    global checks
    checks += 1
    if not cond:
        fail(msg)


def load_doctypes():
    out = {}
    for path in sorted(DOCTYPES.glob("*/[!_]*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            fail(f"{path.name}: invalid JSON - {exc}")
            continue
        out[data.get("name") or path.stem] = (data, path)
    return out


def main():
    docs = load_doctypes()
    check(len(docs) >= 5, f"expected at least 5 DocTypes, found {len(docs)}")

    for name, (doc, path) in docs.items():
        for key in REQUIRED_KEYS:
            check(key in doc, f"{name}: missing key '{key}'")

        fieldnames = [f.get("fieldname") for f in doc.get("fields", [])]
        check(len(fieldnames) == len(set(fieldnames)), f"{name}: duplicate fieldnames")
        for fn in fieldnames:
            check(bool(fn), f"{name}: a field has no fieldname")

        for fn in doc.get("field_order", []):
            check(fn in fieldnames, f"{name}: field_order references unknown field '{fn}'")

        for fn in fieldnames:
            if fn not in doc.get("field_order", []):
                fail(f"{name}: field '{fn}' is missing from field_order")

        for f in doc.get("fields", []):
            if f.get("fieldtype") == "Table":
                child = f.get("options")
                check(child in docs, f"{name}: table field '{f['fieldname']}' -> unknown DocType '{child}'")
                if child in docs:
                    check(docs[child][0].get("istable") == 1,
                          f"{name}: '{child}' is used as a table but istable != 1")

            if f.get("fieldtype") == "Link":
                check(bool(f.get("options")), f"{name}: link field '{f['fieldname']}' has no options")

        if doc.get("istable"):
            check(doc.get("permissions") == [], f"{name}: child table should have no permissions")
        else:
            check(len(doc.get("permissions", [])) > 0, f"{name}: no permissions defined")

        roles = {p.get("role") for p in doc.get("permissions", [])}
        known = {r[0] for r in roles_from_install()} | {"System Manager"}
        unknown = roles - known
        check(not unknown, f"{name}: permissions reference roles that are not created: {sorted(unknown)}")

    # autoname for the main doctype
    job = docs.get("Gravure Job")
    if job:
        check(job[0].get("autoname") == "field:so_number",
              "Gravure Job: autoname must be field:so_number")
        fields = {f["fieldname"]: f for f in job[0]["fields"]}
        check("so_number" in fields and fields["so_number"].get("unique") == 1,
              "Gravure Job: so_number must exist and be unique")
        check(fields["so_number"].get("reqd") == 1, "Gravure Job: so_number must be required")

    settings = docs.get("Gravure Settings")
    if settings:
        check(settings[0].get("issingle") == 1, "Gravure Settings: must be a Single DocType")
        fields = {f["fieldname"]: f for f in settings[0]["fields"]}
        check(fields.get("allowed_root_name", {}).get("default") == "KGAUTOMATION",
              "Gravure Settings: allowed_root_name default must be KGAUTOMATION")
        check(fields.get("rules_verified", {}).get("fieldtype") == "Check",
              "Gravure Settings: rules_verified must be a Check field")

    # python syntax
    py_files = sorted(ROOT.rglob("*.py"))
    check(len(py_files) >= 8, f"expected python files, found {len(py_files)}")
    for p in py_files:
        try:
            py_compile.compile(str(p), doraise=True, cfile=str(p) + ".pyc")
        except py_compile.PyCompileError as exc:
            fail(f"{p.relative_to(ROOT)}: {exc}")
    for p in ROOT.rglob("*.pyc"):
        p.unlink()

    # the guard must not be a soft warning only
    controller = (DOCTYPES / "gravure_job" / "gravure_job.py").read_text(encoding="utf-8")
    check("def before_submit" in controller, "gravure_job.py: before_submit guard missing")
    check("frappe.throw" in controller, "gravure_job.py: guard must throw, not warn")
    check("REQUIRED_PARAMS" in controller, "gravure_job.py: REQUIRED_PARAMS missing")

    print(f"{checks} checks run")
    if failures:
        print(f"\nFAIL ({len(failures)})")
        for f in failures:
            print("  -", f)
        return 1
    print("All frappe app checks passed")
    return 0


def roles_from_install():
    src = (ROOT / "gravure_automation" / "install.py").read_text(encoding="utf-8")
    out = []
    for line in src.splitlines():
        line = line.strip()
        if line.startswith('("Gravure '):
            out.append((line.split('"')[1], ""))
    return out


if __name__ == "__main__":
    sys.exit(main())
