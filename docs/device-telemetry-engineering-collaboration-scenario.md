# Engineering collaboration scenario: Windows device reliability

This is an interview-preparation scenario showing how a fresher-level engineer
could explain collaboration around the device telemetry project. It is a
reference narrative, not a record of external reviews or named contributors.

## Project context

The project has two components:

- The Windows collector inventories the device and drivers, samples reliability
  events and power state, and keeps raw ETL files on the endpoint.
- IntegrationHub validates and stores normalised reports, then compares devices
  by OEM, model, Windows build and installed driver versions.

The engineering problem is to help support and Windows engineers tell whether
a reliability symptom is isolated to a device, follows a hardware/build cohort,
or appears across several participating cohorts. The system must also avoid
calling a correlation a root cause.

## Team setup

| Role | Responsibility |
|---|---|
| Feature engineer | Collector behaviour, telemetry contract, analysis workflow and integration |
| Backend engineer | API validation, persistence, idempotency and fleet aggregation |
| QA engineer | Contract fixtures, migration checks and Windows acceptance scenarios |
| Product/support partner | Defines the customer symptom and the evidence needed to route an investigation |
| Senior engineer / reviewer | Reviews privacy boundaries, failure classification and rollout risk |

A fresher owns a well-scoped component and asks for review on cross-component
decisions. They do not need to own the whole Windows platform or make OEM
commitments.

## Example design review

**Question:** Should the collector upload the ETL file so the backend can
investigate performance issues centrally?

**Discussion:** The trace can contain detailed process and system activity.
Uploading it by default increases privacy, retention and access-control risk.
The backend also should not need to understand every Windows-specific trace
format.

**Decision:** Keep ETL and WPA exports local. Upload a bounded normalised report
and metadata. Use WPA locally for stack and time-range analysis. This keeps the
backend platform-neutral while allowing the endpoint engineer to investigate
the actual trace.

**Trade-off:** Fleet analysis can identify where to investigate, but an engineer
must inspect the local trace to confirm the process, driver or I/O path.

## Example peer-review comments and responses

These are sample comments for a code-review exercise.

| Review comment | Engineering response |
|---|---|
| Does uploading the same report twice increase the number of devices? | Use a stable random device UUID and report identity; make exact retries idempotent and reject changed content under the same report identity. |
| Can a large OEM cohort dominate the comparison just because it has more devices? | Normalise counts by sample device-days and report both absolute counts and rates. |
| What happens when only one or two devices report a build? | Suppress cohort findings until both sides meet minimum device and observation support. |
| Why are driver errors assigned to every installed driver? | Do not assign device-level event counts to individual drivers. Compare versions only within the same driver family and hardware/build cohort, then require WPA/event-level evidence before assigning cause. |
| Does an unavailable battery measurement mean zero battery health? | Preserve unavailable measurements as null and exclude them from averages. |
| Why not upload the complete trace? | Keep ETL local and upload only normalised fields; document the data boundary and local WPA workflow. |

A strong review response explains what changed, adds a test for the failure mode,
and updates the contract or documentation. It does not just reply that the
reviewer is correct.

## Example cross-component integration issue

The collector initially reports the OS build as a display string and uses a
device-level reliability window. The backend needs a stable build value and an
explicit observation period to compare event counts fairly.

The feature engineer and backend engineer agree on:

- device.os_build as the cohort key;
- reliability.sample_window_hours as the exposure denominator;
- device_id and report_id as the ingestion idempotency identity;
- unavailable battery values represented as null;
- ETW provider/category counts without raw event payloads.

The backend rejects unknown fields and timestamps without timezone information.
The QA engineer adds fixtures for missing fields, oversized driver inventories,
duplicate reports, changed-content retries, insufficient cohort sizes and
multiple Windows builds on the same device model.

The interface change is then tested in both repositories before the feature is
considered ready for a native Windows run.

## Example QA handoff

The handoff contains the expected request shape, migration sequence, test data
for single-device and cohort cases, and acceptance scenarios for a Windows
endpoint. QA validates:

1. One device can upload multiple reports without inflating the current device count.
2. A device outlier is compared with peers on the same OEM/model/build.
3. A Windows-build signal can span several OEMs and models.
4. A multi-cohort signal requires evidence across multiple hardware/build groups.
5. Driver-version comparisons stay within the same driver family and hardware/build cohort.
6. Missing battery values do not become zero.
7. ETL files and WPA exports remain local.

The feature engineer responds to failures by reproducing the same request or
endpoint scenario, fixing the relevant layer, and adding a regression test.

## Example technical readout

A short engineering review would cover:

- **Problem:** aggregate failure counts do not identify whether a problem is
  isolated, cohort-specific, build-specific or widespread in the reporting fleet.
- **Architecture:** local Windows collector and WPA investigation, normalised
  ingestion API, owner-scoped fleet comparisons.
- **Decisions:** ETL stays local, latest report represents each device's current
  cohort, rates use sample device-days, and unsupported comparisons are suppressed.
- **Evidence:** contract and aggregation tests, matched workload measurement
  workflow, and explicit native-Windows acceptance criteria.
- **Limitations:** no external OEM/Microsoft baseline, no automatic proof of
  driver causation, and physical device validation is needed.

## First-person practice answer

"I worked on a Windows device reliability and performance project that had a
local collector and a backend fleet service. I owned the collector and the
telemetry contract, and worked through the interface with backend and QA roles.
One of the main design discussions was whether to upload complete ETL traces.
I argued for keeping those traces local because they can contain detailed
process activity, while sending only normalised reliability and device metadata
to the service.

During review, we focused on idempotent uploads, missing hardware measurements,
minimum sample sizes and whether a device-level driver error could be attributed
to a particular driver. I changed the implementation so that cohort rates use
sample device-days, small cohorts are not classified, and driver-version
comparisons stay within the same driver family and hardware/build group. The
current event counters still do not identify the responsible driver for each
event, so the output remains an investigation candidate and needs WPA evidence.

I coordinated the contract and acceptance scenarios across the collector,
backend and QA workstreams, then presented the architecture, trade-offs,
validation and remaining limits. The main lesson was that telemetry should
guide an investigation, not pretend to replace root-cause analysis."

Use this as an exercise answer. For an actual interview, keep only the
collaboration activities and decisions you can substantiate.
