"""Configuration loading and validation using Pydantic."""

from __future__ import annotations

import logging
import os
from pathlib import Path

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
    force_charge_switch_entity: str = Field(
        "",
        description=(
            "Optional switch entity used to enable timed/grid charge windows "
            "(e.g. switch.<prefix>_grid_time_of_use_charging_period_1). "
            "When set, FORCE_CHARGE uses this switch instead of mode_force_charge."
        ),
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
    household_load_entity: str = Field(
        "sensor.solis_household_load_power",
        description="Entity ID for the current household load power in W.",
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
    panel_count: int = Field(
        0,
        ge=0,
        description=(
            "Optional PV panel count used for a panel-based expected-power estimate. "
            "Set to 0 to disable this estimate."
        ),
    )
    panel_wattage_w: float = Field(
        0.0,
        ge=0.0,
        description=(
            "Optional panel nameplate wattage (W) used with panel_count for expected power."
        ),
    )
    expected_peak_probability: float = Field(
        0.75,
        ge=0.0,
        le=1.0,
        description=(
            "Expected fraction of nameplate output likely to be achieved (0..1). "
            "Example: 0.75 for 75%%."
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
    cheap_force_charge_threshold_gbp: float = Field(
        0.03,
        description=(
            "When the rate is below this value (£/kWh), allow an override that forces "
            "charging if charger power exceeds expected solar power."
        ),
    )
    max_charge_power_w: float = Field(
        6000.0,
        ge=0.0,
        description=(
            "Maximum grid charge power capability (W), used by very-cheap-rate overrides."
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
    min_battery_hours_reserve: float = Field(
        2.0,
        ge=0.0,
        description=(
            "If the battery (after accounting for current solar) will be exhausted within "
            "this many hours given the current household load, trigger a load-aware charge "
            "even when the rate would otherwise be considered expensive."
        ),
    )
    load_aware_charge_threshold_gbp: float = Field(
        0.35,
        description=(
            "Maximum rate (£/kWh) at which the agent will charge when the battery is at "
            "risk of depletion due to high household load relative to solar generation. "
            "Should be set above cheap_rate_threshold_gbp to catch moderately expensive "
            "slots where charging is still worthwhile to avoid running out."
        ),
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

#: Environment variables recognised as config overrides (``PVOPT_`` prefix).
#:
#: Top-level keys
#:   PVOPT_DRY_RUN                – "true"/"1"/"yes" → True, anything else → False
#:   PVOPT_LOG_LEVEL              – e.g. "DEBUG", "WARNING"
#:   PVOPT_POLL_INTERVAL_MINUTES  – integer minutes between cycles
#:
#: Home Assistant connection (nested under ``home_assistant:``)
#:   PVOPT_HA_URL    – base URL, e.g. "http://homeassistant.local:8123"
#:   PVOPT_HA_TOKEN  – long-lived access token
_ENV_OVERRIDES: tuple[tuple[str, str, str], ...] = (
    # (env var name, dotted raw-dict path, type)
    ("PVOPT_HA_URL", "home_assistant.url", "str"),
    ("PVOPT_HA_TOKEN", "home_assistant.token", "str"),
    ("PVOPT_DRY_RUN", "dry_run", "bool"),
    ("PVOPT_LOG_LEVEL", "log_level", "str"),
    ("PVOPT_POLL_INTERVAL_MINUTES", "poll_interval_minutes", "int"),
)


def _apply_env_overrides(raw: dict) -> dict:
    """Apply ``PVOPT_*`` environment variable overrides to *raw* config dict.

    Values are coerced to the correct Python type before being inserted so
    that Pydantic validation receives the expected types.

    The function mutates and returns *raw* in-place for convenience.
    """
    for env_name, key_path, kind in _ENV_OVERRIDES:
        value = os.environ.get(env_name)
        # Treat unset and empty-string variables as equivalent to "not provided"
        if not value:
            continue

        # Coerce to the target type
        if kind == "bool":
            coerced: object = value.lower() in ("1", "true", "yes")
        elif kind == "int":
            coerced = int(value)
        else:
            coerced = value

        # Walk / create nested dict keys
        keys = key_path.split(".")
        node = raw
        for key in keys[:-1]:
            node = node.setdefault(key, {})
        node[keys[-1]] = coerced
        logger.debug("Config override from env: %s → %r", env_name, coerced)

    return raw


def load_config(path: str | Path | None = None) -> AgentConfig:
    """Load and validate agent configuration.

    Configuration is resolved from two optional sources, with environment
    variables taking precedence over the YAML file:

    1. **YAML file** – loaded from *path* when supplied.  If *path* is
       ``None`` the file is skipped and all settings must be provided via
       environment variables.
    2. **``PVOPT_*`` environment variables** – applied as overrides after the
       file is parsed (see :data:`_ENV_OVERRIDES` for the full list).

    At minimum ``home_assistant.url`` and ``home_assistant.token`` must be
    resolvable from one of the two sources; all other fields have safe
    defaults.

    Raises
    ------
    FileNotFoundError
        When *path* is given but the file does not exist.
    pydantic.ValidationError
        When the merged configuration fails validation.
    """
    if path is not None:
        config_path = Path(path)
        if not config_path.exists():
            raise FileNotFoundError(f"Configuration file not found: {config_path}")
        raw: dict = yaml.safe_load(config_path.read_text()) or {}
        logger.info("Configuration loaded from %s", config_path)
    else:
        raw = {}
        logger.info("No configuration file specified; using environment variables only.")

    raw = _apply_env_overrides(raw)
    cfg = AgentConfig.model_validate(raw)
    return cfg
