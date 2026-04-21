"""Data models used across the agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional


class ChargeAction(str, Enum):
    """Action the agent can instruct the inverter to take."""

    FORCE_CHARGE = "force_charge"
    SELF_CONSUMPTION = "self_consumption"
    PAUSE = "pause"


@dataclass
class TariffSlot:
    """A single Octopus Agile tariff time-slot."""

    start: datetime
    end: datetime
    rate_gbp_per_kwh: float  # positive = you pay, negative = you are paid

    @property
    def is_cheap(self) -> bool:
        """Return True when the rate is at or below zero (grid pays you)."""
        return self.rate_gbp_per_kwh <= 0.0


@dataclass
class SolarForecast:
    """Rolling solar generation forecast."""

    forecast_wh_next_30min: float = 0.0
    forecast_wh_today_remaining: float = 0.0
    current_pv_power_w: float = 0.0
    expected_pv_power_w: float = 0.0


@dataclass
class BatteryState:
    """Current state of the battery / inverter."""

    soc_percent: float = 0.0        # 0–100
    power_w: float = 0.0            # positive = charging, negative = discharging
    capacity_kwh: float = 5.0       # placeholder; overridden from config in main.py


@dataclass
class Observation:
    """Full snapshot gathered by the agent at every cycle."""

    timestamp: datetime = field(default_factory=lambda: datetime.now(tz=timezone.utc))
    battery: BatteryState = field(default_factory=BatteryState)
    solar: SolarForecast = field(default_factory=SolarForecast)
    current_tariff: Optional[TariffSlot] = None
    upcoming_tariffs: list[TariffSlot] = field(default_factory=list)
    household_load_w: float = 0.0  # Current household load power in Watts


@dataclass
class Decision:
    """Outcome produced by the decision engine."""

    action: ChargeAction
    reason: str
    current_rate_gbp: Optional[float] = None
    battery_soc_pct: Optional[float] = None
    solar_forecast_wh: Optional[float] = None
