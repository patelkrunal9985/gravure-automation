"""The job spec the Forge processing station needs.

The worker stages a file into the Forge inbox and writes this spec next to it.
The station reads the spec instead of talking to ERPNext, so no ERP
credentials ever reach the Automation Engine box.

The same builder is used by the station bridge when it finds a staged file
without a spec (for example while the worker container still runs an older
build). Both sides therefore always produce the same spec.

Only values that really exist in ERPNext are put in. A missing design size
stays missing, so the station refuses the file with a clear message instead of
scaling the artwork to a size nobody asked for.

The repeat the station has to reach is the design tile:

    design_width  x design_height

which the sales order repeats `repeats` times across and `steps` times around
the cylinder. The two cross checks below are the shop's own rules (see
engine/verify_sales_order.py); they are reported, not corrected.

The cylinder panel that is engraved is:

    material_width  x  circumference

where the circumference is pi x the cylinder diameter. The panel is the tile
repeated `repeats` x `steps` times, so the station can lay it out.

The separations come from the Sales Order (`custom_color_details`): one row
per cylinder, with the ink name and the cylinder number. The station needs
them to build one plate per cylinder.
"""

from __future__ import annotations

SPEC_VERSION = 2

# The colour rows of the Sales Order.
COLOR_TABLE = "custom_color_details"
COLOR_NAME_FIELD = "color_name"
COLOR_CYLINDER_FIELD = "cylinder_no"


def _f(row, key):
    """Float from a doc field, or None. Never guesses a missing value."""
    value = (row or {}).get(key)
    if value is None or value == "":
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out in (float("inf"), float("-inf")):
        return None
    return out


def _s(row, key, default=""):
    value = (row or {}).get(key)
    if value is None:
        return default
    return str(value).strip()


def _separations(so):
    """The colour rows of the Sales Order: one entry per cylinder.

    Every row with a colour name is kept, in cylinder order. Rows the shop
    left empty are skipped. A row without a cylinder number keeps None as the
    cylinder so the station can refuse it instead of guessing an order.
    """
    rows = (so or {}).get(COLOR_TABLE) or []
    out = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        color = _s(row, COLOR_NAME_FIELD)
        cylinder_raw = row.get(COLOR_CYLINDER_FIELD)
        if not color:
            continue
        cylinder = None
        if cylinder_raw not in (None, ""):
            try:
                cylinder = int(float(cylinder_raw))
            except (TypeError, ValueError):
                cylinder = None
        out.append({"cylinder": cylinder, "color": color, "row": index + 1})
    out.sort(key=lambda item: (
        item["cylinder"] is None,
        item["cylinder"] if item["cylinder"] is not None else 0,
        item["row"],
    ))
    return out


def _orphan_color_rows(so):
    """Colour rows that carry a cylinder number but no colour name."""
    rows = (so or {}).get(COLOR_TABLE) or []
    out = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        if _s(row, COLOR_NAME_FIELD):
            continue
        if row.get(COLOR_CYLINDER_FIELD) not in (None, ""):
            out.append(index + 1)
    return out


def build_job_spec(*, pass_id, action_code, action_label, output_suffix,
                   result_state, job, filename, sha256, size,
                   generated_on="", sales_order=None) -> dict:
    """Builds the job spec of one Forge Pass.

    `sales_order` is the Sales Order document of the job (optional so an old
    caller or a test without the document still gets a valid spec). It brings
    the separations (the colour rows), the circumference and the number of
    cylinders.
    """
    design_w = _f(job, "design_width")
    design_h = _f(job, "design_height")
    repeats = _f(job, "repeats")
    steps = _f(job, "steps")
    material_w = _f(job, "material_width")
    cylinder_d = _f(job, "cylinder_diameter")
    full_w = _f(job, "full_width")

    so = sales_order if isinstance(sales_order, dict) else {}
    so_name = _s(so, "name")
    circumference = _f(so, "custom_final_height")
    if circumference is None and cylinder_d is not None:
        circumference = round(3.1416 * cylinder_d, 3)
    additional_w = _f(so, "custom_additional_width")
    if additional_w is None and None not in (full_w, material_w):
        additional_w = round(full_w - material_w, 3)
    no_of_cylinders = _f(so, "custom_no_of_cylinders")
    if no_of_cylinders is None:
        no_of_cylinders = _f(job, "no_of_cylinders")
    separations = _separations(so)

    checks = []
    tol = 0.5
    if None not in (design_w, repeats, material_w) and repeats:
        if abs(design_w * repeats - material_w) > tol:
            checks.append(
                f"material width {material_w:g} mm does not match design width "
                f"{design_w:g} mm x {repeats:g} repeat(s)")
    if None not in (design_h, steps, circumference) and steps and circumference:
        if abs(design_h * steps - circumference) > tol:
            checks.append(
                f"the design tile repeated {steps:g} time(s) around is "
                f"{design_h * steps:g} mm, but the cylinder circumference is "
                f"{circumference:g} mm")
    if circumference is not None and cylinder_d is not None and cylinder_d > 0:
        from_diameter = 3.1416 * cylinder_d
        if abs(circumference - from_diameter) > tol:
            checks.append(
                f"the circumference {circumference:g} mm is not pi x the cylinder "
                f"diameter {cylinder_d:g} mm ({from_diameter:.3f} mm)")
    for label, value in (("repeats", repeats), ("steps", steps)):
        if value is not None and (value < 1 or abs(value - round(value)) > 1e-6):
            checks.append(
                f"{label} {value:g} is not a whole number of tiles; the panel "
                f"cannot be laid out with it")
    for row_no in _orphan_color_rows(so):
        checks.append(
            f"colour row {row_no} has a cylinder number but no colour name")
    for sep in separations:
        if sep["cylinder"] is None:
            checks.append(
                f"colour row {sep['row']} ({sep['color']}) has no cylinder number")
    if so_name and not separations:
        checks.append(
            "the sales order has no colour rows, so the station cannot build "
            "one plate per cylinder and keeps the artwork as one page")
    if no_of_cylinders is not None and separations:
        if int(round(no_of_cylinders)) != len(separations):
            checks.append(
                f"the sales order says {no_of_cylinders:g} cylinder(s) but has "
                f"{len(separations)} colour row(s)")

    return {
        "spec_version": SPEC_VERSION,
        "pass_id": pass_id,
        "action_code": action_code,
        "action_label": action_label,
        "output_suffix": output_suffix or "",
        "result_state": result_state or "Converted",
        "job": _s(job, "name"),
        "job_name": _s(job, "job_name"),
        "customer": _s(job, "customer"),
        "job_type": _s(job, "job_type"),
        "sales_order": so_name,
        "source_filename": filename or "",
        "source_sha256": sha256 or "",
        "source_size": size or 0,
        "design_width_mm": design_w,
        "design_height_mm": design_h,
        "repeats": repeats,
        "steps": steps,
        "cylinder_diameter_mm": cylinder_d,
        "circumference_mm": circumference,
        "full_width_mm": full_w,
        "material_width_mm": material_w,
        "additional_width_mm": additional_w,
        "panel_width_mm": material_w,
        "panel_height_mm": circumference,
        "no_of_cylinders": no_of_cylinders,
        "separations": separations,
        "print_on": _s(job, "print_on"),
        "printing_side": _s(job, "printing_side"),
        "target_width_mm": design_w,
        "target_height_mm": design_h,
        "target_source": "design_width/design_height",
        "job_checks": checks,
        "generated_on": generated_on,
    }
