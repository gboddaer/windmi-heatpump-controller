"""Continuous telemetry archive for the Windmi controller.

Reads only ``GET /api/status``. Splits integration intervals at local day/night,
midnight and UTC-offset boundaries, keeps 30 days of daily raw CSV files and
retains permanent monthly summaries.

Electrical input is an estimate: the controller derives it from an unverified
current scaling (raw / 2) and a fixed power factor of 0.90.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Optional

DAY_START_HOUR = 7
NIGHT_START_HOUR = 22
MAX_GAP_SECONDS = 90.0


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
