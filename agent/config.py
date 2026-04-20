"""Configuration loading and validation using Pydantic."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Sub-models
# ---------------------------------------------------------------------------


class HomeAssistantConfig(BaseModel):
    """Connection settings for the Home Assistant instance."""

    url: str = Field(
        ...,
        description="Base URL of your HA instance, e.g. http://homeassistant.local:8123",
    )
    token: str = Field(
        ...,
        description="Long-lived access token generated in HA → Profile → Security.",
    )


class SolisConfig(BaseModel):
    """Entity IDs exposed by the solis_modbus integration."""

    # Sensors (read)
    battery_soc_entity: str = Field(
        "sensor.solis_battery_soc",
        description="Entity ID for battery State of Charge (%).",
    )
    battery_power_entity: str = Field(
        "sensor.solis_battery_power",
        description="Entity ID for battery power in W (+ charge / − discharge).",
    )
    pv_power_entity: str = Field(
        "sensor.solis_pv_total_power",
        description="Entity ID for total PV power in W.",
    )
    # Controls (write)
    charge_current_entity: str = Field(
        "number.solis_battery_charge_current_limit",
        description="Entity ID for the charge-current number (A).",
    )
    storage_mode_entity: str = Field(
        "select.solis_energy_storage_control_switch",
        description="Entity ID for the energy-storage control select.",
    )
    # Option strings as labelled in the select entity
    mode_self_use: str = Field(
        "Self-Use Mode",
        description="Select option value that enables self-use / self-consumption.",
    )
    mode_force_charge: str = Field(
        "Timed Charge",
        description="Select option value that forces charging from the grid.",
    )
    # Max charge current used when forcing a charge (A)
    max_charge_current_a: float = Field(
        50.0,
        description="Maximum charge current (A) applied during forced grid charge.",
    )


class OctopusConfig(BaseModel):
    """Entity IDs exposed by the HomeAssistant-OctopusEnergy integration."""

    current_rate_entity: str = Field(
        "sensor.octopus_energy_electricity_current_rate",
        description="Sensor that holds the current Agile electricity rate (£/kWh).",
    )
    # The integration exposes upcoming rates as an event/attribute on the rate sensor
    # or via a dedicated rates-list sensor – both patterns are supported.
    rates_event_entity: str = Field(
        "",
        description=(
            "Optional: event entity that carries today's/tomorrow's rate list "
            "(e.g. event.octopus_energy_electricity_MPAN_SERIAL_current_day_rates). "
            "Leave blank to fall back to the attributes of current_rate_entity."
        ),
    )


class SolarmanConfig(BaseModel):
    """Entity IDs exposed by the ha-solarman integration."""

    current_power_entity: str = Field(
        "sensor.solarman_pv_power",
        description="Sensor that reports current PV output power in W.",
    )
    today_energy_entity: str = Field(
        "sensor.solarman_today_energy",
        description="Sensor that reports energy generated today in kWh.",
    )
    # Optional – some solarman setups expose a forecast entity
    forecast_entity: str = Field(
        "",
        description=(
            "Optional: sensor entity providing a Wh or kWh forecast for the next period. "
            "Leave blank to derive an estimate from current_power_entity."
        ),
    )


class ChargingPolicy(BaseModel):
    """Rules that govern when the agent charges the battery."""

    cheap_rate_threshold_gbp: float = Field(
        0.20,
        description=(
            "Charge the battery whenever the unit rate is AT OR BELOW this value (£/kWh). "
            "Negative values mean Octopus is paying you to consume."
        ),
    )
    min_soc_to_charge_pct: float = Field(
        20.0,
        description="Only force a grid-charge when the battery SoC is below this level (%).",
    )
    max_soc_for_charge_pct: float = Field(
        95.0,
        description="Stop force-charging once the battery SoC reaches this level (%).",
    )
    min_solar_reserve_wh: float = Field(
        500.0,
        description=(
            "If the solar forecast for the next 30 min exceeds this threshold the agent "
            "prefers self-consumption over a grid charge even on a cheap slot."
        ),
    )
    look_ahead_slots: int = Field(
        3,
        description=(
            "Number of upcoming tariff slots to examine. "
            "If a cheaper slot is imminent the agent may skip the current slot."
        ),
    )
    battery_capacity_kwh: float = Field(
        5.0,
        description="Usable battery capacity in kWh – used for charge-time estimation.",
    )

    @field_validator("cheap_rate_threshold_gbp")
    @classmethod
    def _allow_negative(cls, v: float) -> float:
        # Negative thresholds are valid (charge only when paid)
        return v


class AgentConfig(BaseModel):
    """Root configuration object."""

    home_assistant: HomeAssistantConfig
    solis: SolisConfig = Field(default_factory=SolisConfig)
    octopus: OctopusConfig = Field(default_factory=OctopusConfig)
    solarman: SolarmanConfig = Field(default_factory=SolarmanConfig)
    policy: ChargingPolicy = Field(default_factory=ChargingPolicy)

    poll_interval_minutes: int = Field(
        30,
        description="How often (in minutes) the agent runs its observe-reason-act cycle.",
    )
    log_level: str = Field(
        "INFO",
        description="Python logging level (DEBUG, INFO, WARNING, ERROR).",
    )
    dry_run: bool = Field(
        False,
        description=(
            "When True the agent logs what it *would* do but does not write "
            "any state back to Home Assistant."
        ),
    )


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


def load_config(path: str | Path) -> AgentConfig:
    """Load and validate configuration from a YAML file."""
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    raw = yaml.safe_load(config_path.read_text())
    cfg = AgentConfig.model_validate(raw)
    logger.info("Configuration loaded from %s", config_path)
    return cfg
