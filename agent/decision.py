"""Decision engine – the "reasoning" layer of the OpenClaw agent.

Given an :class:`~agent.models.Observation` snapshot and the user's
:class:`~agent.config.ChargingPolicy`, this module returns a
:class:`~agent.models.Decision` that the orchestrator can act upon.

Decision hierarchy
------------------
1. **Battery already full** → self-consumption (nothing to do).
2. **Negative / zero rate (grid pays you)** → force charge unconditionally.
3. **Very cheap rate + charger stronger than expected solar** → force charge.
4. **Rate ≤ cheap threshold** AND battery not full → force charge.
5. **Solar surplus covers 30-min need** even on an expensive slot → self-consumption.
6. **Cheaper slot imminent** within look-ahead window → defer (self-consumption).
7. **Default** → self-consumption.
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

        # ----------------------------------------------------------------
        # 1. Battery already at or above max charge level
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
        # 2. No tariff data available – fall back to self-consumption
        # ----------------------------------------------------------------
        if current_rate is None:
            return Decision(
                action=ChargeAction.SELF_CONSUMPTION,
                reason="No current tariff data available. Defaulting to self-consumption.",
                battery_soc_pct=soc,
                solar_forecast_wh=solar.forecast_wh_next_30min,
            )

        # ----------------------------------------------------------------
        # 3. Negative or zero rate – grid is paying, always charge
        # ----------------------------------------------------------------
        if current_rate <= 0.0:
            return Decision(
                action=ChargeAction.FORCE_CHARGE,
                reason=(
                    f"Current rate is £{current_rate:.4f}/kWh (grid is paying). "
                    "Forcing battery charge."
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
            if solar.forecast_wh_next_30min >= p.min_solar_reserve_wh and soc >= p.min_soc_to_charge_pct:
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
        # 6. Rate is expensive – self-consumption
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
