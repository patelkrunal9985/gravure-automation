#!/usr/bin/env python3
"""Forge Separation page splitter.

Takes the PitStop-transformed single-page composite PDF (DeviceN / Separation
colour spaces preserved by ``Forge Separation.eal`` action 4339) and produces
the multi-page separation output required by the sales order colour table:

  page 1   : the full-colour composite, unchanged (same size, boxes, artwork).
  page 2.. : one page per Sales Order colour row, in cylinder/sequence order,
             showing only that ink's artwork.

Every colour page keeps page 1's page size, boxes and artwork position. Nothing
is tiled to a cylinder panel and nothing is scaled. Non-printing spaces
(Kre *, Dimensions and text, None) never print. White ink is shown in grey on
its separation page. The source PDF is never modified. No ``/ForgePlate`` is
ever written.

Real colour separation only: vector colour operations are rewritten so that,
on a given ink's page, only that ink's component paints (all other components
are zeroed) while the original DeviceN / Separation colour spaces are
preserved. Images are split to their target-ink channel where the image's
colour space carries that ink, otherwise blanked.

Run::

    python forge_separation_split.py \\
        --input <staged composite pdf> \\
        --output <multi-page pdf> \\
        --job-spec <pass id>.job.json \\
        --profiles profiles.json \\
        --report <pass id>.report.json

Exit codes: 0 = ok, 1 = warning, 2 = error.
"""

from __future__ import annotations

import argparse
import json
import sys
import zlib as _zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    EncodedStreamObject,
    IndirectObject,
    NameObject,
    NumberObject,
    RectangleObject,
)

# Reuse the separation checker's ink matching / analysis so both sides agree
# on which artwork ink a Sales Order colour row names.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import forge_separation_check as check  # noqa: E402

ROLE_KEYS = ("cyan", "magenta", "yellow", "black")
PROCESS_NAMES = {"cyan": "Cyan", "magenta": "Magenta",
                 "yellow": "Yellow", "black": "Black"}
TECHNICAL_INK_KEYS = {"dimensionsandtext"}

WHITE_GRAY_TINT = 0.5  # white ink is shown as 50 % grey on its separation page

EXIT_OK = 0
EXIT_WARNING = 1
EXIT_ERROR = 2


def _clamp01(value: float) -> float:
    if value != value:
        return 0.0
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return float(value)


def _rgb_to_cmyk(r: float, g: float, b: float) -> tuple[float, float, float, float]:
    c = 1.0 - _clamp01(r)
    m = 1.0 - _clamp01(g)
    y = 1.0 - _clamp01(b)
    k = min(c, m, y)
    if k >= 1.0:
        return (0.0, 0.0, 0.0, 1.0)
    return ((c - k) / (1.0 - k), (m - k) / (1.0 - k), (y - k) / (1.0 - k), k)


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


def _apply_big_file_limits() -> Any:
    try:
        from pypdf._configuration import apply_configuration
    except Exception:  # pragma: no cover - depends on the pypdf version
        return __import__("contextlib").nullcontext()
    return apply_configuration(**BIG_FILE_LIMITS)


# ---------------------------------------------------------------------------
# colour space model
# ---------------------------------------------------------------------------

@dataclass
class _Space:
    """A resolved colour space used by one page's resources."""
    kind: str  # gray | rgb | cmyk | separation | devicen | pattern | indexed | iccbased | none
    name: str = ""          # separation ink name / devicen space key
    names: tuple[str, ...] = ()  # devicen component names
    alt: "_Space | None" = None  # alternate device space
    ncomp: int = 0          # number of numeric components

    def component_index(self, key: str) -> int | None:
        """Index of a normalised ink key within this space, or None."""
        if self.kind == "devicen":
            for index, name in enumerate(self.names):
                if check.normalise(name) == key:
                    return index
        return None

    def target_tint(self, target_key: str, values: tuple[float, ...]) -> float:
        """The tint of ``target_key`` implied by ``values`` in this space."""
        if self.kind == "separation":
            if check.normalise(self.name) == target_key:
                return _clamp01(values[0]) if values else 0.0
            return 0.0
        if self.kind == "devicen":
            idx = self.component_index(target_key)
            if idx is not None and idx < len(values):
                return _clamp01(values[idx])
            return 0.0
        if self.kind == "gray":
            if target_key == "black":
                return _clamp01(1.0 - (values[0] if values else 0.0))
            return 0.0
        if self.kind == "cmyk" and target_key in ROLE_KEYS and len(values) >= 4:
            return _clamp01(values[ROLE_KEYS.index(target_key)])
        if self.kind == "rgb" and target_key in ROLE_KEYS and len(values) >= 3:
            c, _m, _y, _k = _rgb_to_cmyk(*values[:3])
            if target_key == "cyan":
                return c
            if target_key == "magenta":
                return m
            if target_key == "yellow":
                return y
            return k
        return 0.0

    def component_count(self) -> int:
        if self.kind == "gray":
            return 1
        if self.kind == "rgb":
            return 3
        if self.kind == "cmyk":
            return 4
        if self.kind == "separation":
            return 1
        if self.kind == "devicen":
            return len(self.names)
        return 0


def _decode_name(value: Any) -> str:
    return check.display_name(value)


def _resolve(value: Any, reader: PdfReader) -> Any:
    current = value
    for _ in range(16):
        if isinstance(current, IndirectObject):
            current = current.get_object()
        else:
            break
    return current


def _raw(d: Any, key: Any) -> Any:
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


def _arr(seq: Any, index: int) -> Any:
    try:
        return list.__getitem__(seq, index)
    except (IndexError, TypeError):
        return None


def _parse_space(value: Any, resources: Any, reader: PdfReader,
                 seen: set[str] | None = None) -> _Space:
    """Resolve one colour-space value (name or array) into a :class:`_Space`."""
    seen = set() if seen is None else set(seen)
    value = _resolve(value, reader)
    if value is None:
        return _Space(kind="none")
    if isinstance(value, (str, NameObject)):
        name = _decode_name(value)
        if name in ("/DeviceGray", "DeviceGray", "/G", "G"):
            return _Space(kind="gray", name="gray", ncomp=1)
        if name in ("/DeviceRGB", "DeviceRGB", "/RGB", "RGB"):
            return _Space(kind="rgb", name="rgb", ncomp=3)
        if name in ("/DeviceCMYK", "DeviceCMYK", "/CMYK", "CMYK"):
            return _Space(kind="cmyk", name="cmyk", ncomp=4)
        if name == "/Pattern":
            return _Space(kind="pattern", name="pattern")
        if name in seen:
            return _Space(kind="none")
        seen.add(name)
        csd = _resolve(_raw(resources, "/ColorSpace"), reader) if resources is not None else None
        if isinstance(csd, DictionaryObject):
            # named colour spaces are stored with a leading slash (e.g. /CS1)
            entry = _raw(csd, "/" + name.lstrip("/"))
            if entry is not None:
                return _parse_space(entry, resources, reader, seen)
        return _Space(kind="none", name=name)
    if isinstance(value, (ArrayObject, list)):
        if not value:
            return _Space(kind="none")
        # _decode_name strips the leading slash; compare case-insensitively.
        head = _decode_name(_resolve(_arr(value, 0), reader))
        hn = head.lower().lstrip("/")
        if hn in ("devicergray", "devicegray", "g", "gray"):
            return _Space(kind="gray", name="gray", ncomp=1)
        if hn in ("devicergb", "rgb"):
            return _Space(kind="rgb", name="rgb", ncomp=3)
        if hn in ("devicecmyk", "cmyk"):
            return _Space(kind="cmyk", name="cmyk", ncomp=4)
        if hn in ("calgray",):
            return _Space(kind="gray", name="gray", ncomp=1)
        if hn in ("calrgb",):
            return _Space(kind="rgb", name="rgb", ncomp=3)
        if hn == "pattern":
            return _Space(kind="pattern", name="pattern")
        if hn == "separation":
            name = _decode_name(_resolve(_arr(value, 1), reader))
            return _Space(kind="separation", name=name, ncomp=1)
        if hn == "devicen":
            names_raw = _resolve(_arr(value, 1), reader)
            names = tuple(_decode_name(item) for item in names_raw) \
                if isinstance(names_raw, (ArrayObject, list)) else ()
            names = tuple(n for n in names if n)
            return _Space(kind="devicen", name="devicen", names=names,
                          ncomp=len(names))
        if hn == "indexed":
            base = _parse_space(_arr(value, 1), resources, reader, seen)
            return base if base.kind != "none" else _Space(kind="indexed", ncomp=1)
        if hn == "iccbased":
            return _Space(kind="iccbased", name="iccbased", ncomp=1)
        return _Space(kind="none")
    return _Space(kind="none")


# ---------------------------------------------------------------------------
# ink target
# ---------------------------------------------------------------------------

@dataclass
class _InkTarget:
    key: str
    display: str
    order_color: str
    cylinder: int | None
    row: int
    is_process: bool
    is_white: bool

    @property
    def sep_space_name(self) -> str:
        """A resource name for this ink's Separation colour space."""
        return "/Sep_" + self.key


# ---------------------------------------------------------------------------
# content stream tokenizer (metadata only, strings skipped as one token)
# ---------------------------------------------------------------------------

_CONTENT_TOKEN = __import__("re").compile(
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


def _tokenize(data: bytes, label: str):
    """Yield (kind, raw, start, end); strings are skipped as one token."""
    pos = 0
    size = len(data)
    while pos < size:
        match = _CONTENT_TOKEN.match(data, pos)
        if match is None:
            raise ValueError(f"{label}: unexpected byte in content stream at {pos}")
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
                if char == 0x5C:  # backslash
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
                raise ValueError(f"{label}: unterminated string in content stream")
            continue
        yield (kind, raw, start, pos)


def _fmt_number(value: float) -> str:
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    if text in ("", "-0"):
        return "0"
    return text


# ---------------------------------------------------------------------------
# stream rewriting for one ink
# ---------------------------------------------------------------------------

_NUMERIC_COLOUR_OPS = {
    b"g": ("fill", "gray", 1), b"G": ("stroke", "gray", 1),
    b"rg": ("fill", "rgb", 3), b"RG": ("stroke", "rgb", 3),
    b"k": ("fill", "cmyk", 4), b"K": ("stroke", "cmyk", 4),
}
_OPERAND_WORDS = {"true", "false", "null"}


def _read_decoded(stream: Any, label: str) -> bytes:
    try:
        data = stream.get_data()
    except Exception as exc:
        raise ValueError(f"{label}: the stream cannot be read: {exc}") from exc
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError(f"{label}: the stream has no data")
    return bytes(data)


def _operand_numbers(operands: list[tuple[str, bytes]], op: bytes, label: str) -> tuple[float, ...]:
    out = []
    for kind, raw in operands:
        if kind != "num":
            raise ValueError(f"{label}: operator {op.decode('latin-1')} needs numeric operands")
        out.append(float(raw))
    return tuple(out)


def _tint_vector(space: _Space, target: _InkTarget,
                 values: tuple[float, ...]) -> tuple[float, ...]:
    """Return a component vector where only ``target`` ink paints.

    Every component that is not the target ink is zeroed. For process inks in
    gray/rgb/cmyk spaces the matching channel keeps its tint. For spot/separation
    inks only the target separation's component keeps its tint; all other
    components in the same DeviceN/separation set are zeroed.
    """
    ncomp = space.component_count()
    vector = [0.0] * ncomp
    tint = space.target_tint(target.key, values)
    if target.is_white:
        # white ink is shown in grey on its separation page
        base = space.target_tint(target.key, values)
        tint = WHITE_GRAY_TINT if base > 0.0 else 0.0

    if space.kind == "separation":
        if check.normalise(space.name) == target.key:
            vector[0] = tint
    elif space.kind == "devicen":
        idx = space.component_index(target.key)
        if idx is not None and idx < ncomp:
            vector[idx] = tint
    elif space.kind == "gray":
        if target.key == "black":
            vector[0] = tint
    elif space.kind == "cmyk" and target.key in ROLE_KEYS and ncomp == 4:
        vector[ROLE_KEYS.index(target.key)] = tint
    elif space.kind == "rgb" and target.key in ROLE_KEYS and ncomp == 3:
        vector[ROLE_KEYS.index(target.key)] = tint
    return tuple(vector)


def _colour_op_for(space: _Space, op: bytes) -> bytes:
    """The colour-setting operator to emit for a given colour space kind,
    prefixed with a separating space."""
    if space.kind == "rgb":
        return b" rg" if op in (b"rg", b"RG") else b" RG"
    if space.kind == "cmyk":
        return b" k" if op in (b"k", b"K") else b" K"
    # gray, separation, devicen -> scn / SCN
    return b" scn" if op in (b"sc", b"scn", b"g", b"G") else b" SCN"


def _rewrite_stream_for_ink(data: bytes, resources: Any, reader: PdfReader,
                            writer: PdfWriter, target: _InkTarget,
                            image_map: dict[str, Any], form_map: dict[str, Any]) -> bytes:
    """Rewrite one content stream so only ``target`` ink paints.

    Colour-space setting ops (cs / CS / csn / CSN) are left untouched so the
    original DeviceN / Separation spaces stay referenced. Colour value ops
    (sc / SC / scn / SCN / g / G / rg / RG / k / K) are replaced so that only
    the target ink's component is nonzero; everything else is zeroed. XObject
    names used with ``Do`` are mapped to per-ink versions.
    """
    edits: list[tuple[int, int, bytes]] = []
    state_fill: _Space | None = None
    state_stroke: _Space | None = None
    stack: list[tuple[_Space | None, _Space | None]] = []

    operands: list[tuple[str, bytes]] = []
    operand_start: int | None = None

    def add_edit(start: int, end: int, replacement: bytes) -> None:
        if start < 0:
            start = 0
        edits.append((start, end, replacement))

    def current_space(kind: str) -> _Space | None:
        return state_fill if kind == "fill" else state_stroke

    def set_space(kind: str, space: _Space) -> None:
        nonlocal state_fill, state_stroke
        if kind == "fill":
            state_fill = space
        else:
            state_stroke = space

    for tok_kind, tok_raw, start, end in _tokenize(data, "stream"):
        if tok_kind in ("num", "name", "str", "hex"):
            operands.append((tok_kind, tok_raw))
            if operand_start is None:
                operand_start = start
            continue
        if tok_kind == "word":
            text = tok_raw.decode("latin-1")
            if text in _OPERAND_WORDS:
                operands.append(("word", tok_raw))
                continue
            op = tok_raw
            if op == b"q":
                stack.append((state_fill, state_stroke))
                operands = []
                operand_start = None
                continue
            if op == b"Q":
                if stack:
                    state_fill, state_stroke = stack.pop()
                operands = []
                operand_start = None
                continue
            if op == b"Do":
                # /XObjectName Do  -> map to per-ink name replacement.
                if operands and operands[-1][0] == "name":
                    raw_name = _decode_name(operands[-1][1])
                    new_name = raw_name + "_" + target.key
                    edit_start = operand_start if operand_start is not None else start
                    add_edit(edit_start, end,
                             b"/" + new_name.encode("ascii") + b" Do")
                operands = []
                operand_start = None
                continue
            if op in (b"cs", b"CS"):
                which = "fill" if op == b"cs" else "stroke"
                if len(operands) == 1 and operands[0][0] == "name":
                    space = _parse_space(_decode_name(operands[0][1]), resources, reader)
                    set_space(which, space)
                operands = []
                operand_start = None
                continue
            if op in (b"csn", b"CSN"):
                which = "fill" if op == b"csn" else "stroke"
                if len(operands) == 1 and operands[0][0] == "name":
                    space = _parse_space(_decode_name(operands[0][1]), resources, reader)
                    set_space(which, space)
                operands = []
                operand_start = None
                continue
            if op in _NUMERIC_COLOUR_OPS:
                which, _space_kind, _expected = _NUMERIC_COLOUR_OPS[op]
                space = current_space(which)
                if space is not None and space.kind != "pattern":
                    values = _operand_numbers(operands, op, "stream")
                    vector = _tint_vector(space, target, values)
                    repl = b" ".join(_fmt_number(v).encode("ascii") for v in vector)
                    repl += _colour_op_for(space, op)
                    start_edit = operand_start if operand_start is not None else start
                    add_edit(start_edit, end, repl)
                operands = []
                operand_start = None
                continue
            if op in (b"sc", b"SC", b"scn", b"SCN"):
                which = "fill" if op in (b"sc", b"scn") else "stroke"
                space = current_space(which)
                if space is not None and space.kind != "pattern":
                    values = _operand_numbers(operands, op, "stream")
                    vector = _tint_vector(space, target, values)
                    repl = b" ".join(_fmt_number(v).encode("ascii") for v in vector)
                    repl += _colour_op_for(space, op)
                    start_edit = operand_start if operand_start is not None else start
                    add_edit(start_edit, end, repl)
                operands = []
                operand_start = None
                continue
            # other operators: drop operands
            operands = []
            operand_start = None
            continue
        # any other token kind is ignored

    parts: list[bytes] = []
    pos = 0
    for start, end, replacement in sorted(edits):
        if start < pos:
            continue
        parts.append(data[pos:start])
        parts.append(replacement)
        pos = end
    parts.append(data[pos:])
    return b"".join(parts)


# ---------------------------------------------------------------------------
# image helpers
# ---------------------------------------------------------------------------

def _blank_image(writer: PdfWriter, space_name: str) -> Any:
    stream = EncodedStreamObject()
    stream._data = _zlib.compress(b"\x00", 6)
    stream[NameObject("/Type")] = NameObject("/XObject")
    stream[NameObject("/Subtype")] = NameObject("/Image")
    stream[NameObject("/Width")] = NumberObject(1)
    stream[NameObject("/Height")] = NumberObject(1)
    stream[NameObject("/BitsPerComponent")] = NumberObject(8)
    stream[NameObject("/ColorSpace")] = NameObject(space_name)
    stream[NameObject("/Decode")] = ArrayObject([NumberObject(0), NumberObject(1)])
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    return writer._add_object(stream)


def _extract_image_channel(img_obj: Any, reader: PdfReader, writer: PdfWriter,
                           space: _Space, channel_index: int,
                           space_name: str) -> Any:
    """Decode one image and write a single-component image of one channel."""
    def read_num(obj: Any) -> float:
        obj = _resolve(obj, reader)
        try:
            return float(obj)
        except (TypeError, ValueError):
            return 0.0

    mask_raw = _raw(img_obj, "/Mask")
    if _resolve(mask_raw, reader) is not None:
        return _blank_image(writer, space_name)
    width = int(read_num(_raw(img_obj, "/Width")) or 0)
    height = int(read_num(_raw(img_obj, "/Height")) or 0)
    if width <= 0 or height <= 0:
        return _blank_image(writer, space_name)
    bpc = read_num(_raw(img_obj, "/BitsPerComponent"))
    if bpc != 8:
        return _blank_image(writer, space_name)

    src_comps = space.component_count() or 1
    raw_data = getattr(img_obj, "_data", None)
    if not isinstance(raw_data, (bytes, bytearray)):
        try:
            raw_data = img_obj.get_data()
        except Exception:
            return _blank_image(writer, space_name)
    raw_data = bytes(raw_data)

    src_row = width * src_comps
    expected = src_row * height
    decompressor = _zlib.decompressobj()
    out_rows: list[bytes] = []
    row_buffer = bytearray()
    produced = 0

    def consume(data: bytes) -> None:
        nonlocal produced
        produced += len(data)
        row_buffer.extend(data)
        while len(row_buffer) >= src_row:
            row = bytes(row_buffer[:src_row])
            del row_buffer[:src_row]
            out = bytearray(width)
            for x in range(width):
                base = channel_index + x * src_comps
                if space.kind == "gray":
                    val = row[x] / 255.0
                elif space.kind == "cmyk" or space.kind == "devicen":
                    val = row[base] / 255.0 if base < len(row) else 0.0
                elif space.kind == "rgb":
                    r = row[3 * x] / 255.0
                    g = row[3 * x + 1] / 255.0
                    b = row[3 * x + 2] / 255.0
                    c, m, y, k = _rgb_to_cmyk(r, g, b)
                    val = (c, m, y, k)[channel_index]
                else:
                    val = 0.0
                out[x] = int(round(_clamp01(val) * 255))
            out_rows.append(bytes(out))

    try:
        for offset in range(0, len(raw_data), 256 * 1024):
            chunk = decompressor.decompress(raw_data[offset:offset + 256 * 1024])
            if chunk:
                consume(chunk)
        tail = decompressor.flush()
        if tail:
            consume(tail)
    except Exception:
        return _blank_image(writer, space_name)
    if not decompressor.eof or produced != expected or row_buffer:
        return _blank_image(writer, space_name)

    stream = EncodedStreamObject()
    stream._data = _zlib.compress(b"".join(out_rows), 6)
    stream[NameObject("/Type")] = NameObject("/XObject")
    stream[NameObject("/Subtype")] = NameObject("/Image")
    stream[NameObject("/Width")] = NumberObject(width)
    stream[NameObject("/Height")] = NumberObject(height)
    stream[NameObject("/BitsPerComponent")] = NumberObject(8)
    stream[NameObject("/ColorSpace")] = NameObject(space_name)
    stream[NameObject("/Decode")] = ArrayObject([NumberObject(0), NumberObject(1)])
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    return writer._add_object(stream)


# ---------------------------------------------------------------------------
# resources per ink
# ---------------------------------------------------------------------------

def _source_cache_key(raw: Any, new_name: str) -> tuple[Any, ...]:
    """Identity of a source XObject plus its local per-ink resource name."""
    if isinstance(raw, IndirectObject):
        return ("ref", getattr(raw, "idnum", None),
                getattr(raw, "generation", 0), new_name)
    return ("direct", id(raw), new_name)


def _cleanup_color_space(cs: Any, writer: PdfWriter) -> Any:
    """Return a cleaned copy of a ColorSpace dictionary.

    PitStop's "Separate channels – preserve spots" action can add DeviceN
    colour spaces whose component list contains ``/None``. ``/None`` is not a
    valid DeviceN component colour space and causes Adobe to reject the file.
    Replace ``/None`` with ``/DeviceGray`` so the space stays valid while
    keeping all colour spaces referenced by content intact.
    """
    if not isinstance(cs, DictionaryObject):
        return cs
    out = DictionaryObject()
    for key in cs.keys():
        val = _raw(cs, key)
        if isinstance(val, ArrayObject) and len(val) > 1 and str(val[0]) == "/DeviceN":
            comps = val[1]
            cleaned = ArrayObject([
                NameObject("/DeviceGray") if str(c) == "/None" else _to_writer(c, writer)
                for c in comps
            ])
            out[NameObject(str(key))] = ArrayObject([
                NameObject("/DeviceN"), cleaned,
                NameObject("/DeviceCMYK"), _to_writer(val[2], writer) if len(val) > 2 else None,
                _to_writer(val[3], writer) if len(val) > 3 else None,
            ])
        else:
            out[NameObject(str(key))] = _to_writer(val, writer)
    return out


def _clone_resources_for_ink(resources: Any, reader: PdfReader, writer: PdfWriter,
                             target: _InkTarget, image_map: dict[Any, Any],
                             form_map: dict[Any, Any],
                             parent_resources: Any = None) -> DictionaryObject:
    """Build the resource dictionary for one ink page / form.

    The original resources are cloned and extended with per-ink Separation
    spaces (for images) and per-ink XObject references (images split to the
    target channel, forms rewritten recursively). Vector content keeps the
    original spaces (components zeroed except the target ink), so all original
    DeviceN / Separation spaces are preserved.
    """
    res = _resolve(resources, reader)
    if not isinstance(res, DictionaryObject):
        if parent_resources is not None and parent_resources is not resources:
            return _clone_resources_for_ink(parent_resources, reader, writer,
                                            target, image_map, form_map)
        res = DictionaryObject()

    new_res = DictionaryObject()

    # --- every other resource category is cloned unchanged ---
    for key in list(res.keys()):
        sname = str(key)
        if sname in ("/ColorSpace", "/XObject"):
            continue
        new_res[NameObject(sname)] = _to_writer(_raw(res, key), writer)

    # --- ColorSpace: clone originals, add a Separation space per target ink --
    orig_cs = _resolve(_raw(res, "/ColorSpace"), reader)
    cs_new = DictionaryObject()
    if isinstance(orig_cs, DictionaryObject):
        for cs_key in list(orig_cs.keys()):
            cs_new[NameObject(str(cs_key))] = _cleanup_color_space(
                _raw(orig_cs, cs_key), writer)
    # a Separation space for the target ink (used by split images)
    func = DictionaryObject({
        NameObject("/FunctionType"): NumberObject(2),
        NameObject("/Domain"): ArrayObject([NumberObject(0), NumberObject(1)]),
        NameObject("/C0"): ArrayObject([NumberObject(0)] * 4),
        NameObject("/C1"): ArrayObject([NumberObject(0), NumberObject(0),
                                        NumberObject(0), NumberObject(1)]),
        NameObject("/N"): NumberObject(1),
    })
    func_ref = writer._add_object(func)
    sep_array = ArrayObject([
        NameObject("/Separation"), NameObject(target.sep_space_name),
        NameObject("/DeviceCMYK"), func_ref,
    ])
    cs_new[NameObject(target.sep_space_name)] = sep_array
    new_res[NameObject("/ColorSpace")] = cs_new

    # --- XObject: clone, replacing images / forms with per-ink versions ---
    orig_xo = _resolve(_raw(res, "/XObject"), reader)
    xo_new = DictionaryObject()
    if isinstance(orig_xo, DictionaryObject):
        for xname in list(orig_xo.keys()):
            xraw = _raw(orig_xo, xname)
            xobj = _resolve(xraw, reader)
            if not isinstance(xobj, DictionaryObject):
                new_name = str(xname) + "_" + target.key
                xo_new[NameObject(new_name)] = _to_writer(xraw, writer)
                continue
            subtype = _decode_name(_resolve(_raw(xobj, "/Subtype"), reader) or "")
            subtype = subtype.lstrip("/")
            if subtype == "Image":
                new_name, new_ref = _image_for_ink(xname, xraw, xobj, reader, writer,
                                                   target, image_map)
                xo_new[NameObject(new_name)] = new_ref
            elif subtype == "Form":
                new_name, new_ref = _form_for_ink(xname, xraw, xobj, reader, writer,
                                                  target, image_map, form_map,
                                                  parent_resources=res)
                xo_new[NameObject(new_name)] = new_ref
            else:
                # Content streams are rewritten to the per-ink name for every
                # Do operator; keep the renamed resource for other subtypes.
                new_name = str(xname) + "_" + target.key
                xo_new[NameObject(new_name)] = _to_writer(xraw, writer)
    new_res[NameObject("/XObject")] = xo_new

    return new_res


def _to_writer(value: Any, writer: PdfWriter) -> Any:
    if value is None:
        return None
    if isinstance(value, IndirectObject):
        return value.clone(writer)
    if isinstance(value, DictionaryObject) and not isinstance(value, EncodedStreamObject):
        out = DictionaryObject()
        for key in value.keys():
            out[NameObject(str(key))] = _to_writer(_raw(value, key), writer)
        return out
    if isinstance(value, (ArrayObject, list)):
        return ArrayObject([_to_writer(item, writer) for item in value])
    return value


# ---------------------------------------------------------------------------
# images / forms per ink
# ---------------------------------------------------------------------------

def _image_for_ink(name: str, raw: Any, img_obj: Any, reader: PdfReader, writer: PdfWriter,
                   target: _InkTarget, image_map: dict[Any, Any]) -> tuple[str, Any]:
    """Return (new xobject name, writer ref) for one image on one ink page."""
    new_name = name + "_" + target.key
    cache_key = _source_cache_key(raw, new_name)
    if cache_key in image_map:
        return image_map[cache_key]

    res_raw = _resolve(_raw(img_obj, "/Resources"), reader)
    space = _parse_space(_raw(img_obj, "/ColorSpace"),
                         res_raw if isinstance(res_raw, DictionaryObject) else None,
                         reader)
    target_key = target.key

    keep = False
    extract = False
    channel_index: int | None = None
    if space.kind == "separation" and check.normalise(space.name) == target_key:
        keep = True
    elif space.kind == "gray":
        if target_key == "black":
            keep = True  # gray prints on the black plate
    elif space.kind == "cmyk" and target_key in ROLE_KEYS:
        extract = True
        channel_index = ROLE_KEYS.index(target_key)
    elif space.kind == "devicen":
        channel_index = space.component_index(target_key)
        if channel_index is not None:
            extract = True
    elif space.kind == "rgb" and target_key in ROLE_KEYS:
        extract = True
        channel_index = ROLE_KEYS.index(target_key)

    if keep:
        ref = raw.clone(writer)
    elif extract:
        ref = _extract_image_channel(img_obj, reader, writer, space, channel_index,
                                     target.sep_space_name)
    else:
        ref = _blank_image(writer, target.sep_space_name)

    image_map[cache_key] = (new_name, ref)
    return new_name, ref


def _form_for_ink(name: str, raw: Any, form_obj: Any, reader: PdfReader, writer: PdfWriter,
                  target: _InkTarget, image_map: dict[Any, Any],
                  form_map: dict[Any, Any],
                  parent_resources: Any = None) -> tuple[str, Any]:
    """Return (new xobject name, writer ref) for one form on one ink page."""
    new_name = name + "_" + target.key
    cache_key = _source_cache_key(raw, new_name)
    if cache_key in form_map:
        return form_map[cache_key]

    own_raw = _raw(form_obj, "/Resources")
    own = _resolve(own_raw, reader)
    form_resources = own if isinstance(own, DictionaryObject) else None
    inherited = parent_resources if form_resources is None else None
    effective_resources = form_resources if form_resources is not None else inherited

    data = _read_decoded(form_obj, f"form {name}")
    new_data = _rewrite_stream_for_ink(data, effective_resources, reader, writer, target,
                                       image_map, form_map)

    new_form = EncodedStreamObject()
    new_form._data = _zlib.compress(new_data, 6)
    for skey in list(form_obj.keys()):
        sname = str(skey)
        if sname in ("/Length", "/Filter", "/DecodeParms", "/Resources"):
            continue
        new_form[NameObject(sname)] = _to_writer(_raw(form_obj, skey), writer)
    new_form[NameObject("/Filter")] = NameObject("/FlateDecode")
    new_form[NameObject("/Resources")] = _clone_resources_for_ink(
        effective_resources, reader, writer, target, image_map, form_map,
        parent_resources=parent_resources)
    ref = writer._add_object(new_form)
    form_map[cache_key] = (new_name, ref)
    return new_name, ref


# ---------------------------------------------------------------------------
# page boxes
# ---------------------------------------------------------------------------

def _box_from(page: Any, name: str) -> Any:
    try:
        raw = getattr(page, name)
    except Exception:
        return None
    if raw is None:
        return None
    try:
        return tuple(float(v) for v in raw)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# main split
# ---------------------------------------------------------------------------

@dataclass
class SplitResult:
    ok: bool
    pages: int
    output_bytes: int
    output_sha256: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ink_pages: list[dict[str, Any]] = field(default_factory=list)


def _finish(errors: list[str], warnings: list[str], pages: int,
            output_bytes: int, output_sha: str,
            report_path: Path | None = None,
            ink_pages: list[dict[str, Any]] | None = None) -> SplitResult:
    result = SplitResult(
        ok=not errors,
        pages=pages,
        output_bytes=output_bytes,
        output_sha256=output_sha,
        errors=list(errors),
        warnings=list(warnings),
        ink_pages=ink_pages or [],
    )
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report = {
            "tool": "forge-separation-split",
            "version": 1,
            "ok": result.ok,
            "pages": result.pages,
            "output_bytes": result.output_bytes,
            "output_sha256": result.output_sha256,
            "errors": result.errors,
            "warnings": result.warnings,
            "ink_pages": result.ink_pages,
        }
        tmp = report_path.with_name(report_path.name + ".tmp")
        tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        tmp.replace(report_path)
    return result


def split_separation(input_path: Path, output_path: Path, spec: dict[str, Any],
                     profiles: dict[str, Any], report_path: Path | None = None,
                     pass_id: str = "", output_name: str = "") -> SplitResult:
    errors: list[str] = []
    warnings: list[str] = []

    separations = [s for s in (spec.get("separations") or []) if isinstance(s, dict)]
    if not separations:
        errors.append("the job spec has no cylinder colour rows (separations)")
        return _finish(errors, warnings, 0, 0, "", report_path)

    ordered = sorted(separations, key=lambda item: (
        item.get("cylinder") is None,
        item.get("cylinder") if isinstance(item.get("cylinder"), (int, float)) else 0,
        item.get("row") if isinstance(item.get("row"), (int, float)) else 0,
    ))

    # ink map from profiles
    ink_map: dict[str, str] = {}
    defaults = (profiles or {}).get("defaults") or {}
    raw_map = defaults.get("ink_map") or {}
    if isinstance(raw_map, dict):
        for key, value in raw_map.items():
            ink_map[check.normalise(key)] = str(value)

    # analyse source to learn artwork ink names (needed for order-colour matching)
    try:
        source_spaces = check.analyze_pdf(input_path)
    except Exception as exc:
        errors.append(f"the source PDF cannot be analysed: {exc}")
        return _finish(errors, warnings, 0, 0, "", report_path)

    ink_names = check._ink_name_map(
        list(source_spaces.separations),
        [list(s) for s in (source_spaces.device_n_sets or [])],
    )

    # build targets
    targets: list[_InkTarget] = []
    for sep in ordered:
        color = str(sep.get("color") or "").strip()
        cylinder_raw = sep.get("cylinder")
        cylinder = None
        if cylinder_raw not in (None, ""):
            try:
                cylinder = int(cylinder_raw)
            except (TypeError, ValueError):
                cylinder = None
        if cylinder is None:
            errors.append(
                f"the colour row {sep.get('row', '?')} ({color or 'no colour'}) "
                f"has no cylinder number; the page order is unknown")
            return _finish(errors, warnings, 0, 0, "", report_path)
        try:
            key, display = check.match_order_colour(color, ink_names, ink_map)
        except ValueError as exc:
            errors.append(str(exc))
            return _finish(errors, warnings, 0, 0, "", report_path)
        targets.append(_InkTarget(
            key=key, display=display, order_color=color, cylinder=cylinder,
            row=int(sep.get("row") or len(targets) + 1),
            is_process=key in ROLE_KEYS, is_white=(key == "white")))

    try:
        handle = input_path.open("rb")
    except OSError as exc:
        errors.append(f"the source PDF cannot be opened: {exc}")
        return _finish(errors, warnings, 0, 0, "", report_path)

    try:
        reader = PdfReader(handle, strict=False)
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception as exc:
                errors.append(f"the source PDF is encrypted: {exc}")
                return _finish(errors, warnings, 0, 0, "", report_path)
        source_pages = list(reader.pages)
    except Exception as exc:
        handle.close()
        errors.append(f"the source PDF cannot be read: {exc}")
        return _finish(errors, warnings, 0, 0, "", report_path)

    if len(source_pages) != 1:
        handle.close()
        errors.append(
            f"the separation splitter expects a single-page composite; found "
            f"{len(source_pages)} page(s)")
        return _finish(errors, warnings, 0, 0, "", report_path)

    src_page = source_pages[0]
    media = _box_from(src_page, "mediabox")
    crop = _box_from(src_page, "cropbox")
    trim = _box_from(src_page, "trimbox")
    bleed = _box_from(src_page, "bleedbox")
    artbox = _box_from(src_page, "artbox")
    if media is None:
        handle.close()
        errors.append("the source page has no usable MediaBox")
        return _finish(errors, warnings, 0, 0, "", report_path)

    # Capture the source page's verbatim ColorSpace before any ink-page
    # processing.  PdfWriter(clone_from=reader) can share/cloned colour-space
    # objects between pages, which would otherwise pollute page 1 with extra
    # DeviceN spaces (including /None components) from the per-ink pages.
    _src_resources_raw = _raw(src_page, "/Resources")
    _src_resources = _resolve(_src_resources_raw, reader) if _src_resources_raw else None
    _src_cs = (
        _resolve(_raw(_src_resources, "/ColorSpace"), reader)
        if isinstance(_src_resources, DictionaryObject) else None
    )

    # The reader/file handle must stay open for the whole build because pypdf
    # clones objects lazily and seeks back into the source file on demand.
    writer = PdfWriter(clone_from=reader)
    # page 1: the full-colour composite, unchanged.  clone_from already created
    # writer.pages[0] as a copy of the source page; reset its boxes to the
    # source media values and re-point contents/resources at verbatim copies.
    out_page = writer.pages[0]
    out_page.mediabox = RectangleObject((float(media[0]), float(media[1]),
                                         float(media[2]), float(media[3])))
    if crop:
        out_page.cropbox = RectangleObject((float(crop[0]), float(crop[1]),
                                            float(crop[2]), float(crop[3])))
    if trim:
        out_page.trimbox = RectangleObject((float(trim[0]), float(trim[1]),
                                            float(trim[2]), float(trim[3])))
    if bleed:
        out_page.bleedbox = RectangleObject((float(bleed[0]), float(bleed[1]),
                                             float(bleed[2]), float(bleed[3])))
    if artbox:
        out_page.artbox = RectangleObject((float(artbox[0]), float(artbox[1]),
                                           float(artbox[2]), float(artbox[3])))
    # copy contents + resources references verbatim from the source page
    out_page[NameObject("/Contents")] = _to_writer(_raw(src_page, "/Contents"), writer)
    out_page[NameObject("/Resources")] = _to_writer(_raw(src_page, "/Resources"), writer)
    group = _resolve(_raw(src_page, "/Group"), reader)
    if isinstance(group, DictionaryObject):
        out_page[NameObject("/Group")] = _to_writer(group, writer)

    ink_pages: list[dict[str, Any]] = []
    for target in targets:
        image_map: dict[str, Any] = {}
        form_map: dict[str, Any] = {}
        new_page = writer.add_blank_page(
            width=float(media[2] - media[0]), height=float(media[3] - media[1]))
        new_page.mediabox = RectangleObject((float(media[0]), float(media[1]),
                                             float(media[2]), float(media[3])))
        if crop:
            new_page.cropbox = RectangleObject((float(crop[0]), float(crop[1]),
                                                float(crop[2]), float(crop[3])))
        if trim:
            new_page.trimbox = RectangleObject((float(trim[0]), float(trim[1]),
                                                float(trim[2]), float(trim[3])))
        if bleed:
            new_page.bleedbox = RectangleObject((float(bleed[0]), float(bleed[1]),
                                                 float(bleed[2]), float(bleed[3])))
        if artbox:
            new_page.artbox = RectangleObject((float(artbox[0]), float(artbox[1]),
                                               float(artbox[2]), float(artbox[3])))
        resources_raw = _raw(src_page, "/Resources")
        new_res = _clone_resources_for_ink(resources_raw, reader, writer, target,
                                           image_map, form_map)
        new_page[NameObject("/Resources")] = writer._add_object(new_res)
        # rewrite contents per ink
        contents_raw = _raw(src_page, "/Contents")
        contents = _resolve(contents_raw, reader)
        content_items: list[Any] = []
        if isinstance(contents, (ArrayObject, list)):
            content_items = list(contents)
        elif contents is not None:
            content_items = [contents]
        new_contents = ArrayObject()
        for item in content_items:
            stream = _resolve(item, reader)
            if not isinstance(stream, DictionaryObject):
                new_contents.append(_to_writer(item, writer))
                continue
            data = _read_decoded(stream, f"page content for {target.display}")
            new_data = _rewrite_stream_for_ink(
                data, _resolve(_raw(stream, "/Resources"), reader) or resources_raw,
                reader, writer, target, image_map, form_map)
            new_stream = EncodedStreamObject()
            new_stream._data = _zlib.compress(new_data, 6)
            new_stream[NameObject("/Filter")] = NameObject("/FlateDecode")
            new_stream[NameObject("/Length")] = NumberObject(len(new_stream._data))
            new_contents.append(writer._add_object(new_stream))
        new_page[NameObject("/Contents")] = new_contents
        group = _resolve(_raw(src_page, "/Group"), reader)
        if isinstance(group, DictionaryObject):
            new_page[NameObject("/Group")] = _to_writer(group, writer)
        ink_pages.append({
            "cylinder": target.cylinder,
            "order_color": target.order_color,
            "ink": target.display,
            "ink_key": target.key,
            "row": target.row,
            "process": target.is_process,
            "is_white": target.is_white,
        })

    if not errors:
        # Restore page 1 ColorSpace to the verbatim source before writing.
        # This protects against object-sharing leaks from per-ink page
        # processing (extra DeviceN spaces with /None components).
        _out_res_raw = _raw(out_page, "/Resources")
        if _out_res_raw is not None:
            _out_res = _resolve(_out_res_raw, writer)
            if isinstance(_out_res, DictionaryObject) and _src_cs is not None:
                _out_res[NameObject("/ColorSpace")] = _cleanup_color_space(
                    _src_cs, writer)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = output_path.with_name(output_path.name + ".tmp")
        with tmp.open("wb") as out_handle:
            writer.write(out_handle)
        tmp.replace(output_path)
    handle.close()

    output_bytes = output_path.stat().st_size if output_path.exists() else 0
    output_sha = ""
    if output_path.exists():
        output_sha = check.stream_sha256(output_path)
    return _finish(errors, warnings, len(writer.pages), output_bytes, output_sha,
                   report_path, ink_pages=ink_pages)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="single-page composite PDF")
    parser.add_argument("--output", required=True, help="multi-page separation PDF")
    parser.add_argument("--job-spec", required=True, help="<pass id>.job.json")
    parser.add_argument("--profiles", required=True, help="profiles.json")
    parser.add_argument("--report", help="where to write the JSON report")
    parser.add_argument("--pass-id", default="")
    parser.add_argument("--output-name", default="")
    args = parser.parse_args(argv)

    spec_path = Path(args.job_spec)
    profiles_path = Path(args.profiles)
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        profiles = json.loads(profiles_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"cannot read input json: {exc}", file=sys.stderr)
        return EXIT_ERROR

    result = split_separation(
        Path(args.input), Path(args.output), spec, profiles,
        report_path=Path(args.report) if args.report else None,
        pass_id=args.pass_id, output_name=args.output_name)
    if result.ok:
        print(f"separation split ok: {result.pages} page(s), "
              f"{result.output_bytes} bytes")
        if result.warnings:
            return EXIT_WARNING
        return EXIT_OK
    print("separation split failed: " + " | ".join(result.errors))
    return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
