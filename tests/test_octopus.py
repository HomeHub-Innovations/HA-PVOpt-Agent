"""Tests for the Octopus rate-slot parser."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from agent.tools.octopus import OctopusTool, _parse_dt
from agent.models import TariffSlot


class TestParseSlot:
    def _slot(self, entry: dict) -> TariffSlot:
        return OctopusTool._parse_slot(entry)

    def test_standard_format(self):
        entry = {
            "start": "2024-11-01T00:00:00Z",
            "end": "2024-11-01T00:30:00Z",
            "value_inc_vat": 0.1512,
        }
        slot = self._slot(entry)
        assert slot.rate_gbp_per_kwh == pytest.approx(0.1512)
        assert slot.start.tzinfo is not None

    def test_valid_from_to_format(self):
        entry = {
            "valid_from": "2024-11-01T01:00:00+00:00",
            "valid_to": "2024-11-01T01:30:00+00:00",
            "rate": -0.02,
        }
        slot = self._slot(entry)
        assert slot.rate_gbp_per_kwh == pytest.approx(-0.02)

    def test_negative_rate_is_cheap(self):
        entry = {
            "start": "2024-11-01T00:00:00Z",
            "end": "2024-11-01T00:30:00Z",
            "value_inc_vat": -0.05,
        }
        slot = self._slot(entry)
        assert slot.is_cheap is True

    def test_zero_rate_is_cheap(self):
        entry = {
            "start": "2024-11-01T00:00:00Z",
            "end": "2024-11-01T00:30:00Z",
            "value_inc_vat": 0.0,
        }
        slot = self._slot(entry)
        assert slot.is_cheap is True

    def test_positive_rate_not_cheap(self):
        entry = {
            "start": "2024-11-01T00:00:00Z",
            "end": "2024-11-01T00:30:00Z",
            "value_inc_vat": 0.30,
        }
        slot = self._slot(entry)
        assert slot.is_cheap is False


class TestParseDt:
    def test_iso_string(self):
        dt = _parse_dt("2024-11-01T00:00:00Z")
        assert dt.tzinfo is not None

    def test_aware_datetime_passthrough(self):
        original = datetime(2024, 11, 1, tzinfo=timezone.utc)
        result = _parse_dt(original)
        assert result == original

    def test_naive_datetime_gets_utc(self):
        naive = datetime(2024, 11, 1)
        result = _parse_dt(naive)
        assert result.tzinfo == timezone.utc
