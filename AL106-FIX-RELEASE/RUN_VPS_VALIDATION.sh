#!/usr/bin/env bash
# AL106 compatibility-repair validation on the real VPS.
#
# Run as tradercodex, never root. This script:
#   * copies the fixed package to a new private workspace;
#   * runs all old + new tests, regenerates SHA256SUMS and builds a NEW revised ZIP;
#   * runs the real preflight into a new report directory;
#   * optionally validates an explicit owner-approved exporter snapshot;
#   * writes SUMMARY.md and prints the results.
#
# It does not use sudo, chmod, chown, setfacl, systemctl start/stop/enable,
# modify /var/lib/nobitex-shadow-v2, or touch the original AL106 ZIP/workspace.
set -euo pipefail
umask 077

if [ "$(id -un)" != "tradercodex" ] || [ "$(id -u)" -eq 0 ]; then
  echo "Run as tradercodex, not root." >&2
  exit 2
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
FIXED_PACKAGE="$SCRIPT_DIR/AL106-FREEMILK"
BUILDER="$SCRIPT_DIR/build_revised_package.py"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORK="$HOME/al106-fix-validation-$STAMP"

[ -d "$FIXED_PACKAGE" ] || { echo "Missing fixed package: $FIXED_PACKAGE" >&2; exit 2; }
[ -f "$BUILDER" ] || { echo "Missing builder: $BUILDER" >&2; exit 2; }
[ ! -e "$WORK" ] || { echo "Workspace exists: $WORK" >&2; exit 2; }
mkdir -m 700 "$WORK"
cp -a "$FIXED_PACKAGE" "$WORK/AL106-FREEMILK"

TEST_LOG="$WORK/tests.log"
TEST_ERR="$WORK/tests.stderr"
set +e
(
  cd "$WORK/AL106-FREEMILK"
  python3 -B -m unittest -v test_al106_preflight.py test_al106_live_adapter.py
) >"$TEST_LOG" 2>"$TEST_ERR"
TEST_EXIT=$?
set -e

BUILD_LOG="$WORK/build.log"
BUILD_ERR="$WORK/build.stderr"
set +e
python3 -B "$BUILDER" \
  --package "$WORK/AL106-FREEMILK" \
  --out "$WORK/dist" >"$BUILD_LOG" 2>"$BUILD_ERR"
BUILD_EXIT=$?
set -e

PREFLIGHT_STDOUT="$WORK/preflight.stdout"
PREFLIGHT_STDERR="$WORK/preflight.stderr"
PREFLIGHT_OUT="$WORK/preflight-$STAMP"
set +e
python3 -B "$WORK/AL106-FREEMILK/al106_preflight.py" \
  --out "$PREFLIGHT_OUT" >"$PREFLIGHT_STDOUT" 2>"$PREFLIGHT_STDERR"
PREFLIGHT_EXIT=$?
set -e

SNAPSHOT_EXIT="not_requested"
SNAPSHOT_OUT=""
if [ -n "${AL106_SNAPSHOT:-}" ]; then
  SNAPSHOT_OUT="$WORK/live-snapshot-$STAMP"
  set +e
  python3 -B "$WORK/AL106-FREEMILK/al106_live_snapshot_adapter.py" \
    --snapshot "$AL106_SNAPSHOT" \
    --out "$SNAPSHOT_OUT" >"$WORK/snapshot.stdout" 2>"$WORK/snapshot.stderr"
  SNAPSHOT_EXIT=$?
  set -e
fi

python3 - "$WORK" "$STAMP" "$TEST_EXIT" "$BUILD_EXIT" "$PREFLIGHT_EXIT" \
  "$SNAPSHOT_EXIT" "$PREFLIGHT_OUT" "$SNAPSHOT_OUT" <<'PY'
from __future__ import annotations
import json
import re
import sys
from pathlib import Path

work = Path(sys.argv[1])
stamp = sys.argv[2]
test_exit = int(sys.argv[3])
build_exit = int(sys.argv[4])
preflight_exit = int(sys.argv[5])
snapshot_exit = sys.argv[6]
preflight_out = Path(sys.argv[7])
snapshot_out = sys.argv[8] if sys.argv[8] else None

tests_text = (work / "tests.log").read_text(encoding="utf-8", errors="replace")
tests_err = (work / "tests.stderr").read_text(encoding="utf-8", errors="replace")
ran_matches = re.findall(r"Ran\s+(\d+)\s+tests?", tests_text)
tests_run = int(ran_matches[-1]) if ran_matches else None
tests_ok = bool(test_exit == 0 and re.search(r"(?m)^OK(?:\s|$)", tests_text))
tests_skipped = bool("skipped=" in tests_text or " ... skipped " in tests_text)
tracebacks = "Traceback (most recent call last)" in tests_text + tests_err

preflight_json = preflight_out / "preflight.json"
preflight_summary = None
preflight_sha = None
preflight_fatal_fallback = False
if preflight_json.is_file():
    payload = json.loads(preflight_json.read_text(encoding="utf-8"))
    preflight_summary = payload.get("summary")
    preflight_sha = payload.get("generated_at_utc")
    preflight_fatal_fallback = "preflight.execution" in (
        (preflight_summary or {}).get("required_failed") or []
    )
preflight_text = (work / "preflight.stdout").read_text(encoding="utf-8", errors="replace")
preflight_err = (work / "preflight.stderr").read_text(encoding="utf-8", errors="replace")
preflight_traceback = "Traceback (most recent call last)" in preflight_text + preflight_err
preflight_completed = (
    preflight_exit in (0, 1)
    and preflight_json.is_file()
    and not preflight_traceback
    and preflight_summary is not None
)

build_text = (work / "build.log").read_text(encoding="utf-8", errors="replace")
build_err = (work / "build.stderr").read_text(encoding="utf-8", errors="replace")
package_manifest_path = work / "dist" / "AL106-FIXED-PACKAGE.MANIFEST.json"
package_manifest = None
if package_manifest_path.is_file():
    package_manifest = json.loads(package_manifest_path.read_text(encoding="utf-8"))
package_built = bool(
    build_exit == 0
    and package_manifest
    and package_manifest.get("package_sha256")
    and package_manifest.get("zip_testzip_bad_entry") is None
)

snapshot_status = None
if snapshot_out:
    snapshot_json = Path(snapshot_out) / "live-snapshot.json"
    if snapshot_json.is_file():
        snapshot_status = json.loads(snapshot_json.read_text(encoding="utf-8"))

unexpected_failure = bool(
    not tests_ok
    or tests_run is None
    or tests_run < 28
    or tests_skipped
    or tracebacks
    or not package_built
    or not preflight_completed
    or preflight_fatal_fallback
)
lines = [
    "# AL106 VPS compatibility repair — validation summary",
    "",
    f"- UTC: `{stamp}`",
    f"- Python used on VPS: `{sys.version.split()[0]}`",
    f"- Work: `{work}`",
    "",
    "## Tests",
    f"- Exit: `{test_exit}`",
    f"- Ran tests: `{tests_run}`",
    f"- OK: `{str(tests_ok).lower()}`",
    f"- Skipped present: `{str(tests_skipped).lower()}`",
    f"- Traceback present: `{str(tracebacks).lower()}`",
    "",
    "## Revised package",
    f"- Builder exit: `{build_exit}`",
    f"- Built: `{str(package_built).lower()}`",
]
if package_manifest:
    lines.extend(
        [
            f"- ZIP: `{package_manifest.get('package_name')}`",
            f"- ZIP bytes: `{package_manifest.get('package_bytes')}`",
            f"- ZIP SHA-256: `{package_manifest.get('package_sha256')}`",
            f"- ZIP entries: `{package_manifest.get('zip_entries')}`",
            f"- testzip bad entry: `{package_manifest.get('zip_testzip_bad_entry')}`",
        ]
    )
else:
    lines.append("- ZIP manifest: not produced")
lines.extend(
    [
        "",
        "## Real preflight",
        f"- Exit: `{preflight_exit}`",
        f"- Completed report: `{str(preflight_completed).lower()}`",
        f"- Report path: `{preflight_out}`",
        f"- Generated at: `{preflight_sha}`",
    ]
)
if preflight_summary:
    lines.extend(
        [
            f"- overall_ok: `{str(preflight_summary.get('overall_ok')).lower()}`",
            f"- required_failed: `{preflight_summary.get('required_failed')}`",
            f"- optional_attention: `{preflight_summary.get('optional_attention')}`",
            f"- ok/blocked/warn: `{preflight_summary.get('ok_count')}` / "
            f"`{preflight_summary.get('blocked_count')}` / `{preflight_summary.get('warn_count')}`",
            f"- unexpected fatal fallback check: `{str(preflight_fatal_fallback).lower()}`",
        ]
    )
else:
    lines.append("- preflight.json missing")
lines.extend(
    [
        "",
        "## Live snapshot adapter",
        f"- Exit: `{snapshot_exit}`",
    ]
)
if snapshot_status:
    lines.extend(
        [
            f"- Snapshot OK: `{str(snapshot_status.get('ok')).lower()}`",
            f"- Fresh: `{str(snapshot_status.get('fresh')).lower()}`",
            f"- Errors: `{snapshot_status.get('errors')}`",
        ]
    )
elif snapshot_out:
    lines.append("- Snapshot validation report missing")
else:
    lines.append("- Not requested; set AL106_SNAPSHOT to one complete exporter snapshot path")
lines.extend(
    [
        "",
        "## Boundaries",
        "",
        "- Ran as tradercodex (not root); no service/systemd/ACL/paper-runtime change.",
        "- Original AL106 ZIP and validation workspace were not written by this script.",
        "- A required `data.readable` blocker is a valid fail-closed result, not a crash.",
        "- This validation does not claim profitability or Stage B/C/E approval.",
        f"- Unexpected failure: `{str(unexpected_failure).lower()}`",
        "",
    ]
)
summary = "\n".join(lines)
(work / "SUMMARY.md").write_text(summary, encoding="utf-8")
print(summary)
raise SystemExit(1 if unexpected_failure else 0)
PY
