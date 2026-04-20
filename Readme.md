# HA-PVOpt Agent – OpenClaw PV Optimisation for Home Assistant

An **OpenClaw agent** that intelligently manages battery charging on a Solis
inverter by combining:

| Data source | HA integration |
|---|---|
| Battery SoC & inverter control | [solis_modbus](https://github.com/Pho3niX90/solis_modbus) |
| Octopus Energy Agile tariff prices | [HomeAssistant-OctopusEnergy](https://github.com/BottlecapDave/HomeAssistant-OctopusEnergy) |
| Solar generation / forecast | [ha-solarman](https://github.com/davidrapan/ha-solarman) |

Every **30 minutes** (configurable) the agent runs an **observe → reason → act**
cycle:

1. **Observe** – reads battery SoC, current Agile rate, upcoming half-hourly
   rates, and the PV generation forecast concurrently from Home Assistant.
2. **Reason** – the decision engine applies your charging policy rules.
3. **Act** – instructs the Solis inverter to either force-charge from the grid
   or return to self-consumption mode.

---

## Decision logic

| Condition | Action |
|---|---|
| Battery already ≥ `max_soc_for_charge_pct` | Self-consumption |
| Rate ≤ 0 (Octopus pays you) | **Force charge** |
| Rate ≤ `cheap_rate_threshold_gbp` AND a cheaper slot is imminent | Defer (self-consumption) |
| Rate ≤ `cheap_rate_threshold_gbp` AND solar forecast covers needs | Self-consumption |
| Rate ≤ `cheap_rate_threshold_gbp` | **Force charge** |
| Rate > threshold | Self-consumption |

All thresholds are user-configurable, including support for negative prices
(e.g. `cheap_rate_threshold_gbp: -0.05` means "only charge when Octopus pays
you at least 5 p/kWh").

---

## Quick start

### 1. Install the required HA integrations (via HACS)

- [solis_modbus](https://github.com/Pho3niX90/solis_modbus)
- [HomeAssistant-OctopusEnergy](https://github.com/BottlecapDave/HomeAssistant-OctopusEnergy)
- [ha-solarman](https://github.com/davidrapan/ha-solarman)

### 2. Create your config

```bash
cp config/config.example.yaml config/config.yaml
```

Edit `config/config.yaml` – at minimum you must set:

```yaml
home_assistant:
  url: "http://homeassistant.local:8123"
  token: "YOUR_HA_LONG_LIVED_ACCESS_TOKEN"   # HA → Profile → Security

solis:
  battery_soc_entity:    "sensor.solis_<SERIAL>_battery_soc"
  battery_power_entity:  "sensor.solis_<SERIAL>_battery_power"
  pv_power_entity:       "sensor.solis_<SERIAL>_pv_total_power"
  charge_current_entity: "number.solis_<SERIAL>_battery_charge_current_limit"
  storage_mode_entity:   "select.solis_<SERIAL>_energy_storage_control_switch"

octopus:
  current_rate_entity: "sensor.octopus_energy_electricity_<MPAN>_<SERIAL>_current_rate"

solarman:
  current_power_entity: "sensor.solarman_pv_power"
```

Use **HA Developer Tools → States** to find the exact entity IDs for your setup.

#### Setting a custom price threshold

```yaml
policy:
  cheap_rate_threshold_gbp: 0.20   # charge when price <= 20 p/kWh
```

| Example value | Meaning |
|---|---|
| `0.20` | Charge whenever price is 20 p/kWh or cheaper |
| `0.10` | Charge only when price is 10 p/kWh or cheaper |
| `0.00` | Charge only when Octopus pays you (negative rate) |
| `-0.05` | Charge only when Octopus pays at least 5 p/kWh |

### 3. Run (Python)

```bash
pip install .
pvopt-agent --config config/config.yaml
```

### 4. Run (Docker)

```bash
docker compose up -d
```

The `config/` directory is mounted read-only into the container.

---

## Testing your config without touching the inverter

Set `dry_run: true` in your config.  The agent will log exactly what it *would*
do without calling any HA services:

```
[DRY RUN] Would set select.solis_SN123_energy_storage_control_switch → 'Timed Charge'
```

---

## Configuration reference

See [`config/config.example.yaml`](config/config.example.yaml) for the full
annotated reference.  All fields except `home_assistant.url` and
`home_assistant.token` have sensible defaults.

Key policy options:

| Option | Default | Description |
|---|---|---|
| `cheap_rate_threshold_gbp` | `0.20` | Maximum price (£/kWh) to trigger a grid charge |
| `min_soc_to_charge_pct` | `20.0` | Don't force-charge if SoC is already above this % |
| `max_soc_for_charge_pct` | `95.0` | Stop charging once SoC reaches this % |
| `min_solar_reserve_wh` | `500.0` | Skip grid charge if solar will provide this much Wh in the next slot |
| `look_ahead_slots` | `3` | Number of upcoming slots to check for cheaper prices |
| `battery_capacity_kwh` | `5.0` | Usable battery capacity (for log estimates) |
| `poll_interval_minutes` | `30` | How often the agent runs (matches Agile slot width) |
| `dry_run` | `false` | Log actions without writing to HA |

---

## Architecture

```
agent/
├── main.py          # Entry point, scheduler, observe-reason-act loop
├── config.py        # Pydantic configuration models
├── models.py        # Data models (Observation, Decision, TariffSlot, …)
├── ha_client.py     # Async Home Assistant REST API client
├── decision.py      # Stateless decision engine
└── tools/
    ├── solis.py     # Reads battery state; sets inverter mode
    ├── octopus.py   # Reads current & upcoming Agile rates
    └── solarman.py  # Reads PV power & derives 30-min generation forecast
```

---

## Running tests

```bash
pip install pytest pytest-asyncio
pytest
```

---

## Licence

MIT
