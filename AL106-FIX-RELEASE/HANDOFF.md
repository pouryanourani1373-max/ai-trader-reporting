# AL106 compatibility-repair handoff — FreeMilk / OpenCode / Codex

Date UTC: 2026-12-18
Workspace: `AL106-FIX-RELEASE/`
Fixed package: `AL106-FIX-RELEASE/AL106-FREEMILK/`
Original ZIP and old validation workspace: untouched.

## What this turn established

- The real VPS error is:
  `Path.is_dir() got an unexpected keyword argument 'follow_symlinks'` at
  `strategy_bank_inventory()`.
- `home.iterdir()` yields `Path` objects; `Path.is_dir/is_file(follow_symlinks=...)`
  arrived in Python 3.13. The real server is therefore <3.13.
- A Pyodide/Python 3.11.3 micro-test in this chat reproduced the same error and
  verified the `lstat`/`O_NOFOLLOW` replacement. This is **not** the VPS suite.
- The fixed workspace contains the compatibility repair, no-follow/fail-closed
  reads, new bounded readiness/exporter inventories, 16 new tests (28 total), a
  complete VPS validation script, and an optional snapshot adapter.
- No VPS test/package/preflight result was fabricated; no systemd, ACL, account,
  data, service or Paper Runtime change was made.

## What to run on the real VPS (one command)

As `tradercodex`, not root:

```sh
bash /home/tradercodex/AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh
```

It copies the fixed package into a fresh workspace, runs all 28 tests with
`python3 -B`, regenerates the fixed package's SHA256SUMS/sidecar, builds a new
`AL106-FREEMILK-VPS-COMPAT.zip` (without rebuilding the original ZIP), runs the
real preflight, and writes `SUMMARY.md` and
`AL106-FIXED-PACKAGE.MANIFEST.json` with the actual ZIP SHA-256 and size.

If an existing exporter already produced a complete atomic snapshot, use the same
one command with its explicit path:

```sh
AL106_SNAPSHOT=/approved/path/snapshot.json \
  bash /home/tradercodex/AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh
```

Do not pass `/var/lib/nobitex-shadow-v2` itself as a snapshot; it is a 0700
owner/group data directory, not an exporter snapshot, and `tradercodex` has
`DATA_READABLE=no`, `DATA_SEARCHABLE=no`.

## What remains gated

- `data.readable`/`data.freshness` are expected to remain blocked until the owner
  approves Stage B read-only access; preflight must still produce its report and
  exit 1 without traceback.
- Stage B method is owner-selected. Prefer B0-Existing (existing narrow exporter
  output). No collector duplicate, ACL, chmod, chown or group change without
  approval.
- AL105's 229-test log and unified strategy registry must be verified by the real
  preflight; prior claims and checkpoint numbers are not execution evidence.
- Stage C/E systemd/timer/Paper Runtime activation is separately owner-approved.
  Nothing was installed/enabled in this turn.
- No independent forward profitability proof exists; native-paper `insufficient`
  evidence is separate from AL105. Do not claim profitability.

## Files to read next

- `AL106-FIX-RELEASE/REPORT_FA.md` — full Persian report, changes, tests,
  blockers and run command.
- `AL106-FIX-RELEASE/ACTIVATION_AND_ROLLBACK.md` — activation gates and rollback.
- `AL106-FIX-RELEASE/AL106-FREEMILK/al106_preflight.py` — fixed tool, version
  1.1.0.
- `AL106-FIX-RELEASE/AL106-FREEMILK/test_al106_preflight.py` — tests.
- `AL106-FIX-RELEASE/AL106-FREEMILK/al106_live_snapshot_adapter.py` and
  `test_al106_live_adapter.py` — optional live snapshot adapter/tests.
- `AL106-FIX-RELEASE/build_revised_package.py` — deterministic revised package
  builder; prints actual SHA/size.
- `AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh` — comprehensive validation command.

## Hard boundaries

```text
REAL TRADING = OFF
REAL ORDER = FALSE
EXECUTION ALLOWED = FALSE
RESEARCH ONLY = TRUE
PAID API = FALSE
AUTO APPLY = FALSE
PRODUCTION MODIFIED = FALSE
LIVE TRADING ENABLED = FALSE
PAPER RUNTIME = NOT CONNECTED
```

Do not touch `main`, existing PRs, bridge queue/allowlists, accounts, F30,
risk limits, AL104/AL105 data, existing timers or `adaptive-v8-premium.service`
without separate owner approval. Do not recreate a duplicate research version or
rebuild the original ZIP. Keep every result and report honest about what actually
ran on the VPS.
