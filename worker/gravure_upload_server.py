#!/usr/bin/env python3
"""Gravure direct-to-NAS upload service (Tailscale + `tailscale serve`).

Replaces the old slow path (browser -> ERP upload_file -> worker downloads the
copy -> NAS -> worker deletes the ERP copy). The browser now streams the file
straight to this service on the NAS, inside the tailnet:

    Panel (logged-in ERP user)
      1. inserts a Gravure File row with state='Pending' and a one-time ticket
         in `note`   ->   "gravure-upload-v1|<32-hex nonce>|<unix expiry>"
         (only a logged-in ERP user with permission on Gravure Job/Gravure File
          can create this ticket)
      2. POST https://<nas>.<tailnet>.ts.net/upload
            headers: X-Gravure-Job, X-Gravure-Row, X-Gravure-Token
            body:    raw file bytes (no multipart)

    This service
      * validates the ticket against ERP (row exists, state Pending, nonce
        matches, not expired, role/subfolder valid, job_folder under KGAUTOMATION)
      * streams the body to  <job_folder>/<subfolder>/.<name>.part-xxxx
        (SHA-256 computed while streaming; size capped)
      * atomic os.replace to the real name; same name = replaced in place,
        identical content already in the folder = not rewritten
      * updates the Gravure File row to Received (full_path, size, sha256,
        version, uploaded_by = the ERP user who created the ticket) and marks
        older rows for the same path Superseded
      * appends a stage row and advances Folders Created -> Files Received on
        the first uploaded file

Hard rules (same as the worker):
  * writes only under a root whose leaf is KGAUTOMATION (Gravure Settings
    nas_root + allowed_root_name, or OUTPUT_ROOT for local testing)
  * writes only into the four fixed role subfolders
  * never deletes/tidies anything on the NAS; only its own .part- temp file
  * never keeps a half-written file under the real name

Environment:
    ERPNEXT_URL, ERPNEXT_API_KEY, ERPNEXT_API_SECRET  (from /app/worker.env)
    UPLOAD_BIND              default 127.0.0.1 (tailscale serve proxies to it)
    UPLOAD_PORT              default 8787
    MAX_UPLOAD_MB            default 150
    UPLOAD_ALLOWED_ORIGINS   comma separated, default https://krunal.kreativgravures.com
    OUTPUT_ROOT              optional override (local testing only)

Usage:
    python gravure_upload_server.py           # serve
    python gravure_upload_server.py --check   # config + ERP + root, no writes
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from folder_rule import RuleError, assert_inside, safe_root  # noqa: E402
from gravure_worker import (  # noqa: E402
    NOTE_MAX,
    ROLE_SUBFOLDER,
    SUPERSEDED_STATE,
    TEMP_MARKER,
    Erp,
    ErpError,
    _now,
    _norm_path,
    load_config_file,
    log,
    safe_filename,
    sha256_file,
)

UPLOAD_SERVER_VERSION = "1.0"
USER_AGENT = "GravureUpload/1.0 (+https://kreativgravures.com)"

TOKEN_PREFIX = "gravure-upload-v1"
TOKEN_NOTE_RE = re.compile(r"^gravure-upload-v1\|([0-9a-f]{32})\|(\d{10})$")
MAX_TICKET_AGE_SECONDS = 1800          # ticket must be used within 30 minutes
DEFAULT_MAX_UPLOAD_BYTES = 150 * 1024 * 1024
CHUNK = 256 * 1024
DEFAULT_ALLOWED_ORIGIN = "https://krunal.kreativgravures.com"


class UploadError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def stage_row(stage: str, state: str, text: str, started: str,
              finished: str | None = None):
    """Stage audit row written by the upload service."""
    return {
        "doctype": "Gravure Stage",
        "stage": stage,
        "mode": "AUTO",
        "owner_role": "Gravure Worker",
        "tool": "gravure_upload_server",
        "tool_version": UPLOAD_SERVER_VERSION,
        "state": state,
        "started": started,
        "finished": finished or _now(),
        "log": text[:2000],
    }


def find_identical_existing(dest_dir: Path, digest: str,
                            exclude: Path | None = None) -> Path | None:
    """File in dest_dir (other than our .part- temp / exclude) with this sha."""
    for p in sorted(dest_dir.iterdir()):
        if not p.is_file():
            continue
        if p == exclude or TEMP_MARKER in p.name:
            continue
        try:
            if sha256_file(p) == digest:
                return p
        except OSError:
            continue
    return None


def erp_full_path(job_folder: str, target: Path) -> str:
    """Path stored in ERP for an uploaded file.

    ERP always stores POSIX NAS paths (``/share/KGAUTOMATION/...``). A
    POSIX-rooted job folder on Windows comes back from ``Path`` with
    backslashes, so convert it back before writing the row.
    """
    out = str(target)
    if str(job_folder or "").strip().startswith("/"):
        return out.replace("\\", "/")
    return out


class UploadService:
    """Ticket validation + streaming write + ERP audit. HTTP-agnostic (testable)."""

    def __init__(self, erp: Erp, env_root: Path | None = None,
                 max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
                 allowed_origins: list[str] | None = None):
        self.erp = erp
        self.env_root = env_root
        self.max_upload_bytes = max_upload_bytes
        self.allowed_origins = allowed_origins or [DEFAULT_ALLOWED_ORIGIN]
        self._lock = threading.Lock()
        self._inflight: set[str] = set()

    # -- settings / root -------------------------------------------------------

    def resolve_root(self) -> Path:
        if self.env_root is not None:
            return self.env_root
        try:
            settings = self.erp.get_settings() or {}
        except ErpError as exc:
            raise UploadError(502, f"cannot read Gravure Settings: {exc.message}") from exc
        raw = str(settings.get("nas_root") or "").strip()
        allowed = str(settings.get("allowed_root_name") or "").strip() or None
        if not raw:
            raise UploadError(503, "Gravure Settings has no NAS root")
        try:
            return safe_root(raw, allowed)
        except RuleError as exc:
            raise UploadError(503, str(exc)) from exc

    # -- ticket ---------------------------------------------------------------

    def validate_ticket(self, job_name: str, row_name: str, token: str) -> dict:
        """Validate headers + the Pending Gravure File ticket row in ERP."""
        job_name = str(job_name or "").strip()
        row_name = str(row_name or "").strip()
        token = str(token or "").strip().lower()
        if not job_name or not row_name or not token:
            raise UploadError(400, "missing X-Gravure-Job / X-Gravure-Row / X-Gravure-Token")
        if not re.fullmatch(r"[0-9a-f]{32}", token):
            raise UploadError(403, "upload ticket token is malformed")

        try:
            job_doc = self.erp.get_doc("Gravure Job", job_name)
        except ErpError as exc:
            if exc.status == 404:
                raise UploadError(404, f"Gravure Job {job_name} not found") from exc
            raise UploadError(502, f"cannot read Gravure Job: {exc.message}") from exc

        files = list(job_doc.get("files") or [])
        row = next((f for f in files if f.get("name") == row_name), None)
        if row is None:
            raise UploadError(404, f"upload ticket row {row_name} not found on {job_name}")

        if str(row.get("state") or "").strip() != "Pending":
            raise UploadError(409, "upload ticket is not Pending "
                                   f"(state={row.get('state')!r}) - it was already used, "
                                   "expired or failed")
        if str(row.get("erp_file") or "").strip():
            raise UploadError(409, "row still references an ERP File; this is not a direct-upload ticket")

        m = TOKEN_NOTE_RE.match(str(row.get("note") or "").strip())
        if not m:
            raise UploadError(403, "upload ticket note is missing or malformed")
        note_nonce, note_exp_s = m.group(1), m.group(2)
        if note_nonce != token:
            raise UploadError(403, "upload ticket token does not match")
        now = int(time.time())
        expiry = int(note_exp_s)
        if now > expiry:
            raise UploadError(410, "upload ticket expired - retry from the ERP panel")
        if expiry > now + MAX_TICKET_AGE_SECONDS + 120:
            raise UploadError(403, "upload ticket expiry is too far in the future")

        role = str(row.get("role") or "").strip()
        if role not in ROLE_SUBFOLDER:
            raise UploadError(400, f"role {role!r} has no folder on the NAS")
        expected_sub = ROLE_SUBFOLDER[role]
        subfolder = str(row.get("subfolder") or "").strip()
        if subfolder and subfolder != expected_sub:
            raise UploadError(400, f"subfolder {subfolder!r} does not match role {role!r}")

        raw_name = str(row.get("filename") or "").strip()
        if not raw_name:
            raise UploadError(400, "upload ticket has no filename")
        try:
            filename = safe_filename(raw_name)
        except RuleError as exc:
            raise UploadError(400, str(exc)) from exc

        job_folder = str(job_doc.get("job_folder") or "").strip()
        if not job_folder:
            raise UploadError(409, "job_folder is empty - folders have not been created yet")
        job_dir = Path(job_folder)
        root = self.resolve_root()
        try:
            job_dir = assert_inside(job_dir, root)
            dest_dir = assert_inside(job_dir / expected_sub, root)
        except RuleError as exc:
            raise UploadError(403, str(exc)) from exc
        if not job_dir.is_dir():
            raise UploadError(409, f"job folder does not exist on the NAS: {job_dir}")

        uploaded_by = str(row.get("owner") or row.get("uploaded_by") or "").strip()
        if not uploaded_by:
            raise UploadError(500, "upload ticket has no owner in ERP")

        return {
            "job_name": job_name,
            "row_name": row_name,
            "role": role,
            "subfolder": expected_sub,
            "filename": filename,
            "dest_dir": dest_dir,
            "job_dir": job_dir,
            "job_folder": job_folder,
            "root": root,
            "uploaded_by": uploaded_by,
            "row": row,
        }

    # -- streaming write ------------------------------------------------------

    def _stream_to_disk(self, info: dict, content_length: int, reader) -> dict:
        dest_dir: Path = info["dest_dir"]
        name: str = info["filename"]
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise UploadError(507, f"cannot create folder {dest_dir}: {exc}") from exc

        target = dest_dir / name
        previous = None
        if target.exists():
            try:
                st = target.stat()
                previous = {
                    "sha256": sha256_file(target),
                    "size": st.st_size,
                    "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                }
            except OSError as exc:
                raise UploadError(500, f"cannot read existing file {target}: {exc}") from exc

        tmp = dest_dir / f".{name}{TEMP_MARKER}{uuid.uuid4().hex[:8]}"
        digest = hashlib.sha256()
        received = 0
        started = time.time()
        try:
            try:
                fh = open(tmp, "xb")
            except OSError as exc:
                raise UploadError(507, f"cannot create temp file in {dest_dir}: {exc}") from exc
            try:
                remaining = content_length
                while remaining > 0:
                    chunk = reader.read(min(CHUNK, remaining))
                    if not chunk:
                        raise UploadError(
                            400, f"upload interrupted after {received} of "
                                 f"{content_length} bytes")
                    fh.write(chunk)
                    digest.update(chunk)
                    received += len(chunk)
                    remaining -= len(chunk)
                fh.flush()
                os.fsync(fh.fileno())
            except OSError as exc:
                raise UploadError(507, f"write failed on NAS: {exc}") from exc
            finally:
                fh.close()

            got = digest.hexdigest()
            identical: Path | None = find_identical_existing(dest_dir, got, exclude=tmp)
            if identical is not None:
                # Same bytes already in this folder (under this or another name):
                # never rewrite. Remove only our temp file.
                try:
                    tmp.unlink()
                except OSError:
                    pass
                final_target = identical
                prev_for_note = None
                log(f"  SKIP  {info['job_name']}/{name}: identical content already exists "
                    f"as {identical.name} ({received} bytes, {time.time()-started:.2f}s)")
            else:
                try:
                    os.replace(tmp, target)
                except OSError as exc:
                    raise UploadError(507, f"cannot move temp file into place: {exc}") from exc
                if sha256_file(target) != got:
                    raise UploadError(500, f"hash mismatch after writing {target} - "
                                           "file is NOT verified, needs a human check")
                final_target = target
                prev_for_note = previous
                log(f"  OK    {info['job_name']}/{final_target.name}: {received} bytes "
                    f"sha {got[:12]} in {time.time()-started:.2f}s"
                    + (f"  [replaced {previous['sha256'][:12]}]" if previous else ""))
            return {
                "target": final_target,
                "sha256": got,
                "size": received,
                "previous": prev_for_note,
                "identical": identical is not None,
                "was_replaced": previous is not None and identical is None,
            }
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            raise

    # -- ERP audit ------------------------------------------------------------

    def _add_stage(self, job_name: str, stage: str, state: str, text: str,
                   started: str) -> None:
        try:
            doc = self.erp.get_doc("Gravure Job", job_name)
            stages = list(doc.get("stages") or [])
            stages.append(stage_row(stage, state, text, started))
            self.erp.update("Gravure Job", job_name, {"stages": stages})
        except (ErpError, KeyError, TypeError) as exc:
            log(f"  WARN  could not record stage '{stage}' on {job_name}: {exc}")

    def _ensure_files_received(self, job_name: str, trigger: str) -> tuple[bool, str]:
        try:
            doc = self.erp.get_doc("Gravure Job", job_name)
        except ErpError as exc:
            return False, f"could not read workflow state: {exc.message}"
        if doc.get("workflow_state") != "Folders Created":
            return False, ""
        self._add_stage(job_name, "Files received", "DONE", trigger, _now())
        try:
            self.erp.apply_action("Gravure Job", job_name, "Receive Artwork")
            log(f"  OK    {job_name}: workflow -> Files Received ({trigger})")
            return True, ""
        except ErpError as exc:
            log(f"  NOTE  {job_name}: file received but workflow not advanced ({exc.message})")
            return False, exc.message

    def _finalize_received(self, info: dict, written: dict) -> dict:
        job_name = info["job_name"]
        row_name = info["row_name"]
        target: Path = written["target"]
        full_path = erp_full_path(info.get("job_folder", ""), target)
        got: str = written["sha256"]
        size: int = written["size"]
        previous = written["previous"]
        identical = written["identical"]
        try:
            job_doc = self.erp.get_doc("Gravure Job", job_name)
            files = list(job_doc.get("files") or [])
            current = next((f for f in files if f.get("name") == row_name), None)
            if current is None:
                raise UploadError(409, f"ticket row {row_name} disappeared from {job_name}")

            same_path = [
                f for f in files
                if f.get("name") != row_name
                and str(f.get("full_path") or "").strip()
                and _norm_path(f.get("full_path")) == _norm_path(full_path)
            ]
            active = [f for f in same_path if f.get("state") != SUPERSEDED_STATE]
            versions = []
            for f in same_path:
                try:
                    versions.append(int(f.get("version") or 1))
                except (TypeError, ValueError):
                    versions.append(1)
            if not identical:
                version = (max(versions) + 1) if versions else 1
            else:
                version = max(versions) if versions else 1

            note = ""
            if previous is not None:
                note = (f"Replaced existing file: sha256 {previous['sha256'][:16]}..., "
                        f"{previous['size']} bytes, modified {previous['modified']}")
            elif identical:
                note = f"Identical content already on NAS as {target.name}; not rewritten."

            uploaded_by = str(current.get("owner") or current.get("uploaded_by")
                              or info["uploaded_by"])
            self.erp.update("Gravure File", row_name, {
                "state": "Received",
                "filename": target.name,
                "subfolder": info["subfolder"],
                "full_path": full_path,
                "size": str(size),
                "sha256": got,
                "version": version,
                "attempts": 1,
                "error": "",
                "note": note[:NOTE_MAX],
                "uploaded_by": uploaded_by,
                "uploaded_on": _now(),
                "erp_file": "",
            })

            if previous is not None:
                for old in active:
                    old_sha = str(old.get("sha256") or "").strip()
                    old_note = ("Superseded by a later upload of the same name; "
                                "replaced in place on the NAS. Was sha256 "
                                + (f"{old_sha[:16]}..." if old_sha else "UNKNOWN"))
                    try:
                        self.erp.update("Gravure File", old.get("name"), {
                            "state": SUPERSEDED_STATE,
                            "note": old_note[:NOTE_MAX],
                        })
                    except ErpError as exc:
                        log(f"  WARN  {old.get('name')}: could not mark Superseded: {exc}")

            text = (f"Uploaded directly to NAS via Tailscale: "
                    f"{info['subfolder']}/{target.name}\nsha256 {got}\n")
            if previous is not None:
                text += (f"Replaced existing file in place: old sha256 {previous['sha256']}, "
                         f"{previous['size']} bytes, modified {previous['modified']} "
                         f"(old bytes are not kept).\n")
            elif identical:
                text += note + "\n"
            self._add_stage(job_name, "Receive artwork", "DONE", text, _now())

            advanced, warn = self._ensure_files_received(
                job_name,
                f"First file received: {info['subfolder']}/{target.name} "
                f"(uploaded directly to NAS)",
            )
            return {
                "row_name": row_name,
                "job_name": job_name,
                "filename": target.name,
                "subfolder": info["subfolder"],
                "full_path": full_path,
                "size": size,
                "sha256": got,
                "version": version,
                "state": "Received",
                "note": note,
                "workflow_advanced": advanced,
                "workflow_warning": warn,
            }
        except UploadError:
            raise
        except ErpError as exc:
            raise UploadError(
                502, f"file saved on NAS as {full_path} but the ERP row update failed: "
                     f"{exc.message} - fix the row or retry with the same file"
            ) from exc

    def _mark_failed(self, row_name: str, message: str) -> None:
        try:
            self.erp.update("Gravure File", row_name, {
                "state": "Failed",
                "attempts": 1,
                "error": message[:500],
            })
        except Exception as exc:  # best effort, never mask the real error
            log(f"  WARN  could not mark {row_name} Failed in ERP: {exc}")

    # -- public entry point ---------------------------------------------------

    def handle_upload(self, job_name: str, row_name: str, token: str,
                      content_length: int, reader) -> dict:
        if content_length is None or content_length < 0:
            raise UploadError(411, "Content-Length is required")
        if content_length == 0:
            raise UploadError(400, "file is empty (0 bytes)")
        if content_length > self.max_upload_bytes:
            raise UploadError(
                413, f"file is too large ({content_length} bytes); limit is "
                     f"{self.max_upload_bytes // (1024 * 1024)} MB")

        with self._lock:
            if row_name in self._inflight:
                raise UploadError(409, "this upload is already in progress")
            self._inflight.add(row_name)
        try:
            info = self.validate_ticket(job_name, row_name, token)
            started = _now()
            try:
                written = self._stream_to_disk(info, content_length, reader)
                result = self._finalize_received(info, written)
            except UploadError as exc:
                self._mark_failed(row_name, exc.message)
                raise
            except (ErpError, OSError, RuleError) as exc:
                err = UploadError(500, f"upload failed: {exc}")
                self._mark_failed(row_name, err.message)
                raise err from exc
            result["uploaded_on"] = started
            return result
        finally:
            with self._lock:
                self._inflight.discard(row_name)


# --------------------------------------------------------------------------- HTTP


class UploadHandler(BaseHTTPRequestHandler):
    server_version = f"GravureUpload/{UPLOAD_SERVER_VERSION}"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log("  http " + (fmt % args))

    # -- helpers --------------------------------------------------------------

    def _allowed_origin(self) -> str:
        origin = (self.headers.get("Origin") or "").strip()
        allowed = self.server.allowed_origins  # type: ignore[attr-defined]
        if "*" in allowed:
            return "*"
        return origin if origin in allowed else ""

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        origin = self._allowed_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)

    def _origin_ok(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True  # curl / health checks / non-browser
        allowed = self.server.allowed_origins  # type: ignore[attr-defined]
        return "*" in allowed or origin in allowed

    # -- methods --------------------------------------------------------------

    def do_OPTIONS(self):
        if not self._origin_ok():
            self._send_json(403, {"ok": False, "error": "origin not allowed"})
            return
        self.send_response(204)
        origin = self._allowed_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, X-Gravure-Job, X-Gravure-Row, X-Gravure-Token")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/health", "/healthz"):
            svc: UploadService = self.server.service  # type: ignore[attr-defined]
            self._send_json(200, {
                "ok": True,
                "service": "gravure-upload",
                "version": UPLOAD_SERVER_VERSION,
                "max_upload_mb": svc.max_upload_bytes // (1024 * 1024),
            })
            return
        self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/upload":
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        if not self._origin_ok():
            self.close_connection = True
            self._send_json(403, {"ok": False, "error": "origin not allowed"})
            return
        job = (self.headers.get("X-Gravure-Job") or "").strip()
        row = (self.headers.get("X-Gravure-Row") or "").strip()
        token = (self.headers.get("X-Gravure-Token") or "").strip()
        raw_len = (self.headers.get("Content-Length") or "").strip()
        if not raw_len.isdigit():
            self.close_connection = True
            self._send_json(411, {"ok": False, "error": "Content-Length is required"})
            return
        content_length = int(raw_len)
        svc: UploadService = self.server.service  # type: ignore[attr-defined]
        if content_length > svc.max_upload_bytes:
            self.close_connection = True
            self._send_json(413, {"ok": False, "error":
                f"file is too large ({content_length} bytes); limit is "
                f"{svc.max_upload_bytes // (1024 * 1024)} MB"})
            return
        try:
            result = svc.handle_upload(job, row, token, content_length, self.rfile)
            self._send_json(200, {"ok": True, "row": result})
        except UploadError as exc:
            if content_length and exc.status in (400, 403, 404, 409, 410, 411, 413, 500, 502, 507):
                # body may or may not have been fully consumed; do not reuse
                self.close_connection = True
            log(f"  FAIL  {job}/{row}: HTTP {exc.status} {exc.message}")
            self._send_json(exc.status, {"ok": False, "error": exc.message})
        except ErpError as exc:
            self.close_connection = True
            log(f"  FAIL  {job}/{row}: ERP {exc.message}")
            self._send_json(502, {"ok": False, "error": f"ERP error: {exc.message}"})
        except Exception as exc:
            self.close_connection = True
            log(f"  ERROR {job}/{row}: {exc!r}")
            self._send_json(500, {"ok": False, "error": f"unexpected error: {exc}"})


def build_server(host: str, port: int, service: UploadService) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), UploadHandler)
    srv.daemon_threads = True
    srv.service = service  # type: ignore[attr-defined]
    srv.allowed_origins = service.allowed_origins  # type: ignore[attr-defined]
    return srv


# --------------------------------------------------------------------------- main


def _env(name: str, required: bool = True, default: str = "") -> str:
    val = (os.getenv(name) or default).strip()
    if required and not val:
        raise SystemExit(f"missing required environment variable: {name}")
    return val


def main() -> int:
    check = "--check" in sys.argv
    load_config_file()

    try:
        base = _env("ERPNEXT_URL")
        key = _env("ERPNEXT_API_KEY")
        secret = _env("ERPNEXT_API_SECRET")
    except SystemExit as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 2

    env_root = None
    raw_root = (os.getenv("OUTPUT_ROOT") or "").strip()
    if raw_root:
        try:
            env_root = safe_root(raw_root)
        except RuleError as exc:
            print(f"CONFIG ERROR: {exc}", file=sys.stderr)
            return 2

    bind = (os.getenv("UPLOAD_BIND") or "127.0.0.1").strip()
    raw_port = (os.getenv("UPLOAD_PORT") or "8787").strip()
    if not raw_port.isdigit():
        print(f"CONFIG ERROR: UPLOAD_PORT must be a number (got {raw_port!r})",
              file=sys.stderr)
        return 2
    port = int(raw_port)
    try:
        max_mb = int((os.getenv("MAX_UPLOAD_MB") or "150").strip())
        if max_mb <= 0:
            raise ValueError
    except ValueError:
        print("CONFIG ERROR: MAX_UPLOAD_MB must be a positive integer", file=sys.stderr)
        return 2
    origins = [o.strip().rstrip("/") for o in
               (os.getenv("UPLOAD_ALLOWED_ORIGINS") or DEFAULT_ALLOWED_ORIGIN).split(",")
               if o.strip()]

    erp = Erp(base, key, secret)
    service = UploadService(erp, env_root=env_root,
                            max_upload_bytes=max_mb * 1024 * 1024,
                            allowed_origins=origins)

    if check:
        print(f"ERPNext      : {base}")
        try:
            user = erp._req("GET", "/api/method/frappe.auth.get_logged_user")
            name = user.get("message") if isinstance(user, dict) else user
            print(f"Authenticated: {name}")
        except ErpError as exc:
            print(f"Auth FAILED  : {exc}", file=sys.stderr)
            return 2
        try:
            root = service.resolve_root()
        except UploadError as exc:
            print(f"Root FAILED  : {exc.message}", file=sys.stderr)
            return 2
        print(f"Output root  : {root}")
        print(f"Exists       : {root.exists()}")
        print(f"Writable     : {os.access(str(root), os.W_OK)}")
        print(f"Bind         : {bind}:{port}")
        print(f"Max upload   : {max_mb} MB")
        print(f"Origins      : {', '.join(origins)}")
        return 0

    srv = build_server(bind, port, service)
    log(f"upload server {UPLOAD_SERVER_VERSION} listening on http://{bind}:{port} "
        f"(max {max_mb} MB, origins={','.join(origins)})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
