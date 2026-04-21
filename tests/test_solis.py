"""Tests for SolisTool action methods."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from agent.config import SolisConfig
from agent.tools.solis import SolisTool


def _make_solis(ha: MagicMock, dry_run: bool = False) -> SolisTool:
    cfg = SolisConfig()
    return SolisTool(cfg, ha, dry_run=dry_run)


def _make_ha(current_mode: str) -> MagicMock:
    ha = MagicMock()
    ha.get_state_value = AsyncMock(return_value=current_mode)
    ha.set_select_option = AsyncMock()
    ha.set_number_value = AsyncMock()
    ha.turn_on_switch = AsyncMock()
    ha.turn_off_switch = AsyncMock()
    return ha


@pytest.mark.asyncio
class TestSetSelfConsumption:
    async def test_calls_select_option_when_mode_differs(self):
        ha = _make_ha("Timed Charge")
        solis = _make_solis(ha)
        await solis.set_self_consumption()
        ha.set_select_option.assert_awaited_once_with(
            solis._cfg.storage_mode_entity, solis._cfg.mode_self_use
        )

    async def test_skips_write_when_already_in_self_use_mode(self):
        ha = _make_ha("Self-Use Mode")
        solis = _make_solis(ha)
        await solis.set_self_consumption()
        ha.set_select_option.assert_not_awaited()

    async def test_dry_run_skips_all_ha_calls(self):
        ha = _make_ha("Timed Charge")
        solis = _make_solis(ha, dry_run=True)
        await solis.set_self_consumption()
        ha.get_state_value.assert_not_awaited()
        ha.set_select_option.assert_not_awaited()

    async def test_switch_based_self_consumption_turns_switch_off_then_sets_mode(self):
        ha = _make_ha("Timed Charge")
        ha.get_state_value = AsyncMock(side_effect=["on", "Timed Charge"])
        cfg = SolisConfig(force_charge_switch_entity="switch.solis_grid_time_of_use_charging_period_1")
        solis = SolisTool(cfg, ha)

        await solis.set_self_consumption()

        ha.turn_off_switch.assert_awaited_once_with(cfg.force_charge_switch_entity)
        ha.set_select_option.assert_awaited_once_with(
            cfg.storage_mode_entity, cfg.mode_self_use
        )


@pytest.mark.asyncio
class TestSetForceCharge:
    async def test_sets_current_and_mode_when_mode_differs(self):
        ha = _make_ha("Self-Use Mode")
        solis = _make_solis(ha)
        await solis.set_force_charge()
        ha.set_number_value.assert_awaited_once_with(
            solis._cfg.charge_current_entity, solis._cfg.max_charge_current_a
        )
        ha.set_select_option.assert_awaited_once_with(
            solis._cfg.storage_mode_entity, solis._cfg.mode_force_charge
        )

    async def test_skips_all_writes_when_already_force_charging(self):
        ha = _make_ha("Timed Charge")
        solis = _make_solis(ha)
        await solis.set_force_charge()
        ha.set_number_value.assert_not_awaited()
        ha.set_select_option.assert_not_awaited()

    async def test_dry_run_skips_all_ha_calls(self):
        ha = _make_ha("Self-Use Mode")
        solis = _make_solis(ha, dry_run=True)
        await solis.set_force_charge()
        ha.get_state_value.assert_not_awaited()
        ha.set_number_value.assert_not_awaited()
        ha.set_select_option.assert_not_awaited()

    async def test_switch_based_force_charge_sets_current_and_turns_switch_on(self):
        ha = _make_ha("off")
        cfg = SolisConfig(force_charge_switch_entity="switch.solis_grid_time_of_use_charging_period_1")
        solis = SolisTool(cfg, ha)

        await solis.set_force_charge()

        ha.set_number_value.assert_awaited_once_with(
            cfg.charge_current_entity, cfg.max_charge_current_a
        )
        ha.turn_on_switch.assert_awaited_once_with(cfg.force_charge_switch_entity)
        ha.set_select_option.assert_not_awaited()

