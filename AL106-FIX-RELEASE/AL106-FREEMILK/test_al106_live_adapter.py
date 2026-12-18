"""Offline tests for the AL106 existing-exporter snapshot adapter.

These tests create a temporary snapshot only. They do not read
/var/lib/nobitex-shadow-v2, systemd, accounts, a network or an exchange.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import al106_live_snapshot_adapter as adapter
import al106_preflight as preflight


def valid_snapshot_payload() -> dict:
    return {
        "schema": adapter.SNAPSHOT_SCHEMA,
        "snapshot_at_utc": preflight.iso_utc(),
        "complete": True,
        "contains_account_data": False,
        "assets": {
            "BTCUSDT": {
                "orderbook": {"bids": [], "asks": []},
                "spread": 0.0,
                "liquidity": {"ok": True},
                "regime": "unknown",
            },
            "ETHUSDT": {
                "orderbook": {"bids": [], "asks": []},
                "spread": 0.0,
                "liquidity": {"ok": True},
                "regime": "unknown",
            },
            "ZECUSDT": {
                "orderbook": {"bids": [], "asks": []},
                "spread": 0.0,
                "liquidity": {"ok": True},
                "regime": "unknown",
            },
        },
    }


class SnapshotAdapterTests(unittest.TestCase):
    def test_valid_fresh_snapshot_is_accepted(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "snapshot.json"
            path.write_text(json.dumps(valid_snapshot_payload()), encoding="utf-8")
            result = adapter.validate_snapshot(path, 300)
        self.assertTrue(result["ok"])
        self.assertTrue(result["fresh"])
        self.assertEqual(result["errors"], [])
        self.assertFalse(result["contains_account_data"])

    def test_stale_incomplete_and_missing_asset_fail_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "snapshot.json"
            payload = valid_snapshot_payload()
            payload["snapshot_at_utc"] = "2020-01-01T00:00:00Z"
            payload["complete"] = False
            del payload["assets"]["ZECUSDT"]
            path.write_text(json.dumps(payload), encoding="utf-8")
            result = adapter.validate_snapshot(path, 300)
        self.assertFalse(result["ok"])
        self.assertFalse(result["fresh"])
        self.assertIn("snapshot_not_marked_complete", result["errors"])
        self.assertIn("asset_missing:ZECUSDT", result["errors"])

    def test_adapter_refuses_symlink_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target.json"
            target.write_text(json.dumps(valid_snapshot_payload()), encoding="utf-8")
            link = root / "snapshot.json"
            link.symlink_to(target)
            result = adapter.validate_snapshot(link, 300)
        self.assertFalse(result["ok"])
        self.assertTrue(any(item.startswith("read:symlink_not_read") for item in result["errors"]))

    def test_cli_writes_report_when_snapshot_is_valid(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "snapshot.json"
            path.write_text(json.dumps(valid_snapshot_payload()), encoding="utf-8")
            out = root / "out"
            code = adapter.main(["--snapshot", str(path), "--out", str(out)])
            report = json.loads((out / "live-snapshot.json").read_text(encoding="utf-8"))
            markdown = (out / "live-snapshot.md").read_text(encoding="utf-8")
        self.assertEqual(code, 0)
        self.assertTrue(report["ok"])
        self.assertIn("read-only exporter snapshot", markdown)


if __name__ == "__main__":
    unittest.main()
