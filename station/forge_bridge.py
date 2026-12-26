"""Forge station bridge.

The Automation Engine on this box runs as the ``BGSYSTEM`` service account.
The NAS only lets the local ``Administrator`` account into the staging share,
so the engine service account can neither read the staged file nor write the
result.  This bridge runs as ``Administrator`` and does the three things that
need NAS access:

1. it copies a staged file (and its job spec) from the NAS inbox into a local
   inbox that the engine service account can read,
2. it starts the FORGE Process workflow for that local copy,
3. it copies the result, the report and the done / error marker back into the
   NAS outbox, where the Forge worker picks them up.

The file names and the protocol are exactly the ones the worker and the
station script already use:

    <nas inbox>/<action>/<pass id>__<source file>     staged by the worker
    <nas inbox>/<action>/<pass id>.job.json            job spec of the pass
    <local inbox>/<action>/...                         copy for the engine
    <local outbox>/<action>/<pass id>__<name>.pdf      result of the station
    <local outbox>/<action>/<pass id>.report.json      prepress report
    <local outbox>/<action>/<pass id>.done | .error    marker
    <nas outbox>/<action>/...                          handed to the worker

Nothing is ever overwritten with different content, and the bridge only ever
touches files it copied itself.

Configuration lives in forge-bridge.json next to this file.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPT_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_ROOT / "forge-bridge.json"

try:  # the same builder the Forge worker uses
    from forge_job_spec import build_job_spec
except ImportError:  # pragma: no cover - only when the station is incomplete
    build_job_spec = None

try:  # read-only ERPNext access, used only as a fallback
    from forge_erp import ErpRead, ErpReadError
except ImportError:  # pragma: no cover
    ErpRead = None

    class ErpReadError(RuntimeError):
        pass

PASS_RE = re.compile(r"^(?P<pass>[A-Za-z]{2,4}-\d{4}-\d{6,})__(?P<name>.+)$")
ARTIFACT_RE = re.compile(r"^(?P<pass>[A-Za-z]{2,4}-\d{4}-\d{6,})")

# The station processes PDF and CDR only. Everything else in the inbox is a
# sidecar and is never launched as artwork.
ARTIFACT_SUFFIXES = (".pdf", ".cdr")
SIDECAR_SUFFIXES = (".job.json", ".ticket.xml")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_config(path: Path = CONFIG_PATH) -> dict:
    if not path.is_file():
        raise SystemExit(f"forge bridge configuration is missing: {path}")
    with path.open(encoding="utf-8") as handle:
        config = json.load(handle)
    if not config.get("enabled", True):
        raise SystemExit("forge bridge is disabled in the configuration")
    return config


class Bridge:
    def __init__(self, config: dict):
        self.config = config
        self.nas_inbox = Path(config["nas_inbox_root"])
        self.nas_outbox = Path(config["nas_outbox_root"])
        self.local_root = Path(config["local_root"])
        self.local_inbox = self.local_root / "inbox"
        self.local_outbox = self.local_root / "outbox"
        self.local_jobs = self.local_root / "jobs"
        # the prepress report of every pass is kept here: it holds the numbers
        # of the run (the boxes, the trap, the output intent, the findings
        # against the stylus), and the worker removes its copy from the
        # staging share when it is done
        self.local_reports = Path(config.get("reports_dir", str(self.local_root / "reports")))
        self.state_path = Path(config.get("state_file", str(self.local_root / "bridge-state.json")))
        self.log_path = Path(config.get("log_file", str(self.local_root / "bridge-events.jsonl")))
        self.poll_seconds = float(config.get("poll_seconds", 10))
        self.ae_host = str(config.get("ae_host", "127.0.0.1"))
        self.ae_ticket = str(config.get("ae_ticket", "swft/FORGE Process"))
        self.ae_ticket_by_action = {
            str(code).strip().lower(): str(ticket).strip()
            for code, ticket in (config.get("ae_ticket_by_action") or {}).items()
            if str(code).strip() and str(ticket).strip()
        }
        self.source_inventory_actions = {
            str(code).strip().lower()
            for code in (config.get("source_inventory_actions") or [])
            if str(code).strip()
        }
        self.ae_user = str(config.get("ae_user", ""))
        self.job_folder = str(config.get("job_folder", ""))
        self.java = str(config.get("java", ""))
        self.classpath = str(config.get("classpath", ""))
        self.launcher = str(config.get("launcher", "ForgeWorkflowLauncher"))
        self.launcher_timeout = float(config.get("launcher_timeout_seconds", 1800))
        self.max_attempts = int(config.get("max_attempts", 3))
        self.retry_seconds = float(config.get("retry_seconds", 60))
        self.result_timeout_seconds = float(config.get("result_timeout_seconds", 900))
        self.keep_local_files = bool(config.get("keep_local_files", False))
        fallback = config.get("erp_fallback") or {}
        self.erp_fallback_enabled = bool(
            fallback.get("enabled") and build_job_spec and ErpRead
        )
        self.erp_site = str(fallback.get("site") or "")
        self.erp_credentials = str(fallback.get("credentials_file") or "")
        self.erp_grace_seconds = float(fallback.get("grace_seconds") or 45)
        self._erp = None
        self.state: dict = {}
        self.running: dict = {}
        self.lock = threading.Lock()
        self._load_state()

    # ------------------------------------------------------------------ setup

    def prepare(self) -> None:
        for folder in (self.local_inbox, self.local_outbox, self.local_jobs):
            folder.mkdir(parents=True, exist_ok=True)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        # A bridge that was stopped while a launcher was still running has no
        # child process after the restart. Put those passes back in the queue;
        # a result marker that is already in the outbox is delivered first
        # (see deliver_ready), otherwise the pass is retried after the normal
        # retry delay.
        recovered = False
        for record in self.state.values():
            if isinstance(record, dict) and record.get("state") == "running":
                record["state"] = "staged"
                record["reason"] = "the bridge restarted while the Gravure Automation task was running"
                record["next_attempt"] = self.result_deadline(record).strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                )
                record["updated"] = now()
                recovered = True
        if recovered:
            self._save_state()

    def result_deadline(self, record: dict) -> datetime:
        """Latest time to wait for the done/error marker of a pass.

        The launcher can return while the station task is still running, so
        the marker has to be awaited for the configured result timeout before
        a pass is treated as failed or retried.
        """
        started = record.get("started")
        if started:
            try:
                base = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
                if base.tzinfo is None:
                    base = base.replace(tzinfo=timezone.utc)
                return base + timedelta(seconds=self.result_timeout_seconds)
            except ValueError:
                pass
        return datetime.now(timezone.utc) + timedelta(seconds=self.result_timeout_seconds)

    def _load_state(self) -> None:
        if self.state_path.is_file():
            try:
                with self.state_path.open(encoding="utf-8") as handle:
                    self.state = json.load(handle)
            except (OSError, ValueError):
                self.state = {}

    def _save_state(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(self.state, handle, indent=2, sort_keys=True)
        tmp.replace(self.state_path)

    def log(self, event: str, **data) -> None:
        record = {"timestamp": now(), "event": event}
        record.update(data)
        line = json.dumps(record, ensure_ascii=False)
        try:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass
        print(line, flush=True)

    # ------------------------------------------------------------- file rules

    def copy_verified(self, source: Path, target: Path) -> str:
        """Copies source to target.

        An existing target with the same content is accepted, a target with
        different content is never overwritten.
        """
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if target.stat().st_size == source.stat().st_size and sha256(target) == sha256(source):
                return "identical"
            raise FileExistsError(
                f"the target already holds different content: {target}"
            )
        self.check_free_space(source, target)
        # The staging copy is hidden and never carries the pass prefix, so the
        # Forge worker cannot mistake a half-written temp file for a finished
        # result while the rebuilt PDF is still being copied to the share.
        tmp = target.with_name(f".{target.name}.part")
        try:
            shutil.copy2(source, tmp)
            tmp.replace(target)
        except BaseException:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            raise
        return "copied"

    @staticmethod
    def check_free_space(source: Path, target: Path) -> None:
        """Refuse a copy that does not fit on the disk.

        A gigabyte artwork is copied in pieces, but it still needs its own
        size free on the station. The check keeps the station from filling
        up halfway through a copy.
        """
        try:
            size = source.stat().st_size
            folder = target.parent
            while not folder.exists() and folder.parent != folder:
                folder = folder.parent
            usage = shutil.disk_usage(folder)
        except OSError:
            return
        # the copy itself plus room for the file that is written next to it
        needed = int(size * 1.1) + 50 * 1024 * 1024
        if usage.free < needed:
            raise OSError(
                f"not enough free space to copy {size} bytes to {target}: "
                f"{usage.free} bytes free, {needed} bytes needed"
            )

    def write_json(self, target: Path, payload: dict) -> str:
        """Writes the bridge's own scratch file (a job spec it built itself).

        An identical file is left alone, a different one is replaced, because
        this file only ever belongs to the bridge.
        """
        text = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True)
        if target.is_file():
            try:
                if target.read_text(encoding="utf-8") == text:
                    return "identical"
            except OSError:
                pass
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
        return "written"

    # ------------------------------------------------------- ERPNext fallback

    def erp_client(self):
        """A read-only ERPNext client, created on first use.

        The credentials are read at run time from the worker's own file on the
        NAS and are never copied onto this box, logged or committed.
        """
        if self._erp is None:
            if not self.erp_credentials:
                raise ErpReadError(
                    "no credential file is configured for the ERPNext fallback"
                )
            self._erp = ErpRead.from_file(self.erp_site, self.erp_credentials)
        return self._erp

    def ticket_for_action(self, action: str) -> str:
        """The workflow ticket for an action; the default when unmapped."""
        return self.ae_ticket_by_action.get(str(action).lower(), self.ae_ticket)

    def write_source_inventory(self, action: str, pass_id: str,
                               local_file: Path, target_dir: Path) -> Path | None:
        """Writes the pre-transform colour-space inventory of a staged PDF.

        Only actions listed in ``source_inventory_actions`` need it. The
        analyser reads object metadata only and never loads the PDF stream
        payloads, so this is cheap even for a gigabyte artwork.
        """
        if str(action).lower() not in self.source_inventory_actions:
            return None
        try:
            from forge_separation_check import build_inventory
        except Exception as error:  # pragma: no cover - deployment guard
            payload = {
                "version": 1,
                "tool": "forge-separation",
                "ok": False,
                "source": str(local_file),
                "error": f"the source inventory helper is missing: {error}",
            }
        else:
            try:
                payload = build_inventory(local_file)
            except Exception as error:  # pragma: no cover - defensive guard
                payload = {
                    "version": 1,
                    "tool": "forge-separation",
                    "ok": False,
                    "source": str(local_file),
                    "error": f"the source inventory could not be built: {error}",
                }
        target = target_dir / f"{pass_id}.source.json"
        state = self.write_json(target, payload)
        self.log(
            "source-inventory",
            pass_id=pass_id,
            action=action,
            file=target.name,
            state=state,
            ok=bool(payload.get("ok")),
            pages=payload.get("pages"),
            source_sha256=payload.get("source_sha256"),
        )
        return target

    def build_spec(self, pass_id: str, action: str, staged: Path) -> dict:
        """Builds the job spec of a pass whose worker did not write one.

        This only happens while the worker container still runs an older build.
        The values are read from ERPNext, never guessed.
        """
        erp = self.erp_client()
        doc = erp.pass_doc(pass_id)
        if not doc:
            raise ErpReadError(f"the Forge Pass {pass_id} does not exist in ERPNext")
        job_name = str(doc.get("job") or "")
        if not job_name:
            raise ErpReadError(f"the Forge Pass {pass_id} has no job")
        job = erp.job_doc(job_name)
        if not job:
            raise ErpReadError(f"the job {job_name} cannot be read from ERPNext")
        action_row = erp.action(action) or {}
        filename = str(doc.get("source_filename") or "")
        if not filename and "__" in staged.name:
            filename = staged.name.split("__", 1)[1]
        source_sha = str(doc.get("source_sha256") or "")
        if not source_sha:
            source_sha = sha256(staged)
        source_size = int(doc.get("source_size") or 0) or staged.stat().st_size
        return build_job_spec(
            pass_id=pass_id,
            action_code=action,
            action_label=str(doc.get("action_label") or action_row.get("label") or action),
            output_suffix=str(action_row.get("output_suffix") or ""),
            result_state=str(action_row.get("result_state") or "Converted"),
            job=dict(job, name=job_name),
            filename=filename,
            sha256=source_sha,
            size=source_size,
            generated_on=str(doc.get("modified") or doc.get("creation") or ""),
        )

    # ----------------------------------------------------------------- intake

    def staged_files(self) -> list:
        """Every staged file in the NAS inbox that the bridge does not know."""
        found = []
        if not self.nas_inbox.is_dir():
            return found
        for action_dir in sorted(p for p in self.nas_inbox.iterdir() if p.is_dir()):
            for item in sorted(action_dir.iterdir()):
                if not item.is_file():
                    continue
                if item.name.endswith(SIDECAR_SUFFIXES):
                    # a sidecar belongs to its pass, it is not artwork
                    continue
                match = PASS_RE.match(item.name)
                if not match:
                    continue
                if not item.name.lower().endswith(ARTIFACT_SUFFIXES):
                    # the station only processes PDF and CDR; anything else in
                    # the inbox is not artwork
                    continue
                pass_id = match.group("pass")
                if pass_id in self.state:
                    continue
                sidecars = self.pass_sidecars(action_dir, pass_id)
                if any(s.name.endswith(".job.json") for s in sidecars):
                    found.append((action_dir.name, pass_id, item, sidecars))
                    continue
                if not self.erp_fallback_enabled:
                    # the worker writes the spec right after the file, so this
                    # pass is not ready yet
                    continue
                try:
                    age = time.time() - item.stat().st_mtime
                except OSError:
                    continue
                if age < self.erp_grace_seconds:
                    # give the worker time to write its own spec
                    continue
                found.append((action_dir.name, pass_id, item, sidecars))
        return found

    @staticmethod
    def pass_sidecars(action_dir: Path, pass_id: str) -> list:
        """The sidecar files of a pass: the job spec and the parameter ticket."""
        found = []
        for name in (f"{pass_id}.job.json", f"{pass_id}__ticket.xml"):
            candidate = action_dir / name
            if candidate.is_file():
                found.append(candidate)
        return found

    def intake(self) -> None:
        for action, pass_id, staged, sidecars in self.staged_files():
            target_dir = self.local_inbox / action
            target_dir.mkdir(parents=True, exist_ok=True)
            local_file = target_dir / staged.name
            local_spec = target_dir / f"{pass_id}.job.json"
            try:
                self.copy_verified(staged, local_file)
                has_spec = False
                for sidecar in sidecars:
                    self.copy_verified(sidecar, target_dir / sidecar.name)
                    if sidecar.name.endswith(".job.json"):
                        has_spec = True
                if not has_spec:
                    # the worker runs an older build and writes no spec, so the
                    # bridge reads the job from ERPNext itself (read only)
                    self.write_json(local_spec, self.build_spec(pass_id, action, staged))
                self.write_source_inventory(action, pass_id, local_file, target_dir)
            except (OSError, FileExistsError, ErpReadError) as error:
                self.log("intake-failed", pass_id=pass_id, action=action, reason=str(error))
                try:
                    if local_file.is_file() and not local_spec.is_file():
                        local_file.unlink()
                except OSError:
                    pass
                continue
            self.state[pass_id] = {
                "pass_id": pass_id,
                "action": action,
                "source": staged.name,
                "state": "staged",
                "updated": now(),
            }
            self.log("intake", pass_id=pass_id, action=action, file=staged.name,
                     sidecars=[s.name for s in sidecars] or "built from ERPNext")
            self._save_state()

    # ------------------------------------------------------------------ launch

    def launch(self) -> None:
        for pass_id, record in list(self.state.items()):
            if record.get("state") != "staged":
                continue
            wait_until = record.get("next_attempt")
            if wait_until:
                try:
                    if datetime.now(timezone.utc) < datetime.fromisoformat(wait_until):
                        continue
                except ValueError:
                    pass
            action = record["action"]
            if self.collect_output(action, pass_id) is not None:
                # The station finished while the pass was waiting for its
                # result; deliver it instead of launching it again.
                self.deliver(pass_id, record)
                continue
            if int(record.get("attempts", 0)) >= self.max_attempts:
                # Every allowed attempt has run and its result timeout passed
                # without a marker: record the failure instead of launching
                # another task for the same pass.
                self.deliver(pass_id, record)
                continue
            local_file = self.local_inbox / action / record["source"]
            if not local_file.is_file():
                self.log("launch-skipped", pass_id=pass_id, reason="the local copy is gone")
                record["state"] = "lost"
                record["updated"] = now()
                continue
            ticket = self.ticket_for_action(action)
            command = [
                self.java,
                "-cp",
                self.classpath,
                self.launcher,
                self.ae_host,
                ticket,
                str(local_file),
            ]
            if self.ae_user:
                command.append(self.ae_user)
            if self.job_folder:
                command.append(self.job_folder)
            try:
                process = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
            except OSError as error:
                self.log("launch-failed", pass_id=pass_id, reason=str(error))
                record["state"] = "error"
                record["reason"] = f"the workflow could not be started: {error}"
                record["updated"] = now()
                continue
            self.running[pass_id] = process
            record["state"] = "running"
            record["started"] = now()
            record["attempts"] = int(record.get("attempts", 0)) + 1
            record.pop("reason", None)
            record["updated"] = now()
            self.log("launch", pass_id=pass_id, action=action, file=record["source"],
                     ticket=ticket)
            self._save_state()

    # ---------------------------------------------------------------- delivery

    def collect_output(self, action: str, pass_id: str) -> Path | None:
        out_dir = self.local_outbox / action
        if not out_dir.is_dir():
            return None
        for marker in (out_dir / f"{pass_id}.done", out_dir / f"{pass_id}.error"):
            if marker.is_file():
                return marker
        return None

    def deliver(self, pass_id: str, record: dict) -> None:
        action = record["action"]
        out_dir = self.local_outbox / action
        nas_dir = self.nas_outbox / action
        marker = self.collect_output(action, pass_id)
        if marker is None:
            reason = (
                "the Gravure Automation task did not produce a result within "
                f"{int(self.result_timeout_seconds // 60)} minute(s); "
                "the station script did not write a done or error marker"
            )
            now_dt = datetime.now(timezone.utc)
            deadline = self.result_deadline(record)
            previous_state = record.get("state")
            if now_dt < deadline:
                # The launcher returns when it has handed the task over; the
                # station script keeps running and writes the marker later.
                # Keep checking for it on every poll instead of launching a
                # duplicate task while the first one is still working.
                record["state"] = "staged"
                record["next_attempt"] = deadline.strftime("%Y-%m-%dT%H:%M:%SZ")
                record["updated"] = now()
                if previous_state == "running":
                    self.log("waiting", pass_id=pass_id,
                             timeout_seconds=int(self.result_timeout_seconds),
                             next_attempt=record["next_attempt"])
                self._save_state()
                return
            attempts = int(record.get("attempts", 1))
            if attempts < self.max_attempts:
                # the task itself failed, the file may still be fine
                retry_at = datetime.now(timezone.utc).timestamp() + self.retry_seconds
                record["state"] = "staged"
                record["reason"] = reason
                record["next_attempt"] = datetime.fromtimestamp(
                    retry_at, tz=timezone.utc
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
                record["updated"] = now()
                self.log("retry", pass_id=pass_id, attempt=attempts, reason=reason,
                         next_attempt=record["next_attempt"])
                self._save_state()
                return
            try:
                nas_dir.mkdir(parents=True, exist_ok=True)
                (nas_dir / f"{pass_id}.error").write_text(reason, encoding="utf-8")
            except OSError as error:
                self.log("error-marker-failed", pass_id=pass_id, reason=str(error))
            record["state"] = "failed"
            record["reason"] = reason
            record["updated"] = now()
            self.log("deliver-failed", pass_id=pass_id, reason=reason)
            self._save_state()
            self.cleanup(pass_id, record)
            return

        delivered = []
        marker_names = {f"{pass_id}.done", f"{pass_id}.error"}
        try:
            nas_dir.mkdir(parents=True, exist_ok=True)
            # Copy every result first and the completion marker last. The
            # worker treats the marker as "everything is ready"; it must never
            # appear on the share while an output is still being written.
            items = [
                item for item in out_dir.iterdir()
                if item.is_file()
                and (item.name.startswith(f"{pass_id}__") or (
                    ARTIFACT_RE.match(item.name)
                    and ARTIFACT_RE.match(item.name).group("pass") == pass_id
                ))
            ]
            for item in sorted(items, key=lambda p: (p.name in marker_names, p.name)):
                state = self.copy_verified(item, nas_dir / item.name)
                delivered.append({"file": item.name, "state": state})
        except (OSError, FileExistsError) as error:
            self.log("deliver-failed", pass_id=pass_id, reason=str(error))
            record["state"] = "error"
            record["reason"] = str(error)
            record["updated"] = now()
            self._save_state()
            return

        record["state"] = "delivered"
        record["marker"] = marker.name
        record["delivered"] = delivered
        record["updated"] = now()
        self.log("deliver", pass_id=pass_id, action=action, files=delivered, marker=marker.name)
        self._save_state()
        self.archive_report(pass_id, out_dir)
        if self.cleanup(pass_id, record):
            record["cleanup_done"] = True
            record["updated"] = now()
            self._save_state()

    def archive_report(self, pass_id: str, out_dir: Path) -> None:
        """Keeps the prepress report of the pass on the station.

        The report is the record of the run: the boxes of the output, the
        trap distance that was used, the output intent and every finding of
        the prepress (the repeat against the order, the bleed, the
        resolution, the lines that are thinner than the engraving stylus).
        It is a small text file, so it is kept for every pass.
        """
        source = out_dir / f"{pass_id}.report.json"
        if not source.is_file():
            return
        try:
            self.local_reports.mkdir(parents=True, exist_ok=True)
            target = self.local_reports / f"{pass_id}.report.json"
            if target.exists():
                if sha256(target) == sha256(source):
                    return
                target = self.local_reports / f"{pass_id}.{now().replace(':', '')}.report.json"
            shutil.copy2(source, target)
            self.log("report-archived", pass_id=pass_id, file=target.name)
        except OSError as error:
            self.log("report-archive-failed", pass_id=pass_id, reason=str(error))

    def cleanup(self, pass_id: str, record: dict) -> bool:
        """Removes this pass's local copies; returns False if anything is locked.

        Everything is tried per file, so one locked file does not stop the
        others. The caller retries on the next polls until nothing is left.
        """
        if self.keep_local_files:
            return True
        action = record.get("action", "")
        in_dir = self.local_inbox / action
        out_dir = self.local_outbox / action
        ok = True
        # everything the bridge copied for this pass: the artwork, the job spec
        # and the parameter ticket
        try:
            in_items = list(in_dir.iterdir()) if in_dir.is_dir() else []
        except OSError as error:
            in_items = []
            ok = False
            self.log("cleanup-failed", pass_id=pass_id, reason=str(error))
        for item in in_items:
            try:
                if not item.is_file():
                    continue
                if item.name in (f"{pass_id}.job.json", f"{pass_id}.source.json") or item.name.startswith(f"{pass_id}__"):
                    item.unlink()
            except OSError as error:
                ok = False
                self.log("cleanup-failed", pass_id=pass_id, file=item.name, reason=str(error))
        try:
            out_items = list(out_dir.iterdir()) if out_dir.is_dir() else []
        except OSError as error:
            out_items = []
            ok = False
            self.log("cleanup-failed", pass_id=pass_id, reason=str(error))
        for item in out_items:
            try:
                if not item.is_file():
                    continue
                match = ARTIFACT_RE.match(item.name)
                if item.name.startswith(f"{pass_id}__") or (
                    match and match.group("pass") == pass_id
                ):
                    item.unlink()
            except OSError as error:
                ok = False
                self.log("cleanup-failed", pass_id=pass_id, file=item.name, reason=str(error))
        return ok

    def deliver_ready(self) -> None:
        """Delivers passes whose result marker arrived while waiting to retry.

        A launcher can return before the workflow task has finished (for
        example on a cold start). The pass then waits for its retry, but the
        task may write its result marker in the meantime. Checking the marker
        on every poll avoids launching a second task for the same pass.
        """
        for pass_id, record in list(self.state.items()):
            if pass_id in self.running or not isinstance(record, dict):
                continue
            if record.get("state") != "staged":
                continue
            action = record.get("action") or ""
            if self.collect_output(action, pass_id) is not None:
                self.deliver(pass_id, record)

    def retry_cleanup(self) -> None:
        """Finishes local staging cleanup for delivered passes."""
        done = False
        for pass_id, record in list(self.state.items()):
            if not isinstance(record, dict):
                continue
            if record.get("state") != "delivered" or record.get("cleanup_done"):
                continue
            if self.cleanup(pass_id, record):
                record["cleanup_done"] = True
                record["updated"] = now()
                done = True
        if done:
            self._save_state()

    # ------------------------------------------------------------------- poll

    def poll(self) -> dict:
        with self.lock:
            self.intake()
            self.deliver_ready()
            self.launch()
            for pass_id, process in list(self.running.items()):
                code = process.poll()
                if code is None:
                    continue
                output = ""
                try:
                    if process.stdout:
                        output = process.stdout.read() or ""
                except (OSError, ValueError):
                    output = ""
                task_id = ""
                for line in output.splitlines():
                    if line.startswith("task id"):
                        task_id = line.split(":", 1)[1].strip()
                record = self.state.get(pass_id, {})
                record["task_id"] = task_id
                record["launcher_exit"] = code
                if output.strip():
                    record["launcher_output"] = output.strip()[-2000:]
                self.running.pop(pass_id, None)
                self.deliver(pass_id, record)
            self.retry_cleanup()
            return {
                "staged": len(self.staged_files()),
                "running": list(self.running),
                "passes": len(self.state),
            }

    # ------------------------------------------------------------------- main

    def serve(self) -> None:
        port = int(self.config.get("http_port", 8789))
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, payload: dict) -> None:
                body = json.dumps(payload, indent=2, default=str).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                if self.path.rstrip("/") in ("/status", ""):
                    self._send(200, {"state": bridge.state, "running": list(bridge.running)})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):  # noqa: N802
                if self.path.rstrip("/") == "/poll":
                    self._send(200, bridge.poll())
                else:
                    self._send(404, {"error": "not found"})

            def log_message(self, *args):  # keep the console readable
                return

        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError as error:
            # The status port is the single instance guard: a second bridge
            # would launch the same workflow twice.
            self.log("bridge-already-running", port=port, reason=str(error))
            raise SystemExit(0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.log("bridge-started", local_root=str(self.local_root),
                 nas_inbox=str(self.nas_inbox), nas_outbox=str(self.nas_outbox),
                 http_port=port)
        while True:
            try:
                self.poll()
            except Exception as error:  # keep the bridge alive
                self.log("poll-error", reason=str(error))
            time.sleep(self.poll_seconds)


def main() -> int:
    config = load_config()
    bridge = Bridge(config)
    bridge.prepare()
    if "--once" in sys.argv:
        result = bridge.poll()
        print(json.dumps(result, indent=2, default=str))
        return 0
    bridge.serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
