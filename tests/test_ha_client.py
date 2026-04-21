"""Tests for Home Assistant client validation and error reporting."""

from __future__ import annotations

from typing import Any
from unittest import IsolatedAsyncioTestCase

from agent.ha_client import HAClient, HAClientError, HAEntityValidationError


class _FakeResponse:
    def __init__(
        self,
        status: int,
        *,
        json_data: Any = None,
        text_data: str = "",
        json_error: Exception | None = None,
    ) -> None:
        self.status = status
        self._json_data = json_data
        self._text_data = text_data
        self._json_error = json_error

    async def __aenter__(self) -> "_FakeResponse":
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def json(self, content_type: Any = None) -> Any:
        del content_type
        if self._json_error is not None:
            raise self._json_error
        return self._json_data

    async def text(self) -> str:
        return self._text_data


class _FakeSession:
    def __init__(
        self,
        *,
        get_responses: list[_FakeResponse] | None = None,
        post_responses: list[_FakeResponse] | None = None,
    ) -> None:
        self._get_responses = list(get_responses or [])
        self._post_responses = list(post_responses or [])
        self.get_calls: list[str] = []
        self.post_calls: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str) -> _FakeResponse:
        self.get_calls.append(url)
        return self._get_responses.pop(0)

    def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
        self.post_calls.append((url, json))
        return self._post_responses.pop(0)


class TestHAClient(IsolatedAsyncioTestCase):
    async def test_set_select_option_rejects_unknown_option_before_post(self):
        client = HAClient("http://ha.local:8123", "token")
        session = _FakeSession(
            get_responses=[
                _FakeResponse(
                    200,
                    json_data={
                        "state": "Timed Charge",
                        "attributes": {"options": ["Timed Charge", "Self Use"]},
                    },
                )
            ]
        )
        client._session = session  # type: ignore[assignment]

        with self.assertRaisesRegex(HAEntityValidationError, "Available options"):
            await client.set_select_option("select.solis_work_mode", "Self-Use Mode")

        self.assertEqual(session.post_calls, [])

    async def test_set_select_option_uses_input_select_service_domain(self):
        client = HAClient("http://ha.local:8123", "token")
        session = _FakeSession(
            get_responses=[
                _FakeResponse(
                    200,
                    json_data={
                        "state": "A",
                        "attributes": {"options": ["A", "B"]},
                    },
                )
            ],
            post_responses=[_FakeResponse(200, json_data=[])],
        )
        client._session = session  # type: ignore[assignment]

        await client.set_select_option("input_select.demo_mode", "B")

        self.assertEqual(
            session.post_calls,
            [
                (
                    "http://ha.local:8123/api/services/input_select/select_option",
                    {"entity_id": "input_select.demo_mode", "option": "B"},
                )
            ],
        )

    async def test_call_service_includes_response_body_in_error(self):
        client = HAClient("http://ha.local:8123", "token")
        session = _FakeSession(
            post_responses=[
                _FakeResponse(500, json_data={"message": "405 method not allowed"})
            ]
        )
        client._session = session  # type: ignore[assignment]

        with self.assertRaisesRegex(
            HAClientError, r"HTTP 500.*405 method not allowed"
        ):
            await client.call_service(
                "select",
                "select_option",
                {"entity_id": "select.solis_work_mode", "option": "Self-Use Mode"},
            )

    async def test_turn_on_switch_calls_switch_turn_on_service(self):
        client = HAClient("http://ha.local:8123", "token")
        session = _FakeSession(post_responses=[_FakeResponse(200, json_data=[])])
        client._session = session  # type: ignore[assignment]

        await client.turn_on_switch("switch.solis_grid_time_of_use_charging_period_1")

        self.assertEqual(
            session.post_calls,
            [
                (
                    "http://ha.local:8123/api/services/switch/turn_on",
                    {
                        "entity_id": "switch.solis_grid_time_of_use_charging_period_1"
                    },
                )
            ],
        )

