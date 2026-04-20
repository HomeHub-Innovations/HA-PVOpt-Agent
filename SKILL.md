# HA-PVOpt Agent – Skill Description

> This file describes the HA-PVOpt Agent skill for consumption by AI agents and automated tooling.
> It captures **what the skill does**, **what it reads/writes**, and **how its components fit together**.

---

## Purpose

HA-PVOpt Agent is an **autonomous battery-charging optimisation agent** for Home Assistant.
It connects to a Solis inverter (via solis_modbus), Octopus Energy Agile tariff data
(via HomeAssistant-OctopusEnergy), and solar-generation readings (via ha-solarman), then
decides every 30 minutes whether to **force-charge from the grid** or remain in **self-consumption
mode** — minimising electricity cost while keeping the battery ready for high-rate periods.

---

## Observe → Reason → Act Loop

Every `poll_interval_minutes` (default 30) the agent performs one full cycle:

1. **Observe** – reads the following data concurrently from Home Assistant:
   - Battery SoC (%), battery power (W), PV power (W)
   - Current Agile electricity rate (£/kWh)
   - Upcoming half-hourly Agile tariff slots (configurable look-ahead)
   - Solar generation forecast for the next 30-minute slot (Wh)

2. **Reason** – the stateless `DecisionEngine` applies policy rules (see below) to
   the collected `Observation` and returns a `Decision` (action + human-readable reason).

3. **Act** – writes the decision back to Home Assistant:
   - `FORCE_CHARGE` → sets `charge_current_entity` to `max_charge_current_a` and
     `storage_mode_entity` to `mode_force_charge` (default `"Timed Charge"`).
   - `SELF_CONSUMPTION` → sets `storage_mode_entity` to `mode_self_use`
     (default `"Self-Use Mode"`).
   - In **dry-run** mode no HA calls are made; actions are only logged.

---

## Decision Rules

Rules are evaluated top-to-bottom; the first matching rule wins.

| Priority | Condition | Action |
|---|---|---|
| 1 | Battery SoC ≥ `max_soc_for_charge_pct` | `SELF_CONSUMPTION` |
| 2 | Current rate ≤ 0 (Octopus is paying you) | `FORCE_CHARGE` |
| 3 | Rate ≤ `cheap_rate_threshold_gbp` AND a cheaper slot is imminent within `look_ahead_slots` | `SELF_CONSUMPTION` (defer) |
| 4 | Rate ≤ `cheap_rate_threshold_gbp` AND solar forecast ≥ `min_solar_reserve_wh` | `SELF_CONSUMPTION` (sun will fill it) |
| 5 | Rate ≤ `cheap_rate_threshold_gbp` | `FORCE_CHARGE` |
| 6 | Rate > `cheap_rate_threshold_gbp` | `SELF_CONSUMPTION` |

---

## Inputs

### Home Assistant entities read

| Config key | Entity type | Description |
|---|---|---|
| `solis.battery_soc_entity` | `sensor` | Battery State of Charge (%) |
| `solis.battery_power_entity` | `sensor` | Battery power in W (+ charge / − discharge) |
| `solis.pv_power_entity` | `sensor` | Total PV power in W |
| `octopus.current_rate_entity` | `sensor` | Current Agile unit rate (£/kWh) |
| `octopus.rates_event_entity` | `event` | Optional – full day rate schedule |
| `solarman.current_power_entity` | `sensor` | Current PV output power in W |
| `solarman.today_energy_entity` | `sensor` | Energy generated today (kWh) |
| `solarman.forecast_entity` | `sensor` | Optional – next-period generation forecast (Wh/kWh) |

### Configuration (policy)

| Key | Default | Description |
|---|---|---|
| `cheap_rate_threshold_gbp` | `0.20` | Trigger force-charge when rate ≤ this value (£/kWh) |
| `min_soc_to_charge_pct` | `20.0` | Skip force-charge if battery is already ≥ this SoC % |
| `max_soc_for_charge_pct` | `95.0` | Battery is "full" at this SoC % |
| `min_solar_reserve_wh` | `500.0` | Wh solar forecast threshold – skip charge if solar will fill it |
| `look_ahead_slots` | `3` | How many future tariff slots to examine for cheaper prices |
| `battery_capacity_kwh` | `5.0` | Usable capacity (kWh) – used for log estimates only |
| `poll_interval_minutes` | `30` | Cycle frequency |
| `dry_run` | `false` | Log-only mode (no HA writes) |
| `log_level` | `"INFO"` | Python logging level |

---

## Outputs

### Home Assistant entities written

| Config key | Entity type | Written values |
|---|---|---|
| `solis.charge_current_entity` | `number` | Set to `max_charge_current_a` on force-charge |
| `solis.storage_mode_entity` | `select` | `mode_force_charge` or `mode_self_use` |

### Logs

Every cycle the agent logs:
- Cycle start timestamp (UTC)
- Observation values (battery SoC, power, current rate, solar forecast)
- Decision action and plain-English reason
- In dry-run mode, prefixes any would-be HA calls with `[DRY RUN]`

---

## Architecture

```
agent/
├── main.py          # Entry-point, CLI argument parsing, asyncio scheduler, PVOptAgent class
├── config.py        # Pydantic v2 models: AgentConfig, ChargingPolicy, SolisConfig, …
├── models.py        # Data models: Observation, Decision, BatteryState, SolarForecast, TariffSlot
├── ha_client.py     # Async Home Assistant REST API client (aiohttp)
├── decision.py      # Stateless DecisionEngine – pure function: Observation → Decision
└── tools/
    ├── solis.py     # Reads BatteryState; writes inverter mode and charge current
    ├── octopus.py   # Reads current rate and upcoming TariffSlots
    └── solarman.py  # Reads PV power; derives 30-min SolarForecast
```

### Key data types (`agent/models.py`)

| Class | Fields |
|---|---|
| `BatteryState` | `soc_pct`, `power_w`, `pv_power_w`, `capacity_kwh` |
| `SolarForecast` | `forecast_wh` |
| `TariffSlot` | `start`, `end`, `rate_gbp_per_kwh` |
| `Observation` | `battery`, `solar`, `current_tariff`, `upcoming_tariffs` |
| `Decision` | `action` (`ChargeAction` enum), `reason` (str) |
| `ChargeAction` | `FORCE_CHARGE`, `SELF_CONSUMPTION` |

---

## Runtime Modes

| Mode | How to enable | Effect |
|---|---|---|
| Normal | `dry_run: false` (default) | Reads and writes Home Assistant |
| Dry-run | `dry_run: true` | Reads HA; logs actions; **no writes** |

---

## Dependencies

| Package | Purpose |
|---|---|
| `aiohttp>=3.9` | Async HTTP client for HA REST API |
| `pydantic>=2.6` | Config validation and data models |
| `pyyaml>=6.0` | YAML config file parsing |
| `apscheduler>=3.10` | Interval-based async scheduler |
| `python-dateutil>=2.9` | Datetime parsing for tariff slots |
| `pytz>=2024.1` | Timezone handling |

---

## Tests

```
tests/
├── test_config.py    # Config loading and validation
├── test_decision.py  # Decision engine unit tests
└── test_octopus.py   # Octopus tool unit tests
```

Run with:

```bash
python -m pytest tests/
```

Requires `pytest` and `pytest-asyncio` (asyncio mode is `strict`).
