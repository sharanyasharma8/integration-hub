# Illustrative performance and power investigation

> Exercise scenario only. The device, process, trace values and before/after
> measurements below are invented to demonstrate how a complete SDE
> investigation could be presented. They are not results from this repository,
> a physical Windows machine or the GitHub Actions runner.

## Symptom and scope

A support engineer reports that sign-in and the first application launch are
slow on one OEM laptop model after a Windows servicing update. Other laptop
models on the same Windows build do not show the same symptom. A second report
mentions faster-than-expected battery drain while idle.

The first task is to decide whether this is one-device behaviour, a model/driver
cohort issue, a Windows-build issue or a wider fleet regression. The team does
not start by changing drivers or disabling services.

## Observe

The collector records the machine model, Windows build, driver inventory,
reliability event counts and power state. The fleet service shows that reports
from this model/build have a higher rate of application hangs than the other
participating cohorts. The result is an investigation candidate, not proof that
the Windows update caused the issue.

A baseline WPR trace is captured during a repeatable cold sign-in and first
application launch. WPA is used to check trace quality, align the symptom
interval, and inspect CPU Usage, Disk Usage and DPC/ISR activity.

## Investigate

Illustrative WPA findings:

| Measure | Baseline example |
|---|---:|
| Trace duration | 60 seconds |
| OEM update process CPU time | 31,000 ms |
| OEM update process share of one logical CPU | 51.7% |
| Disk p95 response time during sign-in | 88 ms |
| First application launch | 8.2 seconds |

The WPA time range shows the OEM update process performing repeated metadata
scans and small disk writes while the user sign-in workload is starting. The
process is the dominant user-mode CPU consumer in the affected interval. The
disk queue is elevated during the same interval. DPC/ISR inspection does not
show a matching driver hotspot.

The hypothesis is that a background update scan is competing with the sign-in
and first-launch workload on this hardware configuration. The team checks
whether the process and driver versions differ on unaffected models before
treating the finding as model-specific.

## Improve

The proposed change is deliberately narrow:

- Coalesce duplicate update checks so the same metadata is not scanned repeatedly.
- Defer non-critical scans until the machine is idle.
- Prefer AC power for large non-urgent package downloads.
- Keep security-critical update checks and explicit user-initiated checks available.
- Add logging for the deferral reason and the time the deferred work eventually runs.

Product/support confirms the update-freshness requirement. QA checks that
security-critical checks still run, deferred work resumes, and the change does
not introduce missed updates or sign-in regressions.

## Validate

Illustrative matched before/after results:

| Measure | Before | After | Change |
|---|---:|---:|---:|
| OEM update process CPU time | 31,000 ms | 17,000 ms | 45.2% lower |
| Disk p95 response time | 88 ms | 39 ms | 55.7% lower |
| First application launch | 8.2 s | 6.5 s | 20.7% lower |
| Five-minute battery draw estimate | 11.8 W | 10.6 W | 10.2% lower |

The team repeats the same workload on the same device, Windows build, driver
versions, brightness, power scheme and background application set. It compares
the spread across several runs rather than selecting the best result. It also
checks an unaffected model and confirms that update freshness and reliability
do not regress.

The change is retained only if the performance/power improvement is repeatable
and the update workflow still meets its requirements. Otherwise, the team
reverts the change and returns to WPA evidence.

## How the investigation maps to the product

| Stage | Evidence |
|---|---|
| Observe | Collector report and fleet cohort summary |
| Investigate | WPR ETL inspected in WPA; process, disk and DPC/ISR evidence |
| Hypothesise | One time-aligned process and I/O path consistent with the symptom |
| Improve | Coalesced and deferred non-critical update work |
| Validate | Matched repeated traces and battery samples, plus QA regression checks |
| Deliver | Product/support decision, QA acceptance and engineering readout |

## Interview positioning

"I investigated a device-specific sign-in and battery issue rather than treating
the fleet average as the diagnosis. The first comparison suggested the symptom
was concentrated in one OEM/model/Windows-build cohort. I captured a baseline
ETW trace and used WPA to correlate CPU and disk activity during the affected
sign-in interval. The evidence pointed to repeated background update scans
running alongside the user workload, while the DPC/ISR view did not show a
corresponding driver hotspot.

I proposed coalescing duplicate scans and deferring non-critical work until
idle, with large downloads preferring AC power. I worked through the update
freshness requirements with Product/support and asked QA to verify that
security-critical checks and deferred work still completed. We compared repeated
before/after traces and battery samples under matched conditions, then reviewed
regressions before retaining the change.

The important part was following the full loop: telemetry narrowed the scope,
WPA supported the root-cause hypothesis, a small change addressed the observed
workload, and repeatable measurements plus QA checks determined whether to keep
it."

Replace every illustrative value and scenario detail with evidence from an
actual trace before using it as a factual project achievement.
