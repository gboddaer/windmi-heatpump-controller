"""Tests for synchronized telemetry parsing and day/night aggregation."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import telemetry_archive as ta  # noqa: E402

BERLIN = ZoneInfo("Europe/Berlin")


def status(**overrides):
    """A minimal /api/status payload with a valid hydronic sample."""
    payload = {
        "deviceOnline": True,
        "statusSequence": 10,
        "runningStatus": "heat",
        "runningMode": 2,
        "workingMode": 3,
        "outdoorTemperature": 5.0,
        "acPowerW": 2574.0,
        "powerValid": True,
        "heatOutputW": 5816.0,
        "heatOutputValid": True,
        "powerCalibration": "hypothesis: AC current = raw / 2; PF = 0.90",
        "hydronicSample": {
            "valid": True,
            "capturedAtEpochMs": 1796068800000,
            "sampleSpanMs": 240,
            "leavingWaterTemperature": 52.2,
            "enteringWaterTemperature": 44.0,
            "waterFlow": 0.61,
            "pumpCommandRaw": 100,
            "pumpCommandIsFeedback": False,
            "deltaC": 8.2,
            "heatOutputW": 5816.0,
            "heatOutputValid": True,
            "acPowerW": 2574.0,
            "powerValid": True,
            "runningModeRaw": 2,
            "runningStatusRaw": 2,
            "estimatedElectricalInput": True,
            "powerCalibration": "hypothesis: AC current = raw / 2; PF = 0.90",
        },
    }
    payload.update(overrides)
    return payload


def sample(seq, when, **sample_overrides):
    payload = status(statusSequence=seq)
    payload["hydronicSample"].update(sample_overrides)
    return ta.TelemetrySample.from_status(payload, when)


class ParsingTest(unittest.TestCase):
    def test_parses_valid_hydronic_values_and_calibration(self):
        s = ta.TelemetrySample.from_status(status(), datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN))
        self.assertTrue(s.valid)
        self.assertEqual(s.status_sequence, 10)
        self.assertAlmostEqual(s.leaving_c, 52.2)
        self.assertAlmostEqual(s.entering_c, 44.0)
        self.assertAlmostEqual(s.flow_m3h, 0.61)
        self.assertEqual(s.pump_command, 100)
        self.assertAlmostEqual(s.input_w, 2574.0)
        self.assertAlmostEqual(s.output_w, 5816.0)
        self.assertIs(s.input_estimated, True)
        self.assertIn("PF = 0.90", s.power_calibration)

    def test_rejects_missing_and_non_finite_values(self):
        payload = status()
        payload["hydronicSample"]["leavingWaterTemperature"] = None
        payload["hydronicSample"]["waterFlow"] = float("nan")
        s = ta.TelemetrySample.from_status(payload, datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN))
        self.assertFalse(s.valid)
        self.assertIsNone(s.leaving_c)
        self.assertIsNone(s.flow_m3h)

    def test_invalid_sample_is_parsed_without_inventing_zeroes(self):
        payload = status()
        payload["hydronicSample"]["valid"] = False
        payload["hydronicSample"]["enteringWaterTemperature"] = None
        s = ta.TelemetrySample.from_status(payload, datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN))
        self.assertFalse(s.valid)
        self.assertIsNone(s.entering_c)

    def test_exact_repeated_sequence_and_capture_is_suppressed(self):
        stream = ta.SampleStream()
        first = sample(10, datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN))
        self.assertTrue(stream.accept(first))
        self.assertFalse(stream.accept(first))

    def test_new_sequence_is_accepted(self):
        stream = ta.SampleStream()
        self.assertTrue(stream.accept(sample(10, datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN))))
        self.assertTrue(stream.accept(sample(11, datetime(2026, 11, 30, 12, 0, 30, tzinfo=BERLIN))))

    def test_lower_sequence_is_accepted_after_controller_restart(self):
        stream = ta.SampleStream()
        self.assertTrue(stream.accept(sample(500, datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN))))
        self.assertTrue(stream.accept(sample(1, datetime(2026, 11, 30, 12, 0, 30, tzinfo=BERLIN))))


class SplittingTest(unittest.TestCase):
    def _periods(self, slices):
        return [(p.period, p.end - p.start) for p in slices]

    def test_split_at_seven_splits_equally(self):
        slices = ta.split_interval(
            datetime(2026, 11, 30, 6, 59, 30, tzinfo=BERLIN),
            datetime(2026, 11, 30, 7, 0, 30, tzinfo=BERLIN),
            BERLIN,
        )
        self.assertEqual([p.period for p in slices], ["night", "day"])
        self.assertEqual(slices[0].end - slices[0].start, timedelta(seconds=30))
        self.assertEqual(slices[1].end - slices[1].start, timedelta(seconds=30))

    def test_split_at_twenty_two_splits_equally(self):
        slices = ta.split_interval(
            datetime(2026, 11, 30, 21, 59, 30, tzinfo=BERLIN),
            datetime(2026, 11, 30, 22, 0, 30, tzinfo=BERLIN),
            BERLIN,
        )
        self.assertEqual([p.period for p in slices], ["day", "night"])
        self.assertEqual(slices[0].end - slices[0].start, timedelta(seconds=30))
        self.assertEqual(slices[1].end - slices[1].start, timedelta(seconds=30))

    def test_split_at_midnight(self):
        slices = ta.split_interval(
            datetime(2026, 11, 30, 23, 59, 30, tzinfo=BERLIN),
            datetime(2026, 12, 1, 0, 0, 30, tzinfo=BERLIN),
            BERLIN,
        )
        self.assertEqual([p.period for p in slices], ["night", "night"])
        self.assertEqual(slices[0].date, datetime(2026, 11, 30).date())
        self.assertEqual(slices[1].date, datetime(2026, 12, 1).date())

    def test_split_at_month_rollover_is_two_dates(self):
        slices = ta.split_interval(
            datetime(2026, 11, 30, 23, 59, 0, tzinfo=BERLIN),
            datetime(2026, 12, 1, 0, 1, 0, tzinfo=BERLIN),
            BERLIN,
        )
        self.assertEqual([p.date.month for p in slices], [11, 12])

    def test_spring_forward_hour_is_not_double_counted(self):
        # 2026-03-29 02:00 CET -> 03:00 CEST: one local hour does not exist.
        slices = ta.split_interval(
            datetime(2026, 3, 29, 1, 30, tzinfo=BERLIN),
            datetime(2026, 3, 29, 3, 30, tzinfo=BERLIN),
            BERLIN,
        )
        seconds = sum((p.end - p.start).total_seconds() for p in slices)
        self.assertAlmostEqual(seconds, 3600.0)

    def test_fall_back_hour_is_not_lost(self):
        # 2026-10-25 03:00 CEST -> 02:00 CET: the 02:00 hour occurs twice, so
        # 01:30 CEST to 03:30 CET is three real hours (23:30 UTC to 02:30 UTC).
        slices = ta.split_interval(
            datetime(2026, 10, 25, 1, 30, tzinfo=BERLIN),
            datetime(2026, 10, 25, 3, 30, tzinfo=BERLIN),
            BERLIN,
        )
        seconds = sum((p.end - p.start).total_seconds() for p in slices)
        self.assertAlmostEqual(seconds, 10800.0)


class AggregationTest(unittest.TestCase):
    def test_long_gap_is_uncovered_and_adds_no_energy(self):
        acc = ta.PeriodAccumulator()
        prev = sample(1, datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN))
        cur = sample(2, datetime(2026, 11, 30, 12, 1, 31, tzinfo=BERLIN))
        for sl in ta.split_interval(prev.received_at, cur.received_at, BERLIN):
            acc.add(prev, cur, sl)
        self.assertEqual(acc.covered_seconds, 0.0)
        self.assertEqual(acc.input_kwh, 0.0)
        self.assertGreater(acc.uncovered_seconds, 0.0)

    def test_left_endpoint_electrical_integration(self):
        acc = ta.PeriodAccumulator()
        prev = sample(1, datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN), heatOutputW=6000.0)
        cur = sample(2, datetime(2026, 11, 30, 12, 1, tzinfo=BERLIN), heatOutputW=0.0)
        for sl in ta.split_interval(prev.received_at, cur.received_at, BERLIN):
            acc.add(prev, cur, sl)
        # 2574 W over 60 s is 0.0429 kWh; the next reading must not be used.
        self.assertAlmostEqual(acc.input_kwh, 2574.0 * 60 / 3600 / 1000, places=6)
        self.assertAlmostEqual(acc.output_kwh, 6000.0 * 60 / 3600 / 1000, places=6)

    def test_negative_defrost_heat_is_signed(self):
        acc = ta.PeriodAccumulator()
        prev = sample(
            1,
            datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN),
            runningStatusRaw=7,
            heatOutputW=-2000.0,
        )
        cur = sample(
            2,
            datetime(2026, 11, 30, 12, 1, tzinfo=BERLIN),
            runningStatusRaw=7,
            heatOutputW=-2000.0,
        )
        for sl in ta.split_interval(prev.received_at, cur.received_at, BERLIN):
            acc.add(prev, cur, sl)
        self.assertLess(acc.output_kwh, 0.0)
        self.assertGreater(acc.defrost_seconds, 0.0)

    def test_cop_is_energy_ratio_not_average_of_snapshots(self):
        acc = ta.PeriodAccumulator()
        start = datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN)
        readings = [
            sample(1, start, acPowerW=1000.0, heatOutputW=5000.0),
            sample(2, start + timedelta(seconds=60), acPowerW=3000.0, heatOutputW=3000.0),
            sample(3, start + timedelta(seconds=120), acPowerW=3000.0, heatOutputW=3000.0),
        ]
        for prev, cur in zip(readings, readings[1:]):
            for sl in ta.split_interval(prev.received_at, cur.received_at, BERLIN):
                acc.add(prev, cur, sl)
        # Energy ratio: (5000+3000)/2 W average over equal minutes / 2000 W average = 2.0
        # An average of instantaneous COP values would give (5.0 + 1.0) / 2 = 3.0.
        self.assertAlmostEqual(acc.cop(), 2.0, places=6)

    def test_zero_flow_with_pump_command_is_evidence_not_a_fault(self):
        acc = ta.PeriodAccumulator()
        prev = sample(
            1,
            datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN),
            waterFlow=0.0,
            pumpCommandRaw=100,
            heatOutputW=0.0,
        )
        cur = sample(
            2,
            datetime(2026, 11, 30, 12, 1, tzinfo=BERLIN),
            waterFlow=0.0,
            pumpCommandRaw=100,
            heatOutputW=0.0,
        )
        for sl in ta.split_interval(prev.received_at, cur.received_at, BERLIN):
            acc.add(prev, cur, sl)
        self.assertAlmostEqual(acc.zero_flow_seconds, 60.0)
        self.assertAlmostEqual(acc.pump_flow_mismatch_seconds, 60.0)
        self.assertFalse(hasattr(acc, "fault"))

    def test_crossing_midnight_lands_in_two_dates(self):
        acc = ta.PeriodAccumulator()
        prev = sample(1, datetime(2026, 11, 30, 23, 59, 30, tzinfo=BERLIN))
        cur = sample(2, datetime(2026, 12, 1, 0, 0, 30, tzinfo=BERLIN))
        slices = ta.split_interval(prev.received_at, cur.received_at, BERLIN)
        self.assertEqual(len(slices), 2)
        self.assertEqual(len({s.date for s in slices}), 2)


import csv
import tempfile
import unittest
from datetime import date


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.archive = ta.TelemetryArchive(self.root, BERLIN)

    def tearDown(self):
        self._tmp.cleanup()

    def _at(self, seq, when, **overrides):
        return sample(seq, when, **overrides)

    def _raw(self, day):
        return self.root / "raw" / f"{day.isoformat()}.csv"

    def _monthly(self, year, month):
        return self.root / "monthly" / f"{year:04d}-{month:02d}.csv"

    def _rows(self, path):
        with path.open(newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def test_raw_file_has_versioned_header_and_one_row_per_sample(self):
        when = datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN)
        self.assertTrue(self.archive.append(self._at(1, when)))
        self.assertTrue(self.archive.append(self._at(2, when + timedelta(seconds=30))))
        rows = self._rows(self._raw(date(2026, 11, 30)))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["schema_version"], "1")
        self.assertEqual(rows[0]["pump_command"], "100")
        self.assertEqual(rows[0]["input_estimated"], "True")

    def test_duplicate_snapshot_is_not_appended(self):
        when = datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN)
        first = self._at(1, when)
        self.assertTrue(self.archive.append(first))
        self.assertFalse(self.archive.append(first))
        self.assertEqual(len(self._rows(self._raw(date(2026, 11, 30)))), 1)

    def test_raw_rotation_at_local_midnight_creates_new_file(self):
        self.archive.append(self._at(1, datetime(2026, 11, 30, 23, 59, 30, tzinfo=BERLIN)))
        self.archive.append(self._at(2, datetime(2026, 12, 1, 0, 0, 30, tzinfo=BERLIN)))
        self.assertTrue(self._raw(date(2026, 11, 30)).exists())
        self.assertTrue(self._raw(date(2026, 12, 1)).exists())

    def test_incompatible_raw_file_is_preserved_and_reported(self):
        path = self._raw(date(2026, 11, 30))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("something,else\r\n1,2\r\n", encoding="utf-8")
        before = path.read_bytes()
        with self.assertRaises(ta.ArchiveError):
            self.archive.append(self._at(1, datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN)))
        self.assertEqual(path.read_bytes(), before)

    def _seed_day(self, day, input_w=1000.0, output_w=4000.0):
        start = datetime(day.year, day.month, day.day, 8, 0, tzinfo=BERLIN)
        for i in range(3):
            self.archive.append(
                self._at(
                    i + 1,
                    start + timedelta(minutes=i),
                    acPowerW=input_w,
                    heatOutputW=output_w,
                )
            )
        start = datetime(day.year, day.month, day.day, 23, 0, tzinfo=BERLIN)
        for i in range(3):
            self.archive.append(
                self._at(
                    i + 4,
                    start + timedelta(minutes=i),
                    acPowerW=input_w,
                    heatOutputW=output_w,
                )
            )

    def test_closed_day_creates_day_night_and_total_rows(self):
        day = date(2026, 11, 30)
        self._seed_day(day)
        self.archive.close_day(day)
        rows = self._rows(self._monthly(2026, 11))
        self.assertEqual([r["period"] for r in rows], ["day", "night", "total"])
        self.assertTrue(all(r["date"] == "2026-11-30" for r in rows))
        self.assertTrue(all(r["final"] == "True" for r in rows))

    def test_total_is_recomputed_not_average_of_displayed_rows(self):
        day = date(2026, 11, 30)
        self._seed_day(day)
        self.archive.close_day(day)
        rows = {r["period"]: r for r in self._rows(self._monthly(2026, 11))}
        day_kwh = float(rows["day"]["input_kwh_estimated"])
        night_kwh = float(rows["night"]["input_kwh_estimated"])
        total_kwh = float(rows["total"]["input_kwh_estimated"])
        self.assertAlmostEqual(total_kwh, day_kwh + night_kwh, places=8)
        self.assertNotAlmostEqual(total_kwh, (day_kwh + night_kwh) / 2, places=6)

    def test_rebuild_is_idempotent(self):
        day = date(2026, 11, 30)
        self._seed_day(day)
        self.archive.close_day(day)
        first = self._monthly(2026, 11).read_bytes()
        self.archive.close_day(day)
        self.assertEqual(self._monthly(2026, 11).read_bytes(), first)

    def test_atomic_replacement_leaves_no_temp_file(self):
        day = date(2026, 11, 30)
        self._seed_day(day)
        self.archive.close_day(day)
        leftovers = list((self.root / "monthly").glob("*.tmp"))
        self.assertEqual(leftovers, [])

    def test_incompatible_monthly_file_is_preserved_and_reported(self):
        day = date(2026, 11, 30)
        self._seed_day(day)
        path = self._monthly(2026, 11)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("legacy,format\r\n1,2\r\n", encoding="utf-8")
        before = path.read_bytes()
        with self.assertRaises(ta.ArchiveError):
            self.archive.close_day(day)
        self.assertEqual(path.read_bytes(), before)

    def test_boundary_interval_uses_adjacent_day_samples(self):
        before_midnight = self._at(1, datetime(2026, 11, 30, 23, 59, 30, tzinfo=BERLIN))
        after_midnight = self._at(2, datetime(2026, 12, 1, 0, 0, 30, tzinfo=BERLIN))
        self.archive.append(before_midnight)
        self.archive.append(after_midnight)
        self.archive.close_day(date(2026, 11, 30))
        rows = {r["period"]: r for r in self._rows(self._monthly(2026, 11))}
        self.assertGreater(float(rows["night"]["covered_seconds"]), 0.0)

    def test_prune_keeps_the_last_thirty_reference_dates(self):
        for offset in range(40):
            day = date(2026, 1, 1) + timedelta(days=offset)
            self.archive.append(
                self._at(offset + 1, datetime(day.year, day.month, day.day, 12, 0, tzinfo=BERLIN))
            )
        removed = self.archive.prune(date(2026, 2, 9))
        remaining = sorted(p.stem for p in (self.root / "raw").glob("*.csv"))
        self.assertEqual(len(remaining), 30)
        self.assertIn("2026-01-11", remaining)
        self.assertNotIn("2026-01-10", remaining)
        self.assertEqual(len(removed), 10)

    def test_prune_uses_calendar_reference_not_file_count(self):
        for iso in ("2026-01-05", "2026-01-20"):
            day = date.fromisoformat(iso)
            self.archive.append(
                self._at(1, datetime(day.year, day.month, day.day, 12, 0, tzinfo=BERLIN))
            )
        removed = self.archive.prune(date(2026, 2, 4))
        self.assertEqual([p.stem for p in removed], ["2026-01-05"])

    def test_monthly_summary_keeps_first_day_after_raw_pruning(self):
        for offset in range(31):
            day = date(2026, 1, 1) + timedelta(days=offset)
            self.archive.append(
                self._at(
                    offset + 1,
                    datetime(day.year, day.month, day.day, 12, 0, tzinfo=BERLIN),
                )
            )
        self.archive.rebuild_month(2026, 1)
        self.archive.prune(date(2026, 2, 1))
        self.assertFalse(self._raw(date(2026, 1, 1)).exists())
        dates = {r["date"] for r in self._rows(self._monthly(2026, 1))}
        self.assertIn("2026-01-01", dates)

    def test_rebuild_month_preserves_summary_when_a_raw_file_is_corrupt(self):
        good = date(2026, 1, 5)
        self.archive.append(
            self._at(1, datetime(2026, 1, 5, 12, 0, tzinfo=BERLIN))
        )
        self.archive.close_day(good)
        before = self._monthly(2026, 1).read_bytes()
        corrupt = self._raw(date(2026, 1, 6))
        corrupt.write_text("wrong,header\r\n1,2\r\n", encoding="utf-8")
        with self.assertRaises(ta.ArchiveError):
            self.archive.rebuild_month(2026, 1)
        self.assertEqual(self._monthly(2026, 1).read_bytes(), before)

    def test_prune_keeps_raw_when_summary_update_fails(self):
        day = date(2026, 1, 1)
        self.archive.append(
            self._at(1, datetime(2026, 1, 1, 12, 0, tzinfo=BERLIN))
        )
        path = self._monthly(2026, 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("legacy,format\r\n1,2\r\n", encoding="utf-8")
        with self.assertRaises(ta.ArchiveError):
            self.archive.prune(date(2026, 3, 1))
        self.assertTrue(self._raw(day).exists())


import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class _Handler(BaseHTTPRequestHandler):
    payload = b"{}"
    requests: list = []

    def do_GET(self):  # noqa: N802
        type(self).requests.append(("GET", self.path))
        body = type(self).payload
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        type(self).requests.append(("POST", self.path))
        self.send_response(405)
        self.end_headers()

    def log_message(self, *args):  # silence test output
        pass


class CollectorTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.archive = ta.TelemetryArchive(self.root, BERLIN)
        _Handler.requests = []
        _Handler.payload = json.dumps(status()).encode()
        self.server = HTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def test_poll_once_uses_only_get_api_status_and_archives(self):
        collector = ta.TelemetryCollector(self.url, self.archive)
        self.assertTrue(collector.poll_once())
        self.assertEqual(_Handler.requests, [("GET", "/api/status")])
        rows = list((self.root / "raw").glob("*.csv"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0].read_text().splitlines()), 2)

    def test_duplicate_response_is_not_archived_twice(self):
        collector = ta.TelemetryCollector(self.url, self.archive)
        self.assertTrue(collector.poll_once())
        self.assertFalse(collector.poll_once())
        rows = list((self.root / "raw").glob("*.csv"))
        self.assertEqual(len(rows[0].read_text().splitlines()), 2)

    def test_connection_failure_is_recorded_without_raising(self):
        collector = ta.TelemetryCollector("http://127.0.0.1:1", self.archive, timeout=0.2)
        self.assertFalse(collector.poll_once())
        self.assertEqual(collector.consecutive_failures, 1)

    def test_sigterm_stops_the_run_loop(self):
        collector = ta.TelemetryCollector(self.url, self.archive, interval=0.01)
        stop = threading.Event()
        worker = threading.Thread(target=collector.run, kwargs={"stop_event": stop}, daemon=True)
        worker.start()
        stop.wait(0.2)
        stop.set()
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())

    def test_collector_never_uses_a_modbus_client(self):
        source = Path(ta.__file__).read_text(encoding="utf-8")
        for forbidden in ("IModbusClient", "ModbusClient", "8899"):
            self.assertNotIn(forbidden, source)


class ReportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.archive = ta.TelemetryArchive(self.root, BERLIN)

    def tearDown(self):
        self._tmp.cleanup()

    def test_unavailable_dates_are_not_reported_as_zero(self):
        day = date(2026, 11, 28)
        for i in range(2):
            self.archive.append(
                sample(
                    i + 1,
                    datetime(2026, 11, 28, 12, 0 + i, tzinfo=BERLIN),
                    acPowerW=1000.0,
                )
            )
        self.archive.close_day(day)
        rows = ta.build_report(self.root, BERLIN, days=3, as_of=date(2026, 11, 30))
        by_date = {}
        for row in rows:
            by_date.setdefault(row["date"], []).append(row)
        self.assertIn("2026-11-28", by_date)
        self.assertNotIn("2026-11-29", by_date)
        self.assertNotIn("2026-11-30", by_date)
        text = ta.format_report(rows, days=3, as_of=date(2026, 11, 30))
        self.assertIn("N/A", text)
        self.assertIn("estimated", text.lower())

    def test_zero_coverage_period_is_not_shown_as_zero_kwh(self):
        self.archive.append(
            sample(1, datetime(2026, 11, 30, 12, 0, tzinfo=BERLIN), acPowerW=1000.0)
        )
        rows = ta.build_report(self.root, BERLIN, days=1, as_of=date(2026, 11, 30))
        night = [r for r in rows if r["period"] == "night"]
        self.assertTrue(night)
        text = ta.format_report(rows, days=1, as_of=date(2026, 11, 30))
        night_line = [l for l in text.splitlines() if "  night" in l][0]
        # Temperatures and the kWh column are N/A; only coverage may legitimately be 0.
        self.assertGreaterEqual(night_line.count("N/A"), 4)

    def test_current_day_is_computed_from_raw_but_not_final(self):
        for i in range(3):
            self.archive.append(
                sample(
                    i + 1,
                    datetime(2026, 11, 30, 12, 0 + i, tzinfo=BERLIN),
                    acPowerW=1200.0,
                )
            )
        rows = ta.build_report(self.root, BERLIN, days=1, as_of=date(2026, 11, 30))
        today = [r for r in rows if r["date"] == "2026-11-30"]
        self.assertTrue(today)
        self.assertTrue(all(r["final"] is False for r in today))
        self.assertGreater(float(today[0]["input_kwh_estimated"]), 0.0)


class ServiceUnitTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(__file__).resolve().parents[2] / "contrib" / "windmi-telemetry.service"

    def test_unit_is_get_only_continuous_and_ordered_after_controller(self):
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("User=gbo", text)
        self.assertIn("StateDirectory=windmi", text)
        self.assertIn("After=windmi-control.service", text)
        self.assertIn("Wants=windmi-control.service", text)
        self.assertIn("Restart=always", text)
        self.assertIn("telemetry_archive.py run", text)
        self.assertNotIn("8899", text)
        self.assertNotIn("192.168.123.10", text)


if __name__ == "__main__":
    unittest.main()
