"""Folder rule for a Sales Order number — single source of truth for the worker.

This is a verbatim port of the rule in ``agent/main.py`` (build_folder_path,
parse_so_number, clean_segment, safe_root, assert_inside, ensure_job_dirs).
It is duplicated rather than imported because the worker container ships only
this directory and must not drag in FastAPI.

``scripts/check_worker_parity.py`` asserts the two implementations agree on
every sample and edge case. If they ever diverge, that check fails.

The path is a pure function of (Sales Order, customer). No dates are taken
from the clock, so re-running a job can never land in a different month.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

DEFAULT_ROOT_NAME = "KGAUTOMATION"
JOB_SUBDIRS = ("Artpro Approved", "Kreativ Files", "Customer Files", "JPG")

# KG2627070283  ->  KG | 2627 | 07 | 0283
SO_PATTERN = re.compile(
    r"^(?P<prefix>[A-Z]{2})(?P<fy>\d{4})(?P<month>\d{2})(?P<serial>\d{4,})$"
)
MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


class RuleError(ValueError):
    """A value could not be turned into a folder without guessing."""


def allowed_root_name() -> str:
    return os.getenv("ALLOWED_ROOT_NAME", DEFAULT_ROOT_NAME).strip().upper()


def _leaf_name(raw: str) -> str:
    """Last path component, treating / and \\ as separators."""
    s = str(raw).strip().replace("\\", "/").rstrip("/")
    if "/" not in s:
        return s
    return s.rsplit("/", 1)[-1]


def safe_root(root: str, allowed_name: str | None = None) -> Path:
    """Validate the output root. Raises instead of guessing.

    ``allowed_name`` overrides the environment default, so the expected folder
    name can come from ERPNext (Gravure Settings) rather than a container env
    variable.
    """
    raw = str(root or "").strip().strip('"')
    if not raw:
        raise RuleError("Output root is empty")
    leaf = _leaf_name(raw)
    want = (allowed_name or allowed_root_name()).strip().upper()
    if leaf.upper() != want:
        raise RuleError(
            f"Refusing to write: output root '{raw}' must be a folder named "
            f"'{want}' (got '{leaf}'). The worker never writes outside that folder."
        )
    return Path(raw).expanduser()


def _erp_posix_to_unc(raw: str, root: Path) -> Path | None:
    r"""Convert an ERP POSIX path (/share/KGAUTOMATION/...) to a UNC path
    comparable with the given root.

    ERP stores job_folder as POSIX (/share/KGAUTOMATION/...). On Windows that
    resolves to C:\share\KGAUTOMATION\... which does not match the UNC root
    (\\host\KGAUTOMATION\). Convert /share/KGAUTOMATION/... to
    \\<host>\KGAUTOMATION\... using the host from root.
    """
    s = str(raw)
    if not s.startswith("/share/KGAUTOMATION/"):
        return None
    root_str = str(root)
    if not root_str.startswith("\\\\"):
        return None
    unc_parts = root_str.strip("\\").split("\\", 1)
    if len(unc_parts) != 2:
        return None
    host = unc_parts[0]
    rest = s[len("/share/KGAUTOMATION/"):]
    unc_path = f"\\\\{host}\\KGAUTOMATION\\{rest}"
    return Path(unc_path)


def assert_inside(path: Path, root: Path) -> Path:
    """Fail closed if the path escapes the root (e.g. '..' in a customer name)."""
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        # ERP stores POSIX paths (/share/KGAUTOMATION/...). On Windows those
        # resolve to C:\share\... which doesn't match the UNC root. Try
        # converting before refusing.
        converted = _erp_posix_to_unc(path, root)
        if converted is not None:
            try:
                converted.resolve().relative_to(root.resolve())
                return path
            except ValueError:
                pass
        raise RuleError(f"Refusing to write outside the configured root: {path}")
    return path


def parse_so_number(so: str) -> dict:
    """Split a Sales Order number into folder segments. Refuses anything else."""
    s = (so or "").strip().upper()
    m = SO_PATTERN.match(s)
    if not m:
        raise RuleError(
            f"Sales Order '{so}' does not match the folder rule "
            f"(2 letters + 4 year digits + 2 month digits + serial, e.g. KG2627070283)"
        )
    month = int(m["month"])
    if not 1 <= month <= 12:
        raise RuleError(f"Sales Order '{s}': month digits '{m['month']}' are not 01-12")
    return {
        "so": s,
        "year_folder": m["fy"],
        "month_digits": m["month"],
        "month_name": MONTH_NAMES[month - 1],
    }


def clean_segment(value, what: str) -> str:
    """Make one path segment safe. Refuses to invent one if nothing is left."""
    raw = "" if value is None else str(value)
    cleaned = "".join(ch for ch in raw if ch not in '/\\:*?"<>|\t\r\n')
    cleaned = " ".join(cleaned.split())
    cleaned = cleaned.strip(" .")
    if not cleaned:
        raise RuleError(f"{what} is empty or not usable as a folder name (got {raw!r})")
    return cleaned


def build_folder_path(output_root: Path, so: str, customer: str, job_name: str) -> Path:
    """<root>/<year-folder>/<MonthName>/<Customer>/<JobName>/"""
    parsed = parse_so_number(so)
    cust = clean_segment(customer, "Customer")
    # Fallback to SO number if job_name is empty
    job_raw = job_name if job_name else parsed["so"]
    job = clean_segment(job_raw, "Job Name")
    folder = output_root / parsed["year_folder"] / parsed["month_name"] / cust / job
    return assert_inside(folder, output_root)


def ensure_job_dirs(job_dir: Path) -> list:
    """Create the job folder and its fixed subfolders. Never deletes anything.

    Returns the list of directories that did not exist before this call, so the
    caller can log exactly what it created instead of claiming a blanket 'done'.
    """
    created = []
    if not job_dir.exists():
        job_dir.mkdir(parents=True, exist_ok=True)
        created.append(str(job_dir))
    for sub in JOB_SUBDIRS:
        d = job_dir / sub
        if not d.exists():
            d.mkdir(exist_ok=True)
            created.append(str(d))
    return created
