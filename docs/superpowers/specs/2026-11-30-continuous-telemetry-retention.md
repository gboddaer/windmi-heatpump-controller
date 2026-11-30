# Continuous Telemetry Retention Design

**Date:** 2026-11-30

## Goal

Continuously retain synchronized heat-pump telemetry for diagnosis and energy reporting without creating a second Modbus client. Keep raw samples for 30 local calendar days and retain monthly summaries indefinitely.

## Scope

The feature covers:

- coherent hydronic sampling in the controller;
- a GET-only continuous logger managed by systemd;
- one raw CSV per local calendar day;
- rolling 30-day raw retention;
- incremental permanent monthly CSV summaries;
- day/night reporting;
- explicit coverage, validity and estimate metadata.

It does not change heat-pump controls, pump commands, hydraulic behavior, arbitration, COP calibration or backup-heater classification.

## Architecture

### Controller sample

The controller will read the following values consecutively during each normal status poll:

1. leaving-water temperature;
2. the existing before-backup-heater diagnostic temperature, preserving its paired-read requirement;
3. entering-water temperature;
4. water flow;
5. circulation-pump command.

These are sequential Modbus reads rather than a physically atomic measurement. The controller will record the first and last read timestamps and expose the measured sample span.

`GET /api/status` will expose a `hydronicSample` object containing:

- validity and status sequence;
- capture time;
- total sample span in milliseconds;
- individual values and validity for entering temperature, leaving temperature, flow and pump command;
- individual read offsets or ages within the bounded sample;
- temperature difference;
- calculated signed water-side heat;
- operating mode, running status, compressor state and outdoor temperature;
- estimated electrical input and its existing calibration warning.

The existing top-level API fields remain for compatibility.

### Logger process

A separate logger process will poll only `GET /api/status`. It must never open a Modbus connection. A systemd service will keep it running and restart it after failures.

The logger will:

- write one row for each new `statusSequence`;
- skip repeated API snapshots;
- reconnect after controller restarts or temporary HTTP failures;
- flush rows promptly;
- write one file per local date;
- split integration intervals at period and calendar boundaries;
- avoid extrapolation across gaps.

## Storage

Default root:

```text
/var/lib/windmi/telemetry/
```

Raw samples:

```text
raw/YYYY-MM-DD.csv
```

Monthly summaries:

```text
monthly/YYYY-MM.csv
```

Raw files are retained for the most recent 30 local calendar dates. Older raw files are deleted only after their daily aggregate has been written successfully to the corresponding monthly summary.

Monthly summaries are retained indefinitely.

## Day and night definitions

- Day: 07:00 inclusive to 22:00 exclusive.
- Night: 22:00 inclusive to 07:00 exclusive.
- Boundaries use the host's local timezone.
- Intervals crossing 07:00, 22:00, midnight or a DST transition are split at the boundary.

## Integration and missing data

Power and thermal energy use left-endpoint integration, consistent with cycle COP:

```text
energy += previous_power * elapsed_time
```

An interval is usable only when:

- both endpoint snapshots are available in sequence;
- elapsed monotonic/wall time is non-negative and no more than 90 seconds;
- the relevant measurement is valid and finite.

Missing intervals are reported as uncovered time. They are never converted into zero consumption and are never extrapolated.

Signed water-side output is retained so defrost can subtract heat from the hydronic circuit.

Electrical input remains explicitly labelled an estimate based on the uncalibrated current-scaling and fixed-power-factor hypothesis.

## Monthly summary schema

Each local date has `day`, `night` and `total` rows. Rows include:

- date and period;
- expected seconds, covered seconds and coverage percentage;
- outdoor-temperature time-weighted average, minimum and maximum;
- time-weighted entering- and leaving-water temperatures;
- average water temperature difference;
- average flow while flow is valid;
- estimated electrical energy in kWh;
- estimated signed water-side energy in kWh;
- energy-weighted COP when both energies are valid and input energy is positive;
- heating, DHW, defrost and idle observed durations;
- zero-flow observed duration;
- pump-command/flow-mismatch evidence duration;
- calibration and completeness labels.

The `total` row is derived from the day and night accumulators, not from averaging their displayed values.

The monthly file is updated incrementally when each day closes. At month rollover, the previous month is marked final. Updates are idempotent so a restart can rebuild a day while its raw file remains available.

## Pump/flow evidence

The logger records pump command and measured flow but does not equate command with physical pump operation.

For the initial release, mismatch evidence is retained in summaries but does not raise a live warning or change controls. Warning thresholds will be designed only after sufficient synchronized data exists.

## Reliability

- CSV headers are versioned through a schema-version column.
- Writes use temporary files plus atomic rename for rebuilt summaries.
- Existing valid rows survive controller and logger restarts.
- Corrupt or incompatible files are preserved and reported rather than silently overwritten.
- Retention never deletes permanent monthly summaries.

## Testing

Tests will cover:

- coherent sample validity and measured span;
- failed individual Modbus reads;
- API compatibility and `hydronicSample` JSON;
- duplicate sequence suppression;
- day/night and midnight interval splitting;
- DST transitions;
- gaps longer than 90 seconds;
- signed defrost heat;
- energy-weighted COP;
- 30-day retention, including 31-day months;
- summary idempotence and restart recovery;
- corrupt-file safety;
- systemd service command and permissions.

Implementation follows test-driven development: each behavior receives a failing test before production code is added.

## Deferred work

- independent active-power calibration;
- verified backup-heater activation state;
- model-specific lower-fan presentation;
- live pump/flow warnings;
- automatic hydraulic or pump control changes.
