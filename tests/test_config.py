"""Tests for configuration loading and validation."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from agent.config import AgentConfig, load_config


MINIMAL_YAML = textwrap.dedent("""\
    home_assistant:
      url: "http://homeassistant.local:8123"
      token: "test_token_abc123"
""")

FULL_YAML = textwrap.dedent("""\
    home_assistant:
      url: "http://192.168.1.10:8123"
      token: "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test"

    solis:
      battery_soc_entity: "sensor.solis_SN123_battery_soc"
      battery_power_entity: "sensor.solis_SN123_battery_power"
      pv_power_entity: "sensor.solis_SN123_pv_total_power"
      charge_current_entity: "number.solis_SN123_battery_charge_current_limit"
      storage_mode_entity: "select.solis_SN123_energy_storage_control_switch"
      force_charge_switch_entity: "switch.solis_SN123_grid_time_of_use_charging_period_1"
      mode_self_use: "Self-Use Mode"
      mode_force_charge: "Timed Charge"
      max_charge_current_a: 40.0

    octopus:
      current_rate_entity: "sensor.octopus_energy_electricity_mpan_serial_current_rate"
      rates_event_entity: "event.octopus_energy_electricity_mpan_serial_current_day_rates"

    solarman:
      current_power_entity: "sensor.solarman_pv_power"
      today_energy_entity: "sensor.solarman_today_energy"
      forecast_entity: ""
      panel_count: 12
      panel_wattage_w: 400.0
      expected_peak_probability: 0.75

    policy:
      cheap_rate_threshold_gbp: 0.18
      cheap_force_charge_threshold_gbp: 0.03
      max_charge_power_w: 6000.0
      min_soc_to_charge_pct: 25.0
      max_soc_for_charge_pct: 90.0
      min_solar_reserve_wh: 600.0
      look_ahead_slots: 4
      battery_capacity_kwh: 10.0

    poll_interval_minutes: 30
    log_level: "DEBUG"
    dry_run: true
""")


def _write_config(tmp_path: Path, content: str) -> Path:
    p = tmp_path / "config.yaml"
    p.write_text(content)
    return p


class TestConfigLoading:
    def test_minimal_yaml_loads_with_defaults(self, tmp_path: Path):
        p = _write_config(tmp_path, MINIMAL_YAML)
        cfg = load_config(p)
        assert isinstance(cfg, AgentConfig)
        assert cfg.home_assistant.url == "http://homeassistant.local:8123"
        assert cfg.home_assistant.token == "test_token_abc123"
        # Defaults
        assert cfg.policy.cheap_rate_threshold_gbp == 0.20
        assert cfg.policy.cheap_force_charge_threshold_gbp == pytest.approx(0.03)
        assert cfg.policy.max_charge_power_w == pytest.approx(6000.0)
        assert cfg.poll_interval_minutes == 30
        assert cfg.dry_run is False
        assert cfg.solis.force_charge_switch_entity == ""

    def test_full_yaml_parses_correctly(self, tmp_path: Path):
        p = _write_config(tmp_path, FULL_YAML)
        cfg = load_config(p)
        assert cfg.policy.cheap_rate_threshold_gbp == pytest.approx(0.18)
        assert cfg.policy.cheap_force_charge_threshold_gbp == pytest.approx(0.03)
        assert cfg.policy.max_charge_power_w == pytest.approx(6000.0)
        assert cfg.policy.battery_capacity_kwh == pytest.approx(10.0)
        assert cfg.solis.max_charge_current_a == pytest.approx(40.0)
        assert cfg.solarman.panel_count == 12
        assert cfg.solarman.panel_wattage_w == pytest.approx(400.0)
        assert cfg.solarman.expected_peak_probability == pytest.approx(0.75)
        assert (
            cfg.solis.force_charge_switch_entity
            == "switch.solis_SN123_grid_time_of_use_charging_period_1"
        )
        assert cfg.dry_run is True
        assert cfg.log_level == "DEBUG"

    def test_missing_file_raises(self, tmp_path: Path):
        with pytest.raises(FileNotFoundError):
            load_config(tmp_path / "nonexistent.yaml")

    def test_negative_threshold_is_valid(self, tmp_path: Path):
        yaml = MINIMAL_YAML + "\npolicy:\n  cheap_rate_threshold_gbp: -0.05\n"
        p = _write_config(tmp_path, yaml)
        cfg = load_config(p)
        assert cfg.policy.cheap_rate_threshold_gbp == pytest.approx(-0.05)


class TestEnvVarConfig:
    """Tests for PVOPT_* environment variable support (dockerless / env-only setups)."""

    def test_env_vars_supply_required_fields_without_file(self, monkeypatch):
        """Agent starts with no config file when PVOPT_HA_* vars are set."""
        monkeypatch.setenv("PVOPT_HA_URL", "http://ha.example.com:8123")
        monkeypatch.setenv("PVOPT_HA_TOKEN", "env_token_xyz")
        cfg = load_config(None)
        assert cfg.home_assistant.url == "http://ha.example.com:8123"
        assert cfg.home_assistant.token == "env_token_xyz"
        # Defaults still apply
        assert cfg.dry_run is False
        assert cfg.poll_interval_minutes == 30

    def test_env_vars_override_yaml_values(self, tmp_path: Path, monkeypatch):
        """Environment variables take precedence over the YAML file."""
        p = _write_config(tmp_path, MINIMAL_YAML)
        monkeypatch.setenv("PVOPT_HA_URL", "http://override.example.com:8123")
        monkeypatch.setenv("PVOPT_HA_TOKEN", "override_token")
        cfg = load_config(p)
        assert cfg.home_assistant.url == "http://override.example.com:8123"
        assert cfg.home_assistant.token == "override_token"

    def test_pvopt_dry_run_truthy_values(self, monkeypatch):
        """PVOPT_DRY_RUN accepts 'true', '1', and 'yes'."""
        monkeypatch.setenv("PVOPT_HA_URL", "http://ha.local:8123")
        monkeypatch.setenv("PVOPT_HA_TOKEN", "tok")
        for truthy in ("true", "True", "TRUE", "1", "yes", "YES"):
            monkeypatch.setenv("PVOPT_DRY_RUN", truthy)
            cfg = load_config(None)
            assert cfg.dry_run is True, f"Expected dry_run=True for PVOPT_DRY_RUN={truthy!r}"

    def test_pvopt_dry_run_falsy_values(self, monkeypatch):
        """PVOPT_DRY_RUN treats any non-truthy string as False."""
        monkeypatch.setenv("PVOPT_HA_URL", "http://ha.local:8123")
        monkeypatch.setenv("PVOPT_HA_TOKEN", "tok")
        for falsy in ("false", "0", "no", "off", ""):
            monkeypatch.setenv("PVOPT_DRY_RUN", falsy)
            cfg = load_config(None)
            assert cfg.dry_run is False, f"Expected dry_run=False for PVOPT_DRY_RUN={falsy!r}"

    def test_pvopt_log_level_override(self, monkeypatch):
        monkeypatch.setenv("PVOPT_HA_URL", "http://ha.local:8123")
        monkeypatch.setenv("PVOPT_HA_TOKEN", "tok")
        monkeypatch.setenv("PVOPT_LOG_LEVEL", "DEBUG")
        cfg = load_config(None)
        assert cfg.log_level == "DEBUG"

    def test_pvopt_poll_interval_override(self, monkeypatch):
        monkeypatch.setenv("PVOPT_HA_URL", "http://ha.local:8123")
        monkeypatch.setenv("PVOPT_HA_TOKEN", "tok")
        monkeypatch.setenv("PVOPT_POLL_INTERVAL_MINUTES", "15")
        cfg = load_config(None)
        assert cfg.poll_interval_minutes == 15

    def test_env_partial_override_with_yaml(self, tmp_path: Path, monkeypatch):
        """Token from env, URL from file – both must be combined correctly."""
        yaml_content = textwrap.dedent("""\
            home_assistant:
              url: "http://yaml.local:8123"
              token: "yaml_token"
        """)
        p = _write_config(tmp_path, yaml_content)
        monkeypatch.setenv("PVOPT_HA_TOKEN", "env_secret_token")
        cfg = load_config(p)
        assert cfg.home_assistant.url == "http://yaml.local:8123"
        assert cfg.home_assistant.token == "env_secret_token"

    def test_no_file_no_env_raises_validation_error(self, monkeypatch):
        """Calling load_config(None) without required env vars raises ValidationError."""
        from pydantic import ValidationError
        # Ensure the vars are not set
        monkeypatch.delenv("PVOPT_HA_URL", raising=False)
        monkeypatch.delenv("PVOPT_HA_TOKEN", raising=False)
        with pytest.raises(ValidationError):
            load_config(None)
