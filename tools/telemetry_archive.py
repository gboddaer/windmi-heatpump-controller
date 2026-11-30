"""Continuous telemetry archive for the Windmi controller.

Reads only ``GET /api/status``. Splits integration intervals at local day/night,
midnight and UTC-offset boundaries, keeps 30 days of daily raw CSV files and
retains permanent monthly summaries.

Electrical input is an estimate: the controller derives it from an unverified
current scaling (raw / 2) and a fixed power factor of 0.90.
"""

from __future__ import annotations

import csv
import json
import math
import threading
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Optional

SCHEMA_VERSION = "1"
DAY_START_HOUR = 7
NIGHT_START_HOUR = 22
MAX_GAP_SECONDS = 90.0
CALIBRATION_LABEL = "estimated: AC current = raw / 2; PF = 0.90"

RAW_COLUMNS = (
    "schema_version",
    "received_at_iso",
    "status_sequence",
    "captured_at_epoch_ms",
    "sample_span_ms",
    "valid",
    "leaving_c",
    "entering_c",
    "flow_m3h",
    "pump_command",
    "input_w",
    "output_w",
    "input_estimated",
    "outdoor_c",
    "running_status_raw",
    "device_online",
)

SUMMARY_COLUMNS = (
    "schema_version",
    "date",
    "period",
    "covered_seconds",
    "expected_seconds",
    "coverage_pct",
    "outdoor_avg_c",
    "outdoor_min_c",
    "outdoor_max_c",
    "leaving_avg_c",
    "entering_avg_c",
    "delta_avg_c",
    "flow_avg_m3h",
    "input_kwh_estimated",
    "output_kwh",
    "cop",
    "heating_seconds",
    "dhw_seconds",
    "defrost_seconds",
    "zero_flow_seconds",
    "pump_flow_mismatch_seconds",
    "final",
    "calibration",
)


class ArchiveError(RuntimeError):
    """A stored file is incompatible or corrupt; it must not be overwritten."""


def _finite(value: Any) -> Optional[float]:
    """Return a finite float or None; never turn null/NaN into zero."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


@dataclass
class TelemetrySample:
    received_at: datetime
    status_sequence: int = 0
    captured_at_epoch_ms: int = 0
    sample_span_ms: int = 0
    valid: bool = False
    leaving_c: Optional[float] = None
    entering_c: Optional[float] = None
    flow_m3h: Optional[float] = None
    pump_command: Optional[int] = None
    input_w: Optional[float] = None
    output_w: Optional[float] = None
    input_estimated: bool = True
    power_calibration: str = ""
    outdoor_c: Optional[float] = None
    running_status_raw: int = 0
    device_online: bool = False

    @classmethod
    def from_status(cls, payload: dict, received_at: datetime) -> "TelemetrySample":
        hydronic = payload.get("hydronicSample") or {}
        leaving = _finite(hydronic.get("leavingWaterTemperature"))
        entering = _finite(hydronic.get("enteringWaterTemperature"))
        flow = _finite(hydronic.get("waterFlow"))
        pump_raw = _finite(hydronic.get("pumpCommandRaw"))
        pump = int(pump_raw) if pump_raw is not None else None
        valid = bool(hydronic.get("valid")) and None not in (leaving, entering, flow, pump)
        return cls(
            received_at=received_at,
            status_sequence=int(payload.get("statusSequence") or 0),
            captured_at_epoch_ms=int(hydronic.get("capturedAtEpochMs") or 0),
            sample_span_ms=int(hydronic.get("sampleSpanMs") or 0),
            valid=valid,
            leaving_c=leaving,
            entering_c=entering,
            flow_m3h=flow,
            pump_command=pump,
            input_w=_finite(hydronic.get("acPowerW"))
            if hydronic.get("powerValid")
            else None,
            output_w=_finite(hydronic.get("heatOutputW"))
            if hydronic.get("heatOutputValid")
            else None,
            input_estimated=bool(hydronic.get("estimatedElectricalInput", True)),
            power_calibration=str(hydronic.get("powerCalibration") or ""),
            outdoor_c=_finite(payload.get("outdoorTemperature")),
            running_status_raw=int(hydronic.get("runningStatusRaw") or 0),
            device_online=bool(payload.get("deviceOnline")),
        )


class SampleStream:
    """Suppresses repeated snapshots but accepts a reset sequence after restart."""

    def __init__(self) -> None:
        self._last_pair: Optional[tuple[int, int]] = None
        self._last_captured_ms: Optional[int] = None

    def accept(self, sample: TelemetrySample) -> bool:
        pair = (sample.status_sequence, sample.captured_at_epoch_ms)
        if pair == self._last_pair:
            return False
        if self._last_captured_ms is not None and sample.captured_at_epoch_ms < self._last_captured_ms:
            return False
        self._last_pair = pair
        self._last_captured_ms = sample.captured_at_epoch_ms
        return True


@dataclass(frozen=True)
class PeriodSlice:
    """One bounded slice. Bounds are UTC so subtraction never ignores DST."""

    period: str  # "day" or "night"
    day: date
    start: datetime
    end: datetime

    @property
    def date(self) -> date:
        return self.day


def elapsed_seconds(start: datetime, end: datetime) -> float:
    """Aware-instant difference; identical tzinfo objects would hide DST changes."""
    return (end.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds()


def _period_for(local: datetime) -> str:
    return "day" if DAY_START_HOUR <= local.hour < NIGHT_START_HOUR else "night"


def _next_local_boundary(local: datetime, tz: tzinfo) -> Optional[datetime]:
    candidates = []
    for offset in (0, 1):
        day = local.date() + timedelta(days=offset)
        for hour in (0, DAY_START_HOUR, NIGHT_START_HOUR):
            candidates.append(datetime(day.year, day.month, day.day, hour, tzinfo=tz))
    later = [c for c in candidates if c > local]
    return min(later) if later else None


def _next_offset_change(cursor: datetime, tz: tzinfo, limit: datetime) -> Optional[datetime]:
    """First instant after ``cursor`` whose UTC offset differs, if before ``limit``."""
    step = timedelta(minutes=15)
    probe = cursor
    offset = probe.astimezone(tz).utcoffset()
    while probe < limit:
        nxt = min(probe + step, limit)
        if nxt.astimezone(tz).utcoffset() != offset:
            low, high = probe, nxt
            while (high - low) > timedelta(seconds=1):
                mid = low + (high - low) / 2
                if mid.astimezone(tz).utcoffset() == offset:
                    low = mid
                else:
                    high = mid
            return high
        probe = nxt
    return None


def split_interval(start: datetime, end: datetime, tz: tzinfo) -> list[PeriodSlice]:
    """Split one interval at 07:00, 22:00, midnight and DST transitions."""
    if end <= start:
        return []
    slices: list[PeriodSlice] = []
    cursor = start.astimezone(timezone.utc)
    end_utc = end.astimezone(timezone.utc)
    while cursor < end_utc:
        local = cursor.astimezone(tz)
        nxt = end_utc
        boundary = _next_local_boundary(local, tz)
        if boundary is not None:
            nxt = min(nxt, boundary.astimezone(timezone.utc))
        change = _next_offset_change(cursor, tz, end_utc)
        if change is not None:
            nxt = min(nxt, change)
        if nxt <= cursor:
            nxt = min(end_utc, cursor + timedelta(seconds=1))
        slices.append(PeriodSlice(_period_for(local), local.date(), cursor, nxt))
        cursor = nxt
    return slices


@dataclass
class PeriodAccumulator:
    covered_seconds: float = 0.0
    uncovered_seconds: float = 0.0
    input_kwh: float = 0.0
    output_kwh: float = 0.0
    heating_seconds: float = 0.0
    dhw_seconds: float = 0.0
    defrost_seconds: float = 0.0
    zero_flow_seconds: float = 0.0
    pump_flow_mismatch_seconds: float = 0.0
    _outdoor_weighted: float = field(default=0.0, repr=False)
    _outdoor_seconds: float = field(default=0.0, repr=False)
    _outdoor_min: Optional[float] = field(default=None, repr=False)
    _outdoor_max: Optional[float] = field(default=None, repr=False)
    _leaving_weighted: float = field(default=0.0, repr=False)
    _entering_weighted: float = field(default=0.0, repr=False)
    _temp_seconds: float = field(default=0.0, repr=False)
    _delta_weighted: float = field(default=0.0, repr=False)
    _flow_weighted: float = field(default=0.0, repr=False)
    _flow_seconds: float = field(default=0.0, repr=False)

    def add(self, previous: TelemetrySample, current: TelemetrySample, slice: PeriodSlice) -> None:
        duration = elapsed_seconds(slice.start, slice.end)
        if duration <= 0:
            return
        elapsed = elapsed_seconds(previous.received_at, current.received_at)
        if elapsed < 0 or elapsed > MAX_GAP_SECONDS:
            self.uncovered_seconds += duration
            return
        self.covered_seconds += duration
        if previous.running_status_raw == 2:
            self.heating_seconds += duration
        elif previous.running_status_raw == 4:
            self.dhw_seconds += duration
        elif previous.running_status_raw == 7:
            self.defrost_seconds += duration

        if previous.input_w is not None:
            self.input_kwh += previous.input_w * duration / 3600.0 / 1000.0
        if previous.output_w is not None:
            self.output_kwh += previous.output_w * duration / 3600.0 / 1000.0

        if previous.outdoor_c is not None:
            self._outdoor_weighted += previous.outdoor_c * duration
            self._outdoor_seconds += duration
            self._outdoor_min = (
                previous.outdoor_c
                if self._outdoor_min is None
                else min(self._outdoor_min, previous.outdoor_c)
            )
            self._outdoor_max = (
                previous.outdoor_c
                if self._outdoor_max is None
                else max(self._outdoor_max, previous.outdoor_c)
            )

        if previous.leaving_c is not None and previous.entering_c is not None:
            self._leaving_weighted += previous.leaving_c * duration
            self._entering_weighted += previous.entering_c * duration
            self._delta_weighted += (previous.leaving_c - previous.entering_c) * duration
            self._temp_seconds += duration

        if previous.flow_m3h is not None:
            self._flow_weighted += previous.flow_m3h * duration
            self._flow_seconds += duration
            if previous.flow_m3h == 0.0:
                self.zero_flow_seconds += duration
                if previous.pump_command:
                    self.pump_flow_mismatch_seconds += duration

    def cop(self) -> Optional[float]:
        if self.input_kwh > 0:
            return self.output_kwh / self.input_kwh
        return None

    def outdoor_average(self) -> Optional[float]:
        return (
            self._outdoor_weighted / self._outdoor_seconds if self._outdoor_seconds > 0 else None
        )

    def leaving_average(self) -> Optional[float]:
        return self._leaving_weighted / self._temp_seconds if self._temp_seconds > 0 else None

    def entering_average(self) -> Optional[float]:
        return self._entering_weighted / self._temp_seconds if self._temp_seconds > 0 else None

    def delta_average(self) -> Optional[float]:
        return self._delta_weighted / self._temp_seconds if self._temp_seconds > 0 else None

    def flow_average(self) -> Optional[float]:
        return self._flow_weighted / self._flow_seconds if self._flow_seconds > 0 else None

    def outdoor_min(self) -> Optional[float]:
        return self._outdoor_min

    def outdoor_max(self) -> Optional[float]:
        return self._outdoor_max


def _iso(value: Optional[datetime]) -> str:
    return "" if value is None else value.isoformat()


def _number(value: Optional[float], digits: int = 6) -> str:
    if value is None or not math.isfinite(value):
        return ""
    return f"{value:.{digits}f}".rstrip("0").rstrip(".") if digits else str(value)


def _check_header(path: Path, expected: tuple[str, ...]) -> None:
    """Refuse to touch a file written by an incompatible version."""
    if not path.exists() or path.stat().st_size == 0:
        return
    with path.open(newline="", encoding="utf-8") as fh:
        header = next(csv.reader(fh), None)
    if tuple(header or ()) != expected:
        raise ArchiveError(f"incompatible file, preserved: {path}")


def _atomic_write_csv(path: Path, columns: tuple[str, ...], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class TelemetryArchive:
    """Daily raw CSV files with permanent monthly day/night summaries."""

    def __init__(self, root: Path, timezone: tzinfo, retention_days: int = 30):
        self.root = Path(root)
        self.tz = timezone
        self.retention_days = retention_days
        self._stream = SampleStream()
        self._last_day: Optional[date] = None

    # ---- paths ----
    def raw_path(self, day: date) -> Path:
        return self.root / "raw" / f"{day.isoformat()}.csv"

    def monthly_path(self, year: int, month: int) -> Path:
        return self.root / "monthly" / f"{year:04d}-{month:02d}.csv"

    # ---- raw persistence ----
    def append(self, sample: TelemetrySample) -> bool:
        if not self._stream.accept(sample):
            return False
        day = sample.received_at.astimezone(self.tz).date()
        path = self.raw_path(day)
        new_file = not path.exists() or path.stat().st_size == 0
        _check_header(path, RAW_COLUMNS)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(RAW_COLUMNS))
            if new_file:
                writer.writeheader()
            writer.writerow(
                {
                    "schema_version": SCHEMA_VERSION,
                    "received_at_iso": _iso(sample.received_at),
                    "status_sequence": sample.status_sequence,
                    "captured_at_epoch_ms": sample.captured_at_epoch_ms,
                    "sample_span_ms": sample.sample_span_ms,
                    "valid": sample.valid,
                    "leaving_c": _number(sample.leaving_c),
                    "entering_c": _number(sample.entering_c),
                    "flow_m3h": _number(sample.flow_m3h),
                    "pump_command": "" if sample.pump_command is None else sample.pump_command,
                    "input_w": _number(sample.input_w),
                    "output_w": _number(sample.output_w),
                    "input_estimated": sample.input_estimated,
                    "outdoor_c": _number(sample.outdoor_c),
                    "running_status_raw": sample.running_status_raw,
                    "device_online": sample.device_online,
                }
            )
            fh.flush()
        if self._last_day is not None and day > self._last_day:
            self.close_day(self._last_day)
        self._last_day = day
        return True

    def _read_raw(self, day: date) -> list[TelemetrySample]:
        path = self.raw_path(day)
        if not path.exists():
            return []
        _check_header(path, RAW_COLUMNS)
        samples = []
        with path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                samples.append(
                    TelemetrySample(
                        received_at=datetime.fromisoformat(row["received_at_iso"]),
                        status_sequence=int(row["status_sequence"] or 0),
                        captured_at_epoch_ms=int(row["captured_at_epoch_ms"] or 0),
                        sample_span_ms=int(row["sample_span_ms"] or 0),
                        valid=row["valid"] == "True",
                        leaving_c=_finite(row["leaving_c"]),
                        entering_c=_finite(row["entering_c"]),
                        flow_m3h=_finite(row["flow_m3h"]),
                        pump_command=(
                            int(row["pump_command"]) if row["pump_command"] else None
                        ),
                        input_w=_finite(row["input_w"]),
                        output_w=_finite(row["output_w"]),
                        input_estimated=row["input_estimated"] == "True",
                        outdoor_c=_finite(row["outdoor_c"]),
                        running_status_raw=int(row["running_status_raw"] or 0),
                        device_online=row["device_online"] == "True",
                    )
                )
        return samples

    def _day_samples(self, day: date) -> list[TelemetrySample]:
        samples = []
        for offset in (-1, 0, 1):
            samples.extend(self._read_raw(day + timedelta(days=offset)))
        samples.sort(key=lambda s: s.received_at.astimezone(timezone.utc))
        return samples

    def _expected_seconds(self, day: date) -> dict[str, float]:
        midnight = datetime(day.year, day.month, day.day, tzinfo=self.tz)
        day_start = datetime(day.year, day.month, day.day, DAY_START_HOUR, tzinfo=self.tz)
        night_start = datetime(day.year, day.month, day.day, NIGHT_START_HOUR, tzinfo=self.tz)
        next_midnight = datetime(
            (day + timedelta(days=1)).year,
            (day + timedelta(days=1)).month,
            (day + timedelta(days=1)).day,
            tzinfo=self.tz,
        )
        return {
            "day": elapsed_seconds(day_start, night_start),
            "night": elapsed_seconds(midnight, day_start) + elapsed_seconds(night_start, next_midnight),
        }

    def _accumulate_day(self, day: date) -> dict[str, PeriodAccumulator]:
        accumulators = {"day": PeriodAccumulator(), "night": PeriodAccumulator()}
        samples = self._day_samples(day)
        for previous, current in zip(samples, samples[1:]):
            for sl in split_interval(previous.received_at, current.received_at, self.tz):
                if sl.day == day:
                    accumulators[sl.period].add(previous, current, sl)
        return accumulators

    def _summary_rows(self, day: date) -> list[dict]:
        accumulators = self._accumulate_day(day)
        expected = self._expected_seconds(day)
        rows = []
        for period, acc in accumulators.items():
            rows.append(self._summary_row(day, period, acc, expected[period]))
        total = PeriodAccumulator()
        for acc in accumulators.values():
            total.merge(acc)
        rows.append(self._summary_row(day, "total", total, expected["day"] + expected["night"]))
        return rows

    def _summary_row(self, day: date, period: str, acc: PeriodAccumulator, expected: float) -> dict:
        coverage = (acc.covered_seconds / expected * 100.0) if expected > 0 else None
        return {
            "schema_version": SCHEMA_VERSION,
            "date": day.isoformat(),
            "period": period,
            "covered_seconds": _number(acc.covered_seconds, 3),
            "expected_seconds": _number(expected, 3),
            "coverage_pct": _number(coverage, 2),
            "outdoor_avg_c": _number(acc.outdoor_average(), 2),
            "outdoor_min_c": _number(acc.outdoor_min(), 2),
            "outdoor_max_c": _number(acc.outdoor_max(), 2),
            "leaving_avg_c": _number(acc.leaving_average(), 2),
            "entering_avg_c": _number(acc.entering_average(), 2),
            "delta_avg_c": _number(acc.delta_average(), 2),
            "flow_avg_m3h": _number(acc.flow_average(), 3),
            "input_kwh_estimated": _number(acc.input_kwh, 9),
            "output_kwh": _number(acc.output_kwh, 9),
            "cop": _number(acc.cop(), 4),
            "heating_seconds": _number(acc.heating_seconds, 1),
            "dhw_seconds": _number(acc.dhw_seconds, 1),
            "defrost_seconds": _number(acc.defrost_seconds, 1),
            "zero_flow_seconds": _number(acc.zero_flow_seconds, 1),
            "pump_flow_mismatch_seconds": _number(acc.pump_flow_mismatch_seconds, 1),
            "final": True,
            "calibration": CALIBRATION_LABEL,
        }

    def close_day(self, day: date) -> None:
        path = self.monthly_path(day.year, day.month)
        _check_header(path, SUMMARY_COLUMNS)
        existing = []
        if path.exists():
            with path.open(newline="", encoding="utf-8") as fh:
                existing = [r for r in csv.DictReader(fh) if r["date"] != day.isoformat()]
        rows = existing + self._summary_rows(day)
        rows.sort(key=lambda r: (r["date"], {"day": 0, "night": 1, "total": 2}[r["period"]]))
        _atomic_write_csv(path, SUMMARY_COLUMNS, rows)

    def rebuild_month(self, year: int, month: int) -> None:
        path = self.monthly_path(year, month)
        _check_header(path, SUMMARY_COLUMNS)
        days = []
        raw_dir = self.root / "raw"
        if raw_dir.exists():
            for raw in sorted(raw_dir.glob("*.csv")):
                try:
                    candidate = date.fromisoformat(raw.stem)
                except ValueError:
                    continue
                if candidate.year == year and candidate.month == month:
                    days.append(candidate)
        # Build everything before writing: a corrupt raw file must abort the
        # rebuild without destroying the summary that already exists.
        rows: list[dict] = []
        for day in days:
            self._read_raw(day)
            rows.extend(self._summary_rows(day))
        rows.sort(key=lambda r: (r["date"], {"day": 0, "night": 1, "total": 2}[r["period"]]))
        _atomic_write_csv(path, SUMMARY_COLUMNS, rows)

    def prune(self, reference_date: date) -> list[Path]:
        cutoff = reference_date - timedelta(days=self.retention_days - 1)
        removed = []
        raw_dir = self.root / "raw"
        if not raw_dir.exists():
            return removed
        for path in sorted(raw_dir.glob("*.csv")):
            try:
                day = date.fromisoformat(path.stem)
            except ValueError:
                continue
            if day >= cutoff:
                continue
            self.close_day(day)  # raises before deleting anything
            path.unlink()
            removed.append(path)
        return removed


def _merge(self, other: "PeriodAccumulator") -> None:
    self.covered_seconds += other.covered_seconds
    self.uncovered_seconds += other.uncovered_seconds
    self.input_kwh += other.input_kwh
    self.output_kwh += other.output_kwh
    self.heating_seconds += other.heating_seconds
    self.dhw_seconds += other.dhw_seconds
    self.defrost_seconds += other.defrost_seconds
    self.zero_flow_seconds += other.zero_flow_seconds
    self.pump_flow_mismatch_seconds += other.pump_flow_mismatch_seconds
    self._outdoor_weighted += other._outdoor_weighted
    self._outdoor_seconds += other._outdoor_seconds
    for value in (other._outdoor_min, other._outdoor_max):
        if value is not None:
            self._outdoor_min = value if self._outdoor_min is None else min(self._outdoor_min, value)
            self._outdoor_max = value if self._outdoor_max is None else max(self._outdoor_max, value)
    self._leaving_weighted += other._leaving_weighted
    self._entering_weighted += other._entering_weighted
    self._temp_seconds += other._temp_seconds
    self._delta_weighted += other._delta_weighted
    self._flow_weighted += other._flow_weighted
    self._flow_seconds += other._flow_seconds


PeriodAccumulator.merge = _merge


DEFAULT_BASE_URL = "http://127.0.0.1:8080"
DEFAULT_ROOT = "/var/lib/windmi/telemetry"
DEFAULT_INTERVAL_SECONDS = 5.0


class TelemetryCollector:
    """Polls ``GET /api/status`` and archives each new snapshot.

    It deliberately has no Modbus access: one Modbus client (windmi-control) owns
    the gateway, and a second connection corrupts frames.
    """

    def __init__(
        self,
        base_url: str,
        archive: "TelemetryArchive",
        interval: float = DEFAULT_INTERVAL_SECONDS,
        timeout: float = 5.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.archive = archive
        self.interval = interval
        self.timeout = timeout
        self.consecutive_failures = 0
        self.last_error = ""

    def poll_once(self) -> bool:
        from urllib.error import HTTPError, URLError
        from urllib.request import Request, urlopen

        request = Request(f"{self.base_url}/api/status", method="GET")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, OSError, ValueError) as exc:
            self.consecutive_failures += 1
            self.last_error = str(exc)
            return False
        self.consecutive_failures = 0
        self.last_error = ""
        received = datetime.now(tz=self.archive.tz)
        return self.archive.append(TelemetrySample.from_status(payload, received))

    def run(self, stop_event: Optional[threading.Event] = None) -> None:
        import signal

        if stop_event is None:
            stop_event = threading.Event()
        previous = {}
        for signum in (signal.SIGTERM, signal.SIGINT):
            try:
                previous[signum] = signal.getsignal(signum)
                signal.signal(signum, lambda *_: stop_event.set())
            except (ValueError, OSError):
                pass
        try:
            while not stop_event.is_set():
                try:
                    self.poll_once()
                except ArchiveError:
                    # A corrupt store stops archiving rather than overwriting it.
                    raise
                stop_event.wait(self.interval)
        finally:
            for signum, handler in previous.items():
                try:
                    signal.signal(signum, handler)
                except (ValueError, OSError):
                    pass


def _summary_for_day(root: Path, tz: tzinfo, day: date, final: bool) -> list[dict]:
    archive = TelemetryArchive(root, tz)
    # Only a day with its own raw file may produce rows. Adjacent days supply
    # boundary samples, but must never turn a missing day into zeroes.
    if not archive.raw_path(day).exists():
        return []
    rows = archive._summary_rows(day)
    for row in rows:
        row["final"] = final
    return rows


def build_report(root: Path, tz: tzinfo, days: int = 5, as_of: Optional[date] = None) -> list[dict]:
    """Rows for the last ``days`` local dates; absent dates are omitted, not zeroed."""
    root = Path(root)
    as_of = as_of or datetime.now(tz=tz).date()
    rows: list[dict] = []
    for offset in range(days - 1, -1, -1):
        day = as_of - timedelta(days=offset)
        stored = _stored_rows(root, day)
        if stored:
            rows.extend(stored)
            continue
        current = _summary_for_day(root, tz, day, final=False)
        if current:
            rows.extend(current)
    return rows


def _stored_rows(root: Path, day: date) -> list[dict]:
    path = root / "monthly" / f"{day.year:04d}-{day.month:02d}.csv"
    if not path.exists():
        return []
    _check_header(path, SUMMARY_COLUMNS)
    with path.open(newline="", encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh) if r["date"] == day.isoformat()]


def _display(value: Any) -> str:
    return "N/A" if value in (None, "") else str(value)


def format_report(rows: list[dict], days: int, as_of: date) -> str:
    header = (
        "date        period  outdoor_avg_c  outdoor_min_c  outdoor_max_c  "
        "input_kwh_estimated  coverage_pct  final"
    )
    lines = [
        f"Windmi telemetry report: last {days} days to {as_of.isoformat()}",
        "input_kwh_estimated is an estimate (AC current = raw / 2; PF = 0.90), not metered.",
        header,
    ]
    by_date: dict[str, list[dict]] = {}
    for row in rows:
        by_date.setdefault(row["date"], []).append(row)
    for offset in range(days - 1, -1, -1):
        day = (as_of - timedelta(days=offset)).isoformat()
        day_rows = by_date.get(day)
        if not day_rows:
            lines.append(f"{day}   N/A    (no telemetry retained)")
            continue
        for row in day_rows:
            covered = _finite(row.get("covered_seconds")) or 0.0
            # No covered time means no measurement: never print 0 kWh.
            kwh = "N/A" if covered <= 0 else _display(row["input_kwh_estimated"])
            lines.append(
                "{date}  {period:<6}  {avg:>12}  {low:>13}  {high:>13}  {kwh:>19}  "
                "{cov:>12}  {final}".format(
                    date=row["date"],
                    period=row["period"],
                    avg=_display(row["outdoor_avg_c"]),
                    low=_display(row["outdoor_min_c"]),
                    high=_display(row["outdoor_max_c"]),
                    kwh=kwh,
                    cov=_display(row["coverage_pct"]),
                    final=row["final"],
                )
            )
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    import argparse
    from zoneinfo import ZoneInfo

    parser = argparse.ArgumentParser(description="Windmi continuous telemetry archive")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="poll GET /api/status continuously")
    run_p.add_argument("--base-url", default=DEFAULT_BASE_URL)
    run_p.add_argument("--root", default=DEFAULT_ROOT)
    run_p.add_argument("--timezone", default=None)
    run_p.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS)

    report_p = sub.add_parser("report", help="print the day/night report")
    report_p.add_argument("--root", default=DEFAULT_ROOT)
    report_p.add_argument("--timezone", default=None)
    report_p.add_argument("--days", type=int, default=5)
    report_p.add_argument("--as-of", default=None)

    prune_p = sub.add_parser("prune", help="drop raw files older than the retention window")
    prune_p.add_argument("--root", default=DEFAULT_ROOT)
    prune_p.add_argument("--timezone", default=None)
    prune_p.add_argument("--reference", default=None)

    args = parser.parse_args(argv)
    tz = ZoneInfo(args.timezone) if args.timezone else datetime.now().astimezone().tzinfo

    if args.command == "run":
        archive = TelemetryArchive(Path(args.root), tz)
        TelemetryCollector(args.base_url, archive, interval=args.interval).run()
        return 0
    if args.command == "report":
        as_of = date.fromisoformat(args.as_of) if args.as_of else None
        rows = build_report(Path(args.root), tz, days=args.days, as_of=as_of)
        print(format_report(rows, days=args.days, as_of=as_of or datetime.now(tz=tz).date()))
        return 0
    reference = date.fromisoformat(args.reference) if args.reference else datetime.now(tz=tz).date()
    archive = TelemetryArchive(Path(args.root), tz)
    removed = archive.prune(reference)
    print(f"removed {len(removed)} raw file(s); monthly summaries are retained")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
