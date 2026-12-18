#!/usr/bin/env bash
# AL106 — one-command verified extraction and VPS validation.
#
# Run as tradercodex on the VPS, not root. It:
#   1. downloads the transfer ZIP from its public release-branch raw URL if absent;
#   2. verifies the exact ZIP SHA-256;
#   3. safely validates paths/CRC/checksum manifest and extracts it to
#      /home/tradercodex/AL106-FIX-RELEASE/;
#   4. runs AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh (28 tests, preflight,
#      final package build and SUMMARY.md).
#
# No production, ACL, systemd, account, F30, risk-limit or Paper Runtime change.
set -euo pipefail
umask 077

if [ "$(id -un)" != "tradercodex" ] || [ "$(id -u)" -eq 0 ]; then
  echo "Run as tradercodex, not root." >&2
  exit 2
fi

ZIP_URL="https://raw.githubusercontent.com/pouryanourani1373-max/ai-trader-reporting/release/al106-fix-20261218/AL106-FIX-RELEASE.zip"
EXPECTED_ZIP_SHA256="ddcd8c9e74ae28c6018be7c27fb1438c1716df330e0c546405981dc5e8554824"
EXPECTED_MANIFEST_SHA256="db89fc5f68aff7cf38fb3676e4d55fce63e1ab5ea0698b8d5fba358709e89863"
ZIP="${AL106_FIX_ZIP:-$HOME/AL106-FIX-RELEASE.zip}"
DEST="$HOME/AL106-FIX-RELEASE"

if [ ! -f "$ZIP" ]; then
  echo "Transfer ZIP not found at $ZIP; downloading public release branch copy..."
  curl -fL --proto '=https' --tlsv1.2 "$ZIP_URL" -o "$ZIP"
fi

python3 - "$ZIP" "$EXPECTED_ZIP_SHA256" "$DEST" <<'PY'
from __future__ import annotations
import hashlib
import re
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath

zip_path = Path(sys.argv[1]).expanduser()
expected_zip_sha = sys.argv[2].lower()
dest = Path(sys.argv[3]).expanduser()
prefix = "AL106-FIX-RELEASE"
required = {
    f"{prefix}/AL106-FREEMILK/al106_preflight.py",
    f"{prefix}/AL106-FREEMILK/test_al106_preflight.py",
    f"{prefix}/AL106-FREEMILK/al106_live_snapshot_adapter.py",
    f"{prefix}/AL106-FREEMILK/test_al106_live_adapter.py",
    f"{prefix}/RUN_VPS_VALIDATION.sh",
    f"{prefix}/build_revised_package.py",
    f"{prefix}/REPORT_FA.md",
    f"{prefix}/HANDOFF.md",
    f"{prefix}/ACTIVATION_AND_ROLLBACK.md",
    f"{prefix}/PYTHON_COMPAT_MICROTEST.txt",
    f"{prefix}/SHA256SUMS",
}

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

try:
    info = zip_path.lstat()
except OSError as exc:
    raise SystemExit(f"cannot stat transfer ZIP: {exc}")
if stat.S_ISLNK(info.st_mode):
    raise SystemExit("transfer ZIP must be a regular file, not a symlink")
if not stat.S_ISREG(info.st_mode):
    raise SystemExit("transfer ZIP is not a regular file")
actual_zip_sha = sha256_file(zip_path)
if actual_zip_sha != expected_zip_sha:
    raise SystemExit(
        f"ZIP SHA mismatch: expected {expected_zip_sha}, got {actual_zip_sha}"
    )
if dest.exists():
    raise SystemExit(f"destination already exists: {dest}")

names: list[str] = []
with zipfile.ZipFile(zip_path, "r") as archive:
    bad = archive.testzip()
    if bad is not None:
        raise SystemExit(f"ZIP CRC failure: {bad}")
    seen: set[str] = set()
    for entry in archive.infolist():
        name = entry.filename.replace("\\", "/")
        if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
            raise SystemExit(f"unsafe absolute ZIP entry: {name}")
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if not parts or ".." in parts:
            raise SystemExit(f"unsafe traversal ZIP entry: {name}")
        normalized = "/".join(parts)
        if not normalized.startswith(prefix + "/"):
            raise SystemExit(f"unexpected ZIP top-level entry: {normalized}")
        if normalized in seen:
            raise SystemExit(f"duplicate ZIP entry: {normalized}")
        seen.add(normalized)
        mode = (entry.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode):
            raise SystemExit(f"symlink ZIP entry not allowed: {normalized}")
        names.append(normalized)
    missing_required = sorted(required - set(names))
    if missing_required:
        raise SystemExit("missing required package entries: " + ", ".join(missing_required))

    # Extract only after all path/CRC/symlink/destination checks passed.
    parent = dest.parent
    archive.extractall(parent)

package = dest
checksum_path = package / "SHA256SUMS"
expected_manifest_sha = "db89fc5f68aff7cf38fb3676e4d55fce63e1ab5ea0698b8d5fba358709e89863"
actual_manifest_sha = sha256_file(checksum_path)
if actual_manifest_sha != expected_manifest_sha:
    raise SystemExit(
        f"SHA256SUMS hash mismatch: expected {expected_manifest_sha}, "
        f"got {actual_manifest_sha}"
    )
checked = 0
for line_number, raw in enumerate(
    checksum_path.read_text(encoding="utf-8").splitlines(), 1
):
    if not raw.strip():
        continue
    match = re.match(r"^([0-9a-f]{64})  (.+)$", raw)
    if not match:
        raise SystemExit(f"malformed SHA256SUMS line {line_number}")
    expected, relative = match.groups()
    target = package / relative
    try:
        lst = target.lstat()
    except OSError as exc:
        raise SystemExit(f"manifest file missing: {relative}: {exc}")
    if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
        raise SystemExit(f"manifest target is not a regular non-symlink file: {relative}")
    if sha256_file(target) != expected:
        raise SystemExit(f"manifest hash mismatch: {relative}")
    checked += 1

print(f"verified transfer ZIP: bytes={info.st_size} sha256={actual_zip_sha}")
print(f"verified SHA256SUMS: sha256={actual_manifest_sha} entries={checked}")
print(f"extracted to: {dest}")
PY

bash "$DEST/RUN_VPS_VALIDATION.sh"
