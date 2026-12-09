
"""Tests for on-demand ECHONET Lite property reads."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
)

from custom_components.echonet_lite import services


def make_response(*properties, esv="GET_RES"):
    """Create a simulated GET response."""
    return SimpleNamespace(
        esv=SimpleNamespace(name=esv),
        properties=tuple(
            SimpleNamespace(epc=epc, edt=edt)
            for epc, edt in properties
        ),
        latency=0.5,
    )


@pytest.fixture
def get_action(monkeypatch):
    """Set up a simulated ECHONET Lite device."""
    hass = MagicMock()

    manager = SimpleNamespace(
        data={
            "test-device": SimpleNamespace(
                get_epcs={0xB0, 0xB2, 0xB4, 0xE0}
            )
        },
        poll_device=AsyncMock(),
    )

    entity = SimpleNamespace(
        platform="echonet_lite",
        device_id="device-id",
        config_entry_id="entry-id",
    )

    device = SimpleNamespace(
        identifiers={
            ("echonet_lite", "test-device")
        }
    )

    entry = SimpleNamespace(
        domain="echonet_lite",
        state=ConfigEntryState.LOADED,
        runtime_data=SimpleNamespace(
            coordinator=SimpleNamespace(
                device_manager=manager
            )
        ),
    )

    entity_registry = MagicMock()
    entity_registry.async_get.return_value = entity

    device_registry = MagicMock()
    device_registry.async_get.return_value = device

    monkeypatch.setattr(
        services.er,
        "async_get",
        lambda hass: entity_registry,
    )

    monkeypatch.setattr(
        services.dr,
        "async_get",
        lambda hass: device_registry,
    )

    hass.config_entries.async_get_entry.return_value = entry

    services.async_setup_services(hass)

    registered = hass.services.async_register.call_args

    assert registered.args[:2] == (
        "echonet_lite",
        "get_properties",
    )

    assert (
        registered.kwargs["supports_response"]
        == SupportsResponse.ONLY
    )

    handler = registered.args[2]

    def invoke(epcs):
        """Validate input and invoke the action."""
        data = services.GET_PROPERTIES_SCHEMA(
            {
                "entity_id": "water_heater.ecocute",
                "epcs": epcs,
            }
        )

        return asyncio.run(
            handler(SimpleNamespace(data=data))
        )

    return invoke, manager


def test_successful_get(get_action):
    """Return actual GET response data."""
    invoke, manager = get_action

    manager.poll_device.return_value = make_response(
        (0xB0, b"\x41"),
        (0xB2, b"\x42"),
        (0xB4, b"\x00"),
        (0xE0, b"\x64"),
    )

    result = invoke(["B0", "B2", "B4", "E0"])

    assert result == {
        "properties": {
            "B0": "41",
            "B2": "42",
            "B4": "00",
            "E0": "64",
        },
        "latency": 0.5,
    }

    manager.poll_device.assert_awaited_once_with(
        "test-device",
        [0xB0, 0xB2, 0xB4, 0xE0],
        request_timeout=services.GET_REQUEST_TIMEOUT,
    )


@pytest.mark.parametrize(
    "response",
    [
        None,
        make_response(
            (0xB0, b""),
            esv="GET_SNA",
        ),
        make_response(
            (0xB0, b"\x41"),
        ),
        make_response(
            (0xB0, b"\x41"),
            (0xB4, b""),
        ),
        make_response(
            (0xB0, b"\x41"),
            (0xB0, b"\x43"),
            (0xB4, b"\x00"),
        ),
        make_response(
            (0xB0, b"\x41"),
            (0xB4, b"\x00"),
            (0xE0, b"\x64"),
        ),
    ],
)
def test_invalid_response(get_action, response):
    """Do not return incomplete or failed GET results."""
    invoke, manager = get_action
    manager.poll_device.return_value = response

    with pytest.raises(HomeAssistantError):
        invoke(["B0", "B4"])


@pytest.mark.parametrize(
    "epcs",
    [
        ["B0", "B0"],
        ["B0", "0xb0"],
        ["FF"],
    ],
)
def test_invalid_request(get_action, epcs):
    """Reject invalid requests without sending packets."""
    invoke, manager = get_action

    with pytest.raises(ServiceValidationError):
        invoke(epcs)

    manager.poll_device.assert_not_awaited()


@pytest.mark.parametrize(
    "epcs",
    [
        [],
        ["GG"],
        ["7F"],
        ["100"],
        ["B000"],
        ["B0"] * 17,
    ],
)
def test_invalid_epc_format(get_action, epcs):
    """Reject invalid EPC formats and list lengths."""
    invoke, manager = get_action

    with pytest.raises(vol.Invalid):
        invoke(epcs)

    manager.poll_device.assert_not_awaited()
