#!/usr/bin/env python3
"""Redraw-assist pack builder for customer artwork (proof PDFs / pictures).

This is an *assistant* tool for the artist, not a production converter.
It never claims a font match is exact and never modifies the source file.

What it does
------------
1. Inspects a PDF and reports what is really inside it: live text/fonts,
   outlined vector paths, raster images, spot separations, page boxes.
2. For each artwork region supplied by the operator (for example one label
   side, clipped to exclude proof furniture) it:
     - keeps the original artwork presesserved in a clean reference PDF;
     - runs OCR at high resolution and writes the recognised lines as real
       editable PDF text on a separate optional-content layer over the
       artwork (also editable text, never baked into the artwork);
     - compares every OCR line crop with the fonts installed on this machine
       and writes a ranked list of UNVERIFIED font candidates, with specimen
       images and similarity scores, for the artist to try and confirm.
3. Writes a plain-English README, JSON data and a self-contained HTML font
   worksheet (line crops + candidate specimens).

Important limits
----------------
* OCR text is a guide. It can miss or add spaces/characters; the artist must
  verify every line against the original.
* Font candidates are a shape-similarity ranking from installed fonts only.
  A top candidate is not proof: confirm side-by-side at print size. If no
  installed font is close, use the saved crop with a font-identifying service
  or trace the lettering as outlines.
* Proof-sheet furniture (rulers, marks, colour chats) is NOT auto-removed.
  Pass the artwork clip rectangle(s) explicitly. Use `inspect` first.
* The source PDF is only read. Outputs are written only to the requested
  output folder.

Dependencies (install in the Python used for this tool):
    pymupdf pillow numpy opencv-python rapidocr-onnxruntime fonttools
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import io
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import pymupdf  # type: ignore
except Exception:  # pragma: no cover - older PyMuPDF
    import fitz as pymupdf  # type: ignore

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def slugify(value: str, fallback: str = "item") -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9]+", "_", value)
    value = value.strip("_")
    return value[:60] or fallback


def decode_pdf_name(name: str) -> str:
    """Decode PDF #xx escapes in a name token (e.g. PANTONE#203125#20C)."""
    def repl(m: re.Match[str]) -> str:
        return chr(int(m.group(1), 16))
    return re.sub(r"#([0-9A-Fa-f]{2})", repl, name)


def extract_separations(path: Path) -> List[str]:
    """Return named separations found in the raw PDF (best-effort, read-only)."""
    raw = path.read_bytes()
    names: set[str] = set()
    for m in re.finditer(rb"/Separation\s*/([^\s/\[\]<>()]+)", raw):
        names.add(decode_pdf_name(m.group(1).decode("latin1")))
    for m in re.finditer(rb"/DeviceN\s*\[([^\]]+)\]", raw):
        for token in re.findall(rb"/([^\s/\[\]<>()]+)", m.group(1)):
            names.add(decode_pdf_name(token.decode("latin1")))
    return sorted(names, key=lambda s: s.lower())


def page_stats(doc: "pymupdf.Document", page: "pymupdf.Page") -> Dict[str, Any]:
    fonts = page.get_fonts(full=True)
    text = page.get_text("text") or ""
    images = page.get_images(full=True)
    try:
        drawings = len(page.get_drawings())
    except Exception:
        drawings = -1
    return {
        "page": page.number + 1,
        "width_pt": round(page.rect.width, 2),
        "height_pt": round(page.rect.height, 2),
        "width_mm": round(page.rect.width * 25.4 / 72.0, 2),
        "height_mm": round(page.rect.height * 25.4 / 72.0, 2),
        "media_box": [round(v, 2) for v in page.mediabox],
        "crop_box": [round(v, 2) for v in page.cropbox],
        "trim_box": [round(v, 2) for v in page.trimbox],
        "bleed_box": [round(v, 2) for v in page.bleedbox],
        "fonts": [
            {
                "xref": f[0],
                "ext": f[1],
                "type": f[2],
                "basefont": f[3],
                "name": f[4],
                "encoding": f[5],
            }
            for f in fonts
        ],
        "font_count": len(fonts),
        "text_chars": len(text.strip()),
        "images": [
            {
                "xref": im[0],
                "width": im[2],
                "height": im[3],
                "bpc": im[4],
                "colorspace": im[5],
            }
            for im in images
        ],
        "image_count": len(images),
        "drawings": drawings,
    }


def classify_page(st: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Classify measured content, never guessing from file name."""
    reasons: List[str] = []
    live = st["font_count"] > 0 or st["text_chars"] > 0
    raster = st["image_count"] > 0
    vector = st["drawings"] > 0
    if live:
        return (
            "LIVE_TEXT_PRESENT",
            [
                f"{st['font_count']} font(s)",
                f"{st['text_chars']} text character(s)",
                f"{st['image_count']} image(s)",
                f"{st['drawings']} vector path(s)",
            ],
        )
    if raster and vector:
        reasons = [
            "no live fonts / no extractable text",
            f"{st['image_count']} embedded raster image(s)",
            f"{st['drawings']} vector path(s) (text likely outlined)",
        ]
        return "HYBRID_RASTER_VECTOR_OUTLINED_TEXT", reasons
    if raster:
        reasons = [
            "no live fonts / no extractable text",
            f"{st['image_count']} embedded raster image(s) only",
        ]
        return "PICTURE_ONLY_NO_LIVE_TEXT", reasons
    if vector:
        reasons = [
            "no live fonts / no extractable text",
            f"{st['drawings']} vector path(s) (text outlined or no text)",
            "0 embedded raster images",
        ]
        return "VECTOR_OUTLINED_TEXT", reasons
    return "EMPTY_OR_UNRECOGNISED", ["no fonts, text, images or vector paths detected"]


def inspect_document(path: Path) -> Dict[str, Any]:
    doc = pymupdf.open(str(path))
    meta = {k: v for k, v in (doc.metadata or {}).items() if v}
    pages = [page_stats(doc, page) for page in doc]
    classifications = [classify_page(p) for p in pages]
    raw_class, reasons = classifications[0]
    if any(c[0] == "LIVE_TEXT_PRESENT" for c in classifications):
        overall = "LIVE_TEXT_PRESENT"
        overall_reasons = [r for c, rs in classifications if c == "LIVE_TEXT_PRESENT" for r in rs][:4]
    else:
        overall = raw_class
        overall_reasons = reasons
    result = {
        "source": str(path),
        "file_name": path.name,
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "metadata": meta,
        "page_count": len(doc),
        "pages": [
            {
                **p,
                "classification": c,
                "classification_reasons": rs,
            }
            for p, (c, rs) in zip(pages, classifications)
        ],
        "separation_names": extract_separations(path),
        "classification": overall,
        "classification_reasons": overall_reasons,
        "tools": {
            "pymupdf": getattr(pymupdf, "__version__", getattr(pymupdf, "VersionBind", "unknown")),
        },
    }
    return result


# ---------------------------------------------------------------------------
# region / clip definition
# ---------------------------------------------------------------------------


@dataclass
class Region:
    label: str
    page_index: int
    rect: "pymupdf.Rect"
    slug: str = ""

    def __post_init__(self) -> None:
        if not self.slug:
            self.slug = slugify(self.label, f"page{self.page_index + 1}")


def parse_clip(spec: str, index: int) -> Region:
    """Parse `page:x0,y0,x1,y1[:label]` (PyMuPDF page coordinates, points)."""
    parts = spec.split(":")
    if len(parts) < 2:
        raise ValueError(
            f"bad --clip #{index + 1}: {spec!r}; expected page:x0,y0,x1,y1[:label]"
        )
    try:
        page_no = int(parts[0])
        coords = [float(v) for v in parts[1].split(",")]
    except Exception as exc:
        raise ValueError(f"bad --clip #{index + 1}: {spec!r} ({exc})") from exc
    if len(coords) != 4:
        raise ValueError(
            f"bad --clip #{index + 1}: {spec!r}; need exactly four numbers x0,y0,x1,y1"
        )
    x0, y0, x1, y1 = coords
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"bad --clip #{index + 1}: rectangle has non-positive size")
    label = parts[2].strip() if len(parts) > 2 and parts[2].strip() else f"Region {index + 1}"
    # Accept 1-based page numbers too? Be explicit: page index is 0-based as in
    # PyMuPDF, but docs examples use 1-based? We use 1-based because operators
    # think page 1. Convert here.
    if page_no < 1:
        raise ValueError(f"bad --clip #{index + 1}: page number must be 1-based")
    return Region(label=label, page_index=page_no - 1, rect=pymupdf.Rect(*coords))


# ---------------------------------------------------------------------------
# OCR + image helpers
# ---------------------------------------------------------------------------


def render_region(doc: "pymupdf.Document", region: Region, dpi: int, out_png: Path) -> Tuple[int, int]:
    page = doc[region.page_index]
    page_rect = page.rect
    r = region.rect
    if r.x0 < -0.01 or r.y0 < -0.01 or r.x1 > page_rect.width + 0.01 or r.y1 > page_rect.height + 0.01:
        raise ValueError(
            f"clip {tuple(r)} is outside page {region.page_index + 1} "
            f"({page_rect.width:.2f} x {page_rect.height:.2f} pt)"
        )
    pix = page.get_pixmap(clip=r, dpi=dpi, alpha=False)
    pix.save(str(out_png))
    return pix.width, pix.height


def _box_angle(box: Sequence[Sequence[float]]) -> float:
    (x0, y0), (x1, y1) = box[0], box[1]
    return math.degrees(math.atan2(y1 - y0, x1 - x0))


def _warp_line_crop(img_rgb: np.ndarray, box: Sequence[Sequence[float]]) -> np.ndarray:
    pts = np.asarray(box, dtype=np.float32)
    w = int(max(np.linalg.norm(pts[1] - pts[0]), np.linalg.norm(pts[2] - pts[3])))
    h = int(max(np.linalg.norm(pts[3] - pts[0]), np.linalg.norm(pts[2] - pts[1])))
    w = max(2, w)
    h = max(2, h)
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    mat = __import__("cv2").getPerspectiveTransform(pts, dst)
    return __import__("cv2").warpPerspective(
        img_rgb, mat, (w, h), flags=__import__("cv2").INTER_LINEAR, borderValue=(255, 255, 255)
    )


def prepare_line_crop(
    img_rgb: np.ndarray, box: Sequence[Sequence[float]]
) -> Optional[Dict[str, Any]]:
    """Deskew one OCR line, split ink/background, return normalized ink mask + color."""
    import cv2

    crop = _warp_line_crop(img_rgb, box)
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    if float(gray.std()) < 4.0:
        return None
    th, inv = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # Background is decided from the border pixels, not from ink fraction:
    # bold/tight boxes can be >50% ink.
    border = np.concatenate([inv[0, :], inv[-1, :], inv[:, 0], inv[:, -1]])
    if border.size == 0:
        return None
    border_inv_fraction = float((border > 0).mean())
    fg = (gray >= th) if border_inv_fraction > 0.5 else (gray < th)
    fg_u8 = (fg.astype(np.uint8) * 255)
    ys, xs = np.where(fg_u8 > 0)
    if len(xs) == 0:
        return None
    fg_crop = fg_u8[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    color_crop = crop[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    # Median foreground colour from original pixels inside foreground mask.
    fg_pixels = color_crop[fg_crop > 0]
    if len(fg_pixels):
        color = tuple(int(v) for v in np.median(fg_pixels, axis=0))
    else:
        color = (0, 0, 0)
    # drop empty columns so word spacing does not hurt shape matching
    cols = (fg_crop > 0).sum(axis=0) > 0
    fg_nospace = fg_crop[:, cols]
    if fg_nospace.size == 0:
        return None
    H = 64
    W = max(1, int(round(fg_nospace.shape[1] * H / fg_nospace.shape[0])))
    norm = cv2.resize(fg_nospace, (W, H), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    # pad color crop a little for the saved line crop
    pad = max(4, int(0.08 * max(color_crop.shape[:2])))
    padded = cv2.copyMakeBorder(
        cv2.cvtColor(color_crop, cv2.COLOR_RGB2BGR),
        pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255)
    )
    return {
        "norm": norm,
        "shape": (int(norm.shape[1]), int(norm.shape[0])),
        "color": color,
        "crop_bgr": padded,
        "source_height_px": int(fg_crop.shape[0]),
        "source_width_px": int(fg_crop.shape[1]),
    }


# ---------------------------------------------------------------------------
# installed-font catalog + shape candidate matcher
# ---------------------------------------------------------------------------


def font_dirs() -> List[Path]:
    candidates = [
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
        Path(r"C:\Program Files\Common Files\Adobe\Fonts"),
        Path(os.environ.get("APPDATA", "")) / "Adobe" / "CoreSync" / "plugins" / "livetype",
    ]
    return [p for p in candidates if str(p) and p.is_dir()]


def _render_text_norm(text: str, font: Any) -> Optional[np.ndarray]:
    """Render one line with an already-loaded PIL font and return its normalized ink mask."""
    try:
        bbox = font.getbbox(text)
    except Exception:
        return None
    if not bbox or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
        return None
    w = max(1, bbox[2] - bbox[0] + 20)
    h = max(1, bbox[3] - bbox[1] + 20)
    im = Image.new("L", (w, h), 0)
    ImageDraw.Draw(im).text((10 - bbox[0], 10 - bbox[1]), text, fill=255, font=font)
    arr = np.array(im)
    ys, xs = np.where(arr > 40)
    if len(xs) == 0:
        return None
    arr = arr[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    cols = (arr > 40).sum(axis=0) > 0
    arr = arr[:, cols]
    if arr.shape[1] == 0:
        return None
    H = 64
    W = max(1, int(round(arr.shape[1] * H / arr.shape[0])))
    import cv2
    return cv2.resize(arr, (W, H), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0


def _text_covered(text: str, available_chars: set[str]) -> bool:
    for ch in text:
        if not ch.isspace() and ch not in available_chars:
            return False
    return True


def _match_face_chunk(payload: Tuple[List[Dict[str, Any]], List[Tuple[int, str, np.ndarray]]]) -> List[Tuple[int, Dict[str, Any]]]:
    """Worker: compare a chunk of fonts with every active OCR line.

    Font-major loop: each font file is opened once for the whole batch instead
    of once per line. Top-level function so Windows multiprocessing can pickle it.
    """
    faces, lines_payload = payload
    out: List[Tuple[int, Dict[str, Any]]] = []
    for face in faces:
        font = None
        try:
            font = ImageFont.truetype(face["path"], 80, index=face["index"])
        except Exception:
            continue
        try:
            for line_idx, text, norm in lines_payload:
                if not _text_covered(text, face["has_chars"]):
                    continue
                mask = _render_text_norm(text, font)
                if mask is None:
                    continue
                score, dice, ar = FontCatalog._score_pair(norm, mask)
                out.append(
                    (
                        line_idx,
                        {
                            "score": float(score),
                            "dice": float(dice),
                            "aspect_ratio": float(ar),
                            "family": face["family"],
                            "style": face["style"],
                            "name": face["name"],
                            "font_file": face["font_file"],
                            "font_path": face["path"],
                            "font_index": face["index"],
                            "match_text": text,
                        },
                    )
                )
        finally:
            try:
                font.close()
            except Exception:
                pass
    return out


def _top_per_family(entries: List[Dict[str, Any]], top_n: int) -> List[Dict[str, Any]]:
    """Rank candidates and keep the best style of each font family."""
    entries.sort(key=lambda x: x["score"], reverse=True)
    out: List[Dict[str, Any]] = []
    seen_family: set[str] = set()
    for item in entries:
        fam_key = str(item.get("family") or "").strip().lower()
        if fam_key in seen_family:
            continue
        seen_family.add(fam_key)
        out.append(item)
        if len(out) >= top_n:
            break
    return out


class FontCatalog:
    def __init__(self) -> None:
        self.faces: List[Dict[str, Any]] = []
        self.scan_seconds = 0.0
        t0 = time.time()
        paths: List[Path] = []
        for d in font_dirs():
            try:
                paths.extend(
                    p for p in d.rglob("*")
                    if p.is_file() and p.suffix.lower() in (".ttf", ".otf", ".ttc")
                )
            except Exception:
                continue
        seen_paths: set[str] = set()
        for p in paths:
            sp = str(p.resolve()).lower()
            if sp in seen_paths:
                continue
            seen_paths.add(sp)
            try:
                from fontTools.ttLib import TTCollection, TTFont
                if p.suffix.lower() == ".ttc":
                    try:
                        fonts = TTCollection(str(p), lazy=True).fonts
                    except Exception:
                        continue
                else:
                    fonts = [TTFont(str(p), lazy=True)]
                for idx, f in enumerate(fonts):
                    try:
                        name = f["name"]
                        fam = name.getDebugName(1) or p.stem
                        style = name.getDebugName(2) or ""
                        full = name.getDebugName(4) or fam
                        post = name.getDebugName(6) or full
                        cmap = f.getBestCmap() or {}
                        # Keep fonts that cover basic Latin letters/digits.
                        if not all(ord(c) in cmap for c in "AaBbCc123"):
                            continue
                        self.faces.append(
                            {
                                "path": str(p),
                                "index": idx,
                                "family": fam,
                                "style": style,
                                "full": full,
                                "ps": post,
                                "cmap": cmap,
                            }
                        )
                    except Exception:
                        continue
            except Exception:
                continue
        self.faces.sort(key=lambda f: (f["family"].lower(), f["style"].lower(), f["path"].lower()))
        self.scan_seconds = time.time() - t0
        self._specimen_cache: Dict[Tuple[str, int, str], Optional[bytes]] = {}

    @staticmethod
    def _face_label(face: Dict[str, Any]) -> str:
        fam = face["family"].strip()
        sty = face["style"].strip()
        if sty and sty.lower() not in ("regular", "normal", "book"):
            return f"{fam} {sty}".strip()
        return fam

    @staticmethod
    def _score_pair(a: np.ndarray, b: np.ndarray) -> Tuple[float, float, float]:
        import cv2
        Ha, Wa = a.shape[:2]
        Hb, Wb = b.shape[:2]
        bb = cv2.resize(b, (Wa, Ha), interpolation=cv2.INTER_AREA)
        a_bin = a > 0.35
        b_bin = bb > 0.35
        inter = float((a_bin & b_bin).sum())
        denom = float(a_bin.sum() + b_bin.sum())
        dice = 2.0 * inter / denom if denom else 0.0
        ar = min(Wa / max(1, Wb), Wb / max(1, Wa))
        return 0.75 * dice + 0.25 * ar, dice, ar

    def match_many(
        self,
        items: Sequence[Dict[str, Any]],
        top_n: int = 6,
        workers: int = 0,
    ) -> List[List[Dict[str, Any]]]:
        """Match many OCR lines against installed fonts in one font-major batch.

        Each font file is opened once per pass instead of once per line, and
        the per-line masks are not cached across lines. Face chunks can be
        compared in parallel processes (workers=0 auto, 1 = single process).
        """
        if not items:
            return []
        originals = [str(item.get("text") or "") for item in items]
        active_texts = list(originals)
        norms = [item["norm"] for item in items]
        results: List[List[Dict[str, Any]]] = [[] for _ in items]
        counts = [0] * len(items)
        cpu_count = os.cpu_count() or 1
        if not workers or workers <= 0:
            requested_workers = min(cpu_count, 8)
        else:
            requested_workers = max(1, min(int(workers), 32))

        for pass_index in range(2):
            active: List[int] = []
            if pass_index == 0:
                active = [i for i, text in enumerate(active_texts) if text.strip()]
            else:
                reduced_items: List[Tuple[int, str]] = []
                for i, original in enumerate(originals):
                    if not original.strip() or counts[i] >= 20:
                        continue
                    reduced = re.sub(r"[^\w\s]", " ", original).strip()
                    if reduced and reduced != active_texts[i]:
                        reduced_items.append((i, reduced))
                for i, reduced in reduced_items:
                    active_texts[i] = reduced
                    results[i] = []
                    counts[i] = 0
                    active.append(i)
            if not active:
                if pass_index == 1:
                    break
                continue

            needed_chars: set[str] = set()
            for i in active:
                needed_chars.update(ch for ch in active_texts[i] if not ch.isspace())
            faces_payload: List[Dict[str, Any]] = []
            for face in self.faces:
                available = {ch for ch in needed_chars if ord(ch) in face["cmap"]}
                if not available:
                    continue
                faces_payload.append(
                    {
                        "path": face["path"],
                        "index": face["index"],
                        "family": face["family"],
                        "style": face["style"],
                        "name": self._face_label(face),
                        "font_file": os.path.basename(face["path"]),
                        "has_chars": available,
                    }
                )
            if not faces_payload:
                continue
            lines_payload = [(i, active_texts[i], norms[i]) for i in active]
            total_ops = len(faces_payload) * len(lines_payload)
            use_workers = requested_workers
            if use_workers <= 1 or total_ops < 1500 or len(faces_payload) < use_workers * 2:
                use_workers = 1

            def run_local() -> List[Tuple[int, Dict[str, Any]]]:
                return _match_face_chunk((faces_payload, lines_payload))

            if use_workers > 1:
                from concurrent.futures import ProcessPoolExecutor
                chunk_size = max(1, math.ceil(len(faces_payload) / use_workers))
                chunks = [faces_payload[s : s + chunk_size] for s in range(0, len(faces_payload), chunk_size)]
                try:
                    with ProcessPoolExecutor(max_workers=len(chunks)) as pool:
                        merged: List[Tuple[int, Dict[str, Any]]] = []
                        for chunk_result in pool.map(_match_face_chunk, [(chunk, lines_payload) for chunk in chunks]):
                            merged.extend(chunk_result)
                except Exception as exc:
                    print(f"  font matching worker pool failed ({exc}); using single process", flush=True)
                    merged = run_local()
            else:
                merged = run_local()
            for line_idx, cand in merged:
                results[line_idx].append(cand)
                counts[line_idx] += 1

        return [_top_per_family(entries, top_n) for entries in results]

    def match(self, text: str, norm: np.ndarray, top_n: int = 6, workers: int = 1) -> List[Dict[str, Any]]:
        if not text.strip():
            return []
        return self.match_many([{"text": text, "norm": norm}], top_n=top_n, workers=workers)[0]

    def specimen_png(self, text: str, face_path: str, face_index: int) -> Optional[bytes]:
        key = (text, face_index, face_path)
        if key in self._specimen_cache:
            return self._specimen_cache[key]
        try:
            f = ImageFont.truetype(face_path, 44, index=face_index)
            bbox = f.getbbox(text)
            if not bbox:
                self._specimen_cache[key] = None
                return None
            w = max(10, bbox[2] - bbox[0] + 16)
            h = max(10, bbox[3] - bbox[1] + 16)
            im = Image.new("RGB", (w, h), (255, 255, 255))
            ImageDraw.Draw(im).text((8 - bbox[0], 8 - bbox[1]), text, fill=(20, 20, 20), font=f)
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            data = buf.getvalue()
            self._specimen_cache[key] = data
            return data
        except Exception:
            self._specimen_cache[key] = None
            return None


def candidate_note(top_score: Optional[float]) -> str:
    if top_score is None:
        return "no installed font candidate"
    if top_score >= 0.90:
        return "strong shape match — STILL VERIFY visually"
    if top_score >= 0.80:
        return "possible shape match — VERIFY visually"
    return "weak / no close installed font — try online finder or trace"


# ---------------------------------------------------------------------------
# editable draft PDF
# ---------------------------------------------------------------------------


def _wrap_page_content_in_ocg(doc: "pymupdf.Document", page: "pymupdf.Page", mc_name: str, ocg_xref: int) -> None:
    """Wrap the page's existing content (all streams) in /OC /mc_name BDC ... EMC."""
    contents = page.get_contents()
    if not contents:
        return
    # Find the resource dict xref (usually indirect) and add/merge Properties.
    res_type, res_val = doc.xref_get_key(page.xref, "Resources")
    if res_type == "xref":
        res_xref = int(res_val.split()[0])
    else:
        raise RuntimeError("page has direct Resources dictionary; cannot wrap layering safely")
    prop_type, prop_val = doc.xref_get_key(res_xref, "Properties")
    if prop_type == "null" or not prop_val:
        doc.xref_set_key(res_xref, "Properties", f"<</{mc_name} {ocg_xref} 0 R>>")
    else:
        # Append entry into existing Properties dictionary.
        inner = prop_val.strip()
        if not inner.startswith("<<"):
            raise RuntimeError(f"unexpected Properties value: {prop_val[:80]}")
        new_val = inner[:-2] + f"/{mc_name} {ocg_xref} 0 R>>"
        doc.xref_set_key(res_xref, "Properties", new_val)
    first, last = contents[0], contents[-1]
    s_first = doc.xref_stream(first)
    doc.update_stream(first, f"/OC /{mc_name} BDC\n".encode("ascii") + s_first)
    s_last = doc.xref_stream(last)
    doc.update_stream(last, s_last + b"\nEMC\n")


def build_editable_draft(
    src_path: Path,
    regions: Sequence[Region],
    region_data: Sequence[Dict[str, Any]],
    out_pdf: Path,
    out_reference_pdf: Path,
    out_text_pdf: Path,
    title: str,
) -> Dict[str, Any]:
    """Create artwork reference, OCR-text-only and layered editable draft PDFs."""
    try:
        import reportlab  # type: ignore
        vera = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
    except Exception:
        vera = None
    if not vera or not vera.exists():
        for cand in [
            Path(r"C:\Windows\Fonts\segoeui.ttf"),
            Path(r"C:\Windows\Fonts\arial.ttf"),
        ]:
            if cand.exists():
                vera = cand
                break
    if not vera or not vera.exists():
        raise RuntimeError("no embeddable guide font found (need reportlab's Vera.ttf or a system TTF)")
    doc_font = pymupdf.Font(fontfile=str(vera))

    src = pymupdf.open(str(src_path))
    insertion_stats: List[Dict[str, Any]] = []

    def _new_doc_with_pages(
        include_artwork: bool,
        include_ocr: bool,
        ocr_default_on: bool,
        title_suffix: str,
        record_stats: bool = False,
        force_ocr_color: Optional[Tuple[float, float, float]] = None,
    ) -> "pymupdf.Document":
        out = pymupdf.open()
        out.set_metadata(
            {
                "title": f"{title} — {title_suffix}",
                "creator": "redraw_assist.py",
                "producer": "PyMuPDF",
                "subject": "AI-assisted redraw draft — artist must verify",
            }
        )
        art_ocg = (
            out.add_ocg("ARTWORK_REFERENCE", on=True)
            if include_artwork
            else None
        )
        ocr_ocg = (
            out.add_ocg("OCR_TEXT_EDITABLE_VERIFY", on=ocr_default_on)
            if include_ocr
            else None
        )
        for region, rdata in zip(regions, region_data):
            w, h = region.rect.width, region.rect.height
            page = out.new_page(width=w, height=h)
            if include_artwork:
                page.show_pdf_page(
                    pymupdf.Rect(0, 0, w, h),
                    src,
                    region.page_index,
                    clip=region.rect,
                    keep_proportion=False,
                )
                _wrap_page_content_in_ocg(out, page, "MC_ART", art_ocg)
            # Simple page label in metadata not needed; PDF has pages in operand order.
            if include_ocr and ocr_ocg is not None and rdata.get("lines"):
                page.insert_font(fontname="OCRGuide", fontfile=str(vera))
                # Map rendered OCR pixels back to this page's point coordinates.
                sx = w / rdata["render_px"][0]
                sy = h / rdata["render_px"][1]
                page_insertions = []
                for line in rdata["lines"]:
                    box = line["box_px"]
                    xs = [p[0] for p in box]
                    ys = [p[1] for p in box]
                    x0_pt = max(0.0, min(xs) * sx)
                    x1_pt = min(w, max(xs) * sx)
                    y0_pt = max(0.0, min(ys) * sy)
                    y1_pt = min(h, max(ys) * sy)
                    if x1_pt <= x0_pt or y1_pt <= y0_pt:
                        continue
                    text = line["text"]
                    w_pt = x1_pt - x0_pt
                    h_pt = y1_pt - y0_pt
                    # OCR box is tight around glyphs; guide font size a little smaller.
                    fs = max(2.0, h_pt * 0.82)
                    tw = doc_font.text_length(text, fontsize=fs)
                    if tw > w_pt and tw > 0:
                        fs = max(1.8, fs * (w_pt / tw))
                    color = line.get("color_rgb")
                    color_tuple = tuple(min(1.0, max(0.0, c / 255.0)) for c in color) if color else (0.1, 0.1, 0.1)
                    if force_ocr_color is not None:
                        color_tuple = force_ocr_color
                    # Rotation: handle roughly rotated lines; most labels are horizontal.
                    angle = line.get("angle_deg", 0.0)
                    rot = 0
                    if angle > 45 and angle <= 135:
                        rot = 270
                    elif angle < -45 and angle >= -135:
                        rot = 90
                    rect = pymupdf.Rect(x0_pt, y0_pt, x1_pt, y1_pt)
                    if rot == 0:
                        rc = -1.0
                        cur_fs = fs
                        for _ in range(6):
                            rc = page.insert_textbox(
                                rect,
                                text,
                                fontsize=cur_fs,
                                fontname="OCRGuide",
                                color=color_tuple,
                                fill_opacity=0.92,
                                oc=ocr_ocg,
                                align=0,
                            )
                            if rc >= 0:
                                fs = cur_fs
                                break
                            cur_fs *= 0.85
                        if rc < 0:
                            # Last resort: insert on baseline at box top (still editable text)
                            page.insert_text(
                                (x0_pt, y0_pt + fs),
                                text,
                                fontsize=fs,
                                fontname="OCRGuide",
                                color=color_tuple,
                                fill_opacity=0.92,
                                oc=ocr_ocg,
                            )
                            rc = 0.0
                    else:
                        # Rotated OCR line: place text box in the unrotated rect.
                        rc = page.insert_textbox(
                            rect,
                            text,
                            fontsize=fs,
                            fontname="OCRGuide",
                            color=color_tuple,
                            fill_opacity=0.92,
                            oc=ocr_ocg,
                            align=0,
                            rotate=rot,
                        )
                        if rc < 0:
                            rc = page.insert_textbox(
                                pymupdf.Rect(x0_pt, y0_pt, max(x1_pt, x0_pt + 5), max(y1_pt, y0_pt + 5)),
                                text,
                                fontsize=max(1.8, fs * 0.8),
                                fontname="OCRGuide",
                                color=color_tuple,
                                fill_opacity=0.92,
                                oc=ocr_ocg,
                                align=0,
                                rotate=rot,
                            )
                    page_insertions.append({"line": line["id"], "rc": round(float(rc), 2), "fontsize_pt": round(fs, 2), "rotate": rot})
                if record_stats:
                    insertion_stats.append(
                        {
                            "region": region.label,
                            "lines": len(rdata["lines"]),
                            "inserted": len(page_insertions),
                            "insertions": page_insertions,
                        }
                    )
        return out

    # 1. Artwork reference PDF (clean clip, no OCR layer)
    ref_doc = _new_doc_with_pages(
        include_artwork=True,
        include_ocr=False,
        ocr_default_on=False,
        title_suffix="artwork reference",
    )
    ref_doc.save(str(out_reference_pdf), garbage=3, deflate=True)
    ref_doc.close()

    # 2. Editable OCR text only (real text objects on white pages, visible)
    text_doc = _new_doc_with_pages(
        include_artwork=False,
        include_ocr=True,
        ocr_default_on=True,
        title_suffix="editable OCR text draft",
    )
    text_doc.save(str(out_text_pdf), garbage=3, deflate=True)
    text_doc.close()

    # 3. Combined draft PDF: artwork visible, editable OCR layer (magenta guide) visible by default
    edit_doc = _new_doc_with_pages(
        include_artwork=True,
        include_ocr=True,
        ocr_default_on=True,
        title_suffix="layered artwork + editable OCR draft",
        record_stats=True,
        force_ocr_color=(0.82, 0.0, 0.40),
    )
    edit_doc.save(str(out_pdf), garbage=3, deflate=True)
    edit_doc.close()
    src.close()
    return {
        "guide_font": str(vera),
        "editable_pdf": out_pdf.name,
        "reference_pdf": out_reference_pdf.name,
        "ocr_text_only_pdf": out_text_pdf.name,
        "ocr_layer_name": "OCR_TEXT_EDITABLE_VERIFY",
        "artwork_layer_name": "ARTWORK_REFERENCE",
        "ocr_layer_default_on_in_editable": True,
        "ocr_layer_default_on_in_text_only": True,
        "ocr_guide_color_in_editable_rgb": [0.82, 0.0, 0.40],
        "insertions": insertion_stats,
    }


# ---------------------------------------------------------------------------
# HTML font worksheet
# ---------------------------------------------------------------------------


def b64_png(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def write_font_html(
    path: Path,
    doc_info: Dict[str, Any],
    regions: Sequence[Region],
    region_data: Sequence[Dict[str, Any]],
    guide_note: str,
) -> None:
    esc = html.escape
    css = """
    body{font-family:Segoe UI,Arial,sans-serif;margin:0;background:#f4f6f8;color:#1d2733;}
    header{background:#16233a;color:#fff;padding:22px 28px;}
    header h1{margin:0 0 6px 0;font-size:21px;}
    header .sub{font-size:13px;opacity:.88;line-height:1.45;}
    .warn{background:#fff4d6;border-left:6px solid #d98c00;margin:18px 28px;padding:12px 16px;font-size:13px;line-height:1.45;}
    .controls{padding:0 28px 6px 28px;}
    .controls input{width:340px;max-width:90%;padding:8px 10px;border:1px solid #b9c2cc;border-radius:6px;font-size:13px;}
    .region{margin:20px 28px;background:#fff;border:1px solid #cfd7df;border-radius:8px;overflow:hidden;}
    .region h2{margin:0;padding:12px 16px;background:#e7edf4;font-size:16px;}
    .region .meta{padding:8px 16px;font-size:12px;color:#4b5a6a;background:#f8fafc;border-bottom:1px solid #e3e9ef;}
    .line{display:grid;grid-template-columns:46px 1fr;gap:0;border-top:1px solid #e8edf2;padding:12px 14px;}
    .idx{font-size:12px;color:#6a7887;padding-top:4px;}
    .crop{background:#eef2f5;border:1px solid #d5dde5;padding:4px;display:inline-block;max-width:100%;}
    .crop img{max-height:72px;max-width:100%;display:block;}
    .ocrline{font-family:Consolas,monospace;font-size:13px;margin:6px 0 3px 0;word-break:break-word;}
    .badges{font-size:11.5px;color:#52606d;margin-bottom:8px;line-height:1.5;}
    .badge{display:inline-block;padding:1px 7px;border-radius:10px;margin-right:6px;background:#e8eef5;color:#1f3a56;}
    .badge.warn{background:#fff0cc;color:#714b00;}
    table.cands{border-collapse:collapse;width:100%;margin-top:6px;font-size:12px;}
    table.cands th{text-align:left;background:#f2f6fa;border-bottom:1px solid #d5dee7;padding:5px 6px;font-weight:600;}
    table.cands td{border-bottom:1px solid #edf1f5;padding:5px 6px;vertical-align:middle;}
    .spec{max-height:48px;max-width:420px;display:block;background:#fff;border:1px solid #e4e9ee;padding:2px;}
    .score{font-family:Consolas,monospace;font-weight:600;}
    .note{font-size:11px;color:#6a7887;}
    .small{font-size:11px;color:#6a7887;}
    code{background:#eef2f6;padding:1px 4px;border-radius:4px;}
    @media print{header{background:#16233a !important;-webkit-print-color-adjust:exact;} .controls{display:none;}}
    """
    parts: List[str] = []
    parts.append("<!doctype html><html lang='en'><head><meta charset='utf-8'>")
    parts.append(f"<title>Font candidates — {esc(doc_info['file_name'])}</title>")
    parts.append(f"<style>{css}</style></head><body>")
    parts.append("<header>")
    parts.append(f"<h1>Font candidate worksheet — {esc(doc_info['file_name'])}</h1>")
    parts.append(
        "<div class='sub'>AI-assisted redraw reference only. All font results are "
        "<b>UNVERIFIED CANDIDATES</b>, ranked by a simple shape-similarity score "
        "against fonts installed on this machine. A human artist must compare candidates "
        "at print size and confirm the exact font (or trace outlined lettering / get customer approval)."
        "</div></header>"
    )
    parts.append(
        "<div class='warn'><b>Read before use:</b> OCR text can contain mistakes "
        "(missing spaces, wrong characters, missed lines). The editable PDF text layer is a guide, "
        "not a finished artwork. Never send a redrawn PDF to a customer or to engraving until an "
        "artist has checked every line, barcode, colour and dimension against the customer's reference."
        f"<br><span class='small'>{esc(guide_note)}</span></div>"
    )
    parts.append(
        "<div class='controls'><input id='filter' type='search' "
        "placeholder='Filter by OCR text or font name…' oninput='filterLines()'></div>"
    )
    parts.append("<script>function filterLines(){var q=document.getElementById('filter').value.toLowerCase();"
                 "document.querySelectorAll('.line').forEach(function(el){var t=el.getAttribute('data-search')||'';"
                 "el.style.display=(!q||t.indexOf(q)>=0)?'':'none';});}</script>")

    for region, rdata in zip(regions, region_data):
        parts.append("<section class='region'>")
        parts.append(f"<h2>{esc(region.label)}</h2>")
        parts.append(
            "<div class='meta'>"
            f"Page {region.page_index + 1} · clip {tuple(round(v, 2) for v in region.rect)} pt "
            f"({region.rect.width * 25.4 / 72:.1f} × {region.rect.height * 25.4 / 72:.1f} mm) · "
            f"{len(rdata['lines'])} OCR line(s)"
            "</div>"
        )
        if not rdata["lines"]:
            parts.append("<div class='line'><div></div><div>No OCR text detected in this region.</div></div>")
        for line in rdata["lines"]:
            search = " ".join([line["text"]] + [c["name"] for c in line.get("candidates", [])]).lower()
            parts.append(f"<div class='line' data-search='{esc(search, quote=True)}'>")
            parts.append(f"<div class='idx'>#{line['id']}</div><div>")
            if line.get("crop_file"):
                parts.append(
                    f"<div class='crop'><img src='line_crops/{esc(line['crop_file'])}' alt='OCR line crop'></div>"
                )
            parts.append(f"<div class='ocrline'>{esc(line['text'])}</div>")
            top = line.get("candidates", [])
            top_score = top[0]["score"] if top else None
            badges = [
                f"<span class='badge'>OCR confidence {line['ocr_score']:.2f}</span>",
                f"<span class='badge'>box {line['source_width_px']}×{line['source_height_px']} px</span>",
                f"<span class='badge{' warn' if (top_score or 0) < 0.80 else ''}'>{esc(line['candidate_note'])}</span>",
            ]
            if line.get("small_text"):
                badges.append("<span class='badge warn'>small text — matching less reliable</span>")
            if line.get("angle_deg") and abs(line["angle_deg"]) > 5:
                badges.append(f"<span class='badge'>angle {line['angle_deg']:.0f}°</span>")
            parts.append("<div class='badges'>" + "".join(badges) + "</div>")
            if top:
                parts.append("<table class='cands'><tr><th>#</th><th>Candidate font (unverified)</th>"
                             "<th>Specimen</th><th>Score</th><th>Detail</th></tr>")
                for rank, cand in enumerate(top, 1):
                    spec_html = ""
                    if cand.get("specimen_b64"):
                        spec_html = f"<img class='spec' src='data:image/png;base64,{cand['specimen_b64']}' alt='specimen'>"
                    parts.append(
                        "<tr>"
                        f"<td>{rank}</td>"
                        f"<td><b>{esc(cand['name'])}</b><br><span class='note'>{esc(cand['font_file'])}</span></td>"
                        f"<td>{spec_html}</td>"
                        f"<td class='score'>{cand['score']:.3f}</td>"
                        f"<td class='note'>dice {cand['dice']:.3f}<br>aspect {cand['aspect_ratio']:.2f}</td>"
                        "</tr>"
                    )
                parts.append("</table>")
            else:
                parts.append("<div class='note'>No installed font could render the OCR characters; "
                             "try a different OCR read or a font-identification service with the crop above.</div>")
            parts.append("</div></div>")
        parts.append("</section>")
    parts.append("</body></html>")
    path.write_text("\n".join(parts), encoding="utf-8")


# ---------------------------------------------------------------------------
# README + pack generation
# ---------------------------------------------------------------------------


def write_pack_readme(
    path: Path,
    doc_info: Dict[str, Any],
    regions: Sequence[Region],
    region_data: Sequence[Dict[str, Any]],
    extra_notes: Sequence[str],
) -> None:
    lines: List[str] = []
    lines.append(f"# Redraw pack — {doc_info['file_name']}")
    lines.append("")
    lines.append("> **AI-assisted draft only.** A human artist must check every line, colour, "
                 "barcode, dimension and font before this artwork is approved, sent to a customer "
                 "or sent to engraving.")
    lines.append("")
    lines.append("## Source")
    lines.append("")
    lines.append(f"- Source file: `{doc_info['source']}`")
    lines.append(f"- Size: {doc_info['size_bytes']:,} bytes · SHA-256 `{doc_info['sha256']}`")
    lines.append(f"- Pages: {doc_info['page_count']} · Classification: `{doc_info['classification']}`")
    for r in doc_info["classification_reasons"]:
        lines.append(f"  - {r}")
    if doc_info.get("metadata"):
        lines.append("- PDF metadata: " + ", ".join(f"{k}={v}" for k, v in doc_info["metadata"].items()))
    if doc_info.get("separation_names"):
        lines.append("- Named separations in source: " + ", ".join(f"`{n}`" for n in doc_info["separation_names"]))
    else:
        lines.append("- Named separations in source: none detected (possibly raster/device colour only)")
    lines.append("")
    lines.append("## What is in this pack")
    lines.append("")
    lines.append("| File | What it is |")
    lines.append("|---|---|")
    lines.append("| `editable_draft.pdf` | Clipped original artwork plus OCR lines as **real editable text** on separate layers. `ARTWORK_REFERENCE` and `OCR_TEXT_EDITABLE_VERIFY` are both on by default. The OCR guide is drawn in magenta so it is clearly a working overlay, not a claim of font match; hide either layer in the Layers panel of Acrobat/Illustrator. |")
    lines.append("| `ocr_text_only_draft.pdf` | The same OCR lines as real editable text on plain white pages — no artwork underneath, coloured approximately like the source text. Use this to edit/copy text, apply candidate fonts and then align against the artwork reference. |")
    lines.append("| `artwork_reference.pdf` | Clean clipped artwork only — no OCR text layer, no proof furniture outside the clip. Original vectors/rasters preserved. |")
    lines.append("| `font_candidates.html` | Open in a browser. Per OCR line: the original line crop, OCR text, and the closest **installed** fonts with specimen images and similarity scores. Searchable. |")
    lines.append("| `font_candidates.json` | Same candidate data in machine-readable form. |")
    lines.append("| `ocr_lines.json` | OCR lines, boxes, colours and crop files. |")
    lines.append("| `line_crops/` | Original line crops at render DPI — ready to upload to a font-identification service if the local list is weak. |")
    lines.append("| `report.json` | Full measured report (page boxes, fonts, images, clipped regions, OCR, font-candidate metadata). |")
    lines.append("")
    lines.append("## Regions (artwork clips supplied by the operator)")
    lines.append("")
    lines.append("| Region | Page | Clip (pt, top-left origin) | Size (mm) | OCR lines | Render px |")
    lines.append("|---|---|---|---|---|---|")
    for region, rdata in zip(regions, region_data):
        lines.append(
            f"| {region.label} | {region.page_index + 1} | "
            f"{tuple(round(v, 2) for v in region.rect)} | "
            f"{region.rect.width * 25.4 / 72:.1f} × {region.rect.height * 25.4 / 72:.1f} | "
            f"{len(rdata['lines'])} | {rdata['render_px'][0]} × {rdata['render_px'][1]} |"
        )
    lines.append("")
    if extra_notes:
        lines.append("## Notes")
        lines.append("")
        for n in extra_notes:
            lines.append(f"- {n}")
        lines.append("")
    # repeated candidates summary
    fam_stats: Dict[str, Dict[str, Any]] = {}
    for rdata in region_data:
        for line in rdata["lines"]:
            for rank, cand in enumerate(line.get("candidates", [])[:3]):
                key = cand["name"]
                s = fam_stats.setdefault(key, {"lines": 0, "top1": 0, "best": 0.0, "worst": 1.0, "font_file": cand["font_file"]})
                s["lines"] += 1
                if rank == 0:
                    s["top1"] += 1
                s["best"] = max(s["best"], cand["score"])
                s["worst"] = min(s["worst"], cand["score"])
    if fam_stats:
        lines.append("## Recurring font candidates (unverified)")
        lines.append("")
        lines.append("A font appearing on several lines is a stronger hint, but still **not confirmation** "
                     "— especially for logos and custom lettering.")
        lines.append("")
        lines.append("| Candidate font | Lines in top 3 | Top-1 lines | Best score | File |")
        lines.append("|---|---|---|---|---|")
        ranked = sorted(fam_stats.items(), key=lambda kv: (kv[1]["top1"], kv[1]["lines"], kv[1]["best"]), reverse=True)
        for name, s in ranked[:15]:
            lines.append(f"| {name} | {s['lines']} | {s['top1']} | {s['best']:.3f} | `{s['font_file']}` |")
        lines.append("")
    lines.append("## How the artist should use this pack")
    lines.append("")
    lines.append("1. Open `font_candidates.html` next to `artwork_reference.pdf` (or the original customer file).")
    lines.append("2. Start with the largest, clearest text lines — their candidate scores are the most reliable. "
                 "Small body copy, text over photos and script logos need extra care.")
    lines.append("3. Use `ocr_text_only_draft.pdf` to edit/correct OCR text and apply the confirmed font. "
                 "In `editable_draft.pdf`, hide/show `OCR_TEXT_EDITABLE_VERIFY` and `ARTWORK_REFERENCE` in the "
                 "Layers panel to check position against the original (the magenta OCR guide is only a guide).")
    lines.append("4. Correct every OCR mistake (spacing, characters, punctuation), then apply the confirmed font. "
                 "The guide font (Vera) is only for editability — it is not a suggested match.")
    lines.append("5. If the top candidates all look wrong (or the text is a logo/custom lettering), "
                 "use `line_crops/` with a font-identification service, or redraw the lettering as outlines. "
                 "Never silently substitute a similar font.")
    lines.append("6. Record confirmed fonts per customer/design so repeat jobs can reuse a template.")
    lines.append("7. Compare the redrawn PDF with the original side by side / overlay, then run the normal "
                 "prepress checks and human sign-off before customer proof or engraving.")
    lines.append("")
    lines.append("*Generated by scripts/redraw_assist.py. Font candidates are heuristic shape comparisons "
                 "against locally installed fonts; none is a confirmed match.*")
    path.write_text("\n".join(lines), encoding="utf-8")


def pack_document(
    pdf_path: Path,
    out_dir: Path,
    clips: Sequence[Region],
    dpi: int = 300,
    top_fonts: int = 6,
    skip_font_match: bool = False,
    font_workers: int = 0,
    extra_notes: Optional[Sequence[str]] = None,
    title: Optional[str] = None,
) -> Dict[str, Any]:
    if not pdf_path.is_file():
        raise FileNotFoundError(pdf_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "line_crops").mkdir(exist_ok=True)
    doc_info = inspect_document(pdf_path)
    (out_dir / "source_inspect.json").write_text(json.dumps(doc_info, ensure_ascii=False, indent=2), encoding="utf-8")

    src_doc = pymupdf.open(str(pdf_path))
    ocr_engine = None
    catalog: Optional[FontCatalog] = None
    region_data: List[Dict[str, Any]] = []

    t_start = time.time()
    with tempfile.TemporaryDirectory(prefix="redraw_assist_") as tmp:
        for region in clips:
            if region.page_index < 0 or region.page_index >= len(src_doc):
                raise ValueError(f"region {region.label!r} page {region.page_index + 1} not in PDF ({len(src_doc)} pages)")
            render_png = Path(tmp) / f"render_{region.slug}.png"
            rw, rh = render_region(src_doc, region, dpi, render_png)
            if ocr_engine is None:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore
                ocr_engine = RapidOCR()
            t0 = time.time()
            raw_res, _ = ocr_engine(str(render_png))
            ocr_seconds = time.time() - t0
            img_rgb = np.asarray(Image.open(render_png).convert("RGB"))
            lines_out: List[Dict[str, Any]] = []
            raw_items = raw_res or []
            # Keep a deterministic top-to-bottom/left-to-right order.
            def sort_key(item: Any) -> Tuple[float, float]:
                box = item[0]
                ys = [p[1] for p in box]
                xs = [p[0] for p in box]
                return (min(ys), min(xs))
            try:
                raw_items = sorted(raw_items, key=sort_key)
            except Exception:
                pass
            need_match = (not skip_font_match) and bool(raw_items)
            if need_match and catalog is None:
                catalog = FontCatalog()
            pending: List[Tuple[Dict[str, Any], np.ndarray]] = []
            for i, item in enumerate(raw_items, 1):
                box, text, score = item[0], str(item[1]), float(item[2])
                if not text.strip():
                    continue
                prep = prepare_line_crop(img_rgb, box)
                if prep is None:
                    continue
                angle = _box_angle(box)
                line_id = f"{region.slug}_{i:03d}"
                crop_file = f"{line_id}.png"
                # Save the colour crop (BGR -> RGB PNG)
                crop_rgb = prep["crop_bgr"][:, :, ::-1]
                Image.fromarray(crop_rgb).save(out_dir / "line_crops" / crop_file)
                small_text = prep["source_height_px"] < 22 or prep["shape"][0] < 20
                line_rec = {
                    "id": line_id,
                    "region": region.label,
                    "text": text,
                    "ocr_score": round(score, 4),
                    "box_px": [[round(float(x), 2), round(float(y), 2)] for x, y in box],
                    "angle_deg": round(angle, 2),
                    "color_rgb": list(prep["color"]),
                    "source_height_px": prep["source_height_px"],
                    "source_width_px": prep["source_width_px"],
                    "crop_file": crop_file,
                    "small_text": bool(small_text),
                    "candidate_note": candidate_note(None),
                    "candidates": [],
                }
                lines_out.append(line_rec)
                pending.append((line_rec, prep["norm"]))

            match_seconds = 0.0
            if catalog is not None and pending:
                t1 = time.time()
                matched = catalog.match_many(
                    [{"text": rec["text"], "norm": norm} for rec, norm in pending],
                    top_n=top_fonts,
                    workers=font_workers,
                )
                match_seconds = time.time() - t1
                for (line_rec, _), candidates in zip(pending, matched):
                    for c in candidates:
                        spec = catalog.specimen_png(c["match_text"], c["font_path"], c["font_index"])
                        if spec:
                            c["specimen_b64"] = b64_png(spec)
                        c.pop("font_path", None)
                    top_score = candidates[0]["score"] if candidates else None
                    line_rec["candidate_note"] = candidate_note(top_score)
                    line_rec["candidates"] = candidates
            region_data.append(
                {
                    "label": region.label,
                    "slug": region.slug,
                    "page": region.page_index + 1,
                    "clip_pt": [round(v, 3) for v in region.rect],
                    "width_mm": round(region.rect.width * 25.4 / 72, 2),
                    "height_mm": round(region.rect.height * 25.4 / 72, 2),
                    "render_px": [rw, rh],
                    "render_dpi": dpi,
                    "ocr_seconds": round(ocr_seconds, 2),
                    "font_match_seconds": round(match_seconds, 2),
                    "lines": lines_out,
                }
            )
            print(
                f"  {region.label}: {rw}x{rh}px, {len(lines_out)} OCR lines, "
                f"ocr {ocr_seconds:.1f}s"
                + (f", font matching {match_seconds:.1f}s" if not skip_font_match else ", font matching skipped"),
                flush=True,
            )

        draft_info = build_editable_draft(
            pdf_path,
            clips,
            region_data,
            out_dir / "editable_draft.pdf",
            out_dir / "artwork_reference.pdf",
            out_dir / "ocr_text_only_draft.pdf",
            title or pdf_path.stem,
        )
    src_doc.close()

    # Export machine-readable data
    for rdata in region_data:
        for line in rdata["lines"]:
            for c in line["candidates"]:
                c.pop("specimen_b64", None)
    ocr_json = {
        "source": str(pdf_path),
        "dpi": dpi,
        "regions": [
            {
                "label": r.label,
                "page": r.page_index + 1,
                "clip_pt": [round(v, 3) for v in r.rect],
                "ocr_seconds": rd["ocr_seconds"],
                "lines": rd["lines"],
            }
            for r, rd in zip(clips, region_data)
        ],
    }
    (out_dir / "ocr_lines.json").write_text(json.dumps(ocr_json, ensure_ascii=False, indent=2), encoding="utf-8")
    font_json = {
        "warning": "UNVERIFIED CANDIDATES — shape-similarity heuristic against locally installed fonts; human artist must confirm.",
        "source": str(pdf_path),
        "regions": [
            {
                "label": r.label,
                "lines": [
                    {
                        "id": l["id"],
                        "text": l["text"],
                        "ocr_score": l["ocr_score"],
                        "candidate_note": l["candidate_note"],
                        "candidates": l["candidates"],
                    }
                    for l in rd["lines"]
                ],
            }
            for r, rd in zip(clips, region_data)
        ],
    }
    (out_dir / "font_candidates.json").write_text(json.dumps(font_json, ensure_ascii=False, indent=2), encoding="utf-8")

    guide_note = (
        "Editable PDF guide font: Vera (embedded by the tool only for editability). "
        "OCR text layer and artwork are separate optional-content layers; toggle them in the Layers panel."
    )
    write_font_html(out_dir / "font_candidates.html", doc_info, clips, region_data, guide_note)
    notes = list(extra_notes or [])
    write_pack_readme(out_dir / "README.md", doc_info, clips, region_data, notes)

    report = {
        "generated_by": "scripts/redraw_assist.py",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_seconds": round(time.time() - t_start, 1),
        "font_match_workers_requested": font_workers,
        "source_inspection": doc_info,
        "regions": region_data,
        "editable_draft": draft_info,
        "warnings": [
            "Font candidates are unverified shape-similarity heuristics, not confirmed font identities.",
            "OCR text may contain missing spaces or wrong characters; verify every line against the original.",
            "Proof furniture outside the supplied clips is excluded; verify the clip includes the complete artwork and required bleed.",
            "Human artist must check every line, colour, barcode, dimension and font before customer proof or engraving.",
        ],
    }
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  saved pack -> {out_dir}", flush=True)
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def cmd_inspect(args: argparse.Namespace) -> int:
    path = Path(args.pdf)
    info = inspect_document(path)
    text = json.dumps(info, ensure_ascii=False, indent=2)
    if args.json:
        Path(args.json).write_text(text, encoding="utf-8")
    print(f"Source: {path}")
    print(f"Classification: {info['classification']}")
    for r in info["classification_reasons"]:
        print(f"  - {r}")
    for p in info["pages"]:
        print(
            f"  page {p['page']}: {p['width_mm']} x {p['height_mm']} mm | "
            f"fonts={p['font_count']} text_chars={p['text_chars']} "
            f"images={p['image_count']} drawings={p['drawings']} | {p['classification']}"
        )
    print("Separations: " + (", ".join(info["separation_names"]) if info["separation_names"] else "(none detected)"))
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    if not args.clip:
        print("ERROR: pack needs at least one --clip page:x0,y0,x1,y1[:label] "
              "(PyMuPDF page coordinates in pt, 1-based page number).", file=sys.stderr)
        return 2
    clips = [parse_clip(spec, i) for i, spec in enumerate(args.clip)]
    # Attach warnings about a full-page clip
    notes: List[str] = []
    try:
        doc = pymupdf.open(args.pdf)
        for region in clips:
            pr = doc[region.page_index].rect
            if abs(region.rect.width - pr.width) < 0.5 and abs(region.rect.height - pr.height) < 0.5:
                notes.append(
                    f"Region '{region.label}' clip covers the full page; proof marks/furniture may still be included."
                )
        doc.close()
    except Exception:
        pass
    out_dir = Path(args.out)
    report = pack_document(
        Path(args.pdf),
        out_dir,
        clips,
        dpi=args.dpi,
        top_fonts=args.top_fonts,
        skip_font_match=args.no_font_match,
        font_workers=args.font_workers,
        extra_notes=notes,
        title=args.title,
    )
    # Console summary of top candidate families
    fams: Counter[str] = Counter()
    best: Dict[str, float] = {}
    for r in report["regions"]:
        for line in r["lines"]:
            if line["candidates"]:
                c = line["candidates"][0]
                fams[c["name"]] += 1
                best[c["name"]] = max(best.get(c["name"], 0), c["score"])
    if fams:
        print("Top-1 candidate fonts across lines (unverified):")
        for name, count in fams.most_common(10):
            print(f"  {count:2d} lines  best {best[name]:.3f}  {name}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    pi = sub.add_parser("inspect", help="inspect a PDF without writing anything except optional JSON")
    pi.add_argument("pdf")
    pi.add_argument("--json", help="write inspection JSON to this path")
    pi.set_defaults(func=cmd_inspect)
    pp = sub.add_parser("pack", help="build a redraw-assist pack for one PDF")
    pp.add_argument("pdf")
    pp.add_argument("--out", required=True, help="output folder for the pack")
    pp.add_argument(
        "--clip",
        action="append",
        default=[],
        help="artwork region: page:x0,y0,x1,y1[:label] (1-based page, PyMuPDF page pts top-left origin). Repeat for multiple sides.",
    )
    pp.add_argument("--dpi", type=int, default=300, help="render DPI for OCR and line crops (default 300)")
    pp.add_argument("--top-fonts", type=int, default=6, help="candidate fonts shown per OCR line (default 6)")
    pp.add_argument("--no-font-match", action="store_true", help="skip local font matching")
    pp.add_argument(
        "--font-workers",
        type=int,
        default=0,
        help="parallel processes for font matching (0 = auto up to 8, 1 = single process)",
    )
    pp.add_argument("--title", help="title used inside the generated PDF metadata")
    pp.set_defaults(func=cmd_pack)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
