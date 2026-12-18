#!/usr/bin/env python3
"""Build or check SHA256SUMS for the AL106-FREEMILK package.

No network, no dependency install, no writes unless --write is given.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANIFEST_NAME = "SHA256SUMS"
SIDECAR_NAME = "SHA256SUMS.sha256"
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".mypy_cache"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def collect_files() -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    errors: list[str] = []
    for directory, dirnames, filenames in os.walk(ROOT, followlinks=False):
        dirnames[:] = sorted(
            name for name in dirnames if name not in SKIP_DIRS
        )
        for filename in sorted(filenames):
            path = Path(directory) / filename
            relative = path.relative_to(ROOT).as_posix()
            if relative in {MANIFEST_NAME, SIDECAR_NAME}:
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
    return sorted(files, key=lambda item: item.relative_to(ROOT).as_posix()), errors


def build_manifest() -> tuple[str, list[str]]:
    files, errors = collect_files()
    lines: list[str] = []
    for path in files:
        relative = path.relative_to(ROOT).as_posix()
        try:
            digest = sha256_file(path)
        except OSError as exc:
            errors.append(f"{relative}: {type(exc).__name__}: {exc}")
            continue
        lines.append(f"{digest}  {relative}")
    if errors:
        return "", errors
    return "\n".join(lines) + "\n", []


def check_manifest() -> tuple[bool, list[str]]:
    manifest = ROOT / MANIFEST_NAME
    try:
        text = manifest.read_text(encoding="utf-8")
    except OSError as exc:
        return False, [f"{MANIFEST_NAME}: {type(exc).__name__}: {exc}"]
    expected: dict[str, str] = {}
    errors: list[str] = []
    for line_number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        parts = raw.split(None, 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            errors.append(f"{MANIFEST_NAME}:{line_number}: malformed_line")
            continue
        digest, name = parts
        name = name.strip()
        if name.startswith("*"):
            name = name[1:]
        if name in expected:
            errors.append(f"{MANIFEST_NAME}:{line_number}: duplicate:{name}")
        expected[name] = digest.lower()
    actual_text, collect_errors = build_manifest()
    errors.extend(collect_errors)
    if collect_errors:
        return False, errors
    actual = {}
    for line in actual_text.splitlines():
        digest, name = line.split("  ", 1)
        actual[name] = digest
    if set(expected) != set(actual):
        missing = sorted(set(actual) - set(expected))
        extra = sorted(set(expected) - set(actual))
        if missing:
            errors.append("missing_from_manifest:" + ",".join(missing))
        if extra:
            errors.append("extra_in_manifest:" + ",".join(extra))
    for name in sorted(set(expected) & set(actual)):
        if expected[name] != actual[name]:
            errors.append(f"hash_mismatch:{name}")
    return not errors, errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build or check the AL106-FREEMILK SHA256SUMS manifest."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--write",
        action="store_true",
        help="write SHA256SUMS (refuses an existing file unless --overwrite)",
    )
    group.add_argument(
        "--check",
        action="store_true",
        help="check existing SHA256SUMS against package files",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="with --write, replace an existing SHA256SUMS",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.check:
        ok, errors = check_manifest()
        if ok:
            print("SHA256SUMS: OK")
            return 0
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    manifest, errors = build_manifest()
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    if args.write:
        target = ROOT / MANIFEST_NAME
        if target.exists() and not args.overwrite:
            print(
                f"{MANIFEST_NAME} exists; use --overwrite or --check",
                file=sys.stderr,
            )
            return 1
        try:
            target.write_text(manifest, encoding="utf-8")
        except OSError as exc:
            print(f"{MANIFEST_NAME}: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(f"wrote {target}")
        print("next (optional sidecar): sha256sum SHA256SUMS > SHA256SUMS.sha256")
        return 0
    print(manifest, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
