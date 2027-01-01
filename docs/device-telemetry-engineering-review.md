# Device Reliability and Performance: engineering review outline

Target duration: 6-8 minutes.

## 1. Problem

A failure can be isolated to one device, shared by a hardware/build cohort, or
associated with a driver version. Aggregate crash totals cannot distinguish
those cases. A machine that feels slow also needs trace-level investigation,
not just a telemetry dashboard.

## 2. System overview

The local Windows collector inventories the device and drivers, samples Event
Log and battery data, and captures ETW. Raw ETL stays local. WPA is used to
inspect CPU, disk and DPC/ISR stacks; exported tables are summarised by the
local analyser. A reviewed JSON report is uploaded to IntegrationHub.

IntegrationHub validates and stores each report idempotently, then groups the
latest snapshot per device by OEM, model and Windows build. It calculates
exposure-normalised rates and emits candidate comparisons only when sample
support is adequate.

## 3. Engineering trade-offs

- Metadata upload instead of raw ETL upload: smaller data exposure and simpler
  retention, at the cost of requiring local WPA investigation.
- Latest snapshot per device instead of treating each upload as a new machine:
  accurate current cohort counts, with historical report volume shown separately.
- Minimum cohort sizes and rates instead of raw counts: fewer false alerts,
  but more cases remain unclassified when the fleet is small.
- WMI battery samples instead of a system-wide automated power-plan change:
  no surprise configuration changes, but measurements need controlled manual
  runs and may vary by hardware.

## 4. Validation plan

Show parser and aggregation tests, schema bounds, idempotent ingestion, and
minimum-sample tests. Then show the Windows validation checklist for a native
endpoint run. Do not present fixture data as a live OEM dataset.

## 5. Performance / power investigation loop

Observe the symptom, reproduce a named workload, inspect the trace in WPA,
form one hypothesis, change one item, then repeat and compare. Report absolute
measurements and variation, not just percentage improvement.

## 6. Current limits and next decision

A real ETL capture, WPA stack analysis, repeated battery measurements and
reports from multiple physical Windows machines are still required to validate
the endpoint behaviour and any claimed optimisation. The next engineering
decision should be based on those observations, not assumed outcomes.
