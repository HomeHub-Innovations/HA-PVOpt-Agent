# HA-PVOpt Agent – Setup Guide

> This file is written for **automated agents** (AI or scripted) to perform a complete,
> unattended installation. Every step is explicit and actionable.
> No interactive prompts are required unless noted.

---

## Prerequisites

Before starting, confirm the following are available:

- [ ] A running **Home Assistant** instance (OS, Supervised, Container, or Core) reachable over HTTP/HTTPS
- [ ] A **Solis** solar inverter with the [solis_modbus](https://github.com/Pho3niX90/solis_modbus) HACS integration installed and configured
- [ ] An **Octopus Energy** electricity account on the Agile tariff, with the [HomeAssistant-OctopusEnergy](https://github.com/BottlecapDave/HomeAssistant-OctopusEnergy) HACS integration installed
- [ ] A solar inverter with the [ha-solarman](https://github.com/davidrapan/ha-solarman) HACS integration installed
- [ ] A **Home Assistant long-lived access token** (HA → Profile → Security → Long-Lived Access Tokens)
- [ ] One of: **Python ≥ 3.11** or **Docker + Docker Compose**

---

## Step 1 – Discover Home Assistant entity IDs

The agent requires exact entity IDs for five integrations. Retrieve them from HA Developer Tools → States.

### 1a. Solis Modbus entities

Search for entities matching `solis_<your-inverter-serial>`.

| Config key | Entity ID pattern | Example |
|---|---|---|
| `battery_soc_entity` | `sensor.solis_<SERIAL>_battery_soc` | `sensor.solis_SN123456789_battery_soc` |
| `battery_power_entity` | `sensor.solis_<SERIAL>_battery_power` | `sensor.solis_SN123456789_battery_power` |
| `pv_power_entity` | `sensor.solis_<SERIAL>_pv_total_power` | `sensor.solis_SN123456789_pv_total_power` |
| `charge_current_entity` | `number.solis_<SERIAL>_battery_charge_current_limit` | `number.solis_SN123456789_battery_charge_current_limit` |
| `storage_mode_entity` | `select.solis_<SERIAL>_energy_storage_control_switch` | `select.solis_SN123456789_energy_storage_control_switch` |

Also check the **options** attribute on the `storage_mode_entity` select to confirm the exact strings for
`mode_self_use` (typically `"Self-Use Mode"`) and `mode_force_charge` (typically `"Timed Charge"`).

### 1b. Octopus Energy entities

Search for entities containing your electricity MPAN and meter serial number.

| Config key | Entity ID pattern |
|---|---|
| `current_rate_entity` | `sensor.octopus_energy_electricity_<MPAN>_<METER_SERIAL>_current_rate` |
| `rates_event_entity` *(optional)* | `event.octopus_energy_electricity_<MPAN>_<METER_SERIAL>_current_day_rates` |

Leave `rates_event_entity` as `""` if the event entity is not present; the agent falls back to the rate-sensor attributes.

### 1c. Solarman entities

Search for entities starting with `sensor.solarman`.

| Config key | Typical entity ID |
|---|---|
| `current_power_entity` | `sensor.solarman_pv_power` |
| `today_energy_entity` | `sensor.solarman_today_energy` |
| `forecast_entity` *(optional)* | Leave as `""` unless a forecast sensor exists |

---

## Step 2 – Clone the repository

```bash
git clone https://github.com/ZaviiNet/HA-PVOpt-Agent.git
cd HA-PVOpt-Agent
```

---

## Step 3 – Create the configuration file

```bash
cp config/config.example.yaml config/config.yaml
```

Edit `config/config.yaml` and replace every placeholder with real values gathered in Step 1.
The mandatory fields are:

```yaml
home_assistant:
  url: "http://<HA_HOST>:8123"       # No trailing slash. Use https if applicable.
  token: "<HA_LONG_LIVED_TOKEN>"

solis:
  battery_soc_entity:    "sensor.solis_<SERIAL>_battery_soc"
  battery_power_entity:  "sensor.solis_<SERIAL>_battery_power"
  pv_power_entity:       "sensor.solis_<SERIAL>_pv_total_power"
  charge_current_entity: "number.solis_<SERIAL>_battery_charge_current_limit"
  storage_mode_entity:   "select.solis_<SERIAL>_energy_storage_control_switch"

octopus:
  current_rate_entity: "sensor.octopus_energy_electricity_<MPAN>_<METER_SERIAL>_current_rate"

solarman:
  current_power_entity: "sensor.solarman_pv_power"
  today_energy_entity:  "sensor.solarman_today_energy"
```

All other fields are optional and have safe defaults. See `config/config.example.yaml` for the
full annotated reference, or `SKILL.md` for a table of all policy options.

### Recommended: enable dry-run for first boot

Add the following to `config/config.yaml` before running for the first time:

```yaml
dry_run: true
```

This makes the agent log every action it *would* take without writing anything to Home Assistant.
Remove or set to `false` once you are satisfied with the decisions.

---

## Step 4a – Install and run with Python

```bash
# Install the package and its dependencies
pip install .

# Run the agent
pvopt-agent --config config/config.yaml
```

The agent prints its log to stdout. To run it persistently as a background service, see the
systemd unit example below.

### Optional: systemd unit (Linux)

Create `/etc/systemd/system/ha-pvopt-agent.service`:

```ini
[Unit]
Description=HA-PVOpt Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=<YOUR_USER>
WorkingDirectory=/path/to/HA-PVOpt-Agent
ExecStart=/usr/bin/pvopt-agent --config config/config.yaml
Restart=on-failure
RestartSec=30

[Install]
WantedBy=multi-user.target
```

Enable and start:

```bash
systemctl daemon-reload
systemctl enable --now ha-pvopt-agent
```

---

## Step 4b – Install and run with Docker Compose

```bash
# Build and start in detached mode
docker compose up -d
```

The `config/` directory is mounted read-only into the container at `/app/config`.
Docker Compose restarts the container automatically (`restart: unless-stopped`).

To view logs:

```bash
docker compose logs -f
```

---

## Step 5 – Verify the agent is working

Look for the following in the logs to confirm a successful cycle:

```
PVOpt Agent started. Poll interval: 30 min.
PVOpt Agent cycle starting at <UTC timestamp>
[Observation] battery_soc=<N>%, current_rate=<N> £/kWh, solar_forecast=<N> Wh
Cycle complete. Action: <FORCE_CHARGE|SELF_CONSUMPTION> | <reason>
```

In dry-run mode, any inverter actions will appear as:

```
[DRY RUN] Would set select.solis_<SERIAL>_energy_storage_control_switch → 'Timed Charge'
```

---

## Step 6 – Go live

Once the dry-run output looks correct:

1. Set `dry_run: false` in `config/config.yaml`
2. Restart the agent:
   - **Python/systemd**: `systemctl restart ha-pvopt-agent`
   - **Docker**: `docker compose restart`

---

## Troubleshooting

| Symptom | Likely cause | Resolution |
|---|---|---|
| `Configuration file not found` | Missing `config/config.yaml` | Run Step 3 |
| `Failed to read battery state` | Wrong entity ID | Check entity IDs in HA Developer Tools → States |
| `Failed to read current rate` | Wrong entity ID or Octopus integration not configured | Verify `current_rate_entity` |
| Agent starts but takes no action | `dry_run: true` | Set `dry_run: false` and restart |
| `Select option not found` | `mode_self_use` or `mode_force_charge` strings don't match HA | Check the `options` attribute of the select entity |
| High CPU / never sleeps | `poll_interval_minutes` set too low | Increase to `30` (recommended) |

---

## Running Tests

```bash
pip install pytest pytest-asyncio
python -m pytest tests/
```

All tests should pass before deploying a modified version of the agent.

---

## Configuration Reference

See [`config/config.example.yaml`](config/config.example.yaml) for the fully annotated reference.
See [`SKILL.md`](SKILL.md) for a complete description of every input, output, and decision rule.
