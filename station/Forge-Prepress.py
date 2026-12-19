#!/usr/bin/env python3
"""Forge prepress core.

Takes one artwork file (PDF, or a CDR that the station has already turned into
a PDF) and the job spec that the Forge worker wrote next to it, and produces a
print-ready PDF:

  * the artwork is scaled so that ONE design repeat is exactly the size the
    sales order asks for (design_width x design_height in mm),
  * the page boxes are set: TrimBox = the design repeat, BleedBox = trim plus
    the profile bleed, MediaBox = bleed plus a safety margin,
  * a machine readable report is written so every decision is auditable.

The input is never modified. The output is a new file.

    python Forge-Prepress.py --input FILE --job-spec FILE --output FILE
                             [--profiles FILE] [--report FILE] [--check]

Exit codes: 0 = ok, 1 = warning, 2 = error.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import math
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import RectangleObject
except ImportError as exc:  # pragma: no cover - depends on the box
    raise SystemExit(f"pypdf is required on the station: {exc}")

MM_TO_PT = 72.0 / 25.4
PT_TO_MM = 25.4 / 72.0
TOOL = "forge-prepress"
TOOL_VERSION = 2

EXIT_OK = 0
EXIT_WARNING = 1
EXIT_ERROR = 2

# A print artwork can easily be a gigabyte. pypdf's default limits (75 MB
# per stream and 75 MB of decompressed data) are meant for documents that
# arrive over the internet and would refuse a normal Illustrator file. They
# are raised here so a big file is processed at all. The prepress itself
# never parses a big content stream, so the raised limits do not turn into a
# big memory use: the stream bytes are copied, not rebuilt.
BIG_FILE_LIMITS = {
    "maximum_declared_stream_length": 8 * 1024 * 1024 * 1024,
    "array_based_stream_maximum_output_length": 8 * 1024 * 1024 * 1024,
    "zlib_maximum_output_length": 8 * 1024 * 1024 * 1024,
    "lzw_maximum_output_length": 8 * 1024 * 1024 * 1024,
    "run_length_maximum_output_length": 8 * 1024 * 1024 * 1024,
    "jbig2_maximum_output_length": 8 * 1024 * 1024 * 1024,
    "image_maximum_buffer_size": 8 * 1024 * 1024 * 1024,
    "stream_decoding_work_maximum_length": 16 * 1024 * 1024 * 1024,
}

# The content stream is only walked when it is small enough to parse in a
# moment. A bigger one is left untouched and the images are collected from
# the resource dictionaries instead.
CONTENT_WALK_LIMIT = 8 * 1024 * 1024


def _apply_big_file_limits() -> Any:
    """Raise the pypdf limits so a gigabyte artwork is not refused."""
    try:
        from pypdf._configuration import apply_configuration
    except Exception:  # pragma: no cover - depends on the pypdf version
        return contextlib.nullcontext()
    return apply_configuration(**BIG_FILE_LIMITS)

# pypdf complains about files whose trailer size does not match the number of
# objects. That is a note about the source file, not a failure, and it must
# not end up on stderr: the Automation Engine task treats stderr as an error.
SOURCE_WARNINGS: list[str] = []


class _WarningCollector(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            SOURCE_WARNINGS.append(record.getMessage())
        except Exception:
            pass


def _capture_pypdf_warnings() -> None:
    logger = logging.getLogger("pypdf")
    logger.setLevel(logging.WARNING)
    logger.propagate = False
    for handler in logger.handlers:
        if isinstance(handler, _WarningCollector):
            return
    logger.addHandler(_WarningCollector())


_capture_pypdf_warnings()


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def mm(value: Any) -> float | None:
    """Best effort float, or None."""
    if value is None or value == "":
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return out


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class Box:
    left: float
    bottom: float
    right: float
    top: float

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.top - self.bottom

    def as_mm(self) -> dict[str, float]:
        return {
            "left": round(self.left * PT_TO_MM, 3),
            "bottom": round(self.bottom * PT_TO_MM, 3),
            "right": round(self.right * PT_TO_MM, 3),
            "top": round(self.top * PT_TO_MM, 3),
            "width": round(self.width * PT_TO_MM, 3),
            "height": round(self.height * PT_TO_MM, 3),
        }


def _box_from(page: Any, name: str) -> Box | None:
    try:
        raw = getattr(page, name)
    except Exception:
        return None
    if raw is None:
        return None
    try:
        left, bottom, right, top = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
    except Exception:
        return None
    if right <= left or top <= bottom:
        return None
    return Box(left, bottom, right, top)


# ---------------------------------------------------------------------------
# profile resolution
# ---------------------------------------------------------------------------


def normalise(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def substrate_class(print_on: Any, mapping: dict[str, Any]) -> str:
    """Map the sales order's substrate wording onto a profile class."""
    text = str(print_on or "").strip().lower()
    if not text:
        return ""
    for key, value in (mapping or {}).items():
        if key in text:
            return str(value)
    return text


def resolve_profile(profiles: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Merge defaults with the first matching override (later overrides win).

    Every value the prepress works with is carried over from the defaults,
    so a new key in `profiles.json` is picked up without a change here. The
    keys below are the ones the prepress reads; the rest of the defaults
    (the notes, the preferred dpi, the total ink limit) are passed through
    as they are, so the report shows the whole profile that was in use.
    """
    defaults = dict(profiles.get("defaults") or {})
    resolved: dict[str, Any] = dict(defaults)
    resolved.update({
        "bleed_mm": mm(defaults.get("bleed_mm")) or 0.0,
        "trap_profile": defaults.get("trap_profile") or "gravure_standard",
        "sep_order": list(defaults.get("sep_order") or ["C", "M", "Y", "K"]),
        "output_dpi": mm(defaults.get("output_dpi")) or 200.0,
        "safety_margin_mm": mm(defaults.get("safety_margin_mm")) or 0.0,
        "design_box_source": defaults.get("design_box_source") or "trim",
        "min_effective_dpi": mm(defaults.get("min_effective_dpi")) or 0.0,
        "min_stroke_mm": mm(defaults.get("min_stroke_mm")) or 0.0,
        "min_text_pt": mm(defaults.get("min_text_pt")) or 0.0,
        "max_source_mb": mm(defaults.get("max_source_mb")) or 0.0,
        "matched_overrides": [],
    })

    match_values = {
        "customer": normalise(context.get("customer")),
        "substrate": normalise(context.get("substrate")),
        "press": normalise(context.get("press")),
        "job_type": normalise(context.get("job_type")),
    }

    for override in profiles.get("overrides") or []:
        conditions = override.get("match") or {}
        if not conditions:
            continue
        matched = True
        for key, wanted in conditions.items():
            if normalise(match_values.get(key)) != normalise(wanted):
                matched = False
                break
        if not matched:
            continue
        for key, value in override.items():
            if key == "match":
                continue
            resolved[key] = value
        resolved["matched_overrides"].append(dict(conditions))

    # trap distance comes from the trap preset table
    trap_presets = profiles.get("trap_presets") or {}
    preset = trap_presets.get(resolved.get("trap_profile")) or {}
    resolved["trap_distance_mm"] = mm(preset.get("distance_mm"))
    resolved["trap_note"] = preset.get("note")
    return resolved


# ---------------------------------------------------------------------------
# effective resolution check
# ---------------------------------------------------------------------------


def _mat_mul(m: tuple[float, ...], n: tuple[float, ...]) -> tuple[float, ...]:
    a1, b1, c1, d1, e1, f1 = m
    a2, b2, c2, d2, e2, f2 = n
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def _content_size(page: Any) -> int | None:
    """The size of the page content stream as it is stored in the file.

    The size is taken from the stream data that was already read, nothing is
    decompressed, so this stays cheap even for a gigabyte file. None means
    "unknown".
    """
    from pypdf.generic import ArrayObject, IndirectObject

    try:
        contents = page.get("/Contents")
        if contents is None:
            return 0
        resolved = contents.get_object() if isinstance(contents, IndirectObject) else contents
        streams = list(resolved) if isinstance(resolved, ArrayObject) else [resolved]
        total = 0
        for item in streams:
            try:
                stream = item.get_object() if isinstance(item, IndirectObject) else item
                data = getattr(stream, "_data", None)
                if data:
                    total += len(data)
                    continue
                length = stream.get("/Length")
                total += int(length) if length is not None else 0
            except Exception:
                continue
        return total
    except Exception:
        return None


def _apply_page_transform(
    page: Any,
    ctm: tuple[float, float, float, float, float, float],
) -> None:
    """Scale and move the page content without rewriting the content stream.

    pypdf's own add_transformation parses the whole content stream into
    operators and writes it back. An Illustrator file can carry an 80 MB
    content stream and pypdf refuses to build one that big, which made the
    pass fail with LimitReachedError.

    The same result is reached by putting a small stream with the `cm`
    operator in front of the original content and a `Q` behind it, so the
    original bytes are never read into memory and never rewritten.
    """
    from pypdf.generic import ArrayObject, DecodedStreamObject, IndirectObject, NameObject

    writer = page.pdf
    contents = page.get("/Contents")
    refs: list[Any] = []
    if contents is not None:
        try:
            resolved = contents.get_object() if isinstance(contents, IndirectObject) else contents
        except Exception:
            resolved = None
        if isinstance(resolved, ArrayObject):
            refs = list(resolved)
        elif resolved is not None:
            refs = [contents]

    matrix = b" ".join(f"{float(v):.10g}".encode("ascii") for v in ctm)
    prefix = DecodedStreamObject()
    prefix.set_data(b"q " + matrix + b" cm \n")
    suffix = DecodedStreamObject()
    suffix.set_data(b"\nQ\n")

    page[NameObject("/Contents")] = ArrayObject([
        writer._add_object(prefix),
        *refs,
        writer._add_object(suffix),
    ])


def _pdfx_xmp(output_intent_name: str, title: str, stamp: str) -> str:
    """The XMP packet that identifies the file as PDF/X-4.

    The date is the date of the source artwork, not the date of the run: the
    same input has to give byte for byte the same output, otherwise a second
    run of the same pass would be refused as a different file.
    """
    return (
        '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Forge prepress">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:pdfxid="http://www.npes.org/pdfx/ns/id/"\n'
        '    xmlns:dc="http://purl.org/dc/elements/1.1/"\n'
        '    xmlns:xmp="http://ns.adobe.com/xap/1.0/"\n'
        '    xmlns:pdf="http://ns.adobe.com/pdf/1.3/">\n'
        '   <pdfxid:GTS_PDFXVersion>PDF/X-4</pdfxid:GTS_PDFXVersion>\n'
        '   <pdfxid:GTS_PDFXConformance>PDF/X-4</pdfxid:GTS_PDFXConformance>\n'
        '   <pdfxid:GTS_PDFXCreator>Forge prepress</pdfxid:GTS_PDFXCreator>\n'
        '   <dc:format>application/pdf</dc:format>\n'
        f'   <dc:title><rdf:Alt><rdf:li xml:lang="x-default">{title}</rdf:li></rdf:Alt></dc:title>\n'
        '   <xmp:CreatorTool>Forge prepress</xmp:CreatorTool>\n'
        '   <xmp:CreateDate>' + stamp + '</xmp:CreateDate>\n'
        '   <xmp:ModifyDate>' + stamp + '</xmp:ModifyDate>\n'
        f'   <pdf:Producer>Forge prepress ({output_intent_name})</pdf:Producer>\n'
        '  </rdf:Description>\n'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>\n'
        '<?xpacket end="w"?>\n'
    )


def _apply_output_intent(writer: Any, profile: dict[str, Any], title: str,
                         stamp: str) -> dict[str, Any]:
    """Embeds the output intent (the ICC of the print condition).

    The cylinder maker works on a characterised press, so the file has to
    carry the profile of that press. The default is the FOGRA51 coated
    profile that ships with the Esko colour management data; the shop's own
    profile replaces it in the profile file.
    """
    intent = profile.get("output_intent") or {}
    if not isinstance(intent, dict):
        return {}
    name = str(intent.get("name") or "")
    icc_path = str(intent.get("icc_path") or "")
    if not name or not icc_path:
        return {}
    path = Path(icc_path)
    if not path.is_file():
        return {"name": name, "embedded": False,
                "reason": f"the ICC file is not there: {icc_path}"}
    try:
        data = path.read_bytes()
    except OSError as exc:
        return {"name": name, "embedded": False, "reason": str(exc)}

    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                                NameObject, NumberObject, TextStringObject)

    icc = DecodedStreamObject()
    icc.set_data(data)
    icc[NameObject("/N")] = NumberObject(4)
    profile_ref = writer._add_object(icc)

    output_intent = DictionaryObject({
        NameObject("/Type"): NameObject("/OutputIntent"),
        NameObject("/S"): NameObject("/GTS_PDFX"),
        NameObject("/OutputConditionIdentifier"): TextStringObject(name),
        NameObject("/OutputCondition"): TextStringObject(name),
        NameObject("/Info"): TextStringObject(name),
        NameObject("/RegistryName"): TextStringObject("http://www.color.org"),
        NameObject("/DestOutputProfile"): profile_ref,
    })
    writer.root_object[NameObject("/OutputIntents")] = ArrayObject(
        [writer._add_object(output_intent)])

    metadata = DecodedStreamObject()
    metadata.set_data(_pdfx_xmp(name, title, stamp).encode("utf-8"))
    metadata[NameObject("/Type")] = NameObject("/Metadata")
    metadata[NameObject("/Subtype")] = NameObject("/XML")
    writer.root_object[NameObject("/Metadata")] = writer._add_object(metadata)

    return {"name": name, "embedded": True, "icc_path": icc_path,
            "icc_bytes": len(data), "standard": "PDF/X-4"}


def analyse_page(page: Any, page_scale: float, min_stroke_mm: float = 0.0,
                 min_text_pt: float = 0.0) -> dict[str, Any]:
    """What the content of a page says about the printing.

    The content stream is walked once:

    * every image XObject is measured, so the effective resolution after our
      own scaling can be reported honestly. Form XObjects are opened and
      walked as well, because Illustrator artwork keeps its images there;
    * every stroke and every filled rectangle is measured, so a line that is
      thinner than the engraving stylus can be reported;
    * every text size is measured, so small type can be reported.

    A file whose content stream is too big to parse is not skipped: the image
    XObjects are then collected from the resource dictionaries, which gives an
    approximate placement but still shows the resolution of the artwork. The
    stroke and text measurements are then not possible and are reported as
    "not checked".
    """
    images: list[dict[str, Any]] = []
    strokes = {"count": 0, "min_mm": None, "below_limit": 0, "hairlines": 0}
    paths = {"count": 0}
    text = {"count": 0, "min_pt": None, "below_limit": 0}
    checked = True

    try:
        resources = page.get("/Resources")
        resources = resources.get_object() if resources is not None else {}
    except Exception:
        return {"images": images, "strokes": strokes, "paths": paths,
                "text": text, "checked": False}

    def xobjects_of(res: Any) -> dict[str, Any]:
        try:
            xobjects = res.get("/XObject") if hasattr(res, "get") else None
            return xobjects.get_object() if xobjects is not None else {}
        except Exception:
            return {}

    def record(xobj: Any, label: str, ctm: tuple[float, ...], approximate: bool = False) -> None:
        px_w = float(xobj.get("/Width") or 0)
        px_h = float(xobj.get("/Height") or 0)
        if px_w <= 0 or px_h <= 0:
            return
        placed_w = math.hypot(ctm[0], ctm[1]) * page_scale
        placed_h = math.hypot(ctm[2], ctm[3]) * page_scale
        dpi_x = px_w / (placed_w / 72.0) if placed_w > 0 else 0.0
        dpi_y = px_h / (placed_h / 72.0) if placed_h > 0 else 0.0
        entry = {
            "xobject": label,
            "pixels": [int(px_w), int(px_h)],
            "placed_mm": [
                round(placed_w * PT_TO_MM, 2),
                round(placed_h * PT_TO_MM, 2),
            ],
            "effective_dpi": [round(dpi_x, 1), round(dpi_y, 1)],
        }
        if approximate:
            entry["placement_approximated"] = True
        images.append(entry)

    def scan_resources(res: Any, depth: int, seen: set[int], label: str) -> None:
        """Collect the images from the resource dictionaries.

        The placement of an image is unknown when the content stream cannot
        be walked, so the image is assumed to be placed at its intrinsic size
        (one unit is one point). The resolution is then an estimate, and the
        report says so.
        """
        if depth > 6 or res is None:
            return
        xobjects = xobjects_of(res)
        for name in xobjects:
            try:
                xobj = xobjects[name].get_object()
            except Exception:
                continue
            marker = id(xobj)
            if marker in seen:
                continue
            subtype = str(xobj.get("/Subtype") or "")
            if subtype == "/Image":
                record(xobj, f"{label}{name}", (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), approximate=True)
            elif subtype == "/Form":
                form_res = xobj.get("/Resources")
                form_res = form_res.get_object() if form_res is not None else res
                scan_resources(form_res, depth + 1, seen | {marker}, f"{label}{name}/")

    def ctm_scale(matrix: tuple[float, ...]) -> float:
        """The uniform scale of a transformation matrix."""
        try:
            a, b, c, d = matrix[0], matrix[1], matrix[2], matrix[3]
            determinant = abs(a * d - b * c)
            return math.sqrt(determinant) if determinant > 0 else 1.0
        except Exception:
            return 1.0

    def note_stroke(width_pt: float, scale: float, hairline: bool) -> None:
        """Records a stroke width in the final (printed) size."""
        width_mm = width_pt * scale * page_scale * PT_TO_MM
        strokes["count"] += 1
        if hairline:
            strokes["hairlines"] += 1
        if strokes["min_mm"] is None or width_mm < strokes["min_mm"]:
            strokes["min_mm"] = round(width_mm, 4)
        if min_stroke_mm > 0 and width_mm < min_stroke_mm:
            strokes["below_limit"] += 1

    def note_text(size_pt: float, scale: float) -> None:
        """Records a text size in the final (printed) size."""
        final_pt = size_pt * scale * page_scale
        text["count"] += 1
        if text["min_pt"] is None or final_pt < text["min_pt"]:
            text["min_pt"] = round(final_pt, 2)
        if min_text_pt > 0 and final_pt < min_text_pt:
            text["below_limit"] += 1

    def walk(
        stream_obj: Any,
        res: Any,
        ctm: tuple[float, ...],
        depth: int,
        seen: set[int],
        label: str,
    ) -> None:
        """Walk one content stream, following form XObjects."""
        if depth > 6 or stream_obj is None:
            return
        try:
            from pypdf.generic import ContentStream

            operations = ContentStream(stream_obj, page.pdf).operations
        except Exception:
            return

        xobjects = xobjects_of(res)
        local = ctm
        stack: list[tuple[float, ...]] = []
        line_width = 0.0
        pending_rect: tuple[float, float, float, float] | None = None
        font_size = 0.0
        text_scale = 1.0

        for operands, operator in operations:
            try:
                if operator == b"q":
                    stack.append(local)
                elif operator == b"Q":
                    local = stack.pop() if stack else local
                elif operator == b"cm" and len(operands) == 6:
                    local = _mat_mul(tuple(float(x) for x in operands), local)
                elif operator == b"w" and operands:
                    line_width = float(operands[0])
                elif operator == b"re" and len(operands) == 4:
                    pending_rect = tuple(float(x) for x in operands)  # type: ignore[assignment]
                elif operator in (b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
                    # a filled path: the smallest side of a rectangle is the
                    # smallest solid feature of the artwork
                    paths["count"] += 1
                    if pending_rect is not None:
                        _, _, rect_w, rect_h = pending_rect
                        smallest = min(abs(rect_w), abs(rect_h)) * ctm_scale(local) * page_scale * PT_TO_MM
                        strokes["count"] += 1
                        if strokes["min_mm"] is None or smallest < strokes["min_mm"]:
                            strokes["min_mm"] = round(smallest, 4)
                        if min_stroke_mm > 0 and smallest < min_stroke_mm:
                            strokes["below_limit"] += 1
                    pending_rect = None
                elif operator in (b"S", b"s"):
                    paths["count"] += 1
                    note_stroke(line_width, ctm_scale(local), hairline=(line_width <= 0))
                    pending_rect = None
                elif operator == b"n":
                    pending_rect = None
                elif operator == b"BT":
                    font_size = 0.0
                    text_scale = 1.0
                elif operator == b"Tf" and len(operands) >= 2:
                    font_size = float(operands[1])
                elif operator == b"Tm" and len(operands) == 6:
                    text_scale = ctm_scale(tuple(float(x) for x in operands))
                elif operator in (b"Tj", b"TJ", b"'", b'"'):
                    if font_size > 0:
                        note_text(font_size, ctm_scale(local) * text_scale)
                elif operator == b"Do" and operands:
                    name = str(operands[0])
                    if not name.startswith("/"):
                        name = "/" + name
                    try:
                        xobj = xobjects[name].get_object()
                    except Exception:
                        continue
                    subtype = str(xobj.get("/Subtype") or "")
                    child_label = f"{label}{name}"
                    if subtype == "/Image":
                        record(xobj, child_label, local)
                    elif subtype == "/Form":
                        marker = id(xobj)
                        if marker in seen:
                            continue
                        matrix = xobj.get("/Matrix")
                        form_matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                        if matrix is not None:
                            try:
                                form_matrix = tuple(float(v) for v in matrix)
                            except Exception:
                                pass
                        combined = _mat_mul(form_matrix, local)
                        form_res = xobj.get("/Resources")
                        form_res = form_res.get_object() if form_res is not None else res
                        walk(
                            xobj,
                            form_res,
                            combined,
                            depth + 1,
                            seen | {marker},
                            child_label + "/",
                        )
            except Exception:
                continue

    # A content stream that is too big to parse is not read into memory at
    # all: the images are then collected from the resource dictionaries.
    content_size = _content_size(page)
    if content_size is not None and content_size > CONTENT_WALK_LIMIT:
        scan_resources(resources, 0, set(), "")
        checked = False
        return {"images": images, "strokes": strokes, "paths": paths,
                "text": text, "checked": checked}

    try:
        contents = page.get_contents()
    except Exception:
        contents = None
    walk(contents, resources, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), 0, set(), "")
    if not images:
        scan_resources(resources, 0, set(), "")
    return {"images": images, "strokes": strokes, "paths": paths,
            "text": text, "checked": checked}


def image_resolutions(page: Any, page_scale: float) -> list[dict[str, Any]]:
    """The images of a page with their effective resolution (see analyse_page)."""
    return analyse_page(page, page_scale)["images"]


# ---------------------------------------------------------------------------
# per-cylinder plates: content scanner, ink map, panel tiling
# ---------------------------------------------------------------------------
#
# A rotogravure cylinder prints ONE ink. The artwork arrives with every ink in
# one PDF (spot colours, DeviceN groups, CMYK images and the approval layers
# of the job board). Forge turns it into one page per cylinder, in cylinder
# order, where every page carries only that cylinder's ink:
#
#   * the design repeat is laid out `repeats` times across and `steps` times
#     around, so the page is the full panel: material width x circumference,
#   * the content streams are rewritten token by token: every colour setting
#     operator becomes a tint of the plate's own Separation colour space
#     (/ForgePlate), every other byte is left as it was,
#   * form XObjects and tiling patterns are cloned and rewritten the same way,
#     images are reduced to the plate's channel (or a 1x1 blank when the ink
#     is not in the image),
#   * the layers (optional content groups) of the artwork are kept.
#
# An artwork feature that cannot be converted without guessing stops the pass
# with a clear error instead of producing a wrong plate.

import zlib as _zlib

from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                           EncodedStreamObject, FloatObject, IndirectObject,
                           NameObject, NullObject, NumberObject, StreamObject)

ROLE_KEYS = ("cyan", "magenta", "yellow", "black")
PROCESS_NAMES = {"cyan": "Cyan", "magenta": "Magenta", "yellow": "Yellow", "black": "Black"}
PROCESS_PREVIEW = {
    "cyan": (1.0, 0.0, 0.0, 0.0),
    "magenta": (0.0, 1.0, 0.0, 0.0),
    "yellow": (0.0, 0.0, 1.0, 0.0),
    "black": (0.0, 0.0, 0.0, 1.0),
}
TECHNICAL_INK_KEYS = {"dimensionsandtext"}
PLATE_CS_KEY = "/ForgePlate"
IMAGE_CHUNK = 256 * 1024
IMAGE_OUT_CHUNK = 1024 * 1024


class _PlateError(Exception):
    """A clear, operator readable reason why a plate cannot be built."""


def _raw(d: Any, key: Any) -> Any:
    """The value stored under a key, without resolving indirect references."""
    if d is None:
        return None
    try:
        return dict.__getitem__(d, key)
    except (KeyError, TypeError):
        pass
    try:
        return dict.__getitem__(d, NameObject(str(key)))
    except (KeyError, TypeError):
        return None


def _arr(seq: Any, index: int, default: Any = None) -> Any:
    """The stored entry of an array without resolving indirect references."""
    try:
        return list.__getitem__(seq, index)
    except (IndexError, TypeError):
        return default


def _resolve(value: Any) -> Any:
    while isinstance(value, IndirectObject):
        value = value.get_object()
    return value


def _pdf_num(value: Any) -> float | None:
    value = _resolve(value)
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out in (float("inf"), float("-inf")):
        return None
    return out


def _pdf_bool(value: Any) -> bool:
    value = _resolve(value)
    if value is None:
        return False
    return bool(value == True or str(value).strip().lower() == "true")  # noqa: E712


def _decode_name(raw: Any) -> str:
    """A PDF name (/PANTONE#20265#20C) as text, the slash kept."""
    if isinstance(raw, (bytes, bytearray)):
        text = bytes(raw).decode("latin-1")
    else:
        text = str(raw)
    if "#" in text:
        out: list[str] = []
        i = 0
        while i < len(text):
            if text[i] == "#" and i + 2 < len(text):
                try:
                    out.append(chr(int(text[i + 1:i + 3], 16)))
                    i += 3
                    continue
                except ValueError:
                    pass
            out.append(text[i])
            i += 1
        text = "".join(out)
    return text


def _ink_display(raw: Any) -> str:
    name = _decode_name(raw)
    return name[1:] if name.startswith("/") else name


def _ink_key(name: Any) -> str:
    key = normalise(name)
    if key == "all":
        return "__all__"
    if key == "none":
        return "none"
    return key


def _clamp01(value: float) -> float:
    if value != value:
        return 0.0
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return float(value)


def _fmt_number(value: float) -> str:
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    if text in ("", "-0"):
        return "0"
    return text


def _clamp_tint(value: float) -> float:
    return _clamp01(value)


def _to_writer(value: Any, writer: Any) -> Any:
    """Copy a reader value into the writer, translating indirect references."""
    from pypdf.generic import (ArrayObject, DictionaryObject, IndirectObject,
                               StreamObject)

    if value is None:
        return None
    if isinstance(value, IndirectObject):
        return value.clone(writer)
    if isinstance(value, DictionaryObject) and not isinstance(value, StreamObject):
        out = DictionaryObject()
        for key in value.keys():
            out[NameObject(str(key))] = _to_writer(_raw(value, key), writer)
        return out
    if isinstance(value, (ArrayObject, list)):
        return ArrayObject([_to_writer(item, writer) for item in value])
    return value


# --- PDF colour spaces -----------------------------------------------------


@dataclass
class _Space:
    kind: str                      # gray | rgb | cmyk | components | indexed | pattern
    keys: tuple[str, ...] = ()
    inks: tuple[str, ...] = ()
    preview: tuple[float, float, float, float] | None = None
    base: Any = None
    palette: tuple[tuple[float, ...], ...] = ()


def _space_component_count(space: _Space) -> int:
    if space.kind == "gray":
        return 1
    if space.kind == "rgb":
        return 3
    if space.kind == "cmyk":
        return 4
    if space.kind == "components":
        return len(space.keys)
    if space.kind == "indexed":
        return 1
    raise _PlateError("the pattern colour space has no numeric components")


def _space_initial_values(space: _Space) -> tuple[float, ...]:
    if space.kind == "gray":
        return (0.0,)                     # gray 0 is black
    if space.kind == "rgb":
        return (0.0, 0.0, 0.0)
    if space.kind == "cmyk":
        return (0.0, 0.0, 0.0, 1.0)
    if space.kind == "components":
        count = len(space.keys)
        if count == 0:
            return ()
        values = [0.0] * count
        values[0] = 1.0
        return tuple(values)
    if space.kind == "indexed":
        return (0.0,)
    raise _PlateError("cannot set an initial colour for a pattern colour space")


def _rgb_to_cmyk(r: float, g: float, b: float) -> tuple[float, float, float, float]:
    c = 1.0 - _clamp01(r)
    m = 1.0 - _clamp01(g)
    y = 1.0 - _clamp01(b)
    k = min(c, m, y)
    if k >= 1.0:
        return (0.0, 0.0, 0.0, 1.0)
    return ((c - k) / (1.0 - k), (m - k) / (1.0 - k), (y - k) / (1.0 - k), k)


def _space_tints(space: _Space, values: tuple[float, ...]) -> dict[str, float]:
    kind = space.kind
    if kind == "gray":
        return {"black": _clamp01(1.0 - values[0])}
    if kind == "rgb":
        c, m, y, k = _rgb_to_cmyk(values[0], values[1], values[2])
        return {"cyan": c, "magenta": m, "yellow": y, "black": k}
    if kind == "cmyk":
        return {"cyan": _clamp01(values[0]), "magenta": _clamp01(values[1]),
                "yellow": _clamp01(values[2]), "black": _clamp01(values[3])}
    if kind == "components":
        out: dict[str, float] = {}
        for key, value in zip(space.keys, values):
            if key == "none":
                continue
            out[key] = _clamp01(value)
        return out
    if kind == "indexed":
        index = int(round(float(values[0])))
        if index < 0 or index >= len(space.palette):
            return {}
        return _space_tints(space.base, space.palette[index])
    return {}


def _tint_for(space: _Space, values: tuple[float, ...], target_key: str) -> float:
    tints = _space_tints(space, values)
    if target_key in tints:
        return tints[target_key]
    if "__all__" in tints:
        return tints["__all__"]
    return 0.0


_DEVICE_SPACE_NAMES = {
    "/DeviceGray": "gray", "/G": "gray",
    "/DeviceRGB": "rgb", "/RGB": "rgb",
    "/DeviceCMYK": "cmyk", "/CMYK": "cmyk",
}


def _separation_preview(function: Any) -> tuple[float, float, float, float] | None:
    try:
        fn = _resolve(function)
        if not isinstance(fn, DictionaryObject):
            return None
        ftype = _pdf_num(_raw(fn, "/FunctionType"))
        if ftype != 2:
            return None
        c1 = _resolve(_raw(fn, "/C1"))
        if not isinstance(c1, (ArrayObject, list)) or len(c1) != 4:
            return None
        vals = tuple(_pdf_num(item) for item in c1)
        if any(v is None for v in vals):
            return None
        return tuple(_clamp01(v) for v in vals)  # type: ignore[return-value]
    except Exception:
        return None


def _parse_space(value: Any, resources: Any, seen: set[str] | None = None) -> _Space:
    seen = set() if seen is None else set(seen)
    raw_value = value
    value = _resolve(value)
    if value is None:
        raise _PlateError("a colour space is missing")

    if isinstance(value, (str, NameObject)):
        name = _decode_name(value)
        if name in _DEVICE_SPACE_NAMES:
            kind = _DEVICE_SPACE_NAMES[name]
            if kind == "gray":
                return _Space(kind="gray", keys=("black",), inks=("Black",))
            if kind == "rgb":
                return _Space(kind="rgb", keys=ROLE_KEYS,
                              inks=tuple(PROCESS_NAMES[k] for k in ROLE_KEYS))
            return _Space(kind="cmyk", keys=ROLE_KEYS,
                          inks=tuple(PROCESS_NAMES[k] for k in ROLE_KEYS))
        if name == "/Pattern":
            return _Space(kind="pattern")
        if name in seen:
            raise _PlateError(f"the colour space {name} refers to itself")
        seen.add(name)
        cs_dict = _resolve(_raw(resources, "/ColorSpace")) if resources is not None else None
        if not isinstance(cs_dict, DictionaryObject):
            raise _PlateError(f"the colour space {name} is not defined in the resources")
        entry = _raw(cs_dict, name)
        if entry is None:
            raise _PlateError(f"the colour space {name} is not defined in the resources")
        return _parse_space(entry, resources, seen)

    if isinstance(value, (ArrayObject, list)):
        if not value:
            raise _PlateError("an empty colour space array is not supported")
        head = _decode_name(_resolve(_arr(value, 0)))
        if head == "/DeviceGray":
            return _Space(kind="gray", keys=("black",), inks=("Black",))
        if head == "/DeviceRGB":
            return _Space(kind="rgb", keys=ROLE_KEYS,
                          inks=tuple(PROCESS_NAMES[k] for k in ROLE_KEYS))
        if head == "/DeviceCMYK":
            return _Space(kind="cmyk", keys=ROLE_KEYS,
                          inks=tuple(PROCESS_NAMES[k] for k in ROLE_KEYS))
        if head == "/CalGray":
            return _Space(kind="gray", keys=("black",), inks=("Black",))
        if head == "/CalRGB":
            return _Space(kind="rgb", keys=ROLE_KEYS,
                          inks=tuple(PROCESS_NAMES[k] for k in ROLE_KEYS))
        if head == "/Pattern":
            return _Space(kind="pattern")
        if head == "/Separation" or head == "/DeviceN":
            if head == "/Separation":
                display_list = [_ink_display(_resolve(_arr(value, 1)))]
            else:
                names = _resolve(_arr(value, 1))
                if not isinstance(names, (ArrayObject, list)):
                    raise _PlateError("a DeviceN colour space has no ink name array")
                display_list = [_ink_display(_resolve(item)) for item in names]
            keys = tuple(_ink_key(name) for name in display_list)
            preview = None
            if len(display_list) == 1 and len(value) > 3:
                preview = _separation_preview(_arr(value, 3))
                alt = _resolve(_arr(value, 2)) if len(value) > 2 else None
                if isinstance(alt, (str, NameObject)) and _decode_name(alt) != "/DeviceCMYK":
                    preview = None
            return _Space(kind="components", keys=keys, inks=tuple(display_list),
                          preview=preview)
        if head == "/ICCBased":
            if len(value) < 2:
                raise _PlateError("an ICCBased colour space has no profile stream")
            profile = _resolve(_arr(value, 1))
            n = _pdf_num(_raw(profile, "/N"))
            if n == 1:
                return _Space(kind="gray", keys=("black",), inks=("Black",))
            if n == 3:
                return _Space(kind="rgb", keys=ROLE_KEYS,
                              inks=tuple(PROCESS_NAMES[k] for k in ROLE_KEYS))
            if n == 4:
                return _Space(kind="cmyk", keys=ROLE_KEYS,
                              inks=tuple(PROCESS_NAMES[k] for k in ROLE_KEYS))
            raise _PlateError(
                f"an ICCBased colour space with {n} components is not supported")
        if head == "/Indexed":
            if len(value) < 4:
                raise _PlateError("an Indexed colour space is incomplete")
            base = _parse_space(_arr(value, 1), resources, seen)
            if base.kind not in ("gray", "rgb", "cmyk"):
                raise _PlateError(
                    "an Indexed colour space over a non-device base space is not supported")
            hival = int(_pdf_num(_arr(value, 2)) or 0)
            lookup = _resolve(_arr(value, 3))
            if isinstance(lookup, str):
                lookup_bytes = lookup.encode("latin-1")
            elif isinstance(lookup, (bytes, bytearray)):
                lookup_bytes = bytes(lookup)
            else:
                lookup_bytes = bytes(getattr(lookup, "original_bytes", b"") or b"")
            ncomp = _space_component_count(base)
            palette = []
            for index in range(hival + 1):
                chunk = lookup_bytes[index * ncomp:(index + 1) * ncomp]
                chunk = chunk + b"\x00" * (ncomp - len(chunk))
                palette.append(tuple(byte / 255.0 for byte in chunk))
            return _Space(kind="indexed", base=base, palette=tuple(palette))
        if head == "/Lab":
            raise _PlateError("Lab colour spaces are not supported for a cylinder plate")
        raise _PlateError(f"the colour space {head} is not supported for a cylinder plate")

    raise _PlateError("a colour space has an unexpected type")


def _record_space(space: _Space, usage: set[str], names: dict[str, str],
                  previews: dict[str, tuple[float, float, float, float]]) -> None:
    if space is None:
        return
    if space.kind == "components":
        for key, display in zip(space.keys, space.inks):
            if key == "none":
                continue
            usage.add(key)
            names.setdefault(key, display)
            if space.preview is not None and len(space.keys) == 1:
                previews.setdefault(key, space.preview)
    elif space.kind == "gray":
        usage.add("black")
        names.setdefault("black", PROCESS_NAMES["black"])
    elif space.kind in ("rgb", "cmyk"):
        for key in ROLE_KEYS:
            usage.add(key)
            names.setdefault(key, PROCESS_NAMES[key])
    elif space.kind == "indexed":
        _record_space(space.base, usage, names, previews)


# --- content stream scanner and rewriter -----------------------------------

_CONTENT_TOKEN = re.compile(
    rb"(?P<ws>[\x00\t\n\x0c\r ]+)"
    rb"|(?P<comment>%[^\r\n]*)"
    rb"|(?P<dict><<|>>)"
    rb"|(?P<hex><(?![<])[0-9A-Fa-f\x00\t\n\x0c\r ]*>)"
    rb"|(?P<name>/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*)"
    rb"|(?P<num>[+-]?(?:\d+\.?\d*|\.\d+))"
    rb"|(?P<bracket>[\[\]{}])"
    rb"|(?P<word>[^\x00\t\n\x0c\r ()<>\[\]{}/%]+)"
    rb"|(?P<open>\()"
)

_OPERAND_WORDS = {"true", "false", "null"}
_NUMERIC_COLOUR_OPS = {
    b"g": ("fill", "gray", 1), b"G": ("stroke", "gray", 1),
    b"rg": ("fill", "rgb", 3), b"RG": ("stroke", "rgb", 3),
    b"k": ("fill", "cmyk", 4), b"K": ("stroke", "cmyk", 4),
}
_DEVICE_SPACES = {
    "gray": _Space(kind="gray", keys=("black",), inks=("Black",)),
    "rgb": _Space(kind="rgb", keys=ROLE_KEYS,
                  inks=tuple(PROCESS_NAMES[k] for k in ROLE_KEYS)),
    "cmyk": _Space(kind="cmyk", keys=ROLE_KEYS,
                   inks=tuple(PROCESS_NAMES[k] for k in ROLE_KEYS)),
}


def _scan_content(data: bytes, label: str):
    """Yield (kind, raw, start, end) tokens; strings are skipped as one token."""
    pos = 0
    size = len(data)
    while pos < size:
        match = _CONTENT_TOKEN.match(data, pos)
        if match is None:
            raise _PlateError(f"{label}: unexpected byte in the content stream at {pos}")
        kind = match.lastgroup
        raw = match.group(0)
        start = pos
        pos = match.end()
        if kind in ("ws", "comment"):
            continue
        if kind == "open":
            depth = 1
            while pos < size and depth:
                char = data[pos]
                if char == 0x5C:  # backslash escape
                    pos += 1
                    if pos < size and data[pos] == 0x0D:
                        pos += 1
                        if pos < size and data[pos] == 0x0A:
                            pos += 1
                    elif pos < size:
                        pos += 1
                    continue
                if char == 0x28:
                    depth += 1
                elif char == 0x29:
                    depth -= 1
                    if depth == 0:
                        pos += 1
                        break
                pos += 1
            if depth:
                raise _PlateError(f"{label}: an unterminated string in the content stream")
            yield ("str", data[start:pos], start, pos)
            continue
        yield (kind, raw, start, pos)


@dataclass
class _ColourEdit:
    start: int
    end: int
    kind: str                 # fill | stroke
    space: _Space
    values: tuple[float, ...]


@dataclass
class _ContentState:
    fill: _Space | None = None
    stroke: _Space | None = None
    stack: list[Any] = field(default_factory=list)


@dataclass
class _StreamPlan:
    edits: list[_ColourEdit] = field(default_factory=list)
    inks: dict[str, str] = field(default_factory=dict)
    usage: set[str] = field(default_factory=set)
    previews: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)
    data: bytes | None = None
    has_colour: bool = False


def _operand_numbers(operands: list[tuple[str, bytes]], op: bytes, label: str) -> tuple[float, ...]:
    out = []
    for kind, raw in operands:
        if kind != "num":
            raise _PlateError(
                f"{label}: the operator {op.decode('latin-1')} needs numeric operands, "
                f"found {raw[:40]!r}")
        out.append(float(raw))
    return tuple(out)


def _component_values(space: _Space, operands: list[tuple[str, bytes]],
                      op: bytes, label: str) -> tuple[float, ...]:
    if space.kind == "components":
        if len(operands) == 1 and operands[0][0] == "name":
            display = _ink_display(operands[0][1])
            key = _ink_key(display)
            if key == "none":
                return tuple(0.0 for _ in space.keys)
            if key in space.keys:
                values = [0.0] * len(space.keys)
                values[space.keys.index(key)] = 1.0
                return tuple(values)
            raise _PlateError(
                f"{label}: the colour name /{display} is not one of the inks of its "
                f"colour space ({', '.join(space.inks)})")
        values = _operand_numbers(operands, op, label)
        if len(values) != len(space.keys):
            raise _PlateError(
                f"{label}: {op.decode('latin-1')} has {len(values)} value(s) but the "
                f"colour space has {len(space.keys)} component(s)")
        return values
    values = _operand_numbers(operands, op, label)
    expected = _space_component_count(space)
    if len(values) != expected:
        raise _PlateError(
            f"{label}: {op.decode('latin-1')} has {len(values)} value(s) but the "
            f"colour space needs {expected}")
    return values


def _plan_stream(data: bytes, resources: Any, label: str,
                 state: _ContentState) -> _StreamPlan:
    """Tokenise one content stream and record every colour setting edit.

    The original bytes are never changed; `edits` lists the byte ranges of the
    colour setting operators. For a plate each range is replaced by a tint of
    the plate's Separation colour space; everything else stays byte for byte.
    """
    from pypdf.generic import DictionaryObject

    plan = _StreamPlan()
    depth = 0
    group_stack: list[str] = []
    operands: list[tuple[str, bytes]] = []
    operand_start: int | None = None
    composite_start = 0
    composite_parts: list[list[tuple[str, bytes]]] | None = None

    def add_edit(start: int, end: int, kind: str, space: _Space,
                 values: tuple[float, ...]) -> None:
        plan.edits.append(_ColourEdit(start, end, kind, space, values))
        plan.has_colour = True
        _record_space(space, plan.usage, plan.inks, plan.previews)

    def keep_operand(kind: str, raw: bytes, start: int, end: int) -> None:
        nonlocal operand_start
        if operand_start is None:
            operand_start = start
        operands.append((kind, raw))

    def check_pattern_scn(operands_now: list[tuple[str, bytes]]) -> None:
        pattern_name = None
        for kind, raw in operands_now:
            if kind == "name":
                pattern_name = _decode_name(raw)
                break
        if pattern_name is None:
            raise _PlateError(f"{label}: a pattern colour operator has no pattern name")
        patterns = _resolve(_raw(resources, "/Pattern")) if resources is not None else None
        if not isinstance(patterns, DictionaryObject):
            raise _PlateError(
                f"{label}: the pattern {pattern_name} is not defined in the resources")
        pattern = _resolve(_raw(patterns, pattern_name))
        if pattern is None:
            raise _PlateError(
                f"{label}: the pattern {pattern_name} is not defined in the resources")
        ptype = int(_pdf_num(_raw(pattern, "/PatternType")) or 1)
        paint = int(_pdf_num(_raw(pattern, "/PaintType")) or 1)
        if ptype != 1:
            raise _PlateError(
                f"{label}: the pattern {pattern_name} is a shading pattern "
                f"(PatternType {ptype}); only tiling patterns can be separated")
        if paint != 1:
            raise _PlateError(
                f"{label}: the pattern {pattern_name} is an uncoloured tiling pattern "
                f"(PaintType 2), which is not supported for a cylinder plate")

    for tok_kind, tok_raw, start, end in _scan_content(data, label):
        if tok_kind in ("[", "<<", "{") or tok_raw in (b"[", b"<<", b"{"):
            if composite_parts is None:
                composite_start = start
                composite_parts = []
            group_stack.append(tok_kind)
            continue
        if tok_kind in ("]", ">>", "}") or tok_raw in (b"]", b">>", b"}"):
            if not group_stack:
                raise _PlateError(f"{label}: unbalanced bracket in the content stream")
            group_stack.pop()
            if not group_stack and composite_parts is not None:
                if operand_start is None:
                    operand_start = composite_start
                operands.append(("composite", data[composite_start:end]))
                composite_parts = None
            continue
        if group_stack:
            continue
        if tok_kind in ("num", "name", "str", "hex"):
            keep_operand(tok_kind, tok_raw, start, end)
            continue
        if tok_kind == "word":
            text = tok_raw.decode("latin-1")
            if text in _OPERAND_WORDS:
                keep_operand("word", tok_raw, start, end)
                continue
            op = tok_raw
            op_start = start
            if op in (b"BI", b"ID", b"EI"):
                raise _PlateError(
                    f"{label}: inline images (BI) are not supported for a cylinder plate")
            if op == b"sh":
                raise _PlateError(
                    f"{label}: shadings (sh) are not supported for a cylinder plate")
            if op == b"q":
                state.stack.append((state.fill, state.stroke))
            elif op == b"Q":
                if state.stack:
                    state.fill, state.stroke = state.stack.pop()
            elif op == b"cs" or op == b"CS":
                which = "fill" if op == b"cs" else "stroke"
                if len(operands) != 1 or operands[0][0] != "name":
                    raise _PlateError(
                        f"{label}: the operator {op.decode('latin-1')} needs one colour "
                        f"space name")
                space = _parse_space(_decode_name(operands[0][1]), resources)
                if space.kind == "pattern":
                    setattr(state, which, space)
                else:
                    values = _space_initial_values(space)
                    setattr(state, which, space)
                    add_edit(operand_start if operand_start is not None else op_start,
                             end, which, space, values)
            elif op in (b"sc", b"SC", b"scn", b"SCN"):
                which = "fill" if op in (b"sc", b"scn") else "stroke"
                space = getattr(state, which)
                if space is None:
                    raise _PlateError(
                        f"{label}: {op.decode('latin-1')} is used before any colour "
                        f"space is set in this stream")
                if space.kind == "pattern":
                    if op in (b"scn", b"SCN"):
                        check_pattern_scn(operands)
                    # coloured pattern: the pattern stream itself is rewritten
                else:
                    values = _component_values(space, operands, op, label)
                    add_edit(operand_start if operand_start is not None else op_start,
                             end, which, space, values)
            elif op in _NUMERIC_COLOUR_OPS:
                which, space_kind, expected = _NUMERIC_COLOUR_OPS[op]
                values = _operand_numbers(operands, op, label)
                if len(values) != expected:
                    raise _PlateError(
                        f"{label}: the operator {op.decode('latin-1')} needs {expected} "
                        f"value(s), found {len(values)}")
                space = _DEVICE_SPACES[space_kind]
                setattr(state, which, space)
                add_edit(operand_start if operand_start is not None else op_start,
                         end, which, space, values)
            operands = []
            operand_start = None
        # any other operator or operand word is ignored
    if group_stack:
        raise _PlateError(f"{label}: unbalanced brackets at the end of the content stream")
    return plan


def _apply_edits(data: bytes, plan: _StreamPlan, plate: Any) -> bytes:
    """Rewrite one decoded content stream for one plate."""
    parts: list[bytes] = []
    pos = 0
    for edit in plan.edits:
        if edit.start < pos:
            raise _PlateError("the content stream edits overlap")
        parts.append(data[pos:edit.start])
        tint = _tint_for(edit.space, edit.values, plate.key)
        if edit.kind == "fill":
            parts.append(f"/ForgePlate cs {_fmt_number(tint)} scn".encode("ascii"))
        else:
            parts.append(f"/ForgePlate CS {_fmt_number(tint)} SCN".encode("ascii"))
        pos = edit.end
    parts.append(data[pos:])
    return b"".join(parts)


# --- ink mapping -----------------------------------------------------------


def _pantone_token(name: Any) -> str | None:
    """The ink code of a Pantone style name: 'P 265' and 'PANTONE 265 C' -> '265'."""
    text = str(name or "").strip().upper()
    if not text:
        return None
    match = re.match(r"^PANTONE\b[\s._-]*", text)
    if match:
        text = text[match.end():]
    else:
        match = re.match(r"^P(?=[\s._-]|\d)", text)
        if not match:
            return None
        text = text[match.end():]
    text = re.sub(r"[\s._-]+[CU]$", "", text)
    tokens = [token for token in re.split(r"[^A-Z0-9]+", text) if token]
    if not tokens:
        return None
    tokens = [str(int(token)) if token.isdigit() else token for token in tokens]
    return "".join(tokens)


def _usable_ink(key: str) -> bool:
    """An ink that can be printed on a cylinder (not a Kre approval ink)."""
    return (key not in ("none", "__all__", "")
            and key not in TECHNICAL_INK_KEYS and not key.startswith("kre"))


def _available_inks(ink_names: dict[str, str]) -> str:
    names = sorted({display for key, display in ink_names.items() if _usable_ink(key)},
                   key=lambda s: s.lower())
    return ", ".join(names) if names else "none"


def _match_order_color(order_color: str, ink_names: dict[str, str],
                       ink_map: dict[str, str]) -> str:
    """The artwork ink key of an order colour, or a clear error."""
    color = str(order_color or "").strip()
    nk = normalise(color)
    if nk in ink_map:
        wanted = ink_map[nk]
        target = normalise(wanted)
        if _usable_ink(target) and target in ink_names:
            return target
        raise _PlateError(
            f"the ink map sends the order colour '{color}' to '{wanted}', but the "
            f"artwork has no such ink (artwork inks: {_available_inks(ink_names)}); "
            f"fix the ink_map entry in profiles.json")
    if _usable_ink(nk) and nk in ink_names:
        return nk
    token = _pantone_token(color)
    if token:
        matches = sorted({key for key, display in ink_names.items()
                          if _usable_ink(key)
                          and (_pantone_token(display) == token or key == token)})
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(sorted(ink_names[key] for key in matches))
            raise _PlateError(
                f"the order colour '{color}' matches more than one ink in the artwork "
                f"({names}); add an explicit '{color}' entry to ink_map in profiles.json")
    raise _PlateError(
        f"the order colour '{color}' does not match any ink in the artwork "
        f"(artwork inks: {_available_inks(ink_names)}); add a '{color}' entry to "
        f"ink_map in profiles.json that names the artwork ink")


@dataclass
class _Plate:
    index: int
    cylinder: int | None
    order_color: str
    row: int
    key: str
    ink_name: str
    process: bool
    preview: tuple[float, float, float, float]

    @property
    def is_white(self) -> bool:
        return self.key == "white"


# --- source analysis -------------------------------------------------------


@dataclass
class _ImagePlan:
    key: tuple
    label: str
    space: _Space | None
    is_mask: bool


@dataclass
class _SourceContext:
    """Everything read once from one source page for all of its plates."""
    page: Any
    resources: Any
    source_page: int
    content_plans: list[_StreamPlan] = field(default_factory=list)
    form_plans: dict[tuple, _StreamPlan] = field(default_factory=dict)
    pattern_plans: dict[tuple, _StreamPlan] = field(default_factory=dict)
    image_plans: dict[tuple, _ImagePlan] = field(default_factory=dict)
    objects: dict[tuple, Any] = field(default_factory=dict)
    refs: dict[tuple, Any] = field(default_factory=dict)
    labels: dict[tuple, str] = field(default_factory=dict)
    form_own_resources: dict[tuple, bool] = field(default_factory=dict)
    pattern_own_resources: dict[tuple, bool] = field(default_factory=dict)
    form_resources: dict[tuple, Any] = field(default_factory=dict)
    pattern_resources: dict[tuple, Any] = field(default_factory=dict)
    form_entry: dict[tuple, tuple[Any, Any]] = field(default_factory=dict)
    ink_names: dict[str, str] = field(default_factory=dict)
    previews: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)
    usage: set[str] = field(default_factory=set)

    def merge(self, plan: _StreamPlan) -> None:
        for key, display in plan.inks.items():
            self.ink_names.setdefault(key, display)
        for key, preview in plan.previews.items():
            self.previews.setdefault(key, preview)
        self.usage.update(plan.usage)


def _indirect_key(raw: Any, obj: Any, label: str) -> tuple:
    if isinstance(raw, IndirectObject):
        return ("ref", raw.idnum, raw.generation, id(raw.pdf))
    raise _PlateError(
        f"{label}: an XObject or pattern is not stored as an indirect object, "
        f"which is not supported")


def _read_decoded(stream: Any, label: str) -> bytes:
    try:
        data = stream.get_data()
    except Exception as exc:
        raise _PlateError(f"{label}: the stream cannot be read: {exc}")
    try:
        if getattr(stream, "decoded_self", None) is not None:
            stream.decoded_self = None
    except Exception:
        pass
    if not isinstance(data, (bytes, bytearray)):
        raise _PlateError(f"{label}: the stream has no data")
    return bytes(data)


def _plan_image(obj: Any, resources: Any, key: tuple, label: str) -> _ImagePlan:
    is_mask = _pdf_bool(_raw(obj, "/ImageMask"))
    if is_mask:
        return _ImagePlan(key=key, label=label, space=None, is_mask=True)
    cs_raw = _raw(obj, "/ColorSpace")
    if cs_raw is None:
        raise _PlateError(f"{label}: the image has no /ColorSpace")
    space = _parse_space(cs_raw, resources)
    if space.kind == "pattern":
        raise _PlateError(f"{label}: an image cannot be painted in a pattern colour space")
    return _ImagePlan(key=key, label=label, space=space, is_mask=False)


def _collect_resources(res: Any, ctx: _SourceContext, seen: set[tuple],
                       label: str, form_data: dict[tuple, bytes],
                       pattern_data: dict[tuple, bytes]) -> None:
    """Find every form, pattern and image reachable from a resource dict."""
    if not isinstance(res, DictionaryObject):
        return
    xobjects = _resolve(_raw(res, "/XObject"))
    if isinstance(xobjects, DictionaryObject):
        for name in list(xobjects.keys()):
            xraw = _raw(xobjects, name)
            xobj = _resolve(xraw)
            if not isinstance(xobj, DictionaryObject):
                continue
            subtype = _decode_name(_resolve(_raw(xobj, "/Subtype")) or "")
            child_label = f"{label}{_decode_name(name)}"
            if subtype == "/Image":
                key = _indirect_key(xraw, xobj, child_label)
                if key in ctx.image_plans:
                    continue
                ctx.refs[key] = xraw
                ctx.objects[key] = xobj
                ctx.labels[key] = f"{child_label} (image)"
                plan = _plan_image(xobj, res, key, ctx.labels[key])
                ctx.image_plans[key] = plan
                if plan.space is not None:
                    _record_space(plan.space, ctx.usage, ctx.ink_names, ctx.previews)
            elif subtype == "/Form":
                key = _indirect_key(xraw, xobj, child_label)
                if key in ctx.form_resources:
                    continue
                ctx.refs[key] = xraw
                ctx.objects[key] = xobj
                ctx.labels[key] = child_label
                own_raw = _raw(xobj, "/Resources")
                own = _resolve(own_raw) if own_raw is not None else None
                has_own = isinstance(own, DictionaryObject)
                ctx.form_own_resources[key] = has_own
                ctx.form_resources[key] = own if has_own else res
                form_data[key] = _read_decoded(xobj, child_label)
                if has_own and key not in seen:
                    _collect_resources(own, ctx, seen | {key}, child_label,
                                       form_data, pattern_data)
            # /PS and unknown subtypes are left as they are
    patterns = _resolve(_raw(res, "/Pattern"))
    if isinstance(patterns, DictionaryObject):
        for name in list(patterns.keys()):
            praw = _raw(patterns, name)
            pobj = _resolve(praw)
            if not isinstance(pobj, DictionaryObject):
                continue
            plabel = f"{label} pattern {_decode_name(name)}"
            key = _indirect_key(praw, pobj, plabel)
            if key in ctx.pattern_resources:
                continue
            ctx.refs[key] = praw
            ctx.objects[key] = pobj
            ctx.labels[key] = plabel
            ptype = int(_pdf_num(_resolve(_raw(pobj, "/PatternType"))) or 1)
            if ptype != 1:
                raise _PlateError(
                    f"{plabel}: shading patterns (PatternType {ptype}) are not supported "
                    f"for a cylinder plate")
            paint = int(_pdf_num(_resolve(_raw(pobj, "/PaintType"))) or 1)
            if paint != 1:
                raise _PlateError(
                    f"{plabel}: uncoloured tiling patterns (PaintType 2) are not "
                    f"supported for a cylinder plate")
            own_raw = _raw(pobj, "/Resources")
            own = _resolve(own_raw) if own_raw is not None else None
            has_own = isinstance(own, DictionaryObject)
            ctx.pattern_own_resources[key] = has_own
            ctx.pattern_resources[key] = own if has_own else res
            pattern_data[key] = _read_decoded(pobj, plabel)
            if has_own and key not in seen:
                _collect_resources(own, ctx, seen | {key}, plabel,
                                   form_data, pattern_data)


@dataclass
class _Prescan:
    do_calls: list[tuple[tuple, Any, Any]] = field(default_factory=list)
    needs_fill: bool = False
    needs_stroke: bool = False


def _prescan_stream(data: bytes, resources: Any, label: str,
                    state: _ContentState) -> _Prescan:
    """Follow the colour space state through one stream and note form calls.

    Only the colour space matters here, not its value: a form that sets a
    tint with sc/scn before setting its own colour space uses the colour
    space of its caller. The form is later rewritten with that inherited
    space, so its tint values can be computed for every plate.
    """
    scan = _Prescan()
    group_stack: list[str] = []
    operands: list[tuple[str, bytes]] = []
    for tok_kind, tok_raw, start, end in _scan_content(data, label):
        if tok_kind in ("[", "<<", "{") or tok_raw in (b"[", b"<<", b"{"):
            group_stack.append(tok_kind)
            continue
        if tok_kind in ("]", ">>", "}") or tok_raw in (b"]", b">>", b"}"):
            if group_stack:
                group_stack.pop()
            continue
        if group_stack:
            continue
        if tok_kind in ("num", "name", "str", "hex"):
            operands.append((tok_kind, tok_raw))
            continue
        if tok_kind != "word":
            continue
        text = tok_raw.decode("latin-1")
        if text in _OPERAND_WORDS:
            operands.append(("word", tok_raw))
            continue
        op = tok_raw
        if op == b"q":
            state.stack.append((state.fill, state.stroke))
        elif op == b"Q":
            if state.stack:
                state.fill, state.stroke = state.stack.pop()
        elif op in (b"cs", b"CS"):
            if not operands or operands[-1][0] != "name":
                raise _PlateError(
                    f"{label}: the operator {op.decode('latin-1')} needs one colour "
                    f"space name")
            space = _parse_space(_decode_name(operands[-1][1]), resources)
            setattr(state, "fill" if op == b"cs" else "stroke", space)
        elif op in _NUMERIC_COLOUR_OPS:
            which, space_kind, _n = _NUMERIC_COLOUR_OPS[op]
            setattr(state, which, _DEVICE_SPACES[space_kind])
        elif op in (b"sc", b"SC", b"scn", b"SCN"):
            which = "fill" if op in (b"sc", b"scn") else "stroke"
            if getattr(state, which) is None:
                if which == "fill":
                    scan.needs_fill = True
                else:
                    scan.needs_stroke = True
        elif op == b"Do" and operands and operands[-1][0] == "name":
            raw_name = _decode_name(operands[-1][1])
            xobjects = _resolve(_raw(resources, "/XObject"))
            if isinstance(xobjects, DictionaryObject):
                xraw = _raw(xobjects, raw_name)
                xobj = _resolve(xraw)
                if isinstance(xobj, DictionaryObject) and \
                        _decode_name(_resolve(_raw(xobj, "/Subtype")) or "") == "/Form":
                    if isinstance(xraw, IndirectObject):
                        key = ("ref", xraw.idnum, xraw.generation, id(xraw.pdf))
                        scan.do_calls.append((key, state.fill, state.stroke))
        operands = []
    if group_stack:
        raise _PlateError(f"{label}: unbalanced brackets in the content stream")
    return scan


def _space_same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return bool(a == b)
    except Exception:
        return False


def _space_label(space: Any) -> str:
    if space is None:
        return "inherited"
    if space.kind == "components":
        return "/" + "/".join(space.inks)
    if space.kind == "pattern":
        return "/Pattern"
    return "/" + space.kind


def _distinct_spaces(spaces: list[Any]) -> list[Any]:
    out: list[Any] = []
    for space in spaces:
        if not any(_space_same(space, seen) for seen in out):
            out.append(space)
    return out


def _analyse_source_page(page: Any, source_index: int) -> _SourceContext:
    resources = _resolve(_raw(page, "/Resources"))
    if not isinstance(resources, DictionaryObject):
        resources = DictionaryObject()
    ctx = _SourceContext(page=page, resources=resources, source_page=source_index)

    # 1. decode the page content streams and find all reachable resources
    contents_raw = _raw(page, "/Contents")
    resolved = _resolve(contents_raw)
    items: list[Any] = []
    if isinstance(resolved, ArrayObject) or (
            isinstance(resolved, list) and not isinstance(resolved, DictionaryObject)):
        items = [_arr(resolved, i) for i in range(len(resolved))]
    elif resolved is not None:
        items = [contents_raw]
    page_streams: list[tuple[bytes, str]] = []
    for index, item in enumerate(items):
        stream = _resolve(item)
        if not isinstance(stream, DictionaryObject):
            raise _PlateError(
                f"page {source_index}: content stream {index + 1} cannot be read")
        data = _read_decoded(stream, f"page {source_index} content {index + 1}")
        page_streams.append((data, f"page {source_index} content {index + 1}"))
    form_data: dict[tuple, bytes] = {}
    pattern_data: dict[tuple, bytes] = {}
    _collect_resources(resources, ctx, set(), "", form_data, pattern_data)

    # 2. prescan: which colour space flows into every form?
    page_state = _ContentState(fill=_DEVICE_SPACES["gray"], stroke=_DEVICE_SPACES["gray"])
    page_scan = _Prescan()
    for data, label in page_streams:
        scan = _prescan_stream(data, resources, label, page_state)
        page_scan.do_calls.extend(scan.do_calls)
    prescans: dict[tuple, _Prescan] = {}
    for key, data in form_data.items():
        prescans[key] = _prescan_stream(
            data, ctx.form_resources[key], ctx.labels.get(key, "form"),
            _ContentState(fill=None, stroke=None))
    pattern_calls: list[tuple[tuple, Any, Any]] = []
    for key, data in pattern_data.items():
        scan = _prescan_stream(
            data, ctx.pattern_resources[key], ctx.labels.get(key, "pattern"),
            _ContentState(fill=_DEVICE_SPACES["gray"], stroke=_DEVICE_SPACES["gray"]))
        pattern_calls.extend(scan.do_calls)

    # 3. propagate the inherited colour spaces down the form call graph
    from collections import deque

    call_contexts: dict[tuple, list[tuple[Any, Any]]] = {}
    queue: deque[tuple[tuple, Any, Any]] = deque()
    for key, fill, stroke in page_scan.do_calls:
        queue.append((key, fill, stroke))
    for key, fill, stroke in pattern_calls:
        queue.append((key, fill, stroke))
    steps = 0
    while queue:
        key, fill, stroke = queue.popleft()
        steps += 1
        if steps > 20000:
            raise _PlateError(
                "the form XObjects refer to each other in a loop; the plate cannot "
                "be built")
        known = call_contexts.setdefault(key, [])
        if any(_space_same(fill, f) and _space_same(stroke, s) for f, s in known):
            continue
        known.append((fill, stroke))
        scan = prescans.get(key)
        if scan is None:
            continue
        for target, cf, cs in scan.do_calls:
            queue.append((target,
                          cf if cf is not None else fill,
                          cs if cs is not None else stroke))
    for key, scan in prescans.items():
        if not (scan.needs_fill or scan.needs_stroke):
            continue
        known = call_contexts.get(key, [])
        label = ctx.labels.get(key, "form")
        if not known:
            raise _PlateError(
                f"{label}: the form sets a colour (sc/scn) before setting its colour "
                f"space and it is not called from any page content; the plate cannot "
                f"be built")
        if scan.needs_fill:
            fills = _distinct_spaces([fill for fill, _s in known])
            if len(fills) > 1:
                raise _PlateError(
                    f"{label}: the form sets a fill colour with sc/scn without a colour "
                    f"space of its own and is called with different inherited colour "
                    f"spaces ({', '.join(_space_label(v) for v in fills)}); the plate "
                    f"cannot be built without guessing")
        if scan.needs_stroke:
            strokes = _distinct_spaces([stroke for _f, stroke in known])
            if len(strokes) > 1:
                raise _PlateError(
                    f"{label}: the form sets a stroke colour with SC/SCN without a "
                    f"colour space of its own and is called with different inherited "
                    f"colour spaces ({', '.join(_space_label(v) for v in strokes)}); "
                    f"the plate cannot be built without guessing")
        ctx.form_entry[key] = known[0]

    # 4. plan every stream with the resolved colour spaces
    page_state = _ContentState(fill=_DEVICE_SPACES["gray"], stroke=_DEVICE_SPACES["gray"])
    for data, label in page_streams:
        plan = _plan_stream(data, resources, label, page_state)
        plan.data = data
        ctx.content_plans.append(plan)
        ctx.merge(plan)
    for key, data in form_data.items():
        entry_fill, entry_stroke = ctx.form_entry.get(key, (None, None))
        plan = _plan_stream(data, ctx.form_resources[key],
                            ctx.labels.get(key, "form"),
                            _ContentState(fill=entry_fill, stroke=entry_stroke))
        ctx.form_plans[key] = plan
        ctx.merge(plan)
    for key, data in pattern_data.items():
        plan = _plan_stream(data, ctx.pattern_resources[key],
                            ctx.labels.get(key, "pattern"),
                            _ContentState(fill=_DEVICE_SPACES["gray"],
                                          stroke=_DEVICE_SPACES["gray"]))
        ctx.pattern_plans[key] = plan
        ctx.merge(plan)
    return ctx


# --- per-plate stream, resource and image builder --------------------------


def _edit_replacement(edit: _ColourEdit, plate: _Plate) -> bytes:
    tint = _tint_for(edit.space, edit.values, plate.key)
    if edit.kind == "fill":
        return f"/ForgePlate cs {_fmt_number(tint)} scn".encode("ascii")
    return f"/ForgePlate CS {_fmt_number(tint)} SCN".encode("ascii")


class _PlateBuilder:
    """Clones the resources of one page for one cylinder plate.

    Every cache is per plate: a form, pattern or image that carries colour is
    rewritten once for this plate and shared by all tiles that use it; an
    object that carries no colour and no colour image is shared with the
    writer's copy of the original.
    """

    def __init__(self, plate: _Plate, writer: Any, ctx: _SourceContext) -> None:
        from pypdf.generic import (ArrayObject, DictionaryObject, FloatObject,
                                   NameObject, NumberObject)

        self.plate = plate
        self.writer = writer
        self.ctx = ctx
        self.res_cache: dict[int, Any] = {}
        self.form_cache: dict[tuple, Any] = {}
        self.pattern_cache: dict[tuple, Any] = {}
        self.image_cache: dict[tuple, Any] = {}
        self.busy: set[tuple] = set()
        self.blank_ref: Any = None

        func = DictionaryObject({
            NameObject("/FunctionType"): NumberObject(2),
            NameObject("/Domain"): ArrayObject([NumberObject(0), NumberObject(1)]),
            NameObject("/C0"): ArrayObject([FloatObject(0), FloatObject(0),
                                           FloatObject(0), FloatObject(0)]),
            NameObject("/C1"): ArrayObject([FloatObject(v) for v in plate.preview]),
            NameObject("/N"): NumberObject(1),
        })
        func_ref = writer._add_object(func)
        ink = plate.ink_name.replace("/", "-") or plate.key
        cs_array = ArrayObject([
            NameObject("/Separation"),
            NameObject("/" + ink),
            NameObject("/DeviceCMYK"),
            func_ref,
        ])
        self.plate_cs_ref = writer._add_object(cs_array)

    # -- resources ---------------------------------------------------------

    def clone_resources(self, orig_res: Any) -> Any:
        from pypdf.generic import DictionaryObject, NameObject

        res = _resolve(orig_res)
        if not isinstance(res, DictionaryObject):
            res = DictionaryObject()
        cache_key = id(res)
        if cache_key in self.res_cache:
            return self.res_cache[cache_key]
        new_res = DictionaryObject()
        ref = self.writer._add_object(new_res)
        self.res_cache[cache_key] = ref

        # every cloned resource dict knows the plate ink, even when the source
        # dict had no /ColorSpace at all (a form or pattern that inherits its
        # colour space from the caller)
        cs_new = DictionaryObject()
        cs_new[NameObject(PLATE_CS_KEY)] = self.plate_cs_ref

        for key in list(res.keys()):
            name = str(key)
            raw_value = _raw(res, key)
            if name == "/ColorSpace":
                orig_cs = _resolve(raw_value)
                if isinstance(orig_cs, DictionaryObject):
                    for cs_key in list(orig_cs.keys()):
                        if str(cs_key) == PLATE_CS_KEY:
                            continue
                        cs_new[NameObject(str(cs_key))] = _to_writer(_raw(orig_cs, cs_key), self.writer)
            elif name == "/XObject":
                orig_xo = _resolve(raw_value)
                if isinstance(orig_xo, DictionaryObject):
                    xo_new = DictionaryObject()
                    for xname in list(orig_xo.keys()):
                        xraw = _raw(orig_xo, xname)
                        xobj = _resolve(xraw)
                        subtype = _decode_name(_resolve(_raw(xobj, "/Subtype")) or "")
                        if subtype == "/Image":
                            new_ref = self.get_image(xname, xraw, xobj, res)
                        elif subtype == "/Form":
                            new_ref = self.get_form(xname, xraw, xobj, ref, res)
                        else:
                            new_ref = _to_writer(xraw, self.writer)
                        xo_new[NameObject(str(xname))] = new_ref
                    new_res[NameObject(name)] = xo_new
                else:
                    new_res[NameObject(name)] = _to_writer(raw_value, self.writer)
            elif name == "/Pattern":
                orig_pat = _resolve(raw_value)
                if isinstance(orig_pat, DictionaryObject):
                    pat_new = DictionaryObject()
                    for pname in list(orig_pat.keys()):
                        praw = _raw(orig_pat, pname)
                        pobj = _resolve(praw)
                        if isinstance(pobj, DictionaryObject):
                            ptype = int(_pdf_num(_resolve(_raw(pobj, "/PatternType"))) or 1)
                            if ptype != 1:
                                raise _PlateError(
                                    f"pattern {_decode_name(pname)}: shading patterns "
                                    f"(PatternType {ptype}) are not supported")
                            new_ref = self.get_pattern(pname, praw, pobj, ref)
                        else:
                            new_ref = _to_writer(praw, self.writer)
                        pat_new[NameObject(str(pname))] = new_ref
                    new_res[NameObject(name)] = pat_new
                else:
                    new_res[NameObject(name)] = _to_writer(raw_value, self.writer)
            else:
                new_res[NameObject(name)] = _to_writer(raw_value, self.writer)
        new_res[NameObject("/ColorSpace")] = cs_new
        return ref

    # -- streams -----------------------------------------------------------

    def _stream_payload(self, src_obj: Any, plan: _StreamPlan, label: str) -> tuple[bytes, bool]:
        """Compressed stream bytes and whether a fresh FlateDecode applies."""
        if plan.edits:
            data = _read_decoded(src_obj, label)
            rewritten = _apply_edits(data, plan, self.plate)
            return _zlib.compress(rewritten, 6), True
        raw = getattr(src_obj, "_data", None)
        if isinstance(raw, (bytes, bytearray)):
            return bytes(raw), False
        data = _read_decoded(src_obj, label)
        return _zlib.compress(data, 6), True

    def get_form(self, name: Any, raw: Any, form_obj: Any, owner_res_ref: Any,
                 owner_res: Any = None) -> Any:
        from pypdf.generic import EncodedStreamObject, NameObject

        label = f"form XObject {_decode_name(name)}"
        key = _indirect_key(raw, form_obj, label)
        if key in self.form_cache:
            return self.form_cache[key]
        if key in self.busy:
            raise _PlateError(f"{label}: the form refers to itself")
        plan = self.ctx.form_plans.get(key)
        if plan is None:
            own_raw = _raw(form_obj, "/Resources")
            own = _resolve(own_raw) if own_raw is not None else None
            form_res = own if isinstance(own, DictionaryObject) \
                else (owner_res if owner_res is not None else self.ctx.resources)
            data = _read_decoded(form_obj, label)
            entry_fill, entry_stroke = self.ctx.form_entry.get(key, (None, None))
            plan = _plan_stream(data, form_res, label,
                                _ContentState(fill=entry_fill, stroke=entry_stroke))
            self.ctx.form_plans[key] = plan
            self.ctx.form_own_resources[key] = isinstance(own, DictionaryObject)
        self.busy.add(key)
        try:
            if self.ctx.form_own_resources.get(key):
                own = _resolve(_raw(form_obj, "/Resources"))
                res_ref = self.clone_resources(own)
            else:
                res_ref = owner_res_ref
            data_bytes, rewritten = self._stream_payload(form_obj, plan, label)
            new_form = EncodedStreamObject()
            new_form._data = data_bytes
            for skey in list(form_obj.keys()):
                sname = str(skey)
                if sname in ("/Length", "/Filter", "/DecodeParms", "/Resources"):
                    continue
                new_form[NameObject(sname)] = _to_writer(_raw(form_obj, skey), self.writer)
            if rewritten:
                new_form[NameObject("/Filter")] = NameObject("/FlateDecode")
            else:
                for skey in ("/Filter", "/DecodeParms"):
                    raw_value = _raw(form_obj, skey)
                    if raw_value is not None:
                        new_form[NameObject(skey)] = _to_writer(raw_value, self.writer)
            new_form[NameObject("/Resources")] = res_ref
            ref = self.writer._add_object(new_form)
            self.form_cache[key] = ref
            return ref
        finally:
            self.busy.discard(key)

    def get_pattern(self, name: Any, raw: Any, pat_obj: Any, owner_res_ref: Any) -> Any:
        from pypdf.generic import DictionaryObject, EncodedStreamObject, NameObject

        label = f"pattern {_decode_name(name)}"
        key = _indirect_key(raw, pat_obj, label)
        if key in self.pattern_cache:
            return self.pattern_cache[key]
        if key in self.busy:
            raise _PlateError(f"{label}: the pattern refers to itself")
        plan = self.ctx.pattern_plans.get(key)
        if plan is None:
            own = _resolve(_raw(pat_obj, "/Resources"))
            pres = own if isinstance(own, DictionaryObject) else self.ctx.resources
            data = _read_decoded(pat_obj, label)
            plan = _plan_stream(data, pres, label,
                                _ContentState(fill=_DEVICE_SPACES["gray"],
                                              stroke=_DEVICE_SPACES["gray"]))
            self.ctx.pattern_plans[key] = plan
            self.ctx.pattern_own_resources[key] = isinstance(own, DictionaryObject)
        self.busy.add(key)
        try:
            if self.ctx.pattern_own_resources.get(key):
                own = _resolve(_raw(pat_obj, "/Resources"))
                res_ref = self.clone_resources(own)
            else:
                res_ref = owner_res_ref
            data_bytes, rewritten = self._stream_payload(pat_obj, plan, label)
            new_pat = EncodedStreamObject()
            new_pat._data = data_bytes
            for skey in list(pat_obj.keys()):
                sname = str(skey)
                if sname in ("/Length", "/Filter", "/DecodeParms", "/Resources"):
                    continue
                new_pat[NameObject(sname)] = _to_writer(_raw(pat_obj, skey), self.writer)
            if rewritten:
                new_pat[NameObject("/Filter")] = NameObject("/FlateDecode")
            else:
                for skey in ("/Filter", "/DecodeParms"):
                    raw_value = _raw(pat_obj, skey)
                    if raw_value is not None:
                        new_pat[NameObject(skey)] = _to_writer(raw_value, self.writer)
            new_pat[NameObject("/Resources")] = res_ref
            ref = self.writer._add_object(new_pat)
            self.pattern_cache[key] = ref
            return ref
        finally:
            self.busy.discard(key)

    # -- images ------------------------------------------------------------

    def _blank_image(self) -> Any:
        from pypdf.generic import (ArrayObject, EncodedStreamObject, NameObject,
                                   NumberObject)

        if self.blank_ref is not None:
            return self.blank_ref
        stream = EncodedStreamObject()
        stream._data = _zlib.compress(b"\x00", 6)
        stream[NameObject("/Type")] = NameObject("/XObject")
        stream[NameObject("/Subtype")] = NameObject("/Image")
        stream[NameObject("/Width")] = NumberObject(1)
        stream[NameObject("/Height")] = NumberObject(1)
        stream[NameObject("/BitsPerComponent")] = NumberObject(8)
        stream[NameObject("/ColorSpace")] = self.plate_cs_ref
        stream[NameObject("/Decode")] = ArrayObject([NumberObject(0), NumberObject(1)])
        stream[NameObject("/Filter")] = NameObject("/FlateDecode")
        self.blank_ref = self.writer._add_object(stream)
        return self.blank_ref

    def get_image(self, name: Any, raw: Any, img_obj: Any, owner_res: Any) -> Any:
        label = f"image XObject {_decode_name(name)}"
        key = _indirect_key(raw, img_obj, label)
        if key in self.image_cache:
            return self.image_cache[key]
        plan = self.ctx.image_plans.get(key)
        if plan is None:
            plan = _plan_image(img_obj, owner_res, key, label)
            self.ctx.image_plans[key] = plan

        ref: Any
        if plan.is_mask:
            # a stencil mask paints with the current fill colour, which is
            # already the plate tint; the mask itself stays untouched
            ref = raw.clone(self.writer)
        else:
            space = plan.space
            target = self.plate.key
            mode = None
            channel = 0
            comps = 1
            blank = False
            keep = False
            if space.kind == "components":
                keys = list(space.keys)
                if target in keys:
                    if len(keys) == 1:
                        keep = True
                    else:
                        mode = "slice"
                        channel = keys.index(target)
                        comps = len(keys)
                elif "__all__" in keys:
                    mode = "slice"
                    channel = keys.index("__all__")
                    comps = len(keys)
                else:
                    blank = True
            elif space.kind == "gray":
                if target == "black":
                    mode = "gray_black"
                    comps = 1
                else:
                    blank = True
            elif space.kind == "cmyk":
                if target in ROLE_KEYS:
                    mode = "slice"
                    channel = ROLE_KEYS.index(target)
                    comps = 4
                else:
                    blank = True
            elif space.kind == "rgb":
                if target in ROLE_KEYS:
                    mode = "rgb"
                    channel = ROLE_KEYS.index(target)
                    comps = 3
                else:
                    blank = True
            elif space.kind == "indexed":
                if target in ROLE_KEYS:
                    raise _PlateError(
                        f"{label}: Indexed images are not separated into a cylinder plate")
                blank = True
            else:
                blank = True

            if keep:
                ref = raw.clone(self.writer)
            elif blank:
                ref = self._blank_image()
            else:
                ref = self._extract_image(plan, mode, channel, comps, img_obj)
        self.image_cache[key] = ref
        return ref

    def _extract_image(self, plan: _ImagePlan, mode: str, channel: int, comps: int,
                       img_obj: Any) -> Any:
        from pypdf.generic import (ArrayObject, EncodedStreamObject, NameObject,
                                   NumberObject)

        label = plan.label
        space = plan.space
        mask_raw = _raw(img_obj, "/Mask")
        if _resolve(mask_raw) is not None:
            raise _PlateError(
                f"{label}: the image carries a /Mask that cannot be separated without "
                f"changing the artwork; the pass is stopped")
        width = int(_pdf_num(_resolve(_raw(img_obj, "/Width"))) or 0)
        height = int(_pdf_num(_resolve(_raw(img_obj, "/Height"))) or 0)
        if width <= 0 or height <= 0:
            raise _PlateError(f"{label}: the image has no usable size")
        bpc = _pdf_num(_resolve(_raw(img_obj, "/BitsPerComponent")))
        if bpc != 8:
            raise _PlateError(
                f"{label}: the image is {bpc} bit(s) per component; only 8-bit images "
                f"are separated without re-sampling")
        filter_raw = _resolve(_raw(img_obj, "/Filter"))
        if filter_raw is None:
            filters: list[str] = []
        elif isinstance(filter_raw, (ArrayObject, list)):
            filters = [_decode_name(_resolve(item)) for item in filter_raw]
        else:
            filters = [_decode_name(filter_raw)]
        if filters in ([], ["/FlateDecode"], ["/Fl"]):
            inflate = bool(filters)
        else:
            raise _PlateError(
                f"{label}: the image is compressed with {', '.join(filters)}, which "
                f"cannot be separated channel by channel")
        parms_raw = _raw(img_obj, "/DecodeParms")
        parms = _resolve(parms_raw)
        if isinstance(parms, (ArrayObject, list)):
            parms = _resolve(list.__getitem__(parms, 0)) if len(parms) else None
        if parms is not None:
            predictor = int(_pdf_num(_resolve(_raw(parms, "/Predictor"))) or 1)
            if predictor > 1:
                raise _PlateError(
                    f"{label}: the image uses a predictor ({predictor}) that is not "
                    f"supported for channel separation")
        decode_raw = _resolve(_raw(img_obj, "/Decode"))
        decode: list[float] | None = None
        if decode_raw is not None:
            if not isinstance(decode_raw, (ArrayObject, list)):
                raise _PlateError(f"{label}: the image has an invalid /Decode array")
            decode = [float(_pdf_num(item) or 0.0) for item in decode_raw]
        src_comps = _space_component_count(space)
        if decode is not None and len(decode) != 2 * src_comps:
            raise _PlateError(
                f"{label}: the image /Decode array has {len(decode)} value(s) but "
                f"{src_comps} component(s) need {2 * src_comps}")

        def decoded(index: int, sample: int) -> float:
            value = sample / 255.0
            if decode is None:
                return value
            low = decode[2 * index]
            high = decode[2 * index + 1]
            return low + value * (high - low)

        table: bytes | None = None
        if mode != "rgb":
            out_table = bytearray(256)
            for sample in range(256):
                if mode == "gray_black":
                    tint = 1.0 - decoded(0, sample)
                else:
                    tint = decoded(channel, sample)
                out_table[sample] = int(round(_clamp01(tint) * 255.0))
            table = bytes(out_table)
        else:
            role_index = channel

        raw_data = getattr(img_obj, "_data", None)
        if not isinstance(raw_data, (bytes, bytearray)):
            raw_data = _read_decoded(img_obj, label)
        raw_data = bytes(raw_data)
        src_row = width * src_comps
        expected = src_row * height
        if inflate and src_row <= 0:
            raise _PlateError(f"{label}: the image has no data size")

        compressor = _zlib.compressobj(6)
        out_chunks: list[bytes] = []
        row_buffer = bytearray()
        produced = 0

        def consume(chunk: bytes) -> None:
            nonlocal produced
            produced += len(chunk)
            if produced > expected:
                raise _PlateError(
                    f"{label}: the image data is larger than its {width} x {height} "
                    f"size; the image cannot be separated")
            row_buffer.extend(chunk)
            while len(row_buffer) >= src_row:
                row = bytes(row_buffer[:src_row])
                del row_buffer[:src_row]
                if mode == "rgb":
                    out_row = bytearray(width)
                    for x in range(width):
                        r = decoded(0, row[3 * x])
                        g = decoded(1, row[3 * x + 1])
                        b = decoded(2, row[3 * x + 2])
                        cmyk = _rgb_to_cmyk(r, g, b)
                        out_row[x] = int(round(_clamp01(cmyk[role_index]) * 255.0))
                    out_bytes = bytes(out_row)
                elif comps == 1:
                    out_bytes = row.translate(table)
                else:
                    out_bytes = row[channel::comps].translate(table)
                    if len(out_bytes) != width:
                        raise _PlateError(f"{label}: the image row has an unexpected width")
                piece = compressor.compress(out_bytes)
                if piece:
                    out_chunks.append(piece)

        if inflate:
            decompressor = _zlib.decompressobj()

            def feed(block: bytes) -> None:
                data = decompressor.decompress(block, IMAGE_OUT_CHUNK)
                while True:
                    if data:
                        consume(data)
                    if decompressor.unconsumed_tail:
                        data = decompressor.decompress(decompressor.unconsumed_tail,
                                                       IMAGE_OUT_CHUNK)
                    else:
                        break

            try:
                for offset in range(0, len(raw_data), IMAGE_CHUNK):
                    feed(raw_data[offset:offset + IMAGE_CHUNK])
                tail = decompressor.flush()
            except _PlateError:
                raise
            except Exception as exc:
                raise _PlateError(f"{label}: the image data cannot be decompressed: {exc}")
            if tail:
                consume(tail)
            if not decompressor.eof:
                raise _PlateError(f"{label}: the compressed image data is truncated")
        else:
            for offset in range(0, len(raw_data), IMAGE_CHUNK):
                consume(raw_data[offset:offset + IMAGE_CHUNK])
        if row_buffer or produced != expected:
            raise _PlateError(
                f"{label}: the image data is {produced} byte(s) but its {width} x "
                f"{height} size needs {expected}; the image cannot be separated")
        out_chunks.append(compressor.flush())

        stream = EncodedStreamObject()
        stream._data = b"".join(out_chunks)
        stream[NameObject("/Type")] = NameObject("/XObject")
        stream[NameObject("/Subtype")] = NameObject("/Image")
        stream[NameObject("/Width")] = NumberObject(width)
        stream[NameObject("/Height")] = NumberObject(height)
        stream[NameObject("/BitsPerComponent")] = NumberObject(8)
        stream[NameObject("/ColorSpace")] = self.plate_cs_ref
        stream[NameObject("/Decode")] = ArrayObject([NumberObject(0), NumberObject(1)])
        stream[NameObject("/Filter")] = NameObject("/FlateDecode")
        for copy_key in ("/SMask", "/OC", "/Intent", "/Interpolate"):
            raw_value = _raw(img_obj, copy_key)
            if raw_value is not None:
                stream[NameObject(copy_key)] = _to_writer(raw_value, self.writer)
        return self.writer._add_object(stream)

    # -- page body ---------------------------------------------------------

    def body_stream(self) -> Any:
        from pypdf.generic import EncodedStreamObject, NameObject

        initial = 1.0 if self.plate.key == "black" else 0.0
        compressor = _zlib.compressobj(6)
        chunks: list[bytes] = []
        prefix = (f"/ForgePlate cs {_fmt_number(initial)} scn "
                  f"/ForgePlate CS {_fmt_number(initial)} SCN\n").encode("ascii")
        piece = compressor.compress(prefix)
        if piece:
            chunks.append(piece)
        for plan in self.ctx.content_plans:
            data = plan.data or b""
            view = memoryview(data)
            pos = 0
            for edit in plan.edits:
                if edit.start < pos:
                    raise _PlateError("the content stream edits overlap")
                if edit.start > pos:
                    piece = compressor.compress(view[pos:edit.start])
                    if piece:
                        chunks.append(piece)
                piece = compressor.compress(_edit_replacement(edit, self.plate))
                if piece:
                    chunks.append(piece)
                pos = edit.end
            if pos < len(data):
                piece = compressor.compress(view[pos:])
                if piece:
                    chunks.append(piece)
            piece = compressor.compress(b"\n")
            if piece:
                chunks.append(piece)
        chunks.append(compressor.flush())
        stream = EncodedStreamObject()
        stream._data = b"".join(chunks)
        stream[NameObject("/Filter")] = NameObject("/FlateDecode")
        return self.writer._add_object(stream)


# --- plate flow ------------------------------------------------------------


def _ocg_names(reader: Any) -> list[str]:
    names: list[str] = []
    try:
        root = reader.trailer["/Root"]
        ocp = _resolve(_raw(root, "/OCProperties"))
        if ocp is None:
            return names
        ocgs = _resolve(_raw(ocp, "/OCGs"))
        if not isinstance(ocgs, (list, ArrayObject)):
            return names
        for item in ocgs:
            obj = _resolve(item)
            if obj is not None:
                name = _resolve(_raw(obj, "/Name"))
                if name is not None:
                    names.append(str(name))
    except Exception:
        pass
    return names


def _plates_from_spec(spec: dict[str, Any], ink_names: dict[str, str],
                      previews: dict[str, tuple[float, float, float, float]],
                      ink_map: dict[str, str]) -> list[_Plate]:
    separations = [sep for sep in (spec.get("separations") or []) if isinstance(sep, dict)]
    if not separations:
        raise _PlateError("the job spec has no cylinder colour rows (separations)")
    ordered = sorted(separations, key=lambda item: (
        item.get("cylinder") is None,
        item.get("cylinder") if isinstance(item.get("cylinder"), (int, float)) else 0,
        item.get("row") if isinstance(item.get("row"), (int, float)) else 0,
    ))
    seen_cylinders: set[int] = set()
    plates: list[_Plate] = []
    for index, sep in enumerate(ordered):
        cylinder_raw = sep.get("cylinder")
        try:
            cylinder = int(cylinder_raw) if cylinder_raw is not None else None
        except (TypeError, ValueError):
            cylinder = None
        order_color = str(sep.get("color") or "").strip()
        if cylinder is None:
            raise _PlateError(
                f"the colour row {sep.get('row', index + 1)} ({order_color or 'no colour'}) "
                f"has no cylinder number; the plate order is unknown")
        if cylinder in seen_cylinders:
            raise _PlateError(f"two colour rows use cylinder {cylinder}")
        seen_cylinders.add(cylinder)
        key = _match_order_color(order_color, ink_names, ink_map)
        process = key in ROLE_KEYS
        ink_name = ink_names.get(key) or PROCESS_NAMES.get(key, key)
        if process:
            preview = PROCESS_PREVIEW[key]
        elif key == "white":
            preview = previews.get(key, (0.0, 0.0, 0.0, 0.0))
        else:
            preview = previews.get(key, (0.0, 0.0, 0.0, 0.5))
        plates.append(_Plate(index=index, cylinder=cylinder, order_color=order_color,
                             row=int(sep.get("row") or index + 1), key=key,
                             ink_name=ink_name, process=process, preview=preview))
    return plates


def _prune_unreachable(writer: Any) -> None:
    try:
        reachable = writer._find_reachable_objects()
    except Exception:
        return
    for index in range(len(writer._objects)):
        if index + 1 not in reachable:
            writer._objects[index] = None


def _run_plate_flow(result: Result, reader: Any, spec: dict[str, Any],
                    profile: dict[str, Any], dst: Path, stamp: str,
                    check_only: bool) -> None:
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                               NameObject, RectangleObject)

    target_w_mm = mm(spec.get("target_width_mm"))
    target_h_mm = mm(spec.get("target_height_mm"))
    if target_w_mm is None or target_w_mm <= 0:
        raise _PlateError(
            "the job spec has no target design size (target_width_mm); the artwork "
            "cannot be scaled to the sales order repeat")
    if target_h_mm is None or target_h_mm <= 0:
        raise _PlateError(
            "the job spec has no target design height (target_height_mm); the panel "
            "cannot be laid out")
    repeats = mm(spec.get("repeats"))
    steps = mm(spec.get("steps"))
    for label, value in (("repeats", repeats), ("steps", steps)):
        if value is None or value < 1 or abs(value - round(value)) > 1e-6:
            raise _PlateError(
                f"the job spec {label} ({spec.get(label)}) is not a whole number of "
                f"tiles of at least one; the panel cannot be laid out")
    cols = int(round(repeats))  # type: ignore[arg-type]
    rows = int(round(steps))    # type: ignore[arg-type]

    panel_w_mm = mm(spec.get("panel_width_mm")) or mm(spec.get("material_width_mm")) \
        or target_w_mm * cols
    panel_h_mm = mm(spec.get("panel_height_mm")) or mm(spec.get("circumference_mm")) \
        or target_h_mm * rows
    if panel_w_mm <= 0 or panel_h_mm <= 0:
        raise _PlateError("the job spec has no usable panel size (panel_width_mm / panel_height_mm)")

    bleed_mm = mm(profile.get("bleed_mm")) or 0.0
    safety_mm = mm(profile.get("safety_margin_mm")) or 0.0
    source_pref = str(profile.get("design_box_source") or "trim").lower()
    bleed_pt = bleed_mm * MM_TO_PT
    safety_pt = safety_mm * MM_TO_PT
    target_w_pt = target_w_mm * MM_TO_PT
    target_h_pt = target_h_mm * MM_TO_PT
    panel_w_pt = panel_w_mm * MM_TO_PT
    panel_h_pt = panel_h_mm * MM_TO_PT

    if abs(target_w_pt * cols - panel_w_pt) > 0.5 * MM_TO_PT:
        result.warnings.append(
            f"{cols} column(s) of the design tile cover {target_w_mm * cols:.2f} mm "
            f"but the panel is {panel_w_mm:.2f} mm wide")
    if abs(target_h_pt * rows - panel_h_pt) > 0.5 * MM_TO_PT:
        result.warnings.append(
            f"{rows} row(s) of the design tile cover {target_h_mm * rows:.2f} mm "
            f"but the panel is {panel_h_mm:.2f} mm high")

    ink_map: dict[str, str] = {}
    raw_map = profile.get("ink_map") or {}
    if isinstance(raw_map, dict):
        for key, value in raw_map.items():
            ink_map[normalise(key)] = str(value)

    source_pages = list(reader.pages)
    if len(source_pages) > 1:
        result.warnings.append(
            f"the artwork has {len(source_pages)} pages; each source page is laid out "
            f"into its own plate pages in source order")
    min_stroke_mm = mm(profile.get("min_stroke_mm")) or 0.0
    min_text_pt = mm(profile.get("min_text_pt")) or 0.0
    min_dpi = mm(profile.get("min_effective_dpi")) or 0.0

    # analyse every source page once (ink inventory, content plans, quality checks)
    contexts: list[_SourceContext] = []
    base_infos: list[dict[str, Any]] = []
    all_ink_names: dict[str, str] = {}
    all_previews: dict[str, tuple[float, float, float, float]] = {}
    all_usage: set[str] = set()
    for page_index, src_page in enumerate(source_pages):
        source_no = page_index + 1
        rotation = _pdf_num(_resolve(_raw(src_page, "/Rotate"))) or 0.0
        if abs(rotation % 360.0) > 0.01:
            raise _PlateError(
                f"page {source_no} is rotated by {rotation:g} degrees; a rotated page "
                f"cannot be laid out into cylinder plates without changing the artwork")
        media = _box_from(src_page, "mediabox")
        if media is None:
            raise _PlateError(f"page {source_no} has no usable MediaBox")
        design_box: Box | None = None
        box_used = "media"
        if source_pref in ("trim", "auto"):
            design_box = _box_from(src_page, "trimbox")
            if design_box is not None:
                box_used = "trim"
        if design_box is None and source_pref in ("bleed", "auto", "trim"):
            design_box = _box_from(src_page, "bleedbox")
            if design_box is not None:
                box_used = "bleed"
        if design_box is None:
            design_box = media
            box_used = "media"
        scale = target_w_pt / design_box.width
        actual_h_pt = design_box.height * scale

        info: dict[str, Any] = {
            "source_page": source_no,
            "design_box_source": box_used,
            "scale": round(scale, 6),
            "source_boxes_mm": {
                "media": media.as_mm(),
                "trim": (_box_from(src_page, "trimbox") or Box(0, 0, 0, 0)).as_mm(),
                "bleed": (_box_from(src_page, "bleedbox") or Box(0, 0, 0, 0)).as_mm(),
            },
            "design_repeat_mm": {
                "width": round(target_w_pt * PT_TO_MM, 3),
                "height": round(actual_h_pt * PT_TO_MM, 3),
                "requested_width": target_w_mm,
                "requested_height": target_h_mm,
            },
        }
        if abs(actual_h_pt - target_h_pt) > 0.5 * MM_TO_PT:
            result.warnings.append(
                f"page {source_no}: scaled height is {actual_h_pt * PT_TO_MM:.2f} mm "
                f"but the sales order asks for {target_h_mm:.2f} mm; the width was "
                f"matched exactly (the repeat around the cylinder), so the height "
                f"difference is real"
            )
        src_bleed = min(
            design_box.left - media.left,
            media.right - design_box.right,
            design_box.bottom - media.bottom,
            media.top - design_box.top,
        )
        if src_bleed < 0:
            src_bleed = 0.0
        src_bleed_mm = src_bleed * PT_TO_MM
        scaled_bleed_mm = src_bleed_mm * scale
        info["source_bleed_mm"] = round(src_bleed_mm, 3)
        info["scaled_source_bleed_mm"] = round(scaled_bleed_mm, 3)
        if bleed_mm > 0 and scaled_bleed_mm + 0.01 < bleed_mm:
            result.warnings.append(
                f"page {source_no}: the source only carries {src_bleed_mm:.2f} mm of "
                f"bleed ({scaled_bleed_mm:.2f} mm after scaling) but the profile asks "
                f"for {bleed_mm:.2f} mm; the area outside the trim box in the output "
                f"is empty")

        analysis = analyse_page(src_page, scale, min_stroke_mm, min_text_pt)
        images = analysis["images"]
        info["images"] = images
        if min_dpi > 0:
            values = [dpi for image in images
                      for dpi in image["effective_dpi"]
                      if dpi > 0 and not image.get("placement_approximated")]
            if images and not values:
                info["resolution_measured"] = False
                result.warnings.append(
                    f"page {source_no}: the image resolution could not be measured "
                    f"(the content stream is too big to read), so the check against "
                    f"the {min_dpi:.0f} dpi of the profile was not made")
            if values:
                lowest = min(values)
                info["lowest_effective_dpi"] = lowest
                if lowest + 0.5 < min_dpi:
                    result.warnings.append(
                        f"page {source_no}: the lowest effective image resolution after "
                        f"scaling is {lowest:.0f} dpi, below the {min_dpi:.0f} dpi the "
                        f"profile asks for")
        strokes = analysis["strokes"]
        info["strokes"] = strokes
        if min_stroke_mm > 0:
            if not analysis["checked"]:
                info["strokes_checked"] = False
                result.warnings.append(
                    f"page {source_no}: the line widths could not be measured (the "
                    f"content stream is too big to read), so the check against the "
                    f"{min_stroke_mm:.2f} mm engraving stylus was not made")
            else:
                thin = strokes.get("below_limit") or 0
                if thin:
                    result.warnings.append(
                        f"page {source_no}: {thin} line(s) or solid feature(s) are "
                        f"thinner than the {min_stroke_mm:.2f} mm engraving stylus "
                        f"(the thinnest is {strokes.get('min_mm')} mm); they will not "
                        f"hold ink on the cylinder")
        text_info = analysis["text"]
        info["text"] = text_info
        if min_text_pt > 0 and analysis["checked"]:
            small = text_info.get("below_limit") or 0
            if small:
                result.warnings.append(
                    f"page {source_no}: {small} text run(s) are smaller than "
                    f"{min_text_pt:.0f} pt (the smallest is {text_info.get('min_pt')} pt); "
                    f"the stem of the letters will be thinner than the "
                    f"{min_stroke_mm:.2f} mm stylus")

        annots_raw = _raw(src_page, "/Annots")
        annots = _resolve(annots_raw)
        if isinstance(annots, (ArrayObject, list)) and len(annots):
            result.warnings.append(
                f"page {source_no}: {len(annots)} annotation(s) are not copied to the "
                f"separated plate pages")
        ctx = _analyse_source_page(src_page, source_no)
        contexts.append(ctx)
        base_infos.append({
            "info": info, "media": media, "design_box": design_box, "scale": scale,
            "actual_h_pt": actual_h_pt,
        })
        for key, display in ctx.ink_names.items():
            all_ink_names.setdefault(key, display)
        for key, preview in ctx.previews.items():
            all_previews.setdefault(key, preview)
        all_usage.update(ctx.usage)

    plates = _plates_from_spec(spec, all_ink_names, all_previews, ink_map)
    target_keys = {plate.key for plate in plates}
    technical = [name for key, name in all_ink_names.items()
                 if key not in target_keys and key not in ("none", "__all__")
                 and key not in ROLE_KEYS
                 and key not in TECHNICAL_INK_KEYS and not key.startswith("kre")]
    ocg_layers = _ocg_names(reader)
    white_in_artwork = "white" in all_usage
    result.artwork = {
        "artwork_inks": sorted({all_ink_names[k] for k in all_ink_names
                                if k not in ("none", "__all__")}, key=str.lower),
        "plates": [
            {"cylinder": plate.cylinder, "order_color": plate.order_color,
             "artwork_ink": plate.ink_name, "ink_key": plate.key,
             "process": plate.process, "is_white": plate.is_white,
             "row": plate.row}
            for plate in plates
        ],
        "unassigned_artwork_inks": sorted(set(technical), key=str.lower),
        "ocg_layers": ocg_layers,
        "white_ink_in_artwork": white_in_artwork,
        "white_ordered": "white" in target_keys,
        "white_underprint_layer": any("white" in normalise(n) for n in ocg_layers),
        "trap_layers": [n for n in ocg_layers if "trap" in normalise(n)],
        "trap_distance_mm": profile.get("trap_distance_mm"),
        "trap_note": (
            "existing trap layers and the WHITE ink are kept as drawn; the prepress "
            "does not add, remove or change trapping"),
    }
    for plate in plates:
        if plate.key not in all_usage:
            result.warnings.append(
                f"cylinder {plate.cylinder} ({plate.order_color}) maps to "
                f"{plate.ink_name}, but the artwork does not use that ink; the plate "
                f"is empty")

    if check_only:
        # report only: still describe every output page and its boxes
        for ctx, base in zip(contexts, base_infos):
            for plate in plates:
                result.pages.append(_plate_page_info(base, plate, cols, rows,
                                                     panel_w_mm, panel_h_mm, bleed_pt,
                                                     safety_pt, len(result.pages) + 1))
        return

    # the writer is only made when something is written: the analysis above
    # also feeds --check, which must not copy a big document
    writer = PdfWriter(clone_from=reader)
    if reader.metadata:
        try:
            writer.add_metadata({k: str(v) for k, v in reader.metadata.items()
                                 if v is not None})
        except Exception:
            pass

    # the separated pages replace the original ones
    while len(writer.pages):
        writer.remove_page(0)

    root = writer.root_object
    for key in ("/Outlines", "/Names", "/Dests", "/OpenAction", "/AA", "/Threads",
                "/StructTreeRoot", "/MarkInfo", "/AcroForm", "/PageLabels"):
        try:
            if key in root:
                del root[key]
        except Exception:
            pass

    trim_left = safety_pt + bleed_pt
    trim_bottom = safety_pt + bleed_pt
    trim_right = trim_left + panel_w_pt
    trim_top = trim_bottom + panel_h_pt
    bleed_left = safety_pt
    bleed_bottom = safety_pt
    bleed_right = bleed_left + panel_w_pt + 2 * bleed_pt
    bleed_top = bleed_bottom + panel_h_pt + 2 * bleed_pt
    media_right = bleed_right + safety_pt
    media_top = bleed_top + safety_pt

    suffix = DecodedStreamObject()
    suffix.set_data(b"\nQ\n")
    suffix_ref = writer._add_object(suffix)

    out_page = 0
    for ctx, base in zip(contexts, base_infos):
        src_page = ctx.page
        design_box = base["design_box"]
        scale = base["scale"]
        group_raw = _raw(src_page, "/Group")
        for plate in plates:
            builder = _PlateBuilder(plate, writer, ctx)
            res_ref = builder.clone_resources(ctx.resources)
            body_ref = builder.body_stream()
            new_page = writer.add_blank_page(width=media_right, height=media_top)
            out_page += 1
            contents = ArrayObject()
            for row in range(rows):
                for col in range(cols):
                    origin_x = trim_left + col * target_w_pt
                    origin_y = trim_bottom + row * target_h_pt
                    tx = origin_x - scale * design_box.left
                    ty = origin_y - scale * design_box.bottom
                    prefix = DecodedStreamObject()
                    prefix.set_data((
                        f"q {_fmt_number(scale)} 0 0 {_fmt_number(scale)} "
                        f"{_fmt_number(tx)} {_fmt_number(ty)} cm\n"
                    ).encode("ascii"))
                    contents.append(writer._add_object(prefix))
                    contents.append(body_ref)
                    contents.append(suffix_ref)
            new_page[NameObject("/Contents")] = contents
            new_page[NameObject("/Resources")] = res_ref
            if group_raw is not None:
                group_obj = _to_writer(group_raw, writer)
                if group_obj is not None:
                    new_page[NameObject("/Group")] = group_obj
            new_page.mediabox = RectangleObject((0, 0, media_right, media_top))
            new_page.cropbox = RectangleObject((0, 0, media_right, media_top))
            new_page.trimbox = RectangleObject((trim_left, trim_bottom, trim_right, trim_top))
            new_page.bleedbox = RectangleObject((bleed_left, bleed_bottom, bleed_right, bleed_top))
            new_page.artbox = RectangleObject((trim_left, trim_bottom, trim_right, trim_top))
            info = _plate_page_info(base, plate, cols, rows, panel_w_mm, panel_h_mm,
                                    bleed_pt, safety_pt, out_page)
            info["output_boxes_mm"] = {
                "media": Box(0, 0, media_right, media_top).as_mm(),
                "trim": Box(trim_left, trim_bottom, trim_right, trim_top).as_mm(),
                "bleed": Box(bleed_left, bleed_bottom, bleed_right, bleed_top).as_mm(),
            }
            result.pages.append(info)
            del builder
        # the decoded page content is no longer needed once every plate of
        # this source page is written: let it go before the next page
        for plan in ctx.content_plans:
            plan.data = b""
        ctx.page = None

    if not result.ok:
        return
    title = f"{spec.get('job') or ''} {spec.get('source_filename') or ''}".strip()
    result.output_intent = _apply_output_intent(writer, profile, title, stamp)
    _prune_unreachable(writer)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    with tmp.open("wb") as handle:
        writer.write(handle)
    tmp.replace(dst)


def _plate_page_info(base: dict[str, Any], plate: _Plate, cols: int, rows: int,
                     panel_w_mm: float, panel_h_mm: float, bleed_pt: float,
                     safety_pt: float, page_no: int) -> dict[str, Any]:
    info = dict(base["info"])
    info.update({
        "page": page_no,
        "cylinder": plate.cylinder,
        "order_color": plate.order_color,
        "cylinder_row": plate.row,
        "artwork_ink": plate.ink_name,
        "ink_key": plate.key,
        "process": plate.process,
        "is_white": plate.is_white,
        "color_space": f"/Separation /{plate.ink_name}",
        "tiles": {"columns": cols, "rows": rows, "total": cols * rows},
        "panel_mm": {"width": round(panel_w_mm, 3), "height": round(panel_h_mm, 3)},
    })
    # boxes for --check as well (same formula as the real pages)
    trim_left = safety_pt + bleed_pt
    trim_bottom = safety_pt + bleed_pt
    panel_w_pt = panel_w_mm * MM_TO_PT
    panel_h_pt = panel_h_mm * MM_TO_PT
    media_right = panel_w_pt + 2 * bleed_pt + 2 * safety_pt
    media_top = panel_h_pt + 2 * bleed_pt + 2 * safety_pt
    info["output_boxes_mm"] = {
        "media": Box(0, 0, media_right, media_top).as_mm(),
        "trim": Box(trim_left, trim_bottom, trim_left + panel_w_pt,
                    trim_bottom + panel_h_pt).as_mm(),
        "bleed": Box(safety_pt, safety_pt, safety_pt + panel_w_pt + 2 * bleed_pt,
                     safety_pt + panel_h_pt + 2 * bleed_pt).as_mm(),
    }
    return info


# ---------------------------------------------------------------------------
# the prepress itself
# ---------------------------------------------------------------------------


@dataclass
class Result:
    pages: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    output_intent: dict[str, Any] = field(default_factory=dict)
    artwork: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def _build_artwork_report(reader: Any, spec: dict[str, Any],
                          profile: dict[str, Any], result: Result) -> None:
    """Build the artwork report block when separations are present.

    Maps order colours to artwork inks and reports which cylinders have
    usable artwork. All separations stay in ONE file - this is not a
    per-cylinder split. The Ohio GT Vision 3 engraves from a single page
    that carries all DeviceN / Separation colour spaces, just like the
    artist's CorelDRAW file.
    """
    ink_map: dict[str, str] = {}
    raw_map = profile.get("ink_map") or {}
    if isinstance(raw_map, dict):
        for key, value in raw_map.items():
            ink_map[normalise(key)] = str(value)

    source_pages = list(reader.pages)
    all_ink_names: dict[str, str] = {}
    all_previews: dict[str, tuple[float, float, float, float]] = {}
    all_usage: set[str] = set()
    for page_index, src_page in enumerate(source_pages):
        ctx = _analyse_source_page(src_page, page_index + 1)
        for key, display in ctx.ink_names.items():
            all_ink_names.setdefault(key, display)
        for key, preview in ctx.previews.items():
            all_previews.setdefault(key, preview)
        all_usage.update(ctx.usage)

    plates = _plates_from_spec(spec, all_ink_names, all_previews, ink_map)
    target_keys = {plate.key for plate in plates}

    technical = [name for key, name in all_ink_names.items()
                 if key not in target_keys and key not in ("none", "__all__")
                 and key not in ROLE_KEYS
                 and key not in TECHNICAL_INK_KEYS and not key.startswith("kre")]

    ocg_layers = _ocg_names(reader)
    white_in_artwork = "white" in all_usage

    result.artwork = {
        "artwork_inks": sorted({all_ink_names[k] for k in all_ink_names
                                if k not in ("none", "__all__")}, key=str.lower),
        "plates": [
            {"cylinder": plate.cylinder, "order_color": plate.order_color,
             "artwork_ink": plate.ink_name, "ink_key": plate.key,
             "process": plate.process, "is_white": plate.is_white,
             "row": plate.row}
            for plate in plates
        ],
        "unassigned_artwork_inks": sorted(set(technical), key=str.lower),
        "ocg_layers": ocg_layers,
        "white_ink_in_artwork": white_in_artwork,
        "white_ordered": "white" in target_keys,
        "white_underprint_layer": any("white" in normalise(n) for n in ocg_layers),
        "trap_layers": [n for n in ocg_layers if "trap" in normalise(n)],
        "trap_distance_mm": profile.get("trap_distance_mm"),
        "trap_note": (
            "existing trap layers and the WHITE ink are kept as drawn; the prepress "
            "does not add, remove or change trapping"),
    }

    for plate in plates:
        if plate.key not in all_usage:
            result.warnings.append(
                f"cylinder {plate.cylinder} ({plate.order_color}) maps to "
                f"{plate.ink_name}, but the artwork does not use that ink; the plate "
                f"is empty")


def prepress(
    src: Path,
    dst: Path,
    spec: dict[str, Any],
    profile: dict[str, Any],
    check_only: bool = False,
) -> Result:
    result = Result()

    # the source artwork is never written to, not even by mistake
    try:
        if not check_only and dst.exists() and src.exists() and dst.resolve() == src.resolve():
            result.errors.append(
                "the output path is the same as the source artwork; the source is "
                "never overwritten")
            return result
    except OSError:
        pass

    for check in spec.get("job_checks") or []:
        result.warnings.append(f"the job record disagrees with itself: {check}")

    source_size = src.stat().st_size if src.exists() else 0
    max_source_mb = mm(profile.get("max_source_mb")) or 4096.0
    if source_size > max_source_mb * 1024 * 1024:
        result.errors.append(
            f"the artwork is {source_size / 1024 / 1024:.0f} MB and the profile allows "
            f"{max_source_mb:.0f} MB; the file is not processed"
        )
        return result

    # The stamp of the output is the date of the source artwork, so the same
    # input always gives byte for byte the same output.
    try:
        stamp = datetime.fromtimestamp(src.stat().st_mtime, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        stamp = "1970-01-01T00:00:00Z"

    with src.open("rb") as handle:
        try:
            reader = PdfReader(handle)
        except Exception as exc:
            result.errors.append(f"source PDF cannot be opened: {exc}")
            return result
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:
                result.errors.append(f"source PDF is encrypted and cannot be opened: {exc}")
                return result

        if spec.get("separations"):
            try:
                _build_artwork_report(reader, spec, profile, result)
            except _PlateError as exc:
                result.errors.append(str(exc))
                return result

        _run_legacy_flow(result, reader, spec, profile, dst, stamp, check_only)
        return result



def _run_legacy_flow(result: Result, reader: Any, spec: dict[str, Any],
                     profile: dict[str, Any], dst: Path, stamp: str,
                     check_only: bool) -> None:
    """One page in, one page out: the original single-page behaviour."""
    target_w_mm = mm(spec.get("target_width_mm"))
    target_h_mm = mm(spec.get("target_height_mm"))
    bleed_mm = mm(profile.get("bleed_mm")) or 0.0
    safety_mm = mm(profile.get("safety_margin_mm")) or 0.0
    source_pref = str(profile.get("design_box_source") or "trim").lower()

    if target_w_mm is None or target_w_mm <= 0:
        result.errors.append(
            "the job spec has no target design size (target_width_mm); "
            "the artwork cannot be scaled to the sales order repeat"
        )
        return

    bleed_pt = bleed_mm * MM_TO_PT
    safety_pt = safety_mm * MM_TO_PT
    target_w_pt = target_w_mm * MM_TO_PT

    writer = PdfWriter(clone_from=reader)
    if reader.metadata:
        try:
            writer.add_metadata({k: str(v) for k, v in reader.metadata.items() if v is not None})
        except Exception:
            pass

    for index, page in enumerate(writer.pages):
        media = _box_from(page, "mediabox")
        if media is None:
            result.errors.append(f"page {index + 1} has no usable MediaBox")
            continue

        design_box: Box | None = None
        box_used = "media"
        if source_pref in ("trim", "auto"):
            design_box = _box_from(page, "trimbox")
            if design_box is not None:
                box_used = "trim"
        if design_box is None and source_pref in ("bleed", "auto", "trim"):
            design_box = _box_from(page, "bleedbox")
            if design_box is not None:
                box_used = "bleed"
        if design_box is None:
            design_box = media
            box_used = "media"

        scale = target_w_pt / design_box.width
        target_h_pt = target_h_mm * MM_TO_PT if target_h_mm else design_box.height * scale
        actual_h_pt = design_box.height * scale

        # Place the design repeat at (safety + bleed) and scale the artwork.
        offset_x = safety_pt + bleed_pt - scale * design_box.left
        offset_y = safety_pt + bleed_pt - scale * design_box.bottom

        page_info: dict[str, Any] = {
            "page": index + 1,
            "design_box_source": box_used,
            "scale": round(scale, 6),
            "source_boxes_mm": {
                "media": media.as_mm(),
                "trim": (_box_from(page, "trimbox") or Box(0, 0, 0, 0)).as_mm(),
                "bleed": (_box_from(page, "bleedbox") or Box(0, 0, 0, 0)).as_mm(),
            },
        }

        if target_h_mm and abs(actual_h_pt - target_h_pt) > 0.5 * MM_TO_PT:
            result.warnings.append(
                f"page {index + 1}: scaled height is {actual_h_pt * PT_TO_MM:.2f} mm but the "
                f"sales order asks for {target_h_mm:.2f} mm; the width was matched exactly "
                f"(the repeat around the cylinder), so the height difference is real"
            )
        page_info["output_repeat_mm"] = {
            "width": round(target_w_pt * PT_TO_MM, 3),
            "height": round(actual_h_pt * PT_TO_MM, 3),
            "requested_height": target_h_mm,
        }

        # bleed that the source actually carries
        src_bleed = min(
            design_box.left - media.left,
            media.right - design_box.right,
            design_box.bottom - media.bottom,
            media.top - design_box.top,
        )
        if src_bleed < 0:
            src_bleed = 0.0
        src_bleed_mm = src_bleed * PT_TO_MM
        scaled_bleed_mm = src_bleed_mm * scale
        page_info["source_bleed_mm"] = round(src_bleed_mm, 3)
        page_info["scaled_source_bleed_mm"] = round(scaled_bleed_mm, 3)
        if bleed_mm > 0 and scaled_bleed_mm + 0.01 < bleed_mm:
            result.warnings.append(
                f"page {index + 1}: the source only carries {src_bleed_mm:.2f} mm of bleed "
                f"({scaled_bleed_mm:.2f} mm after scaling) but the profile asks for "
                f"{bleed_mm:.2f} mm; the area outside the trim box in the output is empty"
            )

        # image resolution, stroke width and text size after the scale
        min_stroke_mm = mm(profile.get("min_stroke_mm")) or 0.0
        min_text_pt = mm(profile.get("min_text_pt")) or 0.0
        analysis = analyse_page(page, scale, min_stroke_mm, min_text_pt)
        images = analysis["images"]
        page_info["images"] = images
        min_dpi = mm(profile.get("min_effective_dpi")) or 0.0
        if min_dpi > 0:
            # an approximated placement says nothing about the real
            # resolution, so it is not used for the check
            values = [dpi for image in images
                      for dpi in image["effective_dpi"]
                      if dpi > 0 and not image.get("placement_approximated")]
            if images and not values:
                page_info["resolution_measured"] = False
                result.warnings.append(
                    f"page {index + 1}: the image resolution could not be measured "
                    f"(the content stream is too big to read), so the check against the "
                    f"{min_dpi:.0f} dpi of the profile was not made"
                )
            if values:
                lowest = min(values)
                page_info["lowest_effective_dpi"] = lowest
                if lowest + 0.5 < min_dpi:
                    result.warnings.append(
                        f"page {index + 1}: the lowest effective image resolution after "
                        f"scaling is {lowest:.0f} dpi, below the {min_dpi:.0f} dpi the "
                        f"profile asks for"
                    )

        # the engraving stylus: a line thinner than the stylus holds no ink
        strokes = analysis["strokes"]
        page_info["strokes"] = strokes
        if min_stroke_mm > 0:
            if not analysis["checked"]:
                page_info["strokes_checked"] = False
                result.warnings.append(
                    f"page {index + 1}: the line widths could not be measured (the content "
                    f"stream is too big to read), so the check against the {min_stroke_mm:.2f} mm "
                    f"engraving stylus was not made"
                )
            else:
                thin = strokes.get("below_limit") or 0
                if thin:
                    result.warnings.append(
                        f"page {index + 1}: {thin} line(s) or solid feature(s) are thinner "
                        f"than the {min_stroke_mm:.2f} mm engraving stylus (the thinnest is "
                        f"{strokes.get('min_mm')} mm); they will not hold ink on the cylinder"
                    )

        # small type: the stem of a letter has to be wider than the stylus
        text_info = analysis["text"]
        page_info["text"] = text_info
        if min_text_pt > 0 and analysis["checked"]:
            small = text_info.get("below_limit") or 0
            if small:
                result.warnings.append(
                    f"page {index + 1}: {small} text run(s) are smaller than "
                    f"{min_text_pt:.0f} pt (the smallest is {text_info.get('min_pt')} pt); the "
                    f"stem of the letters will be thinner than the {min_stroke_mm:.2f} mm stylus"
                )

        # triage: picture / outlined artwork has no live text to check or edit.
        # It is still processed (outlined finals are valid artwork), but the
        # report flags it so a customer proof/picture file is routed to the
        # redraw-assist + human-check workflow instead of being mistaken for
        # editable press-ready artwork.
        path_count = int((analysis.get("paths") or {}).get("count") or 0)
        live_text_runs = int(text_info.get("count") or 0)
        content_profile: dict[str, Any] = {
            "checked": bool(analysis["checked"]),
            "live_text_runs": live_text_runs,
            "raster_images": len(images),
            "drawn_paths": path_count,
            "classification": "NOT_CHECKED",
        }
        if analysis["checked"]:
            if live_text_runs > 0:
                content_profile["classification"] = "LIVE_TEXT_PRESENT"
            elif images and path_count:
                content_profile["classification"] = "NO_LIVE_TEXT_RASTER_AND_VECTOR"
            elif images:
                content_profile["classification"] = "NO_LIVE_TEXT_RASTER_ONLY"
            elif path_count:
                content_profile["classification"] = "NO_LIVE_TEXT_VECTOR_ONLY"
            else:
                content_profile["classification"] = "NO_MEASURED_ARTWORK"
            if live_text_runs == 0 and (images or path_count):
                result.warnings.append(
                    f"page {index + 1}: no live text found (0 live text runs, "
                    f"{len(images)} raster image(s), {path_count} drawn path(s), "
                    f"{content_profile['classification']}); if this is a customer proof or "
                    f"picture file, treat it as a redraw reference and verify with "
                    f"scripts/redraw_assist.py and an artist before customer proof or engraving"
                )
        page_info["content_profile"] = content_profile

        if not check_only:
            # The artwork is scaled and moved with a small content stream in
            # front of the original one, so the original bytes are never
            # rewritten. A gigabyte file therefore costs no extra memory.
            _apply_page_transform(page, (scale, 0.0, 0.0, scale, offset_x, offset_y))

            trim_left = safety_pt + bleed_pt
            trim_bottom = safety_pt + bleed_pt
            trim_right = trim_left + target_w_pt
            trim_top = trim_bottom + actual_h_pt

            bleed_left = safety_pt
            bleed_bottom = safety_pt
            bleed_right = bleed_left + target_w_pt + 2 * bleed_pt
            bleed_top = bleed_bottom + actual_h_pt + 2 * bleed_pt

            media_right = bleed_right + safety_pt
            media_top = bleed_top + safety_pt

            page.mediabox = RectangleObject((0, 0, media_right, media_top))
            page.cropbox = RectangleObject((0, 0, media_right, media_top))
            page.trimbox = RectangleObject((trim_left, trim_bottom, trim_right, trim_top))
            page.bleedbox = RectangleObject((bleed_left, bleed_bottom, bleed_right, bleed_top))
            page.artbox = RectangleObject((trim_left, trim_bottom, trim_right, trim_top))

            # annotations live in the same space and have to follow the artwork
            try:
                for annot in page.get("/Annots") or []:
                    obj = annot.get_object()
                    rect = obj.get("/Rect")
                    if rect is None:
                        continue
                    values = [float(v) for v in rect]
                    moved = [
                        scale * values[0] + offset_x,
                        scale * values[1] + offset_y,
                        scale * values[2] + offset_x,
                        scale * values[3] + offset_y,
                    ]
                    for i, value in enumerate(moved):
                        rect[i] = value
            except Exception:
                pass

        page_info["output_boxes_mm"] = {
            "media": Box(0, 0, bleed_right + safety_pt, bleed_top + safety_pt).as_mm(),
            "trim": Box(
                safety_pt + bleed_pt,
                safety_pt + bleed_pt,
                safety_pt + bleed_pt + target_w_pt,
                safety_pt + bleed_pt + actual_h_pt,
            ).as_mm(),
            "bleed": Box(
                safety_pt,
                safety_pt,
                safety_pt + target_w_pt + 2 * bleed_pt,
                safety_pt + actual_h_pt + 2 * bleed_pt,
            ).as_mm(),
        }
        result.pages.append(page_info)

    if not check_only and result.ok:
        # the output carries the profile of the print condition and the
        # PDF/X-4 identification the cylinder maker expects
        title = f"{spec.get('job') or ''} {spec.get('source_filename') or ''}".strip()
        result.output_intent = _apply_output_intent(writer, profile, title, stamp)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        with tmp.open("wb") as handle:
            writer.write(handle)
        tmp.replace(dst)





# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Forge prepress core")
    parser.add_argument("--input", required=True, help="artwork file (PDF)")
    parser.add_argument("--job-spec", required=True, help="<pass id>.job.json written by the worker")
    parser.add_argument("--output", help="output PDF (not needed with --check)")
    parser.add_argument("--profiles", help="profiles.json (defaults to the path in the job spec)")
    parser.add_argument("--report", help="where to write the JSON report")
    parser.add_argument("--check", action="store_true", help="report only, write nothing")
    args = parser.parse_args(argv)

    src = Path(args.input)
    if not src.is_file():
        print(f"input not found: {src}", file=sys.stderr)
        return EXIT_ERROR

    spec_path = Path(args.job_spec)
    if not spec_path.is_file():
        print(f"job spec not found: {spec_path}", file=sys.stderr)
        return EXIT_ERROR
    spec = load_json(spec_path)

    profiles_path = args.profiles or spec.get("profiles_path")
    if not profiles_path:
        print("no profiles.json given and none in the job spec", file=sys.stderr)
        return EXIT_ERROR
    profiles = load_json(Path(profiles_path))

    context = {
        "customer": spec.get("customer"),
        "substrate": substrate_class(
            spec.get("print_on"), profiles.get("substrate_map") or {}
        ),
        "press": spec.get("press") or profiles.get("press"),
        "job_type": spec.get("job_type"),
    }
    profile = resolve_profile(profiles, context)

    if args.check:
        dst = Path(str(src) + ".check")
    elif not args.output:
        print("--output is required unless --check is used", file=sys.stderr)
        return EXIT_ERROR
    else:
        dst = Path(args.output)

    with _apply_big_file_limits():
        result = prepress(src, dst, spec, profile, check_only=args.check)

    report = {
        "tool": TOOL,
        "version": TOOL_VERSION,
        "generated_on": spec.get("generated_on"),
        "pass_id": spec.get("pass_id"),
        "job": spec.get("job"),
        "customer": spec.get("customer"),
        "action_code": spec.get("action_code"),
        "input": str(src),
        "input_bytes": src.stat().st_size if src.exists() else 0,
        "input_sha256": sha256_of(src),
        "output": None if args.check else str(dst),
        "output_sha256": None if args.check or not dst.exists() else sha256_of(dst),
        "target": {
            "width_mm": mm(spec.get("target_width_mm")),
            "height_mm": mm(spec.get("target_height_mm")),
            "from": spec.get("target_source"),
        },
        "profile": profile,
        "pages": result.pages,
        "artwork": result.artwork,
        "warnings": result.warnings,
        "source_warnings": list(SOURCE_WARNINGS),
        "errors": result.errors,
        "output_intent": result.output_intent,
        "ok": result.ok,
    }

    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(json.dumps({k: report[k] for k in ("ok", "target", "warnings", "errors")}, indent=2))
    if result.errors:
        return EXIT_ERROR
    if result.warnings:
        return EXIT_WARNING
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
