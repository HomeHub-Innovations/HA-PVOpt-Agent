"""Main entry-point for the HA-PVOpt OpenClaw Agent.

The agent follows the ReAct (Reason + Act) pattern:

  observe()  – collect data from all Home Assistant integrations
  reason()   – run the decision engine on the collected snapshot
  act()      – apply the decision to the Solis inverter

A scheduler fires this cycle every ``poll_interval_minutes`` (default 30).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
import aiohttp

from agent.config import AgentConfig, load_config
from agent.decision import DecisionEngine
from agent.ha_client import HAClient
from agent.models import ChargeAction, Decision, Observation
from agent.tools.octopus import OctopusTool
from agent.tools.solis import SolisTool
from agent.tools.solarman import SolarmanTool

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class PVOptAgent:
    """OpenClaw PV Optimisation Agent."""

    def __init__(self, cfg: AgentConfig) -> None:
        self._cfg = cfg
        self._engine = DecisionEngine(cfg.policy)
        self._last_decision: Optional[Decision] = None

    # ------------------------------------------------------------------
    # Observe → Reason → Act
    # ------------------------------------------------------------------

    async def run_cycle(self) -> None:
        """Execute one full observe-reason-act cycle."""
        logger.info("=" * 60)
        logger.info("PVOpt Agent cycle starting at %s", datetime.now(tz=timezone.utc).isoformat())

        async with HAClient(
            self._cfg.home_assistant.url, self._cfg.home_assistant.token
        ) as ha:
            solis = SolisTool(self._cfg.solis, ha, dry_run=self._cfg.dry_run)
            octopus = OctopusTool(self._cfg.octopus, ha)
            solarman = SolarmanTool(self._cfg.solarman, ha)

            obs = await self._observe(solis, octopus, solarman)
            decision = self._reason(obs)
            await self._act(solis, decision)

        self._last_decision = decision
        logger.info("Cycle complete. Action: %s | %s", decision.action.value, decision.reason)
        logger.info("=" * 60)

    async def _observe(
        self,
        solis: SolisTool,
        octopus: OctopusTool,
        solarman: SolarmanTool,
    ) -> Observation:
        """Gather data from all integrations concurrently."""
        battery_task = asyncio.create_task(solis.read_battery_state())
        rate_task = asyncio.create_task(octopus.get_current_rate())
        slots_task = asyncio.create_task(octopus.get_upcoming_slots(self._cfg.policy.look_ahead_slots + 1))
        solar_task = asyncio.create_task(solarman.read_forecast())
        load_task = asyncio.create_task(solis.read_household_load_w())

        battery, current_rate, upcoming_slots, solar, household_load = await asyncio.gather(
            battery_task, rate_task, slots_task, solar_task, load_task, return_exceptions=True
        )

        # Handle individual failures gracefully
        if isinstance(battery, Exception):
            logger.error("Failed to read battery state: %s", battery)
            from agent.models import BatteryState
            battery = BatteryState()

        if isinstance(solar, Exception):
            logger.error("Failed to read solar forecast: %s", solar)
            from agent.models import SolarForecast
            solar = SolarForecast()

        if isinstance(household_load, Exception):
            logger.error("Failed to read household load: %s", household_load)
            household_load = 0.0  # type: ignore[assignment]

        if isinstance(current_rate, Exception):
            logger.error("Failed to read current rate: %s", current_rate)
            current_rate = None  # type: ignore[assignment]
            current_tariff = None
        else:
            current_tariff = None
            # Build the current tariff slot from whatever we have
            if isinstance(upcoming_slots, list) and upcoming_slots:
                now = datetime.now(tz=timezone.utc)
                for slot in upcoming_slots:
                    if slot.start <= now < slot.end:
                        current_tariff = slot
                        break

            if current_tariff is None and current_rate is not None:
                # Fallback: synthesise a slot from the current rate sensor
                from agent.models import TariffSlot
                from datetime import timedelta
                now = datetime.now(tz=timezone.utc)
                current_tariff = TariffSlot(
                    start=now,
                    end=now + timedelta(minutes=30),
                    rate_gbp_per_kwh=current_rate,
                )

        if isinstance(upcoming_slots, Exception):
            logger.error("Failed to read upcoming slots: %s", upcoming_slots)
            upcoming_slots = []

        # Set battery capacity from config for any calculations that need it
        battery.capacity_kwh = self._cfg.policy.battery_capacity_kwh  # type: ignore[union-attr]

        return Observation(
            battery=battery,  # type: ignore[arg-type]
            solar=solar,  # type: ignore[arg-type]
            current_tariff=current_tariff,
            upcoming_tariffs=upcoming_slots if isinstance(upcoming_slots, list) else [],  # type: ignore[arg-type]
            household_load_w=household_load if isinstance(household_load, float) else 0.0,
        )

    def _reason(self, obs: Observation) -> Decision:
        """Run the decision engine."""
        return self._engine.decide(obs)

    async def _act(self, solis: SolisTool, decision: Decision) -> None:
        """Apply the decision to the inverter."""
        try:
            if decision.action == ChargeAction.FORCE_CHARGE:
                await solis.set_force_charge()
            else:
                await solis.set_self_consumption()
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.error(
                "Failed to apply action %s to inverter: %s",
                decision.action.value,
                exc,
            )


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------


def _build_scheduler(agent: PVOptAgent, interval_minutes: int) -> AsyncIOScheduler:
    # Use explicit UTC to avoid tzlocal auto-detection issues on mismatched hosts.
    scheduler = AsyncIOScheduler(timezone=timezone.utc)
    scheduler.add_job(
        agent.run_cycle,
        trigger="interval",
        minutes=interval_minutes,
        id="pvopt_cycle",
        # Run immediately on start, then every interval
        next_run_time=datetime.now(tz=timezone.utc),
    )
    return scheduler


# ---------------------------------------------------------------------------
# Entry-point
# ---------------------------------------------------------------------------


async def run(config_path: str | None) -> None:
    cfg = load_config(config_path)

    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if cfg.dry_run:
        logger.warning("*** DRY RUN MODE – no changes will be written to HA ***")

    agent = PVOptAgent(cfg)
    scheduler = _build_scheduler(agent, cfg.poll_interval_minutes)

    scheduler.start()
    logger.info(
        "PVOpt Agent started. Poll interval: %d min. Press Ctrl+C to stop.",
        cfg.poll_interval_minutes,
    )

    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, SystemExit):
        logger.info("Shutting down PVOpt Agent.")
        scheduler.shutdown(wait=False)


def cli_entry() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "HA-PVOpt OpenClaw Agent – intelligent battery charge optimisation.\n\n"
            "Configuration can be supplied via a YAML file (--config), via\n"
            "PVOPT_* environment variables, or a combination of both.  Environment\n"
            "variables always take precedence over the file.  The minimum required\n"
            "settings are PVOPT_HA_URL and PVOPT_HA_TOKEN (or their equivalents\n"
            "inside the YAML file)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--config",
        "-c",
        default=None,
        metavar="PATH",
        help=(
            "Path to the YAML configuration file.  "
            "When omitted the PVOPT_CONFIG environment variable is consulted, "
            "then config/config.yaml is tried as a fallback.  "
            "If none of these resolve to an existing file the agent starts using "
            "PVOPT_* environment variables alone."
        ),
    )
    args = parser.parse_args()

    # Resolve config path: CLI arg > PVOPT_CONFIG env var > default file path
    config_path: Path | None = None

    if args.config:
        config_path = Path(args.config)
        if not config_path.exists():
            print(
                f"ERROR: Configuration file '{config_path}' not found.\n"
                "Copy config/config.example.yaml to config/config.yaml and edit it.",
                file=sys.stderr,
            )
            sys.exit(1)
    elif env_config := os.environ.get("PVOPT_CONFIG"):
        config_path = Path(env_config)
        if not config_path.exists():
            print(
                f"ERROR: Configuration file '{config_path}' (from PVOPT_CONFIG) not found.",
                file=sys.stderr,
            )
            sys.exit(1)
    else:
        # Try the conventional default location for backwards compatibility
        default_path = Path("config/config.yaml")
        if default_path.exists():
            config_path = default_path
        # else: config_path stays None → rely entirely on PVOPT_* env vars

    asyncio.run(run(str(config_path) if config_path is not None else None))


if __name__ == "__main__":
    cli_entry()
