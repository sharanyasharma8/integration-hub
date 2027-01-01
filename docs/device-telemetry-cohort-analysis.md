# Device telemetry cohort analysis

## Goal

The fleet summary should help an engineer decide where to investigate next:
one device, a hardware and Windows-build cohort, or a driver version shared by
multiple devices. A raw count is not sufficient because larger or longer-running
cohorts naturally accumulate more events.

## Inputs and grouping

Each uploaded report contains a random device UUID, OEM manufacturer and model,
Windows version/build/architecture, installed driver inventory, a bounded
reliability sample window, power snapshot and aggregate ETW provider counts.

The backend uses the latest report per device within the selected query window
for current cohort state. It retains the number of reports received separately.
This avoids counting repeated snapshots of one machine as additional machines.
Incident counts and sample hours come from the same latest snapshot so the
numerator and denominator refer to the same report.

The compatibility matrix groups devices by manufacturer, model and Windows
build, and also displays Windows version and architecture. Driver versions are
grouped by name, provider and version.

## Normalisation

For a metric with N events observed across H sample hours:

    events per device-day = N / (H / 24)

The denominator is the sum of the declared sample windows for the devices in
that group. It is an exposure-normalised screening rate, not a customer-impact
rate. The sample windows may overlap in calendar time, so do not interpret the
denominator as unique calendar days.

## Investigation candidates

The service can emit three classes of signal:

| Scope | Comparison | Minimum support |
|---|---|---|
| Single device | Against devices with the same OEM, model and Windows build | At least 4 peers, 7 peer device-days, and at least 24 hours for the target |
| Hardware/build cohort | Against other OEM/model/build cohorts | At least 3 target devices, 3 comparison devices and 7 device-days in each side |
| Windows-build cohort | Same Windows build across OEMs/models, against other builds | At least 3 target devices, 3 comparison devices and 7 device-days in each side |
| Multi-cohort signal | Presence of the same metric across several different hardware/build cohorts | At least 10 affected devices, 3 cohorts and 14 affected device-days |
| Driver-version association | Devices with that driver version against devices without it | At least 3 devices in each side and 7 device-days in each side |

A device signal requires at least two events and a rate at least three times the
peer rate, with a minimum absolute rate difference. A hardware/build or driver
signal requires at least three events and a rate at least twice the comparison
rate, with a minimum absolute difference. These thresholds are configurable
starting points for triage, not statistically validated production thresholds.

A missing or small comparison group produces no finding. No finding does not
mean that a cohort is healthy; it may mean insufficient observations.

## How to interpret the scopes

- Single-device candidate: investigate the device, its recent driver changes,
  event timeline and local ETW stacks before broadening the issue.
- Hardware/build candidate: compare affected and unaffected device models and
  Windows builds, then check whether the same change or driver is common.
- Windows-build candidate: compare the same OS build across OEMs and models
  with other builds, reducing the chance that one OEM/model alone explains it.
- Multi-cohort signal: identify a metric present across at least three hardware/
  build groups and ten devices. This describes the uploaded fleet only, not a
  Microsoft-wide incident or a shared root cause.
- Driver-version association: compare different versions of the same driver
  family within the same OEM/model/Windows-build cohort, not machines that
  simply lack that driver.
- The current Event Log counters are device-level and do not identify the
  responsible driver for each error. The version comparison is therefore only
  a screening association. A driver-specific conclusion needs event-to-device
  attribution, version history at the event time and WPA stack evidence.
- Similar elevated signals across several cohorts can suggest a broader issue,
  but this service does not have an external population baseline and cannot
  declare a Microsoft-wide or OEM-wide incident.

## Power and compatibility interpretation

Battery health is full-charge capacity divided by design capacity where both
values are available. Discharge rate is a point-in-time WMI value. Neither metric
proves that an application, driver or power plan caused battery drain. Use the
companion local power sampling workflow for matched workload comparisons.

Compatibility cells describe only devices that have uploaded reports. They do
not imply Windows certification or complete hardware/driver test coverage.

## Privacy and data boundaries

The backend stores normalised telemetry and driver inventory. Raw ETL files,
WPA CSV exports, process command lines, user names, serial numbers and MAC
addresses are not uploaded by this workflow. Device IDs are random local UUIDs.
