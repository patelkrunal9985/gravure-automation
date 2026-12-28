#!/usr/bin/env python3
"""Forge Separation checks: source inventory and transformed PDF validation.

The Forge Separation action uses the PitStop task in the FORGE Separation
workflow to run ``Forge Separation.eal`` on the locally staged PDF (in place).
This module is the read-only analyser used on both sides of that transform:

* ``inventory`` runs on the staged copy before the workflow is launched.  The
  bridge writes the small JSON result next to the staged copy as
  ``<pass id>.source.json``.
* ``check`` runs after the transform in ``Forge-Separation.ps1``.  It validates
  the transformed PDF against the source inventory, the job spec and
  ``profiles.json`` (``ink_map``) and writes a JSON report.

The analyser never loads stream payloads or the whole PDF into memory: page
resources are walked through a small lazy object reader that only parses
object dictionaries, and pypdf is opened on a file handle so it reads the
cross-reference tables only.  A gigabyte artwork therefore never gets read
into memory as one blob.

Only the standard library and pypdf are used.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import re
import sys
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from pypdf import PdfReader
    from pypdf.generic import (
        ArrayObject,
        BooleanObject,
        ByteStringObject,
        DictionaryObject,
        FloatObject,
        IndirectObject,
        NameObject,
        NullObject,
        NumberObject,
        TextStringObject,
    )
except Exception as exc:  # pragma: no cover - deployment guard
    print(f"pypdf is required on the station: {exc}")
    raise SystemExit(2)

TOOL = "forge-separation"
TOOL_VERSION = 1
REPORT_VERSION = 1
INVENTORY_VERSION = 1

EXIT_OK = 0
EXIT_WARNING = 1
EXIT_ERROR = 2

ROLE_KEYS = ("cyan", "magenta", "yellow", "black")
PROCESS_NAMES = {"cyan": "Cyan", "magenta": "Magenta",
                 "yellow": "Yellow", "black": "Black"}
TECHNICAL_INK_KEYS = {"dimensionsandtext"}
PLATE_NAME_KEY = "forgeplate"
EXPECTED_SUFFIX = "_separation"
MAX_TEXT_OBJECT_BYTES = 16 * 1024 * 1024
MAX_NESTING = 64

# Same limits as Forge-Prepress.py: a print artwork can be larger than
# pypdf's internet-document defaults.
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
        return contextlib.nullcontext()
    return apply_configuration(**BIG_FILE_LIMITS)


def _quiet_pypdf() -> None:
    """pypdf warnings must not reach stderr: the engine treats it as error."""
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    logging.getLogger("pypdf").propagate = False
    warnings.filterwarnings("ignore")


_quiet_pypdf()


class PdfAnalysisError(RuntimeError):
    """The file cannot be read as a PDF for the separation check."""


# ---------------------------------------------------------------------------
# names and ink rules
# ---------------------------------------------------------------------------

def _decode_name(value: Any) -> str:
    """A PDF name (``/PANTONE#20265#20C``) as text, the slash kept."""
    if isinstance(value, (bytes, bytearray)):
        text = bytes(value).decode("latin-1")
    else:
        text = str(value)
    if "#" in text:
        out: list[str] = []
        index = 0
        while index < len(text):
            if text[index] == "#" and index + 2 < len(text):
                try:
                    out.append(chr(int(text[index + 1:index + 3], 16)))
                    index += 3
                    continue
                except ValueError:
                    pass
            out.append(text[index])
            index += 1
        text = "".join(out)
    return text


def display_name(value: Any) -> str:
    name = _decode_name(value)
    return name[1:] if name.startswith("/") else name


def normalise(value: Any) -> str:
    """Case/punctuation-insensitive key for an ink name or order colour."""
    text = display_name(value).strip().lower()
    return "".join(ch for ch in text if ch.isalnum())


def _ink_key(name: Any) -> str:
    key = normalise(name)
    if key == "all":
        return "__all__"
    if key == "none":
        return "none"
    return key


def usable_ink(key: str) -> bool:
    """True for an ink that can be printed on a cylinder.

    Kre approval inks, Dimensions and text, None and All are spaces in the
    artwork that must be preserved, but they are never printing inks.
    """
    return (key not in ("", "none", "__all__", "all")
            and key not in TECHNICAL_INK_KEYS
            and not key.startswith("kre"))


def pantone_token(name: Any) -> str | None:
    """The Pantone number token: 'P 265', 'PANTONE 265 C' -> '265'."""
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


def _available_printing_inks(ink_names: dict[str, str]) -> str:
    names = sorted({display for key, display in ink_names.items()
                    if usable_ink(key)}, key=lambda item: item.lower())
    return ", ".join(names) if names else "none"


def match_order_colour(order_color: str, ink_names: dict[str, str],
                       ink_map: dict[str, str]) -> tuple[str, str]:
    """Return ``(ink_key, display)`` for a Sales Order colour row.

    Uses the explicit ``ink_map`` from profiles.json first, then a direct
    normalised match, then a unique Pantone number match, like prepress.
    Raises ``ValueError`` with a clear operator message when nothing matches.
    """
    color = str(order_color or "").strip()
    nk = normalise(color)
    if nk in ink_map:
        wanted = ink_map[nk]
        target = normalise(wanted)
        if usable_ink(target) and target in ink_names:
            return target, ink_names[target]
        if not usable_ink(target):
            raise ValueError(
                f"the ink map sends the order colour '{color}' to the "
                f"non-printing space '{wanted}'; {wanted!r} is never a printing "
                f"ink (printing inks: {_available_printing_inks(ink_names)})")
        raise ValueError(
            f"the ink map sends the order colour '{color}' to '{wanted}', but "
            f"the separated output has no such printing ink (printing inks: "
            f"{_available_printing_inks(ink_names)}); fix the ink_map entry in "
            f"profiles.json")
    if usable_ink(nk) and nk in ink_names:
        return nk, ink_names[nk]
    token = pantone_token(color)
    if token:
        matches = sorted({key for key, display in ink_names.items()
                          if usable_ink(key)
                          and (pantone_token(display) == token or key == token)})
        if len(matches) == 1:
            return matches[0], ink_names[matches[0]]
        if len(matches) > 1:
            names = ", ".join(sorted(ink_names[key] for key in matches))
            raise ValueError(
                f"the order colour '{color}' matches more than one printing "
                f"ink in the separated output ({names}); add an explicit "
                f"'{color}' entry to ink_map in profiles.json")
    raise ValueError(
        f"the order colour '{color}' does not match any printing ink in the "
        f"separated output (printing inks: {_available_printing_inks(ink_names)}); "
        f"add a '{color}' entry to ink_map in profiles.json that names the "
        f"artwork ink")


# ---------------------------------------------------------------------------
# file helpers
# ---------------------------------------------------------------------------

def stream_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def count_literal(path: Path, needle: bytes) -> int:
    """Count non-overlapping occurrences without reading the file into RAM."""
    if not needle:
        return 0
    overlap = len(needle) - 1
    tail = b""
    count = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            buffer = tail + chunk
            count += buffer.count(needle)
            tail = buffer[-overlap:] if overlap else b""
    return count


# ---------------------------------------------------------------------------
# lightweight metadata-only PDF objects
# ---------------------------------------------------------------------------

class Ref:
    """An indirect reference resolved through :class:`PdfMetaReader`."""

    __slots__ = ("generation", "idnum", "reader")

    def __init__(self, generation: int, idnum: int, reader: "PdfMetaReader"):
        self.generation = int(generation)
        self.idnum = int(idnum)
        self.reader = reader

    def get_object(self) -> Any:
        return self.reader.reference(self.generation, self.idnum)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Ref({self.idnum}, {self.generation})"


_PDF_WS = b"\x00\t\n\f\r "
_PDF_DELIMS = b"()<>[]{}/%"
_PDF_TOKEN_STOP = b"\x00\t\n\f\r ()<>[]{}/%"


class PdfMetaReader:
    """Parses only the metadata of indirect PDF objects.

    Stream payloads are never read: when an object at an xref offset starts
    with a dictionary followed by ``stream`` the parser stops after ``>>``.
    Objects inside object streams (which cannot be streams themselves) are
    delegated to pypdf.
    """

    def __init__(self, reader: PdfReader, path: Path):
        self.reader = reader
        self._handle = path.open("rb")
        self._cache: dict[tuple[int, int], Any] = {}

    def close(self) -> None:
        try:
            self._handle.close()
        except OSError:
            pass

    def resolve(self, value: Any) -> Any:
        current = value
        for _ in range(16):
            if isinstance(current, Ref):
                current = current.get_object()
            elif isinstance(current, IndirectObject):
                current = self.reference(current.generation, current.idnum)
            else:
                break
        return current

    def reference(self, generation: int, idnum: int) -> Any:
        key = (int(generation), int(idnum))
        if key in self._cache:
            return self._cache[key]
        if key[0] == 0 and key[1] in self.reader.xref_objStm:
            try:
                value = self.reader._get_object_from_stream(
                    IndirectObject(key[1], 0, self.reader))
            except Exception as exc:
                raise PdfAnalysisError(
                    f"cannot read PDF object {key[1]} {key[0]} from its object "
                    f"stream: {exc}") from exc
            self._cache[key] = value
            return value
        xref = self.reader.xref.get(key[0]) or {}
        offset = xref.get(key[1])
        if offset is None:
            return None
        if self.reader.xref_free_entry.get(key[0], {}).get(key[1], False):
            return NullObject()
        value = self._parse_at(int(offset), key[0], key[1])
        self._cache[key] = value
        return value

    # -- lexer ------------------------------------------------------------

    def _skip_ws(self) -> None:
        handle = self._handle
        while True:
            char = handle.read(1)
            if not char:
                return
            if char in _PDF_WS:
                continue
            if char == b"%":
                handle.readline()
                continue
            handle.seek(-1, 1)
            return

    def _read_token(self) -> bytes:
        self._skip_ws()
        out = bytearray()
        handle = self._handle
        while True:
            char = handle.read(1)
            if not char:
                break
            if char in _PDF_TOKEN_STOP:
                handle.seek(-1, 1)
                break
            out += char
            if len(out) > 1024 * 1024:
                raise PdfAnalysisError("a PDF token is unreasonably long")
        return bytes(out)

    def _parse_at(self, offset: int, generation: int, idnum: int) -> Any:
        try:
            self._handle.seek(offset)
            first = self._read_token()
            second = self._read_token()
            keyword = self._read_token()
            if keyword != b"obj":
                raise PdfAnalysisError(
                    f"object {idnum} {generation} at offset {offset} does not "
                    f"start with 'obj'")
            if int(first) != idnum or int(second) != generation:
                raise PdfAnalysisError(
                    f"xref offset for object {idnum} {generation} points to "
                    f"object {first} {second}")
            return self._parse_value(0)
        except PdfAnalysisError:
            raise
        except Exception as exc:
            raise PdfAnalysisError(
                f"cannot parse PDF object {idnum} {generation}: {exc}") from exc

    def _parse_value(self, depth: int) -> Any:
        if depth > MAX_NESTING:
            raise PdfAnalysisError("PDF object nesting is too deep")
        self._skip_ws()
        handle = self._handle
        char = handle.read(1)
        if not char:
            raise PdfAnalysisError("unexpected end of PDF object")
        if char == b"/":
            raw = bytearray()
            while True:
                c = handle.read(1)
                if not c:
                    break
                if c in _PDF_TOKEN_STOP:
                    handle.seek(-1, 1)
                    break
                raw += c
            return NameObject("/" + raw.decode("latin-1"))
        if char == b"(":
            return TextStringObject(self._parse_literal_string())
        if char == b"<":
            nxt = handle.read(1)
            if nxt == b"<":
                return self._parse_dictionary(depth + 1)
            if nxt:
                handle.seek(-1, 1)
            data = self._parse_hex_string()
            return ByteStringObject(data)
        if char == b"[":
            arr = ArrayObject()
            while True:
                self._skip_ws()
                c = handle.read(1)
                if not c:
                    raise PdfAnalysisError("unterminated PDF array")
                if c == b"]":
                    return arr
                handle.seek(-1, 1)
                arr.append(self._parse_value(depth + 1))
        if char in b"+-.0123456789":
            handle.seek(-1, 1)
            token = self._read_token()
            is_integer = bool(token) and all(48 <= b <= 57 for b in token)
            try:
                if is_integer:
                    number: Any = NumberObject(int(token))
                else:
                    number = FloatObject(float(token))
            except ValueError:
                return NameObject("/" + token.decode("latin-1"))
            if is_integer:
                after_first = handle.tell()
                try:
                    self._skip_ws()
                    start = handle.tell()
                    second = self._read_token()
                    if second.isdigit():
                        self._skip_ws()
                        marker = self._read_token()
                        if marker == b"R":
                            return Ref(int(second), int(token), self)
                except PdfAnalysisError:
                    pass
                handle.seek(after_first)
            return number
        if char in _PDF_WS or char in _PDF_DELIMS:
            # '>' outside a dictionary or ']' outside an array is malformed.
            if char in b">":
                raise PdfAnalysisError("unexpected '>' in PDF object")
            if char == b"%":
                handle.seek(-1, 1)
                self._skip_ws()
                return self._parse_value(depth)
            raise PdfAnalysisError(
                f"unexpected PDF delimiter {char!r} in an object value")
        handle.seek(-1, 1)
        token = self._read_token()
        if token == b"true":
            return BooleanObject(True)
        if token == b"false":
            return BooleanObject(False)
        if token == b"null":
            return NullObject()
        return NameObject("/" + token.decode("latin-1"))

    def _parse_dictionary(self, depth: int) -> DictionaryObject:
        result = DictionaryObject()
        handle = self._handle
        while True:
            self._skip_ws()
            pair = handle.read(2)
            if pair == b">>":
                return result
            if not pair:
                raise PdfAnalysisError("unterminated PDF dictionary")
            handle.seek(-len(pair), 1)
            self._skip_ws()
            if handle.read(1) != b"/":
                raise PdfAnalysisError("PDF dictionary key is not a name")
            handle.seek(-1, 1)
            key = self._parse_value(depth + 1)
            if not isinstance(key, NameObject):
                raise PdfAnalysisError("PDF dictionary key is not a name")
            # dict.__setitem__ bypasses pypdf's PdfObject type check so our
            # lazy Ref can be stored in the dictionary.
            dict.__setitem__(result, key, self._parse_value(depth + 1))

    def _parse_literal_string(self) -> str:
        handle = self._handle
        out = bytearray()
        depth = 1
        while depth > 0:
            char = handle.read(1)
            if not char:
                raise PdfAnalysisError("unterminated PDF string")
            if char == b"\\":
                escaped = handle.read(1)
                if not escaped:
                    raise PdfAnalysisError("unterminated PDF string escape")
                mapping = {b"n": 10, b"r": 13, b"t": 9, b"b": 8,
                           b"f": 12, b"(": 40, b")": 41, b"\\": 92}
                if escaped in mapping:
                    out.append(mapping[escaped])
                elif escaped in b"\r\n":
                    if escaped == b"\r":
                        nxt = handle.read(1)
                        if nxt != b"\n" and nxt:
                            handle.seek(-1, 1)
                elif 48 <= escaped[0] <= 55:
                    digits = bytearray(escaped)
                    for _ in range(2):
                        nxt = handle.read(1)
                        if nxt and 48 <= nxt[0] <= 55:
                            digits += nxt
                        else:
                            if nxt:
                                handle.seek(-1, 1)
                            break
                    out.append(int(digits, 8) & 0xFF)
                else:
                    out += escaped
            elif char == b"(":
                depth += 1
                out += char
            elif char == b")":
                depth -= 1
                if depth:
                    out += char
            else:
                out += char
            if len(out) > MAX_TEXT_OBJECT_BYTES:
                raise PdfAnalysisError("a PDF string is unreasonably long")
        return out.decode("latin-1")

    def _parse_hex_string(self) -> bytes:
        handle = self._handle
        raw = bytearray()
        while True:
            char = handle.read(1)
            if not char:
                raise PdfAnalysisError("unterminated PDF hex string")
            if char == b">":
                break
            if char not in _PDF_WS:
                raw += char
            if len(raw) > MAX_TEXT_OBJECT_BYTES * 2:
                raise PdfAnalysisError("a PDF hex string is unreasonably long")
        if len(raw) % 2:
            raw += b"0"
        try:
            return bytes.fromhex(raw.decode("ascii"))
        except ValueError:
            return bytes(raw)


# ---------------------------------------------------------------------------
# PDF colour space analysis
# ---------------------------------------------------------------------------

@dataclass
class PdfSpaces:
    pages: int = 0
    separations: list[str] = field(default_factory=list)
    device_n_sets: list[list[str]] = field(default_factory=list)
    forgeplate_resources: int = 0


def _raw(mapping: Any, key: Any) -> Any:
    """The stored value without resolving an indirect reference."""
    if mapping is None:
        return None
    for candidate in (NameObject(str(key)), key):
        try:
            return dict.__getitem__(mapping, candidate)
        except (KeyError, TypeError):
            continue
    return None


def _arr(seq: Any, index: int) -> Any:
    try:
        return list.__getitem__(seq, index)
    except (IndexError, TypeError):
        return None


class _Scanner:
    """Walks page resources and gathers DeviceN / Separation names."""

    MAX_DEPTH = 30

    def __init__(self, reader: PdfReader, meta: PdfMetaReader):
        self.reader = reader
        self.meta = meta
        self.separations: set[str] = set()
        self.device_n_sets: set[tuple[str, ...]] = set()
        self.forgeplate = 0
        self._keepalive: list[Any] = []
        self._seen_resources: set[tuple] = set()
        self._seen_xobjects: set[tuple] = set()
        self._seen_patterns: set[tuple] = set()
        self._seen_shadings: set[tuple] = set()
        self._seen_extgstates: set[tuple] = set()

    # -- resolution / typing ------------------------------------------------

    def resolve(self, value: Any) -> Any:
        return self.meta.resolve(value)

    def name_text(self, value: Any) -> str:
        obj = self.resolve(value)
        if obj is None:
            return ""
        return display_name(obj)

    def truthy(self, value: Any) -> bool:
        obj = self.resolve(value)
        if obj is None:
            return False
        try:
            return bool(obj == True or str(obj).strip().lower() == "true")  # noqa: E712
        except Exception:
            return False

    def _key(self, raw: Any, obj: Any) -> tuple:
        if isinstance(raw, (IndirectObject, Ref)):
            return ("ref", int(raw.generation), int(raw.idnum))
        self._keepalive.append(obj)
        return ("id", id(obj))

    # -- colour space handlers ---------------------------------------------

    def _record_separation(self, name: str) -> None:
        if not name:
            return
        self.separations.add(name)
        if normalise(name) == PLATE_NAME_KEY:
            self.forgeplate += 1

    def _record_devicen(self, names: tuple[str, ...]) -> None:
        if not names:
            return
        self.device_n_sets.add(names)
        if any(normalise(name) == PLATE_NAME_KEY for name in names):
            self.forgeplate += 1

    def handle_colorspace(self, raw: Any, ctx_res: Any,
                          depth: int = 0) -> None:
        if raw is None or depth > self.MAX_DEPTH:
            return
        obj = self.resolve(raw)
        if obj is None:
            return
        if isinstance(obj, (NameObject, str)):
            name = display_name(obj)
            if name in ("DeviceGray", "DeviceRGB", "DeviceCMYK", "Pattern"):
                return
            # A named colour space resource on the current page/form.
            csd = self.resolve(_raw(ctx_res, "/ColorSpace")) if ctx_res is not None else None
            if isinstance(csd, DictionaryObject):
                candidate = _raw(csd, "/" + name.lstrip("/"))
                if candidate is not None and candidate is not raw:
                    self.handle_colorspace(candidate, ctx_res, depth + 1)
            return
        if not isinstance(obj, ArrayObject):
            return
        head = self.name_text(_arr(obj, 0))
        if head == "Separation":
            name = self.name_text(_arr(obj, 1))
            self._record_separation(name)
            alt = _arr(obj, 2)
            if alt is not None:
                self.handle_colorspace(alt, ctx_res, depth + 1)
        elif head == "DeviceN":
            names_obj = self.resolve(_arr(obj, 1))
            if isinstance(names_obj, (ArrayObject, list)):
                names = tuple(self.name_text(item) for item in names_obj)
                names = tuple(name for name in names if name)
                self._record_devicen(names)
            alt = _arr(obj, 2)
            if alt is not None:
                self.handle_colorspace(alt, ctx_res, depth + 1)
        elif head == "Indexed":
            base = _arr(obj, 1)
            if base is not None:
                self.handle_colorspace(base, ctx_res, depth + 1)
        elif head == "Pattern":
            base = _arr(obj, 1)
            if base is not None:
                self.handle_colorspace(base, ctx_res, depth + 1)
        # ICCBased / Cal* / Lab / Device* carry no device-n ink names

    # -- resource objects --------------------------------------------------

    def visit_xobject(self, raw: Any, ctx_res: Any, depth: int = 0,
                      kind: str = "xobject") -> None:
        if raw is None or depth > self.MAX_DEPTH:
            return
        obj = self.resolve(raw)
        if not isinstance(obj, DictionaryObject):
            return
        key = self._key(raw, obj)
        seen = self._seen_xobjects if kind == "xobject" else self._seen_patterns
        if key in seen:
            return
        seen.add(key)
        subtype = self.name_text(_raw(obj, "/Subtype"))
        if kind == "appearance" or subtype == "Form":
            group = self.resolve(_raw(obj, "/Group"))
            if isinstance(group, DictionaryObject):
                cs_raw = _raw(group, "/CS")
                if cs_raw is not None:
                    self.handle_colorspace(cs_raw, ctx_res, depth + 1)
            own_raw = _raw(obj, "/Resources")
            if own_raw is not None:
                self.scan_resources(own_raw, depth + 1)
            return
        if subtype == "Image":
            if not self.truthy(_raw(obj, "/ImageMask")):
                cs_raw = _raw(obj, "/ColorSpace")
                if cs_raw is not None:
                    self.handle_colorspace(cs_raw, ctx_res, depth + 1)
            smask = _raw(obj, "/SMask")
            if smask is not None:
                self.visit_xobject(smask, ctx_res, depth + 1)
            mask = _raw(obj, "/Mask")
            mask_obj = self.resolve(mask)
            if isinstance(mask_obj, DictionaryObject):
                self.visit_xobject(mask, ctx_res, depth + 1)

    def visit_pattern(self, raw: Any, ctx_res: Any,
                      depth: int = 0) -> None:
        if raw is None or depth > self.MAX_DEPTH:
            return
        obj = self.resolve(raw)
        if not isinstance(obj, DictionaryObject):
            return
        key = self._key(raw, obj)
        if key in self._seen_patterns:
            return
        self._seen_patterns.add(key)
        own_raw = _raw(obj, "/Resources")
        if own_raw is not None:
            self.scan_resources(own_raw, depth + 1)
        shading = _raw(obj, "/Shading")
        if shading is not None:
            self.visit_shading(shading, ctx_res, depth + 1)

    def visit_shading(self, raw: Any, ctx_res: Any,
                      depth: int = 0) -> None:
        if raw is None or depth > self.MAX_DEPTH:
            return
        obj = self.resolve(raw)
        if not isinstance(obj, DictionaryObject):
            return
        key = self._key(raw, obj)
        if key in self._seen_shadings:
            return
        self._seen_shadings.add(key)
        cs_raw = _raw(obj, "/ColorSpace")
        if cs_raw is not None:
            self.handle_colorspace(cs_raw, ctx_res, depth + 1)

    def visit_extgstate(self, raw: Any, ctx_res: Any,
                        depth: int = 0) -> None:
        if raw is None or depth > self.MAX_DEPTH:
            return
        obj = self.resolve(raw)
        if not isinstance(obj, DictionaryObject):
            return
        key = self._key(raw, obj)
        if key in self._seen_extgstates:
            return
        self._seen_extgstates.add(key)
        smask = self.resolve(_raw(obj, "/SMask"))
        if isinstance(smask, DictionaryObject):
            group = _raw(smask, "/G")
            if group is not None:
                self.visit_xobject(group, ctx_res, depth + 1, kind="appearance")

    def scan_resources(self, res_raw: Any, depth: int = 0) -> None:
        if res_raw is None or depth > self.MAX_DEPTH:
            return
        res = self.resolve(res_raw)
        if not isinstance(res, DictionaryObject):
            return
        key = self._key(res_raw, res)
        if key in self._seen_resources:
            return
        self._seen_resources.add(key)

        csd = self.resolve(_raw(res, "/ColorSpace"))
        if isinstance(csd, DictionaryObject):
            for item_key in list(csd.keys()):
                try:
                    saved = csd.raw_get(item_key)
                except Exception:
                    saved = _raw(csd, item_key)
                self.handle_colorspace(saved, res, depth + 1)

        xobjects = self.resolve(_raw(res, "/XObject"))
        if isinstance(xobjects, DictionaryObject):
            for item_key in list(xobjects.keys()):
                try:
                    saved = xobjects.raw_get(item_key)
                except Exception:
                    saved = _raw(xobjects, item_key)
                self.visit_xobject(saved, res, depth + 1)

        patterns = self.resolve(_raw(res, "/Pattern"))
        if isinstance(patterns, DictionaryObject):
            for item_key in list(patterns.keys()):
                try:
                    saved = patterns.raw_get(item_key)
                except Exception:
                    saved = _raw(patterns, item_key)
                self.visit_pattern(saved, res, depth + 1)

        shadings = self.resolve(_raw(res, "/Shading"))
        if isinstance(shadings, DictionaryObject):
            for item_key in list(shadings.keys()):
                try:
                    saved = shadings.raw_get(item_key)
                except Exception:
                    saved = _raw(shadings, item_key)
                self.visit_shading(saved, res, depth + 1)

        extgstates = self.resolve(_raw(res, "/ExtGState"))
        if isinstance(extgstates, DictionaryObject):
            for item_key in list(extgstates.keys()):
                try:
                    saved = extgstates.raw_get(item_key)
                except Exception:
                    saved = _raw(extgstates, item_key)
                self.visit_extgstate(saved, res, depth + 1)

    # -- pages -------------------------------------------------------------

    def _page_resources(self, page: Any) -> Any:
        node = page
        for _ in range(64):
            if not isinstance(node, DictionaryObject):
                break
            res = _raw(node, "/Resources")
            if res is not None:
                return res
            parent = _raw(node, "/Parent")
            if parent is None:
                break
            node = self.resolve(parent)
        return None

    def scan_page(self, page: Any) -> None:
        res_raw = self._page_resources(page)
        res = self.resolve(res_raw)
        if not isinstance(res, DictionaryObject):
            return
        group = self.resolve(_raw(page, "/Group"))
        if isinstance(group, DictionaryObject):
            cs_raw = _raw(group, "/CS")
            if cs_raw is not None:
                self.handle_colorspace(cs_raw, res, 1)
        self.scan_resources(res_raw)

        annots = self.resolve(_raw(page, "/Annots"))
        if isinstance(annots, (ArrayObject, list)):
            for raw_annot in annots:
                annot = self.resolve(raw_annot)
                if not isinstance(annot, DictionaryObject):
                    continue
                annot_res = self.resolve(_raw(annot, "/Resources"))
                ctx = annot_res if isinstance(annot_res, DictionaryObject) else res
                annot_group = self.resolve(_raw(annot, "/Group"))
                if isinstance(annot_group, DictionaryObject):
                    cs_raw = _raw(annot_group, "/CS")
                    if cs_raw is not None:
                        self.handle_colorspace(cs_raw, ctx, 1)
                ap = self.resolve(_raw(annot, "/AP"))
                if not isinstance(ap, DictionaryObject):
                    continue
                for ap_key in ("/N", "/R", "/D"):
                    ap_val = _raw(ap, ap_key)
                    ap_obj = self.resolve(ap_val)
                    if not isinstance(ap_obj, DictionaryObject):
                        continue
                    subtype = self.name_text(_raw(ap_obj, "/Subtype"))
                    if subtype == "Form":
                        self.visit_xobject(ap_val, ctx, 1, kind="appearance")
                        continue
                    for state_key in list(ap_obj.keys()):
                        try:
                            state_raw = ap_obj.raw_get(state_key)
                        except Exception:
                            state_raw = _raw(ap_obj, state_key)
                        state_obj = self.resolve(state_raw)
                        if isinstance(state_obj, DictionaryObject):
                            self.visit_xobject(state_raw, ctx, 1,
                                               kind="appearance")


def analyze_pdf(path: Path) -> PdfSpaces:
    """Analyse a PDF and return its pages, separations and DeviceN namesets.

    Only object metadata is parsed; stream payloads are never loaded.
    """
    if not path.is_file():
        raise PdfAnalysisError(f"the PDF file is missing: {path}")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise PdfAnalysisError(f"cannot read the PDF file {path}: {exc}") from exc
    if size <= 0:
        raise PdfAnalysisError(f"the PDF file is empty: {path}")
    try:
        with path.open("rb") as head:
            prefix = head.read(1024)
    except OSError as exc:
        raise PdfAnalysisError(f"cannot read the PDF file {path}: {exc}") from exc
    if b"%PDF-" not in prefix:
        raise PdfAnalysisError(f"the file is not a PDF (no %PDF- header): {path.name}")

    try:
        with _apply_big_file_limits(), path.open("rb") as handle:
            reader = PdfReader(handle, strict=False)
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception as exc:
                    raise PdfAnalysisError(
                        f"the PDF is encrypted and cannot be read: {exc}") from exc
            try:
                pages = list(reader.pages)
            except Exception as exc:
                raise PdfAnalysisError(f"the PDF page tree cannot be read: {exc}") from exc
            meta = PdfMetaReader(reader, path)
            try:
                scanner = _Scanner(reader, meta)
                for page in pages:
                    scanner.scan_page(page)
            finally:
                meta.close()
            sep = sorted(scanner.separations, key=lambda item: (item.lower(), item))
            devn = [list(item) for item in sorted(
                scanner.device_n_sets,
                key=lambda tup: tuple(s.lower() for s in tup))]
            return PdfSpaces(
                pages=len(pages),
                separations=sep,
                device_n_sets=devn,
                forgeplate_resources=scanner.forgeplate,
            )
    except PdfAnalysisError:
        raise
    except Exception as exc:
        raise PdfAnalysisError(f"the PDF cannot be read: {exc}") from exc


# ---------------------------------------------------------------------------
# inventory
# ---------------------------------------------------------------------------

def build_inventory(pdf_path: Path) -> dict[str, Any]:
    """Build the pre-transform source inventory JSON object."""
    payload: dict[str, Any] = {
        "version": INVENTORY_VERSION,
        "tool": TOOL,
        "ok": False,
        "source": str(pdf_path),
    }
    try:
        sha = stream_sha256(pdf_path)
        size = pdf_path.stat().st_size
        spaces = analyze_pdf(pdf_path)
    except Exception as exc:
        payload["error"] = str(exc)
        return payload
    payload.update({
        "ok": True,
        "source_sha256": sha,
        "source_size": size,
        "pages": spaces.pages,
        "separations": spaces.separations,
        "device_n_sets": spaces.device_n_sets,
        "forgeplate_resources": spaces.forgeplate_resources,
    })
    return payload


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------

def _load_json(path: Path, label: str, errors: list[str]) -> dict[str, Any] | None:
    if not path.is_file():
        errors.append(f"the {label} is missing: {path}")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append(f"the {label} cannot be read: {path}: {exc}")
        return None
    if not isinstance(data, dict):
        errors.append(f"the {label} is not a JSON object: {path}")
        return None
    return data


def _ink_name_map(separations: list[str],
                  device_n_sets: list[list[str]]) -> dict[str, str]:
    names: dict[str, str] = {}
    for name in separations:
        key = _ink_key(name)
        if key:
            names.setdefault(key, name)
    for nameset in device_n_sets:
        for name in nameset:
            key = _ink_key(name)
            if key:
                names.setdefault(key, name)
    return names


def _non_printing_names(*sources: list[str] | list[list[str]]) -> list[str]:
    found: set[str] = set()
    for source in sources:
        for item in source:
            if isinstance(item, (list, tuple)):
                for name in item:
                    key = _ink_key(name)
                    if key and not usable_ink(key):
                        found.add(str(name))
            else:
                key = _ink_key(item)
                if key and not usable_ink(key):
                    found.add(str(item))
    return sorted(found, key=lambda item: (item.lower(), item))


def _source_stem(filename: str) -> str:
    """Stem of the staged source name (``<pass>__<source filename>``)."""
    name = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if "__" in name:
        name = name.split("__", 1)[1]
    return Path(name).stem


def _page_spaces(page: Any, reader: PdfReader, meta: PdfMetaReader) -> tuple[list[str], list[list[str]]]:
    """The Separation names and DeviceN name-sets referenced by one page."""
    scanner = _Scanner(reader, meta)
    scanner.scan_page(page)
    sep = sorted(scanner.separations, key=lambda item: (item.lower(), item))
    devn = [list(item) for item in sorted(
        scanner.device_n_sets,
        key=lambda tup: tuple(s.lower() for s in tup))]
    return sep, devn


def _page_boxes(page: Any) -> dict[str, tuple[float, ...]]:
    """The page boxes of one page, keyed by PDF name."""
    boxes: dict[str, tuple[float, ...]] = {}
    for name in ("/MediaBox", "/CropBox", "/TrimBox", "/BleedBox", "/ArtBox"):
        raw = _raw(page, NameObject(name))
        if raw is None:
            continue
        try:
            boxes[name] = tuple(float(v) for v in raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
    return boxes


def _boxes_same(a: dict[str, tuple[float, ...]],
                b: dict[str, tuple[float, ...]]) -> bool:
    if set(a) != set(b):
        return False
    for key in a:
        if tuple(round(float(v), 4) for v in a[key]) != tuple(round(float(v), 4) for v in b[key]):
            return False
    return True


def _boxes_close(a: dict[str, tuple[float, ...]],
                 b: dict[str, tuple[float, ...]],
                 tolerance: float = 0.1) -> bool:
    """Same page boxes within a small rounding tolerance.

    PitStop writes the composite page boxes with full precision and the
    separation pages rounded to two decimals, so an exact comparison rejects
    a valid output.
    """
    if set(a) != set(b):
        return False
    for key in a:
        if len(a[key]) != len(b[key]):
            return False
        if any(abs(float(x) - float(y)) > tolerance
               for x, y in zip(a[key], b[key])):
            return False
    return True


def _colour_rows(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """The Sales Order colour rows, in cylinder/sequence order."""
    rows = [r for r in (spec.get("separations") or []) if isinstance(r, dict)]
    return sorted(rows, key=lambda item: (
        item.get("cylinder") is None,
        item.get("cylinder") if isinstance(item.get("cylinder"), (int, float)) else 0,
        item.get("row") if isinstance(item.get("row"), (int, float)) else 0,
    ))


def check_pdf(*, input_path: Path, inventory_path: Path, job_spec_path: Path,
              profiles_path: Path, report_path: Path | None = None,
              pass_id: str = "", output_name: str = "") -> dict[str, Any]:
    """Validate a transformed PDF and return the report dictionary."""
    errors: list[str] = []
    warnings: list[str] = []
    report: dict[str, Any] = {
        "tool": TOOL,
        "version": REPORT_VERSION,
        "pass_id": pass_id,
        "action_code": "separation",
        "action_label": "Separation",
        "output_name": output_name,
        "warnings": warnings,
        "errors": errors,
        "ok": False,
    }

    spec = _load_json(job_spec_path, "job spec", errors)
    inventory = _load_json(inventory_path, "source inventory", errors)
    profile = _load_json(profiles_path, "profiles file", errors) or {}

    if spec is not None:
        report["generated_on"] = str(spec.get("generated_on") or "")
        report["job"] = str(spec.get("job") or "")
        report["customer"] = str(spec.get("customer") or "")
        report["sales_order"] = str(spec.get("sales_order") or "")
        report["action_code"] = str(spec.get("action_code") or "separation")
        report["action_label"] = str(spec.get("action_label") or "Separation")
        spec_pass = str(spec.get("pass_id") or "")
        if pass_id and spec_pass and spec_pass != pass_id:
            errors.append(
                f"the job spec belongs to pass {spec_pass!r}, not {pass_id!r}")
        if not pass_id:
            pass_id = spec_pass
            report["pass_id"] = pass_id
        action = str(spec.get("action_code") or "").strip().lower()
        if action != "separation":
            errors.append(
                f"the job spec action_code is {action!r}; this station script "
                "only finalizes the 'separation' action")
        suffix = str(spec.get("output_suffix") or "").strip()
        if suffix != EXPECTED_SUFFIX:
            errors.append(
                f"the separation action must write with output suffix "
                f"{EXPECTED_SUFFIX!r}, not {suffix!r}")
        if output_name:
            if not output_name.lower().endswith(".pdf"):
                errors.append(f"the output name does not end in .pdf: {output_name}")
            if pass_id and not output_name.startswith(pass_id + "__"):
                errors.append(
                    f"the output name does not carry the pass prefix "
                    f"{pass_id + '__'!r}: {output_name}")
            if not output_name.lower().endswith(EXPECTED_SUFFIX + ".pdf"):
                errors.append(
                    f"the output name does not end with {EXPECTED_SUFFIX + '.pdf'!r}: "
                    f"{output_name}")
            source_filename = str(spec.get("source_filename") or "").strip()
            if pass_id and source_filename:
                expected = (f"{pass_id}__{_source_stem(source_filename)}"
                            f"{EXPECTED_SUFFIX}.pdf")
                if output_name != expected:
                    errors.append(
                        f"the output name is {output_name!r}, expected {expected!r}")

    defaults = profile.get("defaults") if isinstance(profile, dict) else {}
    if not isinstance(defaults, dict):
        defaults = {}
    ink_map: dict[str, str] = {}
    raw_map = defaults.get("ink_map") or {}
    if isinstance(raw_map, dict):
        for key, value in raw_map.items():
            ink_map[normalise(key)] = str(value)

    if inventory is not None:
        if not inventory.get("ok"):
            errors.append(
                "the source inventory could not be built: "
                + str(inventory.get("error") or "unknown error"))
        else:
            report["source"] = {
                "sha256": str(inventory.get("source_sha256") or "").lower(),
                "size": int(inventory.get("source_size") or 0),
                "pages": int(inventory.get("pages") or 0),
                "separations": list(inventory.get("separations") or []),
                "device_n_sets": [list(s) for s in (inventory.get("device_n_sets") or [])],
            }
            source_sha = report["source"]["sha256"]
            if not source_sha:
                errors.append("the source inventory has no source_sha256")
            spec_sha = str((spec or {}).get("source_sha256") or "").strip().lower()
            if spec is not None:
                if not spec_sha:
                    errors.append(
                        "the job spec has no source_sha256; the source file "
                        "cannot be verified")
                elif spec_sha != source_sha:
                    errors.append(
                        "the staged source file does not match the SHA-256 "
                        "recorded in the job spec (the source changed)")
                spec_size = (spec or {}).get("source_size")
                try:
                    spec_size_int = int(spec_size) if spec_size not in (None, "") else 0
                except (TypeError, ValueError):
                    spec_size_int = 0
                if spec_size_int and spec_size_int != report["source"]["size"]:
                    errors.append(
                        "the staged source file size does not match the size "
                        "recorded in the job spec (the source changed)")
            if report["source"]["pages"] != 1:
                errors.append(
                    "the separation action works on a single-page PDF; the "
                    f"source has {report['source']['pages']} page(s)")

    # -- the transformed PDF ------------------------------------------------
    result_spaces: PdfSpaces | None = None
    source_sha_for_compare = ""
    if spec is not None:
        source_sha_for_compare = str(spec.get("source_sha256") or "").strip().lower()
    if inventory and inventory.get("ok"):
        source_sha_for_compare = source_sha_for_compare or str(
            inventory.get("source_sha256") or "").strip().lower()

    output_sha = ""
    output_size = 0
    forgeplate_literal = 0
    if not input_path.is_file():
        errors.append(f"the transformed file is missing: {input_path}")
    else:
        try:
            output_size = input_path.stat().st_size
            output_sha = stream_sha256(input_path)
            report["output_sha256"] = output_sha
            report["output_bytes"] = output_size
            report["input"] = str(input_path)
            forgeplate_literal = count_literal(input_path, b"/ForgePlate")
            if source_sha_for_compare and output_sha == source_sha_for_compare:
                errors.append(
                    "the transformed PDF is identical to the source; the "
                    "separation transform did not change the file")
            if output_size <= 0:
                errors.append("the transformed PDF is empty")
            result_spaces = analyze_pdf(input_path)
        except Exception as exc:
            errors.append(f"the transformed PDF cannot be analysed: {exc}")

    if result_spaces is not None:
        report["result"] = {
            "pages": result_spaces.pages,
            "separations": result_spaces.separations,
            "device_n_sets": result_spaces.device_n_sets,
            "forgeplate_resources": result_spaces.forgeplate_resources,
            "forgeplate_literal": forgeplate_literal,
        }

        # -- page count: one composite page plus one page per colour row -----
        rows = _colour_rows(spec or {})
        expected_pages = 1 + len(rows)
        if result_spaces.pages != expected_pages:
            errors.append(
                "the separated output must have one full-colour composite page "
                f"plus one page per colour row ({expected_pages}); it has "
                f"{result_spaces.pages} page(s)")

        # -- no /ForgePlate ---------------------------------------------------
        if result_spaces.forgeplate_resources or forgeplate_literal:
            errors.append(
                "the separated output must not contain /ForgePlate "
                f"(colour spaces: {result_spaces.forgeplate_resources}, "
                f"literal occurrences: {forgeplate_literal})")

        # -- per-page geometry, ordering and ink isolation --------------------
        page_boxes: list[dict[str, tuple[float, ...]]] = []
        page_seps: list[list[str]] = []
        page_sets: list[list[list[str]]] = []
        try:
            with input_path.open("rb") as result_handle:
                result_reader = PdfReader(result_handle, strict=False)
                result_meta = PdfMetaReader(result_reader, input_path)
                for page in result_reader.pages:
                    page_boxes.append(_page_boxes(page))
                    seps, sets = _page_spaces(page, result_reader, result_meta)
                    page_seps.append(seps)
                    page_sets.append(sets)
        except Exception as exc:
            errors.append(f"the separated output cannot be scanned per page: {exc}")
            result_reader = None  # type: ignore[assignment]

        if result_reader is not None and page_boxes:
            reference = page_boxes[0]
            for index, boxes in enumerate(page_boxes, start=1):
                if not _boxes_same(reference, boxes):
                    errors.append(
                        f"page {index} does not have the same page size and "
                        f"boxes as page 1 (media/trim/bleed/art must match)")

            # page 1 is the full-colour composite: it must carry every source
            # Separation and DeviceN space.
            if inventory and inventory.get("ok"):
                source = report.get("source") or {}
                source_seps = [str(s) for s in (source.get("separations") or [])]
                source_sets = [tuple(str(x) for x in s)
                               for s in (source.get("device_n_sets") or [])]
                composite_seps = set(page_seps[0])
                composite_sets = set(tuple(s) for s in page_sets[0])
                for name in source_seps:
                    if name not in composite_seps:
                        errors.append(
                            "a source Separation colour space is missing from "
                            f"the composite page 1: /{name}")
                for nameset in source_sets:
                    if tuple(nameset) not in composite_sets:
                        errors.append(
                            "a source DeviceN colour space is missing from the "
                            f"composite page 1: {' /'.join(nameset)}")
                report["preserved"] = {
                    "separations": all(n in composite_seps for n in source_seps),
                    "device_n_sets": all(tuple(s) in composite_sets for s in source_sets),
                }
                report["non_printing_spaces"] = _non_printing_names(
                    source_seps, source_sets,
                    list(result_spaces.separations),
                    [list(s) for s in result_spaces.device_n_sets])

            # pages 2..N+1: one per colour row, in cylinder/sequence order,
            # each showing only its own ink.
            for position, row in enumerate(rows, start=2):
                page_index = position - 1
                if page_index >= len(page_seps):
                    continue
                color = str(row.get("color") or "").strip()
                try:
                    key, display = match_order_colour(
                        color, _ink_name_map(page_seps[page_index], page_sets[page_index]), ink_map)
                except ValueError:
                    key = normalise(color)
                    display = color
                page_sep_set = {normalise(n) for n in page_seps[page_index]}
                page_devn_keys = set()
                for nameset in page_sets[page_index]:
                    for name in nameset:
                        page_devn_keys.add(normalise(name))
                available = page_sep_set | page_devn_keys
                if key and key not in available:
                    errors.append(
                        f"page {position} (colour '{color}', cylinder "
                        f"{row.get('cylinder')}) does not carry its ink "
                        f"'{display}' in any Separation or DeviceN colour space")

        # -- preserved/added spaces across the whole output -------------------
        if inventory and inventory.get("ok"):
            source = report.get("source") or {}
            source_seps = [str(s) for s in (source.get("separations") or [])]
            source_sets = [tuple(str(x) for x in s)
                           for s in (source.get("device_n_sets") or [])]
            result_seps = list(result_spaces.separations)
            result_sets = [tuple(s) for s in result_spaces.device_n_sets]
            source_sep_set = set(source_seps)
            source_set_set = set(source_sets)
            result_sep_set = set(result_seps)
            result_set_set = set(result_sets)
            missing_seps = [name for name in source_seps if name not in result_sep_set]
            missing_sets = [list(s) for s in source_sets if s not in result_set_set]
            for name in missing_seps:
                errors.append(
                    "a source Separation colour space is missing from the "
                    f"output: /{name}")
            for nameset in missing_sets:
                errors.append(
                    "a source DeviceN colour space is missing from the output: "
                    + " /".join(nameset))
            added_seps = [name for name in result_seps if name not in source_sep_set]
            added_sets = [list(s) for s in result_sets if s not in source_set_set]
            report["added_separations"] = added_seps
            report["added_device_n_sets"] = added_sets

        # -- expected inks from the Sales Order colour rows -------------------
        expected: list[dict[str, Any]] = []
        output_inks = _ink_name_map(result_spaces.separations,
                                    result_spaces.device_n_sets)
        if not rows:
            errors.append(
                "the job spec has no cylinder colour rows (separations); the "
                "printing inks cannot be verified")
        else:
            for row in rows:
                if not isinstance(row, dict):
                    continue
                color = str(row.get("color") or "").strip()
                if not color:
                    continue
                try:
                    key, display = match_order_colour(color, output_inks, ink_map)
                    expected.append({
                        "cylinder": row.get("cylinder"),
                        "color": color,
                        "ink": display,
                        "key": key,
                        "row": row.get("row"),
                    })
                except ValueError as exc:
                    errors.append(str(exc))
        report["expected_inks"] = expected
        report["output_printing_inks"] = sorted(
            {display for key, display in output_inks.items() if usable_ink(key)},
            key=lambda item: item.lower())

        # profile source-size guard (the same limit prepress uses)
        try:
            max_mb = float(defaults.get("max_source_mb") or 0)
        except (TypeError, ValueError):
            max_mb = 0.0
        if max_mb > 0 and output_size > max_mb * 1024 * 1024:
            errors.append(
                f"the artwork is {output_size / (1024 * 1024):.1f} MB, above "
                f"the profile limit of {max_mb:g} MB")

    report["errors"] = errors
    report["warnings"] = warnings
    report["ok"] = not errors
    if report_path is not None:
        write_report(report_path, report)
    return report


def check_pitstop_pdf(*, input_path: Path, inventory_path: Path,
                      job_spec_path: Path, profiles_path: Path,
                      report_path: Path | None = None, pass_id: str = "",
                      output_name: str = "",
                      pitstop_report_path: Path | None = None) -> dict[str, Any]:
    """Validate the multi-page PDF produced by PitStop Pro 26.11.

    PitStop's "Separate Channels - Preserve Spots" action writes page 1 as the
    full-colour composite and one page per printing ink in its own order (not
    the Sales Order cylinder order).  This check accepts that order and only
    requires that every Sales Order ink has its own isolated page.
    """
    errors: list[str] = []
    warnings: list[str] = []
    report: dict[str, Any] = {
        "tool": TOOL,
        "version": REPORT_VERSION,
        "pass_id": pass_id,
        "action_code": "separation",
        "action_label": "Separation",
        "output_name": output_name,
        "warnings": warnings,
        "errors": errors,
        "ok": False,
        "engine": "pitstop-pro-26.11-gui",
    }
    spec = _load_json(job_spec_path, "job spec", errors)
    inventory = _load_json(inventory_path, "source inventory", errors)
    profile = _load_json(profiles_path, "profiles file", errors) or {}

    if pitstop_report_path is not None:
        try:
            report["pitstop"] = json.loads(
                Path(pitstop_report_path).read_text(encoding="utf-8"))
        except Exception as exc:
            warnings.append(f"the PitStop report could not be read: {exc}")

    if spec is not None:
        report["generated_on"] = str(spec.get("generated_on") or "")
        report["job"] = str(spec.get("job") or "")
        report["customer"] = str(spec.get("customer") or "")
        report["sales_order"] = str(spec.get("sales_order") or "")
        report["action_code"] = str(spec.get("action_code") or "separation")
        report["action_label"] = str(spec.get("action_label") or "Separation")
        spec_pass = str(spec.get("pass_id") or "")
        if pass_id and spec_pass and spec_pass != pass_id:
            errors.append(
                f"the job spec belongs to pass {spec_pass!r}, not {pass_id!r}")
        if not pass_id:
            pass_id = spec_pass
            report["pass_id"] = pass_id
        action = str(spec.get("action_code") or "").strip().lower()
        if action != "separation":
            errors.append(
                f"the job spec action_code is {action!r}; this station script "
                "only finalizes the 'separation' action")
        suffix = str(spec.get("output_suffix") or "").strip()
        if suffix != EXPECTED_SUFFIX:
            errors.append(
                f"the separation action must write with output suffix "
                f"{EXPECTED_SUFFIX!r}, not {suffix!r}")
        if output_name:
            if not output_name.lower().endswith(".pdf"):
                errors.append(f"the output name does not end in .pdf: {output_name}")
            if pass_id and not output_name.startswith(pass_id + "__"):
                errors.append(
                    f"the output name does not carry the pass prefix "
                    f"{pass_id + '__'!r}: {output_name}")
            if not output_name.lower().endswith(EXPECTED_SUFFIX + ".pdf"):
                errors.append(
                    f"the output name does not end with {EXPECTED_SUFFIX + '.pdf'!r}: "
                    f"{output_name}")
            source_filename = str(spec.get("source_filename") or "").strip()
            if pass_id and source_filename:
                expected = (f"{pass_id}__{_source_stem(source_filename)}"
                            f"{EXPECTED_SUFFIX}.pdf")
                if output_name != expected:
                    errors.append(
                        f"the output name is {output_name!r}, expected {expected!r}")

    defaults = profile.get("defaults") if isinstance(profile, dict) else {}
    if not isinstance(defaults, dict):
        defaults = {}
    ink_map: dict[str, str] = {}
    raw_map = defaults.get("ink_map") or {}
    if isinstance(raw_map, dict):
        for key, value in raw_map.items():
            ink_map[normalise(key)] = str(value)

    if inventory is not None:
        if not inventory.get("ok"):
            errors.append(
                "the source inventory could not be built: "
                + str(inventory.get("error") or "unknown error"))
        else:
            report["source"] = {
                "sha256": str(inventory.get("source_sha256") or "").lower(),
                "size": int(inventory.get("source_size") or 0),
                "pages": int(inventory.get("pages") or 0),
                "separations": list(inventory.get("separations") or []),
                "device_n_sets": [list(s) for s in (inventory.get("device_n_sets") or [])],
            }
            source_sha = report["source"]["sha256"]
            if not source_sha:
                errors.append("the source inventory has no source_sha256")
            spec_sha = str((spec or {}).get("source_sha256") or "").strip().lower()
            if spec is not None:
                if not spec_sha:
                    errors.append(
                        "the job spec has no source_sha256; the source file "
                        "cannot be verified")
                elif spec_sha != source_sha:
                    errors.append(
                        "the staged source file does not match the SHA-256 "
                        "recorded in the job spec (the source changed)")
                spec_size = (spec or {}).get("source_size")
                try:
                    spec_size_int = int(spec_size) if spec_size not in (None, "") else 0
                except (TypeError, ValueError):
                    spec_size_int = 0
                if spec_size_int and spec_size_int != report["source"]["size"]:
                    errors.append(
                        "the staged source file size does not match the size "
                        "recorded in the job spec (the source changed)")
            if report["source"]["pages"] != 1:
                errors.append(
                    "the separation action works on a single-page PDF; the "
                    f"source has {report['source']['pages']} page(s)")

    result_spaces: PdfSpaces | None = None
    source_sha_for_compare = ""
    if spec is not None:
        source_sha_for_compare = str(spec.get("source_sha256") or "").strip().lower()
    if inventory and inventory.get("ok"):
        source_sha_for_compare = source_sha_for_compare or str(
            inventory.get("source_sha256") or "").strip().lower()

    output_sha = ""
    output_size = 0
    forgeplate_literal = 0
    if not input_path.is_file():
        errors.append(f"the transformed file is missing: {input_path}")
    else:
        try:
            output_size = input_path.stat().st_size
            output_sha = stream_sha256(input_path)
            report["output_sha256"] = output_sha
            report["output_bytes"] = output_size
            report["input"] = str(input_path)
            forgeplate_literal = count_literal(input_path, b"/ForgePlate")
            if source_sha_for_compare and output_sha == source_sha_for_compare:
                errors.append(
                    "the transformed PDF is identical to the source; the "
                    "separation transform did not change the file")
            if output_size <= 0:
                errors.append("the transformed PDF is empty")
            result_spaces = analyze_pdf(input_path)
        except Exception as exc:
            errors.append(f"the transformed PDF cannot be analysed: {exc}")

    if result_spaces is not None:
        report["result"] = {
            "pages": result_spaces.pages,
            "separations": result_spaces.separations,
            "device_n_sets": result_spaces.device_n_sets,
            "forgeplate_resources": result_spaces.forgeplate_resources,
            "forgeplate_literal": forgeplate_literal,
        }
        rows = _colour_rows(spec or {})
        expected_pages = 1 + len(rows)
        if result_spaces.pages != expected_pages:
            errors.append(
                "the separated output must have one full-colour composite page "
                f"plus one page per colour row ({expected_pages}); it has "
                f"{result_spaces.pages} page(s)")
        if result_spaces.forgeplate_resources or forgeplate_literal:
            errors.append(
                "the separated output must not contain /ForgePlate "
                f"(colour spaces: {result_spaces.forgeplate_resources}, "
                f"literal occurrences: {forgeplate_literal})")

        page_boxes: list[dict[str, tuple[float, ...]]] = []
        page_seps: list[list[str]] = []
        page_sets: list[list[list[str]]] = []
        result_reader = None
        try:
            with input_path.open("rb") as result_handle:
                result_reader = PdfReader(result_handle, strict=False)
                result_meta = PdfMetaReader(result_reader, input_path)
                for page in result_reader.pages:
                    page_boxes.append(_page_boxes(page))
                    seps, sets = _page_spaces(page, result_reader, result_meta)
                    page_seps.append(seps)
                    page_sets.append(sets)
        except Exception as exc:
            errors.append(f"the separated output cannot be scanned per page: {exc}")
            result_reader = None

        if result_reader is not None and page_boxes:
            reference = page_boxes[0]
            for index, boxes in enumerate(page_boxes, start=1):
                if not _boxes_close(reference, boxes):
                    errors.append(
                        f"page {index} does not have the same page size and "
                        f"boxes as page 1 (media/trim/bleed/art must match)")

            if inventory and inventory.get("ok"):
                source = report.get("source") or {}
                source_seps = [str(s) for s in (source.get("separations") or [])]
                source_sets = [tuple(str(x) for x in s)
                               for s in (source.get("device_n_sets") or [])]
                composite_seps = set(page_seps[0])
                composite_sets = set(tuple(s) for s in page_sets[0])
                for name in source_seps:
                    if name not in composite_seps:
                        errors.append(
                            "a source Separation colour space is missing from "
                            f"the composite page 1: /{name}")
                for nameset in source_sets:
                    if tuple(nameset) not in composite_sets:
                        errors.append(
                            "a source DeviceN colour space is missing from the "
                            f"composite page 1: {' /'.join(nameset)}")
                report["preserved"] = {
                    "separations": all(n in composite_seps for n in source_seps),
                    "device_n_sets": all(tuple(s) in composite_sets for s in source_sets),
                }
                report["non_printing_spaces"] = _non_printing_names(
                    source_seps, source_sets,
                    list(result_spaces.separations),
                    [list(s) for s in result_spaces.device_n_sets])

            # Pages 2..N: one isolated printing ink per page, in PitStop's order.
            page_inks: list[dict[str, Any]] = []
            page_ink_keys: dict[str, list[int]] = {}
            for index in range(1, len(page_seps)):
                names: list[str] = []
                for name in page_seps[index]:
                    names.append(str(name))
                for nameset in page_sets[index]:
                    for name in nameset:
                        names.append(str(name))
                printing: dict[str, str] = {}
                nonprinting: list[str] = []
                for name in names:
                    key = _ink_key(name)
                    if not key:
                        continue
                    if usable_ink(key):
                        printing.setdefault(key, name)
                    else:
                        nonprinting.append(str(name))
                page_no = index + 1
                if nonprinting:
                    errors.append(
                        f"page {page_no} carries non-printing colour space(s): "
                        + ", ".join(sorted(set(nonprinting))))
                if not printing:
                    errors.append(f"page {page_no} carries no printing ink")
                    continue
                if len(printing) > 1:
                    errors.append(
                        f"page {page_no} carries more than one printing ink: "
                        + ", ".join(sorted(printing.values())))
                    continue
                key, display = next(iter(printing.items()))
                page_inks.append({"page": page_no, "ink": display, "key": key})
                page_ink_keys.setdefault(key, []).append(page_no)
            report["page_inks"] = page_inks

            expected: list[dict[str, Any]] = []
            output_inks = _ink_name_map(result_spaces.separations,
                                        result_spaces.device_n_sets)
            if not rows:
                errors.append(
                    "the job spec has no cylinder colour rows (separations); the "
                    "printing inks cannot be verified")
            else:
                seen_expected: dict[str, str] = {}
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    color = str(row.get("color") or "").strip()
                    if not color:
                        continue
                    try:
                        key, display = match_order_colour(color, output_inks, ink_map)
                        expected.append({
                            "cylinder": row.get("cylinder"),
                            "color": color,
                            "ink": display,
                            "key": key,
                            "row": row.get("row"),
                        })
                        if key in seen_expected:
                            errors.append(
                                f"the Sales Order colour rows {seen_expected[key]!r} and "
                                f"{color!r} both map to the same printing ink {display!r}; "
                                "the separated output cannot have one page per row")
                        else:
                            seen_expected[key] = color
                        pages = page_ink_keys.get(key) or []
                        if not pages:
                            errors.append(
                                f"the separated output has no page for the order colour "
                                f"{color!r} (ink {display!r})")
                        elif len(pages) > 1:
                            errors.append(
                                f"the printing ink {display!r} appears on more than one "
                                f"page: {pages}")
                    except ValueError as exc:
                        errors.append(str(exc))
            report["expected_inks"] = expected
            report["output_printing_inks"] = sorted(
                {display for key, display in output_inks.items() if usable_ink(key)},
                key=lambda item: item.lower())

        if inventory and inventory.get("ok"):
            source = report.get("source") or {}
            source_seps = [str(s) for s in (source.get("separations") or [])]
            source_sets = [tuple(str(x) for x in s)
                           for s in (source.get("device_n_sets") or [])]
            result_seps = list(result_spaces.separations)
            result_sets = [tuple(s) for s in result_spaces.device_n_sets]
            source_sep_set = set(source_seps)
            source_set_set = set(source_sets)
            result_sep_set = set(result_seps)
            result_set_set = set(result_sets)
            missing_seps = [name for name in source_seps if name not in result_sep_set]
            missing_sets = [list(s) for s in source_sets if s not in result_set_set]
            for name in missing_seps:
                errors.append(
                    "a source Separation colour space is missing from the "
                    f"output: /{name}")
            for nameset in missing_sets:
                errors.append(
                    "a source DeviceN colour space is missing from the output: "
                    + " /".join(nameset))
            added_seps = [name for name in result_seps if name not in source_sep_set]
            added_sets = [list(s) for s in result_sets if s not in source_set_set]
            report["added_separations"] = added_seps
            report["added_device_n_sets"] = added_sets

        try:
            max_mb = float(defaults.get("max_source_mb") or 0)
        except (TypeError, ValueError):
            max_mb = 0.0
        if max_mb > 0 and output_size > max_mb * 1024 * 1024:
            errors.append(
                f"the artwork is {output_size / (1024 * 1024):.1f} MB, above "
                f"the profile limit of {max_mb:g} MB")

    report["errors"] = errors
    report["warnings"] = warnings
    report["ok"] = not errors
    if report_path is not None:
        write_report(report_path, report)
    return report


def write_report(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    text = json.dumps(report, indent=2, ensure_ascii=False, sort_keys=False)
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)

    inv = sub.add_parser("inventory", help="analyse a source PDF for the bridge")
    inv.add_argument("--pdf", required=True)

    chk = sub.add_parser("check", help="validate a transformed PDF")
    chk.add_argument("--input", required=True)
    chk.add_argument("--inventory", required=True)
    chk.add_argument("--job-spec", required=True)
    chk.add_argument("--profiles", required=True)
    chk.add_argument("--report", required=True)
    chk.add_argument("--pass-id", default="")
    chk.add_argument("--output-name", default="")

    args = parser.parse_args(argv)

    if args.mode == "inventory":
        payload = build_inventory(Path(args.pdf))
        # JSON only on stdout, never a traceback on stderr.
        sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        return EXIT_OK if payload.get("ok") else EXIT_ERROR

    report = check_pdf(
        input_path=Path(args.input),
        inventory_path=Path(args.inventory),
        job_spec_path=Path(args.job_spec),
        profiles_path=Path(args.profiles),
        report_path=Path(args.report),
        pass_id=str(args.pass_id or ""),
        output_name=str(args.output_name or ""),
    )
    if report.get("ok"):
        count = len(report.get("result", {}).get("separations") or [])
        sets = len(report.get("result", {}).get("device_n_sets") or [])
        print(f"separation validation ok: {count} Separation space(s), "
              f"{sets} DeviceN set(s)")
        if report.get("warnings"):
            return EXIT_WARNING
        return EXIT_OK
    print("separation validation failed: " + " | ".join(report.get("errors") or []))
    return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
