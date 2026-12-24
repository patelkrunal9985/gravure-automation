"""Add separation review fields to Gravure Job doctype.

Idempotent: skips fields that already exist. Adds both the field definition
and the field_order entry.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"

NEW_FIELDS = [
    {
        "fieldname": "sb_sep_review",
        "label": "Separation review",
        "fieldtype": "Section Break",
        "collapsible": 1,
        "hidden": 0,
        "read_only": 0,
        "description": "Shown only when the Forge action is Separation.",
    },
    {
        "fieldname": "action_code",
        "label": "Forge action code",
        "fieldtype": "Data",
        "read_only": 1,
        "hidden": 0,
        "description": "The Forge action queued for this job (e.g. separation).",
    },
    {
        "fieldname": "separation_review_status",
        "label": "Separation review status",
        "fieldtype": "Select",
        "options": "Pending Review\nPassed\nRejected\nNot Required",
        "read_only": 0,
        "hidden": 0,
        "default": "Not Required",
    },
    {
        "fieldname": "separation_reviewed_by",
        "label": "Reviewed by",
        "fieldtype": "Data",
        "read_only": 1,
        "hidden": 0,
    },
    {
        "fieldname": "separation_reviewed_on",
        "label": "Reviewed on",
        "fieldtype": "Datetime",
        "read_only": 1,
        "hidden": 0,
    },
    {
        "fieldname": "separation_review_reason",
        "label": "Review reason",
        "fieldtype": "Small Text",
        "read_only": 0,
        "hidden": 0,
    },
    {
        "fieldname": "separation_review_deadline",
        "label": "Review deadline",
        "fieldtype": "Date",
        "read_only": 0,
        "hidden": 0,
    },
    {
        "fieldname": "separation_report_file",
        "label": "Separation report file",
        "fieldtype": "Data",
        "read_only": 1,
        "hidden": 0,
    },
    {
        "fieldname": "separation_output_file",
        "label": "Separation output file",
        "fieldtype": "Data",
        "read_only": 1,
        "hidden": 0,
    },
]

# Insert after sb_auto (Esko AE section break, idx 44) and before ae_ticket.
ANCHOR = "sb_auto"


def main() -> int:
    meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
    existing = {f["fieldname"] for f in meta.get("fields", [])}
    order = list(meta.get("field_order") or [f["fieldname"] for f in meta["fields"]])

    to_add = [f for f in NEW_FIELDS if f["fieldname"] not in existing]
    if not to_add:
        print(f"{DT}: all separation review fields already present")
        return 0

    print(f"{DT}: adding {len(to_add)} field(s) after {ANCHOR}")
    for f in to_add:
        print(f"  + {f['fieldname']} ({f['fieldtype']})")

    fields = list(meta["fields"])
    anchor_idx = order.index(ANCHOR) if ANCHOR in order else len(order)
    insert_at = anchor_idx + 1
    for f in to_add:
        fields.insert(insert_at, f)
        order.insert(insert_at, f["fieldname"])
        insert_at += 1

    if not APPLY:
        print("DRY RUN - nothing written. Re-run with --apply")
        return 0

    fr.update("DocType", DT, {"fields": fields, "field_order": order})
    print("applied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
