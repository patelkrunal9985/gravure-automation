"""Sales Order -> AE ticket XML.

Replaces PDF job-card parsing for the new intake flow. The Sales Order is the
only input; geometry, colours and layout come from it, and the existing
build_job()/write_outputs() in parse_jobcard.py do the rest.

    python build_from_erp.py KG2627070283
    python build_from_erp.py KG2627070283 --dry-run

What it writes into orders/<JobNo>/:
    <JobNo>_master.xml        AE job-ticket payload
    <JobNo>_CYLn_<abbr>.xml   per-cylinder payloads
    <JobNo>_summary.md        operator summary
    <JobNo>_erp_source.json   raw Sales Order, for audit / replay
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import parse_jobcard as pj  # noqa: E402
from erp_client import FrappeClient  # noqa: E402
from verify_sales_order import verify  # noqa: E402

# Job families, as used by the Sales Order client script.
FAB_GROUP = {"FABG", "CFAB"}
SUP_GROUP = {"SUPG", "CSUP"}
FOC_GROUP = {"SFOC", "CFOC", "AIIR"}
RETURN_GROUP = {"AIIR"}
DCRC_GROUP = {"DCRC"}
MIX_GROUP = {"MIX"}


def _clean_address(value: str) -> str:
    text = re.sub(r"<br\s*/?>", ", ", value or "", flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" ,")
    return text


def _fmt_date(value: str) -> str:
    """ISO 2026-07-28 -> 28-07-2026, matching the existing XML contract."""
    if not value:
        return ""
    return "-".join(reversed(value.split("-"))) if len(value.split("-")) == 3 else value


def _party(address_name: str, fallback: str) -> str:
    if not address_name:
        return fallback
    return address_name.rsplit("-Billing", 1)[0].strip() or fallback


def _order_type(so: dict) -> str:
    """Derived, because the Sales Order has no NEW/REPEAT flag.

    FABG/CFAB are fabricated (new) cylinders; SUPG/CSUP/DCRC are re-engraved
    customer-supplied cylinders. A job with both is MIX.
    """
    fab = float(so.get("custom_fab_roll") or 0)
    sup = float(so.get("custom_sup_roll") or 0)
    jobtype = (so.get("custom_jobtype") or "").upper()
    if jobtype in MIX_GROUP or (fab and sup):
        return "MIX"
    if sup or jobtype in SUP_GROUP | DCRC_GROUP:
        return "REPEAT"
    return "NEW"


def sales_order_to_fields(so: dict, rules: dict) -> tuple[dict, list[str]]:
    """Map a Sales Order document onto the `fields` dict build_job() expects."""
    notes: list[str] = []

    colors: dict[int, str] = {}
    for row in so.get("custom_color_details") or []:
        name = (row.get("color_name") or "").strip()
        if not name:
            continue
        key = row.get("cylinder_no") or row.get("idx")
        try:
            colors[int(key)] = name
        except (TypeError, ValueError):
            notes.append(f"Color row with unusable cylinder number skipped: {row!r}")

    if not colors:
        notes.append("No Color Details rows on the Sales Order.")

    declared = so.get("custom_no_of_cylinders") or 0
    if declared and int(declared) != len(colors):
        notes.append(
            f"custom_no_of_cylinders={declared} but {len(colors)} color rows found."
        )

    substrate_bits = [b for b in (so.get("custom_print_on"), so.get("custom_print_on_2")) if b]
    substrate = " + ".join(substrate_bits)

    if not so.get("custom_print_on"):
        notes.append("Print On is empty on the Sales Order.")
    if not so.get("custom_ink_type"):
        notes.append("Ink Type is empty on the Sales Order (no source of truth for it).")
    # Proof substrate is nowhere on the Sales Order. Proofing Details only has
    # date + remarks, so this stays UNKNOWN until someone records it.
    notes.append("Proof substrate (ProofOn): no field exists in ERP - UNKNOWN.")
    # Screen ruling is nowhere on the Sales Order either.
    notes.append("Screen ruling: no field exists in ERP - UNKNOWN, not defaulted.")

    job_name = (so.get("custom_job_name") or "").strip()
    if not job_name:
        items = so.get("items") or []
        job_name = (items[0].get("item_name") if items else "") or ""

    material_width = float(so.get("custom_material_width") or 0)
    r_width = float(so.get("custom_r_width") or 0)

    fields = {
        "OrderNo": so.get("name", ""),
        "Source": "Sales Order",
        "JobName": job_name,
        "BillingName": so.get("customer_name", "") or so.get("customer", ""),
        "ShipTo": _party(so.get("shipping_address_name", ""),
                        so.get("customer_name", "")),
        "ShipAddress": _clean_address(so.get("shipping_address", "")),
        "OrderDate": _fmt_date(so.get("transaction_date", "")),
        "DeliveryDate": _fmt_date(so.get("delivery_date", "")),
        "OrderType": _order_type(so),
        "PrintSide": (so.get("custom_printing_side") or "Reverse").upper(),
        "SubstrateRaw": substrate,
        "ProofOn": "",
        "ScreenRuling": "",
        "Colors": colors,
        "TotalCyl": declared,
        # geometry (already derived by the Sales Order itself)
        "FinalDia": so.get("custom_final_dia"),
        "MSDia": so.get("custom_ms_dia"),
        "CylCircum": so.get("custom_final_height"),
        "CylLength": so.get("custom_full_width"),
        "EngraveWidth": round(material_width + r_width, 2) or None,
        "AddWidth": so.get("custom_additional_width"),
        "BoreOD": so.get("custom_bore_od"),
        "KeywayWidth": so.get("custom_keyway_width"),
        "KeywayDepth": so.get("custom_keyway_depth"),
        "KeywayType": so.get("custom_keyway_type"),
        "Degrees": so.get("custom_degree"),
        # layout: repeats = lanes across, steps = repeats around (Sales Order maths)
        "DesignHeight": so.get("custom_design_hight"),
        "DesignWidth": so.get("custom_design_width"),
        "RepeatsAround": so.get("custom_steps"),
        "LanesAcross": so.get("custom_repeats"),
    }

    # Drop keys that carry no value so build_job() falls back cleanly.
    for key in ("EngraveWidth", "AddWidth"):
        if fields.get(key) in (None, "", 0, 0.0):
            fields.pop(key, None)

    return fields, notes


def build(so: dict, rules: dict | None = None) -> tuple[dict, list[str], dict]:
    rules = rules or pj.load_rules()
    fields, notes = sales_order_to_fields(so, rules)
    job = pj.build_job(fields, rules)
    return job, notes, fields


def write(job: dict, rules: dict, so: dict) -> Path:
    out = pj.write_outputs(job, rules)
    (out / f'{job["order_no"]}_erp_source.json').write_text(
        json.dumps(so, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    return out


def _main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = [a for a in argv[1:] if not a.startswith("-")]
    dry_run = "--dry-run" in argv
    if not args:
        print("usage: python build_from_erp.py <sales-order> [--dry-run]")
        return 2

    name = args[0]
    rules = pj.load_rules()
    client = FrappeClient()
    so = client.get_doc("Sales Order", name)

    job, notes, fields = build(so, rules)
    # One build, one verdict: verify the same job that would be written.
    check = verify(so, rules, job)

    print(f"Sales Order : {job['order_no']}")
    print(f"Job name    : {job['job_name']}")
    print(f"Customer    : {job['billing']}")
    print(f"Ship to     : {job['ship_to']}")
    print(f"Order type  : {fields['OrderType']}")
    print(f"Cylinders   : {len(job['colors'])} (declared {fields['TotalCyl']})")
    for c in job["colors"]:
        print(f"  CYL{c['seq']}  {c['name']:<12} {c['type']:<14} {c['abbrev']}")
    print(f"Geometry    : D{job['geometry']['final_dia']} mm, "
          f"circ {job['geometry']['circumference']} mm, "
          f"length {job['geometry']['cyl_length']} mm, "
          f"engrave {job['geometry']['engrave_width']} mm")
    print(f"Layout      : {job['layout']['lanes']} lane(s) x {job['layout']['repeats']} repeat(s)")
    print(f"Ruling      : {job['ruling'] or 'UNKNOWN'} LPI -> {job['rip_folder'] or 'UNKNOWN'}")

    if notes:
        print("\nIntake notes")
        for n in notes:
            print(f"  - {n}")

    if check["consistency"]:
        print("\nData inconsistencies")
        for problem in check["consistency"]:
            print(f"  - {problem}")

    blocking = bool(check["missing"] or check["color_problems"] or check["unresolved"])

    if blocking:
        print("\nBLOCKED - not a verified ticket, nothing written:")

        for field, element in check["missing"]:
            print(f"  - MISSING ERP FIELD {field} -> {element}")
        for problem in check["color_problems"]:
            print(f"  - COLOUR ROWS {problem}")

        labels = {
            "UNKNOWN": "no source at all",
            "POLICY": "shop policy, not recorded",
            "MACHINE": "engraver setting, not recorded",
            "UNCLASSIFIED": "not classified",
        }
        for status in ("UNKNOWN", "POLICY", "MACHINE", "UNCLASSIFIED"):
            rows = check["unresolved"].get(status)
            if not rows:
                continue
            print(f"\n  [{status}] {labels[status]}")
            for element, reason in rows:
                print(f"    - {element:<24} {reason}")

        print("\nResolve these at the source. No default will be substituted.")
        return 2

    if dry_run:
        print("\n--dry-run: verified, nothing written.")
        return 0

    out = write(job, rules, so)
    print(f"\nWrote {out}")
    print(pj.build_master_xml(job, rules))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
