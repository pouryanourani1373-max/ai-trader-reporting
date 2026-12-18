#!/usr/bin/env python3
"""Build the revised AL106 package ZIP from a separate fixed workspace.

The original AL106 ZIP and VPS validation workspace are never opened for writing.
This script writes only to the copied package's SHA256SUMS/SHA256SUMS.sha256 and
to a new explicit --out directory.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

ZIP_NAME = "AL106-FREEMILK-VPS-COMPAT.zip"
PREFIX = "AL106-FREEMILK"
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".mypy_cache"}
FIXED_ZIP_TIME = (2026, 12, 18, 0, 0, 0)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def run_manifest(package: Path, *args: str) -> tuple[int, str]:
    completed = subprocess.run(
        [sys.executable, "-B", str(package / "make_manifest.py"), *args],
        cwd=str(package),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=120,
        check=False,
    )
    return completed.returncode, (completed.stdout or "")[-4000:]


def collect_package_files(package: Path) -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    errors: list[str] = []
    for directory, dirnames, filenames in os.walk(package, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name not in SKIP_DIRS)
        for filename in sorted(filenames):
            path = Path(directory) / filename
            relative = path.relative_to(package).as_posix()
            if filename.endswith((".pyc", ".pyo")):
                continue
            try:
                info = path.lstat()
            except OSError as exc:
                errors.append(f"{relative}: {type(exc).__name__}: {exc}")
                continue
            if stat.S_ISLNK(info.st_mode):
                errors.append(f"{relative}: symlink_not_allowed")
                continue
            if not stat.S_ISREG(info.st_mode):
                errors.append(f"{relative}: not_regular_file")
                continue
            files.append(path)
    return sorted(files, key=lambda item: item.relative_to(package).as_posix()), errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a deterministic revised AL106 ZIP from fixed source."
    )
    parser.add_argument("--package", required=True, help="fixed AL106-FREEMILK directory")
    parser.add_argument("--out", required=True, help="new output directory")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    package = Path(args.package).expanduser()
    out = Path(args.out).expanduser()
    if not package.is_dir():
        print(f"package directory not found: {package}", file=sys.stderr)
        return 2
    try:
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
    except OSError as exc:
        print(f"cannot create new output directory: {exc}", file=sys.stderr)
        return 2

    manifest_code, manifest_output = run_manifest(package, "--write", "--overwrite")
    (out / "make_manifest_write.log").write_text(manifest_output, encoding="utf-8")
    if manifest_code != 0:
        print("make_manifest --write --overwrite failed", file=sys.stderr)
        print(manifest_output, file=sys.stderr)
        return 1
    manifest_path = package / "SHA256SUMS"
    sidecar_path = package / "SHA256SUMS.sha256"
    sidecar_path.write_text(
        f"{sha256_file(manifest_path)}  SHA256SUMS\n", encoding="utf-8"
    )
    check_code, check_output = run_manifest(package, "--check")
    (out / "make_manifest_check.log").write_text(check_output, encoding="utf-8")
    if check_code != 0:
        print("make_manifest --check failed", file=sys.stderr)
        print(check_output, file=sys.stderr)
        return 1

    files, errors = collect_package_files(package)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    zip_path = out / ZIP_NAME
    bytes_written = 0
    with zip_path.open("wb") as raw_handle:
        with zipfile.ZipFile(
            raw_handle, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
        ) as archive:
            for path in files:
                relative = path.relative_to(package).as_posix()
                arcname = f"{PREFIX}/{relative}"
                info = zipfile.ZipInfo(arcname, date_time=FIXED_ZIP_TIME)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, path.read_bytes())
        raw_handle.flush()
        os.fsync(raw_handle.fileno())
    zip_sha = sha256_file(zip_path)
    bytes_written = zip_path.stat().st_size
    bad_entry = None
    try:
        with zipfile.ZipFile(zip_path, "r") as archive:
            bad_entry = archive.testzip()
            entries = len(archive.infolist())
            names = archive.namelist()
    except (OSError, zipfile.BadZipFile) as exc:
        print(f"cannot verify built ZIP: {exc}", file=sys.stderr)
        return 1
    if bad_entry is not None:
        print(f"bad ZIP member: {bad_entry}", file=sys.stderr)
        return 1
    sidecar_text = f"{zip_sha}  {ZIP_NAME}\n"
    (out / f"{ZIP_NAME}.sha256").write_text(sidecar_text, encoding="utf-8")
    manifest = {
        "schema": "al106-revised-package-manifest-v1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "package_name": ZIP_NAME,
        "package_sha256": zip_sha,
        "package_bytes": bytes_written,
        "zip_entries": entries,
        "zip_testzip_bad_entry": bad_entry,
        "zip_prefix": PREFIX + "/",
        "fixed_source_manifest_sha256": sha256_file(manifest_path),
        "fixed_source_sidecar_sha256": sha256_file(sidecar_path),
        "original_zip_not_rebuilt_or_modified": True,
        "python_version": sys.version.split()[0],
        "entry_names": names,
        "note": (
            "This is a newly built revised package from the separate fixed source "
            "workspace; the original AL106-FREEMILK.zip was not modified."
        ),
    }
    (out / "AL106-FIXED-PACKAGE.MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"revised package: {zip_path}")
    print(f"bytes: {bytes_written}")
    print(f"sha256: {zip_sha}")
    print(f"entries: {entries}")
    print(f"testzip_bad_entry: {bad_entry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
