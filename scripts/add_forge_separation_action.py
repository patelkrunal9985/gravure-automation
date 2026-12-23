#!/usr/bin/env python3
"""Add the Forge Separation action row to Gravure Settings in ERPNext.

Append-only and idempotent:

* existing ``forge_actions`` rows (including Process) are carried over
  unchanged; no existing row is edited or removed;
* the ``separation`` row is appended only when no row with that code exists;
* if a ``separation`` row already exists with different values the script
  refuses to change it.

Default is a dry run. Re-run with ``--apply`` to write.

Usage:
    python scripts/add_forge_separation_action.py
    python scripts/add_forge_separation_action.py --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

SETTINGS_DOCTYPE = "Gravure Settings"
SETTINGS_NAME = "Gravure Settings"
FIELDNAME = "forge_actions"
CANONICAL_FIELDS = ("code", "label", "engine_workflow", "output_suffix",
                    "result_state", "active")

SEPARATION_ROW = {
    "code": "separation",
    "label": "Separation",
    "engine_workflow": "swft/FORGE Separation",
    "output_suffix": "_separation",
    "result_state": "Converted",
    "active": 1,
}


def _active_value(value) -> int:
    if isinstance(value, str):
        return 1 if value.strip().lower() in ("1", "true", "yes", "on") else 0
    return 1 if value else 0


def normalise_row(row: dict) -> dict:
    out = {}
    for field in CANONICAL_FIELDS:
        value = row.get(field)
        if field == "active":
            out[field] = _active_value(value)
        elif value is None:
            out[field] = ""
        else:
            out[field] = str(value).strip()
    out["code"] = out["code"].lower()
    return out


def row_payload(row: dict, *, include_name: bool = True) -> dict:
    """The editable fields of a child row, plus its name for existing rows."""
    out = {}
    if include_name and row.get("name"):
        out["name"] = str(row["name"])
    for field in CANONICAL_FIELDS:
        value = row.get(field)
        if field == "active":
            value = _active_value(value)
        elif value is None:
            value = ""
        out[field] = value
    return out


def plan_separation_action(settings: dict) -> dict:
    """Return the append-only plan for the separation action row.

    Raises ValueError when the current settings cannot be appended to safely.
    """
    raw_rows = (settings or {}).get(FIELDNAME) or []
    if isinstance(raw_rows, str):
        try:
            raw_rows = json.loads(raw_rows)
        except Exception as exc:
            raise ValueError(f"{FIELDNAME} is not valid JSON: {exc}") from exc
    if not isinstance(raw_rows, list):
        raise ValueError(f"{FIELDNAME} is not a list")

    existing: list[dict] = []
    for index, row in enumerate(raw_rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"{FIELDNAME} row {index} is not an object")
        existing.append(dict(row))

    by_code: dict[str, list[dict]] = {}
    for row in existing:
        code = str(row.get("code") or "").strip().lower()
        if code:
            by_code.setdefault(code, []).append(row)
    if len(by_code.get("separation", [])) > 1:
        raise ValueError("there is more than one 'separation' action row; fix it manually first")
    if len(by_code.get("process", [])) > 1:
        raise ValueError("there is more than one 'process' action row; fix it manually first")

    desired = normalise_row(SEPARATION_ROW)
    separation_rows = by_code.get("separation", [])
    if separation_rows:
        current = normalise_row(separation_rows[0])
        if current == desired:
            return {
                "action": "none",
                "existing": existing,
                "new_row": None,
                "rows": existing,
                "reason": "the separation action row is already present and unchanged",
            }
        raise ValueError(
            "a 'separation' action row already exists with different values "
            f"(current: {json.dumps(current, sort_keys=True)}; wanted: "
            f"{json.dumps(desired, sort_keys=True)}); refusing to edit an "
            "existing action row")

    process_rows = by_code.get("process", [])
    if not process_rows:
        raise ValueError("Gravure Settings has no 'process' action row; "
                         "refusing to append Separation to an unexpected table")

    existing_snapshot = {str(row.get("name")): normalise_row(row)
                         for row in existing if row.get("name")}
    child_rows = [row_payload(row, include_name=True) for row in existing]
    child_rows.append(row_payload(SEPARATION_ROW, include_name=False))
    return {
        "action": "append",
        "existing": existing,
        "existing_snapshot": existing_snapshot,
        "new_row": dict(SEPARATION_ROW),
        "rows": child_rows,
        "reason": "append the separation action row; existing rows are kept",
    }


def verify_applied(before: dict, after: dict) -> list[str]:
    """Return a list of verification problems; empty means the plan holds."""
    problems: list[str] = []
    snapshot = before.get("existing_snapshot") or {}
    after_rows = (after or {}).get(FIELDNAME) or []
    if not isinstance(after_rows, list):
        return [f"{FIELDNAME} is not a list after the update"]
    after_by_name = {}
    for row in after_rows:
        if isinstance(row, dict) and row.get("name"):
            after_by_name[str(row["name"])] = row
    for name, expected in snapshot.items():
        row = after_by_name.get(name)
        if row is None:
            problems.append(f"existing action row {name} disappeared")
            continue
        got = normalise_row(row)
        if got != expected:
            problems.append(
                f"existing action row {name} changed: {json.dumps(got, sort_keys=True)} "
                f"!= {json.dumps(expected, sort_keys=True)}")

    separation_rows = [row for row in after_rows
                       if isinstance(row, dict)
                       and str(row.get("code") or "").strip().lower() == "separation"]
    desired = normalise_row(SEPARATION_ROW)
    if len(separation_rows) != 1:
        problems.append(f"expected 1 separation action row, found {len(separation_rows)}")
    elif normalise_row(separation_rows[0]) != desired:
        problems.append(
            "the separation action row is not as expected: "
            + json.dumps(normalise_row(separation_rows[0]), sort_keys=True))
    if len(after_rows) != len(before.get("existing") or []) + 1:
        problems.append(
            f"expected {len(before.get('existing') or []) + 1} action rows after the "
            f"append, found {len(after_rows)}")
    return problems


def read_settings(client) -> dict:
    doc = client.get_doc(SETTINGS_DOCTYPE, SETTINGS_NAME)
    if isinstance(doc, list):
        doc = doc[0] if doc else {}
    if not isinstance(doc, dict):
        raise RuntimeError(f"cannot read {SETTINGS_DOCTYPE}: unexpected response")
    return doc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="write the new action row (default: dry run)")
    args = parser.parse_args(argv)

    print(f"site: {fr.SITE}")
    settings = read_settings(fr)
    print(f"settings: {settings.get('name')} (modified {settings.get('modified')})")
    before_rows = settings.get(FIELDNAME) or []
    print(f"existing actions: {len(before_rows)}")
    for row in before_rows:
        print("  " + json.dumps(normalise_row(row), ensure_ascii=False))

    try:
        plan = plan_separation_action(settings)
    except ValueError as exc:
        print(f"STOP: {exc}")
        return 1

    print(f"plan: {plan['action']} - {plan['reason']}")
    if plan["action"] == "none":
        print("nothing to do")
        return 0
    print("new action row:")
    print("  " + json.dumps(normalise_row(plan["new_row"]), ensure_ascii=False))
    print("rows to write:")
    for row in plan["rows"]:
        print("  " + json.dumps(row, ensure_ascii=False))

    if not args.apply:
        print("dry run - nothing written. Re-run with --apply.")
        return 0

    fr.update(SETTINGS_DOCTYPE, SETTINGS_NAME, {FIELDNAME: plan["rows"]})
    after_doc = read_settings(fr)
    problems = verify_applied(plan, after_doc)
    if problems:
        print("VERIFY FAILED:")
        for problem in problems:
            print("  - " + problem)
        return 1
    print("applied and verified: separation action appended; existing rows unchanged")
    for row in after_doc.get(FIELDNAME) or []:
        print("  " + json.dumps(normalise_row(row), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
