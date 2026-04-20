"""Octopus Energy tool – reads current and upcoming Agile tariff rates.

The HomeAssistant-OctopusEnergy integration exposes:

  sensor.<mpan>_<serial>_current_rate
      state  : current rate in £/kWh (may be negative on Agile)
      attributes.rates : list of {start, end, value_inc_vat} dicts

  event.<mpan>_<serial>_current_day_rates   (optional)
      attributes.rates : same list format, refreshed when new rates land

Both sources are supported.  The integration tries the event entity first (if
configured) and falls back to the attributes of current_rate_entity.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from dateutil import parser as dateutil_parser

from agent.config import OctopusConfig
from agent.ha_client import HAClient
from agent.models import TariffSlot

logger = logging.getLogger(__name__)


class OctopusTool:
    """Reads Octopus Energy Agile tariff data from Home Assistant."""

    def __init__(self, cfg: OctopusConfig, ha: HAClient) -> None:
        self._cfg = cfg
        self._ha = ha

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    async def get_current_rate(self) -> float:
        """Return the current electricity rate in £/kWh."""
        rate = await self._ha.get_numeric_state(
            self._cfg.current_rate_entity, default=0.99
        )
        logger.info("Octopus current rate: £%.4f/kWh", rate)
        return rate

    async def get_upcoming_slots(self, count: int = 6) -> list[TariffSlot]:
        """Return the next *count* tariff slots, sorted by start time."""
        raw_slots = await self._fetch_raw_rates()
        now = datetime.now(tz=timezone.utc)

        slots: list[TariffSlot] = []
        for entry in raw_slots:
            try:
                slot = self._parse_slot(entry)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Could not parse slot %s: %s", entry, exc)
                continue

            if slot.end > now:
                slots.append(slot)

        slots.sort(key=lambda s: s.start)
        upcoming = slots[:count]

        if upcoming:
            logger.info(
                "Octopus upcoming slots (%d): %s",
                len(upcoming),
                [
                    f"{s.start.strftime('%H:%M')} £{s.rate_gbp_per_kwh:.4f}"
                    for s in upcoming
                ],
            )
        else:
            logger.warning("No upcoming Octopus slots found – rate list may be empty.")

        return upcoming

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _fetch_raw_rates(self) -> list[dict[str, Any]]:
        """Retrieve the raw rate list from HA, trying the event entity first."""
        # 1. Try the dedicated event entity if configured
        if self._cfg.rates_event_entity:
            try:
                attrs = await self._ha.get_attributes(self._cfg.rates_event_entity)
                rates = attrs.get("rates") or attrs.get("current_day_rates") or []
                if rates:
                    logger.debug(
                        "Rates sourced from event entity %s",
                        self._cfg.rates_event_entity,
                    )
                    return rates  # type: ignore[return-value]
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "Event entity %s not available: %s",
                    self._cfg.rates_event_entity,
                    exc,
                )

        # 2. Fall back to attributes of the current-rate sensor
        try:
            attrs = await self._ha.get_attributes(self._cfg.current_rate_entity)
            rates = attrs.get("rates") or []
            if rates:
                logger.debug(
                    "Rates sourced from sensor attributes %s",
                    self._cfg.current_rate_entity,
                )
                return rates  # type: ignore[return-value]
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Could not fetch rate attributes from %s: %s",
                self._cfg.current_rate_entity,
                exc,
            )

        return []

    @staticmethod
    def _parse_slot(entry: dict[str, Any]) -> TariffSlot:
        """Convert a raw rate dict into a :class:`TariffSlot`."""
        # The OctopusEnergy integration uses 'start'/'end' or
        # 'valid_from'/'valid_to' depending on the version.
        start_raw = entry.get("start") or entry.get("valid_from") or entry["from"]
        end_raw = entry.get("end") or entry.get("valid_to") or entry["to"]

        start = _parse_dt(start_raw)
        end = _parse_dt(end_raw)

        # Rate key varies slightly across integration versions
        rate = float(
            entry.get("value_inc_vat")
            or entry.get("rate")
            or entry.get("value")
            or 0.0
        )
        return TariffSlot(start=start, end=end, rate_gbp_per_kwh=rate)


def _parse_dt(value: Any) -> datetime:
    """Parse an ISO-8601 string or datetime object into an aware datetime."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    dt = dateutil_parser.parse(str(value))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
