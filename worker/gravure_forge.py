#!/usr/bin/env python3
"""Gravure Forge — the ERPNext to processing-station connection.

ERPNext is the control plane: an operator queues a Forge Pass for a file row
on a Gravure Job. This worker (running on the NAS) is the execution plane. It
validates the source file against ERP, stages it in a shared inbox, watches the
station's outbox, verifies the result, saves it back next to the source file
and records everything in ERP.

The processing station is never called directly by the browser and its vendor
name does not appear in ERP labels. The station discovers work through a
normal hot folder / watched folder:

    <forge_inbox>/<action code>/<pass id>__<source filename>
    <forge_outbox>/<action code>/<pass id>__<anything>
    <forge_outbox>/<action code>/<pass id>.done      (optional, preferred)
    <forge_outbox>/<action code>/<pass id>.error     (failure text)

The station workflow must keep the ``<pass id>__`` prefix on every output and
write results to the outbox. A ``.done`` marker makes completion immediate;
without one the worker waits until all outputs of that pass have been unchanged
for ``forge_stable_seconds``. Outputs are never written over a different
existing file and the source file is never modified.

Configuration (all in Gravure Settings -> Forge):
    forge_enabled, forge_station, forge_inbox, forge_outbox,
    forge_poll_seconds, forge_timeout_minutes, forge_stable_seconds,
    forge_max_parallel, forge_actions

Bootstrap credentials come from the environment or /app/worker.env exactly like
the main worker:
    ERPNEXT_URL, ERPNEXT_API_KEY, ERPNEXT_API_SECRET

Usage
    python gravure_forge.py            # poll forever
    python gravure_forge.py --once     # one poll, then exit
    python gravure_forge.py --check    # config + ERP + folders, no writes

Environment overrides (local testing only):
    FORGE_ROOT, FORGE_INBOX, FORGE_OUTBOX
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from folder_rule import JOB_SUBDIRS, RuleError, assert_inside, safe_root  # noqa: E402
from forge_job_spec import build_job_spec  # noqa: E402
from gravure_worker import (  # noqa: E402
    Erp,
    ErpError,
    _now,
    load_config_file,
    log,
    safe_filename,
    sha256_file,
)
import forge_ticket  # noqa: E402

FORGE_VERSION = "1.2"
PASS_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,40}$")
ACTION_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")

STATUS_QUEUED = "Queued"
STATUS_SENT = "Sent"
STATUS_WORKING = "Working"
STATUS_DONE = "Done"
STATUS_FAILED = "Failed"
STATUS_TIMED_OUT = "Timed out"
STATUS_CANCELLED = "Cancelled"
ACTIVE_STATUSES = (STATUS_SENT, STATUS_WORKING)

RESULT_STATES = ("Converted", "Generated")
NOTE_MAX = 140  # Gravure File.note is a Data field

PASS_FIELDS = [
    "name", "job", "source_file", "source_filename", "source_path",
    "source_sha256", "source_size", "action_code", "action_label", "status",
    "requested_by", "requested_on", "sent_on", "finished_on", "attempts",
    "worker_id", "output_file", "output_path", "output_row", "error", "log",
    "creation", "modified",
]

ROLE_BY_SUBFOLDER = {sub: role for sub, role in (
    ("Customer Files", "Customer"),
    ("Kreativ Files", "Kreativ"),
    ("JPG", "JPG"),
    ("Artpro Approved", "Artpro JPG"),
)}


class ForgeConfigError(ValueError):
    """Gravure Settings cannot be turned into a safe Forge configuration."""


class PassFailure(RuntimeError):
    """A pass reached a terminal failure state. carries the ERP status."""

    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# --------------------------------------------------------------------------- config


def _s(row, key) -> str:
    return str((row or {}).get(key) or "").strip()


def _truthy(value) -> bool:
    if isinstance(value, str):
        v = value.strip().lower()
        return v in ("1", "true", "yes", "on")
    return bool(value)


def _int_setting(value, default: int, minimum: int) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, v)


def _norm(path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


@dataclass(frozen=True)
class ForgeAction:
    code: str
    label: str
    engine_workflow: str
    output_suffix: str
    result_state: str
    active: bool


@dataclass
class ForgeConfig:
    enabled: bool
    station: str
    root: Path
    inbox: Path
    outbox: Path
    poll_seconds: int
    timeout_minutes: int
    stable_seconds: int
    max_parallel: int
    actions: dict[str, ForgeAction]

    @classmethod
    def load(cls, settings: dict, env_root: Path | None = None,
             env_inbox: str | None = None, env_outbox: str | None = None) -> "ForgeConfig":
        settings = settings or {}
        if env_root is not None:
            root = Path(env_root)
        else:
            raw_root = _s(settings, "nas_root")
            allowed = _s(settings, "allowed_root_name") or None
            if not raw_root:
                raise ForgeConfigError("Gravure Settings has no NAS root")
            try:
                root = safe_root(raw_root, allowed)
            except RuleError as exc:
                raise ForgeConfigError(str(exc)) from exc
        root = root.resolve()

        inbox = _parse_staging_dir(env_inbox or _s(settings, "forge_inbox"),
                                  "Forge inbox folder", root)
        outbox = _parse_staging_dir(env_outbox or _s(settings, "forge_outbox"),
                                   "Forge outbox folder", root)
        if inbox == outbox:
            raise ForgeConfigError("Forge inbox and outbox must be different folders")

        actions: dict[str, ForgeAction] = {}
        raw_actions = settings.get("forge_actions") or []
        if isinstance(raw_actions, str):
            try:
                raw_actions = json.loads(raw_actions)
            except Exception as exc:
                raise ForgeConfigError(f"forge_actions is not valid JSON: {exc}") from exc
        for row in raw_actions:
            if not isinstance(row, dict):
                continue
            code = _s(row, "code").lower()
            if not ACTION_CODE_RE.match(code):
                raise ForgeConfigError(
                    f"Forge action code {code!r} is invalid; use lowercase letters, "
                    "digits, dash or underscore (e.g. prepare, check)")
            if code in actions:
                raise ForgeConfigError(f"Forge action code {code!r} is duplicated")
            suffix = str(row.get("output_suffix") if row.get("output_suffix") is not None
                         else "_forged").strip()
            if any(ch in suffix for ch in '/\\:*?"<>|') or any(ord(ch) < 32 for ch in suffix):
                raise ForgeConfigError(
                    f"Forge action {code!r}: output suffix {suffix!r} contains "
                    "characters that are not allowed in a file name")
            result_state = _s(row, "result_state") or "Converted"
            if result_state not in RESULT_STATES:
                raise ForgeConfigError(
                    f"Forge action {code!r}: result state {result_state!r} must be "
                    "Converted or Generated")
            actions[code] = ForgeAction(
                code=code,
                label=_s(row, "label") or code,
                engine_workflow=_s(row, "engine_workflow"),
                output_suffix=suffix,
                result_state=result_state,
                active=_truthy(row.get("active")),
            )

        return cls(
            enabled=_truthy(settings.get("forge_enabled")),
            station=_s(settings, "forge_station") or "Forge",
            root=root,
            inbox=inbox,
            outbox=outbox,
            poll_seconds=_int_setting(settings.get("forge_poll_seconds"), 5, 1),
            timeout_minutes=_int_setting(settings.get("forge_timeout_minutes"), 20, 1),
            stable_seconds=_int_setting(settings.get("forge_stable_seconds"), 10, 0),
            max_parallel=_int_setting(settings.get("forge_max_parallel"), 1, 1),
            actions=actions,
        )


def _parse_staging_dir(raw: str, label: str, root: Path) -> Path:
    text = str(raw or "").strip().strip('"')
    if not text:
        raise ForgeConfigError(f"{label} is not set in Gravure Settings")
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ForgeConfigError(f"{label} must be an absolute NAS path (got {text!r})")
    resolved = path.resolve()
    if resolved == Path(resolved.anchor):
        raise ForgeConfigError(f"{label} cannot be the filesystem root")
    if _is_within(resolved, root) or _is_within(root, resolved):
        raise ForgeConfigError(
            f"{label} must be outside {root} so staging never mixes with job files "
            f"(got {resolved})")
    if not resolved.exists() or not resolved.is_dir():
        raise ForgeConfigError(f"{label} does not exist or is not a folder: {resolved}")
    return resolved


# --------------------------------------------------------------------------- helpers


def forge_stage_row(stage: str, state: str, text: str, started: str,
                    finished: str | None = None) -> dict:
    return {
        "doctype": "Gravure Stage",
        "stage": stage,
        "mode": "AUTO",
        "owner_role": "Gravure Worker",
        "tool": "gravure_forge",
        "tool_version": FORGE_VERSION,
        "state": state,
        "started": started,
        "finished": finished or _now(),
        "log": text[:2000],
    }


def _parse_dt(raw) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    text = text.replace("T", " ")
    # ISO values from ERP may end with a timezone suffix; keep the timestamp part.
    text = text[:26]
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    # Try before the first timezone character
    if len(text) >= 19:
        try:
            return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return None


def _read_marker(path: Path, limit: int = 1000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()[:limit]
    except OSError as exc:
        return f"(could not read marker: {exc})"


def _staged_name(pass_name: str, filename: str) -> str:
    """Staged file name: <pass name>__<source filename>, keeping the prefix.

    The prefix is the pass id and must never be truncated away; if the source
    filename is long the remainder is shortened, keeping its extension.
    """
    prefix = pass_name + "__"
    if len(prefix) + len(filename) <= 120:
        return prefix + filename
    room = 120 - len(prefix)
    stem, ext = os.path.splitext(filename)
    ext = ext[:20]
    keep = room - len(ext)
    if keep <= 0:
        raise PassFailure(STATUS_FAILED,
                          f"Forge Pass id {pass_name!r} leaves no room for the "
                          "staged file name")
    return prefix + stem[:keep].rstrip(" .") + ext


def _f(row, key) -> float | None:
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


def _job_spec(info: dict, p: dict, action: ForgeAction,
              sales_order: dict | None = None) -> dict:
    """The job spec the processing station needs, written next to the staged file.

    The builder lives in forge_job_spec.py, because the station bridge uses the
    same one when it finds a staged file without a spec. The Sales Order brings
    the separations (one per cylinder), the circumference and the colour rows.
    """
    job = info.get("job") or {}
    return build_job_spec(
        pass_id=_s(p, "name"),
        action_code=action.code,
        action_label=action.label,
        output_suffix=action.output_suffix or "",
        result_state=action.result_state or "Converted",
        job=dict(job, name=_s(p, "job")),
        filename=info.get("filename") or "",
        sha256=info.get("sha256") or "",
        size=info.get("size") or 0,
        generated_on=_now(),
        sales_order=sales_order,
    )


# --------------------------------------------------------------------------- processor


class ForgeProcessor:
    """One poll loop over the Forge Pass queue. No HTTP server, no inbound port."""

    def __init__(self, erp, env_root: Path | None = None,
                 env_inbox: str | None = None, env_outbox: str | None = None,
                 worker_id: str | None = None, heartbeat_seconds: int = 60):
        self.erp = erp
        self.env_root = env_root
        self.env_inbox = env_inbox
        self.env_outbox = env_outbox
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self.heartbeat_seconds = heartbeat_seconds
        self.settings: dict = {}
        self.poll_seconds = 5
        self.last_heartbeat = 0.0
        self._notes: dict[str, str | None] = {}

    # -- logging dedupe --------------------------------------------------------

    def _note(self, key: str, message: str | None) -> None:
        if self._notes.get(key) == message:
            return
        self._notes[key] = message
        if message:
            log(message)

    # -- settings --------------------------------------------------------------

    def _load_config(self) -> ForgeConfig:
        return ForgeConfig.load(self.settings, env_root=self.env_root,
                                env_inbox=self.env_inbox, env_outbox=self.env_outbox)

    def _list_passes(self, statuses, limit: int = 50) -> list:
        filters = [["Forge Pass", "status", "in", list(statuses)]]
        rows = self.erp.get_list("Forge Pass", PASS_FIELDS, filters, limit=limit,
                                 order_by="creation asc")
        return rows or []

    def heartbeat(self, error: str = "", force: bool = False) -> None:
        now = time.time()
        if not force and now - self.last_heartbeat < self.heartbeat_seconds:
            return
        try:
            self.erp.update("Gravure Settings", "Gravure Settings", {
                "forge_worker_last_seen": _now(),
                "forge_worker_host": socket.gethostname()[:140],
                "forge_worker_version": FORGE_VERSION,
                "forge_worker_error": error[:2000],
            })
            self.last_heartbeat = now
        except Exception as exc:
            log(f"  WARN  Forge heartbeat failed: {exc}")

    # -- main loop -------------------------------------------------------------

    def poll_once(self) -> dict:
        self.settings = self.erp.get_settings() or {}
        if not _truthy(self.settings.get("forge_enabled")):
            self._note("disabled", "Forge disabled in Gravure Settings (Forge enabled = off) - idling")
            return {"enabled": False, "submitted": 0, "finished": 0}

        self._note("disabled", None)
        cfg = self._load_config()
        self.poll_seconds = cfg.poll_seconds
        self._ensure_action_dirs(cfg)

        active = self._list_passes(ACTIVE_STATUSES, limit=200)
        still_active = 0
        finished = 0
        submitted = 0
        active_keys = {
            (_s(p, "job"), _s(p, "source_file"), _s(p, "action_code").lower()):
                _s(p, "name")
            for p in active
        }

        for p in active:
            try:
                result = self._monitor(cfg, p)
                if result == "working":
                    still_active += 1
                elif result == "finished":
                    finished += 1
            except PassFailure as exc:
                self._fail_pass(cfg, p, exc.status, exc.message)
                finished += 1
            except ErpError:
                raise
            except Exception as exc:
                log(f"  ERROR Forge pass {_s(p, 'name')}: {exc!r}")
                self._fail_pass(cfg, p, STATUS_FAILED, f"unexpected Forge worker error: {exc}")
                finished += 1

        capacity = max(0, cfg.max_parallel - still_active)
        if capacity > 0:
            queued = self._list_passes([STATUS_QUEUED], limit=50)
            for p in queued:
                if submitted >= capacity:
                    break
                key = (_s(p, "job"), _s(p, "source_file"),
                       _s(p, "action_code").lower())
                other = active_keys.get(key)
                if other:
                    self._fail_pass(
                        cfg, p, STATUS_FAILED,
                        f"another Forge pass ({other}) for this file and action "
                        "is already active")
                    finished += 1
                    continue
                try:
                    self._submit(cfg, p)
                    submitted += 1
                    active_keys[key] = _s(p, "name")
                except PassFailure as exc:
                    self._fail_pass(cfg, p, exc.status, exc.message)
                    finished += 1
                except ErpError:
                    raise
                except Exception as exc:
                    log(f"  ERROR Forge pass {_s(p, 'name')}: {exc!r}")
                    self._fail_pass(cfg, p, STATUS_FAILED, f"unexpected Forge worker error: {exc}")
                    finished += 1

        self.heartbeat()
        return {"enabled": True, "submitted": submitted, "finished": finished,
                "active": still_active}

    def _ensure_action_dirs(self, cfg: ForgeConfig) -> None:
        try:
            (cfg.inbox / ".tmp").mkdir(exist_ok=True)
            for action in cfg.actions.values():
                (cfg.inbox / action.code).mkdir(exist_ok=True)
                (cfg.outbox / action.code).mkdir(exist_ok=True)
        except OSError as exc:
            raise ForgeConfigError(f"cannot prepare Forge staging folders: {exc}") from exc

    # -- source validation -----------------------------------------------------

    def _resolve_source(self, cfg: ForgeConfig, p: dict) -> dict:
        job_name = _s(p, "job")
        row_name = _s(p, "source_file")
        if not job_name:
            raise PassFailure(STATUS_FAILED, "Forge Pass has no job")
        if not row_name:
            raise PassFailure(STATUS_FAILED, "Forge Pass has no source file row")

        try:
            job = self.erp.get_doc("Gravure Job", job_name)
        except ErpError as exc:
            if exc.status == 404:
                raise PassFailure(STATUS_FAILED, f"job {job_name} no longer exists") from exc
            raise

        row = next((f for f in (job.get("files") or [])
                    if f.get("name") == row_name), None)
        if row is None:
            raise PassFailure(STATUS_FAILED,
                              f"source file row {row_name} is no longer on job {job_name}")

        state = _s(row, "state")
        if state in ("Superseded", "Failed", "Pending", "Missing"):
            raise PassFailure(STATUS_FAILED,
                              f"source file is not available (state={state or 'blank'})")

        row_path = _s(row, "full_path")
        pass_path = _s(p, "source_path")
        if row_path and pass_path and _norm(row_path) != _norm(pass_path):
            raise PassFailure(STATUS_FAILED,
                              "source file path changed since this Forge Pass was queued")
        raw_path = row_path or pass_path
        if not raw_path:
            raise PassFailure(STATUS_FAILED, "source file has no full path in ERP")

        src = Path(raw_path)
        try:
            src = assert_inside(src, cfg.root)
        except RuleError as exc:
            raise PassFailure(STATUS_FAILED, str(exc)) from exc
        if src.parent.name not in JOB_SUBDIRS:
            raise PassFailure(STATUS_FAILED,
                              f"source file is outside the fixed artwork folders: {src}")
        if not src.exists() or not src.is_file():
            raise PassFailure(STATUS_FAILED, f"source file is missing on the NAS: {src}")

        filename = safe_filename(_s(row, "filename") or src.name)
        if _norm(src.name) != _norm(filename):
            raise PassFailure(STATUS_FAILED,
                              f"source file name on the NAS ({src.name!r}) does not "
                              f"match the ERP row ({filename!r})")

        row_sha = _s(row, "sha256").lower()
        pass_sha = _s(p, "source_sha256").lower()
        if row_sha and pass_sha and row_sha != pass_sha:
            raise PassFailure(STATUS_FAILED,
                              "source file fingerprint changed since this Forge Pass was queued")
        expected_sha = pass_sha or row_sha
        if not expected_sha:
            raise PassFailure(STATUS_FAILED,
                              "source file has no SHA-256 in ERP; refresh the Files list first")

        try:
            actual_sha = sha256_file(src)
            size = src.stat().st_size
        except OSError as exc:
            raise PassFailure(STATUS_FAILED, f"cannot read source file: {exc}") from exc
        if actual_sha.lower() != expected_sha:
            raise PassFailure(STATUS_FAILED,
                              "source file on the NAS does not match the SHA-256 recorded "
                              "in ERP (it changed)")
        if size <= 0:
            raise PassFailure(STATUS_FAILED, "source file is empty")

        return {
            "job": job,
            "row": row,
            "path": src,
            "filename": filename,
            "sha256": actual_sha,
            "size": size,
        }

    # -- submit ----------------------------------------------------------------

    def _submit(self, cfg: ForgeConfig, p: dict) -> str:
        name = _s(p, "name")
        if not PASS_NAME_RE.match(name):
            raise PassFailure(STATUS_FAILED, f"Forge Pass id {name!r} is not usable")
        code = _s(p, "action_code").lower()
        action = cfg.actions.get(code)
        if action is None:
            raise PassFailure(STATUS_FAILED,
                              f"Forge action {code!r} is not configured in Gravure Settings")
        if not action.active:
            raise PassFailure(STATUS_FAILED, f"Forge action {code!r} is inactive")

        info = self._resolve_source(cfg, p)

        # Read the Sales Order once. The sidecar parameter ticket is built in
        # memory BEFORE anything is staged: if the Sales Order cannot be read
        # the pass fails here, still Queued, with an empty inbox.
        so_name, so_doc = self._sales_order(p)
        ticket_xml = self._build_ticket(p, action, info, so_name, so_doc)

        in_dir = cfg.inbox / action.code
        out_dir = cfg.outbox / action.code
        try:
            (cfg.inbox / ".tmp").mkdir(exist_ok=True)
            in_dir.mkdir(exist_ok=True)
            out_dir.mkdir(exist_ok=True)
        except OSError as exc:
            raise PassFailure(STATUS_FAILED, f"cannot prepare staging folders: {exc}") from exc

        staged_name = _staged_name(name, info["filename"])

        # The job spec carries everything the station needs about this job.
        # Without a design size the station cannot scale the artwork to the
        # repeat, so the pass stops here with a clear reason instead of
        # failing later on the station.
        spec = _job_spec(info, p, action, sales_order=so_doc)
        if not spec.get("target_width_mm") or not spec.get("target_height_mm"):
            raise PassFailure(
                STATUS_FAILED,
                f"job {_s(p, 'job')} has no design width/height, so the artwork "
                "cannot be scaled to the repeat the order asks for")

        # Mark Sent in ERP before handing the file to the station, so a crash
        # never leaves a file in the inbox with a still-Queued pass.
        update = {
            "status": STATUS_SENT,
            "sent_on": _now(),
            "attempts": int(p.get("attempts") or 0) + 1,
            "worker_id": self.worker_id,
            "source_filename": info["filename"],
            "source_path": str(info["path"]),
            "source_sha256": info["sha256"],
            "source_size": info["size"],
            "action_label": action.label,
            "error": "",
        }
        self.erp.update("Forge Pass", name, update)
        p.update(update)

        tmp = cfg.inbox / ".tmp" / f".{staged_name}.{uuid.uuid4().hex[:8]}"
        target = in_dir / staged_name
        spec_path = in_dir / f"{name}.job.json"
        spec_tmp = cfg.inbox / ".tmp" / f".{name}.job.json.{uuid.uuid4().hex[:8]}"
        try:
            # the spec and the ticket are in place before the artwork appears,
            # so the station never sees a file without its job
            with open(spec_tmp, "w", encoding="utf-8") as spec_fh:
                json.dump(spec, spec_fh, indent=2, ensure_ascii=False)
                spec_fh.flush()
                os.fsync(spec_fh.fileno())
            os.replace(spec_tmp, spec_path)

            ticket_path = self._write_ticket(cfg, action, name, ticket_xml)

            with open(info["path"], "rb") as src_fh, open(tmp, "wb") as out_fh:
                shutil.copyfileobj(src_fh, out_fh, 1024 * 1024)
                out_fh.flush()
                os.fsync(out_fh.fileno())
            if sha256_file(tmp) != info["sha256"]:
                raise OSError("source changed while copying to the Forge inbox")
            # Keep the artwork's own modification time: the station stamps the
            # PDF/X-4 metadata with the source date, so the same input must
            # reach it with the same mtime to stay byte-deterministic.
            source_stat = os.stat(info["path"])
            os.utime(tmp, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))
            os.replace(tmp, target)
        except OSError as exc:
            raise PassFailure(STATUS_FAILED, f"could not place file in Forge inbox: {exc}") from exc
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
                if spec_tmp.exists():
                    spec_tmp.unlink()
            except OSError:
                pass

        log(f"  SENT  {name} {info['filename']} -> {action.code}/ "
            f"({info['size']} bytes, sha {info['sha256'][:12]}) + {ticket_path.name}")
        return "submitted"

    # -- sidecar parameter ticket ---------------------------------------------

    def _sales_order(self, p: dict) -> tuple[str, dict]:
        """The job's Sales Order, read once for both the ticket and the spec."""
        job_name = _s(p, "job")
        try:
            return forge_ticket.sales_order_for_job(self.erp, job_name)
        except forge_ticket.TicketError as exc:
            raise PassFailure(STATUS_FAILED, str(exc)) from exc

    def _build_ticket(self, p: dict, action: ForgeAction, info: dict,
                      so_name: str, so_doc: dict) -> str:
        """Render <pass>__ticket.xml from the job's Sales Order, in memory."""
        job_name = _s(p, "job")
        try:
            return forge_ticket.build_ticket_xml(
                pass_name=_s(p, "name"),
                job_name=job_name,
                sales_order_name=so_name,
                so_doc=so_doc,
                source_filename=info["filename"],
                source_sha256=info["sha256"],
                source_size=info["size"],
                action_code=action.code,
                action_label=action.label,
                generated_on=_now(),
                worker_version=FORGE_VERSION,
            )
        except forge_ticket.TicketError as exc:
            raise PassFailure(STATUS_FAILED, str(exc)) from exc

    @staticmethod
    def _write_ticket(cfg: ForgeConfig, action: ForgeAction, pass_name: str,
                      xml_text: str) -> Path:
        """Write the sidecar ticket next to the artwork, atomically.

        Cleaned up with the pass's other staging files (the cleanup rule
        matches the <pass>__ prefix, so no extra case is needed).
        """
        target = cfg.inbox / action.code / forge_ticket.ticket_name(pass_name)
        tmp = cfg.inbox / ".tmp" / f".{target.name}.{uuid.uuid4().hex[:8]}"
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(xml_text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
        except OSError as exc:
            raise PassFailure(STATUS_FAILED,
                              f"could not write the Forge ticket: {exc}") from exc
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        return target

    # -- monitor ---------------------------------------------------------------

    def _monitor(self, cfg: ForgeConfig, p: dict) -> str:
        name = _s(p, "name")
        if not PASS_NAME_RE.match(name):
            raise PassFailure(STATUS_FAILED, f"Forge Pass id {name!r} is not usable")
        code = _s(p, "action_code").lower()
        action = cfg.actions.get(code)
        if action is None:
            raise PassFailure(STATUS_FAILED,
                              f"Forge action {code!r} is not configured in Gravure Settings")

        out_dir = cfg.outbox / action.code
        try:
            out_dir.mkdir(exist_ok=True)
            entries = list(out_dir.iterdir())
        except OSError as exc:
            raise PassFailure(STATUS_FAILED, f"cannot read Forge outbox {out_dir}: {exc}") from exc

        error_marker = out_dir / f"{name}.error"
        done_marker = out_dir / f"{name}.done"
        prefix = name + "__"

        if error_marker.is_file():
            detail = _read_marker(error_marker)
            if not detail:
                detail = "no detail was written"
            raise PassFailure(STATUS_FAILED,
                              f"processing station reported an error: {detail}")

        outputs = sorted(
            (q for q in entries if q.is_file() and q.name.startswith(prefix)),
            key=lambda q: q.name.lower(),
        )

        if done_marker.is_file():
            if not outputs:
                raise PassFailure(STATUS_FAILED,
                                  "processing station wrote a done marker but no output "
                                  "file was found in its outbox")
            for q in outputs:
                try:
                    if q.stat().st_size <= 0:
                        raise PassFailure(STATUS_FAILED,
                                          f"output file from the processing station is empty: {q.name}")
                except OSError as exc:
                    raise PassFailure(STATUS_FAILED,
                                      f"cannot read output file {q.name}: {exc}") from exc
            return self._finish(cfg, p, action, outputs, _read_marker(done_marker))

        if outputs and self._outputs_stable(outputs, cfg.stable_seconds):
            return self._finish(cfg, p, action, outputs)

        if self._timed_out(cfg, p):
            raise PassFailure(STATUS_TIMED_OUT,
                              f"no complete result from the processing station within "
                              f"{cfg.timeout_minutes} minute(s)")

        if _s(p, "status") == STATUS_SENT:
            try:
                self.erp.update("Forge Pass", name, {"status": STATUS_WORKING})
            except ErpError:
                raise
            p["status"] = STATUS_WORKING
        return "working"

    @staticmethod
    def _outputs_stable(outputs: list, stable_seconds: int) -> bool:
        if not outputs:
            return False
        now = time.time()
        for q in outputs:
            try:
                st = q.stat()
            except OSError:
                return False
            if st.st_size <= 0:
                return False
            if stable_seconds > 0 and (now - st.st_mtime) < stable_seconds:
                return False
        return True

    @staticmethod
    def _timed_out(cfg: ForgeConfig, p: dict) -> bool:
        sent = _parse_dt(p.get("sent_on"))
        if sent is None:
            return False
        return (datetime.now() - sent).total_seconds() > cfg.timeout_minutes * 60

    # -- finish ----------------------------------------------------------------

    def _finish(self, cfg: ForgeConfig, p: dict, action: ForgeAction,
                outputs: list, station_notes: str = "") -> str:
        name = _s(p, "name")
        job_name = _s(p, "job")
        raw_source = _s(p, "source_path")
        if not raw_source:
            raise PassFailure(STATUS_FAILED, "Forge Pass has no source path on record")
        try:
            src_path = Path(raw_source)
            src_filename = safe_filename(_s(p, "source_filename") or src_path.name)
            dest_dir = assert_inside(src_path.parent, cfg.root)
        except RuleError as exc:
            raise PassFailure(STATUS_FAILED, str(exc)) from exc
        if dest_dir.name not in JOB_SUBDIRS:
            raise PassFailure(STATUS_FAILED,
                              f"source folder is not a fixed artwork folder: {dest_dir}")
        if not dest_dir.is_dir():
            raise PassFailure(STATUS_FAILED, f"source folder is missing on the NAS: {dest_dir}")

        prefix = name + "__"
        stem, source_ext = os.path.splitext(src_filename)
        suffix = action.output_suffix or ""

        plans: list[dict] = []
        for q in outputs:
            if not q.name.startswith(prefix):
                raise PassFailure(STATUS_FAILED, f"unexpected output file name: {q.name}")
            rest = q.name[len(prefix):]
            if not rest:
                raise PassFailure(STATUS_FAILED, f"output file has no name after its prefix: {q.name}")
            try:
                rest_safe = safe_filename(rest)
            except RuleError as exc:
                raise PassFailure(STATUS_FAILED, str(exc)) from exc
            plans.append({
                "staging": q,
                "rest": rest_safe,
                "ext": os.path.splitext(rest_safe)[1],
            })

        # The file matching the source extension is the primary output; others
        # (e.g. a report) are kept as clearly named siblings.
        primary_idx = next((i for i, d in enumerate(plans)
                            if d["ext"].lower() == source_ext.lower()), 0)
        used = set()
        src_norm = _norm(src_path)
        for i, d in enumerate(plans):
            if i == primary_idx:
                final = safe_filename(f"{stem}{suffix}{d['ext']}")
            else:
                final = safe_filename(f"{stem}{suffix}_{d['rest']}")
            if final.lower() in used:
                raise PassFailure(STATUS_FAILED,
                                  f"two output files would be saved under the same name: {final}")
            used.add(final.lower())
            target = dest_dir / final
            if _norm(target) == src_norm:
                raise PassFailure(STATUS_FAILED,
                                  "output name would overwrite the source file; "
                                  "give the Forge action a non-empty output suffix")
            d["final"] = final
            d["target"] = target

        # Read and validate every output, and preflight every destination name
        # before writing anything.
        for d in plans:
            try:
                st = d["staging"].stat()
                if st.st_size <= 0:
                    raise PassFailure(STATUS_FAILED,
                                      f"output file from the processing station is empty: {d['staging'].name}")
                d["size"] = st.st_size
                d["sha256"] = sha256_file(d["staging"])
            except OSError as exc:
                raise PassFailure(STATUS_FAILED,
                                  f"cannot read output file from processing station: {exc}") from exc
            target: Path = d["target"]
            d["already_there"] = False
            if target.exists():
                if not target.is_file():
                    raise PassFailure(STATUS_FAILED,
                                      f"output path exists and is not a file: {target}")
                try:
                    existing_sha = sha256_file(target)
                except OSError as exc:
                    raise PassFailure(STATUS_FAILED,
                                      f"cannot read existing output {target}: {exc}") from exc
                if existing_sha != d["sha256"]:
                    # Same name, different content: pick a unique numbered name
                    # so the new output is saved without overwriting anything.
                    new_name = self._unique_output_filename(dest_dir, d["final"], used)
                    d["final"] = new_name
                    d["target"] = dest_dir / new_name
                    used.add(new_name.lower())
                    target = d["target"]
                d["already_there"] = False

        for d in plans:
            if d["already_there"]:
                continue
            self._place_output(d["staging"], d["target"], d["sha256"])

        # Register the results in ERP. An existing row at the same full path is
        # reused and refreshed (including a Manual row the NAS discovery worker
        # added while the pass was running), so a retry never duplicates a row
        # and a genuine Forge output is never left labelled Manual / UNKNOWN.
        try:
            job_doc = self.erp.get_doc("Gravure Job", job_name)
        except ErpError as exc:
            raise ErpError(exc.status, f"files are on the NAS but job {job_name} could "
                                       f"not be read: {exc.message}") from exc
        files = [dict(f) for f in (job_doc.get("files") or [])]
        source_row = next((f for f in files if f.get("name") == _s(p, "source_file")), None)
        role = _s(source_row or {}, "role") or ROLE_BY_SUBFOLDER.get(dest_dir.name, "")
        subfolder = _s(source_row or {}, "subfolder") or dest_dir.name
        result_state = action.result_state if action.result_state in RESULT_STATES else "Converted"
        uploaded_on = _now()
        forge_note = (f"Forged from {src_filename} · {action.label} ({name})")[:NOTE_MAX]

        def merge_result_rows(current: list[dict]):
            """Apply this pass's result rows onto the current Files table."""
            out: list[dict] = []
            by_target = {_norm(d["target"]): d for d in plans}
            seen: set[str] = set()
            changed = False
            for row in current:
                key = _norm(row.get("full_path") or "")
                plan = by_target.get(key)
                if (plan is not None and key not in seen
                        and row.get("name") and _s(row, "state") != "Superseded"):
                    seen.add(key)
                    patched = dict(row)
                    desired = {
                        "filename": plan["final"],
                        "state": result_state,
                        "size": str(plan["size"]),
                        "sha256": plan["sha256"],
                        "full_path": str(plan["target"]),
                        "uploaded_by": "Forge",
                        "uploaded_on": uploaded_on,
                        "error": "",
                        "note": forge_note,
                    }
                    if any(row.get(k) != v for k, v in desired.items()):
                        changed = True
                    patched.update(desired)
                    patched.setdefault("role", role)
                    patched.setdefault("subfolder", subfolder)
                    patched.setdefault("version", 1)
                    out.append(patched)
                    plan["row"] = patched["name"]
                    plan["row_reused"] = True
                else:
                    out.append(dict(row))
            for plan in plans:
                key = _norm(plan["target"])
                if key in seen:
                    continue
                out.append({
                    "filename": plan["final"],
                    "role": role,
                    "state": result_state,
                    "size": str(plan["size"]),
                    "sha256": plan["sha256"],
                    "full_path": str(plan["target"]),
                    "version": 1,
                    "subfolder": subfolder,
                    "uploaded_by": "Forge",
                    "uploaded_on": uploaded_on,
                    "erp_file": "",
                    "attempts": 1,
                    "error": "",
                    "note": forge_note,
                })
                plan["row_reused"] = False
                changed = True
            return out, changed

        def read_files() -> list[dict]:
            try:
                doc = self.erp.get_doc("Gravure Job", job_name) or {}
            except ErpError as exc:
                raise ErpError(exc.status, "files are on the NAS but the job "
                                           f"could not be re-read: {exc.message}") from exc
            return [dict(f) for f in (doc.get("files") or [])]

        saved = files
        for _ in range(4):
            merged, changed = merge_result_rows(saved)
            if not changed:
                saved = merged
                break
            # Read the table once more right before writing: the discovery
            # worker may have added a row since the first read. A named row
            # that was here before and is gone was overwritten by another
            # writer; it is put back so no other writer's row is ever lost.
            fresh = read_files()
            fresh_names = {f.get("name") for f in fresh if f.get("name")}
            merged, changed = merge_result_rows(
                fresh + [dict(f) for f in saved
                         if f.get("name") and f["name"] not in fresh_names])
            saved = merged
            if not changed:
                break
            try:
                self.erp.update("Gravure Job", job_name, {"files": merged})
            except ErpError as exc:
                raise ErpError(exc.status, f"files are on the NAS but registering them "
                                           f"in ERP failed: {exc.message}") from exc
            # Read back: new rows get their ERP names and a concurrent write
            # that dropped or changed our rows is seen on the next round.
            saved = read_files()
        saved, still_changed = merge_result_rows(saved)
        if still_changed:
            raise ErpError(500, "files are on the NAS but ERP did not keep the Files "
                                "row for " + ", ".join(d["final"] for d in plans))
        for d in plans:
            match = next(
                (f for f in saved
                 if f.get("name")
                 and _norm(f.get("full_path") or "") == _norm(d["target"])
                 and _s(f, "state") == result_state
                 and _s(f, "sha256") == d["sha256"]),
                None,
            ) or self._find_row(saved, d["target"])
            if match is None:
                raise ErpError(500, f"ERP did not return a row id for {d['final']}")
            d["row"] = match["name"]

        primary = plans[primary_idx]
        started = _s(p, "sent_on") or _now()
        lines = [f"Forge pass {name} · {action.label} (station {cfg.station})",
                 f"Source: {src_filename}"]
        for d in plans:
            bits = [f"Output: {d['final']} ({d['size']} bytes) sha256 {d['sha256']}"]
            if d["already_there"]:
                bits.append("[already on NAS with same content]")
            if d.get("row_reused"):
                bits.append("[existing ERP row reused]")
            lines.append(" ".join(bits))
        if station_notes:
            lines.append(f"Station notes: {station_notes}")
        text = "\n".join(lines)
        self._add_stage(job_name, f"Forge · {action.label}", "DONE", text, started, name)

        update = {
            "status": STATUS_DONE,
            "finished_on": _now(),
            "output_file": primary["final"],
            "output_path": str(primary["target"]),
            "output_row": primary.get("row", ""),
            "error": "",
            "log": text[:2000],
            "worker_id": self.worker_id,
        }
        try:
            self.erp.update("Forge Pass", name, update)
        except ErpError as exc:
            raise ErpError(exc.status, f"files and ERP rows are saved but Forge Pass {name} "
                                       f"could not be marked Done: {exc.message}") from exc
        p.update(update)
        if action.code == "separation":
            try:
                self._record_separation_job_fields(
                    cfg, name, action, job_name, primary)
            except Exception as exc:
                # The pass is already Done; never let recording the job fields
                # undo or re-fail a completed separation.
                log(f"  WARN  could not record separation job fields on {job_name}: {exc}")
        self._cleanup_staging(cfg, p)
        log(f"  DONE  {name} {job_name}: {action.label} -> {primary['final']} "
            f"({primary['size']} bytes, sha {primary['sha256'][:12]})")
        return "finished"

    def _record_separation_job_fields(self, cfg, name, action, job_name, primary):
        """Record the separation output and report paths on the Gravure Job.

        separation_output_file is the persistent output path in the job
        folder. separation_report_file is a copy of the station's validation
        report, persisted next to the output so it outlives the cleaned-up
        staging outbox. Both fields are read-only on the job and are only ever
        written by the worker on a successful Separation pass.
        """
        output_path = str(primary["target"])
        update = {"separation_output_file": output_path}
        report_src = cfg.outbox / action.code / f"{name}.report.json"
        if report_src.is_file():
            report_target = primary["target"].parent / (
                f"{primary['target'].stem}_report.json")
            tmp = report_target.parent / (
                f".{report_target.name}.{uuid.uuid4().hex[:8]}.part")
            try:
                with open(report_src, "rb") as src_fh, open(tmp, "wb") as out_fh:
                    shutil.copyfileobj(src_fh, out_fh, 1024 * 1024)
                    out_fh.flush()
                    os.fsync(out_fh.fileno())
                os.replace(tmp, report_target)
                update["separation_report_file"] = str(report_target)
            except OSError:
                # The report is best-effort; the output path is the key field.
                pass
            finally:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except OSError:
                    pass
        self.erp.update("Gravure Job", job_name, update)

    @staticmethod
    def _unique_output_filename(dest_dir: Path, base_name: str, used: set[str]) -> str:
        """Return a file name in ``dest_dir`` that doesn't exist yet.

        If ``base_name`` is taken, appends ``_1``, ``_2``, ... before the
        extension until a free name is found (e.g.
        ``artwork_separation.pdf`` → ``artwork_separation_1.pdf``).
        """
        stem, ext = os.path.splitext(base_name)
        candidate = base_name
        index = 1
        while candidate.lower() in used or (dest_dir / candidate).is_file():
            candidate = f"{stem}_{index}{ext}"
            index += 1
        return candidate

    @staticmethod
    def _find_row(files: list, target: Path) -> dict | None:
        """The Files row that already describes this path, if there is one."""
        return next((f for f in files
                     if _norm(f.get("full_path") or "") == _norm(target)
                     and _s(f, "state") != "Superseded"
                     and f.get("name")), None)

    @staticmethod
    def _place_output(src: Path, target: Path, expected_sha: str) -> None:
        tmp = target.parent / f".{target.name}.forge-{uuid.uuid4().hex[:8]}.part"
        try:
            with open(src, "rb") as src_fh, open(tmp, "wb") as out_fh:
                shutil.copyfileobj(src_fh, out_fh, 1024 * 1024)
                out_fh.flush()
                os.fsync(out_fh.fileno())
            if sha256_file(tmp) != expected_sha:
                raise OSError("hash mismatch after copying the output to the job folder")
            os.replace(tmp, target)
        except OSError as exc:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            raise PassFailure(STATUS_FAILED, f"could not save output {target}: {exc}") from exc

    # -- failure / audit / cleanup --------------------------------------------

    def _fail_pass(self, cfg: ForgeConfig, p: dict, status: str, message: str) -> None:
        name = _s(p, "name")
        log(f"  {status.upper():9} Forge pass {name}: {message}")
        update = {
            "status": status,
            "finished_on": _now(),
            "error": message[:2000],
            "worker_id": self.worker_id,
        }
        try:
            self.erp.update("Forge Pass", name, update)
        except ErpError as exc:
            # Leave the pass and its staging files untouched so the next poll
            # can try again; never pretend the failure was recorded.
            log(f"  WARN  could not mark Forge Pass {name} as {status}: {exc}")
            return
        p.update(update)

        job_name = _s(p, "job")
        if job_name:
            label = _s(p, "action_label") or _s(p, "action_code")
            started = _s(p, "sent_on") or _s(p, "requested_on") or _now()
            self._add_stage(job_name, f"Forge · {label}", "FAILED",
                            f"Forge pass {name} {status}: {message}", started, name)
        self._cleanup_staging(cfg, p)

    def _add_stage(self, job_name: str, stage: str, state: str, text: str,
                   started: str, marker: str) -> None:
        try:
            doc = self.erp.get_doc("Gravure Job", job_name)
            stages = list(doc.get("stages") or [])
            tag = f"Forge pass {marker}"
            if any(tag in str(s.get("log") or "") and s.get("stage") == stage
                   and s.get("state") == state for s in stages):
                return
            stages.append(forge_stage_row(stage, state, f"{tag}\n{text}", started))
            self.erp.update("Gravure Job", job_name, {"stages": stages})
        except Exception as exc:
            log(f"  WARN  could not record stage '{stage}' on {job_name}: {exc}")

    def _cleanup_staging(self, cfg: ForgeConfig, p: dict) -> None:
        """Remove only this pass's own staging files (never job files)."""
        name = _s(p, "name")
        code = _s(p, "action_code").lower()
        if not PASS_NAME_RE.match(name) or not ACTION_CODE_RE.match(code):
            return
        prefix = name + "__"
        own_files = (f"{name}.done", f"{name}.error",
                     f"{name}.job.json", f"{name}.report.json")
        targets = []
        in_dir = cfg.inbox / code
        out_dir = cfg.outbox / code
        for directory in (in_dir, out_dir):
            if not directory.is_dir():
                continue
            try:
                entries = list(directory.iterdir())
            except OSError as exc:
                log(f"  WARN  could not list Forge staging {directory}: {exc}")
                continue
            for entry in entries:
                if not entry.is_file():
                    continue
                if entry.name.startswith(prefix) or entry.name in own_files:
                    targets.append(entry)
        for entry in targets:
            try:
                entry.unlink()
            except OSError as exc:
                log(f"  WARN  could not remove Forge staging file {entry}: {exc}")


# --------------------------------------------------------------------------- CLI


def _env(name: str, required: bool = True, default: str = "") -> str:
    val = (os.getenv(name) or default).strip()
    if required and not val:
        raise SystemExit(f"missing required environment variable: {name}")
    return val


_running = True


def _set_stopped() -> None:
    global _running
    _running = False


def main() -> int:
    once = "--once" in sys.argv
    check = "--check" in sys.argv

    try:
        signal.signal(signal.SIGTERM, lambda *_: _set_stopped())
        signal.signal(signal.SIGINT, lambda *_: _set_stopped())
    except (ValueError, OSError):
        pass

    load_config_file()
    try:
        base = _env("ERPNEXT_URL")
        key = _env("ERPNEXT_API_KEY")
        secret = _env("ERPNEXT_API_SECRET")
    except SystemExit as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 2

    env_root = None
    raw_root = (os.getenv("FORGE_ROOT") or "").strip()
    if raw_root:
        try:
            env_root = safe_root(raw_root)
        except RuleError as exc:
            print(f"CONFIG ERROR: {exc}", file=sys.stderr)
            return 2
    env_inbox = (os.getenv("FORGE_INBOX") or "").strip() or None
    env_outbox = (os.getenv("FORGE_OUTBOX") or "").strip() or None

    erp = Erp(base, key, secret)
    proc = ForgeProcessor(erp, env_root=env_root, env_inbox=env_inbox,
                          env_outbox=env_outbox)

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
            settings = erp.get_settings() or {}
        except ErpError as exc:
            print(f"Settings FAILED: {exc}", file=sys.stderr)
            return 2
        print(f"Forge enabled: {_truthy(settings.get('forge_enabled'))}")
        for k in ("forge_station", "forge_inbox", "forge_outbox", "forge_poll_seconds",
                  "forge_timeout_minutes", "forge_stable_seconds", "forge_max_parallel"):
            print(f"  {k:24} = {settings.get(k)!r}")
        try:
            cfg = ForgeConfig.load(settings, env_root=env_root,
                                   env_inbox=env_inbox, env_outbox=env_outbox)
        except (ForgeConfigError, RuleError) as exc:
            print(f"\nCONFIG ERROR : {exc}", file=sys.stderr)
            if not _truthy(settings.get("forge_enabled")):
                print("Forge is disabled right now; fix the settings above before enabling it.",
                      file=sys.stderr)
            return 2
        print(f"\nOutput root  : {cfg.root}")
        print(f"Inbox        : {cfg.inbox}")
        print(f"Outbox       : {cfg.outbox}")
        active_actions = sum(1 for a in cfg.actions.values() if a.active)
        print(f"Actions      : {len(cfg.actions)} ({active_actions} active)")
        for a in cfg.actions.values():
            print(f"  - {a.code:12} {a.label!r} active={a.active} suffix={a.output_suffix!r} "
                  f"result={a.result_state} workflow={a.engine_workflow!r}")
        try:
            queued = proc._list_passes([STATUS_QUEUED], limit=20)
            active = proc._list_passes(ACTIVE_STATUSES, limit=20)
            print(f"\nForge Pass queue: {len(queued)} queued, {len(active)} active")
        except ErpError as exc:
            print(f"Cannot list Forge Pass: {exc}", file=sys.stderr)
            return 2
        if not cfg.enabled:
            print("\nForge is disabled in Gravure Settings; configuration is valid but "
                  "the worker will idle.")
        elif active_actions == 0:
            print("\nWARN: Forge is enabled but no active Forge action is configured; "
                  "queued passes will fail.")
        return 0

    if once:
        try:
            print(f"poll: {proc.poll_once()}")
            return 0
        except (ForgeConfigError, RuleError) as exc:
            print(f"CONFIG ERROR: {exc}", file=sys.stderr)
            return 2
        except ErpError as exc:
            print(f"ERP ERROR: {exc}", file=sys.stderr)
            return 2

    log(f"Forge worker {FORGE_VERSION} started (worker id {proc.worker_id})")
    while _running:
        try:
            proc.poll_once()
        except (ForgeConfigError, RuleError) as exc:
            log(f"CONFIG ERROR: {exc}")
            proc.heartbeat(error=str(exc), force=True)
        except ErpError as exc:
            log(f"ERP error, will retry: {exc}")
            proc.heartbeat(error=str(exc), force=True)
        except Exception as exc:
            log(f"unexpected Forge error, will retry: {exc!r}")
            proc.heartbeat(error=repr(exc), force=True)
        seconds = max(1, int(getattr(proc, "poll_seconds", 5) or 5))
        for _ in range(seconds):
            if not _running:
                break
            time.sleep(1)
    log("Forge worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
