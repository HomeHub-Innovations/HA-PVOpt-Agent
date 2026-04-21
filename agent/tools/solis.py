"""Solis Modbus tool – reads inverter/battery state and applies charge commands.

Entity IDs are taken from :class:`agent.config.SolisConfig`.  Because the
solis_modbus integration generates entity IDs from the inverter serial number
(v4.0+), users must provide the correct IDs in their config file.

Typical entities
----------------
Reads:
  sensor.<prefix>_battery_soc                – battery SoC in %
  sensor.<prefix>_battery_power              – positive = charging (W)
  sensor.<prefix>_pv_total_power             – total PV generation (W)

Writes:
  select.<prefix>_energy_storage_control_switch  – operating mode
  number.<prefix>_battery_charge_current_limit   – charge current (A)
"""

from __future__ import annotations

import logging

from agent.config import SolisConfig
from agent.ha_client import HAClient
from agent.models import BatteryState

logger = logging.getLogger(__name__)


class SolisTool:
    """Reads battery / inverter state and controls charging mode."""

    def __init__(self, cfg: SolisConfig, ha: HAClient, dry_run: bool = False) -> None:
        self._cfg = cfg
        self._ha = ha
        self._dry_run = dry_run

    # ------------------------------------------------------------------
    # Observations
    # ------------------------------------------------------------------

    async def read_battery_state(self) -> BatteryState:
        """Fetch the current battery state from the Solis inverter."""
        soc = await self._ha.get_numeric_state(self._cfg.battery_soc_entity, default=0.0)
        power = await self._ha.get_numeric_state(self._cfg.battery_power_entity, default=0.0)

        state = BatteryState(soc_percent=soc, power_w=power)
        logger.info(
            "Solis battery – SoC: %.1f %%, Power: %.0f W",
            state.soc_percent,
            state.power_w,
        )
        return state

    async def read_pv_power_w(self) -> float:
        """Return the current total PV generation in watts."""
        power = await self._ha.get_numeric_state(self._cfg.pv_power_entity, default=0.0)
        logger.info("Solis PV power: %.0f W", power)
        return power

    async def read_household_load_w(self) -> float:
        """Return the current household load power in watts.

        Returns 0.0 if no entity is configured.
        """
        if not self._cfg.household_load_entity:
            return 0.0
        power = await self._ha.get_numeric_state(
            self._cfg.household_load_entity, default=0.0
        )
        logger.info("Household load: %.0f W", power)
        return power

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    async def set_force_charge(self) -> None:
        """Switch the inverter into forced-grid-charge mode."""
        if self._dry_run:
            if self._cfg.force_charge_switch_entity:
                logger.info(
                    "[DRY RUN] Would set charge current → %.0f A and switch on %s",
                    self._cfg.max_charge_current_a,
                    self._cfg.force_charge_switch_entity,
                )
            else:
                logger.info(
                    "[DRY RUN] Would set %s → '%s' and charge current → %.0f A",
                    self._cfg.storage_mode_entity,
                    self._cfg.mode_force_charge,
                    self._cfg.max_charge_current_a,
                )
            return

        if self._cfg.force_charge_switch_entity:
            switch_state = await self._ha.get_state_value(self._cfg.force_charge_switch_entity)
            await self._ha.set_number_value(
                self._cfg.charge_current_entity, self._cfg.max_charge_current_a
            )
            if switch_state != "on":
                await self._ha.turn_on_switch(self._cfg.force_charge_switch_entity)
            else:
                logger.info("Force-charge switch already on – skipping switch write.")
            logger.info(
                "Inverter set to FORCE CHARGE (switch='%s', current=%.0f A)",
                self._cfg.force_charge_switch_entity,
                self._cfg.max_charge_current_a,
            )
            return

        current_mode = await self._ha.get_state_value(self._cfg.storage_mode_entity)
        if current_mode == self._cfg.mode_force_charge:
            logger.info(
                "Inverter already in force-charge mode – skipping writes."
            )
            return

        # Set charge current before switching mode so the inverter picks it up immediately
        await self._ha.set_number_value(
            self._cfg.charge_current_entity, self._cfg.max_charge_current_a
        )
        await self._ha.set_select_option(
            self._cfg.storage_mode_entity, self._cfg.mode_force_charge
        )
        logger.info(
            "Inverter set to FORCE CHARGE (mode='%s', current=%.0f A)",
            self._cfg.mode_force_charge,
            self._cfg.max_charge_current_a,
        )

    async def set_self_consumption(self) -> None:
        """Return the inverter to self-consumption / self-use mode."""
        if self._dry_run:
            if self._cfg.force_charge_switch_entity:
                logger.info(
                    "[DRY RUN] Would switch off %s and set %s → '%s'",
                    self._cfg.force_charge_switch_entity,
                    self._cfg.storage_mode_entity,
                    self._cfg.mode_self_use,
                )
            else:
                logger.info(
                    "[DRY RUN] Would set %s → '%s'",
                    self._cfg.storage_mode_entity,
                    self._cfg.mode_self_use,
                )
            return

        if self._cfg.force_charge_switch_entity:
            switch_state = await self._ha.get_state_value(self._cfg.force_charge_switch_entity)
            if switch_state == "on":
                await self._ha.turn_off_switch(self._cfg.force_charge_switch_entity)
            else:
                logger.info("Force-charge switch already off – skipping switch write.")

        current_mode = await self._ha.get_state_value(self._cfg.storage_mode_entity)
        if current_mode == self._cfg.mode_self_use:
            logger.info(
                "Inverter already in self-consumption mode – skipping mode write."
            )
            return

        await self._ha.set_select_option(
            self._cfg.storage_mode_entity, self._cfg.mode_self_use
        )
        logger.info("Inverter set to SELF-CONSUMPTION (mode='%s')", self._cfg.mode_self_use)
