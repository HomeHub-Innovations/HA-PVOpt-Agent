"""Async Home Assistant REST + WebSocket client.

The agent uses the HA REST API for:
  * reading entity states  (GET /api/states/<entity_id>)
  * calling services        (POST /api/services/<domain>/<service>)

No persistent WebSocket connection is needed for the polling pattern used here.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

import aiohttp

logger = logging.getLogger(__name__)

_STATES_PATH = "/api/states/{entity_id}"
_SERVICES_PATH = "/api/services/{domain}/{service}"
_EVENTS_PATH = "/api/events/{event_type}"


class HAClientError(aiohttp.ClientError):
    """Base error raised for Home Assistant API failures."""


class HAEntityValidationError(HAClientError):
    """Raised when a configured Home Assistant entity is incompatible."""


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

    async def _extract_error_detail(self, resp: aiohttp.ClientResponse) -> str:
        """Return a readable error payload from a failed HA response."""
        try:
            data = await resp.json(content_type=None)
        except Exception:
            text = (await resp.text()).strip()
            return text or "<no response body>"

        if isinstance(data, dict):
            message = data.get("message") or data.get("error")
            if message:
                return str(message)

        if isinstance(data, str):
            return data

        return json.dumps(data, sort_keys=True)

    @staticmethod
    def _get_entity_domain(entity_id: str) -> str:
        """Return the Home Assistant domain part of an entity_id."""
        return entity_id.split(".", 1)[0] if "." in entity_id else ""

    # ------------------------------------------------------------------
    # State reads
    # ------------------------------------------------------------------

    async def get_state(self, entity_id: str) -> dict[str, Any]:
        """Return the full HA state dict for *entity_id*."""
        url = self._base_url + _STATES_PATH.format(entity_id=entity_id)
        session = self._ensure_session()
        async with session.get(url) as resp:
            if resp.status == 404:
                raise HAEntityValidationError(f"Entity not found in HA: {entity_id}")
            if resp.status >= 400:
                detail = await self._extract_error_detail(resp)
                raise HAClientError(
                    f"Failed to read HA state for {entity_id} (HTTP {resp.status}): {detail}"
                )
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
            if resp.status >= 400:
                detail = await self._extract_error_detail(resp)
                raise HAClientError(
                    f"Home Assistant service {domain}.{service} failed (HTTP {resp.status}): {detail}"
                )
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

    async def validate_select_entity_option(self, entity_id: str, option: str) -> str:
        """Validate a select/input_select entity and return its service domain."""
        domain = self._get_entity_domain(entity_id)
        if domain not in {"select", "input_select"}:
            raise HAEntityValidationError(
                f"{entity_id} is not a select entity. Expected domain 'select' or 'input_select', got '{domain or '<missing>'}'."
            )

        attrs = await self.get_attributes(entity_id)
        raw_options = attrs.get("options")
        if raw_options is None:
            logger.warning(
                "Select %s does not expose an 'options' attribute; skipping option pre-validation.",
                entity_id,
            )
            return domain

        if not isinstance(raw_options, list):
            raise HAEntityValidationError(
                f"Select {entity_id} has a non-list 'options' attribute: {raw_options!r}"
            )

        options = [str(item) for item in raw_options]
        if option not in options:
            raise HAEntityValidationError(
                f"Select {entity_id} does not support option {option!r}. Available options: {options}"
            )

        return domain

    async def set_select_option(self, entity_id: str, option: str) -> None:
        """Set a select entity to *option*."""
        domain = await self.validate_select_entity_option(entity_id, option)
        await self.call_service(
            domain,
            "select_option",
            {"entity_id": entity_id, "option": option},
        )
        logger.info("Select %s → %s", entity_id, option)

    async def validate_switch_entity(self, entity_id: str) -> None:
        """Validate that *entity_id* belongs to the switch domain."""
        domain = self._get_entity_domain(entity_id)
        if domain != "switch":
            raise HAEntityValidationError(
                f"{entity_id} is not a switch entity. Expected domain 'switch', got '{domain or '<missing>'}'."
            )

    async def turn_on_switch(self, entity_id: str) -> None:
        """Turn on a Home Assistant switch entity."""
        await self.validate_switch_entity(entity_id)
        await self.call_service("switch", "turn_on", {"entity_id": entity_id})
        logger.info("Switch %s → on", entity_id)

    async def turn_off_switch(self, entity_id: str) -> None:
        """Turn off a Home Assistant switch entity."""
        await self.validate_switch_entity(entity_id)
        await self.call_service("switch", "turn_off", {"entity_id": entity_id})
        logger.info("Switch %s → off", entity_id)

    async def set_number_value(self, entity_id: str, value: float) -> None:
        """Set a number entity to *value*."""
        await self.call_service(
            "number",
            "set_value",
            {"entity_id": entity_id, "value": value},
        )
        logger.info("Number %s → %s", entity_id, value)
