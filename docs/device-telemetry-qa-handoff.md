# Device telemetry QA handoff

## Purpose

This handoff defines the checks required before accepting a Windows device
reliability or performance investigation. It is intended to be usable by a QA
engineer who did not implement the collector or fleet API.

## Contract and ingestion checks

| Area | Test | Expected result |
|---|---|---|
| Identity | Upload the same report twice | Second request is idempotent |
| Conflict | Reuse report/device identity with changed content | HTTP 409 |
| Authentication | Use a key from a different integration | Request is rejected |
| Ownership | Query another user's integration | Not found / access denied |
| Validation | Send an unknown field or missing timezone | Request is rejected |
| Bounds | Send over 200 driver records or oversized report | Request is rejected |
| Privacy | Include raw ETL payload or command line | Strict schema rejects it |
| Storage | Apply migration to a clean database | Device report table and indexes exist |

## Cohort and compatibility checks

1. Use at least five distinct device UUIDs across two OEM/model/build groups.
2. Upload a second report for one device and confirm it does not increase the
   current device count.
3. Verify that the historical report count does increase.
4. Verify that the cohort numerator uses the latest snapshot and its declared
   sample window.
5. Check that two Windows builds for the same model appear as separate cells.
6. Check driver versions are grouped by name, provider and version.
7. Verify an elevated cohort is only flagged when both comparison groups meet
   minimum sample requirements.
8. Verify one high-event device is compared only with matching hardware/build
   peers and is not described as a fleet-wide regression.
9. Verify missing or zero battery capacity produces a null health value, not
   zero-percent health.
10. Verify a missing cohort baseline suppresses the finding rather than
    implying zero incidents.

## Windows endpoint checks

Run on native Windows and record the OS build, OEM/model, driver versions,
active power plan and privilege context.

- Device inventory returns manufacturer, model, OS version/build and architecture.
- Driver inventory is bounded and includes the expected display/system/network/
  storage/USB classes where present.
- Event Log collection distinguishes unreadable logs from logs with zero events.
- WPR starts, records the reproduction, stops cleanly and produces an ETL.
- tracerpt parses the ETL and returns a metadata-only summary.
- The ETL SHA-256 matches a local file hash.
- Battery fields are null when the hardware/WMI provider does not expose them.
- HTTPS upload succeeds using an enabled Integration API key.
- A failed upload does not delete local JSON or ETL evidence.

## Performance investigation acceptance

For a named workload, preserve before and after ETL files locally. Export the
same CPU, Disk Usage and, where relevant, DPC/ISR tables from WPA. Record time
range, trace duration, lost events, power state and the exact change.

A result is accepted only when:
- the same workload and capture profile were used;
- the suspected process/thread/module is visible in the relevant WPA time range;
- stacks or event sequence support the hypothesis;
- the change is isolated from unrelated configuration changes;
- repeated runs show a consistent change, with regressions also recorded.

## Power investigation acceptance

Use the same device, brightness, workload, power plan and background processes.
Run on battery for both samples. Capture the complete powercfg HTML report.
Repeat the workload after one change and compare battery-capacity delta and WMI
discharge rate. Treat a single sample as directional evidence only.

## Evidence package

Attach the normalised report JSON, test output, WPA-export analysis JSON,
before/after comparison JSON, test device/build/driver details and a short
summary of the remaining limitations. Keep raw ETL and powercfg HTML local
unless a reviewer has an approved reason and access path to inspect them.
