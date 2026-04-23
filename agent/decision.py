"""Decision engine – the "reasoning" layer of the OpenClaw agent.

Given an :class:`~agent.models.Observation` snapshot and the user's
:class:`~agent.config.ChargingPolicy`, this module returns a
:class:`~agent.models.Decision` that the orchestrator can act upon.

Decision hierarchy
------------------
1. **Negative / zero rate (grid pays you)** → force charge unconditionally,
   regardless of battery SoC.  When the supplier pays for consumption we
   always draw from the grid to preserve stored battery energy.
2. **Battery already full** → self-consumption (nothing to do).
3. **Very cheap rate + charger stronger than expected solar** → force charge.
4. **Rate ≤ cheap threshold** AND battery not full:
   a. Cheaper slot imminent → defer (self-consumption).
   b. Solar surplus covers 30-min need AND SoC adequate AND load will not drain
      battery within the reserve window → self-consumption.
   c. Otherwise → force charge.
5. **Load-aware charge**: net household load will exhaust battery within
   ``min_battery_hours_reserve`` hours AND rate ≤ ``load_aware_charge_threshold_gbp``
   → force charge even on a moderately expensive slot.
6. **Default** → self-consumption.
"""

from __future__ import annotations

import logging
from typing import Optional

from agent.config import ChargingPolicy
from agent.models import ChargeAction, Decision, Observation, TariffSlot

logger = logging.getLogger(__name__)


class DecisionEngine:
    """Stateless decision engine – produces a :class:`Decision` from an :class:`Observation`."""

    def __init__(self, policy: ChargingPolicy) -> None:
        self._policy = policy

    def decide(self, obs: Observation) -> Decision:
        """Evaluate the observation and return the recommended action."""
        p = self._policy
        battery = obs.battery
        solar = obs.solar
        current = obs.current_tariff

        soc = battery.soc_percent
        current_rate = current.rate_gbp_per_kwh if current else None
        expected_solar_power_w = max(solar.expected_pv_power_w, solar.current_pv_power_w)

        # Pre-compute net load (household consumption minus live solar generation).
        # Used by the load-aware rules further below.
        net_load_w = max(obs.household_load_w - solar.current_pv_power_w, 0.0)

        # ----------------------------------------------------------------
        # 1. No tariff data available – fall back to self-consumption
        # ----------------------------------------------------------------
        if current_rate is None:
            return Decision(
                action=ChargeAction.SELF_CONSUMPTION,
                reason="No current tariff data available. Defaulting to self-consumption.",
                battery_soc_pct=soc,
                solar_forecast_wh=solar.forecast_wh_next_30min,
            )

        # ----------------------------------------------------------------
        # 2. Negative or zero rate – grid is paying us to consume.
        #    Force grid draw regardless of battery SoC so we preserve
        #    stored energy and maximise the benefit of being paid to take
        #    power off the grid.
        # ----------------------------------------------------------------
        if current_rate <= 0.0:
            rate_description = "grid is paying" if current_rate < 0.0 else "free electricity"
            return Decision(
                action=ChargeAction.FORCE_CHARGE,
                reason=(
                    f"Current rate is £{current_rate:.4f}/kWh ({rate_description}). "
                    "Forcing grid draw regardless of battery SoC to preserve stored energy."
                ),
                current_rate_gbp=current_rate,
                battery_soc_pct=soc,
                solar_forecast_wh=solar.forecast_wh_next_30min,
            )

        # ----------------------------------------------------------------
        # 3. Battery already at or above max charge level
        # ----------------------------------------------------------------
        if soc >= p.max_soc_for_charge_pct:
            return Decision(
                action=ChargeAction.SELF_CONSUMPTION,
                reason=(
                    f"Battery SoC {soc:.1f}% is at or above the max charge level "
                    f"({p.max_soc_for_charge_pct:.0f}%). No charge needed."
                ),
                current_rate_gbp=current_rate,
                battery_soc_pct=soc,
                solar_forecast_wh=solar.forecast_wh_next_30min,
            )

        # ----------------------------------------------------------------
        # 4. Very cheap override: charger stronger than expected solar
        # ----------------------------------------------------------------
        if (
            current_rate < p.cheap_force_charge_threshold_gbp
            and p.max_charge_power_w > expected_solar_power_w
        ):
            return Decision(
                action=ChargeAction.FORCE_CHARGE,
                reason=(
                    f"Rate £{current_rate:.4f}/kWh is below the very-cheap override "
                    f"threshold (£{p.cheap_force_charge_threshold_gbp:.4f}/kWh) and "
                    f"charger power ({p.max_charge_power_w:.0f} W) exceeds expected solar "
                    f"({expected_solar_power_w:.0f} W). Forcing battery charge."
                ),
                current_rate_gbp=current_rate,
                battery_soc_pct=soc,
                solar_forecast_wh=solar.forecast_wh_next_30min,
            )

        # ----------------------------------------------------------------
        # 5. Rate is cheap and battery has room
        # ----------------------------------------------------------------
        if current_rate <= p.cheap_rate_threshold_gbp:
            # Check if a cheaper slot is imminent – if so, defer
            cheaper_ahead = self._find_cheaper_slot(
                current_rate, obs.upcoming_tariffs, p.look_ahead_slots
            )
            if cheaper_ahead:
                return Decision(
                    action=ChargeAction.SELF_CONSUMPTION,
                    reason=(
                        f"Current rate £{current_rate:.4f}/kWh is cheap but a cheaper slot "
                        f"(£{cheaper_ahead.rate_gbp_per_kwh:.4f}/kWh) starts at "
                        f"{cheaper_ahead.start.strftime('%H:%M')}. Deferring."
                    ),
                    current_rate_gbp=current_rate,
                    battery_soc_pct=soc,
                    solar_forecast_wh=solar.forecast_wh_next_30min,
                )

            # Solar surplus check – if sun is producing enough AND the battery already
            # has adequate charge, prefer self-consumption to avoid unnecessary grid import.
            # The SoC guard ensures we still force-charge when the battery is critically low
            # even if solar looks promising for the current instant.
            # Exception: if the household load is high enough that the battery will be
            # exhausted within the reserve window despite solar generation, force charge.
            if solar.forecast_wh_next_30min >= p.min_solar_reserve_wh and soc >= p.min_soc_to_charge_pct:
                if net_load_w > 0 and battery.capacity_kwh > 0:
                    energy_remaining_wh = (soc / 100.0) * battery.capacity_kwh * 1000.0
                    time_to_empty_h = energy_remaining_wh / net_load_w
                    if time_to_empty_h < p.min_battery_hours_reserve:
                        return Decision(
                            action=ChargeAction.FORCE_CHARGE,
                            reason=(
                                f"Rate is cheap (£{current_rate:.4f}/kWh) and solar forecast "
                                f"({solar.forecast_wh_next_30min:.0f} Wh) looks adequate, but "
                                f"net load {net_load_w:.0f} W will drain the battery "
                                f"(SoC {soc:.1f}%, {energy_remaining_wh:.0f} Wh) in "
                                f"{time_to_empty_h:.1f} h (< {p.min_battery_hours_reserve:.1f} h reserve). "
                                "Forcing charge."
                            ),
                            current_rate_gbp=current_rate,
                            battery_soc_pct=soc,
                            solar_forecast_wh=solar.forecast_wh_next_30min,
                        )
                return Decision(
                    action=ChargeAction.SELF_CONSUMPTION,
                    reason=(
                        f"Rate is cheap (£{current_rate:.4f}/kWh) but solar forecast "
                        f"({solar.forecast_wh_next_30min:.0f} Wh) exceeds the reserve "
                        f"({p.min_solar_reserve_wh:.0f} Wh) and SoC is adequate "
                        f"({soc:.1f}%). Preferring self-consumption."
                    ),
                    current_rate_gbp=current_rate,
                    battery_soc_pct=soc,
                    solar_forecast_wh=solar.forecast_wh_next_30min,
                )

            return Decision(
                action=ChargeAction.FORCE_CHARGE,
                reason=(
                    f"Rate £{current_rate:.4f}/kWh ≤ threshold £{p.cheap_rate_threshold_gbp:.4f}/kWh "
                    f"and SoC {soc:.1f}% < max {p.max_soc_for_charge_pct:.0f}%. "
                    "Forcing battery charge from grid."
                ),
                current_rate_gbp=current_rate,
                battery_soc_pct=soc,
                solar_forecast_wh=solar.forecast_wh_next_30min,
            )

        # ----------------------------------------------------------------
        # 6. Load-aware charge: battery at risk from high household load
        # ----------------------------------------------------------------
        # Even when the rate is above the standard cheap threshold, force a
        # grid charge if the net household load (after solar) will drain the
        # battery within the configured reserve window and the rate is still
        # below the (typically higher) load-aware ceiling.
        if net_load_w > 0 and battery.capacity_kwh > 0:
            energy_remaining_wh = (soc / 100.0) * battery.capacity_kwh * 1000.0
            time_to_empty_h = energy_remaining_wh / net_load_w
            if (
                time_to_empty_h < p.min_battery_hours_reserve
                and current_rate <= p.load_aware_charge_threshold_gbp
            ):
                return Decision(
                    action=ChargeAction.FORCE_CHARGE,
                    reason=(
                        f"Load-aware charge: net load {net_load_w:.0f} W "
                        f"(household {obs.household_load_w:.0f} W − solar {solar.current_pv_power_w:.0f} W) "
                        f"will exhaust battery (SoC {soc:.1f}%, {energy_remaining_wh:.0f} Wh remaining) "
                        f"in {time_to_empty_h:.1f} h (< {p.min_battery_hours_reserve:.1f} h reserve). "
                        f"Rate £{current_rate:.4f}/kWh ≤ load-aware threshold "
                        f"£{p.load_aware_charge_threshold_gbp:.4f}/kWh. Forcing charge."
                    ),
                    current_rate_gbp=current_rate,
                    battery_soc_pct=soc,
                    solar_forecast_wh=solar.forecast_wh_next_30min,
                )

        # ----------------------------------------------------------------
        # 7. Rate is expensive – self-consumption
        # ----------------------------------------------------------------
        return Decision(
            action=ChargeAction.SELF_CONSUMPTION,
            reason=(
                f"Rate £{current_rate:.4f}/kWh > threshold £{p.cheap_rate_threshold_gbp:.4f}/kWh. "
                "No grid charge."
            ),
            current_rate_gbp=current_rate,
            battery_soc_pct=soc,
            solar_forecast_wh=solar.forecast_wh_next_30min,
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _find_cheaper_slot(
        current_rate: float,
        upcoming: list[TariffSlot],
        look_ahead: int,
    ) -> Optional[TariffSlot]:
        """Return the first upcoming slot that is cheaper than *current_rate*, or None."""
        for slot in upcoming[:look_ahead]:
            if slot.rate_gbp_per_kwh < current_rate:
                return slot
        return None
