# Telemetry archive

Continuous, read-only collection of Windmi operating data. It exists because
intermittent faults (flow collapse, reversed water deltas, defrost and mode
changes) were being missed between manual observations.

## What it reads

Only `GET /api/status` on the controller's HTTP API. The logger never opens a
Modbus connection: `windmi-control` owns the single Modbus client and a second
client on the Waveshare gateway corrupts frames.

The controller publishes a `hydronicSample` object: entering and leaving water
temperature, flow and circulation-pump command read consecutively in one poll,
with per-reading validity, per-reading offsets and the total sampling span. The
readings are sequential, not physically simultaneous, so the span is recorded
rather than hidden.

`pumpCommandRaw` is a command, not physical feedback (`pumpCommandIsFeedback`
is always `false`). Command-versus-flow disagreement is evidence to investigate,
not a proven pump fault.

## Storage

Default root: `/var/lib/windmi/telemetry`

```text
raw/YYYY-MM-DD.csv       one file per local calendar day, newest 30 dates
monthly/YYYY-MM.csv      permanent day/night/total summaries, never pruned
```

Raw files hold one row per new `statusSequence` (about every 30 seconds) and use
schema version `1`. Duplicate HTTP responses are not stored twice.

Monthly summaries are updated when a day closes, so a 31-day month keeps its
first day even after that raw file ages out of the 30-day window. A month is
built from `day`, `night` and `total` rows; `total` is recomputed from the
accumulators, never averaged from the displayed rows.

## Day and night

- Day: 07:00 inclusive to 22:00 exclusive.
- Night: 22:00 inclusive to 07:00 exclusive.
- Local system timezone, including DST.

Intervals crossing 07:00, 22:00, midnight or a UTC-offset change are split at the
boundary. Elapsed time is computed between UTC instants, so the spring-forward
hour is not double counted and the fall-back hour is not lost.

## Missing data

An interval contributes only when its two endpoint snapshots are available and
no more than 90 seconds apart. Everything else is reported as uncovered time.

Missing data is never reported as zero consumption and is never extrapolated.
A date with no raw file is shown as `N/A`, and a period with zero coverage shows
`N/A` for energy and temperatures.

## Estimates, not measurements

`input_kwh_estimated` comes from the controller's uncalibrated AC-power
hypothesis: register current divided by two, times voltage, times a fixed power
factor of 0.90. It covers only what that register describes; it is not verified
to include the pump, the backup heater or every supply circuit.

`output_kwh` is water-side energy from flow and temperature difference, with sign
retained so defrost can subtract heat. `cop` is the energy ratio
`output_kwh / input_kwh`, never an average of instantaneous COP values.

Do not use these figures for billing or for a COP claim until an independent
active-power meter covers the whole unit.

## Operation

```bash
# continuous collection (systemd does this)
python3 tools/telemetry_archive.py run \
  --base-url http://127.0.0.1:8080 --root /var/lib/windmi/telemetry

# five-day report
python3 tools/telemetry_archive.py report --root /var/lib/windmi/telemetry --days 5

# drop raw files outside the retention window (weekly or at month rollover)
python3 tools/telemetry_archive.py prune --root /var/lib/windmi/telemetry
```

`prune` uses a calendar reference date, not a file count: with reference date
`D`, raw files older than 29 days are removed even when some intervening days
have no file. Raw files are deleted only after their monthly summary has been
written successfully.

## Install the service

```bash
sudo cp contrib/windmi-telemetry.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now windmi-telemetry
systemctl status windmi-telemetry
```

The unit runs as `gbo`, starts after `windmi-control.service`, restarts on
failure, and uses `StateDirectory=windmi`.

Installing the unit needs privilege escalation. Until it is installed, the same
GET-only command can run from the user account with a user-owned root:

```bash
mkdir -p ~/.windmi/telemetry
nohup python3 tools/telemetry_archive.py run \
  --base-url http://127.0.0.1:8080 --root ~/.windmi/telemetry --interval 5 \
  >/var/tmp/wpomp_telemetry.log 2>&1 &
```

That keeps collecting across controller restarts but does **not** survive a
reboot; install the unit to get that.

## Corrupt or incompatible files

A raw or monthly file whose header does not match this schema is preserved and
reported: the writer raises `ArchiveError` and refuses to overwrite it. If the
service stops with that error, inspect the file and move it aside deliberately;
do not delete it as a shortcut.

## Limits

- Electrical input is an uncalibrated estimate.
- Backup-heater activation is not inferred; the paired before/after temperature
  estimate remains `unvalidated`.
- The logger does not control the heat pump, change pump commands or raise live
  hydraulic warnings. Warning thresholds will follow once enough synchronized
  data exists.
- Temperature and flow sensors are not independently calibrated; a 1 °C error at
  low flow corresponds to a large apparent power error.
