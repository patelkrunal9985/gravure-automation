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
"""

from __future__ import annotations

SPEC_VERSION = 1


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


def build_job_spec(*, pass_id, action_code, action_label, output_suffix,
                   result_state, job, filename, sha256, size,
                   generated_on="") -> dict:
    """Builds the job spec of one Forge Pass."""
    design_w = _f(job, "design_width")
    design_h = _f(job, "design_height")
    repeats = _f(job, "repeats")
    steps = _f(job, "steps")
    material_w = _f(job, "material_width")
    cylinder_d = _f(job, "cylinder_diameter")
    full_w = _f(job, "full_width")

    checks = []
    tol = 0.5
    if None not in (design_w, repeats, material_w) and repeats:
        if abs(design_w * repeats - material_w) > tol:
            checks.append(
                f"material width {material_w:g} mm does not match design width "
                f"{design_w:g} mm x {repeats:g} repeat(s)")
    if None not in (design_h, steps, cylinder_d) and steps and cylinder_d:
        circumference = 3.1416 * cylinder_d
        if abs(design_h * steps - circumference) > tol:
            checks.append(
                f"the design tile repeated {steps:g} time(s) around is "
                f"{design_h * steps:g} mm, but the cylinder circumference is "
                f"{circumference:g} mm")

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
        "source_filename": filename or "",
        "source_sha256": sha256 or "",
        "source_size": size or 0,
        "design_width_mm": design_w,
        "design_height_mm": design_h,
        "repeats": repeats,
        "steps": steps,
        "cylinder_diameter_mm": cylinder_d,
        "full_width_mm": full_w,
        "material_width_mm": material_w,
        "print_on": _s(job, "print_on"),
        "printing_side": _s(job, "printing_side"),
        "target_width_mm": design_w,
        "target_height_mm": design_h,
        "target_source": "design_width/design_height",
        "job_checks": checks,
        "generated_on": generated_on,
    }
