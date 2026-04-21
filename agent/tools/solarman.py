"""Solarman tool – reads current PV power and estimates near-term generation.

The ha-solarman integration (davidrapan/ha-solarman) exposes a range of
sensors depending on the inverter profile.  Common entities:

  sensor.solarman_pv_power         – current PV output power (W)
  sensor.solarman_today_energy     – energy generated today (kWh)

If a dedicated forecast entity is configured the tool will use it directly;
otherwise it derives a conservative 30-minute estimate from the current power
reading (current_power × 0.5 hours × de-rating factor).
"""

from __future__ import annotations

import logging

from agent.config import SolarmanConfig
from agent.ha_client import HAClient
from agent.models import SolarForecast

logger = logging.getLogger(__name__)

# Conservative de-rating: assume generation over the next 30 min averages
# 85 % of the instantaneous reading (cloud cover, angle changes, etc.)
_DERATE_FACTOR = 0.85
_PERIOD_HOURS = 0.5


class SolarmanTool:
    """Reads solar generation data from the ha-solarman integration."""

    def __init__(self, cfg: SolarmanConfig, ha: HAClient) -> None:
        self._cfg = cfg
        self._ha = ha

    async def read_forecast(self) -> SolarForecast:
        """Return the current PV power and estimated generation for the next 30 min."""
        current_w = await self._ha.get_numeric_state(
            self._cfg.current_power_entity, default=0.0
        )
        expected_w = self._get_expected_power_w(current_w)

        forecast_wh = await self._get_forecast_wh(current_w)

        # today's energy is used for context in logs only
        today_total_wh = 0.0
        if self._cfg.today_energy_entity:
            today_kwh = await self._ha.get_numeric_state(
                self._cfg.today_energy_entity, default=0.0
            )
            today_total_wh = today_kwh * 1000.0

        forecast = SolarForecast(
            forecast_wh_next_30min=forecast_wh,
            forecast_wh_today_remaining=today_total_wh,
            current_pv_power_w=current_w,
            expected_pv_power_w=expected_w,
        )
        logger.info(
            "Solarman – current: %.0f W, expected: %.0f W, 30-min forecast: %.0f Wh",
            current_w,
            expected_w,
            forecast_wh,
        )
        return forecast

    # ------------------------------------------------------------------

    async def _get_forecast_wh(self, current_w: float) -> float:
        """Return forecast Wh for the next 30 min."""
        if self._cfg.forecast_entity:
            try:
                raw = await self._ha.get_numeric_state(
                    self._cfg.forecast_entity, default=-1.0
                )
                if raw >= 0:
                    # Accept Wh or kWh – values > 50 are assumed to be Wh already
                    forecast_wh = raw if raw > 50 else raw * 1000.0
                    logger.debug(
                        "Forecast from entity %s: %.0f Wh",
                        self._cfg.forecast_entity,
                        forecast_wh,
                    )
                    return forecast_wh
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "Forecast entity %s not usable: %s",
                    self._cfg.forecast_entity,
                    exc,
                )

        # Derive from instantaneous power
        forecast_wh = current_w * _PERIOD_HOURS * _DERATE_FACTOR
        logger.debug(
            "Forecast derived from current power (%.0f W × %.1f h × %.2f) = %.0f Wh",
            current_w,
            _PERIOD_HOURS,
            _DERATE_FACTOR,
            forecast_wh,
        )
        return forecast_wh

    def _get_expected_power_w(self, current_w: float) -> float:
        """Return expected PV power from panel metadata or fall back to current power."""
        if self._cfg.panel_count > 0 and self._cfg.panel_wattage_w > 0:
            panel_estimate_w = (
                self._cfg.panel_count
                * self._cfg.panel_wattage_w
                * self._cfg.expected_peak_probability
            )
            logger.debug(
                "Expected PV from panel metadata: %d x %.0f W x %.2f = %.0f W",
                self._cfg.panel_count,
                self._cfg.panel_wattage_w,
                self._cfg.expected_peak_probability,
                panel_estimate_w,
            )
            return max(current_w, panel_estimate_w)

        return current_w

