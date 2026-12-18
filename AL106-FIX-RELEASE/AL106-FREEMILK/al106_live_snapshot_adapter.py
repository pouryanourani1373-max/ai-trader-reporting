#!/usr/bin/env python3
"""AL106 read-only adapter for an existing live-data exporter snapshot.

This is not a collector and never reads /var/lib/nobitex-shadow-v2 itself. It
consumes one explicit, complete, atomic-ready JSON snapshot produced by an existing
owner-approved exporter. It makes no network call, writes no source/account data,
and the only optional write is a new private --out report directory.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import al106_preflight as preflight

ADAPTER_VERSION = "1.0.0"
SNAPSHOT_SCHEMA = "al106-live-snapshot-v1"
REQUIRED_ASSETS = ("BTCUSDT", "ETHUSDT", "ZECUSDT")
REQUIRED_ASSET_FIELDS = ("orderbook", "spread", "liquidity", "regime")
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024


def validate_snapshot(path: Path, max_age_seconds: int) -> dict[str, Any]:
    result: dict[str, Any] = {
        "adapter_version": ADAPTER_VERSION,
        "path": str(path),
        "schema": SNAPSHOT_SCHEMA,
        "ok": False,
        "errors": [],
        "assets": {},
        "source": "existing_exporter_snapshot",
        "adapter_does_not_collect_or_call_network": True,
        "contents_not_quoted": True,
    }
    loaded = preflight.read_text_bounded(path, MAX_SNAPSHOT_BYTES)
    if not loaded.get("ok"):
        result["errors"].append(f"read:{loaded.get('error')}")
        return result
    try:
        payload = json.loads(loaded["text"])
    except ValueError as exc:
        result["errors"].append(f"json:{type(exc).__name__}")
        return result
    if not isinstance(payload, dict):
        result["errors"].append("payload_not_object")
        return result
    result["bytes_read"] = loaded.get("bytes")
    result["snapshot_at_utc"] = payload.get("snapshot_at_utc")
    result["complete"] = payload.get("complete") is True
    result["contains_account_data"] = payload.get("contains_account_data")
    if payload.get("complete") is not True:
        result["errors"].append("snapshot_not_marked_complete")
    if payload.get("contains_account_data") is not False:
        result["errors"].append("contains_account_data_not_false")
    stamp = preflight.parse_iso_utc(payload.get("snapshot_at_utc"))
    if stamp is None:
        result["errors"].append("snapshot_at_utc_unparseable")
        result["fresh"] = False
        result["age_seconds"] = None
    else:
        age = max(0.0, (preflight.utc_now() - stamp).total_seconds())
        result["age_seconds"] = round(age, 1)
        result["max_age_seconds"] = max_age_seconds
        result["fresh"] = age <= max_age_seconds
        if not result["fresh"]:
            result["errors"].append("snapshot_stale")
    assets = payload.get("assets")
    if not isinstance(assets, dict):
        result["errors"].append("assets_not_object")
        assets = {}
    for name in REQUIRED_ASSETS:
        raw = assets.get(name)
        item: dict[str, Any] = {
            "present": isinstance(raw, dict),
            "fields": {},
            "schema_valid": False,
        }
        if raw is None:
            result["errors"].append(f"asset_missing:{name}")
        elif not isinstance(raw, dict):
            result["errors"].append(f"asset_not_object:{name}")
        else:
            missing = []
            for field in REQUIRED_ASSET_FIELDS:
                present = field in raw and raw[field] is not None
                item["fields"][field] = present
                if not present:
                    missing.append(field)
            if missing:
                result["errors"].append(f"asset_fields_missing:{name}:" + ",".join(missing))
            item["schema_valid"] = not missing
        result["assets"][name] = item
    result["ok"] = not result["errors"] and result.get("fresh") is True
    return result


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# AL106 read-only exporter snapshot report",
        "",
        f"- Adapter: `{report['adapter_version']}`",
        f"- Snapshot: `{report.get('snapshot_at_utc')}`",
        f"- Age seconds: `{report.get('age_seconds')}`",
        f"- Fresh: `{str(report.get('fresh')).lower()}`",
        f"- OK: `{str(report['ok']).lower()}`",
        f"- Errors: `{len(report.get('errors', []))}`",
        "",
        "This adapter read one explicit exporter snapshot. It did not collect live "
        "data, read the private data directory, call an exchange, write source data, "
        "submit an order, or change a service/account.",
        "",
        "## Assets",
        "",
        "| Asset | Present | Schema valid |",
        "|---|---:|---:|",
    ]
    for name, item in report.get("assets", {}).items():
        lines.append(
            f"| `{name}` | {'yes' if item.get('present') else 'no'} | "
            f"{'yes' if item.get('schema_valid') else 'no'} |"
        )
    if report.get("errors"):
        lines.extend(["", "## Errors", ""])
        for error in report["errors"]:
            lines.append(f"- `{error}`")
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate one existing AL106 live snapshot without collecting it."
    )
    parser.add_argument("--snapshot", required=True, help="complete snapshot JSON path")
    parser.add_argument(
        "--max-age-seconds",
        type=int,
        default=300,
        help="freshness limit (default: 300)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="new private output directory; if omitted, print to stdout only",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print JSON when --out is omitted",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = validate_snapshot(Path(args.snapshot).expanduser(), args.max_age_seconds)
    json_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    markdown_text = render_markdown(report)
    if args.out:
        out_dir = Path(args.out).expanduser()
        try:
            out_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
            (out_dir / "live-snapshot.json").write_text(json_text, encoding="utf-8")
            (out_dir / "live-snapshot.md").write_text(markdown_text, encoding="utf-8")
        except OSError as exc:
            print(f"AL106 live adapter: cannot write output: {exc}", file=sys.stderr)
            return 2
        print(f"AL106 live adapter output: {out_dir}")
    elif args.json:
        print(json_text, end="")
    else:
        print(markdown_text, end="")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
