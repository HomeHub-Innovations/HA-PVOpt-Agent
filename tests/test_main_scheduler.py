"""Tests for scheduler configuration in agent.main."""

from __future__ import annotations

from datetime import timedelta
from unittest import TestCase

from agent.config import AgentConfig
from agent.main import _build_scheduler
from agent.main import PVOptAgent


class TestSchedulerConfig(TestCase):
    def test_build_scheduler_uses_utc_timezone(self) -> None:
        cfg = AgentConfig.model_validate(
            {
                "home_assistant": {
                    "url": "http://homeassistant.local:8123",
                    "token": "test_token",
                }
            }
        )
        scheduler = _build_scheduler(PVOptAgent(cfg), interval_minutes=30)

        self.assertEqual(scheduler.timezone.utcoffset(None), timedelta(0))
        self.assertIn(scheduler.timezone.tzname(None), {"UTC", "UTC+00:00", "GMT"})

