"""Offline unit tests for the AL106 read-only preflight helpers.

Run in an approved Python runtime:

    python3 -B -m unittest -v test_al106_preflight.py

These tests use a temporary directory and ZIP only. They do not touch AL104 or
AL105, systemd, a service, a database, the network or an exchange.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import types
import unittest
import unittest.mock as mock
import zipfile
from pathlib import Path

import al106_preflight as preflight


class NormalizationAndHashTests(unittest.TestCase):
    def test_normalize_member_name_accepts_relative_paths(self):
        self.assertEqual(preflight.normalize_member_name("a/./b.txt"), "a/b.txt")
        self.assertEqual(preflight.normalize_member_name("dir\\\\file.txt"), "dir/file.txt")
        self.assertEqual(preflight.normalize_member_name("folder/"), "folder")

    def test_normalize_member_name_rejects_traversal_and_absolute(self):
        self.assertIsNone(preflight.normalize_member_name("../x"))
        self.assertIsNone(preflight.normalize_member_name("a/../../x"))
        self.assertIsNone(preflight.normalize_member_name("/etc/passwd"))
        self.assertIsNone(preflight.normalize_member_name("C:/x"))
        self.assertIsNone(preflight.normalize_member_name(""))

    def test_sha256_file_matches_known_digest(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "a.txt"
            path.write_bytes(b"abc")
            result = preflight.sha256_file(path, 1024)
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["sha256"],
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        )
        self.assertEqual(result["bytes"], 3)


class ManifestAndLogTests(unittest.TestCase):
    def test_parse_manifest_counts_invalid_and_unsafe_lines(self):
        hash_a = "a" * 64
        hash_b = "b" * 64
        hash_c = "c" * 64
        text = (
            "# comment\n"
            f"{hash_a}  ok.txt\n"
            f"{hash_b} *folder/other.txt\n"
            "not a manifest line\n"
            f"{hash_c}  ../escape.txt\n"
        )
        parsed = preflight.parse_sha256_manifest(text)
        self.assertEqual(
            [item["name"] for item in parsed["entries"]],
            ["ok.txt", "folder/other.txt"],
        )
        self.assertEqual(parsed["invalid_lines"], [4])
        self.assertEqual(parsed["unsafe"][0]["name"], "../escape.txt")
        self.assertEqual(parsed["manifest_lines"], 4)

    def test_parse_test_log_requires_ok_after_last_run(self):
        good = preflight.parse_test_log_tail(
            "noise\nRan 229 tests in 1.250s\n\nOK (skipped=0)\n"
        )
        self.assertEqual(good, {"tests": 229, "ok": True, "failed": False})
        bad = preflight.parse_test_log_tail(
            "Ran 228 tests in 1.250s\nOK\n"
            "Ran 229 tests in 1.300s\nFAILED (failures=1)\n"
        )
        self.assertEqual(bad, {"tests": 229, "ok": False, "failed": True})

    def test_parse_systemctl_show_returns_properties(self):
        properties = preflight.parse_systemctl_show(
            "LoadState=loaded\nActiveState=active\nSubState=running\n"
        )
        self.assertEqual(properties["LoadState"], "loaded")
        self.assertEqual(properties["ActiveState"], "active")
        self.assertEqual(properties["SubState"], "running")

    def test_extract_numeric_test_claims_is_machine_readable(self):
        claims = preflight.extract_numeric_test_claims(
            {
                "tests": {"passed": 229, "failed": 0, "passed_flag": True},
                "note": "not a numeric test claim",
            }
        )
        by_path = {item["path"]: item for item in claims}
        self.assertEqual(by_path["tests.passed"]["value"], 229)
        self.assertEqual(by_path["tests.failed"]["value"], 0)
        self.assertTrue(by_path["tests.passed_flag"]["value"])

    def test_parse_iso_utc_returns_aware_datetime(self):
        parsed = preflight.parse_iso_utc("2026-12-18T02:22:34.901202+00:00")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.utcoffset().total_seconds(), 0)


class ZipAndManifestVerificationTests(unittest.TestCase):
    def _manifest_for(self, member_name: str, payload: bytes) -> str:
        return f"{hashlib.sha256(payload).hexdigest()}  {member_name}\n"

    def test_inspect_zip_verifies_manifest_and_member(self):
        payload = b"abc"
        manifest = self._manifest_for("a.txt", payload)
        manifest_hash = hashlib.sha256(manifest.encode("utf-8")).hexdigest()
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / "package.zip"
            with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("a.txt", payload)
                archive.writestr("MANIFEST.sha256", manifest)
            result = preflight.inspect_zip(
                archive_path,
                expected_manifest_sha256=manifest_hash,
                max_member_bytes=1024 * 1024,
                max_manifest_total_bytes=1024 * 1024,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["entries"], 2)
        self.assertEqual(len(result["manifest_matches"]), 1)
        verification = result["manifest_verification"][0]
        self.assertTrue(verification["parseable"])
        self.assertEqual(verification["entries_checked"], 1)
        self.assertEqual(verification["mismatches"], [])
        self.assertEqual(verification["missing"], [])

    def test_inspect_zip_fails_closed_on_traversal_member(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / "unsafe.zip"
            with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("../outside.txt", b"x")
            result = preflight.inspect_zip(
                archive_path,
                expected_manifest_sha256="0" * 64,
                max_member_bytes=1024 * 1024,
                max_manifest_total_bytes=1024 * 1024,
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["unsafe_entries"], ["../outside.txt"])

    def test_verify_manifest_against_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = b"abc"
            target = root / "a.txt"
            target.write_bytes(payload)
            manifest_text = self._manifest_for("a.txt", payload)
            manifest_path = root / "SHA256SUMS"
            manifest_path.write_text(manifest_text, encoding="utf-8")
            result = preflight.verify_manifest_against_files(
                manifest_path,
                manifest_text,
                max_total_bytes=1024 * 1024,
            )
        self.assertTrue(result["parseable"])
        self.assertEqual(result["entries_checked"], 1)
        self.assertEqual(result["mismatches"], [])
        self.assertEqual(result["missing"], [])

    def test_verify_manifest_detects_mismatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "a.txt").write_bytes(b"abc")
            manifest_text = f"{'0' * 64}  a.txt\n"
            manifest_path = root / "SHA256SUMS"
            manifest_path.write_text(manifest_text, encoding="utf-8")
            result = preflight.verify_manifest_against_files(
                manifest_path,
                manifest_text,
                max_total_bytes=1024 * 1024,
            )
        self.assertEqual(result["entries_checked"], 1)
        self.assertEqual(result["mismatches"], ["a.txt"])


class PythonRuntimeCompatibilityTests(unittest.TestCase):
    def test_inventories_do_not_pass_follow_symlinks_to_path_objects(self):
        original_is_dir = Path.is_dir
        original_is_file = Path.is_file

        def legacy_is_dir(path_self, *args, **kwargs):
            if kwargs:
                raise TypeError(
                    "Path.is_dir() got an unexpected keyword argument 'follow_symlinks'"
                )
            return original_is_dir(path_self)

        def legacy_is_file(path_self, *args, **kwargs):
            if kwargs:
                raise TypeError(
                    "Path.is_file() got an unexpected keyword argument 'follow_symlinks'"
                )
            return original_is_file(path_self)

        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            al105 = home / "AL105-research"
            al105.mkdir()
            (al105 / "REPORT_FA.md").write_text("report", encoding="utf-8")
            (home / "strategy-bank").mkdir()
            (home / "rate-guard").mkdir()
            with mock.patch.object(Path, "is_dir", legacy_is_dir), mock.patch.object(
                Path, "is_file", legacy_is_file
            ):
                bank = preflight.strategy_bank_inventory(home, al105)
                guard = preflight.rate_guard_inventory(home, [], [], [])
        self.assertTrue(bank["roots"])
        self.assertTrue(guard["paths"])

    def test_strategy_bank_inventory_real_folder_symlink_and_registry_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            al105 = home / "AL105-research"
            al105.mkdir()
            (al105 / "REPORT_FA.md").write_text("report", encoding="utf-8")
            bank_root = home / "strategy-bank"
            bank_root.mkdir()
            (bank_root / "strategy_one.py").write_text("x = 1\n", encoding="utf-8")
            link_root = home / "strategy-link"
            link_root.symlink_to(bank_root, target_is_directory=True)
            result = preflight.strategy_bank_inventory(home, al105)
        paths = {item["path"] for item in result["roots"]}
        self.assertIn(str(al105), paths)
        self.assertIn(str(bank_root), paths)
        self.assertNotIn(str(link_root), paths)
        self.assertTrue(any(item["top_level_files"] > 0 for item in result["roots"]))
        self.assertFalse(result["unified_registry_verified"])

    def test_rate_guard_inventory_real_dirs_and_references(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            guard_root = home / "rate-guard"
            guard_root.mkdir()
            (guard_root / "state.json").write_text("{}", encoding="utf-8")
            link_root = home / "guard-link"
            link_root.symlink_to(guard_root, target_is_directory=True)
            result = preflight.rate_guard_inventory(
                home,
                [{"unit": "rate-guard.service"}],
                [],
                [{"comm": "rate-guard-worker"}],
            )
        self.assertIn(str(guard_root), result["paths"])
        self.assertNotIn(str(link_root), result["paths"])
        self.assertEqual(result["unit_or_timer_names"], ["rate-guard.service"])
        self.assertEqual(result["process_names"], ["rate-guard-worker"])
        self.assertFalse(result["health_verified"])


class FilesystemSafetyTests(unittest.TestCase):
    def test_walk_limited_records_symlinks_and_does_not_follow_them(self):
        with tempfile.TemporaryDirectory() as root_temp, tempfile.TemporaryDirectory() as outside_temp:
            root = Path(root_temp)
            outside = Path(outside_temp)
            (root / "plain.txt").write_text("ok", encoding="utf-8")
            (outside / "outside.txt").write_text("outside", encoding="utf-8")
            real_dir = root / "real-dir"
            real_dir.mkdir()
            (real_dir / "inside.txt").write_text("inside", encoding="utf-8")
            (root / "linked-dir").symlink_to(outside, target_is_directory=True)
            (root / "broken-link").symlink_to(root / "missing-target")
            paths, meta = preflight.walk_limited(
                root, max_depth=3, max_entries=100, include_dirs=False
            )
        names = {path.name for path in paths}
        self.assertIn("plain.txt", names)
        self.assertIn("inside.txt", names)
        self.assertIn("linked-dir", names)
        self.assertIn("broken-link", names)
        self.assertNotIn("outside.txt", names)
        self.assertFalse(meta["truncated"])

    def test_read_text_and_tail_fail_closed_on_symlink_and_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target.txt"
            target.write_bytes(b"0123456789")
            link = root / "link.txt"
            link.symlink_to(target)
            text_result = preflight.read_text_bounded(link, 1024)
            tail_result = preflight.read_tail_text(link, 1024)
            budget_result = preflight.read_text_bounded(target, 5)
            tail_budget = preflight.read_tail_text(target, 4)
        self.assertFalse(text_result["ok"])
        self.assertEqual(text_result["error"], "symlink_not_read")
        self.assertFalse(tail_result["ok"])
        self.assertEqual(tail_result["error"], "symlink_not_read")
        self.assertFalse(budget_result["ok"])
        self.assertEqual(budget_result["error"], "file_exceeds_read_budget")
        self.assertTrue(tail_budget["ok"])
        self.assertEqual(tail_budget["text"], "6789")
        self.assertTrue(tail_budget["truncated"])

    def test_inspect_data_path_handles_broken_symlink_without_crashing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            broken = root / "broken-data"
            broken.symlink_to(root / "nowhere")
            result = preflight.inspect_data_path(broken, 300)
        self.assertTrue(result["is_symlink"])
        self.assertFalse(result["accessible"])
        self.assertFalse(result["fresh"])
        self.assertTrue(result["error"])

    def test_inspect_data_path_reports_unreadable_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "latest.json").write_text("{}", encoding="utf-8")
            with mock.patch.object(
                preflight.os, "scandir", side_effect=PermissionError("denied")
            ):
                result = preflight.inspect_data_path(root, 300)
        self.assertFalse(result["accessible"])
        self.assertIn(result["error"], {"some_paths_unreadable", "permission_or_traversal_denied"})
        self.assertTrue((result.get("summary") or {}).get("errors"))

    def test_restricted_file_permission_error_is_returned(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "restricted.txt"
            target.write_text("content", encoding="utf-8")
            with mock.patch.object(
                preflight.os, "open", side_effect=PermissionError("denied")
            ):
                result = preflight.read_text_bounded(target, 1024)
        self.assertFalse(result["ok"])
        self.assertIn("PermissionError", result["error"])

    def test_exporter_inventory_is_name_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            (home / "nobitex-exporter-output").mkdir()
            (home / "snapshot-shadow").mkdir()
            (home / "unrelated").mkdir()
            result = preflight.exporter_snapshot_inventory(home)
        names = {Path(item["path"]).name for item in result["candidates"]}
        self.assertIn("nobitex-exporter-output", names)
        self.assertIn("snapshot-shadow", names)
        self.assertNotIn("unrelated", names)
        self.assertTrue(result["contents_not_read"])
        self.assertTrue(result["needs_owner_confirmation"])


class ResearcherReadinessTests(unittest.TestCase):
    def test_readiness_inventory_is_explicitly_mention_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "AL105-research"
            root.mkdir()
            (root / "research_memory.json").write_text(
                json.dumps(
                    {
                        "consecutive_losses": 3,
                        "loss_cause": "spread and slippage",
                        "regime": "trend",
                        "BTCUSDT": "covered",
                        "ETHUSDT": "covered",
                        "ZECUSDT": "covered",
                        "unique_experiment_id": "abc123",
                        "learning_from_previous": True,
                    }
                ),
                encoding="utf-8",
            )
            result = preflight.research_readiness_summary(
                root,
                True,
                True,
                {"roots": [], "unified_registry_verified": False},
                {"found": False},
            )
        features = result["features"]
        self.assertTrue(features["three_consecutive_loss_cause"]["observed_in_text"])
        self.assertTrue(features["real_cost_spread_slippage_fee"]["observed_in_text"])
        self.assertTrue(features["adaptive_selection_by_regime"]["observed_in_text"])
        self.assertFalse(features["crash_recovery"]["observed_in_text"])
        self.assertTrue(result["asset_coverage_mentions"]["BTCUSDT"]["observed_in_text"])
        self.assertTrue(result["asset_coverage_mentions"]["ETHUSDT"]["observed_in_text"])
        self.assertTrue(result["asset_coverage_mentions"]["ZECUSDT"]["observed_in_text"])
        self.assertFalse(result["profitability"]["independent_forward_proof_observed"])
        self.assertTrue(result["scan"]["mentions_are_not_semantic_behavior_proof"])
        self.assertFalse(result["unified_strategy_registry"]["unique_experiment_ids_verified"])


class BuildReportAndCliTests(unittest.TestCase):
    def _fixture(self, temporary: str):
        base = Path(temporary)
        home = base / "home"
        home.mkdir()
        al105 = home / "AL105-research"
        al105.mkdir()
        payload = b"abc"
        manifest_text = f"{hashlib.sha256(payload).hexdigest()}  a.txt\n"
        manifest_hash = hashlib.sha256(manifest_text.encode("utf-8")).hexdigest()
        (al105 / "a.txt").write_bytes(payload)
        (al105 / "SHA256SUMS").write_text(manifest_text, encoding="utf-8")
        (al105 / "REPORT_FA.md").write_text(
            "AL105 report: 229 tests recorded; no profitability proof",
            encoding="utf-8",
        )
        (al105 / "test_al105.log").write_text(
            "noise\nRan 229 tests in 0.010s\n\nOK\n", encoding="utf-8"
        )
        zip_path = home / "AL105-AUTONOMOUS-RESEARCH-ACTIVATION-READINESS.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("a.txt", payload)
            archive.writestr("SHA256SUMS", manifest_text)
        zip_hash = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        data_path = base / "data"
        data_path.mkdir()
        (data_path / "latest.json").write_text("{}", encoding="utf-8")
        return home, al105, zip_path, zip_hash, manifest_hash, data_path

    def test_full_build_report_reaches_summary_without_crash(self):
        with tempfile.TemporaryDirectory() as temporary:
            home, al105, zip_path, zip_hash, manifest_hash, data_path = self._fixture(temporary)
            args = preflight.parse_args(
                [
                    "--home",
                    str(home),
                    "--data-path",
                    str(data_path),
                    "--zip",
                    str(zip_path),
                    "--max-data-age-seconds",
                    "3600",
                    "--max-hash-mib",
                    "4",
                    "--expected-tests",
                    "229",
                ]
            )
            systemd = {
                "available": True,
                "main_unit": preflight.MAIN_UNIT,
                "main": {
                    "LoadState": "loaded",
                    "ActiveState": "active",
                    "SubState": "running",
                },
                "units": [],
                "timers": [],
                "errors": [],
            }
            with mock.patch.object(
                preflight.os, "geteuid", return_value=1000, create=True
            ), mock.patch.object(
                preflight.os, "getegid", return_value=1000, create=True
            ), mock.patch.object(
                preflight.os, "getgroups", return_value=[], create=True
            ), mock.patch.object(
                preflight.pwd,
                "getpwuid",
                return_value=types.SimpleNamespace(pw_name=preflight.EXPECTED_USER),
            ), mock.patch.object(
                preflight, "group_name", return_value=preflight.EXPECTED_USER
            ), mock.patch.object(
                preflight, "systemd_summary", return_value=systemd
            ), mock.patch.object(
                preflight,
                "process_scan",
                return_value={"ok": True, "processes": [], "scanned": 0, "truncated": False},
            ), mock.patch.object(
                preflight,
                "resource_summary",
                return_value={
                    "load_average": [0.0],
                    "cpu_count": 1,
                    "memory": {"available_ratio": 0.5},
                    "disk": {"data_path": {"free_ratio": 0.5}},
                },
            ), mock.patch.object(
                preflight, "EXPECTED_ZIP_SHA256", zip_hash
            ), mock.patch.object(
                preflight, "EXPECTED_MANIFEST_SHA256", manifest_hash
            ):
                report = preflight.build_report(args)
        self.assertIn("summary", report)
        checks = {item["id"]: item for item in report["checks"]}
        self.assertEqual(checks["environment.identity"]["status"], "ok")
        self.assertEqual(checks["al105.tests.229"]["status"], "ok")
        self.assertEqual(checks["al105.zip.sha256"]["status"], "ok")
        self.assertEqual(checks["al105.zip.integrity"]["status"], "ok")
        self.assertEqual(checks["al105.manifest.sha256"]["status"], "ok")
        self.assertEqual(checks["data.readable"]["status"], "ok")
        self.assertEqual(checks["data.freshness"]["status"], "ok")
        self.assertTrue(report["summary"]["overall_ok"])
        self.assertIn("researcher_readiness", report)
        self.assertIn("existing_exporter_candidates", report)
        self.assertFalse(
            preflight.render_markdown(report).startswith("Traceback")
        )

    def test_cli_writes_fail_closed_report_when_expected_blockers_exist(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            home = base / "empty-home"
            home.mkdir()
            missing_data = base / "missing-live-data"
            out_dir = base / "preflight-out"
            code = preflight.main(
                [
                    "--home",
                    str(home),
                    "--data-path",
                    str(missing_data),
                    "--out",
                    str(out_dir),
                ]
            )
            json_text = (out_dir / "preflight.json").read_text(encoding="utf-8")
            markdown_text = (out_dir / "preflight.md").read_text(encoding="utf-8")
            payload = json.loads(json_text)
        self.assertEqual(code, 1)
        checks = {item["id"]: item for item in payload["checks"]}
        self.assertNotIn("preflight.execution", checks)
        self.assertEqual(checks["data.readable"]["status"], "blocked")
        self.assertFalse(payload["summary"]["overall_ok"])
        self.assertIn("BLOCKED", markdown_text)


if __name__ == "__main__":
    unittest.main()
