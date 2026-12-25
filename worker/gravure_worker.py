#!/usr/bin/env python3
"""Gravure pull-worker.

Runs on the QNAP (Container Station). Creates the job folder tree for Gravure
Jobs that ERPNext is holding at intake, writes the real path back to ERPNext,
records a stage row, and advances the workflow.

Configuration
-------------
Three values are read from the container environment, because the worker cannot
authenticate without them (there is no way to read settings from a system you
cannot log into):

    ERPNEXT_URL, ERPNEXT_API_KEY, ERPNEXT_API_SECRET

Everything else comes from **Gravure Settings** inside ERPNext and is re-read
on every poll, so changing a value there takes effect without restarting the
container:

    nas_root, allowed_root_name, worker_enabled, worker_poll_seconds,
    ae_*, navigator_*, rules_verified

Precedence: an explicitly set ``OUTPUT_ROOT`` / ``POLL_SECONDS`` environment
variable wins over Gravure Settings. That exists so a laptop can run the worker
against a scratch folder without touching production settings. When it is set,
the worker says so in its log.

Why pull, not push: the worker dials OUT to ERPNext over HTTPS. No inbound
port, no Cloudflare tunnel, no VPN, nothing exposed on the LAN.

Hard rules enforced here:
  * writes only under a root whose leaf is the configured allowed name
    (``KGAUTOMATION`` by default) — folder_rule.safe_root()
  * never deletes, never renames, never touches anything outside that root
  * an upload with the same name as an existing file REPLACES it in place
    (atomic temp-file + os.replace); the replaced bytes are not kept, only the
    audit trail (old sha256/size/mtime recorded in the row note + stage log)
  * never invents data: a missing customer name means the job is skipped and
    reported, not defaulted
  * writes the path back only after the directory exists on disk

Usage
    python gravure_worker.py            # poll forever
    python gravure_worker.py --once     # one pass, then exit
    python gravure_worker.py --check    # config + ERP reachability, no writes
    python gravure_worker.py --dry-run  # show what it would do, write nothing
    python gravure_worker.py --only KG2627070283   # restrict to one job
    python gravure_worker.py --repair-dirs           # one-shot: add missing
                                                     # subfolders to existing
                                                     # job folders (no deletes)

Exit codes: 0 ok, 2 configuration/connectivity problem.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

from folder_rule import (
    JOB_SUBDIRS,
    RuleError,
    assert_inside,
    build_folder_path,
    ensure_job_dirs,
    safe_root,
)

WORKER_VERSION = "1.7"
USER_AGENT = "GravureWorker/1.7 (+https://kreativgravures.com)"

PENDING_STATES = ("Draft", "Folders Requested")
FOLDER_ACTION = "Create Folders"
SETTINGS_URL = "/api/resource/Gravure%20Settings/Gravure%20Settings"
HEARTBEAT_SECONDS = 60

# The only roles that have a fixed folder on the NAS. Anything not listed is
# refused rather than defaulted - a made-up folder name would be invisible to
# everyone looking in the real one.
#
# 'Artpro JPG' is the role name shown in ERP; its folder keeps the existing NAS
# name 'Artpro Approved' (decided: map the role, do not rename the folder).
ROLE_SUBFOLDER = {
    "Customer": "Customer Files",
    "Kreativ": "Kreativ Files",
    "JPG": "JPG",
    "Artpro JPG": "Artpro Approved",
}

# Read-only NAS discovery. Files dropped straight onto the NAS are mirrored into
# the Files table as state='Manual'. Every fixed folder is scanned; the folder
# name maps to the role stored on the row.
DISCOVERY_FOLDER_ROLE = {
    "Customer Files": "Customer",
    "Kreativ Files": "Kreativ",
    "JPG": "JPG",
    "Artpro Approved": "Artpro JPG",
}
MANUAL_STATE = "Manual"
SUPERSEDED_STATE = "Superseded"
MISSING_STATE = "Missing"
# States whose full_path is still expected to point at a real file on the NAS.
# A row in one of these states is marked Missing only after it is absent on two
# consecutive scans (the first scan records an error marker).
ACTIVE_FILE_STATES = ("Received", "Converted", "Generated", "Manual")
MISSING_FIRST_PREFIX = "Not found on NAS (first seen "
NOTE_MAX = 300
# temp files written by write_over_file(); never reported as Manual rows
TEMP_MARKER = ".part-"
# A file still being copied onto the share has a current mtime. Skipping very
# recent files stops the scanner hashing a half-written file: a 40 MB copy over
# SMB easily outlasts one scan interval, and the hash recorded mid-copy then
# fails every later Forge pass with a SHA-256 mismatch. Once the copy finishes
# the source mtime is restored, so the next scan picks the file up complete.
DISCOVERY_MIN_AGE_SECONDS = 30
DEFAULT_SCAN_INTERVAL = 60
MANUAL_NOTE = ("Found on NAS (not uploaded through ERP). Time shown is the "
               "file's modified time; uploader unknown.")

_running = True


# --------------------------------------------------------------------------- ERP


class ErpError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.message = message


class Erp:
    def __init__(self, base: str, key: str, secret: str):
        self.base = base.rstrip("/")
        self.key = key
        self.secret = secret

    def _req(self, method: str, path: str, payload=None, timeout: int = 45):
        url = self.base + path
        data = None
        headers = {
            "Authorization": f"token {self.key}:{self.secret}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", "replace")
                if not body.strip():
                    return {}
                parsed = json.loads(body)
                # Frappe wraps resource responses in {"data": ...} and whitelisted
                # methods in {"message": ...}. Unwrap once, centrally.
                if isinstance(parsed, dict) and "data" in parsed:
                    return parsed["data"]
                if isinstance(parsed, dict) and "message" in parsed:
                    return parsed["message"]
                return parsed
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            msg = body[:400]
            try:
                parsed = json.loads(body)
                parts = []
                if parsed.get("exception"):
                    parts.append(str(parsed["exception"]).splitlines()[-1])
                if parsed.get("_server_messages"):
                    for m in json.loads(parsed["_server_messages"]):
                        try:
                            parts.append(json.loads(m).get("message", ""))
                        except Exception:
                            parts.append(str(m))
                if parts:
                    msg = " | ".join(p for p in parts if p)
            except Exception:
                pass
            raise ErpError(exc.code, msg) from exc
        except urllib.error.URLError as exc:
            raise ErpError(0, f"cannot reach {self.base}: {exc.reason}") from exc

    def get_list(self, doctype: str, fields: list, filters: list, limit: int = 0,
                 order_by: str | None = None):
        params = {
            "doctype": doctype,
            "fields": json.dumps(fields),
            "filters": json.dumps(filters),
            "limit_page_length": limit,
        }
        if order_by:
            params["order_by"] = order_by
        q = urllib.parse.urlencode(params)
        payload = self._req("GET", f"/api/method/frappe.client.get_list?{q}")
        if isinstance(payload, list):
            return payload
        rows = payload.get("message") if isinstance(payload, dict) else None
        return rows or []

    def get_doc(self, doctype: str, name: str):
        return self._req("GET", f"/api/resource/{urllib.parse.quote(doctype)}/"
                                f"{urllib.parse.quote(name, safe='')}")

    def update(self, doctype: str, name: str, values: dict):
        return self._req("PUT", f"/api/resource/{urllib.parse.quote(doctype)}/"
                                f"{urllib.parse.quote(name, safe='')}", values)

    def apply_action(self, doctype: str, name: str, action: str):
        return self._req("POST", "/api/method/frappe.model.workflow.apply_workflow", {
            "doc": json.dumps({"doctype": doctype, "name": name}),
            "action": action,
        })

    def get_settings(self) -> dict:
        try:
            return self._req("GET", SETTINGS_URL) or {}
        except ErpError as exc:
            if exc.status in (403, 404):
                return {}
            raise


# ------------------------------------------------------------------------- logging


def log(msg: str) -> None:
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_config_file() -> str:
    """Load KEY=VALUE pairs from a file, without overriding real env vars.

    Lets the three bootstrap values live in one editable file on the NAS
    (``/app/worker.env``) instead of the container's environment block, so they
    can be changed in File Station without recreating the container.
    """
    candidates = []
    override = (os.getenv("WORKER_ENV_FILE") or "").strip()
    if override:
        candidates.append(override)
    candidates += ["/app/worker.env", "worker.env"]
    for cand in candidates:
        path = Path(cand)
        if not path.is_file():
            continue
        loaded = 0
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
                loaded += 1
        log(f"config file loaded: {path} ({loaded} values; real env vars win)")
        return str(path)
    return ""


def safe_filename(raw: str) -> str:
    """Reduce an uploaded name to one safe path segment. Never invents a name.

    A filename that sanitises down to nothing is an error, not a guess.
    """
    name = str(raw or "").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ch not in '/\\:*?"<>|' and ord(ch) >= 32)
    name = " ".join(name.split()).strip(" .")
    if not name or name in (".", ".."):
        raise RuleError(f"filename {raw!r} is empty or not usable as a file name")
    stem, ext = os.path.splitext(name)
    if len(name) > 120:
        ext = ext[:20]
        name = stem[: 120 - len(ext)] + ext
    return name


def write_over_file(dest_dir: Path, name: str, data: bytes, expected: str) -> dict:
    """Atomically write (or replace in place) dest_dir/name, verified by SHA-256.

    Same name = the existing file is REPLACED. The old bytes are not kept; the
    caller records what was replaced (old sha256, size, modified time) in the
    audit trail before this returns. The write goes to a temp file in the same
    folder and is moved into place with os.replace(), so a crash or a full disk
    never leaves a half-written artwork file under the real name.

    Returns {"target", "sha256", "previous"} where previous is None or a dict
    describing the file that was replaced.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / name
    previous = None
    if target.exists():
        st = target.stat()
        previous = {
            "sha256": sha256_file(target),
            "size": st.st_size,
            "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        }
    tmp = dest_dir / f".{name}{TEMP_MARKER}{uuid.uuid4().hex[:8]}"
    try:
        with open(tmp, "xb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    got = sha256_file(target)
    if got != expected:
        raise RuleError(
            f"hash mismatch after writing {target} (got {got[:16]}, "
            f"expected {expected[:16]}). The file is on the NAS but is "
            f"NOT verified - a human must check it."
        )
    return {"target": target, "sha256": got, "previous": previous}


def find_existing_by_sha256(dest_dir: Path, sha256: str) -> Path | None:
    """Find a file in dest_dir with matching SHA-256. Returns Path or None."""
    for p in dest_dir.iterdir():
        if not p.is_file():
            continue
        try:
            digest = hashlib.sha256()
            with open(p, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() == sha256:
                return p
        except (OSError, IOError):
            continue
    return None


def _norm_path(path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan_folder_for_manual_files(folder: Path, existing_files: list, root: Path) -> list:
    """READ-ONLY. Return Manual row dicts for files on the NAS that are not yet
    in the Files table.

    This never writes, renames or deletes anything on disk. The only file read
    is the SHA-256 hash, and only for files that are not already known.
    """
    folder = assert_inside(Path(folder), root)
    known_paths = set()
    known_sha = set()
    pending_names = set()
    for row in existing_files or []:
        fp = str(row.get("full_path") or "").strip()
        if fp:
            known_paths.add(_norm_path(fp))
        sha = str(row.get("sha256") or "").strip().lower()
        if sha:
            known_sha.add(sha)
        if row.get("state") in ("Pending", "Failed"):
            nm = str(row.get("filename") or "").strip()
            if nm:
                pending_names.add(nm)

    rows = []
    for sub_name, role in DISCOVERY_FOLDER_ROLE.items():
        sub = folder / sub_name
        try:
            if not sub.is_dir():
                continue
        except OSError:
            continue
        sub = assert_inside(sub, root)
        try:
            entries = sorted(sub.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            log(f"  WARN  cannot list {sub}: {exc}")
            continue
        for entry in entries:
            try:
                if not entry.is_file():
                    continue
            except OSError:
                continue
            if TEMP_MARKER in entry.name:
                # leftover temp file from an interrupted write - never a real file
                continue
            if _norm_path(entry) in known_paths:
                continue
            if entry.name in pending_names:
                # an upload for this name is still in flight; do not double count
                continue
            try:
                st = entry.stat()
                if time.time() - st.st_mtime < DISCOVERY_MIN_AGE_SECONDS:
                    # still being written - come back on a later scan
                    continue
                sha = sha256_file(entry)
            except OSError as exc:
                log(f"  WARN  cannot read {entry}: {exc}")
                continue
            if sha.lower() in known_sha:
                continue
            rows.append({
                "filename": entry.name,
                "role": role,
                "state": MANUAL_STATE,
                "size": str(st.st_size),
                "sha256": sha,
                "full_path": str(entry),
                "version": 1,
                "subfolder": sub_name,
                "uploaded_by": "UNKNOWN",
                "uploaded_on": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "erp_file": "",
                "attempts": 0,
                "error": "",
                "note": MANUAL_NOTE,
            })
            known_paths.add(_norm_path(entry))
            known_sha.add(sha.lower())
    return rows


def refresh_manual_fingerprints(folder: Path, existing_files: list, root: Path) -> list:
    """Re-read Manual rows whose NAS file changed since the row was written.

    Discovery used to only ADD rows, so a file hashed mid-copy kept that partial
    fingerprint forever and every Forge pass failed with a SHA-256 mismatch.
    This refreshes sha256 / size / uploaded_on on the rows that need it.

    Cheap: it stats first and only hashes when size or mtime differs. A row
    whose size AND mtime both still match is trusted without re-reading the
    file, so a same-size, same-mtime content change is NOT detected - that is
    the deliberate trade-off for not re-hashing every file on every scan. The
    failure this fixes (a file hashed mid-copy) always changes the mtime, so it
    is always caught.

    Only state='Manual' rows are eligible - an ERP upload (Received) is verified
    at upload time and is never rewritten by a scan. A file that has disappeared
    leaves its row alone; a scan never deletes a row.
    """
    folder = assert_inside(Path(folder), root)
    updates = []
    for row in existing_files or []:
        if str(row.get("state") or "") != MANUAL_STATE:
            continue
        raw_path = str(row.get("full_path") or "").strip()
        if not raw_path:
            continue
        try:
            path = assert_inside(Path(raw_path), root)
            st = path.stat()
        except (RuleError, OSError):
            continue
        mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        recorded_sha = str(row.get("sha256") or "").strip().lower()
        if (recorded_sha
                and str(row.get("size") or "") == str(st.st_size)
                and str(row.get("uploaded_on") or "") == mtime):
            continue  # size + mtime unchanged: no need to read the file
        try:
            sha = sha256_file(path)
        except OSError:
            continue
        if (sha.lower() == recorded_sha
                and str(row.get("size") or "") == str(st.st_size)
                and str(row.get("uploaded_on") or "") == mtime):
            continue
        updates.append({
            "name": row.get("name"),
            "filename": row.get("filename"),
            "sha256": sha,
            "size": str(st.st_size),
            "uploaded_on": mtime,
        })
    return updates


def _merge_refreshed(files: list, refreshed: list) -> list:
    """Apply fingerprint refreshes onto the existing Files rows (new list)."""
    by_name = {r.get("name"): r for r in refreshed}
    out = []
    for row in files:
        patch = by_name.get(row.get("name"))
        if not patch:
            out.append(row)
            continue
        merged = dict(row)
        for key in ("sha256", "size", "uploaded_on"):
            merged[key] = patch[key]
        out.append(merged)
    return out


def _merge_row_states(files: list, updates: list) -> list:
    """Apply state/error updates from scan_missing_files (new list)."""
    by_name = {u.get("name"): u for u in updates if u.get("name")}
    if not by_name:
        return files
    out = []
    for row in files:
        patch = by_name.get(row.get("name"))
        if not patch:
            out.append(row)
            continue
        merged = dict(row)
        for key in ("state", "error"):
            merged[key] = patch.get(key, "")
        out.append(merged)
    return out


def _path_is_inside_job(path: Path, folder: Path) -> bool:
    """True only when path is a descendant of the job folder (case-safe)."""
    try:
        a = os.path.normcase(os.path.abspath(str(path)))
        b = os.path.normcase(os.path.abspath(str(folder)))
        return a != b and os.path.commonpath([a, b]) == b
    except (OSError, ValueError):
        return False


def _missing_first_seen(error: str) -> str:
    """Extract the timestamp from a first-scan marker."""
    if not error.startswith(MISSING_FIRST_PREFIX):
        return ""
    end = error.find(")", len(MISSING_FIRST_PREFIX))
    if end < 0:
        return ""
    return error[len(MISSING_FIRST_PREFIX):end].strip()


def _missing_previous_state(error: str) -> str:
    """Extract the state to restore from a confirmed Missing row's error."""
    idx = error.rfind("(was ")
    if idx < 0:
        return ""
    end = error.find(", first absent ", idx)
    if end < 0:
        return ""
    return error[idx + 5:end].strip()


def scan_missing_files(folder: Path, existing_files: list, root: Path) -> list:
    """READ-ONLY: find ERP rows whose file is gone from this job folder.

    A row is marked Missing only after the file is absent on two consecutive
    scans: the first scan stores an error marker, the next scan confirms it.
    That avoids false positives while a file is being moved/replaced. If the
    file is back before confirmation, the marker is cleared. A Missing row is
    restored to its previous state if the same path reappears.

    Nothing on the NAS is written, renamed or deleted, and ERP rows are never
    removed - only their state/error change. If the job folder itself cannot be
    read (for example the share is not mounted), nothing is marked Missing.
    """
    folder = assert_inside(Path(folder), root)
    try:
        if not folder.is_dir():
            return []
    except OSError:
        return []

    now = _now()
    updates = []
    for row in existing_files or []:
        name = str(row.get("name") or "").strip()
        state = str(row.get("state") or "").strip()
        raw_path = str(row.get("full_path") or "").strip()
        if not name or not raw_path:
            continue
        if state not in ACTIVE_FILE_STATES and state != MISSING_STATE:
            continue
        try:
            path = assert_inside(Path(raw_path), root)
        except RuleError:
            continue
        if not _path_is_inside_job(path, folder):
            continue
        error = str(row.get("error") or "").strip()
        try:
            present = path.is_file()
        except OSError:
            continue

        common = {
            "name": name,
            "filename": row.get("filename"),
            "subfolder": row.get("subfolder"),
            "full_path": raw_path,
        }

        if state == MISSING_STATE:
            if present:
                prev = _missing_previous_state(error)
                if prev in ACTIVE_FILE_STATES:
                    updates.append(dict(common, state=prev, error="",
                                        action="restored", previous_state=prev))
            continue

        if present:
            if error.startswith(MISSING_FIRST_PREFIX):
                updates.append(dict(common, state=state, error="", action="cleared"))
            continue

        if error.startswith(MISSING_FIRST_PREFIX):
            first_seen = _missing_first_seen(error) or now
            msg = (f"Missing on NAS - file not found at {raw_path} "
                   f"(was {state}, first absent {first_seen})")
            updates.append(dict(common, state=MISSING_STATE, error=msg[:1000],
                                action="marked", previous_state=state,
                                first_seen=first_seen))
        else:
            msg = (f"{MISSING_FIRST_PREFIX}{now}); will mark Missing on next "
                   "scan if still absent")
            updates.append(dict(common, state=state, error=msg,
                                action="first_seen"))
    return updates



def stage_row(stage: str, state: str, text: str, started: str, finished: str | None = None):
    return {
        "doctype": "Gravure Stage",
        "stage": stage,
        "mode": "AUTO",
        "owner_role": "Gravure Worker",
        "tool": "gravure_worker",
        "tool_version": WORKER_VERSION,
        "state": state,
        "started": started,
        "finished": finished or _now(),
        "log": text[:2000],
    }


# --------------------------------------------------------------------------- main


class Worker:
    def __init__(self, erp: Erp, env_root: Path | None, dry_run: bool = False,
                 only: str = ""):
        self.erp = erp
        self.dry_run = dry_run
        self.only = only
        self.settings: dict = {}
        self.last_heartbeat = 0.0
        self.root_error = ""

        self.env_root = env_root
        self.root: Path | None = env_root
        self.root_source = "OUTPUT_ROOT environment variable" if env_root else ""

        env_poll = (os.getenv("POLL_SECONDS") or "").strip()
        self.env_poll = int(env_poll) if env_poll.isdigit() else None
        self.poll_seconds = self.env_poll or 30

        self.scan_enabled = True
        self.scan_interval = DEFAULT_SCAN_INTERVAL
        self.last_scan = 0.0

    # -- settings -------------------------------------------------------------

    def refresh_settings(self) -> None:
        """Re-read Gravure Settings. Safe to call every cycle."""
        try:
            settings = self.erp.get_settings()
        except ErpError as exc:
            log(f"  WARN  could not read Gravure Settings: {exc} — keeping last known values")
            return

        self.settings = settings or {}

        # Root: explicit env override wins, otherwise Grape Settings decides.
        if self.env_root is None:
            raw = str(self.settings.get("nas_root") or "").strip()
            allowed = str(self.settings.get("allowed_root_name") or "").strip() or None
            if raw:
                try:
                    new_root = safe_root(raw, allowed)
                except RuleError as exc:
                    if self.root_error != str(exc):
                        log(f"  ERROR {exc}")
                    self.root_error = str(exc)
                    self.root = None
                else:
                    if str(new_root) != str(self.root):
                        log(f"  root from Gravure Settings: {new_root}")
                    self.root = new_root
                    self.root_error = ""
                    self.root_source = "Gravure Settings"
            else:
                self.root = None
                self.root_error = ("Gravure Settings has no NAS root. Set NAS root, "
                                   "or set OUTPUT_ROOT on the container.")
        else:
            self.root = self.env_root
            self.root_source = "OUTPUT_ROOT environment variable"

        if self.env_poll is None:
            try:
                self.poll_seconds = max(5, int(self.settings.get("worker_poll_seconds") or 30))
            except (TypeError, ValueError):
                self.poll_seconds = 30

        try:
            flag = self.settings.get("scan_nas_enabled")
            self.scan_enabled = True if flag is None else bool(int(flag or 0))
        except (TypeError, ValueError):
            self.scan_enabled = True
        try:
            self.scan_interval = max(15, int(self.settings.get("scan_interval_seconds")
                                              or DEFAULT_SCAN_INTERVAL))
        except (TypeError, ValueError):
            self.scan_interval = DEFAULT_SCAN_INTERVAL

    def enabled(self) -> bool:
        if not self.settings:
            return True
        flag = self.settings.get("worker_enabled")
        return True if flag is None else bool(int(flag or 0))

    def heartbeat(self, error: str = "", force: bool = False) -> None:
        if self.dry_run:
            return
        now = time.time()
        if not force and now - self.last_heartbeat < HEARTBEAT_SECONDS:
            return
        try:
            self.erp.update("Gravure Settings", "Gravure Settings", {
                "worker_last_seen": _now(),
                "worker_host": socket.gethostname()[:140],
                "worker_version": WORKER_VERSION,
                "worker_last_error": error[:2000],
            })
            self.last_heartbeat = now
        except ErpError as exc:
            log(f"  WARN  heartbeat failed: {exc}")

    # -- work -----------------------------------------------------------------

    def pending(self):
        filters = [
            ["Gravure Job", "workflow_state", "in", list(PENDING_STATES)],
            ["Gravure Job", "job_folder", "is", "not set"],
        ]
        if self.only:
            filters.append(["Gravure Job", "name", "=", self.only])
        return self.erp.get_list(
            "Gravure Job",
            ["name", "customer", "sales_order", "workflow_state", "job_folder"],
            filters,
            limit=50,
        ) or []

    def process(self, job: dict) -> str:
        name = job.get("name")
        so = (job.get("sales_order") or "").strip()
        customer = (job.get("customer") or "").strip()
        started = _now()

        if not so:
            log(f"  SKIP  {name}: Sales Order is empty — not guessing a path")
            return "skipped: no sales order"

        # Fetch custom_job_name from the Sales Order (fallback to SO number)
        try:
            so_doc = self.erp.get_doc("Sales Order", so)
            job_name = (so_doc.get("custom_job_name") or "").strip()
        except ErpError as exc:
            log(f"  WARN  {name}: could not fetch Sales Order {so}: {exc}")
            job_name = ""
        if not job_name:
            job_name = so  # fallback to SO number

        try:
            path = build_folder_path(self.root, so, customer, job_name)
        except RuleError as exc:
            log(f"  BLOCK {name}: {exc}")
            self._report_blocked(name, str(exc), started)
            return f"blocked: {exc}"

        if self.dry_run:
            log(f"  WOULD create {path}")
            return "dry-run"

        try:
            created = ensure_job_dirs(path)
        except OSError as exc:
            log(f"  FAIL  {name}: cannot create {path}: {exc}")
            self._report_blocked(name, f"filesystem error: {exc}", started)
            return f"failed: {exc}"

        log(f"  OK    {name}: {path} (+{len(created)} new dirs)")
        for p in created:
            log(f"          created {p}")

        try:
            doc = self.erp.get_doc("Gravure Job", name)
            stages = list(doc.get("stages") or [])
            # Avoid duplicate "Folder creation" stage rows
            has_folder_creation = any(
                s.get("stage") == "Folder creation" and s.get("state") == "DONE"
                for s in stages
            )
            if not has_folder_creation:
                stages.append(stage_row(
                    "Folder creation", "DONE",
                    "Created job folder tree.\n" + "\n".join(created or [str(path)]),
                    started,
                ))
            self.erp.update("Gravure Job", name, {
                "job_folder": str(path),
                "stages": stages,
            })
        except ErpError as exc:
            log(f"  FAIL  {name}: folder exists but ERP write-back failed: {exc}")
            return f"created but not recorded: {exc}"

        try:
            self.erp.apply_action("Gravure Job", name, FOLDER_ACTION)
            log(f"  OK    {name}: workflow -> Folders Created")
            return "created"
        except ErpError as exc:
            log(f"  NOTE  {name}: folder created and recorded, but could not advance "
                f"the workflow ({exc.message}). The 'Create Folders' action is now "
                f"available to a user holding the required role.")
            return "created (workflow not advanced)"

    def _report_blocked(self, name: str, reason: str, started: str) -> None:
        if self.dry_run:
            return
        try:
            doc = self.erp.get_doc("Gravure Job", name)
            stages = list(doc.get("stages") or [])
            stages.append(stage_row("Folder creation", "BLOCKED", reason, started))
            self.erp.update("Gravure Job", name, {"stages": stages})
        except Exception as exc:
            log(f"        (could not record the block in ERP: {exc})")

    def _add_stage(self, job_name: str, stage: str, state: str, text: str,
                   started: str) -> None:
        """Append one audit row. Failure to record is logged, never swallowed."""
        try:
            doc = self.erp.get_doc("Gravure Job", job_name)
            stages = list(doc.get("stages") or [])
            stages.append(stage_row(stage, state, text, started))
            self.erp.update("Gravure Job", job_name, {"stages": stages})
        except Exception as exc:
            log(f"        (could not record '{stage}' on {job_name}: {exc})")

    def _ensure_files_received(self, job_name: str, trigger: str) -> bool:
        """Advance Folders Created -> Files Received once, when the first file
        is actually on the NAS (upload verified, or Manual row written).

        Only fires from 'Folders Created' exactly: a job already further along
        is never pulled back, and a job with no folders yet is never jumped
        over a transition.
        """
        if self.dry_run:
            return False
        try:
            doc = self.erp.get_doc("Gravure Job", job_name)
        except ErpError as exc:
            log(f"  WARN  {job_name}: could not read workflow state: {exc}")
            return False
        state = doc.get("workflow_state")
        if state != "Folders Created":
            if state == "Draft":
                log(f"  NOTE  {job_name}: has no folders yet (state Draft) — "
                    f"not advancing to Files Received")
            return False
        self._add_stage(job_name, "Files received", "DONE", trigger, _now())
        try:
            self.erp.apply_action("Gravure Job", job_name, "Receive Artwork")
            log(f"  OK    {job_name}: workflow -> Files Received ({trigger})")
            return True
        except ErpError as exc:
            log(f"  NOTE  {job_name}: file received but workflow not advanced "
                f"({exc.message})")
            return False

    # -- one-shot repair ------------------------------------------------------

    def repair_job_dirs(self) -> int:
        """Create only the missing fixed subfolders inside existing job folders.

        One-shot (`--repair-dirs`), never part of the poll loop. Creates
        directories only; never writes, renames or deletes a file.
        """
        if self.root is None:
            log(f"  ERROR {self.root_error or 'no output root'}")
            return 0
        jobs = self.erp.get_list(
            "Gravure Job",
            ["name", "job_folder"],
            [["Gravure Job", "job_folder", "is", "set"]],
            limit=0,
        ) or []
        total = 0
        for job in jobs:
            name = job.get("name")
            folder = str(job.get("job_folder") or "").strip()
            if not folder:
                continue
            try:
                job_dir = assert_inside(Path(folder), self.root)
            except RuleError as exc:
                log(f"  SKIP  {name}: {exc}")
                continue
            if not job_dir.is_dir():
                log(f"  SKIP  {name}: {job_dir} does not exist on this host")
                continue
            if self.dry_run:
                missing = [s for s in JOB_SUBDIRS if not (job_dir / s).is_dir()]
                if missing:
                    log(f"  WOULD create in {job_dir}: {', '.join(missing)}")
                continue
            try:
                created = ensure_job_dirs(job_dir)
            except OSError as exc:
                log(f"  FAIL  {name}: cannot create subfolders: {exc}")
                continue
            if created:
                total += len(created)
                log(f"  OK    {name}: created {', '.join(created)}")
            else:
                log(f"  OK    {name}: all subfolders present")
        return total

    # -- NAS discovery (read-only) -------------------------------------------

    def discover_manual_files(self, only: str = "") -> int:
        """Read-only NAS scan: append one Manual row per file found on the NAS
        that is not already in the Files table. Returns the number of rows added.

        Nothing on disk is written, renamed or deleted - the only side effect is
        an update to the job's 'files' child table in ERP.
        """
        if self.root is None:
            return 0
        filters = [["Gravure Job", "job_folder", "is", "set"]]
        target = (only or self.only or "").strip()
        if target:
            filters.append(["Gravure Job", "name", "=", target])
        jobs = self.erp.get_list(
            "Gravure Job",
            ["name", "job_folder", "scan_requested"],
            filters,
            limit=100,
        ) or []

        added = 0
        for job in jobs:
            name = job.get("name")
            folder = str(job.get("job_folder") or "").strip()
            if not folder:
                continue
            try:
                doc = self.erp.get_doc("Gravure Job", name)
            except ErpError:
                continue
            files = list(doc.get("files") or [])
            try:
                new_rows = scan_folder_for_manual_files(Path(folder), files, self.root)
                refreshed = refresh_manual_fingerprints(Path(folder), files, self.root)
            except (RuleError, OSError) as exc:
                log(f"  WARN  discovery {name}: {exc}")
                continue
            try:
                missing_updates = scan_missing_files(Path(folder), files, self.root)
            except (RuleError, OSError) as exc:
                log(f"  WARN  missing check {name}: {exc}")
                missing_updates = []

            try:
                requested = bool(int(job.get("scan_requested") or 0)) or \
                    bool(int(doc.get("scan_requested") or 0))
            except (TypeError, ValueError):
                requested = False

            if self.dry_run:
                for r in new_rows:
                    log(f"  WOULD add Manual row {r['subfolder']}/{r['filename']} to {name}")
                for r in refreshed:
                    log(f"  WOULD refresh fingerprint of {r.get('filename')} on {name}")
                for u in missing_updates:
                    if u["action"] == "marked":
                        log(f"  WOULD mark Missing on NAS: {u['subfolder']}/{u['filename']} on {name}")
                    elif u["action"] == "restored":
                        log(f"  WOULD restore {u['subfolder']}/{u['filename']} to "
                            f"{u['previous_state']} on {name}")
                    elif u["action"] == "first_seen":
                        log(f"  WOULD note missing file (first scan): "
                            f"{u['subfolder']}/{u['filename']} on {name}")
                if requested:
                    log(f"  WOULD clear scan_requested on {name}")
                continue

            if refreshed:
                for r in refreshed:
                    log(f"  HASH  {name}: refreshed fingerprint of {r.get('filename')} "
                        f"(sha {str(r.get('sha256'))[:12]})")

            if new_rows or refreshed or missing_updates or requested:
                payload = {}
                if new_rows or refreshed or missing_updates:
                    # The Forge worker can add a row at the same time. The list
                    # that is written must be the current one, otherwise a row
                    # that was added in the meantime is lost.
                    current_files = files
                    try:
                        current = self.erp.get_doc("Gravure Job", name) or {}
                        fresh = [dict(f) for f in (current.get("files") or [])]
                        if fresh:
                            current_files = fresh
                    except ErpError:
                        pass
                    merged = _merge_refreshed(current_files, refreshed)
                    merged = _merge_row_states(merged, missing_updates)
                    known = {_norm_path(r.get("full_path") or "") for r in merged}
                    merged += [r for r in new_rows
                               if _norm_path(r.get("full_path") or "") not in known]
                    payload["files"] = merged
                if requested:
                    payload["scan_requested"] = 0
                try:
                    self.erp.update("Gravure Job", name, payload)
                except ErpError as exc:
                    log(f"  WARN  discovery {name}: could not write rows: {exc}")
                    continue
            for u in missing_updates:
                if u["action"] == "marked":
                    log(f"  MISSING {name}: {u['subfolder']}/{u['filename']} "
                        f"marked Missing on NAS")
                    self._add_stage(
                        name, "File missing", "BLOCKED",
                        f"File no longer on NAS: {u['subfolder']}/{u['filename']} "
                        f"({u['full_path']}) - Files row marked Missing; nothing deleted.",
                        _now(),
                    )
                elif u["action"] == "restored":
                    log(f"  OK    {name}: {u['subfolder']}/{u['filename']} is back on NAS "
                        f"(restored to {u['previous_state']})")
                    self._add_stage(
                        name, "File restored", "DONE",
                        f"File is back on NAS: {u['subfolder']}/{u['filename']} "
                        f"({u['full_path']}) - Files row restored to {u['previous_state']}.",
                        _now(),
                    )
                elif u["action"] == "cleared":
                    log(f"  OK    {name}: {u['subfolder']}/{u['filename']} is back on NAS "
                        f"(missing check cleared)")
                elif u["action"] == "first_seen":
                    log(f"  WARN  {name}: {u['subfolder']}/{u['filename']} not found on NAS "
                        f"(first scan; will confirm on next scan)")
            if new_rows:
                added += len(new_rows)
                log(f"  OK    {name}: +{len(new_rows)} Manual file(s) from NAS")
                for r in new_rows:
                    log(f"          {r['subfolder']}/{r['filename']} ({r['size']} bytes)")
                # First file that reaches a job with folders only -> Files Received.
                # Provenance is explicit: these files were found on the NAS, not uploaded.
                first = new_rows[0]
                self._ensure_files_received(
                    name,
                    f"First file received: {first['subfolder']}/{first['filename']} "
                    f"(found on NAS, not uploaded through ERP)",
                )
        return added

    def _maybe_discover(self) -> None:
        """Run discovery on the interval, or sooner if a job asked for it."""
        if not self.scan_enabled or self.root is None:
            return
        now = time.time()
        due = (now - self.last_scan) >= self.scan_interval
        if not due:
            try:
                requested = self.erp.get_list(
                    "Gravure Job",
                    ["name"],
                    [["Gravure Job", "scan_requested", "=", 1]],
                    limit=20,
                ) or []
            except ErpError:
                requested = []
            if not requested:
                return
            for j in requested:
                self.discover_manual_files(only=j.get("name"))
            self.last_scan = now
            return
        self.discover_manual_files()
        self.last_scan = now

    def run_once(self) -> int:
        self.refresh_settings()

        if not self.enabled():
            log("worker disabled in Gravure Settings (Worker enabled = off) — idling")
            return 0

        if self.root is None:
            log(f"  ERROR {self.root_error or 'no output root'}")
            self.heartbeat(error=self.root_error or "no output root")
            return 0

        jobs = self.pending()

        if not jobs:
            log(f"idle \u00b7 root={self.root}")

        if jobs:
            log(f"{len(jobs)} job(s) waiting for folders -> root={self.root}")
            for job in jobs:
                log(f"- {job.get('name')}  ({job.get('workflow_state')})")
                self.process(job)

        # Read-only: mirror files dropped straight onto the NAS into the Files table.
        self._maybe_discover()

        self.heartbeat()
        return 0

    def run_forever(self) -> None:
        self.refresh_settings()
        if self.root is None:
            log(f"CONFIG ERROR: {self.root_error}")
            return
        log(f"worker {WORKER_VERSION} started · root={self.root} ({self.root_source}) · "
            f"poll={self.poll_seconds}s · {'DRY RUN' if self.dry_run else 'LIVE'}")
        self.heartbeat(force=True)

        while _running:
            try:
                self.run_once()
            except ErpError as exc:
                log(f"ERP error, will retry: {exc}")
            except Exception as exc:
                log(f"unexpected error, will retry: {exc!r}")
            for _ in range(max(1, self.poll_seconds)):
                if not _running:
                    break
                time.sleep(1)
        log("worker stopped")


# --------------------------------------------------------------------------- cli


def _env(name: str, required: bool = True, default: str = "") -> str:
    val = (os.getenv(name) or default).strip()
    if required and not val:
        raise SystemExit(f"missing required environment variable: {name}")
    return val


def main() -> int:
    once = "--once" in sys.argv
    check = "--check" in sys.argv
    dry = "--dry-run" in sys.argv
    only = ""
    for i, arg in enumerate(sys.argv):
        if arg == "--only" and i + 1 < len(sys.argv):
            only = sys.argv[i + 1].strip().upper()
        elif arg.startswith("--only="):
            only = arg.split("=", 1)[1].strip().upper()

    signal.signal(signal.SIGTERM, lambda *_: _set_stopped())
    signal.signal(signal.SIGINT, lambda *_: _set_stopped())

    # Bootstrap values may come from the container env or from worker.env on
    # the NAS. Real environment variables take precedence.
    load_config_file()

    try:
        base = _env("ERPNEXT_URL")
        key = _env("ERPNEXT_API_KEY")
        secret = _env("ERPNEXT_API_SECRET")
    except SystemExit as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 2

    # Only an explicitly supplied OUTPUT_ROOT overrides Gravure Settings.
    env_root = None
    raw_root = (os.getenv("OUTPUT_ROOT") or "").strip()
    if raw_root:
        try:
            env_root = safe_root(raw_root)
        except RuleError as exc:
            print(f"CONFIG ERROR: {exc}", file=sys.stderr)
            return 2

    erp = Erp(base, key, secret)
    worker = Worker(erp, env_root, dry_run=dry, only=only)
    worker.refresh_settings()

    if check:
        print(f"ERPNext      : {base}")
        try:
            user = erp._req("GET", "/api/method/frappe.auth.get_logged_user")
            name = user.get("message") if isinstance(user, dict) else user
            print(f"Authenticated: {name}")
        except ErpError as exc:
            print(f"Auth FAILED  : {exc}", file=sys.stderr)
            return 2

        print(f"\nGravure Settings ({len(worker.settings)} values)")
        if not worker.settings:
            print("  NOT READABLE — check the API user's permissions")
        for k in ("erp_url", "nas_root", "allowed_root_name", "worker_enabled",
                  "worker_poll_seconds", "ae_enabled", "ae_host", "ae_ticket",
                  "ae_hotfolder", "navigator_enabled", "navigator_hotfolder",
                  "rules_verified"):
            if k in worker.settings:
                print(f"  {k:22} = {worker.settings.get(k)!r}")

        print("\nResolved")
        print(f"  output root : {worker.root!r}  ({worker.root_source or 'none'})")
        print(f"  poll        : {worker.poll_seconds}s")
        print(f"  enabled     : {worker.enabled()}")
        if worker.root_error:
            print(f"  ERROR       : {worker.root_error}")
        if worker.root and not worker.root.exists():
            print(f"  WARNING     : {worker.root} does not exist on this host. "
                  f"If you are in a container, check the volume mapping.")
        elif worker.root:
            # os.access is advisory only, but it catches the common container
            # problem (folder readable, not writable by the container user).
            writable = os.access(str(worker.root), os.W_OK)
            print(f"  writable    : {writable}"
                  + ("" if writable else "   <-- folder exists but the container "
                                         "cannot write to it. Fix ownership or "
                                         "map a folder it owns."))

        try:
            jobs = worker.pending()
            print(f"\nPending jobs: {len(jobs)}")
            for j in jobs:
                print(f"  - {j.get('name')}  customer={j.get('customer')!r}  "
                      f"state={j.get('workflow_state')}")
        except ErpError as exc:
            print(f"Cannot list Gravure Job: {exc}", file=sys.stderr)
            return 2

        return 0

    if "--repair-dirs" in sys.argv:
        total = worker.repair_job_dirs()
        if dry:
            print("\ndry run - nothing created")
        else:
            print(f"\n{total} director{'y' if total == 1 else 'ies'} created")
        return 0

    if once or dry:
        return worker.run_once()

    worker.run_forever()
    return 0


def _set_stopped() -> None:
    global _running
    _running = False


if __name__ == "__main__":
    sys.exit(main())
