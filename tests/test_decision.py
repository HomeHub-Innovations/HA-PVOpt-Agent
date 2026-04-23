"""Tests for the decision engine."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from agent.config import ChargingPolicy
from agent.decision import DecisionEngine
from agent.models import (
    BatteryState,
    ChargeAction,
    Observation,
    SolarForecast,
    TariffSlot,
)


def _policy(**kwargs) -> ChargingPolicy:
    defaults = dict(
        cheap_rate_threshold_gbp=0.20,
        cheap_force_charge_threshold_gbp=0.03,
        max_charge_power_w=6000.0,
        min_soc_to_charge_pct=20.0,
        max_soc_for_charge_pct=95.0,
        min_solar_reserve_wh=500.0,
        look_ahead_slots=3,
        battery_capacity_kwh=5.0,
        min_battery_hours_reserve=2.0,
        load_aware_charge_threshold_gbp=0.35,
    )
    defaults.update(kwargs)
    return ChargingPolicy(**defaults)


def _slot(rate: float, offset_min: int = 0) -> TariffSlot:
    now = datetime.now(tz=timezone.utc)
    start = now + timedelta(minutes=offset_min)
    end = start + timedelta(minutes=30)
    return TariffSlot(start=start, end=end, rate_gbp_per_kwh=rate)


def _obs(
    soc: float = 50.0,
    rate: float = 0.15,
    solar_wh: float = 0.0,
    expected_w: float = 0.0,
    current_w: float = 0.0,
    upcoming: list[TariffSlot] | None = None,
    load_w: float = 0.0,
) -> Observation:
    return Observation(
        battery=BatteryState(soc_percent=soc),
        solar=SolarForecast(
            forecast_wh_next_30min=solar_wh,
            expected_pv_power_w=expected_w,
            current_pv_power_w=current_w,
        ),
        current_tariff=_slot(rate),
        upcoming_tariffs=upcoming or [],
        household_load_w=load_w,
    )


class TestDecisionEngine:
    def test_battery_full_returns_self_consumption(self):
        engine = DecisionEngine(_policy())
        obs = _obs(soc=96.0, rate=0.05)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION
        assert "max charge level" in decision.reason

    def test_negative_rate_always_charges(self):
        engine = DecisionEngine(_policy())
        obs = _obs(soc=50.0, rate=-0.05)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE
        assert "grid is paying" in decision.reason

    def test_zero_rate_charges(self):
        engine = DecisionEngine(_policy())
        obs = _obs(soc=50.0, rate=0.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE
        assert "free electricity" in decision.reason

    def test_negative_rate_overrides_full_battery(self):
        """Negative price must force grid draw even when battery SoC is at or above max."""
        engine = DecisionEngine(_policy())
        obs = _obs(soc=96.0, rate=-0.05)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE
        assert "grid is paying" in decision.reason

    def test_zero_rate_overrides_full_battery(self):
        """Zero price (free electricity) must force grid draw even when battery SoC is at or above max."""
        engine = DecisionEngine(_policy())
        obs = _obs(soc=96.0, rate=0.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE
        assert "free electricity" in decision.reason

    def test_cheap_rate_below_threshold_charges(self):
        engine = DecisionEngine(_policy(cheap_rate_threshold_gbp=0.20))
        obs = _obs(soc=50.0, rate=0.15)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE

    def test_expensive_rate_no_charge(self):
        engine = DecisionEngine(_policy(cheap_rate_threshold_gbp=0.20))
        obs = _obs(soc=50.0, rate=0.30)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION

    def test_solar_surplus_overrides_cheap_rate(self):
        engine = DecisionEngine(
            _policy(cheap_rate_threshold_gbp=0.20, min_solar_reserve_wh=500.0, min_soc_to_charge_pct=20.0)
        )
        # cheap rate but plenty of solar and SoC already above minimum
        obs = _obs(soc=60.0, rate=0.15, solar_wh=800.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION
        assert "solar" in decision.reason.lower()

    def test_solar_surplus_does_not_override_when_soc_low(self):
        engine = DecisionEngine(
            _policy(cheap_rate_threshold_gbp=0.20, min_solar_reserve_wh=500.0, min_soc_to_charge_pct=20.0)
        )
        # cheap rate, solar looks good, but battery is very low
        obs = _obs(soc=10.0, rate=0.15, solar_wh=800.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE

    def test_cheaper_slot_imminent_defers(self):
        engine = DecisionEngine(_policy(cheap_rate_threshold_gbp=0.20, look_ahead_slots=3))
        upcoming = [_slot(0.05, offset_min=30)]  # cheaper slot in 30 min
        obs = _obs(soc=50.0, rate=0.15, upcoming=upcoming)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION
        assert "cheaper slot" in decision.reason.lower() or "deferring" in decision.reason.lower()

    def test_no_tariff_data_returns_self_consumption(self):
        engine = DecisionEngine(_policy())
        obs = Observation(
            battery=BatteryState(soc_percent=50.0),
            solar=SolarForecast(),
            current_tariff=None,
            upcoming_tariffs=[],
        )
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION
        assert "no current tariff" in decision.reason.lower()

    def test_threshold_at_exact_boundary_charges(self):
        engine = DecisionEngine(_policy(cheap_rate_threshold_gbp=0.20))
        obs = _obs(soc=50.0, rate=0.20)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE

    def test_decision_carries_metadata(self):
        engine = DecisionEngine(_policy())
        obs = _obs(soc=45.0, rate=0.10, solar_wh=100.0)
        decision = engine.decide(obs)
        assert decision.battery_soc_pct == pytest.approx(45.0)
        assert decision.current_rate_gbp == pytest.approx(0.10)
        assert decision.solar_forecast_wh == pytest.approx(100.0)

    def test_very_cheap_override_forces_charge(self):
        engine = DecisionEngine(_policy(cheap_force_charge_threshold_gbp=0.03, max_charge_power_w=6000.0))
        obs = _obs(
            soc=60.0,
            rate=0.02,
            solar_wh=900.0,
            expected_w=3600.0,
            current_w=2801.0,
            upcoming=[_slot(0.01, offset_min=30)],
        )
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE
        assert "very-cheap" in decision.reason.lower() or "below" in decision.reason.lower()

    def test_very_cheap_override_works_even_if_general_cheap_threshold_is_lower(self):
        engine = DecisionEngine(
            _policy(
                cheap_rate_threshold_gbp=0.01,
                cheap_force_charge_threshold_gbp=0.03,
                max_charge_power_w=6000.0,
            )
        )
        obs = _obs(soc=60.0, rate=0.02, solar_wh=900.0, expected_w=3600.0, current_w=2801.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE

    def test_very_cheap_override_skips_when_charger_weaker_than_expected_solar(self):
        engine = DecisionEngine(
            _policy(
                cheap_force_charge_threshold_gbp=0.03,
                max_charge_power_w=3000.0,
                min_solar_reserve_wh=500.0,
                min_soc_to_charge_pct=20.0,
            )
        )
        obs = _obs(soc=60.0, rate=0.02, solar_wh=900.0, expected_w=3600.0, current_w=2801.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION

    # ------------------------------------------------------------------
    # Load-aware charging
    # ------------------------------------------------------------------

    def test_load_aware_force_charge_on_expensive_rate(self):
        """Battery will be empty in < reserve window even though rate is above cheap threshold."""
        # 5 kWh battery, 30% SoC → 1500 Wh remaining.
        # Load 3000 W, solar 0 W → net 3000 W → 0.5 h to empty (< 2 h reserve).
        # Rate 0.28 > cheap threshold 0.20 but ≤ load-aware threshold 0.35.
        engine = DecisionEngine(
            _policy(
                cheap_rate_threshold_gbp=0.20,
                load_aware_charge_threshold_gbp=0.35,
                min_battery_hours_reserve=2.0,
                battery_capacity_kwh=5.0,
            )
        )
        obs = _obs(soc=30.0, rate=0.28, load_w=3000.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE
        assert "load-aware" in decision.reason.lower()

    def test_load_aware_no_force_charge_when_rate_exceeds_threshold(self):
        """Battery draining fast but rate is above the load-aware ceiling → self-consumption."""
        engine = DecisionEngine(
            _policy(
                cheap_rate_threshold_gbp=0.20,
                load_aware_charge_threshold_gbp=0.35,
                min_battery_hours_reserve=2.0,
                battery_capacity_kwh=5.0,
            )
        )
        obs = _obs(soc=30.0, rate=0.40, load_w=3000.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION

    def test_load_aware_no_force_charge_when_solar_covers_load(self):
        """Solar fully covers load → no net drain → load-aware rule does not fire."""
        # 4000 W solar > 3000 W load → net_load_w = 0 → rule skipped.
        engine = DecisionEngine(
            _policy(
                cheap_rate_threshold_gbp=0.20,
                load_aware_charge_threshold_gbp=0.35,
                min_battery_hours_reserve=2.0,
                battery_capacity_kwh=5.0,
            )
        )
        obs = _obs(soc=30.0, rate=0.28, current_w=4000.0, load_w=3000.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION

    def test_load_aware_no_force_charge_when_time_to_empty_sufficient(self):
        """Battery has enough charge to last well beyond the reserve window → no load-aware charge."""
        # 5 kWh at 80% → 4000 Wh; net load 500 W → 8 h to empty (> 2 h reserve).
        engine = DecisionEngine(
            _policy(
                cheap_rate_threshold_gbp=0.20,
                load_aware_charge_threshold_gbp=0.35,
                min_battery_hours_reserve=2.0,
                battery_capacity_kwh=5.0,
            )
        )
        obs = _obs(soc=80.0, rate=0.28, load_w=500.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION

    def test_load_aware_overrides_solar_surplus_on_cheap_rate(self):
        """Solar looks good on a cheap slot but net load will still drain battery → force charge."""
        # 5 kWh at 30% → 1500 Wh; solar current 1000 W, load 4000 W → net 3000 W → 0.5 h.
        engine = DecisionEngine(
            _policy(
                cheap_rate_threshold_gbp=0.20,
                min_solar_reserve_wh=500.0,
                min_soc_to_charge_pct=20.0,
                min_battery_hours_reserve=2.0,
                battery_capacity_kwh=5.0,
            )
        )
        # solar_wh=800 (> min_solar_reserve 500) and soc=30 (> min_soc 20)
        # → would normally self-consume, but load overrides it.
        obs = _obs(soc=30.0, rate=0.15, solar_wh=800.0, current_w=1000.0, load_w=4000.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.FORCE_CHARGE
        assert "net load" in decision.reason.lower() or "drain" in decision.reason.lower()

    def test_load_aware_zero_household_load_does_not_affect_decision(self):
        """Without a configured load sensor (load_w=0) the load-aware rules are inert."""
        engine = DecisionEngine(
            _policy(
                cheap_rate_threshold_gbp=0.20,
                load_aware_charge_threshold_gbp=0.35,
                min_battery_hours_reserve=2.0,
                battery_capacity_kwh=5.0,
            )
        )
        # Expensive rate, no load data → should self-consume as before
        obs = _obs(soc=50.0, rate=0.28, load_w=0.0)
        decision = engine.decide(obs)
        assert decision.action == ChargeAction.SELF_CONSUMPTION

