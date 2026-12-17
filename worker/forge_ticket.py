"""Sidecar parameter ticket written next to the staged artwork.

For every Forge pass the worker drops one extra file into the inbox action
folder, next to the artwork:

    <pass id>__<source filename>      (the artwork, unchanged)
    <pass id>__ticket.xml             (the parameters, generated here)

It carries the job's Sales Order parameters so the processing station never
has to call ERPNext: no credentials on the station, no inbound port, and the
station can work offline. Nothing on the station side has to change for the
file to appear - a hot folder that only picks up artwork (``FP-*.pdf``) simply
ignores it.

Data-integrity rules enforced here (project AGENTS.md):
  * every value is copied from the Sales Order - never defaulted, never guessed
  * an empty / absent value is emitted empty with provenance="UNKNOWN" and is
    also listed in <unknown>, so a consumer can refuse instead of assume
  * if the Sales Order itself cannot be read, TicketError is raised and the
    pass fails loudly - no silent PDF-only fallback

Check fields (eye mark, tracker line, slitting mark, SR mark, monogram, auto
tone mark, coil no) are Frappe Check fields: 0 = unticked, 1 = ticked. They are
written as "0" / "1", never as booleans or guesses.
"""

from __future__ import annotations

from xml.sax.saxutils import escape, quoteattr

TICKET_SUFFIX = "ticket.xml"
TICKET_VERSION = "1"

# xml attribute -> Sales Order Check field
MARK_FIELDS = (
    ("eye", "custom_eye_mark"),
    ("tracker", "custom_tracker_line"),
    ("slitting", "custom_slitting_mark"),
    ("sr", "custom_sr_mark"),
    ("monogram", "custom_monogram"),
    ("auto_tone", "custom__auto_tone_mark"),
    ("coil_no", "custom_coil_no"),
)

# xml element -> Sales Order scalar field (text value)
SCALAR_FIELDS = (
    ("job_name", "custom_job_name"),
    ("jobtype", "custom_jobtype"),
    ("printing_side", "custom_printing_side"),
    ("print_on", "custom_print_on"),
    ("print_on_2", "custom_print_on_2"),
    ("ink_type", "custom_ink_type"),
    ("urgency", "custom_urgency"),
    ("web_direction", "custom_web_direction"),
    ("artwork_received_as", "custom_artwork_received_as"),
    ("proof_match_with", "custom_proof_match_with"),
)

# xml attribute on <size> -> Sales Order numeric field
SIZE_FIELDS = (
    ("design_height", "custom_design_hight"),
    ("design_width", "custom_design_width"),
    ("repeats", "custom_repeats"),
    ("steps", "custom_steps"),
    ("circum", "custom_final_height"),
    ("tmm", "custom_cylinder_tmm"),
    ("width", "custom_full_width"),
    ("material_width", "custom_material_width"),
    ("cylinder_diameter", "custom_cylinder_diameter"),
    ("final_dia", "custom_final_dia"),
    ("ms_dia", "custom_ms_dia"),
    ("single_tmm", "custom_single_tmm"),
    ("additional_width", "custom_additional_width"),
    ("r_width", "custom_r_width"),
    ("no_of_cylinders", "custom_no_of_cylinders"),
)

COLOR_TABLE = "custom_color_details"
COLOR_NAME_FIELD = "color_name"
COLOR_CYLINDER_FIELD = "cylinder_no"


class TicketError(RuntimeError):
    """The ticket could not be produced. The pass must fail, not fall back."""


def ticket_name(pass_name: str) -> str:
    """Inbox file name for a pass's sidecar ticket."""
    return f"{pass_name}__{TICKET_SUFFIX}"


def _text(value) -> str:
    """Frappe omits null fields in JSON; everything empty is 'not recorded'."""
    if value is None:
        return ""
    return str(value).strip()


def _scalar(so: dict, field: str, unknown: list) -> str:
    value = _text(so.get(field))
    if not value:
        unknown.append(field)
    return value


def build_ticket_xml(*, pass_name: str, job_name: str, sales_order_name: str,
                     so_doc: dict, source_filename: str, source_sha256: str,
                     source_size, action_code: str, action_label: str,
                     generated_on: str, worker_version: str) -> str:
    """Render the ticket as UTF-8 XML text. Pure function of its inputs."""
    if not pass_name:
        raise TicketError("cannot write a ticket without a Forge Pass id")
    if not isinstance(so_doc, dict) or not so_doc:
        raise TicketError(
            f"Sales Order {sales_order_name or '(none)'} could not be read - "
            "the ticket would be empty, so the pass is refused instead of "
            "sending the station a file with no parameters")

    unknown: list[str] = []
    out = ['<?xml version="1.0" encoding="UTF-8"?>']
    out.append(
        f"<ticket pass={quoteattr(pass_name)} job={quoteattr(job_name)} "
        f"sales_order={quoteattr(sales_order_name)} "
        f"action={quoteattr(action_code)} action_label={quoteattr(action_label)} "
        f"generated_on={quoteattr(generated_on)} "
        f"worker={quoteattr(worker_version)} ticket_version={quoteattr(TICKET_VERSION)}>")
    out.append("  <!-- values are copied from the Sales Order (SOURCE). Empty "
               "elements/attributes carry provenance=\"UNKNOWN\" and are listed "
               "in <unknown>. Nothing is defaulted. -->")
    out.append(f"  <source filename={quoteattr(source_filename)} "
               f"sha256={quoteattr(source_sha256 or '')} "
               f"size={quoteattr(str(source_size or ''))}/>")

    for tag, field in SCALAR_FIELDS:
        value = _scalar(so_doc, field, unknown)
        if value:
            out.append(f"  <{tag}>{escape(value)}</{tag}>")
        else:
            out.append(f'  <{tag} provenance="UNKNOWN"/>')

    marks = []
    for attr, field in MARK_FIELDS:
        raw = so_doc.get(field)
        if raw is None or raw == "":
            unknown.append(field)
            marks.append(f"{attr}=\"UNKNOWN\"")
        else:
            marks.append(f"{attr}=\"{1 if _truthy(raw) else 0}\"")
    out.append("  <marks " + " ".join(marks) + "/>")

    size_attrs = []
    for attr, field in SIZE_FIELDS:
        value = _text(so_doc.get(field))
        if not value:
            unknown.append(field)
            size_attrs.append(f'{attr}="UNKNOWN"')
        else:
            size_attrs.append(f"{attr}={quoteattr(value)}")
    out.append("  <size " + " ".join(size_attrs) + "/>")

    rows = so_doc.get(COLOR_TABLE) or []
    seps = []
    for row in rows:
        color = _text(row.get(COLOR_NAME_FIELD))
        cylinder = _text(row.get(COLOR_CYLINDER_FIELD))
        if not color and not cylinder:
            continue
        if not color:
            unknown.append(f"{COLOR_TABLE}.color_name")
            color = "UNKNOWN"
        if not cylinder:
            unknown.append(f"{COLOR_TABLE}.cylinder_no")
            cylinder = "UNKNOWN"
        seps.append(f"    <sep cylinder={quoteattr(cylinder)} color={quoteattr(color)}/>")
    if seps:
        out.append(f'  <separations count="{len(seps)}">')
        out.extend(seps)
        out.append("  </separations>")
    else:
        unknown.append(COLOR_TABLE)
        out.append('  <separations count="0" provenance="UNKNOWN"/>')

    if unknown:
        out.append("  <unknown>" + escape(", ".join(unknown)) + "</unknown>")
    else:
        out.append('  <unknown/>')
    out.append("</ticket>")
    return "\n".join(out) + "\n"


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def sales_order_for_job(erp, job_name: str) -> tuple[str, dict]:
    """Return (sales_order_name, sales_order_doc) for a Gravure Job.

    Raises TicketError when the job or its Sales Order cannot be read - the
    caller must fail the pass rather than send an empty ticket.
    """
    if not job_name:
        raise TicketError("Forge Pass has no Gravure Job linked, so no Sales Order "
                          "parameters can be read")
    try:
        job = erp.get_doc("Gravure Job", job_name)
    except Exception as exc:  # noqa: BLE001 - surfaced as a ticket failure
        raise TicketError(f"could not read Gravure Job {job_name}: {exc}") from exc
    so_name = _text((job or {}).get("sales_order"))
    if not so_name:
        raise TicketError(f"Gravure Job {job_name} has no Sales Order linked")
    try:
        so_doc = erp.get_doc("Sales Order", so_name)
    except Exception as exc:  # noqa: BLE001
        raise TicketError(f"could not read Sales Order {so_name}: {exc}") from exc
    return so_name, so_doc or {}
