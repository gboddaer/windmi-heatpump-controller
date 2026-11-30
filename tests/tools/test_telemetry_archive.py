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


if __name__ == "__main__":
    unittest.main()
