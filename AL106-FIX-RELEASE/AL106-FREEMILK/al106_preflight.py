#!/usr/bin/env python3
"""AL106 read-only preflight for AI TRADER V8.9.

This tool never starts, stops, installs or reconfigures a service, never calls an
exchange or paid API, never writes to AL104/AL105/source data, and never submits
an order. It reads existing files and read-only systemd/proc metadata. The only
optional write is a new, private report directory selected with --out.
"""

from __future__ import annotations

import argparse
import datetime as dt
import errno
import grp
import hashlib
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from collections import deque
from pathlib import Path, PurePosixPath
from typing import Any

SCRIPT_VERSION = "1.1.0"
SCHEMA = "al106-preflight-v1"
PYTHON_COMPAT_NOTE = (
    "Path.is_dir(follow_symlinks=...) / Path.is_file(follow_symlinks=...) "
    "were added in Python 3.13; this package uses lstat/stat checks instead."
)

EXPECTED_ZIP_NAME = "AL105-AUTONOMOUS-RESEARCH-ACTIVATION-READINESS.zip"
EXPECTED_ZIP_SHA256 = (
    "6693d90bfe288984ae68baef0249d0d49baccfbc17e6b9dd7c11d5065bd43884"
)
EXPECTED_MANIFEST_SHA256 = (
    "b61738c0ff11c8db8e63e3a03c5f8672e5ca94197592e2c0794007cbce85cc59"
)
MAIN_UNIT = "adaptive-v8-premium.service"
DEFAULT_DATA_PATH = "/var/lib/nobitex-shadow-v2"
EXPECTED_USER = "tradercodex"
EXPECTED_TESTS = 229

FIXED_FLAGS = {
    "REAL_TRADING": False,
    "REAL_ORDER": False,
    "EXECUTION_ALLOWED": False,
    "RESEARCH_ONLY": True,
    "PAID_API": False,
    "AUTO_APPLY": False,
    "PRODUCTION_MODIFIED": False,
    "LIVE_TRADING_ENABLED": False,
}

SKIP_DIRS = {
    ".git",
    ".cache",
    ".npm",
    ".local",
    ".config",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "snap",
}

PROCESS_RE = re.compile(
    r"(?i)(opencode|codex|al10[456]|adaptive|nobitex|paper.?runtime|shadow|"
    r"research|trader|rate.?guard)"
)
UNIT_RE = re.compile(
    r"(?i)(adaptive|al10[456]|research|nobitex|paper|shadow|rate.?guard|"
    r"opencode|codex|trader)"
)
MARKERS = (
    "V89_NATIVE_FUNNEL",
    "PILOT25_EVIDENCE",
    "stale_candles",
    "no_signal",
    "no_protective_geometry",
    "native_evidence",
    "recovery_lock",
)
SHA_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})[ \t]+\*?(.+?)[ \t]*$")
RAN_RE = re.compile(r"Ran\s+(\d+)\s+tests?\s+in\s+[0-9.]+s")
OK_RE = re.compile(r"(?m)^\s*OK(?:\s*\([^)]*\))?\s*$")
FAILED_RE = re.compile(r"(?m)^\s*FAILED(?:\s*\([^)]*\))?\s*$")
PAPER_KEYS = (
    "entries_enabled",
    "closed",
    "fees_usdt",
    "flat",
    "losses",
    "net_usdt",
    "open",
    "state",
    "wins",
)
RESEARCHER_KEYS = (
    "age_seconds",
    "eligible",
    "fresh",
    "hold_bars",
    "matched",
    "public_fetch_errors",
    "report_status",
    "state",
)


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso_utc(value: dt.datetime | None = None) -> str:
    stamp = value or utc_now()
    return stamp.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def parse_iso_utc(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        stamp = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.astimezone(dt.timezone.utc)


def group_name(gid: int) -> str:
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)


def human_bytes(value: int | None) -> str:
    if value is None:
        return "unknown"
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024.0 or unit == "TiB":
            return f"{amount:.1f} {unit}"
        amount /= 1024.0
    return f"{amount:.1f} TiB"


def lstat_is_directory(path: Path) -> bool:
    """Return True only for a real directory; never follow a final-component symlink."""
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


def lstat_is_regular_file(path: Path) -> bool:
    """Return True only for a real regular file; never follow a final-component symlink."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def open_readonly_no_symlink(path: Path) -> tuple[int | None, dict[str, Any] | None]:
    """Open a final-component non-symlink read-only; fail closed on ELOOP."""
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        lst = path.lstat()
    except OSError as exc:
        return None, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if stat.S_ISLNK(lst.st_mode):
        return None, {"ok": False, "error": "symlink_not_read"}
    try:
        return os.open(path, flags | nofollow), None
    except OSError as exc:
        if exc.errno == getattr(errno, "ELOOP", None):
            return None, {"ok": False, "error": "symlink_not_read"}
        return None, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def normalize_member_name(name: str) -> str | None:
    """Return a safe relative POSIX member name, or None if traversal is possible."""
    if not isinstance(name, str) or not name.strip():
        return None
    candidate = name.replace("\\", "/").strip()
    if candidate.startswith("/") or re.match(r"^[A-Za-z]:", candidate):
        return None
    parts: list[str] = []
    for part in candidate.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path, max_bytes: int) -> dict[str, Any]:
    """Hash a regular file without following an unchecked symlink silently."""
    try:
        lst = path.lstat()
    except OSError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    is_symlink = stat.S_ISLNK(lst.st_mode)
    try:
        st = path.stat() if is_symlink else lst
    except OSError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if not stat.S_ISREG(st.st_mode):
        return {"ok": False, "error": "not_regular_file"}
    if st.st_size > max_bytes:
        return {
            "ok": False,
            "error": "file_exceeds_hash_budget",
            "bytes": st.st_size,
            "max_bytes": max_bytes,
        }
    digest = hashlib.sha256()
    total = 0
    try:
        if not is_symlink:
            fd, open_error = open_readonly_no_symlink(path)
            if fd is None:
                return open_error or {"ok": False, "error": "open_failed"}
            with os.fdopen(fd, "rb") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        return {
                            "ok": False,
                            "error": "file_exceeds_hash_budget",
                            "bytes": total,
                            "max_bytes": max_bytes,
                        }
                    digest.update(chunk)
        else:
            with path.open("rb") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        return {
                            "ok": False,
                            "error": "file_exceeds_hash_budget",
                            "bytes": total,
                            "max_bytes": max_bytes,
                        }
                    digest.update(chunk)
    except OSError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "ok": True,
        "sha256": digest.hexdigest(),
        "bytes": total,
        "is_symlink": is_symlink,
        "mode": stat.filemode(st.st_mode),
    }


def sha256_zip_member(
    archive: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int
) -> dict[str, Any]:
    if info.file_size > max_bytes:
        return {
            "ok": False,
            "error": "member_exceeds_hash_budget",
            "bytes": info.file_size,
            "max_bytes": max_bytes,
        }
    digest = hashlib.sha256()
    total = 0
    try:
        with archive.open(info, "r") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                digest.update(chunk)
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "sha256": digest.hexdigest(), "bytes": total}


def parse_sha256_manifest(text: str) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    invalid_lines: list[int] = []
    duplicates: list[str] = []
    unsafe: list[dict[str, Any]] = []
    seen: set[str] = set()
    manifest_lines = 0
    for line_number, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        manifest_lines += 1
        match = SHA_LINE_RE.match(line)
        if not match:
            invalid_lines.append(line_number)
            continue
        digest = match.group(1).lower()
        name = match.group(2).strip()
        normalized = normalize_member_name(name)
        if normalized is None:
            unsafe.append({"line": line_number, "name": name})
            continue
        if normalized in seen:
            duplicates.append(normalized)
        seen.add(normalized)
        entries.append({"line": line_number, "name": normalized, "sha256": digest})
    return {
        "manifest_lines": manifest_lines,
        "entries": entries,
        "invalid_lines": invalid_lines,
        "duplicates": duplicates,
        "unsafe": unsafe,
    }


def read_text_bounded(path: Path, max_bytes: int) -> dict[str, Any]:
    fd, open_error = open_readonly_no_symlink(path)
    if fd is None:
        return open_error or {"ok": False, "error": "open_failed"}
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return {"ok": False, "error": "not_regular_file"}
        if st.st_size > max_bytes:
            return {
                "ok": False,
                "error": "file_exceeds_read_budget",
                "bytes": st.st_size,
                "max_bytes": max_bytes,
            }
        with os.fdopen(fd, "rb") as handle:
            fd = None
            raw = handle.read(max_bytes + 1)
    except OSError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    if len(raw) > max_bytes:
        return {
            "ok": False,
            "error": "file_exceeds_read_budget",
            "bytes": len(raw),
            "max_bytes": max_bytes,
        }
    return {"ok": True, "text": raw.decode("utf-8", "replace"), "bytes": len(raw)}


def read_tail_text(path: Path, max_bytes: int) -> dict[str, Any]:
    fd, open_error = open_readonly_no_symlink(path)
    if fd is None:
        return open_error or {"ok": False, "error": "open_failed"}
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return {"ok": False, "error": "not_regular_file"}
        with os.fdopen(fd, "rb") as handle:
            fd = None
            size = st.st_size
            start = max(0, size - max_bytes)
            handle.seek(start)
            raw = handle.read(max_bytes)
    except OSError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    return {
        "ok": True,
        "text": raw.decode("utf-8", "replace"),
        "bytes_read": len(raw),
        "source_bytes": st.st_size,
        "truncated": st.st_size > len(raw),
    }


def walk_limited(
    root: Path,
    *,
    max_depth: int,
    max_entries: int,
    include_dirs: bool = False,
) -> tuple[list[Path], dict[str, Any]]:
    """Bounded, no-symlink-follow traversal. Returns paths and a small audit map."""
    paths: list[Path] = []
    errors: list[dict[str, str]] = []
    seen = 0
    truncated = False
    queue: deque[tuple[Path, int]] = deque([(root, 0)])
    while queue and not truncated:
        directory, depth = queue.popleft()
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda item: item.name.lower())
        except OSError as exc:
            errors.append({"path": str(directory), "error": f"{type(exc).__name__}: {exc}"})
            continue
        for entry in entries:
            if seen >= max_entries:
                truncated = True
                break
            seen += 1
            path = Path(entry.path)
            try:
                if entry.is_symlink():
                    paths.append(path)
                elif entry.is_dir(follow_symlinks=False):
                    if include_dirs:
                        paths.append(path)
                    if depth < max_depth and entry.name not in SKIP_DIRS:
                        queue.append((path, depth + 1))
                elif entry.is_file(follow_symlinks=False):
                    paths.append(path)
            except OSError as exc:
                errors.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
    return paths, {
        "root": str(root),
        "entries_seen": seen,
        "truncated": truncated,
        "errors": errors,
    }


def verify_manifest_against_zip(
    archive: zipfile.ZipFile,
    manifest_text: str,
    names: dict[str, list[zipfile.ZipInfo]],
    *,
    max_total_bytes: int,
) -> dict[str, Any]:
    parsed = parse_sha256_manifest(manifest_text)
    checked = 0
    checked_bytes = 0
    missing: list[str] = []
    mismatches: list[str] = []
    unsafe: list[str] = []
    truncated = False
    duplicate_members: list[str] = []
    for entry in parsed["entries"]:
        name = entry["name"]
        infos = names.get(name, [])
        if not infos:
            missing.append(name)
            continue
        if len(infos) != 1:
            duplicate_members.append(name)
            continue
        info = infos[0]
        if info.is_dir():
            missing.append(name)
            continue
        budget_left = max_total_bytes - checked_bytes
        if budget_left <= 0 or info.file_size > budget_left:
            truncated = True
            break
        digest = sha256_zip_member(archive, info, budget_left)
        if not digest.get("ok"):
            mismatches.append(name)
            continue
        checked += 1
        checked_bytes += int(digest.get("bytes", 0))
        if digest["sha256"].lower() != entry["sha256"].lower():
            mismatches.append(name)
    return {
        "source": "zip_entry",
        "parseable": parsed["manifest_lines"] > 0 and not parsed["invalid_lines"],
        "manifest_lines": parsed["manifest_lines"],
        "entries_checked": checked,
        "checked_bytes": checked_bytes,
        "missing": missing,
        "mismatches": mismatches,
        "unsafe": unsafe + [item["name"] for item in parsed["unsafe"]],
        "duplicate_members": duplicate_members,
        "duplicates_in_manifest": parsed["duplicates"],
        "invalid_lines": parsed["invalid_lines"],
        "truncated": truncated,
    }


def verify_manifest_against_files(
    manifest_path: Path, manifest_text: str, *, max_total_bytes: int
) -> dict[str, Any]:
    parsed = parse_sha256_manifest(manifest_text)
    checked = 0
    checked_bytes = 0
    missing: list[str] = []
    mismatches: list[str] = []
    unsafe: list[str] = []
    truncated = False
    base = manifest_path.parent
    for entry in parsed["entries"]:
        name = entry["name"]
        target = base / name
        try:
            target_lstat = target.lstat()
        except OSError:
            missing.append(name)
            continue
        if stat.S_ISLNK(target_lstat.st_mode) or not stat.S_ISREG(target_lstat.st_mode):
            unsafe.append(name)
            continue
        try:
            target.resolve(strict=True).relative_to(base.resolve(strict=True))
        except (OSError, ValueError):
            unsafe.append(name)
            continue
        budget_left = max_total_bytes - checked_bytes
        if budget_left <= 0 or target_lstat.st_size > budget_left:
            truncated = True
            break
        digest = sha256_file(target, budget_left)
        if not digest.get("ok"):
            mismatches.append(name)
            continue
        checked += 1
        checked_bytes += int(digest.get("bytes", 0))
        if digest["sha256"].lower() != entry["sha256"].lower():
            mismatches.append(name)
    return {
        "source": "filesystem",
        "manifest": str(manifest_path),
        "parseable": parsed["manifest_lines"] > 0 and not parsed["invalid_lines"],
        "manifest_lines": parsed["manifest_lines"],
        "entries_checked": checked,
        "checked_bytes": checked_bytes,
        "missing": missing,
        "mismatches": mismatches,
        "unsafe": unsafe + [item["name"] for item in parsed["unsafe"]],
        "duplicates_in_manifest": parsed["duplicates"],
        "invalid_lines": parsed["invalid_lines"],
        "truncated": truncated,
    }


def inspect_zip(
    path: Path,
    *,
    expected_manifest_sha256: str,
    max_member_bytes: int,
    max_manifest_total_bytes: int,
    max_test_log_member_bytes: int = 4 * 1024 * 1024,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "path": str(path),
        "ok": False,
        "is_symlink": False,
        "bytes": None,
        "entries": 0,
        "total_uncompressed_bytes": 0,
        "unsafe_entries": [],
        "symlink_entries": [],
        "duplicate_names": [],
        "encrypted_entries": [],
        "testzip_bad_entry": None,
        "bad_zip": None,
        "manifest_matches": [],
        "manifest_verification": [],
        "zip_test_logs": [],
    }
    try:
        lst = path.lstat()
    except OSError as exc:
        result["bad_zip"] = f"{type(exc).__name__}: {exc}"
        return result
    result["is_symlink"] = stat.S_ISLNK(lst.st_mode)
    try:
        st = path.stat() if result["is_symlink"] else lst
    except OSError as exc:
        result["bad_zip"] = f"{type(exc).__name__}: {exc}"
        return result
    if not stat.S_ISREG(st.st_mode):
        result["bad_zip"] = "not_regular_file"
        return result
    result["bytes"] = st.st_size
    try:
        with zipfile.ZipFile(path, "r") as archive:
            infos = archive.infolist()
            result["entries"] = len(infos)
            names: dict[str, list[zipfile.ZipInfo]] = {}
            for info in infos:
                normalized = normalize_member_name(info.filename)
                if normalized is None:
                    result["unsafe_entries"].append(info.filename)
                else:
                    names.setdefault(normalized, []).append(info)
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    result["symlink_entries"].append(info.filename)
                if info.flag_bits & 0x1:
                    result["encrypted_entries"].append(info.filename)
                result["total_uncompressed_bytes"] += max(0, info.file_size)
            result["duplicate_names"] = sorted(
                name for name, grouped in names.items() if len(grouped) > 1
            )
            try:
                result["testzip_bad_entry"] = archive.testzip()
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                result["bad_zip"] = f"{type(exc).__name__}: {exc}"
                return result
            for info in infos:
                if info.is_dir():
                    continue
                base_name = PurePosixPath(info.filename).name.lower()
                is_manifest_candidate = "manifest" in base_name or base_name in {
                    "sha256sums",
                    "sha256sums.txt",
                }
                if is_manifest_candidate and info.file_size <= 2 * 1024 * 1024:
                    try:
                        raw = archive.read(info)
                    except (OSError, RuntimeError, zipfile.BadZipFile):
                        continue
                    digest = sha256_bytes(raw)
                    if digest == expected_manifest_sha256.lower():
                        text = raw.decode("utf-8", "replace")
                        result["manifest_matches"].append(
                            {
                                "source": "zip_entry",
                                "entry": info.filename,
                                "sha256": digest,
                                "bytes": len(raw),
                            }
                        )
                        verification = verify_manifest_against_zip(
                            archive,
                            text,
                            names,
                            max_total_bytes=max_manifest_total_bytes,
                        )
                        verification["entry"] = info.filename
                        result["manifest_verification"].append(verification)
                if (
                    "test" in base_name
                    and (base_name.endswith(".log") or base_name.endswith(".txt"))
                    and info.file_size <= max_test_log_member_bytes
                ):
                    try:
                        raw = archive.read(info)
                    except (OSError, RuntimeError, zipfile.BadZipFile):
                        continue
                    parsed = parse_test_log_tail(raw.decode("utf-8", "replace"))
                    if parsed:
                        result["zip_test_logs"].append(
                            {"entry": info.filename, **parsed}
                        )
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        result["bad_zip"] = f"{type(exc).__name__}: {exc}"
        return result
    result["ok"] = (
        result["bad_zip"] is None
        and result["testzip_bad_entry"] is None
        and result["entries"] > 0
        and not result["unsafe_entries"]
        and not result["duplicate_names"]
        and not result["encrypted_entries"]
    )
    return result


def parse_test_log_tail(text: str) -> dict[str, Any] | None:
    matches = list(RAN_RE.finditer(text))
    if not matches:
        return None
    last = matches[-1]
    after = text[last.end() :]
    return {
        "tests": int(last.group(1)),
        "ok": bool(OK_RE.search(after)) and not bool(FAILED_RE.search(after)),
        "failed": bool(FAILED_RE.search(after)),
    }


def parse_systemctl_show(text: str) -> dict[str, str]:
    properties: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key:
            properties[key.strip()] = value.strip()
    return properties


def run_cmd(
    argv: list[str], *, timeout: int = 20, max_output: int = 512 * 1024
) -> dict[str, Any]:
    env = os.environ.copy()
    env.update(
        {
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "SYSTEMD_PAGER": "cat",
            "SYSTEMD_COLORS": "0",
            "PAGER": "cat",
        }
    )
    try:
        completed = subprocess.run(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout", "argv0": argv[0] if argv else None}
    except OSError as exc:
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "argv0": argv[0] if argv else None,
        }
    stdout = completed.stdout[:max_output].decode("utf-8", "replace")
    stderr = completed.stderr[:max_output].decode("utf-8", "replace")
    return {
        "ok": completed.returncode == 0,
        "returncode": completed.returncode,
        "stdout": stdout,
        "stdout_truncated": len(completed.stdout) > max_output,
        "stderr": stderr,
        "stderr_truncated": len(completed.stderr) > max_output,
    }


def systemd_summary(unit_name: str, timeout: int = 20) -> dict[str, Any]:
    result: dict[str, Any] = {
        "available": bool(shutil.which("systemctl")),
        "main_unit": unit_name,
        "main": None,
        "units": [],
        "timers": [],
        "journal": None,
        "errors": [],
    }
    if not result["available"]:
        result["errors"].append("systemctl_not_found")
        return result
    properties = [
        "LoadState",
        "ActiveState",
        "SubState",
        "UnitFileState",
        "MainPID",
        "ExecMainStartTimestamp",
        "ActiveEnterTimestamp",
        "FragmentPath",
    ]
    show = run_cmd(
        ["systemctl", "show", unit_name, "--no-pager"]
        + [item for prop in properties for item in ("-p", prop)],
        timeout=timeout,
    )
    if show.get("stdout"):
        result["main"] = parse_systemctl_show(show["stdout"])
    if not show.get("ok"):
        result["errors"].append(f"systemctl_show_failed:{show.get('returncode')}")
    services = run_cmd(
        [
            "systemctl",
            "list-units",
            "--all",
            "--type=service",
            "--no-pager",
            "--plain",
            "--no-legend",
        ],
        timeout=timeout,
    )
    if services.get("stdout"):
        for line in services["stdout"].splitlines():
            fields = line.split()
            if not fields:
                continue
            unit = fields[0]
            if UNIT_RE.search(unit) and unit not in {
                item["unit"] for item in result["units"]
            }:
                result["units"].append(
                    {
                        "unit": unit,
                        "load": fields[1] if len(fields) > 1 else None,
                        "active": fields[2] if len(fields) > 2 else None,
                        "sub": fields[3] if len(fields) > 3 else None,
                    }
                )
    elif not services.get("ok"):
        result["errors"].append(f"systemctl_list_units_failed:{services.get('returncode')}")
    timer_list = run_cmd(
        [
            "systemctl",
            "list-timers",
            "--all",
            "--no-pager",
            "--plain",
            "--no-legend",
        ],
        timeout=timeout,
    )
    if timer_list.get("stdout"):
        for line in timer_list["stdout"].splitlines():
            found = re.findall(r"([A-Za-z0-9_.@-]+\.timer)", line)
            for timer in found:
                if timer not in result["timers"]:
                    result["timers"].append(timer)
    elif not timer_list.get("ok"):
        result["errors"].append(f"systemctl_list_timers_failed:{timer_list.get('returncode')}")
    timer_details: list[dict[str, str]] = []
    for timer in result["timers"][:20]:
        timer_show = run_cmd(
            [
                "systemctl",
                "show",
                timer,
                "--no-pager",
                "-p",
                "LoadState",
                "-p",
                "ActiveState",
                "-p",
                "SubState",
                "-p",
                "LastTriggerUSec",
                "-p",
                "NextElapseUSecRealtime",
            ],
            timeout=timeout,
        )
        if timer_show.get("stdout"):
            timer_details.append({"unit": timer, **parse_systemctl_show(timer_show["stdout"])})
    result["timers"] = timer_details
    if shutil.which("journalctl"):
        journal = run_cmd(
            [
                "journalctl",
                "-u",
                unit_name,
                "--since",
                "30 minutes ago",
                "-n",
                "2000",
                "--no-pager",
                "-o",
                "cat",
            ],
            timeout=timeout,
            max_output=2 * 1024 * 1024,
        )
        counts = {marker: 0 for marker in MARKERS}
        if journal.get("stdout"):
            for marker in MARKERS:
                counts[marker] = journal["stdout"].count(marker)
        result["journal"] = {
            "available": bool(journal.get("ok")),
            "window_minutes": 30,
            "records_considered": 2000,
            "possibly_truncated": bool(journal.get("stdout_truncated")),
            "counts_are_log_mentions_not_trades": True,
            "marker_counts": counts,
            "error": journal.get("error"),
        }
    else:
        result["errors"].append("journalctl_not_found")
    return result


def process_scan(
    *, max_processes: int = 2000, max_output: int = 80
) -> dict[str, Any]:
    processes: list[dict[str, Any]] = []
    truncated = False
    scanned = 0
    current_pid = os.getpid()
    clk_tck = os.sysconf("SC_CLK_TCK")
    try:
        uptime_seconds = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        uptime_seconds = 0.0
    try:
        proc_entries = sorted(
            (item for item in os.scandir("/proc") if item.name.isdigit()),
            key=lambda item: int(item.name),
        )
    except OSError as exc:
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "processes": [],
            "truncated": False,
        }
    for entry in proc_entries:
        if scanned >= max_processes:
            truncated = True
            break
        scanned += 1
        pid = int(entry.name)
        if pid == current_pid:
            continue
        proc = Path(entry.path)
        try:
            comm = (proc / "comm").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        exe_name = ""
        try:
            exe_name = os.path.basename(os.readlink(proc / "exe"))
        except OSError:
            pass
        script_name = ""
        try:
            raw_cmdline = (proc / "cmdline").read_bytes()
            parts = [part for part in raw_cmdline.split(b"\0") if part]
            if len(parts) > 1:
                candidate = parts[1].decode("utf-8", "replace")
                if candidate and not candidate.startswith("-"):
                    script_name = os.path.basename(candidate)
        except OSError:
            pass
        cwd_name = ""
        try:
            cwd_name = os.path.basename(os.readlink(proc / "cwd"))
        except OSError:
            pass
        haystack = " ".join((comm, exe_name, script_name, cwd_name)).lower()
        if not PROCESS_RE.search(haystack):
            continue
        item: dict[str, Any] = {
            "pid": pid,
            "comm": comm,
            "exe_basename": exe_name or None,
            "script_basename": script_name or None,
            "cwd_basename": cwd_name or None,
            "no_command_arguments": True,
        }
        try:
            status_text = (proc / "status").read_text(
                encoding="utf-8", errors="replace"
            )
            for line in status_text.splitlines():
                if line.startswith("State:"):
                    item["state"] = line.split(":", 1)[1].strip()
                elif line.startswith("Uid:"):
                    uid = int(line.split()[1])
                    try:
                        item["user"] = pwd.getpwuid(uid).pw_name
                    except KeyError:
                        item["user"] = str(uid)
        except (OSError, ValueError, IndexError):
            pass
        try:
            stat_fields = (proc / "stat").read_text(
                encoding="utf-8", errors="replace"
            ).rsplit(")", 1)[1].split()
            start_ticks = int(stat_fields[19])
            item["age_seconds"] = round(
                max(0.0, uptime_seconds - start_ticks / clk_tck), 1
            )
        except (OSError, ValueError, IndexError):
            pass
        processes.append(item)
        if len(processes) >= max_output:
            truncated = True
            break
    return {
        "ok": True,
        "processes": processes,
        "scanned": scanned,
        "truncated": truncated,
        "current_pid": current_pid,
        "no_environ_or_full_cmdline_read": True,
    }


def scan_lock_artifacts(home: Path, extra_roots: list[Path]) -> dict[str, Any]:
    lock_paths: list[dict[str, Any]] = []
    seen: set[str] = set()
    proc_locks = {
        "readable": False,
        "lock_lines": 0,
        "type_counts": {},
    }
    try:
        text = Path("/proc/locks").read_text(encoding="utf-8", errors="replace")
        proc_locks["readable"] = True
        for line in text.splitlines():
            fields = line.split()
            if not fields:
                continue
            proc_locks["lock_lines"] += 1
            kind = fields[1] if len(fields) > 1 else "unknown"
            proc_locks["type_counts"][kind] = proc_locks["type_counts"].get(kind, 0) + 1
    except OSError:
        pass
    roots = [home, Path("/tmp"), *extra_roots]
    for root in roots:
        if not lstat_is_directory(root):
            continue
        max_depth = 3 if root == home else 1
        max_entries = 2500 if root == home else 500
        paths, _ = walk_limited(
            root, max_depth=max_depth, max_entries=max_entries, include_dirs=False
        )
        for path in paths:
            if path.is_symlink():
                continue
            lower = path.name.lower()
            if not (
                lower.endswith(".lock")
                or lower.endswith(".lck")
                or ("lock" in lower and lower.endswith(".json"))
            ):
                continue
            key = str(path)
            if key in seen:
                continue
            seen.add(key)
            try:
                st = path.lstat()
            except OSError:
                continue
            lock_paths.append(
                {
                    "path": key,
                    "bytes": st.st_size,
                    "mtime_utc": iso_utc(
                        dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc)
                    ),
                    "age_seconds": round(max(0.0, time.time() - st.st_mtime), 1),
                }
            )
            if len(lock_paths) >= 100:
                break
        if len(lock_paths) >= 100:
            break
    return {
        "proc_locks": proc_locks,
        "candidate_lock_files": lock_paths,
        "truncated": len(lock_paths) >= 100,
        "contents_not_read": True,
    }


def discover_named_dirs(home: Path, name: str, max_depth: int = 3) -> list[Path]:
    matches: list[Path] = []
    queue: deque[tuple[Path, int]] = deque([(home, 0)])
    seen = 0
    while queue and seen < 4000:
        directory, depth = queue.popleft()
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda item: item.name.lower())
        except OSError:
            continue
        for entry in entries:
            seen += 1
            if seen >= 4000:
                break
            try:
                if entry.is_symlink():
                    continue
                if not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            path = Path(entry.path)
            if entry.name == name:
                matches.append(path)
            elif depth < max_depth and entry.name not in SKIP_DIRS:
                queue.append((path, depth + 1))
    return matches


def bridge_queue_summary(home: Path) -> dict[str, Any]:
    bridge_dirs = discover_named_dirs(home, "ai-trader-bridge", max_depth=3)
    summaries: list[dict[str, Any]] = []
    for bridge in bridge_dirs:
        queue_dir = bridge / "queue"
        results_dir = bridge / "results"
        queue_files: dict[str, float] = {}
        result_files: dict[str, float] = {}
        for label, directory, target in (
            ("queue", queue_dir, queue_files),
            ("results", results_dir, result_files),
        ):
            if not lstat_is_directory(directory):
                continue
            try:
                with os.scandir(directory) as iterator:
                    for index, entry in enumerate(iterator):
                        if index >= 5000 or entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                            continue
                        if not entry.name.endswith(".json"):
                            continue
                        try:
                            target[entry.name[:-5]] = entry.stat().st_mtime
                        except OSError:
                            continue
            except OSError:
                pass
        pending = sorted(set(queue_files) - set(result_files))
        latest_time = max([*queue_files.values(), *result_files.values()], default=0.0)
        summaries.append(
            {
                "path": str(bridge),
                "queue_count": len(queue_files),
                "results_count": len(result_files),
                "pending_count": len(pending),
                "pending_ids": pending[:20],
                "pending_ids_truncated": len(pending) > 20,
                "latest_mtime_utc": iso_utc(
                    dt.datetime.fromtimestamp(latest_time, tz=dt.timezone.utc)
                )
                if latest_time
                else None,
                "newest_age_seconds": round(max(0.0, time.time() - latest_time), 1)
                if latest_time
                else None,
                "queue_contents_not_read": True,
            }
        )
    return {
        "bridge_dirs": [str(item) for item in bridge_dirs],
        "summaries": summaries,
        "pending_total": sum(item["pending_count"] for item in summaries),
    }


def read_json_bounded(path: Path, max_bytes: int = 512 * 1024) -> dict[str, Any]:
    text = read_text_bounded(path, max_bytes)
    if not text.get("ok"):
        return {"ok": False, "error": text.get("error")}
    try:
        payload = json.loads(text["text"])
    except ValueError as exc:
        return {"ok": False, "error": f"json:{type(exc).__name__}: {exc}"}
    return {"ok": True, "payload": payload, "bytes": text["bytes"]}


def latest_bridge_native_status(home: Path) -> dict[str, Any]:
    candidates: list[Path] = []
    bridge_dirs = discover_named_dirs(home, "ai-trader-bridge", max_depth=3)
    for bridge in bridge_dirs:
        results = bridge / "results"
        if not lstat_is_directory(results):
            continue
        try:
            with os.scandir(results) as iterator:
                for index, entry in enumerate(iterator):
                    if index >= 5000:
                        break
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                    if entry.name.startswith("OC-NOB-NATIVE-") and entry.name.endswith(
                        ".json"
                    ):
                        candidates.append(Path(entry.path))
        except OSError:
            continue

    def mtime(path: Path) -> float:
        try:
            return path.lstat().st_mtime
        except OSError:
            return 0.0

    if not candidates:
        return {"found": False, "reason": "no_OC-NOB-NATIVE_result"}
    latest = max(candidates, key=mtime)
    loaded = read_json_bounded(latest)
    if not loaded.get("ok"):
        return {"found": True, "path": str(latest), "valid_json": False, "error": loaded}
    payload = loaded["payload"]
    if not isinstance(payload, dict):
        return {"found": True, "path": str(latest), "valid_json": False}
    telemetry_wrapper = payload.get("telemetry")
    inner: dict[str, Any] = {}
    if isinstance(telemetry_wrapper, dict):
        candidate = telemetry_wrapper.get("telemetry")
        if isinstance(candidate, dict):
            inner = candidate
        else:
            inner = telemetry_wrapper
    paper_raw = inner.get("paper") if isinstance(inner.get("paper"), dict) else {}
    researcher_raw = (
        inner.get("researcher") if isinstance(inner.get("researcher"), dict) else {}
    )
    paper = {key: paper_raw.get(key) for key in PAPER_KEYS if key in paper_raw}
    researcher = {
        key: researcher_raw.get(key) for key in RESEARCHER_KEYS if key in researcher_raw
    }
    timestamp = payload.get("timestamp_utc")
    stamp = parse_iso_utc(timestamp)
    return {
        "found": True,
        "path": str(latest),
        "valid_json": True,
        "request_id": payload.get("request_id"),
        "operation": payload.get("operation"),
        "status": payload.get("status"),
        "timestamp_utc": timestamp,
        "age_seconds": round(
            max(0.0, (utc_now() - stamp).total_seconds()), 1
        )
        if stamp
        else None,
        "request_commit_sha": payload.get("request_commit_sha"),
        "production_modified": payload.get("production_modified"),
        "live_trading_enabled": payload.get("live_trading_enabled"),
        "telemetry_source": payload.get("telemetry_source"),
        "scope": inner.get("scope"),
        "schema": inner.get("schema"),
        "captured_epoch": inner.get("captured_epoch"),
        "paper": paper,
        "researcher": researcher,
        "scope_warning": "native Nobitex margin paper status; not AL105 autonomous research evidence",
        "counts_are_not_claimed_as_AL105": True,
    }


def summary_tree_bounded(
    root: Path, *, max_depth: int = 2, max_entries: int = 3000
) -> dict[str, Any]:
    paths, meta = walk_limited(
        root, max_depth=max_depth, max_entries=max_entries, include_dirs=False
    )
    files = 0
    dirs = 0
    symlinks = 0
    total_bytes = 0
    newest_time = 0.0
    newest_path: str | None = None
    for path in paths:
        try:
            st = path.lstat()
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode):
            symlinks += 1
        elif stat.S_ISDIR(st.st_mode):
            dirs += 1
        elif stat.S_ISREG(st.st_mode):
            files += 1
            total_bytes += st.st_size
            if st.st_mtime > newest_time:
                newest_time = st.st_mtime
                newest_path = str(path.relative_to(root))
    return {
        "root": str(root),
        "files": files,
        "directories": dirs,
        "symlinks_not_followed": symlinks,
        "total_bytes": total_bytes,
        "newest_mtime_utc": iso_utc(
            dt.datetime.fromtimestamp(newest_time, tz=dt.timezone.utc)
        )
        if newest_time
        else None,
        "newest_age_seconds": round(max(0.0, time.time() - newest_time), 1)
        if newest_time
        else None,
        "newest_path": newest_path,
        "entries_seen": meta["entries_seen"],
        "truncated": meta["truncated"],
        "errors": meta["errors"],
        "contents_not_read": True,
    }


def inspect_data_path(path: Path, max_age_seconds: int) -> dict[str, Any]:
    result: dict[str, Any] = {
        "path": str(path),
        "exists": False,
        "is_symlink": False,
        "is_directory": False,
        "readable": False,
        "searchable": False,
        "accessible": False,
        "fresh": False,
        "max_age_seconds": max_age_seconds,
        "error": None,
        "mode": None,
        "owner": None,
        "group": None,
        "tradercodex_group_member": False,
        "world_writable": False,
        "summary": None,
        "namei": None,
        "contents_not_read": True,
    }
    try:
        lst = path.lstat()
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    result["is_symlink"] = stat.S_ISLNK(lst.st_mode)
    try:
        st = path.stat() if result["is_symlink"] else lst
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    result["exists"] = True
    result["mode"] = stat.filemode(st.st_mode)
    result["world_writable"] = bool(st.st_mode & 0o002)
    try:
        result["owner"] = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        result["owner"] = str(st.st_uid)
    try:
        result["group"] = grp.getgrgid(st.st_gid).gr_name
    except KeyError:
        result["group"] = str(st.st_gid)
    try:
        result["tradercodex_group_member"] = (
            st.st_gid == os.getegid() or st.st_gid in os.getgroups()
        )
    except OSError:
        result["tradercodex_group_member"] = False
    result["is_directory"] = stat.S_ISDIR(st.st_mode)
    result["readable"] = os.access(path, os.R_OK)
    result["searchable"] = os.access(path, os.X_OK)
    if not result["is_directory"]:
        result["error"] = "not_a_directory"
        return result
    summary = summary_tree_bounded(path)
    result["summary"] = summary
    result["accessible"] = bool(
        result["readable"]
        and result["searchable"]
        and not summary["errors"]
        and summary["files"] > 0
    )
    if result["accessible"] and summary["newest_age_seconds"] is not None:
        result["fresh"] = summary["newest_age_seconds"] <= max_age_seconds
    if not result["accessible"]:
        if result["readable"] and not summary["errors"] and summary["files"] == 0:
            result["error"] = "no_readable_regular_files_at_bounded_depth"
        elif summary["errors"]:
            result["error"] = "some_paths_unreadable"
        else:
            result["error"] = "permission_or_traversal_denied"
        if shutil.which("namei"):
            namei = run_cmd(["namei", "-l", str(path)], timeout=10, max_output=10000)
            if namei.get("stdout"):
                lines = namei["stdout"].splitlines()
                result["namei"] = lines[:30]
    return result


def find_manifest_matches(
    roots: list[Path],
    expected_manifest_sha256: str,
    *,
    max_candidates: int = 50,
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    seen: set[str] = set()
    checked = 0
    for root in roots:
        if not lstat_is_directory(root):
            continue
        paths, _ = walk_limited(
            root, max_depth=4, max_entries=6000, include_dirs=False
        )
        for path in paths:
            if checked >= max_candidates:
                return matches
            if path.is_symlink() or not lstat_is_regular_file(path):
                continue
            lower = path.name.lower()
            if not (
                "manifest" in lower
                or lower in {"sha256sums", "sha256sums.txt"}
            ):
                continue
            key = str(path)
            if key in seen:
                continue
            seen.add(key)
            try:
                size = path.lstat().st_size
            except OSError:
                continue
            if size > 2 * 1024 * 1024:
                continue
            checked += 1
            digest = sha256_file(path, 2 * 1024 * 1024)
            if digest.get("ok") and digest["sha256"] == expected_manifest_sha256.lower():
                loaded = read_text_bounded(path, 2 * 1024 * 1024)
                verification = None
                if loaded.get("ok"):
                    verification = verify_manifest_against_files(
                        path,
                        loaded["text"],
                        max_total_bytes=2 * 1024 * 1024 * 1024,
                    )
                matches.append(
                    {
                        "source": "filesystem",
                        "path": str(path),
                        "sha256": digest["sha256"],
                        "bytes": digest["bytes"],
                        "verification": verification,
                    }
                )
    return matches


def find_test_evidence(
    roots: list[Path], zip_inspections: list[dict[str, Any]]
) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots:
        if not lstat_is_directory(root):
            continue
        paths, _ = walk_limited(
            root, max_depth=4, max_entries=6000, include_dirs=False
        )
        for path in paths:
            if path.is_symlink() or not lstat_is_regular_file(path):
                continue
            lower = path.name.lower()
            if not lower.endswith((".log", ".txt")) or "test" not in lower:
                continue
            key = str(path)
            if key in seen:
                continue
            seen.add(key)
            try:
                st = path.lstat()
            except OSError:
                continue
            if st.st_size > 128 * 1024 * 1024:
                continue
            tail = read_tail_text(path, 256 * 1024)
            if not tail.get("ok"):
                continue
            parsed = parse_test_log_tail(tail["text"])
            if parsed:
                files.append({"path": key, **parsed, "tail_bytes_read": tail["bytes_read"]})
    zip_logs = [
        item
        for inspection in zip_inspections
        for item in inspection.get("zip_test_logs", [])
    ]
    return {"filesystem_logs": files, "zip_logs": zip_logs}


def find_report_claim(roots: list[Path]) -> dict[str, Any]:
    reports: list[dict[str, Any]] = []
    for root in roots:
        if not lstat_is_directory(root):
            continue
        paths, _ = walk_limited(
            root, max_depth=4, max_entries=6000, include_dirs=False
        )
        for path in paths:
            if path.is_symlink() or not lstat_is_regular_file(path):
                continue
            if path.name.lower() not in {"report_fa.md", "handoff.md"}:
                continue
            loaded = read_text_bounded(path, 2 * 1024 * 1024)
            if not loaded.get("ok"):
                continue
            text = loaded["text"]
            reports.append(
                {
                    "path": str(path),
                    "mentions_229": bool(re.search(r"(?<!\d)229(?!\d)|۲۲۹", text)),
                    "mentions_test_word": bool(
                        re.search(r"(?i)test|آزمون", text)
                    ),
                    "bytes": loaded["bytes"],
                    "contents_not_quoted": True,
                }
            )
    return {
        "reports": reports,
        "claimed_229": any(item["mentions_229"] for item in reports),
    }


def extract_numeric_test_claims(payload: Any) -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    tokens = ("test", "passed", "failed", "skipped", "errors", "total")

    def visit(value: Any, prefix: str, depth: int) -> None:
        if len(claims) >= 120 or depth > 5:
            return
        if isinstance(value, dict):
            for key, nested in value.items():
                key_text = str(key)
                new_prefix = f"{prefix}.{key_text}" if prefix else key_text
                lower_key = key_text.lower()
                if isinstance(nested, bool) and any(
                    token in lower_key for token in tokens
                ):
                    claims.append(
                        {"path": new_prefix, "value": nested, "type": "bool"}
                    )
                elif isinstance(nested, int) and any(
                    token in lower_key for token in tokens
                ):
                    claims.append(
                        {"path": new_prefix, "value": nested, "type": "int"}
                    )
                elif isinstance(nested, (dict, list)):
                    visit(nested, new_prefix, depth + 1)
        elif isinstance(value, list):
            for index, nested in enumerate(value[:50]):
                visit(nested, f"{prefix}[{index}]", depth + 1)

    visit(payload, "", 0)
    return claims


def find_checkpoint_claims(roots: list[Path]) -> dict[str, Any]:
    checkpoints: list[dict[str, Any]] = []
    for root in roots:
        if not lstat_is_directory(root):
            continue
        paths, _ = walk_limited(
            root, max_depth=4, max_entries=6000, include_dirs=False
        )
        for path in paths:
            if path.is_symlink() or not lstat_is_regular_file(path):
                continue
            lower = path.name.lower()
            if not ("checkpoint" in lower and lower.endswith(".json")):
                continue
            loaded = read_json_bounded(path, 2 * 1024 * 1024)
            if not loaded.get("ok"):
                continue
            claims = extract_numeric_test_claims(loaded["payload"])
            checkpoints.append(
                {
                    "path": str(path),
                    "bytes": loaded["bytes"],
                    "numeric_claims": claims,
                    "claims_are_not_execution_evidence": True,
                }
            )
            if len(checkpoints) >= 10:
                break
    all_claims = [
        claim
        for checkpoint in checkpoints
        for claim in checkpoint["numeric_claims"]
    ]
    claimed_229 = any(
        claim.get("type") == "int" and claim.get("value") == 229
        for claim in all_claims
    )
    return {
        "checkpoints": checkpoints,
        "claimed_229": claimed_229,
        "claim_count": len(all_claims),
    }


def strategy_bank_inventory(home: Path, al105_root: Path | None) -> dict[str, Any]:
    named: list[dict[str, Any]] = []
    seen: set[str] = set()
    roots: list[Path] = []
    try:
        for entry in sorted(home.iterdir(), key=lambda item: item.name.lower()):
            try:
                if entry.is_symlink() or not lstat_is_directory(entry):
                    continue
            except OSError:
                continue
            lower = entry.name.lower()
            if re.search(r"(al9[78]|al10[1456]|research|strateg|registry|frozen)", lower):
                roots.append(Path(entry.path))
    except OSError:
        pass
    known_paths = [
        home / "project" / "okx-multi-agent-trader" / "deploy" / "freqtrade" / "user_data" / "strategies",
        home / "project" / "okx-multi-agent-trader" / "src" / "research_memory",
    ]
    if al105_root is not None:
        known_paths.append(al105_root)
    roots.extend(path for path in known_paths if lstat_is_directory(path))
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        try:
            with os.scandir(root) as iterator:
                entries = list(iterator)
        except OSError:
            continue
        file_count = 0
        dir_count = 0
        names: list[str] = []
        newest = 0.0
        for entry in entries[:500]:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_file(follow_symlinks=False):
                    file_count += 1
                    newest = max(newest, entry.stat(follow_symlinks=False).st_mtime)
                    if len(names) < 20:
                        names.append(entry.name)
                elif entry.is_dir(follow_symlinks=False):
                    dir_count += 1
            except OSError:
                continue
        named.append(
            {
                "path": key,
                "top_level_files": file_count,
                "top_level_directories": dir_count,
                "sample_file_names": names,
                "newest_mtime_utc": iso_utc(
                    dt.datetime.fromtimestamp(newest, tz=dt.timezone.utc)
                )
                if newest
                else None,
                "contents_not_read": True,
                "inventory_only": True,
            }
        )
    return {"roots": named, "unified_registry_verified": False}


def rate_guard_inventory(
    home: Path,
    units: list[dict[str, Any]],
    timers: list[dict[str, str]],
    processes: list[dict[str, Any]],
) -> dict[str, Any]:
    paths: list[str] = []
    try:
        for entry in sorted(home.iterdir(), key=lambda item: item.name.lower()):
            try:
                if entry.is_symlink() or not lstat_is_directory(entry):
                    continue
            except OSError:
                continue
            if re.search(r"(rate.?guard|guard)", entry.name, re.IGNORECASE):
                paths.append(entry.path)
    except OSError:
        pass
    unit_names = [
        item.get("unit", "")
        for item in [*units, *timers]
        if re.search(r"rate.?guard", str(item.get("unit", "")), re.IGNORECASE)
    ]
    process_names = [
        item.get("comm", "")
        for item in processes
        if re.search(r"rate.?guard", str(item.get("comm", "")), re.IGNORECASE)
    ]
    return {
        "paths": paths,
        "unit_or_timer_names": unit_names,
        "process_names": process_names,
        "health_verified": False,
        "note": "references only; Rate Guard health requires its own read-only interface",
    }


READINESS_FEATURES = (
    (
        "learning_from_previous_results",
        re.compile(
            r"learn(?:ing|ed|s)?|previous[_ -]?result|prior[_ -]?result|"
            r"from[_ -]?history",
            re.IGNORECASE,
        ),
    ),
    (
        "unique_experiment_ids_and_dedup",
        re.compile(
            r"experiment[_ -]?id|fingerprint|dedup|duplicate[_ -]?experiment|"
            r"unique[_ -]?experiment",
            re.IGNORECASE,
        ),
    ),
    (
        "three_consecutive_loss_cause",
        re.compile(
            r"consecutive[_ -]?loss(?:es)?|after[_ -]?(?:3|three)[_ -]?loss|"
            r"loss[_ -]?cause|cause[_ -]?of[_ -]?loss",
            re.IGNORECASE,
        ),
    ),
    (
        "adaptive_selection_by_regime",
        re.compile(
            r"regime|adaptive[_ -]?(?:select|choos)|strategy[_ -]?rank",
            re.IGNORECASE,
        ),
    ),
    (
        "no_permanent_loss_lock",
        re.compile(
            r"permanent[_ -]?lock|loss[_ -]?lock|forced[_ -]?(?:trade|size)|"
            r"no[_ -]?trade[_ -]?lock",
            re.IGNORECASE,
        ),
    ),
    (
        "real_cost_spread_slippage_fee",
        re.compile(r"spread|slippage|(?:trading[_ -]?|real[_ -]?)?fee", re.IGNORECASE),
    ),
    (
        "hourly_report_and_strategy_ranking",
        re.compile(
            r"hourly[_ -]?report|strategy[_ -]?rank|hourly[_ -]?rank",
            re.IGNORECASE,
        ),
    ),
    (
        "resource_and_duplicate_execution_guard",
        re.compile(
            r"max[_ -]?concurrent|single[_ -]?instance|duplicate[_ -]?execution|"
            r"resource[_ -]?guard|execution[_ -]?lock",
            re.IGNORECASE,
        ),
    ),
    (
        "crash_recovery",
        re.compile(r"crash|recover(?:y|ed)?|rollback[_ -]?checkpoint", re.IGNORECASE),
    ),
    (
        "research_shadow_before_paper",
        re.compile(
            r"research[_ -]?shadow|shadow[_ -]?(?:first|before)|"
            r"paper[_ -]?runtime[_ -]?plan",
            re.IGNORECASE,
        ),
    ),
)
ASSET_PATTERNS = {
    "BTCUSDT": re.compile(r"btc(?:usdt|/usdt|[-_]usdt)", re.IGNORECASE),
    "ETHUSDT": re.compile(r"eth(?:usdt|/usdt|[-_]usdt)", re.IGNORECASE),
    "ZECUSDT": re.compile(r"zec(?:usdt|/usdt|[-_]usdt)", re.IGNORECASE),
}
EXPORTER_NAME_RE = re.compile(
    r"(exporter|snapshot|aggregat|shadow|(?:^|[-_])feed(?:$|[-_])|nobitex)",
    re.IGNORECASE,
)


def research_readiness_summary(
    al105_root: Path,
    al105_exists: bool,
    tests_ok: bool,
    bank: dict[str, Any],
    paper_bridge: dict[str, Any],
) -> dict[str, Any]:
    """Bounded keyword inventory for the requested researcher capabilities.

    A text mention is not a behavioral proof. This function never executes AL105
    code and never quotes file contents.
    """
    features: dict[str, dict[str, Any]] = {
        name: {"observed_in_text": False, "match_count": 0, "matched_files": []}
        for name, _pattern in READINESS_FEATURES
    }
    asset_hits = {name: {"observed_in_text": False, "match_count": 0} for name in ASSET_PATTERNS}
    files_scanned = 0
    bytes_read = 0
    truncated = False
    if al105_exists and lstat_is_directory(al105_root):
        paths, walk_meta = walk_limited(
            al105_root, max_depth=4, max_entries=4000, include_dirs=False
        )
        for path in paths:
            if files_scanned >= 160 or bytes_read >= 16 * 1024 * 1024:
                truncated = True
                break
            if path.is_symlink() or not lstat_is_regular_file(path):
                continue
            lower = path.name.lower()
            if not lower.endswith((".json", ".md", ".txt", ".log")):
                continue
            try:
                st = path.lstat()
            except OSError:
                continue
            if st.st_size > 2 * 1024 * 1024:
                continue
            if lower.endswith(".log"):
                loaded = read_tail_text(path, 256 * 1024)
            else:
                loaded = read_text_bounded(path, 1024 * 1024)
            if not loaded.get("ok"):
                continue
            text = loaded["text"]
            files_scanned += 1
            bytes_read += int(loaded.get("bytes", 0))
            try:
                relative = str(path.relative_to(al105_root))
            except ValueError:
                relative = path.name
            for name, pattern in READINESS_FEATURES:
                matches = len(pattern.findall(text))
                if not matches:
                    continue
                item = features[name]
                item["observed_in_text"] = True
                item["match_count"] += matches
                if len(item["matched_files"]) < 10:
                    item["matched_files"].append(relative)
            for name, pattern in ASSET_PATTERNS.items():
                matches = len(pattern.findall(text))
                if matches:
                    asset_hits[name]["observed_in_text"] = True
                    asset_hits[name]["match_count"] += matches
    else:
        walk_meta = {"entries_seen": 0, "truncated": False, "errors": []}
    native_paper = {}
    if paper_bridge.get("found") and paper_bridge.get("valid_json"):
        native_paper = {
            "request_id": paper_bridge.get("request_id"),
            "timestamp_utc": paper_bridge.get("timestamp_utc"),
            "net_usdt": (paper_bridge.get("paper") or {}).get("net_usdt"),
            "wins": (paper_bridge.get("paper") or {}).get("wins"),
            "losses": (paper_bridge.get("paper") or {}).get("losses"),
            "is_not_al105_evidence": True,
        }
    return {
        "features": features,
        "asset_coverage_mentions": asset_hits,
        "al105_tests": {
            "passed_229_log_observed": bool(tests_ok),
            "reported_claims_are_not_enough": True,
        },
        "unified_strategy_registry": {
            "roots_inventoried": len(bank.get("roots", [])),
            "unified_registry_verified": bool(bank.get("unified_registry_verified")),
            "unique_experiment_ids_verified": False,
        },
        "profitability": {
            "independent_forward_proof_observed": False,
            "must_not_claim_profitability": True,
            "native_paper_context": native_paper,
        },
        "scan": {
            "root": str(al105_root),
            "al105_exists": bool(al105_exists),
            "text_files_scanned": files_scanned,
            "bytes_read": bytes_read,
            "truncated": truncated or bool(walk_meta.get("truncated")),
            "walk_entries_seen": walk_meta.get("entries_seen", 0),
            "walk_errors": walk_meta.get("errors", []),
            "bounded": True,
            "contents_not_quoted": True,
            "mentions_are_not_semantic_behavior_proof": True,
        },
    }


def exporter_snapshot_inventory(home: Path) -> dict[str, Any]:
    """Name-only inventory of existing exporter/snapshot candidates under HOME."""
    candidates: list[dict[str, str]] = []
    paths, meta = walk_limited(
        home, max_depth=3, max_entries=4000, include_dirs=True
    )
    for path in paths:
        if len(candidates) >= 60:
            break
        if path.is_symlink() or not lstat_is_directory(path):
            continue
        if not EXPORTER_NAME_RE.search(path.name):
            continue
        candidates.append(
            {
                "path": str(path),
                "name": path.name,
                "parent": str(path.parent),
                "kind": "directory_name_candidate",
            }
        )
    return {
        "candidates": candidates,
        "candidate_count": len(candidates),
        "entries_seen": meta.get("entries_seen", 0),
        "truncated": bool(meta.get("truncated")) or len(candidates) >= 60,
        "contents_not_read": True,
        "preferred_over_broad_private_data_access": True,
        "needs_owner_confirmation": True,
        "note": (
            "Name-only discovery. Confirm an existing exporter/snapshot path with the owner; "
            "do not use broad access to /var/lib/nobitex-shadow-v2 as a substitute."
        ),
    }


def backup_inventory(
    home: Path, al105_root: Path | None
) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    roots = [home]
    if al105_root is not None:
        roots.append(al105_root)
    seen: set[str] = set()
    for root in roots:
        if not lstat_is_directory(root):
            continue
        max_depth = 2 if root == home else 3
        paths, _ = walk_limited(
            root, max_depth=max_depth, max_entries=3000, include_dirs=True
        )
        for path in paths:
            lower = path.name.lower()
            if not re.search(r"(backup|rollback|\.bak$|\.tar\.gz$|\.tgz$)", lower):
                continue
            key = str(path)
            if key in seen:
                continue
            seen.add(key)
            try:
                st = path.lstat()
            except OSError:
                continue
            candidates.append(
                {
                    "path": key,
                    "bytes": st.st_size if stat.S_ISREG(st.st_mode) else None,
                    "mtime_utc": iso_utc(
                        dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc)
                    ),
                }
            )
            if len(candidates) >= 80:
                break
        if len(candidates) >= 80:
            break
    return {
        "candidates": candidates,
        "found": bool(candidates),
        "contents_not_read": True,
    }


def resource_summary(data_path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "load_average": list(os.getloadavg()) if hasattr(os, "getloadavg") else None,
        "cpu_count": os.cpu_count(),
        "memory": None,
        "disk": {},
        "uptime_seconds": None,
    }
    try:
        uptime = Path("/proc/uptime").read_text().split()[0]
        result["uptime_seconds"] = float(uptime)
    except (OSError, ValueError, IndexError):
        pass
    try:
        meminfo: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            if ":" not in line:
                continue
            key, rest = line.split(":", 1)
            fields = rest.strip().split()
            if fields and fields[0].isdigit():
                value = int(fields[0]) * 1024
                if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
                    meminfo[key] = value
        total = meminfo.get("MemTotal")
        available = meminfo.get("MemAvailable")
        result["memory"] = {
            "total_bytes": total,
            "available_bytes": available,
            "available_ratio": round(available / total, 4)
            if total and available is not None
            else None,
            "swap_total_bytes": meminfo.get("SwapTotal"),
            "swap_free_bytes": meminfo.get("SwapFree"),
        }
    except (OSError, ValueError):
        pass
    for label, path in (("home", Path.home()), ("data_path", data_path)):
        try:
            usage = shutil.disk_usage(path)
            result["disk"][label] = {
                "total_bytes": usage.total,
                "free_bytes": usage.free,
                "free_ratio": round(usage.free / usage.total, 4)
                if usage.total
                else None,
            }
        except OSError:
            result["disk"][label] = None
    return result


def os_release_summary() -> dict[str, Any]:
    result: dict[str, str] = {}
    try:
        text = Path("/etc/os-release").read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        return result
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key in {"PRETTY_NAME", "NAME", "VERSION_ID", "ID"}:
            result[key] = value.strip().strip('"')
    return result


def add_check(
    checks: list[dict[str, Any]],
    check_id: str,
    status: str,
    required: bool,
    summary: str,
    evidence: Any,
) -> None:
    checks.append(
        {
            "id": check_id,
            "status": status,
            "required": required,
            "summary": summary,
            "evidence": evidence,
        }
    )


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    home = Path(args.home).expanduser()
    data_path = Path(args.data_path).expanduser()
    zip_path = (
        Path(args.zip).expanduser()
        if args.zip
        else home / EXPECTED_ZIP_NAME
    )
    max_hash_bytes = max(1, args.max_hash_mib) * 1024 * 1024
    max_manifest_total = max(1, args.max_hash_mib) * 1024 * 1024
    now = utc_now()
    checks: list[dict[str, Any]] = []

    try:
        account = pwd.getpwuid(os.geteuid())
        username = account.pw_name
    except KeyError:
        username = str(os.geteuid())
    identity_ok = os.geteuid() != 0 and username == EXPECTED_USER
    add_check(
        checks,
        "environment.identity",
        "ok" if identity_ok else "blocked",
        True,
        "run as tradercodex, not root" if identity_ok else "must run as tradercodex, not root",
        {
            "user": username,
            "uid": os.geteuid(),
            "gid": os.getegid(),
            "groups": [group_name(gid) for gid in os.getgroups()],
            "home": str(home),
            "python": sys.version.split()[0],
            "os_release": os_release_summary(),
        },
    )

    al104_root = home / "AL104-research"
    al104_exists = lstat_is_directory(al104_root)
    add_check(
        checks,
        "al104.root",
        "ok" if al104_exists else "warn",
        False,
        "AL104 research path readable" if al104_exists else "AL104 research path not found",
        {"path": str(al104_root), "exists": al104_exists},
    )
    al105_root = home / "AL105-research"
    al105_exists = lstat_is_directory(al105_root)
    add_check(
        checks,
        "al105.root",
        "ok" if al105_exists else "blocked",
        True,
        "AL105 research path found" if al105_exists else "AL105 research path not found",
        {"path": str(al105_root), "exists": al105_exists},
    )

    report_path = al105_root / "REPORT_FA.md"
    report_loaded = read_text_bounded(report_path, 2 * 1024 * 1024)
    report_ok = bool(report_loaded.get("ok"))
    add_check(
        checks,
        "al105.report",
        "ok" if report_ok else "blocked",
        True,
        "AL105 Persian report readable" if report_ok else "AL105 REPORT_FA.md unavailable",
        {
            "path": str(report_path),
            "bytes": report_loaded.get("bytes"),
            "error": report_loaded.get("error"),
        },
    )

    zip_sha = sha256_file(zip_path, max_hash_bytes)
    zip_hash_ok = bool(zip_sha.get("ok")) and (
        zip_sha.get("sha256") == EXPECTED_ZIP_SHA256.lower()
    )
    add_check(
        checks,
        "al105.zip.sha256",
        "ok" if zip_hash_ok else "blocked",
        True,
        "AL105 package ZIP matches supplied SHA-256"
        if zip_hash_ok
        else "AL105 package ZIP missing or SHA-256 mismatch",
        {
            "path": str(zip_path),
            "expected_sha256": EXPECTED_ZIP_SHA256,
            "actual": zip_sha,
        },
    )

    sidecar_path = zip_path.with_name(zip_path.name + ".sha256")
    sidecar_evidence: dict[str, Any] = {"path": str(sidecar_path), "present": False}
    sidecar_ok = False
    sidecar_loaded = read_text_bounded(sidecar_path, 1024 * 1024)
    if sidecar_loaded.get("ok"):
        sidecar_evidence["present"] = True
        parsed_sidecar = parse_sha256_manifest(sidecar_loaded["text"])
        expected_names = {
            PurePosixPath(item["name"]).name for item in parsed_sidecar["entries"]
        }
        matching = [
            item
            for item in parsed_sidecar["entries"]
            if item["sha256"] == EXPECTED_ZIP_SHA256.lower()
            and (PurePosixPath(item["name"]).name == zip_path.name or zip_path.name in item["name"])
        ]
        sidecar_evidence.update(
            {
                "entries": len(parsed_sidecar["entries"]),
                "invalid_lines": parsed_sidecar["invalid_lines"],
                "matches_expected_hash": bool(matching),
                "expected_zip_in_sidecar": zip_path.name in expected_names,
            }
        )
        sidecar_ok = bool(matching)
    add_check(
        checks,
        "al105.zip.sidecar",
        "ok" if sidecar_ok else "warn",
        False,
        "ZIP sidecar verified" if sidecar_ok else "ZIP sidecar absent or not matching; ZIP hash still checked",
        sidecar_evidence,
    )

    zip_inspection = inspect_zip(
        zip_path,
        expected_manifest_sha256=EXPECTED_MANIFEST_SHA256,
        max_member_bytes=max_hash_bytes,
        max_manifest_total_bytes=max_manifest_total,
    )
    add_check(
        checks,
        "al105.zip.integrity",
        "ok" if zip_inspection.get("ok") else "blocked",
        True,
        "ZIP CRC, paths, duplicate names and symlinks checked"
        if zip_inspection.get("ok")
        else "ZIP integrity or safe-path check failed",
        zip_inspection,
    )

    manifest_roots = [al105_root, home]
    manifest_matches = find_manifest_matches(
        manifest_roots, EXPECTED_MANIFEST_SHA256
    )
    if manifest_matches:
        manifest_evidence = {"matches": manifest_matches}
    else:
        manifest_evidence = {
            "matches": [],
            "zip_manifest_matches": zip_inspection.get("manifest_matches", []),
        }
    manifest_ok = bool(manifest_matches) or bool(
        zip_inspection.get("manifest_matches")
    )
    add_check(
        checks,
        "al105.manifest.sha256",
        "ok" if manifest_ok else "blocked",
        True,
        "expected manifest SHA-256 found"
        if manifest_ok
        else "expected manifest SHA-256 not found",
        {
            **manifest_evidence,
            "expected_sha256": EXPECTED_MANIFEST_SHA256,
            "entry_verification": [
                *[
                    item.get("verification")
                    for item in manifest_matches
                    if item.get("verification")
                ],
                *zip_inspection.get("manifest_verification", []),
            ],
            "note": "entry verification is supplementary to the expected ZIP and manifest hashes",
        },
    )

    verifications = [
        *[
            item.get("verification")
            for item in manifest_matches
            if item.get("verification")
        ],
        *zip_inspection.get("manifest_verification", []),
    ]
    meaningful = [
        item for item in verifications if item and item.get("parseable")
    ]
    entry_problem = any(
        item.get("missing") or item.get("mismatches") or item.get("unsafe")
        for item in meaningful
    )
    if not meaningful:
        manifest_entries_status = "warn"
        manifest_entries_summary = "manifest hash verified, but no sha256sum text could be checked"
    elif entry_problem:
        manifest_entries_status = "warn"
        manifest_entries_summary = "manifest entries contain missing, mismatched or unsafe items"
    else:
        manifest_entries_status = "ok"
        manifest_entries_summary = "manifest entries checked"
    add_check(
        checks,
        "al105.manifest.entries",
        manifest_entries_status,
        False,
        manifest_entries_summary,
        {"verifications": verifications, "parseable_checks": len(meaningful)},
    )

    test_evidence = find_test_evidence([al105_root], [zip_inspection])
    report_claims = find_report_claim([al105_root])
    checkpoint_claims = find_checkpoint_claims([al105_root])
    exact_test_logs = [
        item
        for item in [*test_evidence["filesystem_logs"], *test_evidence["zip_logs"]]
        if item.get("tests") == args.expected_tests and item.get("ok")
    ]
    tests_ok = bool(exact_test_logs)
    add_check(
        checks,
        "al105.tests.229",
        "ok" if tests_ok else "blocked",
        True,
        f"{args.expected_tests} passing tests evidenced by an OK log"
        if tests_ok
        else f"no OK log proves exactly {args.expected_tests} passing tests; claims are not treated as execution evidence",
        {
            "expected_tests": args.expected_tests,
            "exact_ok_logs": exact_test_logs,
            "filesystem_logs": test_evidence["filesystem_logs"],
            "zip_logs": test_evidence["zip_logs"],
            "report_claim": report_claims,
            "checkpoint_claims": checkpoint_claims,
            "preflight_does_not_execute_project_code": True,
        },
    )

    systemd = systemd_summary(MAIN_UNIT)
    main_props = systemd.get("main") or {}
    main_ok = bool(
        systemd.get("available")
        and main_props.get("LoadState") == "loaded"
        and main_props.get("ActiveState") == "active"
        and main_props.get("SubState") == "running"
    )
    add_check(
        checks,
        "services.main",
        "ok" if main_ok else "blocked",
        True,
        f"{MAIN_UNIT} loaded, active and running"
        if main_ok
        else f"{MAIN_UNIT} not verified as loaded/active/running",
        {
            "systemctl_available": systemd.get("available"),
            "main_unit": MAIN_UNIT,
            "properties": {key: main_props.get(key) for key in sorted(main_props)},
            "errors": systemd.get("errors"),
        },
    )
    add_check(
        checks,
        "services.timers",
        "ok" if systemd.get("timers") else "warn",
        False,
        "matching timers observed"
        if systemd.get("timers")
        else "no matching timers observed (consistent with known AL104/AL105 activation gap)",
        {
            "timers": systemd.get("timers"),
            "known_before_activation": "AL104/AL105 research timers were reported not installed/active; this is not a service change",
        },
    )

    process_result = process_scan()
    add_check(
        checks,
        "processes.research_and_agents",
        "warn" if process_result.get("processes") else "ok",
        False,
        f"{len(process_result.get('processes', []))} matching process(es) observed"
        if process_result.get("ok")
        else "process scan unavailable",
        process_result,
    )
    locks = scan_lock_artifacts(home, [al105_root])
    lock_file_count = len(locks["candidate_lock_files"])
    add_check(
        checks,
        "locks.and_queues",
        "warn" if lock_file_count else "ok",
        False,
        f"{lock_file_count} candidate lock file(s) observed"
        if locks["proc_locks"]["readable"]
        else "lock evidence incomplete",
        {
            "proc_locks": locks["proc_locks"],
            "candidate_lock_files": locks["candidate_lock_files"],
            "candidate_lock_file_count": lock_file_count,
            "note": "/proc/locks is a global kernel summary; candidate files are scoped to home/AL105/tmp",
            "contents_not_read": True,
        },
    )

    bridge = bridge_queue_summary(home)
    add_check(
        checks,
        "bridge.queue",
        "warn" if bridge["pending_total"] else "ok",
        False,
        f"{bridge['pending_total']} pending bridge request(s)"
        if bridge["summaries"]
        else "no local bridge queue directory found",
        bridge,
    )

    data_result = inspect_data_path(data_path, args.max_data_age_seconds)
    add_check(
        checks,
        "data.readable",
        "ok" if data_result["accessible"] else "blocked",
        True,
        "Nobitex live data path readable" if data_result["accessible"] else "Nobitex live data path inaccessible or empty",
        {
            key: data_result[key]
            for key in (
                "path",
                "exists",
                "is_symlink",
                "is_directory",
                "readable",
                "searchable",
                "accessible",
                "mode",
                "owner",
                "group",
                "tradercodex_group_member",
                "summary",
                "error",
                "namei",
            )
        },
    )
    add_check(
        checks,
        "data.freshness",
        "ok" if data_result["fresh"] else "blocked",
        True,
        "latest readable data file is within freshness threshold"
        if data_result["fresh"]
        else "live data freshness not proven",
        {
            "root": str(data_path),
            "max_age_seconds": args.max_data_age_seconds,
            "fresh": data_result["fresh"],
            "newest_age_seconds": (data_result.get("summary") or {}).get(
                "newest_age_seconds"
            ),
            "newest_mtime_utc": (data_result.get("summary") or {}).get(
                "newest_mtime_utc"
            ),
            "newest_path": (data_result.get("summary") or {}).get("newest_path"),
            "accessible": data_result["accessible"],
            "contents_not_read": True,
        },
    )
    add_check(
        checks,
        "data.mode_safety",
        "warn" if data_result["world_writable"] else "ok",
        False,
        "live data path is world-writable; review before relying on it"
        if data_result["world_writable"]
        else "live data path not world-writable (top-level mode check only)",
        {
            "path": str(data_path),
            "mode": data_result["mode"],
            "owner": data_result["owner"],
            "group": data_result["group"],
            "world_writable": data_result["world_writable"],
            "note": "no chmod is performed; read-only preflight only",
        },
    )

    paper_bridge = latest_bridge_native_status(home)
    add_check(
        checks,
        "paper.native_bridge_evidence",
        "ok" if paper_bridge.get("found") and paper_bridge.get("valid_json") else "warn",
        False,
        "latest read-only bridge native-paper result observed"
        if paper_bridge.get("found") and paper_bridge.get("valid_json")
        else "no valid local bridge native-paper result observed",
        paper_bridge,
    )
    add_check(
        checks,
        "paper.runtime_connection",
        "warn",
        False,
        "Paper Runtime connection not proven by preflight; separate owner-approved check required",
        {
            "connected": None,
            "reason": "Preflight reads read-only status artifacts only; it does not call a Paper Runtime API.",
            "stage_e_requires_separate_owner_approval": True,
        },
    )

    bank = strategy_bank_inventory(home, al105_root if al105_exists else None)
    add_check(
        checks,
        "strategies.inventory",
        "warn",
        False,
        "strategy/research roots inventoried; unified versioned bank not yet verified",
        bank,
    )

    guard = rate_guard_inventory(
        home,
        systemd.get("units", []),
        systemd.get("timers", []),
        process_result.get("processes", []),
    )
    add_check(
        checks,
        "rate_guard.inventory",
        "ok" if (guard["paths"] or guard["unit_or_timer_names"] or guard["process_names"]) else "warn",
        False,
        "Rate Guard references observed; health not independently verified"
        if (guard["paths"] or guard["unit_or_timer_names"] or guard["process_names"])
        else "Rate Guard not observed; health unverified",
        guard,
    )

    backup = backup_inventory(home, al105_root if al105_exists else None)
    add_check(
        checks,
        "backup.inventory",
        "ok" if backup["found"] else "warn",
        False,
        "existing backup artifacts observed" if backup["found"] else "no backup artifact observed",
        backup,
    )

    readiness = research_readiness_summary(
        al105_root, al105_exists, tests_ok, bank, paper_bridge
    )
    add_check(
        checks,
        "researcher.readiness",
        "warn",
        False,
        "bounded researcher readiness inventory completed; text mentions are not behavioral proof",
        readiness,
    )
    exporters = exporter_snapshot_inventory(home)
    add_check(
        checks,
        "data.exporter_candidates",
        "ok" if exporters["candidate_count"] else "warn",
        False,
        "existing exporter/snapshot directory-name candidate(s) observed"
        if exporters["candidate_count"]
        else "no exporter/snapshot candidate under HOME; owner must identify existing exporter or approve Stage B",
        exporters,
    )
    add_check(
        checks,
        "profitability.boundary",
        "warn",
        False,
        "no independent forward profitability proof; native paper is not AL105 evidence",
        readiness["profitability"],
    )

    resources = resource_summary(data_path)
    mem = resources.get("memory") or {}
    disk_data = resources.get("disk", {}).get("data_path") or {}
    cpus = resources.get("cpu_count") or 1
    load = resources.get("load_average") or [0.0]
    resource_warn = bool(
        (mem.get("available_ratio") is not None and mem["available_ratio"] < 0.10)
        or (disk_data.get("free_ratio") is not None and disk_data["free_ratio"] < 0.10)
        or (load and load[0] > cpus * 2)
    )
    add_check(
        checks,
        "resources.usage",
        "warn" if resource_warn else "ok",
        False,
        "resource pressure observed; review before activation" if resource_warn else "basic resource readings collected",
        resources,
    )

    blockers = [item["id"] for item in checks if item["required"] and item["status"] != "ok"]
    attention = [item["id"] for item in checks if not item["required"] and item["status"] != "ok"]
    overall_ok = not blockers
    report = {
        "schema": SCHEMA,
        "script_version": SCRIPT_VERSION,
        "generated_at_utc": iso_utc(now),
        "mode": "read_only_existing_state",
        "flags": FIXED_FLAGS,
        "environment": {
            "user": username,
            "uid": os.geteuid(),
            "home": str(home),
            "data_path": str(data_path),
            "zip_path": str(zip_path),
            "os_release": os_release_summary(),
            "python": sys.version.split()[0],
            "python_compatibility": {
                "policy": PYTHON_COMPAT_NOTE,
                "pathlib_follow_symlinks_kwargs_used": False,
                "lstat_based_symlink_checks": True,
            },
        },
        "researcher_readiness": readiness,
        "existing_exporter_candidates": exporters,
        "summary": {
            "overall_ok": overall_ok,
            "required_failed": blockers,
            "optional_attention": attention,
            "check_count": len(checks),
            "ok_count": sum(1 for item in checks if item["status"] == "ok"),
            "blocked_count": sum(1 for item in checks if item["status"] == "blocked"),
            "warn_count": sum(1 for item in checks if item["status"] == "warn"),
        },
        "checks": checks,
        "guarantees": {
            "no_service_start_stop_install": True,
            "no_systemd_changes": True,
            "no_scheduler_activation": True,
            "no_project_code_import_or_execution": True,
            "no_network_or_paid_api": True,
            "no_exchange_order": True,
            "no_owner_approval_issued": True,
            "no_write_to_source_data_or_al104_al105": True,
            "report_write_only_when_out_is_explicitly_given": True,
        },
    }
    return report


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# AL106 FreeMilk preflight report",
        "",
        f"- Generated: `{report['generated_at_utc']}`",
        f"- Mode: `{report['mode']}`",
        f"- Overall: `{'OK' if summary['overall_ok'] else 'BLOCKED'}`",
        f"- Required failed: `{len(summary['required_failed'])}`",
        f"- Optional attention: `{len(summary['optional_attention'])}`",
        "",
        "This report is a read-only preflight. It does not install/activate a unit, "
        "enable a timer, alter permissions, call an exchange or paid API, or submit an order.",
        "",
        "## Checks",
        "",
        "| Check | Required | Status | Summary |",
        "|---|---:|---|---|",
    ]
    for item in report["checks"]:
        summary_text = str(item["summary"]).replace("|", "\\|")
        lines.append(
            f"| `{item['id']}` | {'yes' if item['required'] else 'no'} | "
            f"`{item['status']}` | {summary_text} |"
        )
    attention = [
        item
        for item in report["checks"]
        if item["status"] != "ok" or (item["required"] and item["status"] != "ok")
    ]
    if attention:
        lines.extend(["", "## Blockers and attention", ""])
        for item in attention:
            lines.append(f"### `{item['id']}` — `{item['status']}`")
            lines.append("")
            lines.append("```json")
            lines.append(json.dumps(item["evidence"], ensure_ascii=False, indent=2))
            lines.append("```")
    lines.extend(
        [
            "",
            "## Boundary",
            "",
            "The preflight does not execute project Python code; it reads logs and "
            "metadata only. Therefore a `blocked` result means evidence is missing "
            "or access failed, not that a service was changed by this tool.",
            "",
        ]
    )
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AL106 read-only preflight for AI TRADER V8.9."
    )
    parser.add_argument(
        "--home",
        default=str(Path.home()),
        help="home directory containing AL104/AL105 research paths (default: current home)",
    )
    parser.add_argument(
        "--data-path",
        default=DEFAULT_DATA_PATH,
        help="Nobitex read-only live data path",
    )
    parser.add_argument(
        "--zip",
        default=None,
        help="AL105 package ZIP path (default: HOME/AL105-AUTONOMOUS-RESEARCH-ACTIVATION-READINESS.zip)",
    )
    parser.add_argument(
        "--max-data-age-seconds",
        type=int,
        default=300,
        help="freshness threshold for the newest live data file (default: 300)",
    )
    parser.add_argument(
        "--max-hash-mib",
        type=int,
        default=2048,
        help="per-file and manifest-verification hash budget in MiB (default: 2048)",
    )
    parser.add_argument(
        "--expected-tests",
        type=int,
        default=EXPECTED_TESTS,
        help="expected number of passing tests proven by an OK log (default: 229)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="new private output directory; if omitted, no file is written",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print JSON instead of Markdown when --out is omitted",
    )
    return parser.parse_args(argv)


def fatal_report(exc: Exception) -> dict[str, Any]:
    """Return a fail-closed report for an unexpected preflight error, without a traceback."""
    message = f"{type(exc).__name__}: {exc}"
    checks = [
        {
            "id": "preflight.execution",
            "status": "blocked",
            "required": True,
            "summary": "preflight stopped on an unexpected error; no success is claimed",
            "evidence": {
                "error_type": type(exc).__name__,
                "error_message": str(exc),
                "traceback_omitted": True,
                "no_service_or_data_change": True,
            },
        }
    ]
    return {
        "schema": SCHEMA,
        "script_version": SCRIPT_VERSION,
        "generated_at_utc": iso_utc(),
        "mode": "read_only_existing_state_fatal_fallback",
        "flags": FIXED_FLAGS,
        "environment": {
            "python": sys.version.split()[0],
            "python_compatibility": {
                "policy": PYTHON_COMPAT_NOTE,
                "pathlib_follow_symlinks_kwargs_used": False,
                "lstat_based_symlink_checks": True,
            },
        },
        "summary": {
            "overall_ok": False,
            "required_failed": ["preflight.execution"],
            "optional_attention": [],
            "check_count": 1,
            "ok_count": 0,
            "blocked_count": 1,
            "warn_count": 0,
        },
        "checks": checks,
        "guarantees": {
            "no_service_start_stop_install": True,
            "no_systemd_changes": True,
            "no_scheduler_activation": True,
            "no_project_code_import_or_execution": True,
            "no_network_or_paid_api": True,
            "no_exchange_order": True,
            "no_owner_approval_issued": True,
            "no_write_to_source_data_or_al104_al105": True,
            "report_write_only_when_out_is_explicitly_given": True,
            "fatal_error_is_fail_closed": True,
        },
    }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = build_report(args)
    except Exception as exc:
        report = fatal_report(exc)
    json_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    markdown_text = render_markdown(report) + "\n"
    if args.out:
        out_dir = Path(args.out).expanduser()
        try:
            out_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
            (out_dir / "preflight.json").write_text(json_text, encoding="utf-8")
            (out_dir / "preflight.md").write_text(markdown_text, encoding="utf-8")
        except OSError as exc:
            print(f"AL106 preflight: cannot write output: {exc}", file=sys.stderr)
            return 2
        print(f"AL106 preflight output: {out_dir}")
    elif args.json:
        print(json_text, end="")
    else:
        print(markdown_text, end="")
    return 0 if report["summary"]["overall_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
