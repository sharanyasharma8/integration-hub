# ADR: Windows device telemetry and investigation boundaries

- Status: Accepted for this project implementation
- Scope: win-dev-doctor collector and IntegrationHub ingestion/fleet analysis

## Context

A local diagnostic tool can identify a problem on one computer, but it cannot
show whether the same failure is isolated to one device or shared by an OEM,
hardware model, Windows build or driver version. Uploading raw ETL traces would
increase storage, privacy and operational costs. Conversely, retaining only
aggregate event counts would make it difficult to investigate CPU and disk
bottlenecks.

## Decisions

### 1. Keep raw traces local

The collector captures ETW with WPR and parses metadata for its normalised
report. The original ETL remains on the endpoint. WPA CSV exports are analysed
locally. Only a user-reviewed JSON report is uploaded.

Alternative considered: uploading ETL and all WPA exports. Rejected because
traces can include detailed process and system activity and require a larger
retention, access-control and redaction design.

### 2. Use an opt-in random endpoint identifier

A random UUID is stored locally and reused by the collector. Hardware serial
numbers and MAC addresses are not used as device identifiers.

Alternative considered: deriving an ID from hardware identifiers. Rejected
because it increases linkability and is unnecessary for the cohort analysis.

### 3. Separate collection from fleet analysis

The Windows-specific collector owns PowerShell, Event Log, WPR and powercfg
operations. IntegrationHub owns authentication, payload validation, idempotent
storage and cross-device aggregation.

Alternative considered: implementing Windows collection inside the backend.
Rejected because the service does not run on the customer endpoint and should
not require Windows-only dependencies.

### 4. Use latest device snapshots and exposure-normalised rates

The fleet summary uses the latest report per device for cohort state. It
normalises event counts by reported sample device-days and separately reports
the number of historical reports received.

Alternative considered: summing every report as if each report were a new
machine. Rejected because repeated uploads would inflate cohort size and event
counts.

### 5. Treat anomaly results as triage signals

Cohort and driver comparisons require minimum sample sizes and are labelled
investigation candidates. WPA stack inspection and controlled reproduction are
needed before assigning root cause.

Alternative considered: automatically declaring a driver or OS build defective
from raw event counts. Rejected because association does not establish causality.

### 6. Measure power through controlled local runs

The collector can capture a powercfg energy report and sample battery capacity
and discharge-rate values through WMI. Before/after comparisons require the same
scenario and reject AC-powered runs.

Alternative considered: treating battery health as battery-life performance.
Rejected because battery health is not a measurement of workload energy use.
