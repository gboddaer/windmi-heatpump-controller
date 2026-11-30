# Continuous Telemetry Retention Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record bounded-age hydronic samples continuously, retain 30 days of daily raw CSV files, and retain permanent day/night monthly summaries.

**Architecture:** Extend each normal controller poll with a bounded sequential hydronic sample and expose it through `/api/status`. A separate GET-only Python service archives each new status sequence, aggregates valid intervals into local day/night periods, rotates daily raw files after 30 days, and updates permanent monthly CSV summaries.

**Tech Stack:** C++17, GoogleTest, Mongoose HTTP/JSON, Python 3 standard library, unittest, CSV, systemd.

**Spec:** `docs/superpowers/specs/2026-11-30-continuous-telemetry-retention.md`

## Global Constraints

- Use test-driven development and observe each new test fail before implementation.
- Never open a second Modbus connection while `windmi-control` is running; the logger uses only `GET /api/status`.
- Preserve existing top-level API fields and all control behavior.
- Day is local time 07:00–22:00; night is 22:00–07:00.
- Integrate only valid consecutive intervals no longer than 90 seconds; report gaps instead of extrapolating.
- Electrical energy remains labelled an estimate using raw current divided by two and power factor 0.90.
- Preserve signed water-side power so defrost can subtract heat.
- Keep raw files for 30 local dates and monthly summary files indefinitely.
- Do not create live warnings, force pump operation, change hydraulic controls, or infer backup-heater activation.

## Review Focus

- A controller restart can reset `statusSequence`; the logger must accept the new stream without duplicating the last pre-restart snapshot.
- A local clock or DST transition can repeat or skip wall-clock times; intervals must still be split into the correct local periods without double counting.
- A corrupt existing raw or monthly CSV must be preserved and reported, not overwritten or used as authority.
- A 31-day month must retain day 1 in its permanent summary even after raw day 1 ages out of the 30-day window.
- A stale HTTP snapshot must not create repeated energy or runtime when its `statusSequence` has not advanced.

---

### Task 1: Bounded hydronic sample in the control loop

**Files:**
- Modify: `include/core/ControlLoop.hpp`
- Modify: `src/core/ControlLoop.cpp`
- Modify: `tests/core/test_control_loop.cpp`
- Modify: `tests/core/test_control_loop_errors.cpp`

**Interfaces:**
- Produces: `windmi::HydronicSample` stored as `StatusSnapshot::hydronic_sample`.
- Produces fields: `valid`, `captured_at_epoch_ms`, `sample_span_ms`, `leaving_water_temp`, `entering_water_temp`, `water_flow`, `pump_command`, four per-reading validity flags, and four `offset_ms` values from sample start.
- Existing `StatusSnapshot` temperature, flow and heat-output fields remain authoritative compatibility fields populated from the same reads.

- [ ] **Step 1: Write failing successful-sample tests**

Add `ControlLoopTest.HydronicSampleUsesConsecutiveFreshReads` asserting that a normal poll:

- reads `REG_LEAVING_WATER_TEMP`, `REG_BEFORE_BACKUP_HEATER_TEMP`, `REG_ENTERING_WATER_TEMP`, `REG_WATER_FLOW`, and address `0x0055` consecutively in that order;
- exposes outlet 52.2°C, inlet 44.0°C, flow 0.61 m³/h and pump command 100;
- sets all four validity flags and aggregate `valid` true;
- reports non-negative per-read offsets in read order and `sample_span_ms` at least the final offset;
- gives `captured_at_epoch_ms` from the injected wall clock.

- [ ] **Step 2: Run the focused test and verify RED**

Run: `cmake --build build -j2 && ctest --test-dir build -R '^test_control_loop$' --output-on-failure`

Expected: FAIL because `HydronicSample` and the dedicated pump-command read do not exist.

- [ ] **Step 3: Implement the minimal successful sample**

Add `HydronicSample` to `include/core/ControlLoop.hpp`. In `ControlLoop::readStatus`, preserve the required leaving/before-heater adjacency, then read entering temperature, water flow and `0x0055` immediately afterward. Timestamp each attempted read with `nowMs()`, record the total span, set the capture wall time with `wallNowMs()`, and remove the later duplicate water-flow read.

A failed optional pump-command read must not make the whole device offline or invalidate temperature/flow heat calculation; it makes only the aggregate hydronic sample invalid.

- [ ] **Step 4: Run the focused test and verify GREEN**

Run: `ctest --test-dir build -R '^test_control_loop$' --output-on-failure`

Expected: PASS.

- [ ] **Step 5: Write failing partial-read tests**

Add tests asserting that failures of entering temperature, leaving temperature, flow and pump command independently clear only their validity fields; existing critical-read behavior remains unchanged; failed flow or temperature prevents valid water-side output; failed pump command does not.

- [ ] **Step 6: Run the error tests and verify RED**

Run: `ctest --test-dir build -R 'test_control_loop(_errors)?$' --output-on-failure`

Expected: at least one new partial-read assertion fails.

- [ ] **Step 7: Implement partial validity semantics**

Set each field only from its own successful read, compute aggregate validity from all four required values, and retain the existing signed heat-output calculation from valid temperature and flow values even when pump command is unavailable.

- [ ] **Step 8: Run control-loop tests and commit**

Run: `ctest --test-dir build -R 'test_control_loop(_errors)?$' --output-on-failure`

Expected: PASS.

Commit:

```bash
git add include/core/ControlLoop.hpp src/core/ControlLoop.cpp tests/core/test_control_loop.cpp tests/core/test_control_loop_errors.cpp
git commit -m "Add coherent hydronic status samples"
```

### Task 2: Hydronic sample HTTP contract

**Files:**
- Create: `include/web/HydronicSampleJson.hpp`
- Modify: `src/web/WebServer.cpp`
- Modify: `tests/web/test_diagnostics_http.cpp`

**Interfaces:**
- Consumes: `StatusSnapshot::hydronic_sample` from Task 1.
- Produces: `windmi::hydronicSampleJson(const StatusSnapshot&) -> std::string`.
- Produces: top-level `/api/status.hydronicSample` with `valid`, `capturedAtEpochMs`, `sampleSpanMs`, value/validity/offset fields, `deltaC`, signed `heatOutputW`, `heatOutputValid`, mode context, compressor raw value, outdoor temperature, `acPowerW`, `powerValid`, and the existing calibration label.

- [ ] **Step 1: Write a failing HTTP contract test**

Add `DiagnosticsHttpTest.StatusReturnsBoundedHydronicSample` asserting exact JSON paths and values for a populated status. Add `StatusReturnsNullForInvalidHydronicValues` asserting invalid values are JSON `null`, not synthetic zeroes.

- [ ] **Step 2: Run the HTTP test and verify RED**

Run: `cmake --build build -j2 && ctest --test-dir build -R '^test_diagnostics_http$' --output-on-failure`

Expected: FAIL because `hydronicSample` is absent.

- [ ] **Step 3: Implement the JSON helper and endpoint field**

Serialize finite valid values only. Keep pump command explicitly named `pumpCommandRaw` and include `pumpCommandIsFeedback:false`. Use `estimatedElectricalInput:true` and copy the existing power-calibration string verbatim.

- [ ] **Step 4: Run HTTP and compatibility tests**

Run: `ctest --test-dir build -R 'test_(diagnostics_http|web_server_api|ui_diagnostics|ui_power)$' --output-on-failure`

Expected: PASS with existing top-level fields unchanged.

- [ ] **Step 5: Commit**

```bash
git add include/web/HydronicSampleJson.hpp src/web/WebServer.cpp tests/web/test_diagnostics_http.cpp
git commit -m "Expose bounded hydronic samples over HTTP"
```

### Task 3: Interval splitting and energy aggregation

**Files:**
- Create: `tools/telemetry_archive.py`
- Create: `tests/tools/test_telemetry_archive.py`
- Modify: `tests/tools/CMakeLists.txt`

**Interfaces:**
- Produces: `TelemetrySample.from_status(payload: dict, received_at: datetime) -> TelemetrySample`.
- Produces: `split_interval(start: datetime, end: datetime, tz: tzinfo) -> list[PeriodSlice]`.
- Produces: `PeriodAccumulator.add(previous: TelemetrySample, current: TelemetrySample, slice: PeriodSlice) -> None`.
- Produces summary fields defined by the spec, including covered/expected seconds, temperature statistics, estimated input/output kWh, energy-weighted COP and mode durations.

- [ ] **Step 1: Write failing parsing and duplicate-sequence tests**

Test valid/invalid JSON values, finite-number rejection, explicit calibration propagation, repeated `(statusSequence, capturedAtEpochMs)` suppression, and acceptance of a lower sequence when its capture timestamp is newer, as occurs after a controller restart.

- [ ] **Step 2: Run the Python test and verify RED**

Run: `python3 tests/tools/test_telemetry_archive.py -v`

Expected: FAIL because the module does not exist.

- [ ] **Step 3: Implement sample parsing and stream identity**

Use Python standard-library dataclasses only. Skip an exact repeated sequence/capture pair. Accept a lower sequence when its capture timestamp is newer than the last accepted sample, representing a controller restart.

- [ ] **Step 4: Run parsing tests and verify GREEN**

Run: `python3 tests/tools/test_telemetry_archive.py -v`

Expected: parsing tests PASS.

- [ ] **Step 5: Write failing boundary and aggregation tests**

Cover:

- 06:59:30–07:00:30 split equally between night and day;
- 21:59:30–22:00:30 split equally between day and night;
- midnight and month rollover;
- spring-forward and fall-back transitions using `zoneinfo`;
- a 91-second interval recorded as uncovered, with no energy added;
- signed negative defrost heat;
- left-endpoint electrical integration;
- energy-weighted COP as output kWh divided by input kWh, never average instantaneous COP;
- nonzero pump command plus zero flow recorded as evidence but not labelled a fault.

- [ ] **Step 6: Run aggregation tests and verify RED**

Run: `python3 tests/tools/test_telemetry_archive.py -v`

Expected: new boundary/aggregation tests FAIL.

- [ ] **Step 7: Implement splitting and accumulators**

Use timezone-aware datetimes and split at 07:00, 22:00, midnight and UTC-offset transitions. Compute elapsed seconds between UTC instants, not naive local-wall subtraction. Weight temperatures and flow by valid covered seconds. Record expected period duration from actual local boundaries so DST days report correct coverage.

- [ ] **Step 8: Run Python tests and register them with CTest**

Run:

```bash
python3 tests/tools/test_telemetry_archive.py -v
cmake -S . -B build
ctest --test-dir build -R '^test_telemetry_archive$' --output-on-failure
```

Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add tools/telemetry_archive.py tests/tools/test_telemetry_archive.py tests/tools/CMakeLists.txt
git commit -m "Add telemetry interval aggregation"
```

### Task 4: Daily raw files, monthly summaries and retention

**Files:**
- Modify: `tools/telemetry_archive.py`
- Modify: `tests/tools/test_telemetry_archive.py`

**Interfaces:**
- Produces: `TelemetryArchive(root: Path, timezone: ZoneInfo, retention_days: int = 30)`.
- Produces: `append(sample: TelemetrySample) -> bool`.
- Produces: `close_day(date: datetime.date) -> None`.
- Produces: `rebuild_month(year: int, month: int) -> None`.
- Produces: `prune(reference_date: datetime.date) -> list[Path]`.
- Raw path: `raw/YYYY-MM-DD.csv`; monthly path: `monthly/YYYY-MM.csv`.

- [ ] **Step 1: Write failing raw-file tests**

Assert versioned headers, one row per accepted snapshot, duplicate suppression, local-midnight rotation, prompt flush, and preservation of an incompatible/corrupt existing CSV with a raised diagnostic error.

- [ ] **Step 2: Run storage tests and verify RED**

Run: `python3 tests/tools/test_telemetry_archive.py -v`

Expected: storage tests FAIL.

- [ ] **Step 3: Implement daily raw persistence**

Use `csv.DictWriter`, schema version `1`, append-only daily files and `flush()` after each accepted row. Never silently replace an incompatible file.

- [ ] **Step 4: Run raw-file tests and verify GREEN**

Run: `python3 tests/tools/test_telemetry_archive.py -v`

Expected: raw-file tests PASS.

- [ ] **Step 5: Write failing monthly and retention tests**

Assert:

- closed days create `day`, `night` and `total` rows;
- total values are recomputed from accumulators rather than averaging display values;
- rebuilding a day/month is idempotent;
- summary replacement uses temporary file plus atomic rename;
- a corrupt or incompatible monthly file is preserved and reported rather than overwritten;
- the previous month is marked final at month rollover;
- day 1 of a 31-day month remains in the monthly file when raw day 1 is pruned;
- with reference date `D`, raw dates before `D - 29 days` are removed even when some intervening dates have no file;
- boundary intervals use the prior day's last sample and following day's first sample when their separation is at most 90 seconds;
- raw deletion occurs only after the corresponding summary update succeeds;
- monthly files are never pruned.

- [ ] **Step 6: Run monthly/retention tests and verify RED**

Run: `python3 tests/tools/test_telemetry_archive.py -v`

Expected: monthly/retention tests FAIL.

- [ ] **Step 7: Implement monthly summaries and pruning**

Recompute closed-day rows from raw data plus the adjacent boundary samples, merge them by `(date, period)`, sort deterministically, and atomically replace the monthly CSV. Finalize the prior date before pruning by reference calendar date. Preserve all monthly files indefinitely.

- [ ] **Step 8: Run storage tests and commit**

Run: `python3 tests/tools/test_telemetry_archive.py -v`

Expected: PASS.

Commit:

```bash
git add tools/telemetry_archive.py tests/tools/test_telemetry_archive.py
git commit -m "Persist rotating telemetry archives"
```

### Task 5: Continuous GET-only service and five-day report

**Files:**
- Modify: `tools/telemetry_archive.py`
- Modify: `tests/tools/test_telemetry_archive.py`
- Create: `contrib/windmi-telemetry.service`
- Create: `docs/telemetry.md`
- Modify: `README.md`

**Interfaces:**
- Produces CLI subcommands:
  - `run --base-url URL --root PATH --timezone NAME --interval SECONDS`;
  - `report --root PATH --timezone NAME --days 5 [--as-of YYYY-MM-DD]`.
- `run` defaults: URL `http://127.0.0.1:8080`, root `/var/lib/windmi/telemetry`, local timezone, poll interval 5 seconds.
- `report` prints date, period, outdoor average/min/max, estimated input kWh and coverage percentage; current partial day is calculated from raw data without marking it final.

- [ ] **Step 1: Write failing HTTP-loop and report tests**

Use a local fake HTTP server to assert GET-only requests, retry after connection failure, duplicate response suppression and clean SIGTERM. Assert the five-day report displays unavailable dates as `N/A`, does not turn missing data into zero, and labels kWh as estimated.

- [ ] **Step 2: Run service/report tests and verify RED**

Run: `python3 tests/tools/test_telemetry_archive.py -v`

Expected: service/report tests FAIL.

- [ ] **Step 3: Implement CLI loop and report**

Use `urllib.request`, signal handlers and bounded retry logging. The logger must not import or instantiate any Modbus client. Implement `report` from permanent summaries plus the current raw day.

- [ ] **Step 4: Run CLI tests and verify GREEN**

Run: `python3 tests/tools/test_telemetry_archive.py -v`

Expected: PASS.

- [ ] **Step 5: Write and test the systemd unit**

Create `contrib/windmi-telemetry.service` with `User=gbo`, `StateDirectory=windmi`, `After=windmi-control.service`, `Wants=windmi-control.service`, `Restart=always`, and an `ExecStart` invoking the GET-only `run` command. Add a test that parses the unit and asserts these safety properties and absence of Modbus host/port arguments.

- [ ] **Step 6: Document operation and limitations**

Document installation, paths, retention, report command, estimate limitations, gap semantics, safe coexistence with the controller, and recovery from corrupt files.

- [ ] **Step 7: Run tool tests and commit**

Run:

```bash
python3 tests/tools/test_telemetry_archive.py -v
ctest --test-dir build -R '^test_telemetry_archive$' --output-on-failure
```

Expected: PASS.

Commit:

```bash
git add tools/telemetry_archive.py tests/tools/test_telemetry_archive.py contrib/windmi-telemetry.service docs/telemetry.md README.md
git commit -m "Run continuous rotating telemetry logging"
```

### Task 6: Full verification, deployment and live evidence

**Files:**
- Modify only if a verification failure requires a tested fix.

**Interfaces:**
- Consumes all previous tasks.
- Produces a deployed controller and enabled telemetry logger with no second Modbus socket.

- [ ] **Step 1: Run the complete test suite**

Run:

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build -j2
ctest --test-dir build --output-on-failure
```

Expected: all tests PASS.

- [ ] **Step 2: Run sanitizer verification**

Use the repository's established ASan+UBSan build procedure and run the full suite.

Expected: all tests PASS with no sanitizer diagnostics.

- [ ] **Step 3: Back up deployed artifacts and state**

Create a timestamped directory under `/var/tmp/wpomp-telemetry-20261130/` containing the running binary, service units, settings, schedule and any existing telemetry directory metadata.

- [ ] **Step 4: Deploy the exact tested controller binary safely**

Gracefully stop `windmi-control`, verify its shutdown mode-5 write/read-back in logs, install the exact tested binary, restart it, and verify the normal API plus `hydronicSample`.

- [ ] **Step 5: Install and start the telemetry service**

Install `contrib/windmi-telemetry.service`, run `systemctl daemon-reload`, enable/start it, and verify creation of today's raw CSV under `/var/lib/windmi/telemetry/raw/`.

- [ ] **Step 6: Verify single-socket and GET-only safety**

Confirm only `windmi-control` holds the Modbus gateway socket to `192.168.123.10:8899`; the telemetry process must connect only to localhost port 8080.

- [ ] **Step 7: Verify fresh coherent rows and report output**

Observe at least three advancing status sequences. Confirm bounded sample spans, coherent pump/flow values, no duplicate raw rows, and run:

```bash
python3 tools/telemetry_archive.py report --root /var/lib/windmi/telemetry --days 5
```

Expected: today is partial with measured coverage; unavailable historical dates display `N/A` rather than zero.

- [ ] **Step 8: Request final code review and commit any reviewed fixes**

Use `superpowers:requesting-code-review`, rerun affected and full tests after any change, then record tested/deployed hashes and service PIDs.
