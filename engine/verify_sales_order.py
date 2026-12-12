"""Verify a Sales Order before anything is built from it.

Rule: no guessing. Every value in a ticket is either present in ERP, produced by
a documented rule with real inputs, or UNKNOWN. This module answers four
questions:

    1. Is every REQUIRED value actually present in ERP?
    2. Is the data internally consistent with its own formulas?
    3. Which ticket values have no source at all?
    4. Which of those are machine settings vs shop policy vs true gaps?

    python verify_sales_order.py KG2627070283

Exit code 0 = READY, 2 = BLOCKED, 1 = error.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import parse_jobcard as pj  # noqa: E402
from erp_client import FrappeClient  # noqa: E402

# ERP fields the ticket absolutely needs, with the element they feed.
REQUIRED: list[tuple[str, str]] = [
    ("name", "JobNumber"),
    ("custom_job_name", "JobName"),
    ("customer_name", "CustomerName"),
    ("shipping_address_name", "ShipToCustomer"),
    ("shipping_address", "ShipToAddress"),
    ("transaction_date", "OrderDate"),
    ("delivery_date", "DeliveryDate"),
    ("custom_jobtype", "job family (drives order type)"),
    ("custom_printing_side", "PrintSide / MirrorRequired"),
    ("custom_print_on", "Substrate"),
    ("custom_no_of_cylinders", "TotalCylinders"),
    ("custom_design_width", "DesignWidthMM"),
    ("custom_design_hight", "DesignHeightMM"),
    ("custom_steps", "RepeatsAround"),
    ("custom_repeats", "LanesAcross"),
    ("custom_final_height", "CylinderCircumferenceMM"),
    ("custom_final_dia", "CylinderDiameterMM"),
    ("custom_ms_dia", "MSDiameterMM"),
    ("custom_full_width", "CylinderLengthMM"),
    ("custom_material_width", "EngraveWidthMM"),
    ("custom_bore_od", "BoreODMM"),
    ("custom_keyway_type", "KeywayType"),
    ("custom_keyway_width", "KeywayWidthMM"),
    ("custom_keyway_depth", "KeywayDepthMM"),
    ("custom_degree", "KeywayAngleDeg"),
]

TOL = 0.5      # mm, rounding tolerance on the Sales Order's own maths
TOL_DIA = 0.05

STATUS_LABEL = {
    "UNKNOWN": "no source at all",
    "POLICY": "shop policy, not recorded",
    "MACHINE": "engraver setting, not recorded",
    "UNCLASSIFIED": "not classified by the builder",
}


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def consistency(so: dict) -> list[str]:
    """The Sales Order calculates these itself; disagreement means the record
    was edited by hand and no longer means what it says."""
    problems: list[str] = []

    design_h = _num(so.get("custom_design_hight"))
    steps = _num(so.get("custom_steps"))
    final_h = _num(so.get("custom_final_height"))
    if None not in (design_h, steps, final_h) and steps:
        if abs(design_h * steps - final_h) > TOL:
            problems.append(
                f"final_height {final_h:g} != design_hight {design_h:g} x steps {steps:g}"
            )

    design_w = _num(so.get("custom_design_width"))
    repeats = _num(so.get("custom_repeats"))
    material_w = _num(so.get("custom_material_width"))
    if None not in (design_w, repeats, material_w) and repeats:
        if abs(design_w * repeats - material_w) > TOL:
            problems.append(
                f"material_width {material_w:g} != design_width {design_w:g} x repeats {repeats:g}"
            )

    r_width = _num(so.get("custom_r_width")) or 0.0
    add_width = _num(so.get("custom_additional_width")) or 0.0
    full_w = _num(so.get("custom_full_width"))
    if None not in (material_w, full_w):
        if abs(material_w + r_width + add_width - full_w) > TOL:
            problems.append(
                f"full_width {full_w:g} != material {material_w:g} + r_width {r_width:g} "
                f"+ additional {add_width:g}"
            )

    pie = _num(so.get("custom_pie_value")) or 3.1416
    final_dia = _num(so.get("custom_final_dia"))
    if None not in (final_h, final_dia) and final_h:
        if abs(final_h / pie - final_dia) > TOL_DIA:
            problems.append(
                f"final_dia {final_dia:g} != final_height {final_h:g} / pie {pie:g}"
            )

    ms_dia = _num(so.get("custom_ms_dia"))
    if None not in (final_dia, ms_dia, final_h) and final_h:
        wall = 0.20 if final_h < 850 else 0.25
        if abs(final_dia - wall - ms_dia) > TOL_DIA:
            problems.append(
                f"ms_dia {ms_dia:g} != final_dia {final_dia:g} minus wall {wall:g}"
            )

    return problems


def verify(so: dict, rules: dict | None = None, job: dict | None = None) -> dict:
    rules = rules or pj.load_rules()
    job = job or pj.build_job(_fields(so), rules)

    missing = [
        (field, element)
        for field, element in REQUIRED
        if so.get(field) in (None, "")
    ]

    colors = so.get("custom_color_details") or []
    color_problems: list[str] = []
    if not colors:
        color_problems.append("no Color Details rows")
    seen = set()
    for row in colors:
        idx = row.get("idx")
        if not (row.get("color_name") or "").strip():
            color_problems.append(f"row {idx}: color_name is empty")
        cyl = row.get("cylinder_no")
        if cyl in (None, 0, ""):
            color_problems.append(f"row {idx}: cylinder_no is empty")
        elif cyl in seen:
            color_problems.append(f"row {idx}: cylinder_no {cyl} is duplicated")
        else:
            seen.add(cyl)

    declared = _num(so.get("custom_no_of_cylinders"))
    if declared is not None and declared != len(colors):
        color_problems.append(
            f"custom_no_of_cylinders={declared:g} but {len(colors)} Color Details rows"
        )

    prov = job.get("provenance") or {}
    unresolved = job.get("unresolved") or []
    grouped: dict[str, list[tuple[str, str]]] = {}
    for element in unresolved:
        meta = prov.get(element) or {}
        status = meta.get("status", "UNKNOWN")
        reason = meta.get("reason") or meta.get("rule") or "no source"
        grouped.setdefault(status, []).append((element, reason))

    return {
        "ok": not (missing or color_problems or unresolved),
        "erp_data_complete": not (missing or color_problems),
        "missing": missing,
        "color_problems": color_problems,
        "consistency": consistency(so),
        "unresolved": grouped,
        "unresolved_count": len(unresolved),
        "colors": len(colors),
        "declared_cylinders": so.get("custom_no_of_cylinders"),
        "job": job,
    }


def _fields(so: dict) -> dict:
    """Reuse the ERP adapter's mapping so there is exactly one field map."""
    from build_from_erp import sales_order_to_fields
    fields, _ = sales_order_to_fields(so, pj.load_rules())
    return fields


def report(order: str, so: dict, rules: dict | None = None) -> int:
    result = verify(so, rules)
    job = result["job"]

    print(f"Sales Order {order}  |  {so.get('custom_job_name')!r}  |  "
          f"{so.get('customer_name')!r}")
    print(f"Color Details rows : {result['colors']}  "
          f"(declared {result['declared_cylinders']})")
    print()

    if result["missing"]:
        print("BLOCKED - required values absent from ERP:")
        for field, element in result["missing"]:
            print(f"  - {field:<28} -> {element}")
    else:
        print("Required ERP values : all present.")

    if result["color_problems"]:
        print("\nBLOCKED - Color Details:")
        for problem in result["color_problems"]:
            print(f"  - {problem}")

    if result["consistency"]:
        print("\nData inconsistencies (the order disagrees with its own formulas):")
        for problem in result["consistency"]:
            print(f"  - {problem}")

    if result["unresolved"]:
        print(f"\nBLOCKED - {result['unresolved_count']} ticket value(s) have no verified source:")
        for status in ("UNKNOWN", "POLICY", "MACHINE", "UNCLASSIFIED"):
            rows = result["unresolved"].get(status)
            if not rows:
                continue
            print(f"\n  [{status}] {STATUS_LABEL.get(status, status)}")
            for element, reason in rows:
                print(f"    - {element:<24} {reason}")

    print()
    print(f"Ticket values from ERP/derived : "
          f"{len(job.get('provenance') or {}) - result['unresolved_count']} "
          f"of {len(job.get('provenance') or {})}")
    print("READY" if result["ok"] else "NOT READY - no ticket will be written")
    return 0 if result["ok"] else 2


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) < 2:
        print("usage: python verify_sales_order.py <sales-order>")
        return 1
    client = FrappeClient()
    so = client.get_doc("Sales Order", argv[1])
    return report(argv[1], so)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
