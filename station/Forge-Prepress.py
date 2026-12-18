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
TOOL_VERSION = 1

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
    """Merge defaults with the first matching override (later overrides win)."""
    defaults = dict(profiles.get("defaults") or {})
    resolved: dict[str, Any] = {
        "bleed_mm": mm(defaults.get("bleed_mm")) or 0.0,
        "trap_profile": defaults.get("trap_profile") or "gravure_standard",
        "sep_order": list(defaults.get("sep_order") or ["C", "M", "Y", "K"]),
        "output_dpi": mm(defaults.get("output_dpi")) or 200.0,
        "safety_margin_mm": mm(defaults.get("safety_margin_mm")) or 0.0,
        "design_box_source": defaults.get("design_box_source") or "trim",
        "min_effective_dpi": mm(defaults.get("min_effective_dpi")) or 0.0,
        "matched_overrides": [],
    }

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


def _pdfx_xmp(output_intent_name: str, title: str) -> str:
    """The XMP packet that identifies the file as PDF/X-4."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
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


def _apply_output_intent(writer: Any, profile: dict[str, Any], title: str) -> dict[str, Any]:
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
    metadata.set_data(_pdfx_xmp(name, title).encode("utf-8"))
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
# the prepress itself
# ---------------------------------------------------------------------------


@dataclass
class Result:
    pages: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    output_intent: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def prepress(
    src: Path,
    dst: Path,
    spec: dict[str, Any],
    profile: dict[str, Any],
    check_only: bool = False,
) -> Result:
    result = Result()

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

    reader = PdfReader(str(src))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:
            result.errors.append(f"source PDF is encrypted and cannot be opened: {exc}")
            return result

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
        return result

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
        result.output_intent = _apply_output_intent(writer, profile, title)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        with tmp.open("wb") as handle:
            writer.write(handle)
        tmp.replace(dst)

    return result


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
