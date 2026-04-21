"""Tests for SolarmanTool forecast and expected-power estimation."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from agent.config import SolarmanConfig
from agent.tools.solarman import SolarmanTool


@pytest.mark.asyncio
class TestSolarmanExpectedPower:
    async def test_uses_panel_metadata_for_expected_power(self):
        ha = MagicMock()
        ha.get_numeric_state = AsyncMock(side_effect=[2801.0, 5.0])
        cfg = SolarmanConfig(
            current_power_entity="sensor.solis_pv_power_1",
            today_energy_entity="sensor.solis_total_pv_power",
            forecast_entity="",
            panel_count=12,
            panel_wattage_w=400.0,
            expected_peak_probability=0.75,
        )

        tool = SolarmanTool(cfg, ha)
        forecast = await tool.read_forecast()

        assert forecast.current_pv_power_w == pytest.approx(2801.0)
        assert forecast.expected_pv_power_w == pytest.approx(3600.0)
        assert forecast.forecast_wh_next_30min == pytest.approx(2801.0 * 0.5 * 0.85)

    async def test_falls_back_to_current_power_when_panel_metadata_missing(self):
        ha = MagicMock()
        ha.get_numeric_state = AsyncMock(side_effect=[2801.0, 5.0])
        cfg = SolarmanConfig(
            current_power_entity="sensor.solis_pv_power_1",
            today_energy_entity="sensor.solis_total_pv_power",
            forecast_entity="",
            panel_count=0,
            panel_wattage_w=0.0,
        )

        tool = SolarmanTool(cfg, ha)
        forecast = await tool.read_forecast()

        assert forecast.expected_pv_power_w == pytest.approx(2801.0)

