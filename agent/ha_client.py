"""Async Home Assistant REST + WebSocket client.

The agent uses the HA REST API for:
  * reading entity states  (GET /api/states/<entity_id>)
  * calling services        (POST /api/services/<domain>/<service>)

No persistent WebSocket connection is needed for the polling pattern used here.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

import aiohttp

logger = logging.getLogger(__name__)

_STATES_PATH = "/api/states/{entity_id}"
_SERVICES_PATH = "/api/services/{domain}/{service}"
_EVENTS_PATH = "/api/events/{event_type}"


class HAClient:
    """Thin async wrapper around the Home Assistant REST API."""

    def __init__(self, base_url: str, token: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        self._session: Optional[aiohttp.ClientSession] = None

    # ------------------------------------------------------------------
    # Session lifecycle
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "HAClient":
        self._session = aiohttp.ClientSession(headers=self._headers)
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._session:
            await self._session.close()
            self._session = None

    def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError(
                "HAClient must be used as an async context manager."
            )
        return self._session

    # ------------------------------------------------------------------
    # State reads
    # ------------------------------------------------------------------

    async def get_state(self, entity_id: str) -> dict[str, Any]:
        """Return the full HA state dict for *entity_id*."""
        url = self._base_url + _STATES_PATH.format(entity_id=entity_id)
        session = self._ensure_session()
        async with session.get(url) as resp:
            if resp.status == 404:
                raise ValueError(f"Entity not found in HA: {entity_id}")
            resp.raise_for_status()
            data: dict[str, Any] = await resp.json()
            logger.debug("State %s → %s", entity_id, data.get("state"))
            return data

    async def get_state_value(self, entity_id: str) -> str:
        """Return only the state string for *entity_id*."""
        state = await self.get_state(entity_id)
        return state["state"]

    async def get_numeric_state(
        self, entity_id: str, default: float = 0.0
    ) -> float:
        """Return the numeric state for *entity_id*, or *default* on error."""
        try:
            raw = await self.get_state_value(entity_id)
            return float(raw)
        except (ValueError, KeyError) as exc:
            logger.warning(
                "Could not parse numeric state for %s (%s) – using default %s",
                entity_id,
                exc,
                default,
            )
            return default

    async def get_attributes(self, entity_id: str) -> dict[str, Any]:
        """Return the attributes dict for *entity_id*."""
        state = await self.get_state(entity_id)
        return state.get("attributes", {})

    # ------------------------------------------------------------------
    # Service calls
    # ------------------------------------------------------------------

    async def call_service(
        self,
        domain: str,
        service: str,
        service_data: Optional[dict[str, Any]] = None,
    ) -> list[dict[str, Any]]:
        """Call a HA service and return the list of affected entities."""
        url = self._base_url + _SERVICES_PATH.format(
            domain=domain, service=service
        )
        session = self._ensure_session()
        payload = service_data or {}
        async with session.post(url, json=payload) as resp:
            resp.raise_for_status()
            result: list[dict[str, Any]] = await resp.json()
            logger.debug(
                "Service call %s.%s data=%s → %d entities affected",
                domain,
                service,
                payload,
                len(result),
            )
            return result

    # ------------------------------------------------------------------
    # Convenience helpers
    # ------------------------------------------------------------------

    async def set_select_option(self, entity_id: str, option: str) -> None:
        """Set a select entity to *option*."""
        await self.call_service(
            "select",
            "select_option",
            {"entity_id": entity_id, "option": option},
        )
        logger.info("Select %s → %s", entity_id, option)

    async def set_number_value(self, entity_id: str, value: float) -> None:
        """Set a number entity to *value*."""
        await self.call_service(
            "number",
            "set_value",
            {"entity_id": entity_id, "value": value},
        )
        logger.info("Number %s → %s", entity_id, value)
